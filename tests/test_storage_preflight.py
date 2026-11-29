"""Synthetic CPU storage fixtures, never GPU capacity or model-quality evidence."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import sys

import pytest

from scripts import storage_preflight as storage
from scripts import real_e2e_smoke as harness


def probes(free=40 * storage.GIB):
    return {role: {'st_dev': 1, 'free_bytes': free, 'writable': True}
            for role in ('qwen_cache', 'sdxl_cache', 'output', 'temp', 'gradio_temp')}


def inventory():
    q = ['config.json', 'generation_config.json', 'tokenizer_config.json', 'tokenizer.json',
         'merges.txt', 'vocab.json', 'model.safetensors.index.json', 'model.safetensors']
    s = ['model_index.json', 'scheduler/scheduler_config.json', 'unet/config.json',
         'vae/config.json', 'text_encoder/config.json', 'text_encoder_2/config.json',
         'tokenizer/vocab.json', 'tokenizer_2/vocab.json',
         'unet/diffusion_pytorch_model.fp16.safetensors',
         'vae/diffusion_pytorch_model.fp16.safetensors',
         'text_encoder/model.fp16.safetensors', 'text_encoder_2/model.fp16.safetensors']
    return {role: NS(sha=storage.MODELS[role][1],
                    siblings=[NS(rfilename=n, size=10) for n in names])
            for role, names in [('qwen', q), ('sdxl', s)]}


def test_shared_filesystem_does_not_sum_free_space_or_duplicate_floor():
    result = storage.evaluate_storage(probes(), {'qwen': 6, 'sdxl': 7}, xet_disabled=True)
    fs, = result['filesystems']
    assert fs['free_bytes'] == 40 * storage.GIB
    assert fs['minimum_floor_bytes'] == 25 * storage.GIB
    assert fs['components']['qwen_payload_and_duplication'] == 12
    assert fs['components']['sdxl_payload_and_duplication'] == 14
    assert result['ready'] and result['warm_cache_credit_bytes'] == 0


def test_19_50_gib_cannot_pass_from_payload_arithmetic():
    result = storage.evaluate_storage(probes(20936192000),
        {'qwen': 6183451098, 'sdxl': 6941187937}, xet_disabled=True)
    assert not result['ready']
    assert result['filesystems'][0]['required_bytes'] > 25 * storage.GIB
    assert result['cache_floor_bytes'] == 25 * storage.GIB


@pytest.mark.parametrize('role', ['qwen_cache', 'sdxl_cache', 'output', 'temp', 'gradio_temp'])
def test_each_actual_target_can_block_independently(role):
    observed = probes()
    observed[role] = {'st_dev': 2, 'free_bytes': 1, 'writable': True}
    result = storage.evaluate_storage(observed, {'qwen': 6, 'sdxl': 7}, xet_disabled=True)
    assert not result['ready'] and len(result['filesystems']) == 2


def test_distinct_mounts_are_not_credited_against_each_other():
    observed = probes()
    observed['qwen_cache'] = {'st_dev': 2, 'free_bytes': 24 * storage.GIB, 'writable': True}
    result = storage.evaluate_storage(observed, {'qwen': 6, 'sdxl': 7}, xet_disabled=True)
    assert not result['ready']
    assert any(fs['surplus_bytes'] < 0 for fs in result['filesystems'])


def test_same_mount_different_observations_use_minimum():
    observed = probes()
    observed['temp']['free_bytes'] = 2
    result = storage.evaluate_storage(observed, {'qwen': 6, 'sdxl': 7}, xet_disabled=True)
    assert result['filesystems'][0]['free_bytes'] == 2 and not result['ready']


@pytest.mark.parametrize('bad', [True, -1, 1.5, None, '10', 2**63])
def test_invalid_metadata_bytes_rejected(bad):
    with pytest.raises(ValueError):
        storage.evaluate_storage(probes(), {'qwen': bad, 'sdxl': 7}, xet_disabled=True)


def test_sum_and_duplication_overflow_rejected():
    with pytest.raises(ValueError):
        storage.evaluate_storage(probes(), {'qwen': storage.MAX_BYTES, 'sdxl': 7}, xet_disabled=True)


@pytest.mark.parametrize('key', ['free_bytes', 'st_dev', 'writable'])
def test_invalid_filesystem_observations_rejected(key):
    observed = probes(); observed['temp'][key] = 'unknown'
    with pytest.raises(ValueError):
        storage.evaluate_storage(observed, {'qwen': 6, 'sdxl': 7}, xet_disabled=True)


def test_unknown_and_active_xet_fail_closed():
    assert not storage.evaluate_storage(probes(), {'qwen': 6, 'sdxl': 7}, xet_disabled=False)['ready']
    with pytest.raises(ValueError):
        storage.evaluate_storage(probes(), {'qwen': 6, 'sdxl': 7}, xet_disabled=None)


def test_readonly_target_cannot_pass():
    observed = probes(); observed['temp']['writable'] = False
    assert not storage.evaluate_storage(observed, {'qwen': 6, 'sdxl': 7}, xet_disabled=True)['ready']


def test_incomplete_role_inventory_rejected():
    observed = probes(); del observed['gradio_temp']
    with pytest.raises(ValueError):
        storage.evaluate_storage(observed, {'qwen': 6, 'sdxl': 7}, xet_disabled=True)


@pytest.mark.parametrize('mutation', ['missing', 'revision', 'size', 'duplicate', 'traversal', 'sdxl_weights'])
def test_model_inventory_failures(mutation):
    models = inventory()
    if mutation == 'missing': models['qwen'].siblings = []
    if mutation == 'revision': models['qwen'].sha = '0' * 40
    if mutation == 'size': models['qwen'].siblings[0].size = True
    if mutation == 'duplicate': models['qwen'].siblings.append(models['qwen'].siblings[0])
    if mutation == 'traversal': models['qwen'].siblings[0].rfilename = '../escape'
    if mutation == 'sdxl_weights': models['sdxl'].siblings.pop()
    with pytest.raises(ValueError): storage.payload_sizes(models)


def test_model_selection_filters_unused_checkpoints_without_mutation():
    models = inventory()
    models['sdxl'].siblings.append(NS(rfilename='unused.safetensors', size=1000000))
    original = deepcopy(models)
    assert storage.payload_sizes(models) == {'qwen': 80, 'sdxl': 120}
    assert vars(models['qwen'].siblings[0]) == vars(original['qwen'].siblings[0])


def test_probe_uses_existing_ancestor_and_creates_nothing(tmp_path):
    target = tmp_path / 'not_created' / 'cache'
    result = storage.probe_target(target)
    assert result['st_dev'] == tmp_path.stat().st_dev
    assert result['writable'] and not target.parent.exists()
    alias = tmp_path / 'alias'; alias.symlink_to(tmp_path, target_is_directory=True)
    assert storage.probe_target(alias / 'cache')['st_dev'] == result['st_dev']


@pytest.mark.parametrize('bad', ['', 'relative/cache', '/tmp/../escape'])
def test_invalid_paths_rejected(bad):
    with pytest.raises(ValueError): storage.probe_target(bad)


def test_collect_fails_closed_and_does_not_load_models(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, 'import_module', lambda _: NS(HF_HUB_DISABLE_XET=True))
    report = storage.audit_storage(inventory(), tmp_path / 'cache', tmp_path / 'out')
    assert 'filesystems' in report
    assert not (tmp_path / 'cache').exists() and not (tmp_path / 'out').exists()
    assert not storage.audit_storage({}, tmp_path / 'cache', tmp_path / 'out')['ready']


def test_effective_hub_setting_overrides_environment_claim(tmp_path, monkeypatch):
    monkeypatch.setenv('HF_HUB_DISABLE_XET', '1')
    monkeypatch.setattr(storage, 'import_module', lambda _: NS(HF_HUB_DISABLE_XET=False))
    assert 'xet_storage_bound_not_verified' in storage.audit_storage(
        inventory(), tmp_path / 'cache', tmp_path / 'out')['errors']


def test_factory_routes_same_explicit_cache_without_loading(tmp_path, monkeypatch):
    from src.factory import build_pipeline, PipelineConfig
    from src.image_generator import sdxl_generator
    captured = []
    monkeypatch.setattr(sdxl_generator, 'SDXLImageGenerator', lambda config: captured.append(config) or object())
    def loader(**kwargs): pytest.fail('Factory must stay lazy')
    build_pipeline(PipelineConfig(story_backend='qwen', image_backend='sdxl',
        story_device='cuda:0', image_device='cuda:1', cache_dir=tmp_path / 'hf',
        output_dir=tmp_path / 'out'), qwen_loader=loader)
    assert captured[0].cache_dir == str(tmp_path / 'hf')


def test_real_cli_storage_failure_stops_before_factory_or_download(tmp_path, monkeypatch):
    models = inventory()
    monkeypatch.setattr(harness, 'validate_plan', lambda *_: {
        'gpu_execution_approved': True, 'rights_confirmed': True, 'expected_packages': {}})
    monkeypatch.setattr(harness.metadata, 'version', lambda _: 'synthetic')
    monkeypatch.setattr(harness, 'import_module', lambda _: NS(cuda=NS(is_available=lambda: True,
        device_count=lambda: 2, get_device_properties=lambda _: NS(name='Tesla T4', total_memory=1))))
    monkeypatch.setitem(sys.modules, 'huggingface_hub', NS(HfApi=lambda: NS(model_info=lambda model_id, **kw:
        models['qwen' if model_id == storage.MODELS['qwen'][0] else 'sdxl'])))
    monkeypatch.setattr(storage, 'audit_storage', lambda *_: {'ready': False, 'errors': ['storage_evidence_incomplete']})
    monkeypatch.setattr(harness, 'execute', lambda *_: pytest.fail('No factory/download allowed'))
    assert harness.main(['--output-root', str(tmp_path), '--plan', 'synthetic.json',
        '--plan-sha256', '0'*64, '--check-model-access', '--execute-approved']) == 2
    outcome = json.loads(next(tmp_path.glob('*/outcome.json')).read_text())
    assert outcome['gpu_e2e_pass'] is False


def test_empty_gradio_temp_matches_real_production_default(tmp_path, monkeypatch):
    from gradio.utils import get_upload_folder
    monkeypatch.setenv('GRADIO_TEMP_DIR', '')
    monkeypatch.setattr(storage, 'import_module', lambda _: NS(HF_HUB_DISABLE_XET=True))
    monkeypatch.setattr(storage.shutil, 'disk_usage', lambda _: NS(free=40 * storage.GIB))
    report = storage.audit_storage(inventory(), tmp_path / 'cache', tmp_path / 'out')
    assert report['ready']
    assert report['targets']['gradio_temp']['path'] == str(Path(get_upload_folder()).resolve())


@pytest.mark.parametrize('early_flag', ['1', '0'])
def test_real_hub_flag_is_frozen_at_import_time_in_CPU_subprocess(early_flag):
    import os
    import subprocess
    env = dict(os.environ, HF_HUB_DISABLE_XET=early_flag,
               GRADIO_ANALYTICS_ENABLED='False', HF_HUB_OFFLINE='1')
    code = '''
import json, os, sys
import huggingface_hub.constants as constants
before = constants.HF_HUB_DISABLE_XET
os.environ['HF_HUB_DISABLE_XET'] = '1'
print(json.dumps({'before': before, 'after': constants.HF_HUB_DISABLE_XET,
                  'GPU_libraries': [m for m in ('torch','transformers','diffusers') if m in sys.modules]}))
'''
    result = subprocess.run([sys.executable, '-c', code], env=env, check=True,
                            capture_output=True, text=True, timeout=30)
    values = json.loads(result.stdout)
    assert values['before'] is (early_flag == '1')
    assert values['after'] is values['before']
    assert values['GPU_libraries'] == []


def test_actual_gradio_and_python_temp_paths_are_audited(tmp_path, monkeypatch):
    from gradio.utils import get_upload_folder
    import tempfile
    target = tmp_path / 'gradio_uploads'
    monkeypatch.setenv('GRADIO_TEMP_DIR', str(target))
    monkeypatch.setattr(storage, 'import_module', lambda _: NS(HF_HUB_DISABLE_XET=True))
    monkeypatch.setattr(storage.shutil, 'disk_usage', lambda _: NS(free=40 * storage.GIB))
    report = storage.audit_storage(inventory(), tmp_path / 'cache', tmp_path / 'out')
    assert report['ready']
    assert report['targets']['gradio_temp']['path'] == str(Path(get_upload_folder()).resolve())
    assert report['targets']['temp']['path'] == str(Path(tempfile.gettempdir()).resolve())
    assert report['render_target']['path'] == str(tmp_path / 'out' / 'render')
    assert not target.exists() and not (tmp_path / 'cache').exists()


def test_output_and_render_mount_difference_is_not_silently_excluded(tmp_path, monkeypatch):
    original = storage.probe_target
    def probe(path):
        observed = original(path)
        if Path(path).name == 'render': observed['st_dev'] += 1
        return observed
    monkeypatch.setattr(storage, 'probe_target', probe)
    monkeypatch.setattr(storage, 'import_module', lambda _: NS(HF_HUB_DISABLE_XET=True))
    report = storage.audit_storage(inventory(), tmp_path / 'cache', tmp_path / 'out')
    assert report['status'] == 'BLOCKED' and not report['ready']


def test_new_target_ancestor_is_labeled_as_precheck_not_a_reservation(tmp_path):
    target = tmp_path / 'not_yet_created'
    observed = storage.probe_target(target)
    assert observed['target_exists'] is False
    assert observed['existing_ancestor'] == str(tmp_path)
    assert observed['precheck_only'] is True


def test_factory_Qwen_and_SDXL_cache_paths_match_harness_observation(tmp_path, monkeypatch):
    from src.factory import build_pipeline, PipelineConfig
    from src.story_generator import qwen_backend
    from src.image_generator import sdxl_generator
    captured = {}
    class CaptureQwen(qwen_backend.QwenStoryBackend):
        def __init__(self, **kwargs):
            captured['qwen'] = kwargs['cache_dir']
            super().__init__(**kwargs)
    monkeypatch.setattr(qwen_backend, 'QwenStoryBackend', CaptureQwen)
    monkeypatch.setattr(sdxl_generator, 'SDXLImageGenerator',
                        lambda config: captured.update(sdxl=str(config.cache_dir)) or object())
    def forbidden_loader(**kwargs): pytest.fail('No loading during factory build')
    config = PipelineConfig(story_backend='qwen', image_backend='sdxl', story_device='cuda:0',
        image_device='cuda:1', cache_dir=str(harness.MODEL_CACHE_DIR), output_dir=tmp_path / 'render')
    build_pipeline(config, qwen_loader=forbidden_loader)
    assert captured['qwen'] == captured['sdxl'] == str(harness.MODEL_CACHE_DIR)


@pytest.mark.parametrize('role', ['qwen_cache', 'sdxl_cache', 'output', 'temp', 'gradio_temp'])
def test_actual_insufficient_target_blocks_real_cli_before_download(tmp_path, monkeypatch, role):
    monkeypatch.setattr(harness, 'MODEL_CACHE_DIR', tmp_path / 'cache')
    from gradio.utils import get_upload_folder  # Load real CPU package before synthetic Hub injection.
    models = inventory()
    versions = {name: 'synthetic' for name in harness.PACKAGES}
    monkeypatch.setattr(harness, 'validate_plan', lambda *_: {
        'gpu_execution_approved': True, 'rights_confirmed': True, 'expected_packages': versions})
    monkeypatch.setattr(harness.metadata, 'version', lambda _: 'synthetic')
    monkeypatch.setattr(harness.shutil, 'disk_usage', lambda _: NS(free=40 * storage.GIB))
    monkeypatch.setattr(harness, 'import_module', lambda _: NS(cuda=NS(is_available=lambda: True,
        device_count=lambda: 2, get_device_properties=lambda _: NS(name='Tesla T4', total_memory=1))))
    monkeypatch.setitem(sys.modules, 'huggingface_hub', NS(HfApi=lambda: NS(model_info=lambda model_id, **kw:
        models['qwen' if model_id == storage.MODELS['qwen'][0] else 'sdxl'])))
    monkeypatch.setattr(storage, 'import_module', lambda _: NS(HF_HUB_DISABLE_XET=True))
    original = storage.evaluate_storage
    def constrained(probes, sizes, *, xet_disabled):
        probes = deepcopy(probes)
        probes[role].update(st_dev=999999, free_bytes=1)
        return original(probes, sizes, xet_disabled=xet_disabled)
    monkeypatch.setattr(storage, 'evaluate_storage', constrained)
    monkeypatch.setattr(harness, 'execute', lambda *_: pytest.fail('No factory/download allowed'))
    assert harness.main(['--output-root', str(tmp_path), '--plan', 'synthetic.json',
        '--plan-sha256', '0'*64, '--check-model-access', '--execute-approved']) == 2
    audit = json.loads(next(tmp_path.glob('*/runtime_audit.json')).read_text())
    assert audit['errors'] == ['insufficient_storage_on_target_filesystem']
    assert audit['storage_audit']['status'] == 'BLOCKED'
