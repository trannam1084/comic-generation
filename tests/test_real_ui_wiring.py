"""CPU-only contract tests for optional Qwen+SDXL UI/factory wiring.

No model weights, CUDA kernels, or network calls.
"""
from types import SimpleNamespace
import sys

import pytest

import app
from src.configuration import PipelineConfig
from src.factory import build_pipeline
from src.image_generator.sdxl_generator import SDXLImageGenerator


def test_sdxl_requires_explicit_cuda_image_device():
    with pytest.raises(ValueError, match="explicit image_device"):
        PipelineConfig(image_backend="sdxl")
    with pytest.raises(ValueError, match="explicit image_device"):
        PipelineConfig(image_backend="sdxl", image_device="cuda")
    cfg = PipelineConfig(image_backend="sdxl", image_device="cuda:0")
    assert cfg.resolved_image_device == "cuda:0"


def test_two_real_backends_require_distinct_gpus():
    with pytest.raises(ValueError, match="hai GPU"):
        PipelineConfig(story_backend="qwen", story_device="cuda:0",
                       image_backend="sdxl", image_device="cuda:0")
    cfg = PipelineConfig(story_backend="qwen", story_device="cuda:0",
                         image_backend="sdxl", image_device="cuda:1")
    assert cfg.max_retries == 2


def test_sdxl_factory_is_lazy_and_keeps_mock_default(monkeypatch, tmp_path):
    assert PipelineConfig().image_backend == "mock"
    calls = []
    original = SDXLImageGenerator.__init__

    def spy(self, config=None, **kwargs):
        calls.append(config)
        return original(self, config, **kwargs)

    monkeypatch.setattr(SDXLImageGenerator, "__init__", spy)
    already_loaded = "diffusers" in sys.modules
    build_pipeline(PipelineConfig(image_backend="sdxl", image_device="cuda:0",
                                  output_dir=tmp_path))
    assert len(calls) == 1 and calls[0].device == "cuda:0"
    assert ("diffusers" in sys.modules) == already_loaded


def test_app_real_pipeline_uses_explicit_config(monkeypatch):
    captured = []

    def factory(config):
        captured.append(config)
        return object()

    monkeypatch.setattr(app, "build_pipeline", factory)
    pipeline, config = app.build_real_pipeline()
    assert pipeline is not None
    assert captured == [config]
    assert (config.story_backend, config.image_backend) == ("qwen", "sdxl")
    assert (config.resolved_story_device, config.resolved_image_device) == ("cuda:0", "cuda:1")
    assert config.max_retries == 2
    assert config.resolved_cache_dir is None


def test_real_factory_forwards_cache_dir_to_both_qwen_and_sdxl(monkeypatch, tmp_path):
    cache_path = tmp_path / "unified_hf_cache"
    sdxl_configs = []
    original_init = SDXLImageGenerator.__init__

    def spy_sdxl(self, config=None, **kwargs):
        sdxl_configs.append(config)
        return original_init(self, config, **kwargs)

    monkeypatch.setattr(SDXLImageGenerator, "__init__", spy_sdxl)
    cfg = PipelineConfig(
        story_backend="qwen",
        story_device="cuda:0",
        image_backend="sdxl",
        image_device="cuda:1",
        output_dir=tmp_path / "out",
        cache_dir=cache_path,
    )
    build_pipeline(cfg)
    assert len(sdxl_configs) == 1
    assert sdxl_configs[0].cache_dir == str(cache_path.resolve())
    assert sdxl_configs[0].device == "cuda:1"

    sdxl_only_cfg = PipelineConfig(
        image_backend="sdxl",
        image_device="cuda:0",
        output_dir=tmp_path / "out2",
        cache_dir=cache_path,
    )
    build_pipeline(sdxl_only_cfg)
    assert len(sdxl_configs) == 2
    assert sdxl_configs[1].cache_dir == str(cache_path.resolve())

    captured = []
    monkeypatch.setattr(app, "build_pipeline", lambda c: captured.append(c) or object())
    _, real_cfg = app.build_real_pipeline(cache_dir=cache_path)
    assert captured == [real_cfg]
    assert real_cfg.resolved_cache_dir == str(cache_path.resolve())


def test_real_runtime_fails_without_cuda(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: False, device_count=lambda: 0)
    ))
    with pytest.raises(RuntimeError, match="CUDA"):
        app.validate_real_runtime("cuda:0", "cuda:1")


def test_real_runtime_fails_when_second_gpu_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: True, device_count=lambda: 1)
    ))
    with pytest.raises(RuntimeError, match="Không đủ GPU"):
        app.validate_real_runtime("cuda:0", "cuda:1")


def test_real_cli_does_not_run_inference_during_setup(monkeypatch, tmp_path):
    config = PipelineConfig(story_backend="qwen", story_device="cuda:0",
                            image_backend="sdxl", image_device="cuda:1",
                            output_dir=tmp_path)
    fake_pipeline = object()
    launches = []

    monkeypatch.setattr(app, "build_real_pipeline", lambda **kwargs: (fake_pipeline, config))
    monkeypatch.setattr(app, "validate_real_runtime", lambda *args: None)
    monkeypatch.setattr(app, "create_demo", lambda pipeline, *, demo_mode: (
        launches.append(("create", pipeline, demo_mode)) or SimpleNamespace(
            launch=lambda **kw: launches.append(("launch", kw))
        )
    ))
    app.main(["--real", "--port", "7890"])
    assert launches[0] == ("create", fake_pipeline, False)
    assert launches[1][0] == "launch"
    assert launches[1][1]["server_port"] == 7890
    assert launches[1][1]["allowed_paths"] == [str(tmp_path.resolve())]


def test_real_and_demo_are_mutually_exclusive():
    with pytest.raises(SystemExit):
        app.main(["--real", "--demo"])


def test_offline_preview_needs_real_png_files(tmp_path):
    with pytest.raises(ValueError, match="Chưa có comic.png"):
        app.discover_offline_comics(tmp_path)


def test_offline_preview_accepts_existing_png_and_skips_symlinks(tmp_path):
    from PIL import Image

    album = tmp_path / "story_013"
    album.mkdir()
    file = album / "comic.png"
    Image.new("RGB", (128, 128), "white").save(file)
    previews = app.discover_offline_comics(tmp_path)
    assert previews == {"story_013": file.resolve()}
    with pytest.raises(ValueError):
        app.discover_offline_comics(tmp_path / "missing")


def test_offline_cli_never_builds_or_calls_pipeline(monkeypatch, tmp_path):
    from PIL import Image

    folder = tmp_path / "story_027"
    folder.mkdir()
    Image.new("RGB", (64, 64), "white").save(folder / "comic.png")
    output = []

    class FakeDemo:
        def launch(self, **kwargs):
            output.append(kwargs)

    monkeypatch.setattr(app, "build_pipeline", lambda *a, **kw: pytest.fail("unexpected pipeline"))
    monkeypatch.setattr(app, "create_offline_viewer", lambda previews: FakeDemo())
    app.main(["--offline", "--offline-dir", str(tmp_path), "--port", "7892"])
    assert len(output) == 1
    assert output[0]["server_port"] == 7892
    assert output[0]["allowed_paths"] == [str(tmp_path.resolve())]
