"""Synthetic CPU regressions; no historical story, weights or model-quality labels."""

import hashlib
import json

import pytest

from src.story_generator.grounded_prompts import (
    GROUNDED_PROMPT_VERSION,
    GROUNDED_REPAIR_PROMPT_VERSION,
    build_grounded_repair_messages,
    build_grounded_story_messages,
)
from src.story_generator.qwen_backend import QwenStoryBackend
from src.story_generator.repair import BoundedRepairController, RepairFeedback
from src.storyboard.schema import Storyboard
from src.storyboard.validator import StoryboardValidator
from test_qwen_repair_backend import factory as runtime_factory


def synthetic_payload(references):
    """Independent invented input; two catalog IDs, never a golden model output."""
    return {
        "summary": "  Người làm vườn và họa sĩ cùng chăm sóc khu vườn.\n",
        "characters": [
            {"id": "actor_a", "visual": "A gardener wearing a blue apron"},
            {"id": "actor_b", "visual": "A painter wearing a green hat"},
        ],
        "scenes": [
            {"index": i, "caption_vi": f"Cảnh tổng hợp {i}.",
             "image_prompt_en": f"Synthetic garden scene {i}", "characters": references}
            for i in range(1, 5)
        ],
    }


def raw(payload):
    return " \n" + json.dumps(payload, ensure_ascii=False) + "\n "


def array_feedback(payload):
    value = raw(payload)
    report = StoryboardValidator().validate_raw(value, expected_summary=payload["summary"])
    return RepairFeedback(original_summary=payload["summary"], previous_raw_output=value,
                          attempt_index=1, errors=report.issues)


@pytest.mark.parametrize("repair", [False, True])
def test_grounded_messages_explicitly_require_array_even_for_single_actor(repair):
    payload = synthetic_payload("actor_a")
    messages = (build_grounded_repair_messages(array_feedback(payload)) if repair
                else build_grounded_story_messages(payload["summary"]))
    instruction = messages[0]["content"]
    assert "scenes[*].characters MUST be a JSON array of strings" in instruction
    assert '"characters": ["character_a"]' in instruction
    assert '"characters": ["character_a", "character_b"]' in instruction
    assert '"characters": "character_a"' in instruction
    assert '"characters": "character_a, character_b"' in instruction
    assert "type examples only" in instruction
    assert "Do not copy these example IDs" in instruction
    assert json.loads(instruction.split("JSON Schema:\n", 1)[1]) == Storyboard.model_json_schema()
    if repair:
        assert "Regenerate the entire Storyboard" in instruction
        assert "check the JSON type at every scenes[*].characters" in instruction


def test_grounded_array_versions_are_separate_from_historical_baseline():
    assert GROUNDED_PROMPT_VERSION == "storyboard-v1.2-character-grounded-001"
    assert GROUNDED_REPAIR_PROMPT_VERSION == "storyboard-repair-v1.2-character-grounded-001"


@pytest.mark.parametrize("references", [["actor_a"], ["actor_a", "actor_b"], []])
def test_valid_single_multiple_empty_arrays_preserved_exactly(references):
    payload = synthetic_payload(references)
    text = raw(payload)
    report = StoryboardValidator().validate_raw(text, expected_summary=payload["summary"])
    assert report.production_success
    assert report.raw_output == text
    assert report.semantic_validity == "not_checked"
    assert Storyboard.model_validate_json(text).scenes[0].characters == references


def test_empty_catalog_and_empty_arrays_still_valid():
    payload = synthetic_payload([])
    payload["characters"] = []
    assert StoryboardValidator().validate_raw(raw(payload), expected_summary=payload["summary"]).production_success


@pytest.mark.parametrize("references", ["actor_a", "actor_a, actor_b", '["actor_a"]', "[]", "", None, 1, True, [1]])
def test_wrong_character_types_fail_without_coercion_or_raw_rewriting(references):
    payload = synthetic_payload(references)
    text = raw(payload)
    report = StoryboardValidator().validate_raw(text, expected_summary=payload["summary"])
    assert not report.production_success
    assert report.raw_output == text and json.loads(text) == payload
    assert report.issues and all(i.code == "SCHEMA_VIOLATION" for i in report.issues)
    assert {tuple(i.location[:3]) for i in report.issues} == {
        ("scenes", i, "characters") for i in range(4)
    }


@pytest.mark.parametrize("references", [["missing"], ["actor_a, actor_b"], ["Actor_a"], ["actor_a", "actor_a"]])
def test_array_syntax_alone_does_not_establish_reference_validity(references):
    payload = synthetic_payload(references)
    assert not StoryboardValidator().validate_raw(raw(payload)).production_success


def test_repair_data_preserves_raw_summary_and_nested_schema_error():
    payload = synthetic_payload("actor_a")
    feedback = array_feedback(payload)
    before = feedback.model_dump(mode="python")
    messages = build_grounded_repair_messages(feedback)
    data = json.loads(messages[1]["content"])
    assert data["previous_raw_output"] == raw(payload)
    assert data["original_summary"] == payload["summary"]
    assert data["errors"][0]["location"] == ["scenes", 0, "characters"]
    assert data["errors"][0]["evidence"]["pydantic_error"]["type"] == "list_type"
    assert feedback.model_dump(mode="python") == before
    assert payload["summary"] not in messages[0]["content"]


@pytest.mark.parametrize("success_at", [0, 1, 2, None])
def test_grounded_runtime_array_repair_budget_raw_provenance_and_no_decoding_switch(runtime_factory, success_at):
    bad = raw(synthetic_payload("actor_a, actor_b"))
    good = raw(synthetic_payload(["actor_a", "actor_b"]))
    outputs = [bad] * 3 if success_at is None else [bad] * success_at + [good]
    rig = runtime_factory(*outputs)
    backend = QwenStoryBackend(loader=rig.loader, prompt_profile="character_grounded")
    assert not rig.load_calls
    result = BoundedRepairController(backend, backend).generate(synthetic_payload([])["summary"])
    assert result.max_retries == 2
    assert len(result.attempts) == len(rig.model.calls) == len(outputs)
    assert len(rig.load_calls) == 1
    assert [a.raw_output for a in result.attempts] == outputs
    assert len({a.backend_metadata["call_id"] for a in result.attempts}) == len(outputs)
    assert result.status == ("budget_exhausted" if success_at is None else
                             "accepted_initial" if success_at == 0 else "accepted_after_repair")
    for i, attempt in enumerate(result.attempts):
        m = attempt.backend_metadata
        messages = rig.tokenizer.chat_calls[i][0]
        assert m["prompt_sha256"] == hashlib.sha256(
            json.dumps(messages, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        assert m["prompt_version"] == (GROUNDED_PROMPT_VERSION if i == 0 else GROUNDED_REPAIR_PROMPT_VERSION)
        assert m["purpose"] == ("story_generation" if i == 0 else "story_repair")
        if i:
            data = json.loads(messages[1]["content"])
            assert data["previous_raw_output"] == outputs[i - 1]
            assert data["attempt_index"] == i
            assert data["original_summary"] == result.original_summary
    assert backend.last_review is None
    assert backend.last_run["raw_output"] == outputs[0]
    for call in rig.model.calls:
        assert call["max_new_tokens"] == 1024 and call["num_beams"] == 1
        assert call["do_sample"] is False
        assert not {"prefix_allowed_tokens_fn", "constraints", "force_words_ids", "logits_processor", "custom_generate"} & call.keys()


def test_array_budget_exhaustion_prevents_all_downstream_stages(runtime_factory, tmp_path):
    from unittest.mock import Mock

    from src.factory import PipelineConfig, build_pipeline
    from src.pipeline_adapters import StoryStageError

    payload = synthetic_payload("actor_a")
    rig = runtime_factory(*([raw(payload)] * 3))
    prompts, images, renderer = Mock(), Mock(), Mock()
    pipeline = build_pipeline(
        PipelineConfig(story_backend="qwen", story_device="cuda:0", image_device="cpu", output_dir=tmp_path),
        qwen_loader=rig.loader, prompt_stage=prompts, image_backend=images, renderer_backend=renderer,
    )
    with pytest.raises(StoryStageError) as caught:
        pipeline.generate(payload["summary"])
    assert caught.value.result.status == "budget_exhausted"
    assert len(caught.value.result.attempts) == len(rig.model.calls) == 3
    prompts.build.assert_not_called()
    images.generate_all.assert_not_called()
    renderer.render.assert_not_called()
    renderer.save.assert_not_called()
    assert not list(tmp_path.rglob("*.png"))
