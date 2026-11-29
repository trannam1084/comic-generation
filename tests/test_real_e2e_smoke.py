"""Synthetic CPU fixtures for the evidence harness, never model-quality evidence."""
import json
from pathlib import Path
from types import SimpleNamespace
import zipfile

from PIL import Image
import pytest

import app
from scripts import real_e2e_smoke as harness
from src.story_generator.qwen_backend import QwenStoryBackend
from test_qwen_repair_backend import factory as runtime_factory


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv('GRADIO_ANALYTICS_ENABLED','False')


@pytest.fixture
def payload():
    return {'summary':'Một người tưới cây rồi thu hoạch.', 'characters':[],
            'scenes':[{'index':i,'caption_vi':f'Cảnh tổng hợp {i}.',
                       'image_prompt_en':f'Synthetic garden scene {i}.','characters':[]} for i in range(1,5)]}


def direct_ui(pipeline,summary,output_root):
    demo=app.create_demo(pipeline,demo_mode=False)
    fn=next(fn.fn for fn in demo.fns.values() if fn.fn.__name__=='on_click')
    return list(fn(summary))[-1]


@pytest.mark.parametrize('scenario',['initial','repair','second','exhausted','initial_failure','image_failure','transport_failure'])
def test_production_factory_ui_evidence_and_partial_history(monkeypatch,tmp_path,payload,runtime_factory,scenario):
    good=json.dumps(payload,ensure_ascii=False)
    outputs={'initial':[good],'repair':['bad',good],'second':['bad','bad',good],
             'exhausted':['bad']*3,'initial_failure':[RuntimeError('synthetic error')],
             'image_failure':[good],'transport_failure':[]}[scenario]
    rig=runtime_factory(*outputs)
    class InjectedQwen(QwenStoryBackend):
        def __init__(self,**kwargs):super().__init__(**dict(kwargs,loader=rig.loader))
    monkeypatch.setattr('src.story_generator.qwen_backend.QwenStoryBackend',InjectedQwen)
    calls=[]
    def fake_sdxl(**kwargs):
        calls.append(kwargs)
        if scenario=='image_failure':raise RuntimeError('synthetic image error')
        return SimpleNamespace(images=[Image.effect_noise((kwargs['width'],kwargs['height']),60).convert('RGB')])
    monkeypatch.setattr('src.image_generator.sdxl_generator._load_pipeline',lambda config:fake_sdxl)
    monkeypatch.setattr('src.image_generator.sdxl_generator._make_generator',lambda device,seed:(device,seed))
    original=InjectedQwen.generate
    def fail_transport(*args):raise OSError('synthetic transport failure')
    record=harness.execute({'original_summary':payload['summary']},tmp_path,
                           transport=fail_transport if scenario=='transport_failure' else direct_ui)
    assert InjectedQwen.generate is original
    assert record['gpu_e2e_pass'] is False  # Never claim visually accepted GPU evidence.
    assert record['internal_model_generate_count'] is None
    assert record['counts']['pipeline']==(0 if scenario=='transport_failure' else 1)
    assert len(rig.model.calls)==len(outputs)
    if scenario in {'initial','repair','second'}:
        assert record['gpu_e2e_status']=='awaiting_visual_review'
        assert len(calls)==4
        assert record['counts']['repair']==len(outputs)-1
        controller=harness.read_json(tmp_path/'controller_result.json')
        assert controller['storyboard']==payload
        assert all(attempt['backend_metadata']['generation_latency_seconds'] is None for attempt in controller['attempts'])
        assert len(list((tmp_path/'source_images').glob('*.png')))==4
        archive=harness.create_archive(tmp_path)
        with zipfile.ZipFile(archive) as z:
            sums=json.loads(z.read('checksums.json'))
            assert z.testzip() is None and all(harness.sha(z.read(name))==digest for name,digest in sums.items())
            assert len([name for name in z.namelist() if name.startswith('source_images/') and name.endswith('.png')])==4
        with pytest.raises(FileExistsError):harness.create_archive(tmp_path)
    else:
        assert record['gpu_e2e_status']=='failed'
        assert not list(tmp_path.rglob('comic.png'))
    if scenario in {'exhausted','initial_failure'}:assert not calls


def test_observer_restores_methods_when_caller_raises(tmp_path):
    original=QwenStoryBackend.generate
    with pytest.raises(RuntimeError):
        with harness.observe(tmp_path):raise RuntimeError('synthetic')
    assert QwenStoryBackend.generate is original


@pytest.mark.parametrize('name',['weights.safetensors','raw.log','annotations.json','cache/x.json','env.json'])
def test_archive_rejects_non_whitelisted_members(tmp_path,name):
    path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('synthetic')
    with pytest.raises(ValueError,match='Unexpected'):harness.create_archive(tmp_path)


def test_archive_rejects_symlink_and_secret_pattern(tmp_path):
    p=tmp_path/'outcome.json';p.symlink_to(tmp_path.parent/'outside.json')
    (tmp_path.parent/'outside.json').write_text('{}')
    with pytest.raises(ValueError):harness.create_archive(tmp_path)
    p.unlink();p.write_text(json.dumps({'synthetic_secret':'hf_'+'a'*30}))
    with pytest.raises(ValueError,match='Secret'):harness.create_archive(tmp_path)


def test_default_cli_never_executes_or_loads_models(tmp_path,monkeypatch):
    monkeypatch.setattr(harness,'runtime_audit',lambda **kwargs:{'ready_for_inference':False,'errors':['missing_dependency']})
    monkeypatch.setattr(harness,'execute',lambda *args,**kwargs:pytest.fail('No approval'))
    assert harness.main(['--output-root',str(tmp_path)])==0
    outcome=harness.read_json(next(tmp_path.glob('real-e2e-*/outcome.json')))
    assert outcome['status']=='not_run' and outcome['runtime_ready'] is False


def test_execute_requires_frozen_approval_before_runtime_audit(tmp_path,monkeypatch):
    monkeypatch.setattr(harness,'runtime_audit',lambda **kwargs:pytest.fail('Before approval'))
    assert harness.main(['--output-root',str(tmp_path),'--execute-approved'])==2
    assert not list(tmp_path.rglob('source_images'))


def test_plan_digest_drift_and_duplicate_json_rejected(tmp_path):
    plan=tmp_path/'plan.json';plan.write_text('{"schema_version":"1","schema_version":"1"}')
    with pytest.raises(ValueError,match='checksum'):harness.validate_plan(plan,'0'*64)
    with pytest.raises(ValueError,match='Duplicate'):harness.validate_plan(plan,harness.sha(plan.read_bytes()))


def frozen_plan(payload):
    from src.story_generator.prompts import build_story_messages
    from src.story_generator.repair import RepairFeedback
    from src.story_generator.repair_prompts import build_repair_messages
    from src.storyboard.validator import ValidationIssue
    root=harness.ROOT
    names={'app.py','scripts/storage_preflight.py','scripts/real_e2e_smoke.py','src/factory.py','src/configuration.py',
           'src/pipeline.py','src/pipeline_adapters.py','configs/settings.yaml'}
    names.update(str(p.relative_to(root)) for p in root.glob('requirements*.txt'))
    names.update(str(p.relative_to(root)) for folder in ['src/story_generator','src/storyboard',
                 'src/image_generator','src/comic_renderer','assets/fonts'] for p in (root/folder).rglob('*')
                 if p.is_file() and '__pycache__' not in p.parts)
    messages=build_story_messages(payload['summary'])
    feedback=RepairFeedback(original_summary=payload['summary'],previous_raw_output='{}',attempt_index=1,
       errors=[ValidationIssue(code='INVALID_JSON',severity='error',location=(),message='Preflight only.',evidence={})])
    return {'schema_version':'1','source_commit':harness.source_commit(),
      'source_hashes':{n:harness.sha((root/n).read_bytes()) for n in names},
      'original_summary':payload['summary'],'summary_sha256':harness.sha(payload['summary'].encode()),
      'system_hashes':{'story':harness.sha(messages[0]['content'].encode()),
                       'repair':harness.sha(build_repair_messages(feedback)[0]['content'].encode())},
      'initial_message_sha256':harness.sha(json.dumps(messages,ensure_ascii=False,sort_keys=True).encode()),
      'expected_packages':{},'models':{k:{'id':v[0],'revision':v[1]} for k,v in harness.MODELS.items()},
      'timeout_seconds':1800,'max_retries':2,'base_seed':42,'gpu_execution_approved':False,'rights_confirmed':False}


@pytest.mark.parametrize('mutation',[None,'summary','prompt','source','extra_file','budget_bool','model'])
def test_frozen_plan_validation_before_inference(tmp_path,payload,mutation):
    plan=frozen_plan(payload)
    if mutation=='summary':plan['original_summary']+=' changed'
    if mutation=='prompt':plan['initial_message_sha256']='0'*64
    if mutation=='source':plan['source_hashes']['app.py']='0'*64
    if mutation=='extra_file':plan['source_hashes']['.env']='0'*64
    if mutation=='budget_bool':plan['max_retries']=True
    if mutation=='model':plan['models']['qwen']['revision']='0'*40
    path=tmp_path/'plan.json';harness.write_json(path,plan)
    if mutation:
        with pytest.raises(ValueError):harness.validate_plan(path,harness.sha(path.read_bytes()))
    else:assert harness.validate_plan(path,harness.sha(path.read_bytes()))==plan


def test_runtime_audit_can_check_two_gpus_and_models_without_loading_weights(monkeypatch):
    from types import SimpleNamespace
    import sys
    monkeypatch.setattr(harness.metadata,'version',lambda name:'synthetic_version')
    monkeypatch.setattr(harness.shutil,'disk_usage',lambda path:SimpleNamespace(free=40*1024**3))
    def imported(name):
        if name=='torch':return SimpleNamespace(cuda=SimpleNamespace(is_available=lambda:True,
          device_count=lambda:2,get_device_properties=lambda i:SimpleNamespace(name='Tesla T4',total_memory=15*1024**3)))
        return object()
    monkeypatch.setattr(harness,'import_module',imported)
    monkeypatch.setitem(sys.modules,'huggingface_hub',SimpleNamespace(HfApi=lambda:SimpleNamespace(
       model_info=lambda model_id,revision:SimpleNamespace(sha=revision))))
    versions={k:'synthetic_version' for k in harness.PACKAGES}
    audit=harness.runtime_audit(model_access=True,expected_packages=versions)
    assert audit['ready_for_inference'] and len(audit['gpu'])==2
    audit=harness.runtime_audit(model_access=True,expected_packages={})
    assert not audit['ready_for_inference'] and 'dependency_freeze_missing_or_drift' in audit['errors']


def test_budget_guard_does_not_inflate_actual_invocations(tmp_path):
    from src.factory import PipelineConfig,build_pipeline
    pipeline=build_pipeline(PipelineConfig(output_dir=tmp_path/'render'))
    with harness.observe(tmp_path) as state:
        pipeline.generate(app.load_example_summary())
        with pytest.raises(RuntimeError,match='budget'):
            pipeline.generate(app.load_example_summary())
        assert state['counts']['pipeline']==state['counts']['controller']==1
