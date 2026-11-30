"""One approved Gradio request through the production real pipeline; no default inference.

Preflight is read-only for packages/hardware/model metadata. Outputs are private,
explicit whitelisted evidence. CPU tests inject runtimes; CLI has no fake-runtime flag.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from functools import wraps
import hashlib
from importlib import import_module, metadata
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import mkdtemp
from time import perf_counter
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PACKAGES = ('torch', 'transformers', 'diffusers', 'accelerate', 'huggingface_hub',
            'safetensors', 'pydantic', 'Pillow', 'gradio', 'gradio_client')
MODELS = {'qwen': ('Qwen/Qwen2.5-3B-Instruct', 'aa8e72537993ba99e69dfaafa59ed015b17504d1'),
          'sdxl': ('Lykon/dreamshaper-xl-v2-turbo', 'f70ad5bce436c640d23fc02cd0a6ccc787280b6e')}
HEX40 = re.compile(r'[0-9a-f]{40}')
HEX64 = re.compile(r'[0-9a-f]{64}')
MODEL_CACHE_DIR = Path('/kaggle/working/hf_cache')


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, data: object) -> None:
    """ASCII JSON preserves literal Unicode diagnostics; never edits raw text."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=True, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def read_json(path: Path) -> dict:
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('Duplicate JSON key')
            value[key] = item
        return value
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique)


def source_commit() -> str:
    return subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()


def validate_plan(path: Path, expected_sha: str, execution_requested: bool = False) -> dict:
    """Reject drift before model imports/load; no lower-layer fallback."""
    if not HEX64.fullmatch(expected_sha) or sha(path.read_bytes()) != expected_sha:
        raise ValueError('Approval checksum mismatch')
    plan = read_json(path)
    required = {'schema_version', 'source_commit', 'source_hashes', 'original_summary', 'summary_sha256',
                'system_hashes', 'initial_message_sha256', 'expected_packages', 'models',
                'timeout_seconds', 'max_retries', 'base_seed', 'gpu_execution_approved', 'rights_confirmed'}
    if 'prompt_profile' in plan:
        required.add('prompt_profile')
    if plan.get('schema_version') == '2':
        required.add('storage')
        from scripts.storage_preflight import validate_storage_plan
        validate_storage_plan(plan.get('storage'))
    if set(plan) != required or plan['schema_version'] not in {'1', '2'}:
        raise ValueError('Unsupported approval schema')
    if type(execution_requested) is not bool:
        raise ValueError('Execution intent must be boolean')
    if execution_requested and plan.get('prompt_profile') != 'character_grounded':
        raise ValueError('New inference requires explicitly frozen character_grounded profile')
    if not isinstance(plan['source_commit'], str) or not HEX40.fullmatch(plan['source_commit']) or source_commit() != plan['source_commit']:
        raise ValueError('Source commit mismatch')
    hashes = plan['source_hashes']
    mandatory = {'app.py', 'scripts/real_e2e_smoke.py', 'src/factory.py', 'src/configuration.py',
                 'src/pipeline.py', 'src/pipeline_adapters.py'}
    mandatory.update(str(p.relative_to(ROOT)) for folder in ['src/story_generator','src/storyboard',
                     'src/image_generator','src/comic_renderer','assets/fonts']
                     for p in (ROOT/folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    mandatory.update(str(p.relative_to(ROOT)) for p in ROOT.glob('requirements*.txt'))
    mandatory.add('configs/settings.yaml')
    mandatory.add('scripts/storage_preflight.py')
    if not isinstance(hashes, dict) or set(hashes) != mandatory:
        raise ValueError('Incomplete source inventory')
    for name, digest in hashes.items():
        relative = Path(name)
        if (relative.is_absolute() or '..' in relative.parts or '\\' in name
                or not HEX64.fullmatch(digest) or not (ROOT/relative).resolve().is_relative_to(ROOT)
                or sha((ROOT/relative).read_bytes()) != digest):
            raise ValueError('Source hash/path mismatch')
    summary = plan['original_summary']
    if not isinstance(summary, str) or not summary.strip() or sha(summary.encode('utf-8')) != plan['summary_sha256']:
        raise ValueError('Independent summary mismatch')
    if (type(plan['timeout_seconds']) is not int or plan['timeout_seconds'] != 1800
            or type(plan['max_retries']) is not int or plan['max_retries'] != 2
            or type(plan['base_seed']) is not int or plan['base_seed'] != 42
            or type(plan['gpu_execution_approved']) is not bool or type(plan['rights_confirmed']) is not bool):
        raise ValueError('Unsupported budget/approval')
    if plan['models'] != {name: {'id': value[0], 'revision': value[1]} for name,value in MODELS.items()}:
        raise ValueError('Model revision mismatch')
    from src.story_generator.grounded_prompts import prompt_builders
    from src.story_generator.repair import RepairFeedback
    from src.storyboard.validator import ValidationIssue
    story_builder, _, repair_builder, _ = prompt_builders(plan.get('prompt_profile', 'baseline'))
    messages = story_builder(summary)
    feedback = RepairFeedback(original_summary=summary, previous_raw_output='{}', attempt_index=1,
                              errors=[ValidationIssue(code='INVALID_JSON', severity='error', location=(),
                                                      message='Preflight only.', evidence={})])
    systems = {'story': sha(messages[0]['content'].encode()),
               'repair': sha(repair_builder(feedback)[0]['content'].encode())}
    full_hash = sha(json.dumps(messages, ensure_ascii=False, sort_keys=True).encode())
    if systems != plan['system_hashes'] or full_hash != plan['initial_message_sha256']:
        raise ValueError('Prompt/schema drift')
    if not isinstance(plan['expected_packages'], dict):
        raise ValueError('Invalid dependency freeze')
    return plan


def runtime_audit(*, model_access: bool = False, expected_packages: dict | None = None,
                  storage_paths: tuple[Path, Path] | None = None,
                  scratch_root: Path | None = None) -> dict:
    """No tensor operations, weights or environment dump. Missing data stays unavailable."""
    audit = {'python': sys.version.split()[0], 'packages': {}, 'gpu': [], 'errors': [],
             'disk_free_bytes': shutil.disk_usage(ROOT).free, 'context_precheck': 'not_checked',
             'models': {}, 'ready_for_inference': False}
    for name in PACKAGES:
        try: audit['packages'][name] = metadata.version(name)
        except metadata.PackageNotFoundError: audit['packages'][name] = None
    if any(value is None for value in audit['packages'].values()):
        audit['errors'].append('missing_dependency')
    try:
        torch = import_module('torch')
        if not torch.cuda.is_available() or torch.cuda.device_count() < 2:
            audit['errors'].append('two_cuda_gpus_required')
        else:
            for index in (0,1):
                props = torch.cuda.get_device_properties(index)
                audit['gpu'].append({'index': index, 'name': props.name, 'total_memory_bytes': props.total_memory})
            if any('T4' not in gpu['name'] for gpu in audit['gpu']):
                audit['errors'].append('approved_t4_hardware_required')
        # Exercise imports, not model constructors or inference.
        for name in ('transformers','diffusers','accelerate','gradio'):
            import_module(name)
    except Exception as exc:
        audit['errors'].append('runtime_import_' + type(exc).__name__)
    if storage_paths is None and audit['disk_free_bytes'] < 25 * 1024**3:
        audit['errors'].append('disk_below_25_gib_budget')
    if expected_packages is not None and (set(expected_packages) != set(PACKAGES)
                                         or expected_packages != audit['packages']):
        audit['errors'].append('dependency_freeze_missing_or_drift')
    model_metadata = {}
    if model_access:
        try:
            from huggingface_hub import HfApi
            for name,(model_id,revision) in MODELS.items():
                info = HfApi().model_info(model_id, revision=revision, **({'files_metadata': True} if storage_paths else {}))
                model_metadata[name] = info
                audit['models'][name] = {'id': model_id, 'revision': info.sha, 'access': info.sha == revision}
            if not all(model['access'] for model in audit['models'].values()):
                audit['errors'].append('model_revision_drift')
        except Exception as exc:
            audit['errors'].append('model_access_' + type(exc).__name__)
    else:
        audit['errors'].append('model_access_not_checked')
    if storage_paths is not None:
        from scripts.storage_preflight import audit_storage
        audit['storage_audit'] = audit_storage(model_metadata, *storage_paths,
                                              **({'scratch_root': scratch_root} if scratch_root is not None else {}))
        audit['errors'].extend(audit['storage_audit']['errors'])
    audit['ready_for_inference'] = not audit['errors']
    return audit


@contextmanager
def observe(output: Path):
    """Temporary wrappers call original public methods once and restore via ExitStack."""
    from src.story_generator.qwen_backend import QwenStoryBackend
    from src.story_generator.repair import BoundedRepairController
    from src.image_generator.sdxl_generator import SDXLImageGenerator
    from src.pipeline import ComicPipeline
    from src import pipeline as pipeline_module
    from src.storyboard.content_consistency import ContentConsistencyError
    state = {'counts': {'pipeline':0,'controller':0,'initial':0,'repair':0,'sdxl_scene':0,'load_public':0},
             'observation_errors': [], 'backend_calls': [], 'controller_result': None,
             'comic_result': None, 'first_successful_public_load_wall_seconds': None,
             'inferred_runtime_initializations': None, 'internal_model_generate_count': None}
    def save(name, data):
        try: write_json(output/name,data)
        except Exception as exc: state['observation_errors'].append(type(exc).__name__)
    def guard(name, limit):
        if state['counts'][name] >= limit:
            raise RuntimeError('Approved invocation budget exceeded')
        state['counts'][name] += 1
    def generation(original, purpose, attribute):
        @wraps(original)
        def wrapped(self,*args,**kwargs):
            guard(purpose, 1 if purpose=='initial' else 2)
            before = getattr(self,attribute)
            before_id = before.get('call_id') if before else None
            started = perf_counter();raw = None
            try: raw = original(self,*args,**kwargs);return raw
            finally:
                snapshot = getattr(self,attribute)
                index = len(state['backend_calls'])
                from src.story_generator.grounded_prompts import prompt_builders
                story_builder, story_version, repair_builder, repair_version = prompt_builders(self.prompt_profile)
                messages = story_builder(args[0]) if purpose=='initial' else repair_builder(args[0])
                expected_version = story_version if purpose=='initial' else repair_version
                valid = (snapshot is not None and snapshot.get('call_id') != before_id
                         and snapshot.get('call_id') not in {c['metadata']['call_id'] for c in state['backend_calls'] if c['metadata']}
                         and snapshot.get('purpose') == ('story_generation' if purpose=='initial' else 'story_repair')
                         and snapshot.get('model_id') == MODELS['qwen'][0]
                         and snapshot.get('revision') == MODELS['qwen'][1]
                         and snapshot.get('prompt_version') == expected_version
                         and snapshot.get('messages') == messages
                         and snapshot.get('prompt_sha256') == sha(json.dumps(messages,ensure_ascii=False,sort_keys=True).encode())
                         and snapshot.get('generation_parameters',{}).get('max_new_tokens') == 1024
                         and snapshot.get('generation_parameters',{}).get('do_sample') is False
                         and snapshot.get('generation_parameters',{}).get('num_beams') == 1
                         and snapshot.get('generation_parameters',{}).get('num_return_sequences') == 1
                         and snapshot.get('generation_parameters',{}).get('repetition_penalty') == 1.0
                         and snapshot.get('device') == 'cuda:0'
                         and snapshot.get('precision') == 'float16'
                         and snapshot.get('batch_size') == 1
                         and (raw is None or snapshot.get('raw_output') == raw))
                preservation='not_available'
                if isinstance(raw,str):
                    try:raw.encode('utf-8');preservation='verbatim'
                    except UnicodeError:preservation='escaped_diagnostic'
                record = {'purpose':purpose,'wall_seconds':perf_counter()-started,
                          'raw_output_preservation':preservation,'metadata_verified':valid,'metadata':snapshot}
                state['backend_calls'].append(record)
                save(f'calls/{index:02d}_{purpose}.json',record)
                if purpose=='repair':save(f'calls/{index:02d}_feedback.json',args[0].model_dump(mode='json'))
        return wrapped
    load_original = QwenStoryBackend.load
    def load(self,*args,**kwargs):
        state['counts']['load_public']+=1;started=perf_counter()
        result=load_original(self,*args,**kwargs)
        if state['first_successful_public_load_wall_seconds'] is None:
            state['first_successful_public_load_wall_seconds']=perf_counter()-started
            state['inferred_runtime_initializations']=1
        return result
    controller_original = BoundedRepairController.generate
    def controller(self,*args,**kwargs):
        guard('controller',1)
        try:
            result=controller_original(self,*args,**kwargs)
            state['controller_result']=result
            save('controller_result.json',result.model_dump(mode='json'));return result
        except Exception as exc:
            save('controller_failure.json',{'category':type(exc).__name__,
                 'attempts':[a.model_dump(mode='json') for a in getattr(exc,'attempts',())]});raise
    image_original=SDXLImageGenerator.generate
    def image(self,*args,**kwargs):
        guard('sdxl_scene',4)
        result=image_original(self,*args,**kwargs)
        try:
            folder=output/'source_images';folder.mkdir(exist_ok=True)
            path=folder/f'scene_{result.scene_index}.png'
            if path.exists():raise ValueError('Duplicate scene output')
            result.image.save(path,format='PNG')
            save(f'source_images/scene_{result.scene_index}.json',{
                'scene_index':result.scene_index,'backend':result.backend,'seed':result.seed,
                'backend_elapsed_seconds':result.elapsed_sec,'params':deepcopy(result.params),
                'png_sha256':sha(path.read_bytes())})
        except Exception as exc:state['observation_errors'].append(type(exc).__name__)
        return result
    pipeline_original=ComicPipeline.generate
    content_original=pipeline_module.check_content_consistency
    def content(*args,**kwargs):
        report=content_original(*args,**kwargs)
        save('content_gate.json',report.model_dump(mode='json'))
        return report
    def pipeline(self,*args,**kwargs):
        guard('pipeline',1)
        try:
            result=pipeline_original(self,*args,**kwargs)
        except Exception as exc:
            from src.storyboard.character_consistency import CharacterConsistencyError
            if isinstance(exc, (CharacterConsistencyError, ContentConsistencyError)):
                state['semantic_gate_blocked'] = True
                if isinstance(exc, ContentConsistencyError):
                    state['content_gate_blocked'] = True
                save('semantic_gate.json', exc.report.model_dump(mode='json'))
            raise
        state['comic_result']=result
        save('accepted_storyboard.json',result.storyboard.model_dump(mode='json'))
        save('scene_prompts.json',[vars(p) for p in result.prompts]);return result
    with ExitStack() as stack:
        for cls,name,wrapper in [(QwenStoryBackend,'generate',generation(QwenStoryBackend.generate,'initial','last_run')),
                                 (QwenStoryBackend,'generate_repair',generation(QwenStoryBackend.generate_repair,'repair','last_repair')),
                                 (QwenStoryBackend,'load',load),(BoundedRepairController,'generate',controller),
                                 (SDXLImageGenerator,'generate',image),(ComicPipeline,'generate',pipeline),
                                 (pipeline_module,'check_content_consistency',content)]:
            stack.enter_context(patch.object(cls,name,wrapper))
        yield state


def create_archive(root: Path) -> Path:
    """Exact evidence whitelist only; no logs/cache/weights/environment files."""
    target=root.with_suffix('.zip')
    if target.exists():
        raise FileExistsError('Evidence archive already exists; never overwrite')
    allowed = {'session_manifest.json','runtime_audit.json','approval.json','outcome.json','controller_result.json',
               'controller_failure.json','accepted_storyboard.json','scene_prompts.json','timing_summary.json',
               'semantic_gate.json','content_gate.json'}
    members=[]
    for path in root.rglob('*'):
        if not path.is_file():continue
        name=path.relative_to(root).as_posix()
        okay=(name in allowed or re.fullmatch(r'calls/\d{2}_(initial|repair|feedback)\.json',name)
              or re.fullmatch(r'source_images/scene_[1-4]\.(png|json)',name)
              or re.fullmatch(r'render/comic-[A-Za-z0-9_-]+/(panel_[1-4]|comic)\.png',name))
        if not okay or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError('Unexpected evidence member')
        if path.suffix=='.json':
            text=path.read_text(encoding='utf-8')
            if re.search(r'\b(?:hf_|ghp_)[A-Za-z0-9]{25,}|-----BEGIN .*PRIVATE KEY-----',text):
                raise ValueError('Secret pattern in evidence; no archive published')
        members.append(path)
    checksums={p.relative_to(root).as_posix():sha(p.read_bytes()) for p in members}
    write_json(root/'checksums.json',checksums)
    with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(members+[root/'checksums.json']):archive.write(path,path.relative_to(root).as_posix())
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None and len(archive.namelist())==len(set(archive.namelist()))
        assert all(sha(archive.read(name))==digest for name,digest in checksums.items())
    return target


def run_ui_request(pipeline, summary: str, output_root: Path):
    """One actual Gradio HTTP request; no second generate for metadata/download."""
    import app
    from gradio_client import Client
    demo=app.create_demo(pipeline,demo_mode=False)
    try:
        demo.launch(**app.launch_kwargs(7864,output_root),prevent_thread_lock=True,quiet=True)
        job=Client('http://127.0.0.1:7864',verbose=False).submit(summary,api_name='/on_click')
        result=job.result(timeout=1800)
        return result
    finally:demo.close()


def execute(plan: dict, root: Path, *, transport=run_ui_request) -> dict:
    """Transport injection is CPU-test-only; CLI exposes no injected runtime/transport."""
    from src.factory import PipelineConfig,build_pipeline
    from PIL import Image
    cache_dir = MODEL_CACHE_DIR
    if 'storage' in plan:
        from scripts.storage_preflight import validate_storage_plan
        settings = validate_storage_plan(plan['storage'])
        if root.parent != Path(settings['output_root']):
            raise ValueError('Execution output differs from frozen storage plan')
        cache_dir = Path(settings['cache_dir'])
    config=PipelineConfig(story_backend='qwen',image_backend='sdxl',story_device='cuda:0',image_device='cuda:1',
                          output_dir=root/'render',cache_dir=str(cache_dir),max_retries=2,base_seed=42)
    started=perf_counter()
    response=None;error_category=None
    with observe(root) as state:
        try:
            pipeline=build_pipeline(config, **({'story_prompt_profile': plan['prompt_profile']}
                                               if 'prompt_profile' in plan else {}))
            response=transport(pipeline,plan['original_summary'],config.output_root)
        except Exception as exc:
            error_category=type(exc).__name__
            from src.storyboard.character_consistency import CharacterConsistencyError
            from src.storyboard.content_consistency import ContentConsistencyError
            if isinstance(exc, (CharacterConsistencyError, ContentConsistencyError)):
                write_json(root/'semantic_gate.json', exc.report.model_dump(mode='json'))
    result=state['comic_result'];controller=state['controller_result']
    if state.get('semantic_gate_blocked'):
        error_category = 'CharacterConsistencyError'
    if state.get('content_gate_blocked'):
        error_category = 'ContentConsistencyError'
    success=(response is not None and result is not None and controller is not None and not state['observation_errors']
             and all(c['metadata_verified'] for c in state['backend_calls'])
             and controller.status in {'accepted_initial','accepted_after_repair'}
             and state['counts']['pipeline']==state['counts']['initial']==1
             and state['counts']['sdxl_scene']==4 and len(response[1])==4 and response[3] is not None)
    if success:
        downloaded=Path(response[3])
        success=sha(downloaded.read_bytes())==sha(result.comic_path.read_bytes())
        for image in result.images:
            success=success and image.backend=='sdxl'
        with Image.open(result.comic_path) as image:
            success=success and image.format=='PNG' and image.size==(1060,1320);image.verify()
    save_state={k:v for k,v in state.items() if k not in {'comic_result','controller_result','backend_calls'}}
    save_state['pipeline_wall_seconds']=perf_counter()-started
    save_state['gpu_e2e_status']='awaiting_visual_review' if success else 'failed'
    save_state['gpu_e2e_pass']=False
    save_state['error_category']=error_category
    write_json(root/'timing_summary.json',save_state)
    return save_state


def main(argv=None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan',type=Path)
    parser.add_argument('--plan-sha256')
    parser.add_argument('--output-root',type=Path,required=True)
    parser.add_argument('--check-model-access',action='store_true')
    parser.add_argument('--execute-approved',action='store_true')
    args=parser.parse_args(argv)
    args.output_root=args.output_root.resolve()
    if args.output_root.is_relative_to(ROOT):
        parser.error('Real evidence must stay outside the Git repository')
    try:
        plan=validate_plan(args.plan,args.plan_sha256,args.execute_approved) if args.plan and args.plan_sha256 else None
        if bool(args.plan) != bool(args.plan_sha256):
            raise ValueError('Plan and checksum must be supplied together')
        if args.execute_approved and (not plan or not plan['gpu_execution_approved'] or not plan['rights_confirmed']):
            raise ValueError('Explicit frozen execution and rights approval required')
        if args.execute_approved and plan.get('schema_version') == '1':
            raise ValueError('New inference requires schema-v2 frozen storage paths')
        cache_dir, scratch_root = MODEL_CACHE_DIR, None
        if plan and 'storage' in plan:
            from scripts.storage_preflight import validate_storage_plan, check_output_persistence
            settings = validate_storage_plan(plan['storage'])
            if args.output_root != Path(settings['output_root']):
                raise ValueError('CLI output differs from frozen saved-output root')
            check_output_persistence(args.output_root)
            cache_dir, scratch_root = Path(settings['cache_dir']), Path(settings['scratch_root'])
    except Exception as exc:
        print(json.dumps({'status':'failed_or_not_run','gpu_e2e_pass':False,
                          'error_category':type(exc).__name__,'stage':'approval_or_storage_paths'}))
        return 2
    args.output_root.mkdir(parents=True,exist_ok=True)
    root=Path(mkdtemp(prefix='real-e2e-',dir=args.output_root))
    outcome={'status':'not_run','gpu_e2e_pass':False,'reason':'preflight_only'}
    try:
        audit=runtime_audit(model_access=args.check_model_access,
                            expected_packages=plan['expected_packages'] if plan else None,
                            storage_paths=(cache_dir, root),
                            **({'scratch_root': scratch_root} if scratch_root is not None else {}))
        write_json(root/'runtime_audit.json',audit)
        write_json(root/'session_manifest.json',{'source_commit':source_commit(),'execution_requested':args.execute_approved,
                    'model_generate_count':'not_available','pipeline_budget':1,'qwen_invocation_budget':3,
                    'sdxl_scene_budget':4,'visual_review':'pending_human_review'})
        if plan:write_json(root/'approval.json',plan)
        if args.execute_approved:
            if not audit['ready_for_inference']:raise ValueError('Preflight not ready; no weights loaded')
            outcome=execute(plan,root)
        else:outcome['runtime_ready']=audit['ready_for_inference']
    except Exception as exc:
        outcome={'status':'failed_or_not_run','gpu_e2e_pass':False,'error_category':type(exc).__name__}
    write_json(root/'outcome.json',outcome)
    archive=create_archive(root)
    print(json.dumps({'artifact_directory':str(root),'zip':str(archive),'sha256':sha(archive.read_bytes()),'outcome':outcome}))
    return 0 if (not args.execute_approved or outcome.get('gpu_e2e_status')=='awaiting_visual_review') else 2


if __name__=='__main__':raise SystemExit(main())
