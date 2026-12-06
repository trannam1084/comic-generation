"""Gradio UI cho AI Comic Generation.

UI chỉ phụ thuộc vào một hợp đồng duy nhất do nhóm trưởng chốt:
    result = pipeline.generate(summary)
với result.comic_path, result.storyboard, result.images (và result.prompts).
UI không tự dựng Story Generator hay Comic Pipeline riêng.

Chế độ demo dùng pipeline dùng chung của nhóm (src.factory.build_pipeline) với backend mock:
    python app.py --demo
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from src.configuration import PipelineConfig
from src.factory import build_pipeline
from src.pipeline import ComicPipeline, ComicResult, PipelineContractError
from src.pipeline_adapters import StoryStageError
from src.image_generator.image_generator import validate_scene_prompts
from src.storyboard.schema import Storyboard
from src.run_observation import RunRecorder, RecordingError, observe_run, source_identity, record_event

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "outputs"
DEMO_OUTPUT_DIR = OUTPUT_DIR / "demo_ui"
REAL_OUTPUT_DIR = OUTPUT_DIR / "real_ui"
PRIVATE_RUN_DIR = OUTPUT_DIR / "private_real_runs"
OFFLINE_PREVIEW_DIR = OUTPUT_DIR / "offline_previews"
EXAMPLE_STORYBOARD = ROOT / "examples" / "storyboard.json"

EXPECTED_PANELS = 4
MAX_ERROR_CHARS = 300

BUSY_MESSAGE = "Đang tạo truyện tranh... Khi chạy model thật bước này có thể mất vài phút."
DEMO_BANNER = (
    "## CHẾ ĐỘ DEMO\n"
    "Đang dùng **backend mock dùng chung** của nhóm: story mock (storyboard mẫu cố định) và "
    "**ảnh mock** (không phải kết quả từ LLM hay model sinh ảnh thật). "
    "Với backend mock, hãy dùng ví dụ bên dưới ô nhập."
)


class PipelineLike(Protocol):
    def generate(self, summary: str) -> ComicResult:
        """Hợp đồng duy nhất mà UI dùng."""
        ...


@dataclass(frozen=True)
class UIOutput:
    """Dữ liệu đã định dạng sẵn cho các thành phần giao diện."""

    ok: bool
    status: str
    gallery: list[tuple[Any, str]]
    comic_path: str | None
    storyboard_json: str
    prompts_text: str
    run_info: str


class _InvalidResult(ValueError):
    """Kết quả pipeline không đạt kiểm tra tối thiểu của UI."""

    def __init__(self, message: str, category: str = "result"):
        super().__init__(message)
        self.category = category if category in {"comic_path", "images", "prompts", "unreadable"} else "result"


# ---------------------------------------------------------------------------
# Lọc thông tin nhạy cảm trước khi đưa lỗi lên giao diện hoặc ghi log
# ---------------------------------------------------------------------------
_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_WINDOWS_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\)[^\s'\"<>|]*")
_POSIX_PATH_RE = re.compile(r"(?<![\w:/.\-])/(?:[\w.\-+@~]+/)*[\w.\-+@~]+")
_BEARER_RE = re.compile(r"\bbearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_KEY_VALUE_RE = re.compile(
    r"\b(api[_-]?key|access[_-]?token|token|secret|password|passwd|authorization|credentials?)\b"
    r"(\s*[:=]\s*)(\S+)",
    re.IGNORECASE,
)
_TOKEN_RE = re.compile(
    r"\b(?:hf_|ghp_|gho_|ghs_|github_pat_|sk-|xox[abprs]-)[A-Za-z0-9_\-]{8,}|\bAKIA[0-9A-Z]{12,}\b"
)


def sanitize_message(text: object) -> str:
    """Che đường dẫn nội bộ, URL, token và mật khẩu; gộp xuống dòng và cắt ngắn."""
    cleaned = str(text)
    cleaned = _URL_RE.sub("<url>", cleaned)
    cleaned = _WINDOWS_PATH_RE.sub("<đường dẫn>", cleaned)
    cleaned = _BEARER_RE.sub("Bearer <đã ẩn>", cleaned)
    cleaned = _KEY_VALUE_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}<đã ẩn>", cleaned)
    cleaned = _TOKEN_RE.sub("<đã ẩn>", cleaned)
    cleaned = _POSIX_PATH_RE.sub("<đường dẫn>", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > MAX_ERROR_CHARS:
        cleaned = cleaned[:MAX_ERROR_CHARS].rstrip() + "…"
    return cleaned


def _error(message: str) -> UIOutput:
    return UIOutput(False, f"LỖI: {message}", [], None, "", "", "")


def _describe(exc: BaseException) -> str:
    """Tên loại lỗi cộng thông điệp đã lọc (không bao giờ dùng str(exc) thô)."""
    safe = sanitize_message(exc)
    return f"{type(exc).__name__}: {safe}" if safe else type(exc).__name__


def _public_error_name(exc: BaseException) -> str:
    """Only standard error types/canonical stage errors, never arbitrary backend text."""
    name = type(exc).__name__
    if type(exc).__module__ == "builtins" or name in {
        "ImageGenerationError", "CharacterConsistencyError", "ContentConsistencyError",
        "VisualTextPolicyError", "RecordingError",
    }:
        return name
    return "BackendError"


def _validate_result(result: object, *, expected_image_backend: str | None = None) -> None:
    """Kiểm tra tối thiểu trước khi báo thành công. Thông báo lỗi không chứa đường dẫn."""
    comic_path = getattr(result, "comic_path", None)
    try:
        path = Path(comic_path)  # type: ignore[arg-type]
        usable = path.is_file() and path.stat().st_size > 0
    except (TypeError, OSError):
        usable = False
    if not usable:
        raise _InvalidResult("comic_path không tồn tại hoặc là file rỗng", "comic_path")
    if not isinstance(result, ComicResult) or path.is_symlink():
        raise _InvalidResult("Kết quả không đọc được: cần ComicResult và comic PNG hợp lệ", "unreadable")
    from PIL import Image

    with Image.open(path) as comic:
        if comic.format != "PNG":
            raise _InvalidResult("Comic phải là PNG")
        comic.verify()
    Storyboard.model_validate(result.storyboard)

    for name in ("images", "prompts"):
        items = getattr(result, name, None)
        if not isinstance(items, (list, tuple)) or len(items) != EXPECTED_PANELS:
            got = len(items) if isinstance(items, (list, tuple)) else "không phải danh sách"
            raise _InvalidResult(f"cần đúng {EXPECTED_PANELS} {name}, nhận {got}", name)

    scenes = getattr(getattr(result, "storyboard", None), "scenes", None)
    if not isinstance(scenes, (list, tuple)) or len(scenes) != EXPECTED_PANELS:
        raise _InvalidResult(f"storyboard cần đúng {EXPECTED_PANELS} cảnh")
    validate_scene_prompts(result.prompts)
    if [image.scene_index for image in result.images] != [1, 2, 3, 4]:
        raise _InvalidResult("Thứ tự ảnh phải là 1–4")
    if any(not isinstance(image.image, Image.Image) for image in result.images):
        raise _InvalidResult("Mọi ảnh phải là Pillow image")
    if expected_image_backend is not None and any(
        image.backend != expected_image_backend for image in result.images
    ):
        raise _InvalidResult("Image backend không khớp chế độ đã chọn; không fallback")


def _format_result(result: ComicResult, elapsed_sec: float) -> UIOutput:
    images_by_index = {g.scene_index: g for g in result.images}

    gallery: list[tuple[Any, str]] = []
    info_lines: list[str] = []
    for scene in result.storyboard.scenes:
        generated = images_by_index[scene.index]
        gallery.append((generated.image, f"Cảnh {scene.index}: {scene.caption_vi}"))
        info_lines.append(
            f"Cảnh {scene.index}: backend={sanitize_message(generated.backend)}, seed={generated.seed}, "
            f"thời gian={generated.elapsed_sec:.2f}s, "
            f"model={sanitize_message(generated.params.get('repo_id', 'not_available'))}, "
            f"revision={sanitize_message(generated.params.get('revision', 'not_available'))}"
        )
    info_lines.append(f"Tổng thời gian toàn pipeline: {elapsed_sec:.2f}s")

    prompts_text = "\n\n".join(
        f"[Cảnh {p.scene_index}]\nPrompt: {p.prompt}\nNegative: {p.negative_prompt}"
        for p in result.prompts
    )
    return UIOutput(
        ok=True,
        status=f"Hoàn thành trong {elapsed_sec:.2f}s.",
        gallery=gallery,
        comic_path=str(result.comic_path),
        storyboard_json=result.storyboard.model_dump_json(indent=2),
        prompts_text=prompts_text,
        run_info="\n".join(info_lines),
    )


def _run_generation(pipeline: PipelineLike, summary: object, *, expected_image_backend: str | None = None) -> UIOutput:
    """Gọi pipeline và định dạng kết quả. Lỗi được báo rõ nhưng đã lọc, không thay bằng ảnh giả."""
    if not isinstance(summary, str) or not summary.strip():
        return _error("Vui lòng nhập tóm tắt truyện trước khi tạo.")

    start = time.perf_counter()
    # Chỉ ghi độ dài, không ghi nội dung tóm tắt của người dùng.
    logger.info("Gọi pipeline.generate một lần (độ dài tóm tắt: %d ký tự)", len(summary))
    try:
        # Truyền nguyên văn: pipeline so khớp summary với input gốc nên UI không strip hay chuẩn hóa.
        result = pipeline.generate(summary)
    except StoryStageError as exc:
        # Không bao giờ dùng str(exc), exc.result, exc.attempts hay __cause__: có thể chứa raw output.
        category = getattr(exc, "category", "unknown_failure")
        if category not in {"input_failure", "backend_failure", "backend_error", "budget_exhausted", "controller_exception",
                            "invalid_controller_result", "invalid_accepted_result"}:
            category = "unknown_failure"
        record_event("failure", {"stage": "story", "category": category})
        logger.error("Bước tạo truyện thất bại (loại: %s)", category)
        return _error(
            f"Bước tạo truyện thất bại (loại: {category}). "
            "Chi tiết không được hiển thị để tránh lộ dữ liệu."
        )
    except PipelineContractError as exc:
        # Chỉ ghi thông điệp đã lọc, không ghi traceback (có thể chứa đường dẫn nội bộ).
        record_event("failure", {"stage": "contract", "category": "PipelineContractError"})
        logger.error("Pipeline trả dữ liệu sai hợp đồng (PipelineContractError).")
        stage = exc.stage if exc.stage in {"story", "prompts", "images", "render"} else "contract"
        return _error(f"Dữ liệu giữa các bước không hợp lệ ({stage}: PipelineContractError).")
    except Exception as exc:  # noqa: BLE001 - hiển thị lỗi (đã lọc) cho người dùng, không nuốt lỗi
        category = _public_error_name(exc)
        record_event("failure", {"stage": "pipeline", "category": category})
        logger.error("Pipeline thất bại (%s).", category)
        return _error(f"Không tạo được truyện tranh ({category}).")

    elapsed = time.perf_counter() - start
    try:
        _validate_result(result, expected_image_backend=expected_image_backend)
        if result.storyboard.summary != summary:
            raise _InvalidResult("Summary không khớp input gốc")
        return _format_result(result, elapsed)
    except _InvalidResult as exc:
        record_event("failure", {"stage": "result", "category": "InvalidResult"})
        logger.error("Kết quả pipeline không đạt kiểm tra tối thiểu (InvalidResult).")
        reason = {"comic_path": "comic_path không hợp lệ", "images": "images không hợp lệ",
                  "prompts": "prompts không hợp lệ", "unreadable": "Kết quả không đọc được"}.get(exc.category, "InvalidResult")
        return _error(f"Kết quả pipeline không hợp lệ ({reason}).")
    except Exception as exc:  # noqa: BLE001
        category = _public_error_name(exc)
        record_event("failure", {"stage": "result", "category": category})
        logger.error("Không đọc được kết quả pipeline (%s).", category)
        return _error(f"Pipeline trả kết quả không đọc được ({category}).")


def _new_recorder(summary, record_private_raw, request_id):
    return RunRecorder(PRIVATE_RUN_DIR, served_roots=(REAL_OUTPUT_DIR, DEMO_OUTPUT_DIR, OFFLINE_PREVIEW_DIR),
                       source=source_identity(ROOT), summary=summary, raw_allowed=record_private_raw, run_id=request_id)


def run_generation(pipeline: PipelineLike, summary: object, *, expected_image_backend: str | None = None,
                   record_private_raw: bool = False, _recorder: RunRecorder | None = None) -> UIOutput:
    """Real UI requests get private diagnostics; mock/offline do not record stories."""
    if expected_image_backend not in {"sdxl", "flux"}:
        return _run_generation(pipeline, summary, expected_image_backend=expected_image_backend)
    recorder = _recorder
    request_id = recorder.run_id if recorder is not None else uuid4().hex
    try:
        if recorder is None:
            recorder = _new_recorder(summary, record_private_raw, request_id)
        if recorder.data["finished_utc"] is not None:
            raise RecordingError()
        with observe_run(recorder):
            started = time.perf_counter()
            output = _run_generation(pipeline, summary, expected_image_backend=expected_image_backend)
            record_event("pipeline_wall", {"seconds": time.perf_counter() - started})
            if output.ok and recorder.data["output_provenance"] is None:
                path = Path(output.comic_path)
                record_event("output", {"comic_path": str(path), "comic_sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
            failures = [e["data"]["category"] for e in recorder.data["events"] if e["kind"] == "failure"]
            recorder.finish("technical_complete_semantic_not_checked" if output.ok else
                            (failures[-1] if failures else "input_failure"))
        status = output.status + f" [run_id={recorder.run_id}]"
        if output.ok:
            status += " Hoàn tất kỹ thuật; ngữ nghĩa chưa được xác nhận."
        return replace(output, status=status, run_info=output.run_info + "\n" + recorder.public_summary())
    except RecordingError:
        logger.error("Diagnostic private không khả dụng; lần chạy dừng.")
        suffix = f" run_id={request_id}"
        return _error("Không ghi được diagnostic private; không tiếp tục generation." + suffix)


def load_example_summary() -> str | None:
    """Lấy summary mẫu từ fixture chuẩn của nhóm để làm ví dụ bấm nhanh."""
    import json

    try:
        data = json.loads(EXAMPLE_STORYBOARD.read_text(encoding="utf-8"))
        summary = data["summary"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return summary if isinstance(summary, str) else None


def create_demo(pipeline: PipelineLike, *, demo_mode: bool, record_private_raw: bool = False):
    """Dựng giao diện Gradio quanh một pipeline. Import gradio trễ để test CPU không cần gradio.

    demo_mode bắt buộc (keyword-only): người gọi phải quyết định có hiện biểu ngữ DEMO hay không.
    """
    import gradio as gr

    is_demo = bool(demo_mode)
    status_prefix = "[DEMO] " if is_demo else ""
    provenance = getattr(pipeline, 'provenance', {})
    provenance = provenance if isinstance(provenance, dict) else {}
    image_backend = provenance.get('image_backend', 'sdxl')
    model = (provenance.get('models') or {}).get('qwen') or {}

    with gr.Blocks(title="AI Comic Generation (DEMO)" if is_demo else "AI Comic Generation") as demo:
        gr.Markdown(
            "# AI Comic Generation\n"
            "Nhập tóm tắt truyện bằng tiếng Việt, hệ thống tạo truyện tranh đúng 4 khung."
        )
        if is_demo:
            gr.Markdown(DEMO_BANNER)
        else:
            gr.Markdown(f"**Chế độ REAL (experimental):** Qwen sinh Storyboard, {image_backend.upper()} vẽ 4 ảnh. "
                        "Không fallback khi model gặp lỗi. Structural Validation không xác nhận đúng ngữ nghĩa. "
                        "GPU E2E của bản tích hợp này chưa được nghiệm thu.")
        summary_box = gr.Textbox(
            label="Tóm tắt truyện (tiếng Việt)",
            lines=5,
            placeholder="Ví dụ: Thỏ thách rùa thi chạy...",
        )
        example = load_example_summary()
        if example is not None:
            gr.Examples(examples=[[example]], inputs=summary_box, label="Ví dụ")
        run_button = gr.Button("Tạo truyện tranh", variant="primary")
        status_box = gr.Textbox(label="Trạng thái", interactive=False)

        gallery = gr.Gallery(label="4 khung truyện", columns=4, object_fit="contain", height=360)
        comic_image = gr.Image(label="Truyện tranh 2×2", type="filepath", interactive=False)
        download = gr.File(label="Tải ảnh truyện tranh (PNG)", interactive=False)

        with gr.Accordion("Storyboard và prompts", open=False):
            storyboard_box = gr.Code(label="Storyboard JSON", language="json", interactive=False)
            prompts_box = gr.Textbox(label="Image prompts", lines=10, interactive=False)
        info_box = gr.Textbox(label="Thông tin lần chạy (model, seed, thời gian)", lines=6, interactive=False)

        outputs = [status_box, gallery, comic_image, download, storyboard_box, prompts_box, info_box]

        def on_click(summary: str):
            prepared = None
            if not is_demo:
                request_id = uuid4().hex
                try:
                    prepared = _new_recorder(summary, record_private_raw, request_id)
                except RecordingError:
                    yield f"LỖI: Diagnostic private không khả dụng. run_id={request_id}", [], None, None, "", "", ""
                    return
            try:
                busy = status_prefix + BUSY_MESSAGE
                if prepared is not None:
                    busy += f" [run_id={prepared.run_id}]"
                yield busy, [], None, None, "", "", ""
                out = run_generation(pipeline, summary, expected_image_backend="mock" if is_demo else image_backend,
                                     **({"record_private_raw": True} if record_private_raw else {}),
                                     **({"_recorder": prepared} if prepared is not None else {}))
            finally:
                if prepared is not None and prepared.data["finished_utc"] is None and not prepared._failed:
                    try:
                        prepared.finish("interrupted_before_completion")
                    except RecordingError:
                        logger.error("Diagnostic private bị gián đoạn; không tự thử lại.")
            yield (
                status_prefix + out.status,
                out.gallery,
                out.comic_path,
                out.comic_path,
                out.storyboard_json,
                out.prompts_text,
                ("Chế độ: MOCK; story=mock; image=mock\n" if is_demo else
                 f"Chế độ: REAL; story=qwen; image={image_backend}\n"
                 f"{model.get('id', 'not_available')} @ {model.get('revision', 'not_available')}\n") + out.run_info,
            )

        run_button.click(on_click, inputs=summary_box, outputs=outputs, concurrency_limit=1)
    return demo


# ---------------------------------------------------------------------------
# Chế độ demo: pipeline dùng chung của nhóm với backend mock
# ---------------------------------------------------------------------------
def build_demo_pipeline() -> tuple[ComicPipeline, PipelineConfig]:
    """Dựng pipeline dùng chung (src.factory.build_pipeline) với backend mock, ghi vào outputs/demo_ui.

    Không truyền image_backend nên factory dùng ảnh mock mặc định. Từ chối chạy nếu cấu hình mặc định
    không còn là story mock, để biểu ngữ DEMO không bao giờ nói sai.
    """
    config = PipelineConfig(output_dir=DEMO_OUTPUT_DIR)
    if config.story_backend != "mock":
        raise RuntimeError("Chế độ demo chỉ chạy với story backend mock.")
    return build_pipeline(config), config


def build_real_pipeline(*, story_device: str = "cuda:0", image_device: str = "cuda:1",
                        allow_uncertain_language: bool = False,
                        story_model_profile: str = 'qwen3b', image_model_profile: str = 'sdxl',
                        story_quantization: str | None = None, flux_quantization: str | None = None,
                        flux_offload: str | None = None, cache_dir: str | None = None) -> tuple[ComicPipeline, PipelineConfig]:
    """Qwen + SDXL thật, mỗi model trên GPU riêng. Constructor không tải weights."""
    config = PipelineConfig(
        story_backend="qwen",
        image_backend=image_model_profile,
        story_model_profile=story_model_profile, story_quantization=story_quantization,
        flux_quantization=flux_quantization, flux_offload=flux_offload, cache_dir=cache_dir,
        story_device=story_device,
        image_device=image_device,
        output_dir=REAL_OUTPUT_DIR,
    )
    return build_pipeline(config, allow_uncertain_language=allow_uncertain_language), config


def validate_real_runtime(story_device: str, image_device: str) -> None:
    """Kiểm tra có đủ hai GPU trước khi mở UI; không tải weights hoặc chạy inference."""
    # Validate syntax and distinct physical indices before importing GPU packages.
    PipelineConfig(story_backend="qwen", image_backend="sdxl",
                   story_device=story_device, image_device=image_device)
    try:
        import torch
    except ImportError as exc:
        raise RuntimeError(
            "Chế độ --real yêu cầu PyTorch/CUDA; cài requirements-llm.txt và requirements-image.txt trên Kaggle."
        ) from exc
    if not torch.cuda.is_available():
        raise RuntimeError("Chế độ --real yêu cầu CUDA, không fallback sang ảnh mock.")
    selected = [int(device.split(":")[1]) for device in (story_device, image_device)]
    if any(index >= torch.cuda.device_count() for index in selected):
        raise RuntimeError("Không đủ GPU CUDA cho Qwen và SDXL trên hai GPU tách biệt.")


def validate_offline_provenance(candidate: Path) -> dict[str, str]:
    """Kiểm tra receipt do người bàn giao cung cấp; không tự xác nhận license/AI origin."""
    from pydantic import BaseModel, ConfigDict, Field
    from typing import Literal

    class Provenance(BaseModel):
        model_config = ConfigDict(strict=True, extra="forbid")
        schema_version: Literal["1"]
        image_backend: Literal["sdxl"]
        model_id: str = Field(min_length=1)
        model_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
        source_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
        source_run_id: str = Field(min_length=1)
        comic_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
        usage_permission: Literal["approved_internal_use"]
        approved_by: str = Field(min_length=1)

    receipt = candidate.with_name("provenance.json")
    try:
        if receipt.is_symlink() or not receipt.is_file() or receipt.stat().st_size > 16384:
            raise ValueError("Missing/unsafe provenance")
        def unique_pairs(pairs):
            data = {}
            for key, value in pairs:
                if key in data:
                    raise ValueError("Duplicate provenance key")
                data[key] = value
            return data
        data = Provenance.model_validate(json.loads(receipt.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs))
        if any(not value.strip() for value in data.model_dump().values()):
            raise ValueError("Blank provenance")
        if hashlib.sha256(candidate.read_bytes()).hexdigest() != data.comic_sha256:
            raise ValueError("Checksum mismatch")
    except Exception:
        raise ValueError("Comic offline cần provenance.json hợp lệ, SHA-256 khớp và xác nhận quyền dùng nội bộ của người bàn giao.") from None
    return data.model_dump()


def discover_offline_comics(root: Path, *, require_provenance: bool = False) -> dict[str, Path]:
    """Chỉ nhận các comic.png thực có trong thư mục con, không tạo ảnh thay thế."""
    from PIL import Image, UnidentifiedImageError

    root = root.resolve()
    if not root.is_dir():
        raise ValueError("Chưa có thư mục truyện offline. Sao chép comic PNG đã duyệt vào outputs/offline_previews/<story_id>/comic.png.")
    previews: dict[str, Path] = {}
    for candidate in sorted(root.glob("*/comic.png")):
        if candidate.is_symlink() or candidate.parent.is_symlink() or not candidate.is_file():
            continue
        try:
            with Image.open(candidate) as im:
                if im.format != "PNG":
                    raise ValueError("Ảnh truyện offline phải là PNG.")
                im.verify()
        except (OSError, UnidentifiedImageError) as exc:
            raise ValueError("Phát hiện comic.png hỏng; hãy kiểm tra artifacts đã sao chép.") from exc
        if require_provenance:
            validate_offline_provenance(candidate)
        previews[candidate.parent.name] = candidate.resolve()
    if not previews:
        raise ValueError("Chưa có comic.png hợp lệ trong các thư mục truyện offline.")
    return previews


def create_offline_viewer(previews: dict[str, Path]):
    """Hiển thị file ảnh đã sinh từ trước; không gọi pipeline.generate hay AI."""
    import gradio as gr

    if not previews:
        raise ValueError("Chưa có comic offline được duyệt.")
    for path in previews.values():
        validate_offline_provenance(path)
    names = list(previews)
    first = names[0]

    def choose(name: str):
        if name not in previews:
            raise ValueError("Truyện được chọn không tồn tại.")
        path_value = previews[name]
        if path_value.is_symlink() or path_value.parent.is_symlink():
            raise ValueError("Đường dẫn offline đã thay đổi.")
        validate_offline_provenance(path_value)
        path = str(previews[name])
        return path, path

    with gr.Blocks(title="Comic Generation — Ảnh có sẵn (OFFLINE)") as demo:
        gr.Markdown("# Xem truyện SDXL đã tạo trước (OFFLINE)\n"
                    "**Đây là các PNG có sẵn, KHÔNG phải AI đang sinh ảnh.** "
                    "Nguồn SDXL và quyền dùng nội bộ theo receipt của người bàn giao; checksum không chứng minh chất lượng hay quyền pháp lý.")
        selected = gr.Dropdown(choices=names, value=first, label="Truyện đã chuẩn bị")
        comic = gr.Image(value=str(previews[first]), label="Comic PNG (có sẵn)", type="filepath")
        file = gr.File(value=str(previews[first]), label="Tải comic PNG (có sẵn)")
        selected.change(choose, inputs=selected, outputs=[comic, file])
    return demo


def launch_kwargs(port: int, output_root: Path, *, share: bool = False,
                  auth: tuple[str, str] | None = None) -> dict[str, Any]:
    """Tham số launch của chế độ demo: chỉ cho phép phục vụ file trong thư mục output của demo."""
    if share and (auth is None or not all(isinstance(v, str) and v.strip() for v in auth)):
        raise ValueError("Remote share cần authentication explicit; không mở public UI không mật khẩu.")
    kwargs = {"server_port": port, "server_name": "127.0.0.1",
              "allowed_paths": [str(Path(output_root).resolve())], "share": share,
              "blocked_paths": [str(PRIVATE_RUN_DIR.resolve())]}
    if auth is not None:
        kwargs["auth"] = auth
    return kwargs


def main(argv: list[str] | None = None) -> None:
    global REAL_OUTPUT_DIR, PRIVATE_RUN_DIR
    parser = argparse.ArgumentParser(description="Gradio UI cho AI Comic Generation")
    mode = parser.add_mutually_exclusive_group(required=False)
    mode.add_argument("--demo", action="store_true", help="CPU mock demo (một summary mẫu)")
    mode.add_argument("--real", action="store_true", help="Qwen + SDXL thật trên hai GPU CUDA")
    mode.add_argument("--offline", action="store_true", help="xem PNG có sẵn, không chạy AI")
    parser.add_argument("--story-device", default="cuda:0", help="Qwen GPU cho --real, mặc định cuda:0")
    parser.add_argument("--image-device", default="cuda:1", help="SDXL GPU cho --real, mặc định cuda:1")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--offline-dir", type=Path, default=OFFLINE_PREVIEW_DIR)
    parser.add_argument("--share", action="store_true", help="opt-in Gradio tunnel có mật khẩu; chỉ khi nền tảng cho phép")
    parser.add_argument("--record-private-raw", action="store_true", help="chỉ --real: lưu raw/history private khi người vận hành có quyền")
    parser.add_argument("--allow-uncertain-language", action="store_true", help="chỉ --real: cho qua language=uncertain có ghi diagnostic; unsupported vẫn bị chặn")
    parser.add_argument('--story-model-profile', choices=['qwen3b', 'qwen7b'])
    parser.add_argument('--image-model-profile', choices=['sdxl', 'flux'])
    parser.add_argument('--story-quantization', choices=['none', 'bnb4'])
    parser.add_argument('--flux-quantization', choices=['none', 'bnb4'])
    parser.add_argument('--flux-offload', choices=['none', 'model'])
    parser.add_argument('--cache-dir', help='explicit shared HF cache; required for experimental models')
    parser.add_argument('--output-dir', type=Path, help='real comic root; diagnostics stay in a private sibling')
    args = parser.parse_args(argv)
    profile_options = {k: getattr(args, k) for k in ('story_model_profile', 'image_model_profile',
        'story_quantization', 'flux_quantization', 'flux_offload', 'cache_dir') if getattr(args, k) is not None}
    if (profile_options or args.output_dir is not None) and not args.real:
        raise SystemExit('Model/cache/output options chỉ dùng với --real.')
    if args.output_dir is not None:
        REAL_OUTPUT_DIR = args.output_dir.expanduser().resolve()
        PRIVATE_RUN_DIR = REAL_OUTPUT_DIR.parent / ('private_' + REAL_OUTPUT_DIR.name + '_runs')
    if args.allow_uncertain_language and not args.real:
        raise SystemExit("--allow-uncertain-language chỉ dùng với --real.")
    if args.record_private_raw and not args.real:
        raise SystemExit("--record-private-raw chỉ dùng với --real và dữ liệu được phép lưu riêng tư.")
    auth = None
    if args.share:
        user, password = os.environ.get("COMIC_UI_USER", ""), os.environ.get("COMIC_UI_PASSWORD", "")
        if not user.strip() or not password.strip():
            raise SystemExit("--share cần COMIC_UI_USER và COMIC_UI_PASSWORD qua môi trường/Secrets; không đưa mật khẩu vào CLI.")
        auth = (user, password)
    remote_options = {"share": True, "auth": auth} if args.share else {}

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not args.demo and not args.real and not args.offline:
        raise SystemExit("Chọn chế độ: `python app.py --demo`, `python app.py --offline` hoặc `python app.py --real`.")
    if args.offline:
        try:
            previews = discover_offline_comics(args.offline_dir)
            viewer = create_offline_viewer(previews)
        except ValueError as exc:
            raise SystemExit(sanitize_message(exc)) from None
        viewer.launch(**launch_kwargs(args.port, args.offline_dir, **remote_options))
        return

    if args.real:
        # Từ chối cấu hình 1 GPU trước khi tải model; không fallback sang mock.
        pipeline, config = build_real_pipeline(
            story_device=args.story_device, image_device=args.image_device,
            allow_uncertain_language=args.allow_uncertain_language, **profile_options,
        )
        try:
            validate_real_runtime(config.resolved_story_device, config.resolved_image_device)
            if config.story_model_profile != 'qwen3b' or config.image_backend == 'flux' or config.resolved_story_quantization != 'none':
                from src.experimental_runtime import validate_experimental_runtime
                validate_experimental_runtime(config)
        except (ValueError, RuntimeError) as exc:
            raise SystemExit(sanitize_message(exc)) from None
    else:
        pipeline, config = build_demo_pipeline()
    demo = create_demo(pipeline, demo_mode=args.demo,
                       **({"record_private_raw": True} if args.record_private_raw else {}))
    Path(config.output_root).mkdir(parents=True, exist_ok=True)
    options = launch_kwargs(args.port, config.output_root, **remote_options)
    demo.launch(**options)


if __name__ == "__main__":
    main()
