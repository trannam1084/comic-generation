"""Fail-closed, read-only experimental resource checks; never install or download."""
from importlib.metadata import version, PackageNotFoundError
import os
from pathlib import Path
import re
import shutil
import sys

GIB = 1024 ** 3


def prepare_hub():
    """Set before Hub import; do not pretend a late environment change is effective."""
    os.environ.setdefault('HF_HUB_DISABLE_XET', '1')
    if os.environ['HF_HUB_DISABLE_XET'] != '1':
        raise RuntimeError('Experimental mode cần HF_HUB_DISABLE_XET=1 trước Hub imports.')
    constants = sys.modules.get('huggingface_hub.constants')
    if constants is not None and getattr(constants, 'HF_HUB_DISABLE_XET', False) is not True:
        raise RuntimeError('Hub đã import với Xet enabled; khởi động process mới, không sửa guard.')


def check_packages(requirements):
    result = {}
    for name, minimum in requirements.items():
        try:
            actual = version(name)
        except PackageNotFoundError:
            raise RuntimeError(f'Experimental dependency thiếu: {name}; không tự cài.') from None
        match = re.match(r'^(\d+)\.(\d+)\.(\d+)', actual)
        if not match or tuple(map(int, match.groups())) < minimum:
            raise RuntimeError(f'Experimental dependency không đạt minimum: {name}; cần review stack riêng.')
        result[name] = actual
    return result


def check_cuda_device(torch, device, minimum_free_gib):
    if type(device) is not str or not re.fullmatch(r'cuda:[0-9]+', device):
        raise ValueError('Experimental device cần explicit cuda:N.')
    index = int(device.split(':')[1])
    if not torch.cuda.is_available() or index >= torch.cuda.device_count():
        raise RuntimeError('Experimental CUDA device không có; không fallback/download.')
    free, total = torch.cuda.mem_get_info(index)
    if free < minimum_free_gib * GIB:
        raise RuntimeError('Experimental GPU không đủ free VRAM trước download; không fallback.')
    return {'device': device, 'name': torch.cuda.get_device_name(index), 'free_bytes': free, 'total_bytes': total}


def available_ram():
    try:
        text = Path('/proc/meminfo').read_text(encoding='ascii')
        return int(re.search(r'^MemAvailable:\s+(\d+) kB$', text, re.M).group(1)) * 1024
    except (OSError, AttributeError, ValueError):
        raise RuntimeError('Không đo được available host RAM; experimental loader dừng.') from None


def check_download_resources(cache_dir, *, minimum_cache_gib, minimum_ram_gib, output_root=None):
    if cache_dir is None:
        raise ValueError('Experimental mode cần explicit cache_dir; không dùng ambient HF cache.')
    cache = Path(cache_dir).expanduser().absolute()
    ancestor = cache
    while not ancestor.exists():
        ancestor = ancestor.parent
    if cache.resolve() != cache or not ancestor.is_dir() or not os.access(ancestor, os.W_OK):
        raise RuntimeError('Experimental cache path không writable hoặc bị redirect.')
    cache_free = shutil.disk_usage(ancestor).free
    required = minimum_cache_gib * GIB
    output = None
    if output_root is not None:
        output = Path(output_root).absolute()
        while not output.exists():
            output = output.parent
        if not output.is_dir() or not os.access(output, os.W_OK):
            raise RuntimeError('Experimental output filesystem không writable.')
        if output.stat().st_dev == ancestor.stat().st_dev:
            required += GIB  # Aggregate once on shared filesystem, not two copies of free bytes.
        elif shutil.disk_usage(output).free < GIB:
            raise RuntimeError('Experimental output filesystem thiếu 1GiB reserve.')
    ram = available_ram()
    if cache_free < required or ram < minimum_ram_gib * GIB:
        raise RuntimeError('Experimental disk/RAM floor không đạt trước download; không giảm guard/fallback.')
    return {'cache_path': str(cache), 'cache_st_dev': ancestor.stat().st_dev,
            'cache_free_bytes': cache_free, 'required_cache_bytes': required,
            'available_ram_bytes': ram, 'required_ram_bytes': minimum_ram_gib * GIB,
            'output_st_dev': output.stat().st_dev if output is not None else None}


def validate_experimental_runtime(config):
    """Explicit CLI/notebook preflight, not called by factory/import. Floors are not fit proofs."""
    prepare_hub()
    requirements = {'torch': (2, 4, 0), 'transformers': (4, 46, 0), 'accelerate': (0, 31, 0)}
    if config.resolved_story_quantization == 'bnb4' or (config.image_backend == 'flux' and config.resolved_flux_quantization == 'bnb4'):
        requirements['bitsandbytes'] = (0, 43, 3)
    if config.image_backend == 'flux':
        requirements.update({'diffusers': (0, 32, 2), 'huggingface-hub': (0, 26, 0),
                             'sentencepiece': (0, 2, 0), 'protobuf': (3, 20, 0)})
    packages = check_packages(requirements)
    import torch
    story = check_cuda_device(torch, config.resolved_story_device,
                             8 if config.resolved_story_quantization == 'bnb4' else 18 if config.story_model_profile == 'qwen7b' else 8)
    image = check_cuda_device(torch, config.resolved_image_device,
        12 if config.image_backend == 'flux' and config.resolved_flux_quantization == 'bnb4' else 26 if config.image_backend == 'flux' else 8)
    resources = check_download_resources(config.resolved_cache_dir,
        minimum_cache_gib=70 if config.image_backend == 'flux' else 40,
        minimum_ram_gib=(32 if config.resolved_flux_offload == 'model' else 24) if config.image_backend == 'flux' else 16,
        output_root=config.output_root)
    return {'packages': packages, 'GPUs': [story, image], 'resources': resources,
            'quantization_validation': 'API profile only; actual allocation/kernel compatibility NOT VERIFIED'}
