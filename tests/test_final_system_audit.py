"""Synthetic CPU regression only; no SDXL/Qwen weights or model-quality evidence."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

import app
from src.configuration import PipelineConfig
from src.factory import build_pipeline
from src.image_generator.image_generator import MockImageGenerator
from src.image_generator.schemas import ScenePrompt
from src.image_generator.sdxl_generator import SDXLConfig, SDXLImageGenerator, ImageGenerationError
from src.story_generator.repair import BoundedRepairController
from test_qwen_repair_backend import factory as runtime_factory


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setenv('GRADIO_ANALYTICS_ENABLED', 'False')
    def forbidden(*args, **kwargs):
        raise AssertionError('Network is forbidden in synthetic CPU tests')
    monkeypatch.setattr(socket, 'getaddrinfo', forbidden)
    monkeypatch.setattr(socket.socket, 'connect', forbidden)


@pytest.fixture
def payload():
    return {'summary': 'Một người gieo hạt, tưới cây rồi thu hoạch.', 'characters': [],
            'scenes': [{'index': i, 'caption_vi': f'Cảnh tổng hợp {i}.',
                        'image_prompt_en': f'Synthetic garden scene {i}.', 'characters': []}
                       for i in range(1, 5)]}


def receipt_for(path):
    """Synthetic receipt for parser tests, never evidence of SDXL inference or human approval."""
    receipt = {'schema_version': '1', 'image_backend': 'sdxl',
               'model_id': 'synthetic/cpu_fixture', 'model_revision': 'a' * 40,
               'source_commit': 'b' * 40, 'source_run_id': 'synthetic_cpu_test_only',
               'comic_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
               'usage_permission': 'approved_internal_use', 'approved_by': 'synthetic_test_fixture'}
    path.with_name('provenance.json').write_text(json.dumps(receipt), encoding='utf-8')
    return receipt


def offline_png(tmp_path):
    path = tmp_path / 'synthetic_case' / 'comic.png'
    path.parent.mkdir()
    Image.new('RGB', (64, 64), 'white').save(path)
    return path


@pytest.mark.parametrize('left,right', [('cuda:0', 'cuda:00'), ('cuda:01', 'cuda:1'), ('cuda:001', 'cuda:01')])
def test_same_physical_gpu_aliases_rejected(left, right):
    with pytest.raises(ValueError, match='hai GPU'):
        PipelineConfig(story_backend='qwen', story_device=left, image_backend='sdxl', image_device=right)


@pytest.mark.parametrize('story,image', [('cuda:-1','cuda:0'), ('cuda:x','cuda:1'), ('cuda','cuda:1'),
                                        ('cpu','cuda:1'), ('cuda:0','cuda:00')])
def test_runtime_rejects_invalid_devices_before_torch_import(monkeypatch, story, image):
    monkeypatch.setitem(sys.modules, 'torch', None)
    with pytest.raises(ValueError):
        app.validate_real_runtime(story, image)


def test_real_runtime_requires_torch(monkeypatch):
    monkeypatch.setitem(sys.modules, 'torch', None)
    with pytest.raises(RuntimeError, match='PyTorch'):
        app.validate_real_runtime('cuda:0', 'cuda:1')


def test_valid_two_gpu_guard_and_invalid_index(monkeypatch):
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=SimpleNamespace(
        is_available=lambda: True, device_count=lambda: 2)))
    app.validate_real_runtime('cuda:0', 'cuda:1')
    with pytest.raises(RuntimeError, match='Không đủ GPU'):
        app.validate_real_runtime('cuda:0', 'cuda:2')


def test_sdxl_missing_device_stops_before_download(monkeypatch):
    from src.image_generator.sdxl_generator import _load_pipeline
    download = Mock(side_effect=AssertionError('Must not download'))
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=SimpleNamespace(
        is_available=lambda: True, device_count=lambda: 1)))
    monkeypatch.setitem(sys.modules, 'diffusers', SimpleNamespace(
        AutoPipelineForText2Image=object, DPMSolverMultistepScheduler=object))
    monkeypatch.setitem(sys.modules, 'huggingface_hub', SimpleNamespace(snapshot_download=download))
    with pytest.raises(ImageGenerationError, match='không tồn tại'):
        _load_pipeline(SDXLConfig(device='cuda:1'))
    download.assert_not_called()


@pytest.mark.parametrize('prompt', [ScenePrompt(0,'x','',()), ScenePrompt(True,'x','',()),
                                   ScenePrompt(1,' ','',()), ScenePrompt(1,'x',None,()),
                                   ScenePrompt(1,'\ud800','',())])
def test_direct_sdxl_invalid_prompt_never_loads(prompt):
    loader = Mock()
    backend = SDXLImageGenerator(pipeline_loader=loader)
    with pytest.raises(ValueError):
        backend.generate(prompt,43)
    loader.assert_not_called()


def test_selected_sdxl_cannot_be_overridden_with_mock(tmp_path):
    with pytest.raises(ValueError, match='không thay bằng mock'):
        build_pipeline(PipelineConfig(image_backend='sdxl', image_device='cuda:0', output_dir=tmp_path),
                       image_backend=MockImageGenerator())


def test_offline_missing_provenance_is_not_sdxl_evidence(tmp_path):
    path = offline_png(tmp_path)
    with pytest.raises(ValueError, match='provenance'):
        app.discover_offline_comics(tmp_path, require_provenance=True)
    with pytest.raises(ValueError, match='provenance'):
        app.create_offline_viewer({'synthetic_case': path})


@pytest.mark.parametrize('mutation', ['hash', 'permission', 'backend', 'revision', 'blank', 'duplicate', 'symlink'])
def test_invalid_offline_receipt_rejected_without_exposing_values(tmp_path, mutation):
    path = offline_png(tmp_path)
    data = receipt_for(path)
    receipt = path.with_name('provenance.json')
    if mutation == 'hash': data['comic_sha256'] = '0'*64
    if mutation == 'permission': data['usage_permission'] = 'pending'
    if mutation == 'backend': data['image_backend'] = 'mock'
    if mutation == 'revision': data['model_revision'] = 'main'
    if mutation == 'blank': data['approved_by'] = ' '
    data['source_run_id'] = 'PRIVATE_VALUE_DO_NOT_DISPLAY'
    receipt.write_text(json.dumps(data), encoding='utf-8')
    if mutation == 'duplicate':
        receipt.write_text('{"schema_version":"1","schema_version":"1"}', encoding='utf-8')
    if mutation == 'symlink':
        other = tmp_path / 'receipt.json'; other.write_bytes(receipt.read_bytes())
        receipt.unlink(); receipt.symlink_to(other)
    with pytest.raises(ValueError, match='provenance') as caught:
        app.validate_offline_provenance(path)
    assert 'PRIVATE_VALUE' not in str(caught.value)
    assert str(tmp_path) not in str(caught.value)


def test_offline_existing_synthetic_png_and_download_callback(tmp_path, monkeypatch):
    path = offline_png(tmp_path);receipt_for(path)
    previews = app.discover_offline_comics(tmp_path, require_provenance=True)
    monkeypatch.setattr(app, 'build_pipeline', Mock(side_effect=AssertionError('No inference')))
    viewer = app.create_offline_viewer(previews)
    choose = next(fn.fn for fn in viewer.fns.values() if fn.fn.__name__ == 'choose')
    assert choose('synthetic_case') == (str(path), str(path))
    path.write_bytes(b'not a PNG anymore')
    with pytest.raises(ValueError, match='provenance'):
        choose('synthetic_case')


def test_offline_rejects_external_symlink(tmp_path):
    outside = tmp_path / 'external.png'
    Image.new('RGB',(16,16),'white').save(outside)
    album = tmp_path / 'album';album.mkdir()
    (album/'comic.png').symlink_to(outside)
    with pytest.raises(ValueError, match='Chưa có'):
        app.discover_offline_comics(tmp_path)


def test_remote_share_is_explicit_and_authenticated(tmp_path):
    assert app.launch_kwargs(7860,tmp_path)['share'] is False
    assert app.launch_kwargs(7860,tmp_path)['server_name'] == '127.0.0.1'
    with pytest.raises(ValueError, match='authentication'):
        app.launch_kwargs(7860,tmp_path,share=True)
    args = app.launch_kwargs(7860,tmp_path,share=True,auth=('synthetic','not_a_real_password'))
    assert args['share'] is True and args['auth'][0] == 'synthetic'


def test_share_missing_credentials_does_not_build_pipeline(monkeypatch):
    monkeypatch.delenv('COMIC_UI_USER', raising=False)
    monkeypatch.delenv('COMIC_UI_PASSWORD', raising=False)
    factory = Mock();monkeypatch.setattr(app,'build_pipeline',factory)
    with pytest.raises(SystemExit, match='Secrets'):
        app.main(['--demo','--share'])
    factory.assert_not_called()


def test_ui_rejects_non_png_and_hidden_mock_result(tmp_path):
    pipeline = build_pipeline(PipelineConfig(output_dir=tmp_path))
    result = pipeline.generate(app.load_example_summary())
    with pytest.raises(ValueError, match='backend'):
        app._validate_result(result, expected_image_backend='sdxl')
    result.comic_path.write_text('not PNG', encoding='utf-8')
    out = app.run_generation(SimpleNamespace(generate=lambda summary: result), app.load_example_summary())
    assert not out.ok and out.comic_path is None


def test_ui_does_not_display_arbitrary_backend_params(tmp_path):
    result = build_pipeline(PipelineConfig(output_dir=tmp_path)).generate(app.load_example_summary())
    for image in result.images:
        image.params['credential'] = 'SENSITIVE_TEST_MARKER'
        image.params['cache_dir'] = '/private/cache'
    out = app.run_generation(SimpleNamespace(generate=lambda summary: result), app.load_example_summary())
    assert out.ok and 'SENSITIVE_TEST_MARKER' not in out.run_info and '/private' not in out.run_info


@pytest.mark.parametrize('scenario', ['initial', 'repair', 'second', 'exhausted', 'qwen_failure', 'sdxl_failure', 'save_failure'])
def test_real_factory_path_with_injected_cpu_runtimes(tmp_path, monkeypatch, payload, runtime_factory, scenario):
    good = json.dumps(payload, ensure_ascii=False)
    scripts = {'initial':[good], 'repair':['bad JSON',good], 'second':['bad','bad again',good],
               'exhausted':['bad']*3, 'qwen_failure':[RuntimeError('synthetic Qwen failure')],
               'sdxl_failure':[good], 'save_failure':[good]}
    rig = runtime_factory(*scripts[scenario])
    seen=[]
    class Controller(BoundedRepairController):
        def generate(self,summary):
            result=super().generate(summary);seen.append(result);return result
    monkeypatch.setattr('src.factory.BoundedRepairController',Controller)
    calls=[]; loads=[]
    def fake_sdxl(**kwargs):
        calls.append(kwargs)
        if scenario=='sdxl_failure': raise RuntimeError('synthetic SDXL failure')
        return SimpleNamespace(images=[Image.effect_noise((256,256),60).convert('RGB')])
    def image_loader(config):
        loads.append(config);return fake_sdxl
    images=SDXLImageGenerator(SDXLConfig(device='cuda:1',height=256,width=256),
                              pipeline_loader=image_loader, generator_factory=lambda device,seed:(device,seed))
    render=None
    if scenario=='save_failure':
        from src.comic_renderer.renderer import ComicRenderer
        render=ComicRenderer();render.save=Mock(side_effect=OSError('synthetic save failure'))
    config=PipelineConfig(story_backend='qwen',story_device='cuda:0',image_backend='sdxl',
                          image_device='cuda:1',output_dir=tmp_path)
    pipeline=build_pipeline(config,qwen_loader=rig.loader,image_backend=images,renderer_backend=render)
    assert not rig.load_calls and not loads  # Lazy construction.
    ui=app.create_demo(pipeline,demo_mode=False)
    click=next(fn for fn in ui.fns.values() if fn.fn.__name__=='on_click')
    assert click.concurrency_limit==1
    outputs=list(click.fn(payload['summary']))
    assert len(outputs)==2 and 'Đang tạo' in outputs[0][0]
    succeeded=scenario in {'initial','repair','second'}
    assert ('Hoàn thành' in outputs[-1][0])==succeeded
    assert len(rig.load_calls)==1
    assert len(rig.model.calls)==len(scripts[scenario])
    assert len(seen)==1
    if scenario in {'exhausted','qwen_failure'}:
        assert not calls and not loads
        assert seen[0].status in {'budget_exhausted','backend_failure'}
    else:
        assert len(loads)==1 and len(calls)==(1 if scenario=='sdxl_failure' else 4)
    if succeeded:
        assert seen[0].status==('accepted_initial' if scenario=='initial' else 'accepted_after_repair')
        path=Path(outputs[-1][2]);assert outputs[-1][3]==str(path)
        with Image.open(path) as comic:
            assert comic.format=='PNG' and comic.size==(1060,1320);comic.verify()
        assert len(list(path.parent.glob('panel_*.png')))==4
        assert [kw['generator'] for kw in calls]==[('cuda:1',i) for i in (43,44,45,46)]
        assert 'story=qwen; image=sdxl' in outputs[-1][-1]
        for attempt in seen[0].attempts:
            assert attempt.backend_metadata['execution_mode']=='injected'
            assert attempt.backend_metadata['generation_latency_seconds'] is None
    else:
        assert outputs[-1][2] is None and outputs[-1][3] is None
        assert not list(tmp_path.rglob('comic.png'))


def test_default_sdxl_loader_uses_only_pinned_safe_snapshot(monkeypatch):
    from src.image_generator import sdxl_generator as mod
    snapshot=Mock(return_value='/synthetic/cpu_snapshot')
    pipeline=Mock()
    pipeline.scheduler=SimpleNamespace(config={'synthetic':'scheduler'})
    pipeline.to.return_value=pipeline
    pretrained=Mock(return_value=pipeline)
    scheduler=SimpleNamespace(from_config=Mock(return_value='synthetic_DPM'))
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(float16='synthetic_fp16',cuda=SimpleNamespace(
        is_available=lambda:True,device_count=lambda:2)))
    monkeypatch.setitem(sys.modules,'diffusers',SimpleNamespace(
        AutoPipelineForText2Image=SimpleNamespace(from_pretrained=pretrained),
        DPMSolverMultistepScheduler=scheduler))
    monkeypatch.setitem(sys.modules,'huggingface_hub',SimpleNamespace(snapshot_download=snapshot))
    config=SDXLConfig(device='cuda:1')
    assert mod._load_pipeline(config) is pipeline
    assert snapshot.call_args.kwargs['revision']==mod.DEFAULT_REVISION
    assert snapshot.call_args.kwargs['allow_patterns']==list(mod.ALLOW_PATTERNS)
    assert pretrained.call_args.kwargs=={'dtype':'synthetic_fp16','variant':'fp16',
                                         'use_safetensors':True,'local_files_only':True}
    pipeline.to.assert_called_once_with('cuda:1')
