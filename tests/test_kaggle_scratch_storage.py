"""Synthetic CPU fixtures only; not observations of Kaggle scratch/GPU capacity."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS
import zipfile

import pytest

from scripts import storage_preflight as storage
from scripts import real_e2e_smoke as harness
from scripts import kaggle_scratch_preflight as survey
from test_real_e2e_smoke import frozen_plan
from test_storage_preflight import inventory
from test_qwen_repair_backend import factory as runtime_factory


@pytest.fixture
def paths(tmp_path, monkeypatch):
    working = tmp_path / 'working'; working.mkdir()
    scratch = tmp_path / 'scratch'; scratch.mkdir()
    monkeypatch.setattr(storage, 'KAGGLE_WORKING', working)
    return {'cache_dir': str(scratch / 'comic' / 'hf_cache'), 'scratch_root': str(scratch),
            'output_root': str(working / 'outputs'), 'persistence': 'kaggle_working'}


def fake_probe(paths, *, free_cache=50 * storage.GIB, same_mount=False, writable=True):
    def probe(path):
        path = Path(path)
        cache_side = path.is_relative_to(Path(paths['scratch_root']))
        return {'path': str(path), 'st_dev': 1 if same_mount or not cache_side else 2,
                'free_bytes': free_cache if cache_side else 10 * storage.GIB,
                'writable': writable if cache_side else True, 'precheck_only': True}
    return probe


@pytest.mark.parametrize('bad', ['relative', 'unknown', 'cache_outside', 'cache_under_output',
                                'output_scratch', 'scratch_working', 'traversal', 'boolean'])
def test_invalid_frozen_storage_paths(paths, bad):
    record = dict(paths)
    if bad == 'relative': record['cache_dir'] = 'relative/cache'
    if bad == 'unknown': record['unknown'] = 'ignored?'
    if bad == 'cache_outside': record['cache_dir'] = '/other/cache'
    if bad == 'cache_under_output': record['cache_dir'] = str(Path(paths['output_root']) / 'cache')
    if bad == 'output_scratch': record['output_root'] = str(Path(paths['scratch_root']) / 'outputs')
    if bad == 'scratch_working': record['scratch_root'] = str(storage.KAGGLE_WORKING)
    if bad == 'traversal': record['cache_dir'] = paths['scratch_root'] + '/../cache'
    if bad == 'boolean': record['cache_dir'] = True
    with pytest.raises(ValueError): storage.validate_storage_plan(record)


def test_plan_v2_freezes_path_in_checksum(paths, tmp_path):
    payload = {'summary': 'Synthetic CPU fixture.'}
    plan = frozen_plan(payload); plan.update(schema_version='2', storage=paths)
    p = tmp_path / 'plan.json'; harness.write_json(p, plan)
    expected = harness.sha(p.read_bytes())
    assert harness.validate_plan(p, expected)['storage'] == paths
    plan['storage']['cache_dir'] += '_changed'
    harness.write_json(p, plan)
    with pytest.raises(ValueError, match='checksum'): harness.validate_plan(p, expected)


@pytest.mark.parametrize('kind', ['missing_scratch', 'readonly', 'shared_mount', 'insufficient_cache', 'redirected_cache'])
def test_new_layout_fails_closed(paths, tmp_path, monkeypatch, kind):
    scratch, cache, output = (Path(paths[n]) for n in ('scratch_root', 'cache_dir', 'output_root'))
    monkeypatch.setattr(storage, 'probe_target', fake_probe(paths,
        same_mount=kind == 'shared_mount', writable=kind != 'readonly',
        free_cache=storage.GIB if kind == 'insufficient_cache' else 50 * storage.GIB))
    monkeypatch.setattr(storage, 'import_module', lambda _: NS(HF_HUB_DISABLE_XET=True))
    if kind == 'missing_scratch': scratch.rmdir()
    if kind == 'redirected_cache':
        cache.parent.mkdir(); cache.symlink_to(tmp_path, target_is_directory=True)
    report = storage.audit_storage(inventory(), cache, output / 'session', scratch_root=scratch)
    assert not report['ready']
    assert not cache.exists() or cache.is_symlink()


def test_separate_scratch_can_pass_without_lowering_any_reserve(paths, monkeypatch):
    monkeypatch.setattr(storage, 'probe_target', fake_probe(paths))
    monkeypatch.setattr(storage, 'import_module', lambda _: NS(HF_HUB_DISABLE_XET=True))
    report = storage.audit_storage(inventory(), Path(paths['cache_dir']), Path(paths['output_root']) / 'session',
                                   scratch_root=Path(paths['scratch_root']))
    assert report['ready'] and len(report['filesystems']) == 2
    assert report['scratch_layout']['separate_from_output']
    cache = next(fs for fs in report['filesystems'] if 'qwen_cache' in fs['roles'])
    assert cache['minimum_floor_bytes'] == 25 * storage.GIB
    assert cache['components']['cache_safety_reserve'] == 2 * storage.GIB
    assert report['warm_cache_credit_bytes'] == 0


def test_same_mount_still_aggregates_without_summing_free(paths, monkeypatch):
    # Existing conservative math remains intact; scratch mode rejects shared layout separately.
    probes = {role: {'st_dev': 1, 'free_bytes': 40 * storage.GIB, 'writable': True}
              for role in ('qwen_cache', 'sdxl_cache', 'output', 'temp', 'gradio_temp')}
    result = storage.evaluate_storage(probes, {'qwen': 6183451098, 'sdxl': 6941187937}, xet_disabled=True)
    fs, = result['filesystems']
    assert fs['required_bytes'] == 31685096054
    assert fs['free_bytes'] == 40 * storage.GIB


def test_xet_false_still_blocks_scratch_with_large_capacity(paths, monkeypatch):
    monkeypatch.setattr(storage, 'probe_target', fake_probe(paths))
    monkeypatch.setattr(storage, 'import_module', lambda _: NS(HF_HUB_DISABLE_XET=False))
    result = storage.audit_storage(inventory(), Path(paths['cache_dir']), Path(paths['output_root']) / 'session',
                                   scratch_root=Path(paths['scratch_root']))
    assert 'xet_storage_bound_not_verified' in result['errors']


def test_exact_frozen_cache_reaches_both_production_backends(paths, monkeypatch):
    from src.factory import build_pipeline, PipelineConfig
    from src.story_generator import qwen_backend
    from src.image_generator import sdxl_generator
    captured = {}
    class Qwen(qwen_backend.QwenStoryBackend):
        def __init__(self, **kwargs):
            captured['qwen'] = kwargs['cache_dir']; super().__init__(**kwargs)
    monkeypatch.setattr(qwen_backend, 'QwenStoryBackend', Qwen)
    monkeypatch.setattr(sdxl_generator, 'SDXLImageGenerator', lambda config:
                        captured.update(sdxl=str(config.cache_dir)) or object())
    def forbidden(**kwargs): pytest.fail('No loading at factory build')
    build_pipeline(PipelineConfig(story_backend='qwen', image_backend='sdxl', story_device='cuda:0',
        image_device='cuda:1', cache_dir=paths['cache_dir'], output_dir=paths['output_root']), qwen_loader=forbidden)
    assert captured['qwen'] == captured['sdxl'] == paths['cache_dir']


def test_harness_passes_frozen_cache_to_audit_and_execution(paths, monkeypatch, tmp_path):
    import src.factory as factory
    from test_real_e2e_smoke import direct_ui
    plan = {'schema_version': '2', 'storage': paths, 'original_summary': 'Synthetic',
            'gpu_execution_approved': True, 'rights_confirmed': True, 'expected_packages': {}}
    monkeypatch.setattr(harness, 'validate_plan', lambda *_: plan)
    monkeypatch.setattr(storage, 'probe_target', fake_probe(paths))
    # check_output_persistence uses the actual working st_dev; other audit paths are spied.
    monkeypatch.setattr(storage, 'check_output_persistence', lambda _: None)
    seen = {}
    def audit(**kwargs):
        seen['audit'] = kwargs
        return {'ready_for_inference': True, 'errors': []}
    def execute(record, root):
        assert root.parent == Path(paths['output_root'])
        seen['execution_cache'] = record['storage']['cache_dir']
        return {'gpu_e2e_status': 'awaiting_visual_review', 'gpu_e2e_pass': False}
    monkeypatch.setattr(harness, 'runtime_audit', audit)
    monkeypatch.setattr(harness, 'execute', execute)
    assert harness.main(['--plan', 'synthetic.json', '--plan-sha256', '0'*64,
        '--output-root', paths['output_root'], '--execute-approved']) == 0
    assert seen['audit']['storage_paths'][0] == Path(seen['execution_cache'])
    assert seen['audit']['scratch_root'] == Path(paths['scratch_root'])
    archive, = Path(paths['output_root']).glob('*.zip')
    assert archive.is_relative_to(storage.KAGGLE_WORKING)
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        assert not any('cache' in name or name.endswith('.safetensors') for name in z.namelist())


def test_wrong_cli_output_rejected_before_creation_or_runtime(paths, monkeypatch, tmp_path):
    plan = {'schema_version': '2', 'storage': paths, 'gpu_execution_approved': True, 'rights_confirmed': True}
    monkeypatch.setattr(harness, 'validate_plan', lambda *_: plan)
    monkeypatch.setattr(harness, 'runtime_audit', lambda **_: pytest.fail('No runtime'))
    wrong = tmp_path / 'not_approved'
    assert harness.main(['--plan', 'synthetic.json', '--plan-sha256', '0'*64,
        '--output-root', str(wrong), '--execute-approved']) == 2
    assert not wrong.exists()


def test_output_symlink_outside_saved_tree_cannot_claim_persistence(paths, tmp_path):
    output = Path(paths['output_root'])
    output.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError): storage.check_output_persistence(output)


def test_legacy_plan_is_readable_but_cannot_execute_without_frozen_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, 'validate_plan', lambda *_: {
        'schema_version': '1', 'gpu_execution_approved': True, 'rights_confirmed': True})
    monkeypatch.setattr(harness, 'runtime_audit', lambda **_: pytest.fail('No runtime'))
    assert harness.main(['--plan', 'synthetic.json', '--plan-sha256', '0'*64,
        '--output-root', str(tmp_path / 'out'), '--execute-approved']) == 2


def budget():
    return {'schema_version': '1', 'source_commit': 'a'*40,
            'models': {role: {'id': model, 'revision': rev, 'payload_bytes': 100}
                       for role, (model, rev) in storage.MODELS.items()}}


def test_cpu_survey_never_creates_missing_scratch(paths, tmp_path, monkeypatch):
    missing = tmp_path / 'missing'
    monkeypatch.setattr(survey, 'import_module', lambda _: NS(HF_HUB_DISABLE_XET=True))
    data = survey.survey(budget(), candidates=[missing])
    assert data['candidates'][0]['status'] == 'missing_or_redirected_directory'
    assert not missing.exists() and data['gpu_runtime_ready'] is False


def test_tiny_write_probe_cleans_only_its_own_file(tmp_path):
    keep = tmp_path / 'existing.txt'; keep.write_text('preserve')
    before = set(tmp_path.iterdir())
    record = survey.inspect_directory(tmp_path)
    assert record['write_probe'] == 'passed_6_bytes'
    assert set(tmp_path.iterdir()) == before and keep.read_text() == 'preserve'
    assert 'statvfs' in record and 'st_dev' in record['probe']


def test_readonly_scratch_is_not_write_probed(tmp_path, monkeypatch):
    probe = storage.probe_target(tmp_path); probe['writable'] = False
    monkeypatch.setattr(storage, 'probe_target', lambda _: probe)
    monkeypatch.setattr(survey, 'mkstemp', lambda **_: pytest.fail('No writes'))
    record = survey.inspect_directory(tmp_path)
    assert record['write_probe'] == 'not_attempted'


def test_cpu_preflight_zip_persists_only_under_working(paths, tmp_path, monkeypatch):
    path = tmp_path / 'budget.json'; path.write_text(json.dumps(budget()))
    monkeypatch.setattr(survey, 'survey', lambda _: {'synthetic': True, 'gpu_runtime_ready': False})
    assert survey.main(['--budget', str(path), '--budget-sha256', hashlib.sha256(path.read_bytes()).hexdigest(),
                        '--output-root', paths['output_root']]) == 0
    archive, = Path(paths['output_root']).glob('*.zip')
    assert archive.is_relative_to(storage.KAGGLE_WORKING)
    with zipfile.ZipFile(archive) as z:
        assert set(z.namelist()) == survey.MEMBERS | {'checksums.json'}
        sums = json.loads(z.read('checksums.json'))
        assert all(survey.digest(z.read(n)) == d for n, d in sums.items())
    with pytest.raises(ValueError):
        survey.main(['--budget', str(path), '--budget-sha256', hashlib.sha256(path.read_bytes()).hexdigest(),
                     '--output-root', str(tmp_path / 'not_saved')])
    assert not (tmp_path / 'not_saved').exists()


@pytest.mark.parametrize('bad', [True, -1, None, 2**63])
def test_cpu_preflight_budget_invalid_bytes_rejected(tmp_path, bad):
    record = budget(); record['models']['qwen']['payload_bytes'] = bad
    path = tmp_path / 'bad.json'; path.write_text(json.dumps(record))
    with pytest.raises(ValueError): survey.read_budget(path, survey.digest(path.read_bytes()))


def test_scratch_cache_is_not_exported_in_evidence_zip(tmp_path):
    cache = tmp_path / 'scratch_cache'; cache.mkdir(); (cache / 'synthetic.safetensors').write_bytes(b'CPU fixture only')
    session = tmp_path / 'saved_session'; session.mkdir()
    archive = survey.save_archive(session, {'synthetic': True}, budget())
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        assert not any('safetensors' in name or 'cache' in name for name in z.namelist())
    assert (cache / 'synthetic.safetensors').read_bytes() == b'CPU fixture only'


def test_execute_uses_frozen_scratch_cache_through_real_factory(paths, monkeypatch, runtime_factory):
    from PIL import Image
    from src.story_generator.qwen_backend import QwenStoryBackend
    from test_real_e2e_smoke import direct_ui
    # Synthetic injected model outputs; no weights/inference or GPU metrics.
    payload = {'summary': 'Truyện tổng hợp CPU.', 'characters': [], 'scenes': [
        {'index': i, 'caption_vi': f'Cảnh tổng hợp {i}.', 'image_prompt_en': f'Synthetic scene {i}.',
         'characters': []} for i in range(1, 5)]}
    rig = runtime_factory(json.dumps(payload, ensure_ascii=False))
    seen = {}
    class Qwen(QwenStoryBackend):
        def __init__(self, **kwargs):
            seen['qwen_cache'] = kwargs['cache_dir']
            super().__init__(**dict(kwargs, loader=rig.loader))
    monkeypatch.setattr('src.story_generator.qwen_backend.QwenStoryBackend', Qwen)
    def sdxl_loader(config):
        seen['sdxl_cache'] = str(config.cache_dir)
        return lambda **kwargs: NS(images=[Image.effect_noise((kwargs['width'], kwargs['height']), 60).convert('RGB')])
    monkeypatch.setattr('src.image_generator.sdxl_generator._load_pipeline', sdxl_loader)
    monkeypatch.setattr('src.image_generator.sdxl_generator._make_generator', lambda device, seed: (device, seed))
    session = Path(paths['output_root']) / 'session'; session.mkdir(parents=True)
    result = harness.execute({'schema_version': '2', 'storage': paths,
                              'original_summary': payload['summary']}, session, transport=direct_ui)
    assert result['gpu_e2e_status'] == 'awaiting_visual_review'
    assert seen['qwen_cache'] == seen['sdxl_cache'] == paths['cache_dir']
    assert len(rig.model.calls) == 1
    assert len(list((session / 'source_images').glob('*.png'))) == 4


def test_preflight_zip_records_actual_module_hashes(tmp_path):
    root = tmp_path / 'session'; root.mkdir()
    archive = survey.save_archive(root, {'synthetic': True}, budget())
    with zipfile.ZipFile(archive) as z:
        manifest = json.loads(z.read('session_manifest.json'))
        assert manifest['source_module_sha256']['scripts/storage_preflight.py'] == survey.digest(Path(storage.__file__).read_bytes())
        assert manifest['source_module_sha256']['scripts/kaggle_scratch_preflight.py'] == survey.digest(Path(survey.__file__).read_bytes())
