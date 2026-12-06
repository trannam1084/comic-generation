"""Static and disabled-cell CPU checks, no Kaggle execution or GPU access."""
import ast
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
from unittest.mock import Mock

import pytest

ROOT=Path(__file__).resolve().parents[1]
NOTEBOOK=ROOT/'notebooks/Comic_Generation_Kaggle_Qwen7B_FLUX_Experimental.ipynb'


def notebook():
    return json.loads(NOTEBOOK.read_text(encoding='utf-8'))


def cells():
    return [''.join(c['source']) for c in notebook()['cells'] if c['cell_type']=='code']


def configured(monkeypatch):
    monkeypatch.setenv('HF_HUB_DISABLE_XET','1')
    monkeypatch.setenv('PYTHONDONTWRITEBYTECODE','1')
    monkeypatch.setenv('GRADIO_ANALYTICS_ENABLED','False')
    scope={}
    exec(cells()[0],scope)
    return scope


def test_notebook_source_pin_hashes_empty_outputs_and_disabled_metadata():
    nb=notebook();assert nb['nbformat']==4
    assert re.fullmatch('[0-9a-f]{40}',nb['metadata']['experimental']['source_commit'])
    assert nb['metadata']['kaggle']=={'isGpuEnabled':False,'isInternetEnabled':False}
    for c in nb['cells']:
        if c['cell_type']=='code':
            assert c['outputs']==[] and c['execution_count'] is None
            ast.parse(''.join(c['source']))
    tree=ast.parse(cells()[0])
    manifest=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id=='SOURCE_HASHES' for t in n.targets))
    assert len(manifest)>40
    assert 'src/image_generator/flux_generator.py' in manifest
    assert 'assets/fonts/NotoSans-VariableFont_wdth,wght.ttf' in manifest
    for name,digest in manifest.items():assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest,name


def test_run_all_default_never_executes_process_network_or_gpu(monkeypatch):
    scope=configured(monkeypatch)
    denied=Mock(side_effect=AssertionError('Forbidden process in disabled notebook'))
    for method in ['run','Popen','check_output']:monkeypatch.setattr(subprocess,method,denied)
    with redirect_stdout(io.StringIO()):
        for cell in cells()[1:]:exec(cell,scope)
    denied.assert_not_called()
    for key in ['ENABLE_SOURCE_CHECKOUT','ENABLE_PREFLIGHT','ENABLE_MODEL_ACCESS_CHECK',
                'ENABLE_MODEL_DOWNLOAD','ENABLE_GPU_INFERENCE','RIGHTS_CONFIRMED',
                'USE_KAGGLE_SECRETS','ENABLE_PUBLIC_SHARE','PUBLIC_SHARE_APPROVED']:
        assert scope[key] is False
    assert scope['SOURCE_SHA']==notebook()['metadata']['experimental']['source_commit']


def test_inference_switch_alone_does_not_authorize_launch(monkeypatch):
    scope=configured(monkeypatch);scope['ENABLE_GPU_INFERENCE']=True
    denied=Mock(side_effect=AssertionError('Must fail before process or source checks'))
    monkeypatch.setattr(subprocess,'Popen',denied)
    scope['run_preflight']=denied
    with pytest.raises(RuntimeError,match='approvals'):exec(cells()[4],scope)
    denied.assert_not_called()


def test_model_access_needs_separate_rights_before_network(monkeypatch):
    scope=configured(monkeypatch);scope['ENABLE_MODEL_ACCESS_CHECK']=True
    denied=Mock();scope['run_preflight']=denied
    with pytest.raises(RuntimeError,match='Rights'):exec(cells()[3],scope)
    denied.assert_not_called()


def test_stopping_only_owned_process(monkeypatch):
    scope=configured(monkeypatch)
    with redirect_stdout(io.StringIO()):exec(cells()[4],scope)
    process=Mock();process.poll.return_value=None
    scope['APP_PROCESS']=process
    scope['stop_owned_app']()
    process.terminate.assert_called_once();process.wait.assert_called_once_with(timeout=10)
    process.kill.assert_not_called()
    assert scope['APP_PROCESS'] is None
