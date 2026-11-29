"""Synthetic CPU fixtures for the evidence harness, never model-quality evidence."""
import json
from pathlib import Path
import sys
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
    names={'app.py','scripts/real_e2e_smoke.py','src/factory.py','src/configuration.py',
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


def _fake_siblings(role):
    if role=='qwen':
        return [
            SimpleNamespace(rfilename='config.json',size=661),
            SimpleNamespace(rfilename='generation_config.json',size=242),
            SimpleNamespace(rfilename='merges.txt',size=1671839),
            SimpleNamespace(rfilename='model-00001-of-00002.safetensors',size=3968658944),
            SimpleNamespace(rfilename='model-00002-of-00002.safetensors',size=2203268048),
            SimpleNamespace(rfilename='model.safetensors.index.json',size=35581),
            SimpleNamespace(rfilename='tokenizer.json',size=7031645),
            SimpleNamespace(rfilename='tokenizer_config.json',size=7305),
            SimpleNamespace(rfilename='vocab.json',size=2776833),
            SimpleNamespace(rfilename='README.md',size=4930),
        ]
    return [
        SimpleNamespace(rfilename='DreamShaperXL_Turbo_v2.safetensors',size=6939220250),
        SimpleNamespace(rfilename='model_index.json',size=671),
        SimpleNamespace(rfilename='scheduler/scheduler_config.json',size=558),
        SimpleNamespace(rfilename='text_encoder/config.json',size=560),
        SimpleNamespace(rfilename='text_encoder/model.fp16.safetensors',size=246144152),
        SimpleNamespace(rfilename='text_encoder_2/config.json',size=570),
        SimpleNamespace(rfilename='text_encoder_2/model.fp16.safetensors',size=1389382176),
        SimpleNamespace(rfilename='tokenizer/merges.txt',size=524619),
        SimpleNamespace(rfilename='tokenizer/special_tokens_map.json',size=588),
        SimpleNamespace(rfilename='tokenizer/tokenizer_config.json',size=705),
        SimpleNamespace(rfilename='tokenizer/vocab.json',size=1059962),
        SimpleNamespace(rfilename='tokenizer_2/merges.txt',size=524619),
        SimpleNamespace(rfilename='tokenizer_2/special_tokens_map.json',size=462),
        SimpleNamespace(rfilename='tokenizer_2/tokenizer_config.json',size=856),
        SimpleNamespace(rfilename='tokenizer_2/vocab.json',size=1059962),
        SimpleNamespace(rfilename='unet/config.json',size=1773),
        SimpleNamespace(rfilename='unet/diffusion_pytorch_model.fp16.safetensors',size=5135149760),
        SimpleNamespace(rfilename='unet/diffusion_pytorch_model.safetensors',size=10270077736),
        SimpleNamespace(rfilename='vae/config.json',size=602),
        SimpleNamespace(rfilename='vae/diffusion_pytorch_model.fp16.safetensors',size=167335342),
    ]


def _setup_runtime_mocks(monkeypatch, *, free_by_prefix=None, default_free=40*1024**3,
                         qwen_siblings=None, sdxl_siblings=None, xet_version=None):
    from importlib import metadata as std_metadata
    def fake_version(name):
        if name=='hf_xet':
            if xet_version is None:
                raise std_metadata.PackageNotFoundError(name)
            return xet_version
        return 'synthetic_version'
    monkeypatch.setattr(harness.metadata,'version',fake_version)
    def fake_disk_usage(path):
        text=str(path)
        if free_by_prefix:
            for prefix,value in free_by_prefix.items():
                if text.startswith(prefix):
                    return SimpleNamespace(free=value)
        return SimpleNamespace(free=default_free)
    monkeypatch.setattr(harness.shutil,'disk_usage',fake_disk_usage)
    def imported(name):
        if name=='torch':return SimpleNamespace(cuda=SimpleNamespace(is_available=lambda:True,
          device_count=lambda:2,get_device_properties=lambda i:SimpleNamespace(name='Tesla T4',total_memory=15*1024**3)))
        return object()
    monkeypatch.setattr(harness,'import_module',imported)
    def fake_model_info(model_id,revision,files_metadata=False):
        role='qwen' if model_id==harness.MODELS['qwen'][0] else 'sdxl'
        sibs=_fake_siblings(role) if role=='qwen' and qwen_siblings is None else qwen_siblings if role=='qwen' else (_fake_siblings('sdxl') if sdxl_siblings is None else sdxl_siblings)
        return SimpleNamespace(sha=revision,siblings=sibs)
    monkeypatch.setitem(sys.modules,'huggingface_hub',SimpleNamespace(HfApi=lambda:SimpleNamespace(model_info=fake_model_info)))
    return {k:'synthetic_version' for k in harness.PACKAGES}


def test_runtime_audit_can_check_two_gpus_and_models_without_loading_weights(monkeypatch,tmp_path):
    versions=_setup_runtime_mocks(monkeypatch)
    audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                cache_dir=tmp_path/'hf_cache',output_root=tmp_path/'out',probe_dir=tmp_path)
    assert audit['ready_for_inference'] and len(audit['gpu'])==2
    assert audit['storage_audit']['status']=='PASS'
    audit=harness.runtime_audit(model_access=True,expected_packages={},
                                cache_dir=tmp_path/'hf_cache',output_root=tmp_path/'out',probe_dir=tmp_path)
    assert not audit['ready_for_inference'] and 'dependency_freeze_missing_or_drift' in audit['errors']


def test_storage_budget_passes_kaggle_19_5_gib_when_unified_symlinked_no_xet(monkeypatch,tmp_path):
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1')
    versions=_setup_runtime_mocks(monkeypatch,default_free=20936192000)
    audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                cache_dir=tmp_path/'hf_cache',output_root=tmp_path/'out',
                                temp_dir=tmp_path/'tmp',probe_dir=tmp_path)
    assert audit['ready_for_inference']
    assert audit['storage_audit']['status']=='PASS'
    fs=audit['storage_audit']['filesystems'][0]
    assert fs['symlinks_verified'] is True
    assert fs['model_download_bytes']==13124639035
    assert fs['surplus_bytes']>3*1024**3


def test_storage_budget_fails_when_disk_insufficient(monkeypatch,tmp_path):
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1')
    versions=_setup_runtime_mocks(monkeypatch,default_free=14*1024**3)
    audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                cache_dir=tmp_path/'hf_cache',output_root=tmp_path/'out',probe_dir=tmp_path)
    assert not audit['ready_for_inference']
    assert 'insufficient_disk_for_storage_budget' in audit['errors']


@pytest.mark.parametrize('bad_case',['no_model_access','missing_siblings','none_size','zero_size','bool_size','missing_required_file'])
def test_storage_budget_fails_closed_when_metadata_incomplete(monkeypatch,tmp_path,bad_case):
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1')
    if bad_case=='no_model_access':
        versions=_setup_runtime_mocks(monkeypatch)
        audit=harness.runtime_audit(model_access=False,expected_packages=versions,
                                    cache_dir=tmp_path/'hf_cache',output_root=tmp_path/'out',probe_dir=tmp_path)
        assert not audit['ready_for_inference']
        assert 'storage_metadata_incomplete' in audit['errors']
        return
    sibs=_fake_siblings('qwen')
    if bad_case=='missing_siblings':sibs=[]
    if bad_case=='none_size':sibs[3]=SimpleNamespace(rfilename='model-00001-of-00002.safetensors',size=None)
    if bad_case=='zero_size':sibs[3]=SimpleNamespace(rfilename='model-00001-of-00002.safetensors',size=0)
    if bad_case=='bool_size':sibs[3]=SimpleNamespace(rfilename='model-00001-of-00002.safetensors',size=True)
    if bad_case=='missing_required_file':sibs=[s for s in sibs if not s.rfilename.endswith('.safetensors')]
    versions=_setup_runtime_mocks(monkeypatch,qwen_siblings=sibs)
    audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                cache_dir=tmp_path/'hf_cache',output_root=tmp_path/'out',probe_dir=tmp_path)
    assert not audit['ready_for_inference']
    assert 'storage_metadata_incomplete' in audit['errors']


def _populate_cache_file(cache_dir,model_id,revision,relpath,size_bytes,*,use_symlink=True,blob_name='blob'):
    repo_cache=cache_dir/f"models--{model_id.replace('/','--')}"
    blobs=repo_cache/'blobs';blobs.mkdir(parents=True,exist_ok=True)
    snap=repo_cache/'snapshots'/revision/relpath;snap.parent.mkdir(parents=True,exist_ok=True)
    if use_symlink:
        blob=blobs/f"{blob_name}_{relpath.replace('/','_')}"
        blob.write_bytes(b'x'*size_bytes)
        snap.symlink_to(blob)
    else:
        snap.write_bytes(b'x'*size_bytes)


def test_storage_budget_accounts_for_warm_and_partial_cache(monkeypatch,tmp_path):
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1')
    # Small synthetic model sizes so we can materialize real files in tmp_path without disk bloat.
    q_sibs=[
        SimpleNamespace(rfilename='config.json',size=10),
        SimpleNamespace(rfilename='generation_config.json',size=10),
        SimpleNamespace(rfilename='tokenizer_config.json',size=10),
        SimpleNamespace(rfilename='model.safetensors.index.json',size=10),
        SimpleNamespace(rfilename='model-00001-of-00002.safetensors',size=1000),
    ]
    s_sibs=[SimpleNamespace(rfilename=req,size=100 if req.endswith('.safetensors') else 10) for req in harness.SDXL_REQUIRED_FILES]
    cache=tmp_path/'hf_cache'
    for item in q_sibs:
        _populate_cache_file(cache,harness.MODELS['qwen'][0],harness.MODELS['qwen'][1],item.rfilename,item.size)
    for item in s_sibs:
        _populate_cache_file(cache,harness.MODELS['sdxl'][0],harness.MODELS['sdxl'][1],item.rfilename,item.size)
    versions=_setup_runtime_mocks(monkeypatch,default_free=4*1024**3,qwen_siblings=q_sibs,sdxl_siblings=s_sibs)
    warm=harness.runtime_audit(model_access=True,expected_packages=versions,
                               cache_dir=cache,output_root=tmp_path/'out',probe_dir=tmp_path)
    assert warm['ready_for_inference']
    assert warm['storage_audit']['models']['qwen']['remaining_download_bytes']==0
    assert warm['storage_audit']['models']['sdxl']['remaining_download_bytes']==0
    assert warm['storage_audit']['filesystems'][0]['download_staging_bytes']==0

    # Partial / corrupt cache: corrupt one Qwen file and leave one SDXL file missing, plus an .incomplete blob.
    q_snap=cache/f"models--{harness.MODELS['qwen'][0].replace('/','--')}"/'snapshots'/harness.MODELS['qwen'][1]/'model-00001-of-00002.safetensors'
    q_snap.resolve().write_bytes(b'x'*500)
    s_snap=cache/f"models--{harness.MODELS['sdxl'][0].replace('/','--')}"/'snapshots'/harness.MODELS['sdxl'][1]/'unet/diffusion_pytorch_model.fp16.safetensors'
    s_snap.unlink()
    incomplete=cache/f"models--{harness.MODELS['sdxl'][0].replace('/','--')}"/'blobs'/'abc.incomplete'
    incomplete.write_bytes(b'x'*77)
    partial=harness.runtime_audit(model_access=True,expected_packages=versions,
                                  cache_dir=cache,output_root=tmp_path/'out',probe_dir=tmp_path)
    assert partial['storage_audit']['models']['qwen']['remaining_download_bytes']==1000
    assert partial['storage_audit']['models']['qwen']['corrupt_or_partial_files']==1
    assert partial['storage_audit']['models']['sdxl']['remaining_download_bytes']==100
    assert partial['storage_audit']['models']['sdxl']['incomplete_bytes']==77


def test_storage_budget_detects_duplicate_copies_and_xet_overhead(monkeypatch,tmp_path):
    monkeypatch.delenv('HF_HUB_DISABLE_XET',raising=False)
    cache=tmp_path/'hf_cache'
    # Regular non-symlink snapshot file alongside blobs/ -> non_deduplicated_snapshot_files forces 2x multiplier.
    _populate_cache_file(cache,harness.MODELS['qwen'][0],harness.MODELS['qwen'][1],'config.json',661,use_symlink=False)
    versions=_setup_runtime_mocks(monkeypatch,default_free=20936192000,xet_version='1.8.0')
    monkeypatch.setenv('HF_XET_CACHE',str(tmp_path/'xet_cache'))
    audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                cache_dir=cache,output_root=tmp_path/'out',probe_dir=tmp_path)
    assert not audit['ready_for_inference']
    assert 'insufficient_disk_for_storage_budget' in audit['errors']
    fs=audit['storage_audit']['filesystems'][0]
    assert fs['symlinks_verified'] is False
    assert fs['symlink_verification_reason']=='existing_regular_snapshot_copies'
    assert fs['snapshot_duplication_bytes']>0
    assert fs['xet_cache_bytes']>0


def test_storage_budget_catches_filesystem_mismatch_and_temp_space(monkeypatch,tmp_path):
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1')
    q_dir=tmp_path/'fs_qwen'/'hf_cache';s_dir=tmp_path/'fs_sdxl'/'hf_cache'
    out_dir=tmp_path/'fs_out'/'out';tmp_dir=tmp_path/'fs_tmp'/'tmp'
    for p in (q_dir.parent,s_dir.parent,out_dir.parent,tmp_dir.parent):p.mkdir(parents=True)
    dev_map={str(q_dir.parent):101,str(s_dir.parent):102,str(out_dir.parent):103,str(tmp_dir.parent):104,str(harness.ROOT):100}
    orig_stat=harness._stat
    def fake_stat(path):
        text=str(path)
        for prefix,dev in dev_map.items():
            if text.startswith(prefix):
                return SimpleNamespace(st_dev=dev)
        return orig_stat(path)
    monkeypatch.setattr(harness,'_stat',fake_stat)
    # ROOT has 50 GiB, Qwen FS has 20 GiB, SDXL FS has 20 GiB, Output FS has 10 GiB, but Temp FS has only 200 MiB!
    versions=_setup_runtime_mocks(monkeypatch,free_by_prefix={
        str(harness.ROOT):50*1024**3,str(q_dir.parent):20*1024**3,str(s_dir.parent):20*1024**3,
        str(out_dir.parent):10*1024**3,str(tmp_dir.parent):200*1024**2,
    })
    audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                qwen_cache_dir=q_dir,sdxl_cache_dir=s_dir,
                                output_root=out_dir,temp_dir=tmp_dir)
    assert not audit['ready_for_inference']
    assert 'insufficient_disk_for_storage_budget' in audit['errors']
    assert len(audit['storage_audit']['filesystems'])==4

    # Also catch SDXL FS insufficient even when ROOT + Qwen FS have 50 GiB.
    versions=_setup_runtime_mocks(monkeypatch,free_by_prefix={
        str(harness.ROOT):50*1024**3,str(q_dir.parent):50*1024**3,str(s_dir.parent):4*1024**3,
        str(out_dir.parent):10*1024**3,str(tmp_dir.parent):4*1024**3,
    })
    audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                qwen_cache_dir=q_dir,sdxl_cache_dir=s_dir,
                                output_root=out_dir,temp_dir=tmp_dir)
    assert not audit['ready_for_inference']
    assert 'insufficient_disk_for_storage_budget' in audit['errors']


def test_storage_budget_rejects_unsafe_paths_and_has_no_side_effects(monkeypatch,tmp_path):
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1')
    versions=_setup_runtime_mocks(monkeypatch)
    # 1. Symlinked cache_dir rejected.
    target=tmp_path/'real_target';target.mkdir()
    sym_cache=tmp_path/'sym_cache';sym_cache.symlink_to(target)
    audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                cache_dir=sym_cache,output_root=tmp_path/'out')
    assert 'unsafe_storage_path' in audit['errors']

    # 2. Cache inside Git ROOT rejected.
    audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                cache_dir=harness.ROOT/'outputs'/'bad_cache',output_root=tmp_path/'out')
    assert 'unsafe_storage_path' in audit['errors']

    # 3. Relative traversal / NUL / file path rejected.
    for bad in ('relative/cache',str(tmp_path/'../escape'),str(tmp_path/'bad\x00cache')):
        audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                    cache_dir=bad,output_root=tmp_path/'out')
        assert 'unsafe_storage_path' in audit['errors']

    # 4. Symlink inside snapshot escaping repo cache rejected.
    bad_cache=tmp_path/'escaping_cache'
    outside=tmp_path/'outside.bin';outside.write_bytes(b'x'*661)
    snap=bad_cache/f"models--{harness.MODELS['qwen'][0].replace('/','--')}"/'snapshots'/harness.MODELS['qwen'][1]/'config.json'
    snap.parent.mkdir(parents=True);snap.symlink_to(outside)
    audit=harness.runtime_audit(model_access=True,expected_packages=versions,
                                cache_dir=bad_cache,output_root=tmp_path/'out')
    assert 'unsafe_storage_path' in audit['errors']

    # 5. No side effects: non-existent cache_dir and output_root are NOT created when probe_dir=None.
    missing_cache=tmp_path/'never_created_cache'
    missing_out=tmp_path/'never_created_out'
    harness.runtime_audit(model_access=True,expected_packages=versions,
                          cache_dir=missing_cache,output_root=missing_out,probe_dir=None)
    assert not missing_cache.exists() and not missing_out.exists()


def test_cli_preflight_archives_storage_audit_without_creating_cache_dir(monkeypatch,tmp_path):
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1')
    _setup_runtime_mocks(monkeypatch,default_free=20936192000)
    out_root=tmp_path/'preflight_out'
    cache_dir=tmp_path/'uncreated_hf_cache'
    assert harness.main(['--output-root',str(out_root),'--cache-dir',str(cache_dir),'--check-model-access'])==0
    assert not cache_dir.exists()
    archive=next(out_root.glob('real-e2e-*.zip'))
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        audit=json.loads(z.read('runtime_audit.json'))
        assert audit['ready_for_inference'] is True
        assert audit['storage_audit']['status']=='PASS'
        assert audit['storage_audit']['filesystems'][0]['symlinks_verified'] is True
        assert not any('.symlink_probe' in name for name in z.namelist())


def test_budget_guard_does_not_inflate_actual_invocations(tmp_path):
    from src.factory import PipelineConfig,build_pipeline
    pipeline=build_pipeline(PipelineConfig(output_dir=tmp_path/'render'))
    with harness.observe(tmp_path) as state:
        pipeline.generate(app.load_example_summary())
        with pytest.raises(RuntimeError,match='budget'):
            pipeline.generate(app.load_example_summary())
        assert state['counts']['pipeline']==state['counts']['controller']==1
