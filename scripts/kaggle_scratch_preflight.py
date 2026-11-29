"""CPU-only Kaggle filesystem survey. No model API, GPU packages or network calls."""
from __future__ import annotations

import argparse
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import re
import sys
from tempfile import gettempdir, mkdtemp, mkstemp
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import storage_preflight as storage

CANDIDATES = (Path('/kaggle/tmp'), Path('/kaggle/temp'), Path('/tmp'))
MEMBERS = {'filesystem_audit.json', 'session_manifest.json', 'budget_manifest.json'}


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def read_budget(path: Path, expected_sha: str) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate budget field')
            result[key] = value
        return result
    raw = path.read_bytes()
    if not re.fullmatch(r'[0-9a-f]{64}', expected_sha) or digest(raw) != expected_sha:
        raise ValueError('Budget checksum mismatch')
    budget = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    if set(budget) != {'schema_version', 'source_commit', 'models'} or budget['schema_version'] != '1':
        raise ValueError('Unsupported budget schema')
    if not re.fullmatch(r'[0-9a-f]{40}', budget['source_commit']) or set(budget['models']) != set(storage.MODELS):
        raise ValueError('Invalid budget provenance')
    for role, (model_id, revision) in storage.MODELS.items():
        record = budget['models'][role]
        if (set(record) != {'id', 'revision', 'payload_bytes'} or record['id'] != model_id
                or record['revision'] != revision or storage.byte_count(record['payload_bytes']) == 0):
            raise ValueError('Invalid pinned model budget')
    return budget


def inspect_directory(path: Path) -> dict:
    """Only survey existing directories. Never manufacture a missing scratch root."""
    report = {'path': str(path), 'exists': path.exists(), 'write_probe': 'not_attempted'}
    if not path.is_dir() or path.resolve() != path:
        report['status'] = 'missing_or_redirected_directory'
        return report
    try:
        report['probe'] = storage.probe_target(path)
        fs = os.statvfs(path)
        report['statvfs'] = {'fragment_bytes': fs.f_frsize, 'available_blocks': fs.f_bavail,
                             'free_blocks': fs.f_bfree, 'total_blocks': fs.f_blocks,
                             'flags': fs.f_flag}
        if report['probe']['writable']:
            fd, name = mkstemp(prefix='.comic-storage-probe-', dir=path)
            try:
                os.write(fd, b'probe\n')
                os.fsync(fd)
                report['write_probe'] = 'passed_6_bytes'
            finally:
                os.close(fd)
                Path(name).unlink()
        report['status'] = 'observed'
    except OSError as exc:
        report['status'] = 'probe_failed'
        report['error_category'] = type(exc).__name__
    return report


def survey(budget: dict, *, candidates=CANDIDATES) -> dict:
    working = inspect_directory(storage.KAGGLE_WORKING)
    temp_path = Path(gettempdir())
    # These are proposed role paths. Production Gradio API is rechecked in actual E2E.
    gradio_path = Path(os.environ.get('GRADIO_TEMP_DIR') or str(temp_path / 'gradio'))
    role_probes = {'temp': storage.probe_target(temp_path),
                   'gradio_temp': storage.probe_target(gradio_path)}
    try:
        effective_xet = import_module('huggingface_hub.constants').HF_HUB_DISABLE_XET
    except (ImportError, AttributeError):
        effective_xet = None
    sizes = {role: model['payload_bytes'] for role, model in budget['models'].items()}
    records = []
    for candidate in candidates:
        record = inspect_directory(candidate)
        record['proposed_cache_dir'] = str(candidate / 'comic-generation' / 'hf_cache')
        record['separate_from_working'] = None
        if record['status'] == 'observed' and working['status'] == 'observed':
            cp, op = record['probe'], working['probe']
            record['separate_from_working'] = cp['st_dev'] != op['st_dev']
            probes = dict(role_probes, qwen_cache=cp, sdxl_cache=cp, output=op)
            gate = storage.evaluate_storage(probes, sizes, xet_disabled=effective_xet is True)
            if (not record['separate_from_working'] or record['write_probe'] != 'passed_6_bytes'
                    or working['write_probe'] != 'passed_6_bytes'):
                gate['ready'] = False
                gate['status'] = 'BLOCKED'
                gate['errors'].append('separate_writable_scratch_not_verified')
            record['storage_gate'] = gate
        records.append(record)
    return {'worker_kind': 'CPU_preflight', 'gpu_runtime_ready': False,
            'GPU_information': 'not_checked', 'model_access': 'not_checked_no_model_API',
            'effective_xet_disabled': effective_xet, 'working': working,
            'proposed_temp_targets': role_probes,
            'gradio_path_basis': 'environment_or_default; production_API_rechecked_in_E2E',
            'candidates': records, 'source_commit': budget['source_commit'],
            'persistence': 'Kaggle working location; retrieval_after_session_not_yet_verified',
            'limitation': 'CPU worker filesystem observations do not certify a future GPU worker',
            'model_libraries_imported': [m for m in ('torch', 'transformers', 'diffusers') if m in sys.modules]}


def save_archive(root: Path, data: dict, budget: dict) -> Path:
    for name, record in {'filesystem_audit.json': data, 'budget_manifest.json': budget,
                         'session_manifest.json': {'source_commit': budget['source_commit'],
                         'mode': 'CPU_preflight_only',
                         'source_module_sha256': {
                             'scripts/kaggle_scratch_preflight.py': digest(Path(__file__).read_bytes()),
                             'scripts/storage_preflight.py': digest(Path(storage.__file__).read_bytes())},
                         'weights_downloads': 0, 'inference_calls': 0,
                         'packages_installed': 0, 'tiny_write_probes_only': True}}.items():
        with (root / name).open('x', encoding='utf-8') as stream:
            stream.write(json.dumps(record, ensure_ascii=True, indent=2, allow_nan=False) + '\n')
    if {p.name for p in root.iterdir()} != MEMBERS:
        raise ValueError('Unexpected preflight artifact')
    sums = {p.name: digest(p.read_bytes()) for p in sorted(root.iterdir())}
    with (root / 'checksums.json').open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(sums, indent=2) + '\n')
    archive = root.with_suffix('.zip')
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED) as z:
        for name in sorted(MEMBERS | {'checksums.json'}):
            path = root / name
            if path.is_symlink() or not path.is_file():
                raise ValueError('Unsafe artifact path')
            z.write(path, name)
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None and set(z.namelist()) == MEMBERS | {'checksums.json'}
        assert all(digest(z.read(name)) == value for name, value in sums.items())
    return archive


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--budget', type=Path, required=True)
    parser.add_argument('--budget-sha256', required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    args = parser.parse_args(argv)
    budget = read_budget(args.budget, args.budget_sha256)
    output = args.output_root
    if not output.is_absolute() or output.resolve() != output or output == storage.KAGGLE_WORKING:
        raise ValueError('Explicit saved-output directory required')
    storage.check_output_persistence(output)
    output.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(prefix='scratch-preflight-', dir=output))
    data = survey(budget)
    archive = save_archive(root, data, budget)
    print(json.dumps({'status': 'CPU_preflight_completed_not_GPU_ready', 'zip': str(archive),
                      'sha256': digest(archive.read_bytes()), 'source_commit': budget['source_commit']}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
