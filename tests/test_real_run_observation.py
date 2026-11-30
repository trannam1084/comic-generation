"""Synthetic CPU tests; generated fixture pixels are never SDXL quality evidence."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
from dataclasses import replace
import socket
from types import SimpleNamespace

import pytest
from PIL import Image

import app
from src.factory import PipelineConfig, build_pipeline
from src.image_generator.sdxl_generator import SDXLConfig, SDXLImageGenerator
from src.run_observation import RunRecorder, RecordingError, observe_run, record_event
from src.storyboard.visual_text_policy import check_text
from src.storyboard.compat import LegacyPromptBuilderAdapter
from src.image_generator.prompt_builder import PromptBuilder
from src.storyboard.validator import StoryboardValidator
from test_qwen_repair_backend import factory as runtime_factory


def payload():
    return {"summary": "Lan trồng cây, tưới nước rồi thu hoạch.",
            "characters": [{"id": "người_làm_vườn", "visual": "Lan wears a blue shirt."}],
            "scenes": [{"index": i, "caption_vi": f"Lan chăm sóc cây ở bước {i}.",
                        "image_prompt_en": f"A gardener waters a plant. Scene {i}.",
                        "characters": ["người_làm_vườn"]} for i in range(1, 5)]}


@pytest.fixture(autouse=True)
def isolated_ui(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "PRIVATE_RUN_DIR", tmp_path / "private")
    monkeypatch.setattr(app, "REAL_OUTPUT_DIR", tmp_path / "render")
    monkeypatch.setattr(app, "DEMO_OUTPUT_DIR", tmp_path / "demo")
    monkeypatch.setattr(app, "OFFLINE_PREVIEW_DIR", tmp_path / "offline")
    monkeypatch.setattr(app, "source_identity", lambda root: {"commit": "synthetic", "tracked_changes": False})
    def denied(*args, **kwargs):
        raise AssertionError("Network forbidden in CPU fixture tests")
    monkeypatch.setattr(socket, "getaddrinfo", denied)
    for name in ["connect", "connect_ex", "sendto"]:
        monkeypatch.setattr(socket.socket, name, denied)


def setup(p, tmp_path, outputs=None, image_error=None, prompt_stage=None, allow_uncertain_language=False):
    rig = runtime_factory.__wrapped__()(*(outputs if outputs is not None else [json.dumps(p, ensure_ascii=False)]))
    loads, calls = [], []
    def generate(**kwargs):
        calls.append(kwargs)
        if image_error is not None:
            raise image_error
        return SimpleNamespace(images=[Image.effect_noise((256, 256), 50).convert("RGB")])
    def load(config):
        loads.append(config)
        return generate
    images = SDXLImageGenerator(SDXLConfig(device="cuda:1", width=256, height=256),
                               pipeline_loader=load, generator_factory=lambda device, seed: seed)
    pipeline = build_pipeline(PipelineConfig(story_backend="qwen", image_backend="sdxl",
        story_device="cuda:0", image_device="cuda:1", output_dir=tmp_path / "render"),
        qwen_loader=rig.loader, image_backend=images, prompt_stage=prompt_stage,
        allow_uncertain_language=allow_uncertain_language)
    return pipeline, rig, loads, calls


def records():
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(app.PRIVATE_RUN_DIR.glob("*/diagnostics.json"))]


@pytest.mark.parametrize("broken", [0, 1, 3])
def test_initial_repair_exhaustion_and_exact_call_accounting(tmp_path, broken):
    p = payload(); raw = json.dumps(p, ensure_ascii=False)
    outputs = ["{broken"] * broken + ([raw] if broken < 3 else [])
    pipeline, rig, loads, calls = setup(p, tmp_path, outputs)
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl", record_private_raw=True)
    data = records()[0]
    assert data["controller_status"] == {0: "accepted_initial", 1: "accepted_after_repair", 3: "budget_exhausted"}[broken]
    assert data["attempt_count"] == len(rig.model.calls) == min(broken + 1, 3)
    assert data["repair_attempts"] == min(broken, 2) and data["initial_attempts"] == 1
    assert data["internal_model_generate_count"] is None
    assert data["configuration"]["prompt_profile"] == "character_grounded"
    assert data["configuration"]["initial_prompt_version"] == "storyboard-v1.4-character-grounded-001"
    assert data["attempts"][0]["raw_output"] == outputs[0]
    assert data["attempts"][0]["validation_report"] is not None
    if broken:
        feedback = data["attempts"][1]["feedback"]
        assert feedback["previous_raw_output"] == outputs[0] and feedback["original_summary"] == p["summary"]
    if broken < 3:
        assert out.ok and data["sdxl_scene_calls"] == len(calls) == 4
        assert all(data["gates"][n]["semantic_validity"] == "not_checked" for n in ["character", "content", "language"])
        assert data["gates"]["language"]["status"] == "supported_english"
        assert len(data["output_provenance"]["files"]) == 5
    else:
        assert not out.ok and not loads and not calls
        assert data["gates"]["language"]["status"] == "not_reached"
    assert data["run_id"] in out.run_info and data["controller_status"] in out.run_info


@pytest.mark.parametrize("field", ["visual", "base", "scene4"])
def test_vietnamese_text_blocks_entire_batch_before_loader(tmp_path, field):
    p = payload()
    if field == "visual":
        p["characters"][0]["visual"] = "Một người làm vườn mặc áo xanh."
    else:
        p["scenes"][3 if field == "scene4" else 0]["image_prompt_en"] = "Một người làm vườn tưới cây."
    pipeline, rig, loads, calls = setup(p, tmp_path)
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    data = records()[0]
    assert not out.ok and not loads and not calls and len(rig.model.calls) == 1
    assert data["controller_status"] == "accepted_initial" and data["repair_attempts"] == 0
    assert data["gates"]["language"]["status"] == "unsupported"
    assert len(data["gates"]["language"]["fields"]) == 13
    assert data["outcome"] == "VisualTextPolicyError"
    assert data["attempts"][0]["validation_report"]["structural_validity"] == "passed"


@pytest.mark.parametrize("text,summary,status", [
    ("Lan wears a blue dress.", "Lan đi dạo.", "supported_english"),
    ("José carries an astrolabe.", "José đi dạo.", "supported_english"),
    ("A gardener near a café.", "Một người làm vườn.", "supported_english"),
    ("Hạnh wears a turquoise coat.", "Hạnh đi dạo.", "supported_english"),
    ("Nguoi lam vuon mac ao xanh.", "", "unsupported"),
    ("A gardener mặc áo xanh.", "", "unsupported"),
    ("Un jardinero con camisa azul.", "", "uncertain"),
    ("qzx vbn zxc.", "", "uncertain"),
    ("太郎 走る", "", "uncertain"),
    ("A fox\x00 walks.", "", "unsupported"),
    ("Olivia carries a book.", "Không biết nhân vật nào.", "uncertain"),
])
def test_text_eligibility_evidence_not_ascii_or_unicode(text, summary, status):
    report = check_text(text, ("synthetic",), original_summary=summary)
    assert report.status == status
    assert report.sha256 == hashlib.sha256(text.encode()).hexdigest()


def test_safe_logging_raw_opt_in_and_failure_evidence(tmp_path, caplog):
    p = payload(); p["summary"] += " SYNTHETIC_PRIVATE_STORY_SENTINEL."
    pipeline, rig, loads, calls = setup(p, tmp_path, image_error=RuntimeError("RAW_PRIVATE_EXCEPTION_SENTINEL password=not-a-real-secret"))
    with caplog.at_level(logging.INFO):
        out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    data = records()[0]
    assert not out.ok and len(calls) == data["sdxl_scene_calls"] == 1
    for sentinel in ["SYNTHETIC_PRIVATE_STORY_SENTINEL", "RAW_PRIVATE_EXCEPTION_SENTINEL", "not-a-real-secret"]:
        assert sentinel not in caplog.text and sentinel not in out.status and sentinel not in out.run_info
    assert "original_summary" not in data and "raw_output" not in data["attempts"][0]
    assert data["gates"]["content"] and data["gates"]["character"]


def test_initial_backend_failure_does_not_load_image(tmp_path):
    p = payload(); pipeline, rig, loads, calls = setup(p, tmp_path, [RuntimeError("private detail")])
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    data = records()[0]
    assert not out.ok and data["controller_status"] == "backend_failure"
    assert data["attempt_count"] == 1 and data["sdxl_scene_calls"] == 0 and not loads


def test_distinct_runs_no_stale_state_and_private_permissions(tmp_path):
    p = payload(); raw = json.dumps(p)
    pipeline, rig, loads, calls = setup(p, tmp_path, [raw, "bad", "bad", "bad"])
    first = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    second = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    data = records()
    assert first.ok and not second.ok and len({r["run_id"] for r in data}) == 2
    assert sorted(r["repair_attempts"] for r in data) == [0, 2]
    assert sum(r["sdxl_scene_calls"] for r in data) == len(calls) == 4
    for file in app.PRIVATE_RUN_DIR.glob("*/diagnostics.json"):
        assert file.stat().st_mode & 0o777 == 0o600
        assert not file.resolve().is_relative_to(app.REAL_OUTPUT_DIR.resolve())


@pytest.mark.parametrize("kind", ["identity", "reference"])
def test_existing_consistency_gates_still_stop_sdxl(tmp_path, kind):
    p = {"summary": "Một chú cáo đi trong rừng.", "characters": [{"id": "f", "visual": "A fox with orange fur."}],
         "scenes": [{"index": i, "caption_vi": "Chú cáo đi trong rừng.", "image_prompt_en": "A cow walks in a forest." if kind == "identity" else "A fox walks in a forest.", "characters": ["f"] if kind == "identity" else []} for i in range(1, 5)]}
    pipeline, rig, loads, calls = setup(p, tmp_path)
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    data = records()[0]
    assert not out.ok and len(rig.model.calls) == 1 and not loads and not calls
    assert data["controller_status"] == "accepted_initial"
    assert data["gates"]["character" if kind == "identity" else "content"]["blocked"]
    assert data["gates"]["language"]["status"] == "not_reached"
    assert data["semantic_validity"] == ("failed" if kind == "identity" else "not_checked")


def test_contexts_are_isolated_and_restored(tmp_path):
    def work(number):
        r = RunRecorder(tmp_path / "private", served_roots=(tmp_path / "public",), source={}, summary="Synthetic")
        with observe_run(r):
            record_event("sdxl_call", {"scene_index": number})
        record_event("sdxl_call", {"scene_index": 999})
        return r.data
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(work, [1, 2])
    assert a["run_id"] != b["run_id"] and a["sdxl_scene_calls"] == b["sdxl_scene_calls"] == 1


def test_recording_failure_before_generation_is_safe(monkeypatch,tmp_path):
    p = payload(); pipeline, rig, loads, calls = setup(p, tmp_path)
    monkeypatch.setattr(RunRecorder, "_write", lambda self: (_ for _ in ()).throw(OSError("private path secret")))
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    assert not out.ok and not rig.load_calls and not loads
    assert "run_id=" in out.status and "secret" not in out.status


def test_private_root_inside_served_path_and_symlink_rejected(tmp_path):
    with pytest.raises(RecordingError):
        RunRecorder(tmp_path / "served" / "private", served_roots=(tmp_path / "served",), source={}, summary="S")
    (tmp_path / "link").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(RecordingError):
        RunRecorder(tmp_path / "link" / "private", served_roots=(), source={}, summary="S")


@pytest.mark.parametrize("kind", ["negative_scene4", "final_scene4", "style"])
def test_final_composition_and_negative_are_checked_as_one_batch(tmp_path, kind):
    p = payload()
    class Composed:
        def build(self, board):
            builder = PromptBuilder(style="một cảnh trong vườn" if kind == "style" else "comic book illustration")
            prompts = LegacyPromptBuilderAdapter(builder).build(board)
            if kind == "negative_scene4":
                prompts[3] = replace(prompts[3], negative_prompt="một người mặc áo xanh")
            if kind == "final_scene4":
                prompts[3] = replace(prompts[3], prompt="qzx vbn zxc")
            return prompts
    pipeline, rig, loads, calls = setup(p, tmp_path, prompt_stage=Composed())
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    assert not out.ok and not loads and not calls and len(rig.model.calls) == 1
    assert records()[0]["gates"]["language"]["blocked"]


def test_proper_name_and_new_technical_term_pass_complete_real_wiring(tmp_path):
    p = payload(); p["characters"][0]["visual"] = "Lan wears a turquoise coat."
    for scene in p["scenes"]:
        scene["image_prompt_en"] = "Lan carries an astrolabe."
    pipeline, rig, loads, calls = setup(p, tmp_path)
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    assert out.ok and len(calls) == 4 and len(rig.model.calls) == 1
    assert all("astrolabe" in call["prompt"] for call in calls)


def test_feedback_redacted_by_default_but_verifiable(tmp_path):
    p = payload(); raw = json.dumps(p, ensure_ascii=False)
    pipeline, rig, loads, calls = setup(p, tmp_path, ["{broken", raw])
    assert app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl").ok
    data = records()[0]; feedback = data["attempts"][1]["feedback"]
    assert feedback["previous_raw_sha256"] == hashlib.sha256(b"{broken").hexdigest()
    assert feedback["original_summary_sha256"] == hashlib.sha256(p["summary"].encode()).hexdigest()
    assert "previous_raw_output" not in feedback and "original_summary" not in feedback
    assert data["attempts"][1]["feedback_sha256"]


def test_unexpected_validator_failure_keeps_partial_history(monkeypatch,tmp_path):
    p = payload(); pipeline, rig, loads, calls = setup(p, tmp_path)
    def crash(*args, **kwargs):
        raise RuntimeError("SYNTHETIC_PRIVATE_VALIDATOR_DETAIL")
    monkeypatch.setattr(StoryboardValidator, "validate_raw", crash)
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    data = records()[0]
    assert not out.ok and data["controller_status"] == "controller_exception"
    assert data["attempt_count"] == 1 and data["attempts"][0]["failure_category"] == "validation_failure"
    assert not loads and not calls


def test_invalid_inputs_still_get_distinct_request_records(tmp_path):
    class Never:
        def generate(self, summary):
            raise AssertionError("Must not generate")
    a = app.run_generation(Never(), "", expected_image_backend="sdxl")
    b = app.run_generation(Never(), None, expected_image_backend="sdxl")
    data = records()
    assert not a.ok and not b.ok and len({r["run_id"] for r in data}) == 2
    assert all(r["attempt_count"] == 0 and r["outcome"] == "input_failure" for r in data)


def test_write_failure_during_pipeline_stops_without_retry(monkeypatch,tmp_path):
    p = payload(); pipeline, rig, loads, calls = setup(p, tmp_path)
    original = RunRecorder._write
    def fail_after_controller(self):
        if self.data["attempt_count"]:
            self._failed = True
            raise RecordingError()
        return original(self)
    monkeypatch.setattr(RunRecorder, "_write", fail_after_controller)
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    assert not out.ok and len(rig.model.calls) == 1 and not loads and not calls


def test_raw_cli_flag_is_explicit_real_only():
    with pytest.raises(SystemExit):
        app.main(["--demo", "--record-private-raw"])


def test_click_has_record_before_busy_yield_and_cancel_does_not_generate(tmp_path):
    p = payload(); pipeline, rig, loads, calls = setup(p, tmp_path)
    ui = app.create_demo(pipeline, demo_mode=False)
    click = next(fn.fn for fn in ui.fns.values() if fn.fn.__name__ == "on_click")
    iterator = click(p["summary"])
    busy = next(iterator)
    data = records()[0]
    assert data["run_id"] in busy[0] and not rig.model.calls and not loads
    iterator.close()
    assert records()[0]["outcome"] == "interrupted_before_completion"
    assert not rig.model.calls


def test_private_ledger_blocked_in_all_launch_modes(tmp_path):
    kwargs = app.launch_kwargs(7860, tmp_path)
    assert str(app.PRIVATE_RUN_DIR.resolve()) in kwargs["blocked_paths"]
    assert kwargs["share"] is False


def test_repaired_structural_acceptance_can_still_be_language_blocked(tmp_path):
    p = payload(); p["characters"][0]["visual"] = "Một người làm vườn mặc áo xanh."
    raw = json.dumps(p, ensure_ascii=False)
    pipeline, rig, loads, calls = setup(p, tmp_path, ["{broken", raw])
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    data = records()[0]
    assert not out.ok and data["controller_status"] == "accepted_after_repair"
    assert data["repair_attempts"] == 1 and len(rig.model.calls) == 2
    assert data["gates"]["language"]["blocked"] and not loads and not calls


def test_opt_in_record_preserves_verbatim_raw_and_independent_summary(tmp_path):
    p = payload(); p["summary"] = "  " + p["summary"] + "\n"
    raw = " \n" + json.dumps(p, ensure_ascii=False) + "\n  "
    pipeline, rig, loads, calls = setup(p, tmp_path, [raw])
    assert app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl", record_private_raw=True).ok
    data = records()[0]
    assert data["original_summary"] == p["summary"]
    assert data["attempts"][0]["raw_output"] == raw
    assert data["attempts"][0]["raw_sha256"] == hashlib.sha256(raw.encode()).hexdigest()


@pytest.mark.parametrize("allow", [False, True])
def test_operator_opt_in_uncertain_language_is_recorded_and_unsupported_still_blocked(tmp_path, allow):
    from src.storyboard.visual_text_policy import check_text
    p = payload()
    visual = "A gardener carefully polishes the lacquered chair."
    assert check_text(visual, ("visual",), original_summary=p["summary"]).status == "uncertain"
    p["characters"][0]["visual"] = visual
    pipeline, rig, loads, calls = setup(p, tmp_path, allow_uncertain_language=allow)
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    data = records()[0]
    assert data["gates"]["language"]["execution_state"] == "completed"
    assert data["gates"]["language"]["status"] == ("uncertain_advisory" if allow else "uncertain")
    assert out.ok is allow
    assert len(calls) == (4 if allow else 0)
    assert data["sdxl_scene_calls"] == len(calls)
    if allow:
        assert data["gates"]["language"]["operator_override"] is True
        assert data["gates"]["language"]["strict_policy_blocked"] is True
        assert data["gates"]["language"]["blocked"] is False
        assert "language=uncertain_advisory" in out.run_info
        assert data["gates"]["language"]["semantic_validity"] == "not_checked"
        assert data["semantic_validity"] == "not_checked"
        events = [e for e in data["events"] if e["kind"] == "language_advisory"]
        assert len(events) == 1 and events[0]["data"]["reason"] == "operator_opt_in_uncertain"
    else:
        assert data["gates"]["language"]["blocked"] is True
        assert not data["gates"]["language"].get("operator_override", False)
        assert not loads
        assert not any(e["kind"] == "language_advisory" for e in data["events"])
    assert len(rig.model.calls) == 1 and data["repair_attempts"] == 0
    assert data["configuration"]["allow_uncertain_language"] is allow


@pytest.mark.parametrize("allow", [False, True])
def test_uncertain_opt_in_never_allows_explicit_vietnamese_clause(tmp_path, allow):
    p = payload()
    p["characters"][0]["visual"] = "Một người mặc áo xanh."
    pipeline, rig, loads, calls = setup(p, tmp_path, allow_uncertain_language=allow)
    out = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    data = records()[0]
    assert not out.ok and not loads and not calls
    assert data["gates"]["language"]["status"] == "unsupported"
    assert data["gates"]["language"]["blocked"] is True
    assert not data["gates"]["language"].get("operator_override", False)
    assert not any(e["kind"] == "language_advisory" for e in data["events"])
    assert len(rig.model.calls) == 1 and data["repair_attempts"] == 0
