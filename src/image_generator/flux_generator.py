"""Independent FLUX.1-schnell backend. CPU construction; lazy experimental GPU load."""
from dataclasses import dataclass
from pathlib import Path
import re
import time
from typing import Callable

from PIL import Image, ImageStat

from src.model_profiles import FLUX_MODEL_ID, FLUX_REVISION
from src.run_observation import record_event
from .image_generator import BaseImageGenerator, validate_scene_prompts
from .schemas import GeneratedImage, ScenePrompt
from .sdxl_generator import ImageGenerationError


@dataclass(frozen=True)
class FluxConfig:
    repo_id: str = FLUX_MODEL_ID
    revision: str = FLUX_REVISION
    device: str = 'cuda:1'
    cache_dir: str | Path | None = None
    quantization: str = 'bnb4'
    offload: str = 'none'
    width: int = 1024
    height: int = 1024
    num_inference_steps: int = 4
    guidance_scale: float = 0.0
    max_sequence_length: int = 256

    def __post_init__(self):
        if (self.repo_id, self.revision) != (FLUX_MODEL_ID, FLUX_REVISION):
            raise ValueError('FLUX experimental profile chỉ hỗ trợ đúng pinned schnell model.')
        if type(self.device) is not str or not re.fullmatch(r'cuda:[0-9]+', self.device):
            raise ValueError('FLUX cần explicit cuda:N; không BF16/auto device selection.')
        if type(self.quantization) is not str or self.quantization not in {'none', 'bnb4'}:
            raise ValueError('FLUX quantization chỉ hỗ trợ none hoặc bnb4.')
        if type(self.offload) is not str or self.offload not in {'none', 'model'}:
            raise ValueError('FLUX offload chỉ hỗ trợ none hoặc model.')
        for name in ['width', 'height']:
            value = getattr(self, name)
            if type(value) is not int or not 256 <= value <= 1024 or value % 16:
                raise ValueError('FLUX kích thước cần integer 256–1024, chia hết cho16.')
        if type(self.num_inference_steps) is not int or self.num_inference_steps != 4:
            raise ValueError('Schnell experimental profile pin4steps.')
        if type(self.guidance_scale) not in {int, float} or self.guidance_scale != 0:
            raise ValueError('Schnell cần guidance_scale=0, không dùng SDXL CFG.')
        if type(self.max_sequence_length) is not int or self.max_sequence_length != 256:
            raise ValueError('Schnell pin max_sequence_length=256.')
        if self.cache_dir is not None and not isinstance(self.cache_dir, (str, Path)):
            raise TypeError('FLUX cache_dir cần path hoặc None.')


def _load_flux(config):
    from src.experimental_runtime import prepare_hub, check_packages, check_cuda_device, check_download_resources
    prepare_hub()
    requirements = {'torch': (2, 4, 0), 'diffusers': (0, 32, 2), 'transformers': (4, 46, 0),
                    'accelerate': (0, 31, 0), 'huggingface-hub': (0, 26, 0),
                    'sentencepiece': (0, 2, 0), 'protobuf': (3, 20, 0)}
    if config.quantization == 'bnb4':
        requirements['bitsandbytes'] = (0, 43, 3)
    check_packages(requirements)
    import torch
    check_cuda_device(torch, config.device, minimum_free_gib=12 if config.quantization == 'bnb4' else 26)
    check_download_resources(config.cache_dir, minimum_cache_gib=52,
                             minimum_ram_gib=32 if config.offload == 'model' else 24)
    from diffusers import FluxPipeline, FluxTransformer2DModel, FlowMatchEulerDiscreteScheduler
    from transformers import T5EncoderModel
    kwargs = dict(revision=config.revision, cache_dir=str(config.cache_dir),
                  torch_dtype=torch.float16, use_safetensors=True)
    components = {}
    if config.quantization == 'bnb4':
        from diffusers import BitsAndBytesConfig as DiffusersQuantization
        from transformers import BitsAndBytesConfig as TransformersQuantization
        qargs = dict(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                     bnb_4bit_compute_dtype=torch.float16, bnb_4bit_use_double_quant=True)
        components['transformer'] = FluxTransformer2DModel.from_pretrained(config.repo_id,
            subfolder='transformer', quantization_config=DiffusersQuantization(**qargs),
            device_map={'': config.device}, **kwargs)
        components['text_encoder_2'] = T5EncoderModel.from_pretrained(config.repo_id,
            subfolder='text_encoder_2', quantization_config=TransformersQuantization(**qargs),
            device_map={'': config.device}, **kwargs)
    if config.quantization == 'bnb4' and any(getattr(part, 'is_loaded_in_4bit', False) is not True for part in components.values()):
        raise ImageGenerationError('FLUX NF4 requested but transformer/T5 are not verified4bit; no fallback.')
    pipeline = FluxPipeline.from_pretrained(config.repo_id, **components, **kwargs)
    if not isinstance(pipeline.scheduler, FlowMatchEulerDiscreteScheduler):
        raise ImageGenerationError('Pinned FLUX scheduler không phải FlowMatchEulerDiscreteScheduler; dừng.')
    pipeline.set_progress_bar_config(disable=True)
    if config.offload == 'model':
        pipeline.enable_model_cpu_offload(gpu_id=int(config.device.split(':')[1]), device='cuda')
    elif config.quantization == 'bnb4':
        # Quantized components are already pinned. Never whole-pipeline .to or BF16 cast.
        pipeline.text_encoder.to(config.device)
        pipeline.vae.to(config.device)
    else:
        pipeline.to(config.device)
    pipeline.vae.enable_slicing()
    pipeline.vae.enable_tiling()
    return pipeline


def _generator(device, seed):
    import torch
    return torch.Generator(device=device).manual_seed(seed)


class FluxImageGenerator(BaseImageGenerator):
    name = 'flux'

    def __init__(self, config=None, *, pipeline_loader: Callable | None = None, generator_factory: Callable | None = None):
        self.config = config if config is not None else FluxConfig()
        if not isinstance(self.config, FluxConfig):
            raise TypeError('config cần FluxConfig.')
        if any(h is not None and not callable(h) for h in (pipeline_loader, generator_factory)):
            raise TypeError('FLUX test hooks cần callable.')
        self._loader = pipeline_loader if pipeline_loader is not None else _load_flux
        self._generator = generator_factory if generator_factory is not None else _generator
        self.execution_mode = 'injected' if pipeline_loader is not None else 'diffusers'
        self._pipeline = None
        self.model_load_sec = None

    def generate(self, prompt: ScenePrompt, seed: int) -> GeneratedImage:
        if not isinstance(prompt, ScenePrompt) or type(prompt.scene_index) is not int or prompt.scene_index not in (1, 2, 3, 4):
            raise ValueError('FLUX cần aligned ScenePrompt.')
        if not isinstance(prompt.prompt, str) or not prompt.prompt.strip() or not isinstance(prompt.negative_prompt, str):
            raise ValueError('FLUX prompt text không hợp lệ.')
        prompt.prompt.encode('utf-8'); prompt.negative_prompt.encode('utf-8')
        if type(seed) is not int or seed < 0:
            raise ValueError('FLUX seed cần integer không âm.')
        record_event('flux_generate', {'execution_mode': self.execution_mode})
        if self._pipeline is None:
            start = time.perf_counter()
            loaded = self._loader(self.config)
            if loaded is None or not callable(loaded):
                raise ImageGenerationError('FLUX loader không trả pipeline; không fallback.')
            self._pipeline = loaded
            self.model_load_sec = time.perf_counter() - start
        start = time.perf_counter()
        c = self.config
        metrics = {'peak_allocated_vram_bytes': None, 'process_max_rss_bytes': None}
        if self.execution_mode == 'diffusers':
            import torch
            torch.cuda.synchronize(c.device)
            torch.cuda.reset_peak_memory_stats(c.device)
        try:
            # Schnell does not use SDXL-style negative prompting or CFG.
            result = self._pipeline(prompt=prompt.prompt, guidance_scale=c.guidance_scale,
                num_inference_steps=c.num_inference_steps, max_sequence_length=c.max_sequence_length,
                width=c.width, height=c.height, generator=self._generator(c.device, seed))
        finally:
            if self.execution_mode == 'diffusers':
                try:
                    import resource
                    import sys
                    torch.cuda.synchronize(c.device)
                    metrics['peak_allocated_vram_bytes'] = torch.cuda.max_memory_allocated(c.device)
                    if sys.platform == 'linux':
                        metrics['process_max_rss_bytes'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
                except Exception:
                    pass  # Unavailable resource measurements never mask the original inference error.
            record_event('flux_call', {'scene_index': prompt.scene_index, 'seed': seed,
                'model_id': c.repo_id, 'revision': c.revision, 'execution_mode': self.execution_mode, **metrics})
        images = getattr(result, 'images', None)
        if not isinstance(images, (list, tuple)) or len(images) != 1 or not isinstance(images[0], Image.Image):
            raise ImageGenerationError('FLUX phải trả đúng một Pillow image; không thay ảnh lỗi.')
        image = images[0]
        if image.size != (c.width, c.height):
            raise ImageGenerationError('FLUX image dimensions không khớp.')
        stats = ImageStat.Stat(image.convert('L'))
        if stats.mean[0] < 5 or stats.stddev[0] < 5:
            raise ImageGenerationError('FLUX ảnh đen/trống; không tạo mock thay thế.')
        return GeneratedImage(scene_index=prompt.scene_index, image=image, seed=seed, backend=self.name,
            elapsed_sec=time.perf_counter()-start, params={'repo_id': c.repo_id, 'revision': c.revision,
                'dtype': 'float16', 'quantization': c.quantization, 'offload': c.offload,
                'quantization_verification': 'loaded_4bit' if self.execution_mode == 'diffusers' and c.quantization == 'bnb4' else 'not_available',
                'device': c.device, 'width': c.width, 'height': c.height,
                'num_inference_steps': c.num_inference_steps, 'guidance_scale': c.guidance_scale,
                'max_sequence_length': c.max_sequence_length, 'negative_prompt_policy': 'not_used_by_schnell',
                'scheduler': type(self._pipeline.scheduler).__name__ if getattr(self._pipeline, 'scheduler', None) is not None else None,
                'expected_scheduler': 'FlowMatchEulerDiscreteScheduler', 'execution_mode': self.execution_mode,
                'model_load_sec': self.model_load_sec, **metrics})
