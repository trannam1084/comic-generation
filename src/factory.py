"""Shared mock/Qwen story factory; build không load model hoặc đọc ambient config."""

from collections.abc import Callable
from dataclasses import fields
from typing import Any

from src.configuration import PipelineConfig, PROJECT_ROOT, load_pipeline_config
from src.model_profiles import qwen_model

from src.comic_renderer.renderer import ComicRenderer
from src.image_generator.image_generator import BaseImageGenerator, MockImageGenerator
from src.image_generator.prompt_builder import PromptBuilder
from src.pipeline import ComicPipeline, PromptStage, StoryStage
from src.pipeline_adapters import ImageStageAdapter, RepairStoryStageAdapter, RenderStageAdapter
from src.story_generator.backend import StoryBackend
from src.story_generator.mock_backend import MockStoryBackend
from src.story_generator.repair import BoundedRepairController, RepairBackend
from src.storyboard.compat import LegacyPromptBuilderAdapter


def build_pipeline(
    config: PipelineConfig | None = None, *,
    initial_backend: StoryBackend | None = None,
    repair_backend: RepairBackend | None = None,
    story_stage: StoryStage | None = None,
    prompt_stage: PromptStage | None = None,
    image_backend: BaseImageGenerator | None = None,
    renderer_backend: ComicRenderer | None = None,
    qwen_loader: Callable[..., tuple[Any, Any, Any]] | None = None,
    story_prompt_profile: str = "character_grounded",
    allow_uncertain_language: bool = False,
) -> ComicPipeline:
    """Explicit dependencies ưu tiên default constructors; config không đọc environment/YAML."""
    if type(allow_uncertain_language) is not bool:
        raise TypeError("allow_uncertain_language phải là bool.")
    if qwen_loader is not None and not callable(qwen_loader):
        raise TypeError("qwen_loader phải là callable test loader.")
    from src.story_generator.grounded_prompts import prompt_builders
    prompt_builders(story_prompt_profile)
    if config is None:
        config = PipelineConfig()
    if not isinstance(config, PipelineConfig):
        raise TypeError("config phải là PipelineConfig; không nhận mapping/YAML path.")
    # Revalidate frozen dataclass để phát hiện caller bypass __init__.
    config = PipelineConfig(**{field.name: getattr(config, field.name) for field in fields(PipelineConfig)})
    if story_stage is not None and (initial_backend is not None or repair_backend is not None or config.max_retries != 0):
        raise ValueError("story_stage explicit không được kết hợp story backends/retry config.")
    if config.story_backend == "qwen":
        if story_stage is not None or initial_backend is not None or repair_backend is not None:
            raise ValueError("Qwen selection không nhận story-stage/backend override; dùng qwen_loader test seam.")
        # Import module nhẹ khi được chọn; constructor không load GPU packages/weights.
        from src.story_generator.qwen_backend import MODEL_ID, MODEL_REVISION, QwenStoryBackend
        model_options = {}
        if config.story_model_profile != 'qwen3b' or config.resolved_story_quantization != 'none':
            model_options = {'model_profile': config.story_model_profile, 'quantization': config.resolved_story_quantization}
        qwen = QwenStoryBackend(device=config.resolved_story_device, cache_dir=config.resolved_cache_dir,
                               loader=qwen_loader, prompt_profile=story_prompt_profile, **model_options)
        initial_backend = repair_backend = qwen
    elif qwen_loader is not None:
        raise ValueError("qwen_loader chỉ dùng với explicit qwen mode.")
    if story_stage is None:
        if config.max_retries > 0 and repair_backend is None:
            raise ValueError("Repair budget dương cần explicit repair_backend; không có mock fallback repair.")
        initial = initial_backend if initial_backend is not None else MockStoryBackend()
        story_stage = RepairStoryStageAdapter(BoundedRepairController(initial, repair_backend, max_retries=config.max_retries))
    sdxl_settings = None
    flux_settings = None
    if config.image_backend == 'sdxl' and image_backend is not None:
        from src.image_generator.sdxl_generator import SDXLImageGenerator
        if (not isinstance(image_backend, SDXLImageGenerator)
                or image_backend.config.device != config.resolved_image_device):
            raise ValueError("SDXL selection cần SDXLImageGenerator trên đúng image_device; không thay bằng mock.")
        sdxl_settings = image_backend.config
    if config.image_backend == 'flux' and image_backend is not None:
        from src.image_generator.flux_generator import FluxImageGenerator
        if (not isinstance(image_backend, FluxImageGenerator)
                or image_backend.config.device != config.resolved_image_device
                or image_backend.config.quantization != config.resolved_flux_quantization
                or image_backend.config.offload != config.resolved_flux_offload):
            raise ValueError('FLUX selection cần đúng FluxImageGenerator/device/quantization/offload; không fallback.')
        flux_settings = image_backend.config
    if image_backend is None:
        if config.image_backend == 'sdxl':
            # Lazy imports and construction: GPU weights are loaded only on generate().
            from src.image_generator.sdxl_generator import SDXLConfig, SDXLImageGenerator
            sdxl_settings = SDXLConfig(device=config.resolved_image_device, cache_dir=config.resolved_cache_dir)
            image_backend = SDXLImageGenerator(sdxl_settings)
        elif config.image_backend == 'flux':
            from src.image_generator.flux_generator import FluxConfig, FluxImageGenerator
            flux_settings = FluxConfig(device=config.resolved_image_device, cache_dir=config.resolved_cache_dir,
                quantization=config.resolved_flux_quantization, offload=config.resolved_flux_offload)
            image_backend = FluxImageGenerator(flux_settings)
        else:
            image_backend = MockImageGenerator()
    return ComicPipeline(
        story_stage,
        prompt_stage if prompt_stage is not None else LegacyPromptBuilderAdapter(PromptBuilder()),
        ImageStageAdapter(image_backend, base_seed=config.base_seed),
        RenderStageAdapter(renderer_backend if renderer_backend is not None else ComicRenderer(), output_root=config.output_root),
        enforce_english=config.image_backend in {"sdxl", "flux"},
        allow_uncertain_language=allow_uncertain_language and config.image_backend in {"sdxl", "flux"},
        provenance={
            "story_backend": config.story_backend, "image_backend": config.image_backend,
            "allow_uncertain_language": allow_uncertain_language and config.image_backend in {"sdxl", "flux"},
            "story_device": config.resolved_story_device, "image_device": config.resolved_image_device,
            "prompt_profile": story_prompt_profile,
            "initial_prompt_version": prompt_builders(story_prompt_profile)[1],
            "repair_prompt_version": prompt_builders(story_prompt_profile)[3],
            "max_retries": config.max_retries, "base_seed": config.base_seed,
            "cache_dir": config.resolved_cache_dir,
            "models": {
                "qwen": {"id": qwen_model(config.story_model_profile)[0], "revision": qwen_model(config.story_model_profile)[1],
                         "profile": config.story_model_profile, "quantization": config.resolved_story_quantization,
                         "compute_dtype": "float16", "max_new_tokens": 1024, "do_sample": False}
                if config.story_backend == "qwen" else None,
                "image": {"id": sdxl_settings.repo_id, "revision": sdxl_settings.revision}
                if config.image_backend == "sdxl" else
                {"id": flux_settings.repo_id, "revision": flux_settings.revision,
                 "quantization": flux_settings.quantization, "offload": flux_settings.offload,
                 "compute_dtype": "float16", "num_inference_steps": 4, "guidance_scale": 0.0}
                if config.image_backend == "flux" else None,
            },
        },
    )
