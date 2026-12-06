"""CPU doubles verify routing/contracts only, never experimental model quality."""
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

import app
from src.factory import PipelineConfig, build_pipeline
from src.configuration import load_pipeline_config
from src.model_profiles import qwen_model, FLUX_MODEL_ID, FLUX_REVISION
from src.story_generator.qwen_backend import QwenStoryBackend, _load_qwen_4bit_components
from src.image_generator.flux_generator import FluxConfig, FluxImageGenerator, _load_flux
from src.image_generator.schemas import ScenePrompt
from src.image_generator.sdxl_generator import SDXLConfig, SDXLImageGenerator, ImageGenerationError
import src.experimental_runtime as guards
from test_real_run_observation import isolated_ui, payload, records
from test_qwen_repair_backend import factory as runtime_factory


def config(tmp_path, story='qwen7b', image='flux', **kwargs):
    return PipelineConfig(story_backend='qwen', image_backend=image, story_model_profile=story,
        story_device='cuda:0', image_device='cuda:1', output_dir=tmp_path/'comics', **kwargs)


def image_double(image='flux', error=None):
    loads, calls = [], []
    def pipeline(**kwargs):
        calls.append(kwargs)
        if error:
            raise error
        return SimpleNamespace(images=[Image.effect_noise((256, 256), 40).convert('RGB')])
    def loader(cfg):
        loads.append(cfg)
        return pipeline
    settings = (FluxConfig(width=256, height=256) if image=='flux' else
                SDXLConfig(device='cuda:1',width=256,height=256))
    backend = (FluxImageGenerator if image=='flux' else SDXLImageGenerator)(settings,
        pipeline_loader=loader,generator_factory=lambda device,seed:seed)
    return backend,loads,calls


@pytest.mark.parametrize('story', ['qwen3b','qwen7b'])
@pytest.mark.parametrize('image', ['sdxl','flux'])
@pytest.mark.parametrize('repairs', [0,1])
def test_four_profile_pairs_share_runtime_and_production_gates(tmp_path,story,image,repairs):
    p=payload();raw=' \n'+json.dumps(p,ensure_ascii=False)+'\n '
    rig=runtime_factory.__wrapped__()(*(['{bad']*repairs+[raw]))
    backend,loads,calls=image_double(image)
    pipe=build_pipeline(config(tmp_path,story,image),qwen_loader=rig.loader,image_backend=backend)
    assert not loads and not rig.load_calls and not rig.model.calls
    out=app.run_generation(pipe,p['summary'],expected_image_backend=image,record_private_raw=True)
    assert out.ok and len(calls)==4 and len(loads)==1
    data=records()[0]
    assert len(rig.model.calls)==1+repairs and len(rig.load_calls)==1
    assert rig.load_calls[0]['model_id']==qwen_model(story)[0]
    assert rig.load_calls[0]['revision']==qwen_model(story)[1]
    assert rig.model.devices==([] if story=='qwen7b' else ['cuda:0'])
    assert data['controller_status']==('accepted_after_repair' if repairs else 'accepted_initial')
    assert data['attempts'][-1]['raw_output']==raw
    assert len(data['output_provenance']['source_image_pngs'])==4
    assert all(i['execution_mode']=='injected' for i in data['output_provenance']['source_image_pngs'])
    assert all(g['execution_state']=='completed' for g in data['gates'].values())
    assert data['semantic_validity']=='not_checked'
    assert data[f'{image}_scene_calls']==4 and data['configuration']['models']['qwen']['profile']==story
    assert data['attempts'][-1]['backend_metadata']['quantization']==('bnb4' if story=='qwen7b' else 'none')
    assert [c['generator'] for c in calls]==[43,44,45,46]
    assert data['configuration']['initial_prompt_version']=='storyboard-v1.4-character-grounded-001'
    if image=='flux':
        assert all(c['guidance_scale']==0 and c['num_inference_steps']==4 and c['max_sequence_length']==256 for c in calls)
        assert all('negative_prompt' not in c for c in calls)
        assert data['sdxl_scene_calls']==0
        assert data['output_provenance']['images'][0]['parameters']['quantization']=='bnb4'
    else:
        assert all(c['guidance_scale']==2 and c['num_inference_steps']==6 for c in calls)


@pytest.mark.parametrize('allow',[False,True])
@pytest.mark.parametrize('language',['uncertain','unsupported'])
def test_flux_keeps_language_policy_and_recorder(tmp_path,allow,language):
    p=payload();p['characters'][0]['visual']=('A gardener carefully polishes the lacquered chair.' if language=='uncertain' else 'Một người mặc áo xanh.')
    rig=runtime_factory.__wrapped__()(json.dumps(p,ensure_ascii=False))
    backend,loads,calls=image_double()
    pipe=build_pipeline(config(tmp_path),qwen_loader=rig.loader,image_backend=backend,allow_uncertain_language=allow)
    out=app.run_generation(pipe,p['summary'],expected_image_backend='flux')
    permitted=allow and language=='uncertain';d=records()[0]
    assert out.ok is permitted and len(calls)==(4 if permitted else 0)
    assert len(loads)==(1 if permitted else 0) and len(rig.model.calls)==1
    assert d['gates']['language']['status']==('uncertain_advisory' if permitted else language)
    assert d['gates']['language'].get('operator_override',False) is permitted
    assert d['semantic_validity']=='not_checked'


def test_exhausted_controller_never_loads_flux(tmp_path):
    p=payload();rig=runtime_factory.__wrapped__()('bad','bad','bad');backend,loads,calls=image_double()
    pipe=build_pipeline(config(tmp_path),qwen_loader=rig.loader,image_backend=backend)
    assert not app.run_generation(pipe,p['summary'],expected_image_backend='flux').ok
    assert len(rig.model.calls)==3 and not loads and not calls
    assert records()[0]['repair_attempts']==2


@pytest.mark.parametrize('issue',['composite','reference','identity'])
def test_existing_consistency_gates_stop_flux(tmp_path,issue):
    p={'summary':'Một chú cáo đi trong rừng.', 'characters':[{'id':'f','visual':'A fox with orange fur.'}],
       'scenes':[{'index':i,'caption_vi':'Chú cáo đi trong rừng.',
       'image_prompt_en':'A cow walks in a forest.' if issue=='identity' else 'A fox walks in a forest.',
       'characters':[] if issue=='reference' else ['f']} for i in range(1,5)]}
    if issue=='composite':p['characters'].append({'id':'pair','visual':'A fox and a rabbit standing together.'})
    rig=runtime_factory.__wrapped__()(json.dumps(p,ensure_ascii=False));backend,loads,calls=image_double()
    pipe=build_pipeline(config(tmp_path),qwen_loader=rig.loader,image_backend=backend,allow_uncertain_language=True)
    assert not app.run_generation(pipe,p['summary'],expected_image_backend='flux').ok
    assert len(rig.model.calls)==1 and not loads and not calls
    assert records()[0]['gates']['language']['status']=='not_reached'


@pytest.mark.parametrize('values', [
    {'story_model_profile':'qwen9b'}, {'story_quantization':'int8'}, {'story_quantization':True},
    {'image_backend':'flux','image_device':'cpu'}, {'flux_quantization':'int8'},
    {'flux_offload':True}, {'story_device':'cuda:1'}, {'max_retries':3},
])
def test_invalid_experimental_configs_do_not_downgrade(tmp_path,values):
    args=dict(story_backend='qwen',image_backend='flux',story_model_profile='qwen7b',story_device='cuda:0',image_device='cuda:1',output_dir=tmp_path)
    args.update(values)
    with pytest.raises((ValueError,TypeError)):PipelineConfig(**args)


def test_config_defaults_explicit_retry_zero_and_loader_layers(tmp_path):
    assert PipelineConfig().image_backend=='mock' and PipelineConfig().max_retries==0
    c=config(tmp_path,max_retries=0);assert c.max_retries==0 and c.resolved_story_quantization=='bnb4'
    c=load_pipeline_config(environ={'STORY_BACKEND':'qwen','STORY_DEVICE':'cuda:0','IMAGE_BACKEND':'flux','IMAGE_DEVICE':'cuda:1','STORY_MODEL_PROFILE':'qwen7b','FLUX_OFFLOAD':'model'},overrides={'flux_offload':'none'})
    assert c.resolved_flux_offload=='none' and c.max_retries==2
    p=tmp_path/'profiles.yaml';p.write_text('story:\n  backend: qwen\n  model_profile: qwen7b\n  device: cuda:0\nimage:\n  backend: flux\n  device: cuda:1\n',encoding='utf-8')
    assert load_pipeline_config(p).story_model_profile=='qwen7b'
    with pytest.raises(ValueError):PipelineConfig(story_model_profile='qwen7b')
    with pytest.raises(ValueError):PipelineConfig(flux_offload='model')


def test_flux_backend_mismatch_rejected_and_constructor_lazy(tmp_path):
    with pytest.raises(ValueError):build_pipeline(config(tmp_path),image_backend=Mock())
    before={n:n in sys.modules for n in ['torch','diffusers','transformers']}
    pipe=build_pipeline(config(tmp_path))
    assert before=={n:n in sys.modules for n in before}
    assert pipe.provenance['models']['image']['id']==FLUX_MODEL_ID
    pipe.provenance['models']['image']['id']='mutated'
    assert pipe.provenance['models']['image']['id']==FLUX_MODEL_ID


@pytest.mark.parametrize('error', [RuntimeError('OOM synthetic'), ValueError('transport synthetic')])
def test_flux_failure_does_not_fallback_or_retry(tmp_path,error):
    p=payload();rig=runtime_factory.__wrapped__()(json.dumps(p,ensure_ascii=False));backend,loads,calls=image_double(error=error)
    pipe=build_pipeline(config(tmp_path),qwen_loader=rig.loader,image_backend=backend)
    assert not app.run_generation(pipe,p['summary'],expected_image_backend='flux').ok
    assert len(calls)==1 and len(loads)==1 and len(rig.model.calls)==1
    assert records()[0]['flux_scene_calls']==1


def test_flux_batch_validation_precedes_loader_and_blank_images_fail():
    loader=Mock();b=FluxImageGenerator(pipeline_loader=loader)
    with pytest.raises(ValueError):b.generate_all([])
    loader.assert_not_called()
    b=FluxImageGenerator(FluxConfig(width=256,height=256),pipeline_loader=lambda cfg:lambda **kw:SimpleNamespace(images=[Image.new('RGB',(256,256),'black')]),generator_factory=lambda *a:0)
    with pytest.raises(ImageGenerationError):b.generate(ScenePrompt(1,'A fox walks.','',()),43)


@pytest.mark.parametrize('values',[{'guidance_scale':2},{'guidance_scale':True},{'num_inference_steps':6},{'device':'cuda'},{'width':257},{'max_sequence_length':512},{'revision':'main'}])
def test_flux_config_is_schnell_not_sdxl(values):
    with pytest.raises((ValueError,TypeError)):FluxConfig(**values)


@pytest.mark.parametrize('offload',['none','model'])
def test_real_flux_loader_api_with_stub_libraries(monkeypatch,offload):
    calls=[];fp16=object()
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1')
    monkeypatch.setitem(sys.modules,'huggingface_hub.constants',SimpleNamespace(HF_HUB_DISABLE_XET=True))
    monkeypatch.setattr(guards,'check_packages',lambda req:calls.append(('packages',req)))
    monkeypatch.setattr(guards,'check_cuda_device',lambda *a,**kw:calls.append(('gpu',kw)))
    monkeypatch.setattr(guards,'check_download_resources',lambda *a,**kw:calls.append(('storage',kw)))
    class Quant:
        def __init__(self,**kw):self.kw=kw
    class Component:
        @classmethod
        def from_pretrained(cls,repo,**kw):calls.append(('component',repo,kw));return SimpleNamespace(is_loaded_in_4bit=True)
    class Scheduler:pass
    vae=SimpleNamespace(to=Mock(),enable_slicing=Mock(),enable_tiling=Mock())
    pipe=SimpleNamespace(scheduler=Scheduler(),text_encoder=SimpleNamespace(to=Mock()),vae=vae,
        set_progress_bar_config=Mock(),enable_model_cpu_offload=Mock(),to=Mock())
    def load(repo,**kw):calls.append(('pipeline',repo,kw));return pipe
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(float16=fp16))
    monkeypatch.setitem(sys.modules,'diffusers',SimpleNamespace(FluxPipeline=SimpleNamespace(from_pretrained=load),FluxTransformer2DModel=Component,FlowMatchEulerDiscreteScheduler=Scheduler,BitsAndBytesConfig=Quant))
    monkeypatch.setitem(sys.modules,'transformers',SimpleNamespace(T5EncoderModel=Component,BitsAndBytesConfig=Quant))
    assert _load_flux(FluxConfig(cache_dir='/tmp/synthetic-cache',offload=offload)) is pipe
    assert [c[0] for c in calls[:3]]==['packages','gpu','storage']
    phase_budget=calls[2][1]['minimum_cache_gib']*guards.GIB
    # Invariant from pinned metadata, not a claim about runtime peaks.
    assert 70*guards.GIB-15231271888 >= phase_budget
    assert phase_budget-33720953870 > 20*guards.GIB
    assert calls[2][1]['minimum_ram_gib']==(32 if offload=='model' else 24)
    for c in calls[3:]:
        assert c[1]==FLUX_MODEL_ID and c[2]['revision']==FLUX_REVISION and c[2]['torch_dtype'] is fp16
        if c[0]=='component':
            assert c[2]['device_map']=={'':'cuda:1'}
            assert c[2]['quantization_config'].kw['load_in_4bit'] is True
            assert c[2]['quantization_config'].kw['bnb_4bit_compute_dtype'] is fp16
    pipe.to.assert_not_called()
    if offload=='model':pipe.enable_model_cpu_offload.assert_called_once_with(gpu_id=1,device='cuda')
    else:pipe.vae.to.assert_called_once_with('cuda:1');pipe.text_encoder.to.assert_called_once_with('cuda:1')


def test_qwen_nf4_loader_pins_both_model_and_tokenizer(monkeypatch):
    events=[];fp16=object();tokenizer=object();model=Mock()
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1');monkeypatch.setitem(sys.modules,'huggingface_hub.constants',SimpleNamespace(HF_HUB_DISABLE_XET=True))
    monkeypatch.setattr(guards,'check_packages',lambda req:events.append('packages'))
    monkeypatch.setattr(guards,'check_cuda_device',lambda *a,**kw:events.append('gpu'))
    monkeypatch.setattr(guards,'check_download_resources',lambda *a,**kw:events.append('storage'))
    class Quant:
        def __init__(self,**kw):self.kw=kw
    def load_token(repo,**kw):events.append(('token',repo,kw));return tokenizer
    def load_model(repo,**kw):events.append(('model',repo,kw));return model
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(float16=fp16))
    monkeypatch.setitem(sys.modules,'transformers',SimpleNamespace(AutoTokenizer=SimpleNamespace(from_pretrained=load_token),AutoModelForCausalLM=SimpleNamespace(from_pretrained=load_model),BitsAndBytesConfig=Quant))
    mid,rev=qwen_model('qwen7b');_load_qwen_4bit_components(model_id=mid,revision=rev,device='cuda:0',cache_dir='/tmp/synthetic')
    assert events[:3]==['packages','gpu','storage']
    assert events[3][2]['revision']==events[4][2]['revision']==rev
    assert events[4][2]['device_map']=={'':'cuda:0'}
    assert events[4][2]['quantization_config'].kw['bnb_4bit_quant_type']=='nf4'
    model.to.assert_not_called()


def test_runtime_rejects_missing_cuda_insufficient_memory_and_late_xet(monkeypatch):
    cuda=SimpleNamespace(is_available=lambda:False)
    with pytest.raises(RuntimeError):guards.check_cuda_device(SimpleNamespace(cuda=cuda),'cuda:1',12)
    cuda.is_available=lambda:True;cuda.device_count=lambda:2;cuda.mem_get_info=lambda i:(1,2)
    with pytest.raises(RuntimeError):guards.check_cuda_device(SimpleNamespace(cuda=cuda),'cuda:1',12)
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1');monkeypatch.setitem(sys.modules,'huggingface_hub.constants',SimpleNamespace(HF_HUB_DISABLE_XET=False))
    with pytest.raises(RuntimeError,match='Xet'):guards.prepare_hub()


@pytest.mark.parametrize('offload',['none','model'])
def test_flux_resources_fail_closed_before_any_weights(monkeypatch,offload):
    attempted=Mock()
    monkeypatch.setattr(guards,'prepare_hub',lambda:None)
    monkeypatch.setattr(guards,'check_packages',lambda req:{})
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace())
    monkeypatch.setattr(guards,'check_cuda_device',lambda *a,**kw:None)
    def insufficient(*a,**kw):raise RuntimeError('synthetic insufficient disk/RAM')
    monkeypatch.setattr(guards,'check_download_resources',insufficient)
    monkeypatch.setitem(sys.modules,'diffusers',SimpleNamespace(FluxPipeline=SimpleNamespace(from_pretrained=attempted)))
    with pytest.raises(RuntimeError,match='insufficient'):_load_flux(FluxConfig(cache_dir='/tmp/cache',offload=offload))
    attempted.assert_not_called()


def test_download_resource_same_mount_and_reserves(monkeypatch,tmp_path):
    monkeypatch.setattr(guards,'available_ram',lambda:40*guards.GIB)
    monkeypatch.setattr(guards.shutil,'disk_usage',lambda path:SimpleNamespace(free=70*guards.GIB))
    with pytest.raises(RuntimeError):guards.check_download_resources(tmp_path/'cache',minimum_cache_gib=70,minimum_ram_gib=24,output_root=tmp_path/'out')
    monkeypatch.setattr(guards.shutil,'disk_usage',lambda path:SimpleNamespace(free=72*guards.GIB))
    report=guards.check_download_resources(tmp_path/'cache',minimum_cache_gib=70,minimum_ram_gib=24,output_root=tmp_path/'out')
    assert report['required_cache_bytes']==71*guards.GIB
    assert report['cache_st_dev']==report['output_st_dev']
    monkeypatch.setattr(guards,'available_ram',lambda:8*guards.GIB)
    with pytest.raises(RuntimeError):guards.check_download_resources(tmp_path/'cache',minimum_cache_gib=70,minimum_ram_gib=24)
    with pytest.raises(ValueError):guards.check_download_resources(None,minimum_cache_gib=70,minimum_ram_gib=24)


def test_cli_routes_experimental_profiles_explicitly(monkeypatch,tmp_path):
    captured=[]
    def build(**kwargs):captured.append(kwargs);raise RuntimeError('synthetic stop before models')
    monkeypatch.setattr(app,'build_real_pipeline',build)
    with pytest.raises(RuntimeError,match='synthetic stop'):
        app.main(['--real','--story-model-profile','qwen7b','--image-model-profile','flux','--flux-offload','model','--cache-dir',str(tmp_path)])
    assert captured[0]['story_model_profile']=='qwen7b' and captured[0]['image_model_profile']=='flux'
    assert captured[0]['flux_offload']=='model'
    with pytest.raises(SystemExit):app.main(['--demo','--story-model-profile','qwen7b'])


def test_real_ui_labels_flux_and_uses_flux_recorder(tmp_path):
    p=payload();rig=runtime_factory.__wrapped__()(json.dumps(p,ensure_ascii=False));backend,loads,calls=image_double()
    pipe=build_pipeline(config(tmp_path),qwen_loader=rig.loader,image_backend=backend)
    ui=app.create_demo(pipe,demo_mode=False)
    callback=next(fn.fn for fn in ui.fns.values() if fn.fn.__name__=='on_click')
    outputs=list(callback(p['summary']))
    assert 'image=flux' in outputs[-1][-1] and 'Qwen/Qwen2.5-7B-Instruct' in outputs[-1][-1]
    assert len(calls)==4 and records()[0]['flux_scene_calls']==4


def test_download_resource_separate_filesystems_not_double_counted(monkeypatch,tmp_path):
    import os
    cache=tmp_path/'cache';out=tmp_path/'out';cache.mkdir();out.mkdir()
    original=guards.Path.stat
    def stat(path,*args,**kwargs):
        result=original(path,*args,**kwargs)
        if path in (cache,out):
            fields=list(result);fields[2]=11 if path==cache else 22
            return os.stat_result(fields)
        return result
    monkeypatch.setattr(guards.Path,'stat',stat)
    monkeypatch.setattr(guards,'available_ram',lambda:40*guards.GIB)
    monkeypatch.setattr(guards.shutil,'disk_usage',lambda p:SimpleNamespace(free=(70 if p==cache else 1)*guards.GIB))
    r=guards.check_download_resources(cache,minimum_cache_gib=70,minimum_ram_gib=24,output_root=out)
    assert r['required_cache_bytes']==70*guards.GIB and r['cache_st_dev']!=r['output_st_dev']
    monkeypatch.setattr(guards.shutil,'disk_usage',lambda p:SimpleNamespace(free=(70*guards.GIB if p==cache else 1)))
    with pytest.raises(RuntimeError,match='output'):guards.check_download_resources(cache,minimum_cache_gib=70,minimum_ram_gib=24,output_root=out)
