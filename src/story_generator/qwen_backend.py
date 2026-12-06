"""Qwen backend lazy-load; CPU tests inject loader, không cần GPU packages."""

from copy import deepcopy
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import math
import platform
import re
from time import perf_counter
from typing import Any, Callable
from uuid import uuid4

from src.model_profiles import qwen_model, qwen_quantization
from .prompts import PROMPT_VERSION, build_story_messages
from .repair import RepairFeedback
from .repair_prompts import REPAIR_PROMPT_VERSION, build_repair_messages
from .grounded_prompts import prompt_builders


MODEL_ID = "Qwen/Qwen2.5-3B-Instruct"
MODEL_REVISION = "aa8e72537993ba99e69dfaafa59ed015b17504d1"


def _load_qwen_components(
    *, model_id: str, revision: str, device: str, cache_dir: str | None
) -> tuple[Any, Any, Any]:
    """Chỉ được gọi qua load/generate rõ ràng; không auto device_map/quantization."""
    try:
        import torch
    except ImportError as exc:
        raise RuntimeError("Qwen inference cần PyTorch riêng; không thuộc CPU requirements.") from exc
    device_index = int(device.split(":")[1])
    if not torch.cuda.is_available() or device_index >= torch.cuda.device_count():
        raise RuntimeError(f"Thiết bị {device} không khả dụng; không fallback sang CPU/mock.")
    try:
        from transformers import AutoModelForCausalLM, AutoTokenizer
    except ImportError as exc:
        raise RuntimeError("Qwen inference cần Transformers trong môi trường Kaggle riêng.") from exc

    tokenizer = AutoTokenizer.from_pretrained(
        model_id, revision=revision, trust_remote_code=False, cache_dir=cache_dir
    )
    model = AutoModelForCausalLM.from_pretrained(
        model_id,
        revision=revision,
        dtype=torch.float16,
        trust_remote_code=False,
        use_safetensors=True,
        cache_dir=cache_dir,
    )
    return tokenizer, model, torch


def _load_qwen_4bit_components(*, model_id, revision, device, cache_dir):
    """NF4 on one explicit CUDA device; no auto-map, CPU fallback or post-load .to."""
    from src.experimental_runtime import check_packages, check_cuda_device, check_download_resources, prepare_hub
    prepare_hub()
    check_packages({'torch': (2, 4, 0), 'transformers': (4, 46, 0),
                    'accelerate': (0, 26, 0), 'bitsandbytes': (0, 43, 3)})
    import torch
    check_cuda_device(torch, device, minimum_free_gib=8)
    check_download_resources(cache_dir, minimum_cache_gib=25, minimum_ram_gib=8)
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    quantization = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
        bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.float16)
    tokenizer = AutoTokenizer.from_pretrained(model_id, revision=revision, trust_remote_code=False, cache_dir=cache_dir)
    model = AutoModelForCausalLM.from_pretrained(model_id, revision=revision,
        torch_dtype=torch.float16, quantization_config=quantization,
        device_map={'': device}, trust_remote_code=False, use_safetensors=True, cache_dir=cache_dir)
    return tokenizer, model, torch


def _load_qwen_7b_fp16_components(**kwargs):
    from src.experimental_runtime import prepare_hub, check_packages, check_cuda_device, check_download_resources
    prepare_hub()
    check_packages({'torch': (2, 4, 0), 'transformers': (4, 46, 0), 'accelerate': (0, 31, 0)})
    import torch
    check_cuda_device(torch, kwargs['device'], minimum_free_gib=18)
    check_download_resources(kwargs['cache_dir'], minimum_cache_gib=25, minimum_ram_gib=16)
    return _load_qwen_components(**kwargs)


def _package_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


class QwenStoryBackend:
    """Một model/tokenizer trên một GPU rõ ràng; không thread-safe hoặc auto retry."""

    def __init__(
        self,
        *,
        device: str = "cuda:0",
        max_new_tokens: int = 1024,
        repetition_penalty: float = 1.0,
        cache_dir: str | None = None,
        loader: Callable[..., tuple[Any, Any, Any]] | None = None,
        prompt_profile: str = "baseline",
        model_profile: str = "qwen3b",
        quantization: str | None = None,
    ) -> None:
        prompt_builders(prompt_profile)
        self._prompt_profile = prompt_profile
        self._model_id, self._revision = qwen_model(model_profile)
        self._model_profile = model_profile
        self._quantization = qwen_quantization(model_profile, quantization)
        if not isinstance(device, str) or re.fullmatch(r"cuda:[0-9]+", device) is None:
            raise ValueError("Chọn một GPU rõ ràng dạng cuda:N; không tự phân phối model.")
        if type(max_new_tokens) is not int or max_new_tokens <= 0:
            raise ValueError("max_new_tokens phải là integer dương.")
        if (
            type(repetition_penalty) not in (int, float)
            or not math.isfinite(repetition_penalty)
            or repetition_penalty <= 0
        ):
            raise ValueError("repetition_penalty phải là số hữu hạn lớn hơn 0.")
        self._device = device
        self._cache_dir = cache_dir
        self._parameters = {
            "do_sample": False,
            "max_new_tokens": max_new_tokens,
            "num_beams": 1,
            "num_return_sequences": 1,
            "repetition_penalty": float(repetition_penalty),
            "return_dict_in_generate": False,
            "output_scores": False,
        }
        self._loader = loader if loader is not None else (_load_qwen_4bit_components if self._quantization == "bnb4" else _load_qwen_7b_fp16_components if model_profile == "qwen7b" else _load_qwen_components)
        self._execution_mode = "injected" if loader is not None else "transformers"
        self._components: tuple[Any, Any, Any] | None = None
        self._last_run: dict[str, Any] | None = None
        self._last_review: dict[str, Any] | None = None
        self._last_repair: dict[str, Any] | None = None

    @property
    def model_provenance(self):
        return {"model_id": self._model_id, "revision": self._revision,
                "model_profile": self._model_profile, "quantization": self._quantization,
                "compute_dtype": "float16", "weight_bits": 4 if self._quantization == "bnb4" else 16}

    @property
    def prompt_profile(self) -> str:
        """Historical direct backend defaults to baseline; factory selects grounding."""
        return self._prompt_profile

    @property
    def generation_parameters(self) -> dict[str, Any]:
        """Caller không sửa trực tiếp cấu hình bên trong instance."""
        return deepcopy(self._parameters)

    @property
    def last_run(self) -> dict[str, Any] | None:
        """Snapshot story generation gần nhất; review không thay đổi dữ liệu này."""
        return deepcopy(self._last_run)

    def load(self) -> None:
        """Explicit load hoặc gọi lazy từ generate; cache sau khi load thành công."""
        if self._components is not None:
            return
        tokenizer, model, runtime = self._loader(
            model_id=self._model_id, revision=self._revision,
            device=self._device, cache_dir=self._cache_dir,
        )
        if self._quantization == "none":
            model.to(self._device)
        model.eval()
        self._components = tokenizer, model, runtime

    def generate(self, summary: str) -> str:
        """Trả decoded continuation nguyên trạng; parsing/repair không thuộc backend."""
        if self._prompt_profile == "baseline":
            builder, version = build_story_messages, PROMPT_VERSION
        else:
            builder, version, _, _ = prompt_builders(self._prompt_profile)
        return self._generate_messages(
            lambda: builder(summary), purpose="story_generation", prompt_version=version
        )

    @property
    def last_review(self) -> dict[str, Any] | None:
        """Snapshot của review gần nhất; không ghi đè last_run của story generation."""
        return deepcopy(self._last_review)

    def review(self, messages: list[dict[str, str]], *, prompt_version: str) -> str:
        """Custom system/user messages trên cùng components; một call, không parse/retry."""
        def prepare() -> list[dict[str, str]]:
            if not isinstance(prompt_version, str) or not prompt_version.strip():
                raise ValueError("Review cần prompt version không rỗng.")
            if type(messages) is not list or len(messages) != 2:
                raise ValueError("Review cần list gồm một system và một user message.")
            for message, role in zip(messages, ("system", "user")):
                if (type(message) is not dict or set(message) != {"role", "content"}
                        or message["role"] != role or not isinstance(message["content"], str)
                        or not message["content"].strip()):
                    raise ValueError("Review message phải có role/content hợp lệ, không extra fields.")
            return deepcopy(messages)

        return self._generate_messages(prepare, purpose="semantic_review", prompt_version=prompt_version)

    @property
    def last_repair(self) -> dict[str, Any] | None:
        """Snapshot repair gần nhất; độc lập với story generation và semantic review."""
        return deepcopy(self._last_repair)

    def generate_repair(self, feedback: RepairFeedback) -> str:
        """Một repair call trên cùng cached runtime; controller chịu trách nhiệm validation."""
        if self._prompt_profile == "baseline":
            builder, version = build_repair_messages, REPAIR_PROMPT_VERSION
        else:
            _, _, builder, version = prompt_builders(self._prompt_profile)
        return self._generate_messages(
            lambda: builder(feedback), purpose="story_repair", prompt_version=version,
        )

    def _generate_messages(
        self, prepare: Callable[[], list[dict[str, str]]], *, purpose: str, prompt_version: str
    ) -> str:
        routes = {
            "story_generation": "_last_run",
            "semantic_review": "_last_review",
            "story_repair": "_last_repair",
        }
        if not isinstance(purpose, str) or purpose not in routes:
            raise ValueError("Unsupported inference purpose; không tạo call hoặc load model.")
        run = {
            "model_id": self._model_id, "revision": self._revision,
            "model_profile": self._model_profile, "quantization": self._quantization,
            "weight_bits": 4 if self._quantization == "bnb4" else 16,
            "quantization_settings": ({"load_in_4bit": True, "quant_type": "nf4", "double_quant": True,
                                       "compute_dtype": "float16"} if self._quantization == "bnb4" else None),
            "quantization_verification": "not_available",
            "prompt_version": prompt_version, "purpose": purpose, "call_id": uuid4().hex,
            "generation_parameters": self.generation_parameters,
            "device": self._device, "precision": "float16", "batch_size": 1,
            "execution_mode": self._execution_mode,
            "model_generation_config": None,
            "package_versions": {"python": platform.python_version()},
            "input_tokens": None, "generated_tokens": None,
            "generation_latency_seconds": None, "peak_allocated_vram_bytes": None,
            "gpu_model": None, "raw_output": None, "hit_max_new_tokens": None,
            "validation_outcome": "not_checked", "error_category": None,
        }
        setattr(self, routes[purpose], run)
        phase = "input"
        try:
            messages = prepare()
            run["messages"] = messages
            run["prompt_sha256"] = hashlib.sha256(
                json.dumps(messages, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            phase = "load"
            self.load()
            tokenizer, model, runtime = self._components
            model_config = getattr(model, "generation_config", None)
            if model_config is not None:
                run["model_generation_config"] = model_config.to_dict()
            measured = self._execution_mode == "transformers"
            if measured and self._quantization == "bnb4":
                if getattr(model, "is_loaded_in_4bit", False) is not True:
                    raise RuntimeError("Qwen NF4 requested but loaded model is not verified4bit; no fallback.")
                run["quantization_verification"] = "loaded_4bit"
            if measured:
                run["package_versions"].update({
                    name: _package_version(name)
                    for name in ("torch", "transformers", "huggingface-hub", "safetensors", "bitsandbytes", "accelerate")
                })
                run["gpu_model"] = runtime.cuda.get_device_name(self._device)

            phase = "tokenization"
            chat_text = tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
            inputs = tokenizer(
                chat_text, return_tensors="pt", add_special_tokens=False
            ).to(self._device)
            if inputs["input_ids"].shape[0] != 1:
                raise ValueError("QwenStoryBackend chỉ hỗ trợ batch size 1.")
            input_length = inputs["input_ids"].shape[1]
            run["input_tokens"] = input_length
            parameters = self.generation_parameters
            if tokenizer.eos_token_id is not None:
                parameters["pad_token_id"] = tokenizer.eos_token_id
            run["generation_parameters"] = deepcopy(parameters)

            phase = "generation"
            if measured:
                runtime.cuda.synchronize(self._device)
                runtime.cuda.reset_peak_memory_stats(self._device)
            start = perf_counter() if measured else None
            with runtime.inference_mode():
                output_ids = model.generate(**inputs, **parameters)
            if measured:
                runtime.cuda.synchronize(self._device)
                run["generation_latency_seconds"] = perf_counter() - start
                run["peak_allocated_vram_bytes"] = runtime.cuda.max_memory_allocated(self._device)
            if output_ids.shape[0] != 1 or output_ids.shape[1] < input_length:
                raise ValueError("Model phải trả một sequence gồm input và continuation.")
            continuation = output_ids[0, input_length:]
            count = continuation.numel()
            run["generated_tokens"] = count
            run["hit_max_new_tokens"] = count >= parameters["max_new_tokens"]
            phase = "decode"
            raw_output = tokenizer.decode(
                continuation, skip_special_tokens=True, clean_up_tokenization_spaces=False
            )
            run["raw_output"] = raw_output
            return raw_output
        except Exception:
            run["error_category"] = f"{phase}_error"
            raise
