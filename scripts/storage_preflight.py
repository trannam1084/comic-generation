"""Conservative, CPU-only storage gate. No weights, cache writes or automatic cleanup."""
from __future__ import annotations

from importlib import import_module
import fnmatch
import os
from pathlib import Path, PurePosixPath
import shutil
from tempfile import gettempdir

GIB = 1024**3
MAX_BYTES = 2**63 - 1
POLICY_VERSION = 'storage-conservative-v1'
CACHE_FLOOR_BYTES = 25 * GIB
MODELS = {
    'qwen': ('Qwen/Qwen2.5-3B-Instruct', 'aa8e72537993ba99e69dfaafa59ed015b17504d1'),
    'sdxl': ('Lykon/dreamshaper-xl-v2-turbo', 'f70ad5bce436c640d23fc02cd0a6ccc787280b6e'),
}


def byte_count(value: object) -> int:
    if type(value) is not int or not 0 <= value <= MAX_BYTES:
        raise ValueError('Invalid or overflowing storage byte count')
    return value


def payload_sizes(models: dict) -> dict[str, int]:
    """Pinned metadata upper inventory; never infer bytes from parameters/model names."""
    from src.image_generator.sdxl_generator import ALLOW_PATTERNS
    if set(models) != set(MODELS):
        raise ValueError('Missing pinned model metadata')
    totals = {}
    for role, (_, revision) in MODELS.items():
        info = models[role]
        if getattr(info, 'sha', None) != revision:
            raise ValueError('Model revision drift')
        siblings = getattr(info, 'siblings', None)
        if not isinstance(siblings, (list, tuple)) or not siblings:
            raise ValueError('Missing model file inventory')
        names = set()
        files = {}
        for item in siblings:
            name = getattr(item, 'rfilename', None)
            if (not isinstance(name, str) or not name or name in names
                    or PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts
                    or '\\' in name or ':' in name):
                raise ValueError('Unsafe or duplicate model file path')
            names.add(name)
            selected = (name not in {'.gitattributes', 'README.md', 'LICENSE'} if role == 'qwen'
                        else any(fnmatch.fnmatchcase(name, p) for p in ALLOW_PATTERNS))
            if selected:
                size = byte_count(getattr(item, 'size', None))
                if size == 0:
                    raise ValueError('Missing model file size')
                files[name] = size
        required = ({'config.json', 'generation_config.json', 'tokenizer_config.json',
                     'tokenizer.json', 'merges.txt', 'vocab.json', 'model.safetensors.index.json'}
                    if role == 'qwen' else {'model_index.json', 'scheduler/scheduler_config.json',
                    'unet/config.json', 'vae/config.json', 'text_encoder/config.json',
                    'text_encoder_2/config.json', 'tokenizer/vocab.json', 'tokenizer_2/vocab.json'})
        if not required <= files.keys() or not any(n.endswith('.safetensors') for n in files):
            raise ValueError('Incomplete runtime file inventory')
        if role == 'sdxl' and not all(n in files for n in (
            'unet/diffusion_pytorch_model.fp16.safetensors',
            'vae/diffusion_pytorch_model.fp16.safetensors',
            'text_encoder/model.fp16.safetensors', 'text_encoder_2/model.fp16.safetensors')):
            raise ValueError('Incomplete SDXL weight inventory')
        totals[role] = byte_count(sum(files.values()))
    return totals


def probe_target(raw: Path | str) -> dict:
    """Resolve the actual existing filesystem; do not mkdir, delete or probe with writes."""
    if not isinstance(raw, (str, Path)) or not str(raw).strip():
        raise ValueError('Invalid storage target')
    path = Path(raw)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Storage target must be absolute without traversal')
    path = path.resolve()
    ancestor = path
    while not ancestor.exists():
        ancestor = ancestor.parent
    if not ancestor.is_dir():
        raise ValueError('Storage ancestor must be a directory')
    st = ancestor.stat()
    readonly = bool(os.statvfs(ancestor).f_flag & os.ST_RDONLY) if hasattr(os, 'statvfs') else None
    if readonly is None:
        raise ValueError('Filesystem writability not available')
    return {'path': str(path), 'existing_ancestor': str(ancestor),
            'target_exists': path.exists(), 'precheck_only': True, 'st_dev': st.st_dev,
            'free_bytes': byte_count(shutil.disk_usage(ancestor).free),
            'writable': not readonly and os.access(ancestor, os.W_OK | os.X_OK)}


def evaluate_storage(probes: dict, sizes: dict, *, xet_disabled: bool) -> dict:
    """A minimum free-space gate, not a measured runtime high-watermark or reservation.

    Charge a full cold payload plus one full duplication/staging payload; never credit
    warm caches, hardlinks or symlinks. Existing occupancy is already reflected in free.
    Xet has no demonstrated bound in v2 and must be effectively disabled.
    """
    if set(probes) != {'qwen_cache', 'sdxl_cache', 'output', 'temp', 'gradio_temp'}:
        raise ValueError('Incomplete storage target inventory')
    if set(sizes) != set(MODELS) or any(byte_count(v) == 0 for v in sizes.values()):
        raise ValueError('Incomplete storage size inventory')
    if type(xet_disabled) is not bool:
        raise ValueError('Effective Xet configuration unknown')
    groups = {}
    errors = [] if xet_disabled else ['xet_storage_bound_not_verified']
    for role, probe in probes.items():
        dev = probe['st_dev']
        if type(dev) is not int or dev < 0 or type(probe['writable']) is not bool:
            raise ValueError('Invalid filesystem observation')
        free = byte_count(probe['free_bytes'])
        group = groups.setdefault(dev, {'st_dev': dev, 'roles': [], 'free_bytes': free,
                                      'components': {}, 'minimum_floor_bytes': 0})
        group['roles'].append(role)
        group['free_bytes'] = min(group['free_bytes'], free)
        if not probe['writable']:
            errors.append('storage_target_not_writable')
        if role.endswith('_cache'):
            model = role.removesuffix('_cache')
            # No claim that 1 GiB staging is sufficient; allow a complete second payload.
            group['components'][model + '_payload_and_duplication'] = byte_count(2 * sizes[model])
            group['components'][model + '_metadata_reserve'] = 32 * 1024**2
            group['components']['cache_safety_reserve'] = 2 * GIB
            group['minimum_floor_bytes'] = CACHE_FLOOR_BYTES
        else:
            # Separate roles reserve separate capacity even if they share a mount.
            # PNGs/ZIP/Gradio copies and temp are estimates, not measured peak usage.
            group['components'][role + '_reserve'] = GIB
    for group in groups.values():
        budget = byte_count(sum(group['components'].values()))
        group['required_bytes'] = max(budget, group['minimum_floor_bytes'])
        group['surplus_bytes'] = group['free_bytes'] - group['required_bytes']
        if group['surplus_bytes'] < 0:
            errors.append('insufficient_storage_on_target_filesystem')
    return {'policy_version': POLICY_VERSION, 'ready': not errors,
            'status': 'PASS' if not errors else 'BLOCKED', 'errors': sorted(set(errors)),
            'filesystems': list(groups.values()), 'payload_bytes': sizes,
            'cache_floor_bytes': CACHE_FLOOR_BYTES, 'effective_xet_disabled': xet_disabled,
            'warm_cache_credit_bytes': 0, 'reserve_basis': 'conservative_estimate_not_measured_peak'}


def audit_storage(models: dict, cache_dir: Path, output_root: Path) -> dict:
    try:
        sizes = payload_sizes(models)
        # Both concrete backends receive cache_dir explicitly; Hub defaults cannot split them.
        from gradio.utils import get_upload_folder
        gradio_temp = Path(get_upload_folder())
        paths = {'qwen_cache': cache_dir, 'sdxl_cache': cache_dir,
                 'output': output_root, 'temp': Path(gettempdir()), 'gradio_temp': gradio_temp}
        probes = {role: probe_target(path) for role, path in paths.items()}
        render_target = probe_target(output_root / 'render')
        if (render_target['st_dev'] != probes['output']['st_dev']
                or not render_target['writable']):
            raise ValueError('Render target is outside the budgeted writable output filesystem')
        effective = import_module('huggingface_hub.constants').HF_HUB_DISABLE_XET
        result = evaluate_storage(probes, sizes, xet_disabled=effective)
        result.update(targets=probes, render_target=render_target, precheck_only=True)
        return result
    except (ValueError, TypeError, AttributeError, OSError, ImportError, OverflowError):
        return {'policy_version': POLICY_VERSION, 'ready': False, 'status': 'BLOCKED',
                'errors': ['storage_evidence_incomplete'], 'filesystems': []}
