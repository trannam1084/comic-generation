"""One approved Gradio request through the production real pipeline; no default inference.

Preflight is read-only for packages/hardware/model metadata. Outputs are private,
explicit whitelisted evidence. CPU tests inject runtimes; CLI has no fake-runtime flag.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import fnmatch
from functools import wraps
import hashlib
from importlib import import_module, metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import gettempdir, mkdtemp
from time import perf_counter
from unittest.mock import patch
import uuid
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

DEFAULT_KAGGLE_CACHE_DIR = Path('/kaggle/working/hf_cache')
STORAGE_POLICY_VERSION = '2026-11-29.p0-adaptive-v1'
HF_METADATA_OVERHEAD_BYTES_PER_MODEL = 32 * 1024**2
DOWNLOAD_STAGING_BYTES = 1 * 1024**3
OUTPUT_BUDGET_BYTES = 256 * 1024**2
TEMP_BUDGET_BYTES = 512 * 1024**2
CACHE_FS_SAFETY_MARGIN_BYTES = 2 * 1024**3
TEMP_FS_SAFETY_MARGIN_BYTES = 512 * 1024**2
QWEN_NON_RUNTIME_FILES = frozenset({'.gitattributes', 'LICENSE', 'README.md'})
QWEN_REQUIRED_FILES = ('config.json', 'generation_config.json', 'tokenizer_config.json', 'model.safetensors.index.json')
SDXL_REQUIRED_FILES = (
    'model_index.json',
    'unet/diffusion_pytorch_model.fp16.safetensors',
    'vae/diffusion_pytorch_model.fp16.safetensors',
    'text_encoder/model.fp16.safetensors',
    'text_encoder_2/model.fp16.safetensors',
)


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


def validate_plan(path: Path, expected_sha: str) -> dict:
    """Reject drift before model imports/load; no lower-layer fallback."""
    if not HEX64.fullmatch(expected_sha) or sha(path.read_bytes()) != expected_sha:
        raise ValueError('Approval checksum mismatch')
    plan = read_json(path)
    required = {'schema_version', 'source_commit', 'source_hashes', 'original_summary', 'summary_sha256',
                'system_hashes', 'initial_message_sha256', 'expected_packages', 'models',
                'timeout_seconds', 'max_retries', 'base_seed', 'gpu_execution_approved', 'rights_confirmed'}
    if set(plan) != required or plan['schema_version'] != '1':
        raise ValueError('Unsupported approval schema')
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
    from src.story_generator.prompts import build_story_messages
    from src.story_generator.repair import RepairFeedback
    from src.story_generator.repair_prompts import build_repair_messages
    from src.storyboard.validator import ValidationIssue
    messages = build_story_messages(summary)
    feedback = RepairFeedback(original_summary=summary, previous_raw_output='{}', attempt_index=1,
                              errors=[ValidationIssue(code='INVALID_JSON', severity='error', location=(),
                                                      message='Preflight only.', evidence={})])
    systems = {'story': sha(messages[0]['content'].encode()),
               'repair': sha(build_repair_messages(feedback)[0]['content'].encode())}
    full_hash = sha(json.dumps(messages, ensure_ascii=False, sort_keys=True).encode())
    if systems != plan['system_hashes'] or full_hash != plan['initial_message_sha256']:
        raise ValueError('Prompt/schema drift')
    if not isinstance(plan['expected_packages'], dict):
        raise ValueError('Invalid dependency freeze')
    return plan


def default_hf_hub_cache() -> Path:
    explicit = os.environ.get('HF_HUB_CACHE') or os.environ.get('HUGGINGFACE_HUB_CACHE')
    if explicit:
        return Path(explicit)
    hf_home = os.environ.get('HF_HOME')
    if hf_home:
        return Path(hf_home) / 'hub'
    return Path.home() / '.cache' / 'huggingface' / 'hub'


def default_hf_xet_cache() -> Path:
    explicit = os.environ.get('HF_XET_CACHE')
    if explicit:
        return Path(explicit)
    hf_home = os.environ.get('HF_HOME')
    if hf_home:
        return Path(hf_home) / 'xet'
    return Path.home() / '.cache' / 'huggingface' / 'xet'


def is_xet_enabled() -> tuple[bool, str | None]:
    if os.environ.get('HF_HUB_DISABLE_XET', '').strip().lower() in {'1', 'true', 'yes', 'on'}:
        return False, None
    try:
        return True, metadata.version('hf_xet')
    except metadata.PackageNotFoundError:
        return False, None


def _validate_storage_path(
    raw: Path | str,
    *,
    label: str,
    forbid_repo: bool,
    forbid_symlink: bool = True,
) -> Path:
    if not isinstance(raw, (str, Path)):
        raise ValueError(f'{label} must be str or Path')
    text = str(raw)
    if not text.strip() or '\x00' in text:
        raise ValueError(f'{label} must not be empty or contain NUL')
    try:
        text.encode('utf-8')
    except UnicodeError:
        raise ValueError(f'{label} must be valid UTF-8') from None
    path = Path(text)
    if not path.is_absolute():
        raise ValueError(f'{label} must be an absolute path')
    if '..' in path.parts:
        raise ValueError(f'{label} must not contain parent traversal')
    if forbid_symlink:
        ignored_system_roots = {Path('/'), Path('/tmp'), Path('/var'), Path('/var/folders')}
        for candidate in [path, *path.parents]:
            if candidate in ignored_system_roots:
                continue
            if candidate.is_symlink():
                raise ValueError(f'{label} must not traverse or target a symlink')
    if path.exists() and not path.is_dir():
        raise ValueError(f'{label} must not point to a non-directory file')
    resolved = path.resolve()
    if forbid_repo and resolved.is_relative_to(ROOT.resolve()):
        raise ValueError(f'{label} must stay outside the Git repository')
    return resolved


def _existing_ancestor(path: Path) -> Path:
    for candidate in [path, *path.parents]:
        if candidate.exists():
            return candidate
    raise OSError(f'No existing ancestor for {path}')


def _stat(path: Path) -> object:
    return os.stat(path)


def _probe_filesystem(path: Path) -> tuple[int, int, Path]:
    ancestor = _existing_ancestor(path)
    return _stat(ancestor).st_dev, shutil.disk_usage(ancestor).free, ancestor


def _select_model_files(role: str, siblings: object) -> list[dict]:
    if not isinstance(siblings, (list, tuple)) or not siblings:
        raise ValueError(f'Missing repository file metadata for {role}')
    if role == 'sdxl':
        from src.image_generator.sdxl_generator import ALLOW_PATTERNS
        allow = tuple(ALLOW_PATTERNS)
        required = SDXL_REQUIRED_FILES
    elif role == 'qwen':
        allow = None
        required = QWEN_REQUIRED_FILES
    else:
        raise ValueError(f'Unsupported model role: {role}')

    selected: list[dict] = []
    for item in siblings:
        name = getattr(item, 'rfilename', None)
        if not isinstance(name, str) or not name or name.startswith('/') or '\\' in name or '..' in Path(name).parts:
            raise ValueError(f'Invalid repository filename in {role} metadata')
        if role == 'qwen':
            if name in QWEN_NON_RUNTIME_FILES or name.startswith('.'):
                continue
        elif not any(fnmatch.fnmatch(name, pattern) for pattern in allow):
            continue
        size = getattr(item, 'size', None)
        if type(size) is not int or size <= 0:
            raise ValueError(f'Incomplete size metadata for {role}:{name}')
        selected.append({'path': name, 'size_bytes': size})

    names = {entry['path'] for entry in selected}
    if any(req not in names for req in required):
        raise ValueError(f'Missing required files in {role} metadata')
    if role == 'qwen' and not any(name.endswith('.safetensors') for name in names):
        raise ValueError('Missing safetensors weights in qwen metadata')
    selected.sort(key=lambda entry: entry['path'])
    return selected


def _inspect_model_cache(cache_dir: Path, model_id: str, revision: str, manifest_files: list[dict]) -> dict:
    repo_cache = cache_dir / f"models--{model_id.replace('/', '--')}"
    snapshot_root = repo_cache / 'snapshots' / revision
    blobs_dir = repo_cache / 'blobs'
    has_blobs = blobs_dir.is_dir()
    incomplete_files = 0
    incomplete_bytes = 0
    if has_blobs:
        for entry in blobs_dir.iterdir():
            if entry.is_file() and entry.name.endswith('.incomplete'):
                incomplete_files += 1
                incomplete_bytes += entry.stat().st_size

    total_bytes = sum(item['size_bytes'] for item in manifest_files)
    cached_bytes = 0
    remaining_bytes = 0
    cached_files = 0
    missing_files = 0
    corrupt_or_partial_files = 0
    observed_snapshot_symlinks = 0
    non_deduplicated_snapshot_files = 0
    repo_resolved = repo_cache.resolve() if repo_cache.exists() else repo_cache

    for item in manifest_files:
        rel = item['path']
        size_bytes = item['size_bytes']
        snap_file = snapshot_root / rel
        if not snap_file.exists() and not snap_file.is_symlink():
            remaining_bytes += size_bytes
            missing_files += 1
            continue
        if snap_file.is_symlink():
            try:
                target = snap_file.resolve(strict=True)
            except OSError:
                remaining_bytes += size_bytes
                corrupt_or_partial_files += 1
                continue
            if not target.is_relative_to(repo_resolved):
                raise ValueError(f'Unsafe cache symlink escaping repository cache: {rel}')
            if target.is_file() and target.stat().st_size == size_bytes:
                cached_bytes += size_bytes
                cached_files += 1
                observed_snapshot_symlinks += 1
            else:
                remaining_bytes += size_bytes
                corrupt_or_partial_files += 1
        elif snap_file.is_file():
            st = snap_file.stat()
            if st.st_size == size_bytes:
                cached_bytes += size_bytes
                cached_files += 1
            else:
                remaining_bytes += size_bytes
                corrupt_or_partial_files += 1
            if has_blobs and st.st_nlink == 1:
                non_deduplicated_snapshot_files += 1
        else:
            remaining_bytes += size_bytes
            corrupt_or_partial_files += 1

    return {
        'model_id': model_id,
        'revision': revision,
        'cache_dir': str(cache_dir),
        'repo_cache_exists': repo_cache.exists(),
        'file_count': len(manifest_files),
        'total_bytes': total_bytes,
        'cached_files': cached_files,
        'cached_bytes': cached_bytes,
        'missing_files': missing_files,
        'corrupt_or_partial_files': corrupt_or_partial_files,
        'remaining_download_bytes': remaining_bytes,
        'incomplete_files': incomplete_files,
        'incomplete_bytes': incomplete_bytes,
        'observed_snapshot_symlinks': observed_snapshot_symlinks,
        'non_deduplicated_snapshot_files': non_deduplicated_snapshot_files,
    }


def _verify_symlinks_for_cache(
    cache_st_dev: int,
    model_reports: list[dict],
    probe_dir: Path | None,
) -> tuple[bool, str]:
    if any(report['non_deduplicated_snapshot_files'] > 0 for report in model_reports):
        return False, 'existing_regular_snapshot_copies'
    if any(report['observed_snapshot_symlinks'] > 0 for report in model_reports):
        return True, 'observed_existing_snapshot_symlinks'
    if probe_dir is not None and probe_dir.is_dir():
        try:
            probe_dev = _stat(probe_dir).st_dev
        except OSError:
            return False, 'probe_stat_failed'
        if probe_dev == cache_st_dev:
            probe_link = probe_dir / f'.symlink_probe_{uuid.uuid4().hex[:8]}'
            try:
                os.symlink(probe_dir.name, probe_link)
                return True, 'probed_on_same_filesystem'
            except OSError:
                return False, 'symlink_probe_failed'
            finally:
                probe_link.unlink(missing_ok=True)
    return False, 'unverified_no_probe_on_filesystem'


def evaluate_storage_budget(
    *,
    models_metadata: dict[str, object] | None,
    qwen_cache_dir: Path | str,
    sdxl_cache_dir: Path | str,
    output_root: Path | str,
    temp_dir: Path | str | None = None,
    probe_dir: Path | None = None,
) -> dict:
    """Compute per-filesystem disk budget from verified HF metadata and actual cache state."""
    xet_active, xet_version = is_xet_enabled()
    report: dict = {
        'policy_version': STORAGE_POLICY_VERSION,
        'status': 'UNVERIFIED',
        'ready': False,
        'errors': [],
        'blockers': [],
        'xet': {'active': xet_active, 'hf_xet_version': xet_version, 'cache_dir': None},
        'models': {},
        'filesystems': [],
    }
    try:
        qwen_cache = _validate_storage_path(qwen_cache_dir, label='qwen_cache_dir', forbid_repo=True)
        sdxl_cache = _validate_storage_path(sdxl_cache_dir, label='sdxl_cache_dir', forbid_repo=True)
        resolved_output = _validate_storage_path(output_root, label='output_root', forbid_repo=True)
        raw_temp = temp_dir if temp_dir is not None else gettempdir()
        resolved_temp = _validate_storage_path(raw_temp, label='temp_dir', forbid_repo=False, forbid_symlink=False)
        resolved_xet = (
            _validate_storage_path(default_hf_xet_cache(), label='xet_cache_dir', forbid_repo=True)
            if xet_active else None
        )
    except ValueError as exc:
        report['status'] = 'BLOCKED'
        report['errors'].append('unsafe_storage_path')
        report['blockers'].append(str(exc))
        return report

    if resolved_xet is not None:
        report['xet']['cache_dir'] = str(resolved_xet)

    path_roles: list[tuple[str, Path]] = [
        ('qwen_cache_dir', qwen_cache),
        ('sdxl_cache_dir', sdxl_cache),
        ('output_root', resolved_output),
        ('temp_dir', resolved_temp),
    ]
    if resolved_xet is not None:
        path_roles.append(('xet_cache_dir', resolved_xet))

    fs_info: dict[int, dict] = {}
    role_to_dev: dict[str, int] = {}
    for role_name, path in path_roles:
        try:
            st_dev, free_bytes, ancestor = _probe_filesystem(path)
        except OSError as exc:
            report['status'] = 'BLOCKED'
            report['errors'].append('storage_filesystem_probe_failed')
            report['blockers'].append(f'{role_name}: {type(exc).__name__}')
            return report
        role_to_dev[role_name] = st_dev
        bucket = fs_info.setdefault(
            st_dev,
            {
                'st_dev': st_dev,
                'probe_ancestor': str(ancestor),
                'free_bytes': free_bytes,
                'roles': [],
                'model_download_bytes': 0,
                'snapshot_duplication_bytes': 0,
                'hf_metadata_overhead_bytes': 0,
                'download_staging_bytes': 0,
                'xet_cache_bytes': 0,
                'output_budget_bytes': 0,
                'temp_budget_bytes': 0,
                'safety_margin_bytes': 0,
                'required_bytes': 0,
                'surplus_bytes': free_bytes,
                'symlinks_verified': None,
                'symlink_verification_reason': None,
            },
        )
        bucket['roles'].append(role_name)
        bucket['free_bytes'] = min(bucket['free_bytes'], free_bytes)

    if not models_metadata or set(models_metadata) != set(MODELS):
        report['status'] = 'UNVERIFIED'
        report['errors'].append('storage_metadata_incomplete')
        report['blockers'].append('Model metadata with file sizes is required before sizing storage.')
        report['filesystems'] = list(fs_info.values())
        return report

    model_caches: dict[str, dict] = {}
    for role in ('qwen', 'sdxl'):
        model_id, revision = MODELS[role]
        info = models_metadata[role]
        if getattr(info, 'sha', None) != revision:
            report['status'] = 'BLOCKED'
            report['errors'].append('model_revision_drift')
            report['blockers'].append(f'{role} revision mismatch')
            report['filesystems'] = list(fs_info.values())
            return report
        try:
            manifest_files = _select_model_files(role, getattr(info, 'siblings', None))
            cache_path = qwen_cache if role == 'qwen' else sdxl_cache
            model_caches[role] = _inspect_model_cache(cache_path, model_id, revision, manifest_files)
        except ValueError as exc:
            report['status'] = 'BLOCKED'
            err_code = 'unsafe_storage_path' if 'Unsafe' in str(exc) else 'storage_metadata_incomplete'
            if err_code not in report['errors']:
                report['errors'].append(err_code)
            report['blockers'].append(str(exc))
            report['filesystems'] = list(fs_info.values())
            return report

    report['models'] = model_caches

    # Evaluate symlink deduplication per cache filesystem.
    cache_devs = {role_to_dev['qwen_cache_dir'], role_to_dev['sdxl_cache_dir']}
    for c_dev in cache_devs:
        reports_on_dev = [
            model_caches[role]
            for role, r_key in (('qwen', 'qwen_cache_dir'), ('sdxl', 'sdxl_cache_dir'))
            if role_to_dev[r_key] == c_dev
        ]
        symlinks_ok, reason = _verify_symlinks_for_cache(c_dev, reports_on_dev, probe_dir)
        fs_info[c_dev]['symlinks_verified'] = symlinks_ok
        fs_info[c_dev]['symlink_verification_reason'] = reason

    total_remaining_all_models = sum(m['remaining_download_bytes'] for m in model_caches.values())
    for role, r_key in (('qwen', 'qwen_cache_dir'), ('sdxl', 'sdxl_cache_dir')):
        dev = role_to_dev[r_key]
        bucket = fs_info[dev]
        remaining = model_caches[role]['remaining_download_bytes']
        if remaining > 0:
            bucket['model_download_bytes'] += remaining
            if not bucket['symlinks_verified']:
                bucket['snapshot_duplication_bytes'] += remaining
            bucket['hf_metadata_overhead_bytes'] += HF_METADATA_OVERHEAD_BYTES_PER_MODEL

    for dev in cache_devs:
        bucket = fs_info[dev]
        if bucket['model_download_bytes'] > 0:
            bucket['download_staging_bytes'] = DOWNLOAD_STAGING_BYTES

    if xet_active and 'xet_cache_dir' in role_to_dev and total_remaining_all_models > 0:
        fs_info[role_to_dev['xet_cache_dir']]['xet_cache_bytes'] += total_remaining_all_models

    fs_info[role_to_dev['output_root']]['output_budget_bytes'] += OUTPUT_BUDGET_BYTES
    fs_info[role_to_dev['temp_dir']]['temp_budget_bytes'] += TEMP_BUDGET_BYTES

    for dev, bucket in fs_info.items():
        has_cache_or_output = any(
            role in bucket['roles'] for role in ('qwen_cache_dir', 'sdxl_cache_dir', 'xet_cache_dir', 'output_root')
        )
        bucket['safety_margin_bytes'] = (
            CACHE_FS_SAFETY_MARGIN_BYTES if has_cache_or_output else TEMP_FS_SAFETY_MARGIN_BYTES
        )
        required = (
            bucket['model_download_bytes']
            + bucket['snapshot_duplication_bytes']
            + bucket['hf_metadata_overhead_bytes']
            + bucket['download_staging_bytes']
            + bucket['xet_cache_bytes']
            + bucket['output_budget_bytes']
            + bucket['temp_budget_bytes']
            + bucket['safety_margin_bytes']
        )
        bucket['required_bytes'] = required
        bucket['surplus_bytes'] = bucket['free_bytes'] - required
        if bucket['surplus_bytes'] < 0:
            if 'insufficient_disk_for_storage_budget' not in report['errors']:
                report['errors'].append('insufficient_disk_for_storage_budget')
            report['blockers'].append(
                f"Filesystem st_dev={dev} ({','.join(bucket['roles'])}) free={bucket['free_bytes']} < required={required}"
            )

    report['filesystems'] = list(fs_info.values())
    report['ready'] = not report['errors']
    report['status'] = 'PASS' if report['ready'] else 'BLOCKED'
    return report


def runtime_audit(
    *,
    model_access: bool = False,
    expected_packages: dict | None = None,
    cache_dir: Path | str | None = None,
    qwen_cache_dir: Path | str | None = None,
    sdxl_cache_dir: Path | str | None = None,
    output_root: Path | str | None = None,
    temp_dir: Path | str | None = None,
    probe_dir: Path | None = None,
) -> dict:
    """No tensor operations, weights or environment dump. Missing data stays unavailable."""
    effective_cache = cache_dir if cache_dir is not None else default_hf_hub_cache()
    resolved_qwen_cache = qwen_cache_dir if qwen_cache_dir is not None else effective_cache
    resolved_sdxl_cache = sdxl_cache_dir if sdxl_cache_dir is not None else effective_cache
    resolved_output = output_root if output_root is not None else Path(gettempdir()) / 'comic_e2e_audit_probe'

    audit = {
        'python': sys.version.split()[0],
        'packages': {},
        'gpu': [],
        'errors': [],
        'disk_free_bytes': shutil.disk_usage(ROOT).free,
        'context_precheck': 'not_checked',
        'models': {},
        'storage_audit': None,
        'ready_for_inference': False,
    }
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
            for index in (0, 1):
                props = torch.cuda.get_device_properties(index)
                audit['gpu'].append({'index': index, 'name': props.name, 'total_memory_bytes': props.total_memory})
            if any('T4' not in gpu['name'] for gpu in audit['gpu']):
                audit['errors'].append('approved_t4_hardware_required')
        # Exercise imports, not model constructors or inference.
        for name in ('transformers', 'diffusers', 'accelerate', 'gradio'):
            import_module(name)
    except Exception as exc:
        audit['errors'].append('runtime_import_' + type(exc).__name__)
    if expected_packages is not None and (set(expected_packages) != set(PACKAGES)
                                         or expected_packages != audit['packages']):
        audit['errors'].append('dependency_freeze_missing_or_drift')

    models_metadata: dict[str, object] | None = None
    if model_access:
        try:
            from huggingface_hub import HfApi
            api = HfApi()
            models_metadata = {}
            for name, (model_id, revision) in MODELS.items():
                info = api.model_info(model_id, revision=revision, files_metadata=True)
                models_metadata[name] = info
                audit['models'][name] = {'id': model_id, 'revision': info.sha, 'access': info.sha == revision}
            if not all(model['access'] for model in audit['models'].values()):
                audit['errors'].append('model_revision_drift')
        except Exception as exc:
            audit['errors'].append('model_access_' + type(exc).__name__)
    else:
        audit['errors'].append('model_access_not_checked')

    storage = evaluate_storage_budget(
        models_metadata=models_metadata,
        qwen_cache_dir=resolved_qwen_cache,
        sdxl_cache_dir=resolved_sdxl_cache,
        output_root=resolved_output,
        temp_dir=temp_dir,
        probe_dir=probe_dir,
    )
    audit['storage_audit'] = storage
    for err in storage['errors']:
        if err not in audit['errors']:
            audit['errors'].append(err)

    audit['ready_for_inference'] = not audit['errors']
    return audit


@contextmanager
def observe(output: Path):
    """Temporary wrappers call original public methods once and restore via ExitStack."""
    from src.story_generator.qwen_backend import QwenStoryBackend
    from src.story_generator.repair import BoundedRepairController
    from src.image_generator.sdxl_generator import SDXLImageGenerator
    from src.pipeline import ComicPipeline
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
                from src.story_generator.prompts import PROMPT_VERSION, build_story_messages
                from src.story_generator.repair_prompts import REPAIR_PROMPT_VERSION, build_repair_messages
                messages = build_story_messages(args[0]) if purpose=='initial' else build_repair_messages(args[0])
                expected_version = PROMPT_VERSION if purpose=='initial' else REPAIR_PROMPT_VERSION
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
    def pipeline(self,*args,**kwargs):
        guard('pipeline',1)
        result=pipeline_original(self,*args,**kwargs)
        state['comic_result']=result
        save('accepted_storyboard.json',result.storyboard.model_dump(mode='json'))
        save('scene_prompts.json',[vars(p) for p in result.prompts]);return result
    with ExitStack() as stack:
        for cls,name,wrapper in [(QwenStoryBackend,'generate',generation(QwenStoryBackend.generate,'initial','last_run')),
                                 (QwenStoryBackend,'generate_repair',generation(QwenStoryBackend.generate_repair,'repair','last_repair')),
                                 (QwenStoryBackend,'load',load),(BoundedRepairController,'generate',controller),
                                 (SDXLImageGenerator,'generate',image),(ComicPipeline,'generate',pipeline)]:
            stack.enter_context(patch.object(cls,name,wrapper))
        yield state


def create_archive(root: Path) -> Path:
    """Exact evidence whitelist only; no logs/cache/weights/environment files."""
    target=root.with_suffix('.zip')
    if target.exists():
        raise FileExistsError('Evidence archive already exists; never overwrite')
    allowed = {'session_manifest.json','runtime_audit.json','approval.json','outcome.json','controller_result.json',
               'controller_failure.json','accepted_storyboard.json','scene_prompts.json','timing_summary.json'}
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


def execute(plan: dict, root: Path, *, transport=run_ui_request, cache_dir: Path | str | None = None) -> dict:
    """Transport injection is CPU-test-only; CLI exposes no injected runtime/transport."""
    from src.factory import PipelineConfig,build_pipeline
    from PIL import Image
    effective_cache = str(cache_dir) if cache_dir is not None else str(DEFAULT_KAGGLE_CACHE_DIR)
    config=PipelineConfig(story_backend='qwen',image_backend='sdxl',story_device='cuda:0',image_device='cuda:1',
                          output_dir=root/'render',cache_dir=effective_cache,max_retries=2,base_seed=42)
    started=perf_counter()
    response=None;error_category=None
    with observe(root) as state:
        try:
            pipeline=build_pipeline(config)
            response=transport(pipeline,plan['original_summary'],config.output_root)
        except Exception as exc:error_category=type(exc).__name__
    result=state['comic_result'];controller=state['controller_result']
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
    parser.add_argument('--cache-dir',type=Path,default=None)
    parser.add_argument('--check-model-access',action='store_true')
    parser.add_argument('--execute-approved',action='store_true')
    args=parser.parse_args(argv)
    output_raw=args.output_root
    args.output_root=args.output_root.resolve()
    if args.output_root.is_relative_to(ROOT):
        parser.error('Real evidence must stay outside the Git repository')
    args.output_root.mkdir(parents=True,exist_ok=True)
    root=Path(mkdtemp(prefix='real-e2e-',dir=args.output_root))
    outcome={'status':'not_run','gpu_e2e_pass':False,'reason':'preflight_only'}
    effective_cache=(args.cache_dir if args.cache_dir is not None
                     else DEFAULT_KAGGLE_CACHE_DIR if Path('/kaggle/working').is_dir()
                     else default_hf_hub_cache())
    try:
        plan=validate_plan(args.plan,args.plan_sha256) if args.plan and args.plan_sha256 else None
        if args.execute_approved and (not plan or not plan['gpu_execution_approved'] or not plan['rights_confirmed']):
            raise ValueError('Explicit frozen execution and rights approval required')
        audit=runtime_audit(model_access=args.check_model_access,
                            expected_packages=plan['expected_packages'] if plan else None,
                            cache_dir=effective_cache,
                            output_root=output_raw,
                            probe_dir=root)
        write_json(root/'runtime_audit.json',audit)
        write_json(root/'session_manifest.json',{'source_commit':source_commit(),'execution_requested':args.execute_approved,
                    'model_generate_count':'not_available','pipeline_budget':1,'qwen_invocation_budget':3,
                    'sdxl_scene_budget':4,'visual_review':'pending_human_review'})
        if plan:write_json(root/'approval.json',plan)
        if args.execute_approved:
            if not audit['ready_for_inference']:raise ValueError('Preflight not ready; no weights loaded')
            outcome=execute(plan,root,cache_dir=effective_cache)
        else:outcome['runtime_ready']=audit['ready_for_inference']
    except Exception as exc:
        outcome={'status':'failed_or_not_run','gpu_e2e_pass':False,'error_category':type(exc).__name__}
    write_json(root/'outcome.json',outcome)
    archive=create_archive(root)
    print(json.dumps({'artifact_directory':str(root),'zip':str(archive),'sha256':sha(archive.read_bytes()),'outcome':outcome}))
    return 0 if (not args.execute_approved or outcome.get('gpu_e2e_status')=='awaiting_visual_review') else 2


if __name__=='__main__':raise SystemExit(main())
