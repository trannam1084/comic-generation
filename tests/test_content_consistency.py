"""Synthetic CPU fixtures only; no private story, GPU quality labels or human gold."""

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from unittest.mock import Mock
import zipfile

import pytest
from pydantic import ValidationError

from src.image_generator.prompt_builder import PromptBuilder
from src.storyboard.compat import LegacyPromptBuilderAdapter
from src.storyboard.content_consistency import (
    ContentConsistencyError, check_content_consistency, derive_ending_grounding,
)
from src.storyboard.schema import Storyboard
from src.story_generator.grounded_prompts import build_grounded_story_messages, build_grounded_repair_messages
from src.story_generator.repair import RepairFeedback
from src.storyboard.validator import ValidationIssue
from test_qwen_repair_backend import factory as runtime_factory


@pytest.fixture
def payload():
    return {"summary": "  Một chú cáo làm rơi quả bóng. Một con thỏ giúp cáo lấy quả bóng. "
                       "Cáo cảm ơn thỏ và cùng chia sẻ thức ăn.\n ",
            "characters": [{"id": "a", "visual": "A red fox with black paws"},
                           {"id": "b", "visual": "A white rabbit with long ears"}],
            "scenes": [
                {"index": 1, "caption_vi": "Cáo làm rơi quả bóng.", "image_prompt_en": "A fox drops a ball.", "characters": ["a"]},
                {"index": 2, "caption_vi": "Thỏ giúp cáo lấy quả bóng.", "image_prompt_en": "A rabbit helps a fox retrieve a ball.", "characters": ["b", "a"]},
                {"index": 3, "caption_vi": "Cáo cảm ơn thỏ.", "image_prompt_en": "A fox thanks a rabbit.", "characters": ["a", "b"]},
                {"index": 4, "caption_vi": "Cáo và thỏ cùng chia sẻ thức ăn.", "image_prompt_en": "A fox and a rabbit share food.", "characters": ["a", "b"]},
            ]}


def check(data, prompts=None):
    board = Storyboard.model_validate(data)
    prompts = prompts if prompts is not None else LegacyPromptBuilderAdapter(PromptBuilder()).build(board)
    return check_content_consistency(data["summary"], board, prompts)


def test_four_events_and_ending_are_not_a_semantic_pass(payload):
    before = deepcopy(payload)
    r = check(payload)
    assert not r.blocked and r.semantic_validity == "not_checked"
    assert r.observed_ending_cues == ("gratitude", "sharing") and not r.unobserved_ending_cues
    assert r.human_review_required and payload == before
    assert payload["summary"][r.ending.start:r.ending.end] == r.ending.quote


@pytest.mark.parametrize("paraphrase", [False, True])
def test_ending_not_demonstrated_is_advisory_not_false_semantic_failure(payload, paraphrase):
    for scene in payload["scenes"][2:]:
        scene.update(caption_vi="Thỏ giúp cáo lấy bóng.", image_prompt_en="A rabbit helps a fox retrieve a ball.")
    if paraphrase:
        payload["scenes"][2]["caption_vi"] = "Cáo bày tỏ lòng biết ơn."
        payload["scenes"][3]["caption_vi"] = "Cáo và thỏ ăn chung."
    r = check(payload)
    assert r.unobserved_ending_cues == ("gratitude", "sharing")
    assert not r.blocked and r.semantic_validity == "not_checked" and r.human_review_required
    assert "ending_cues_not_demonstrated_paraphrase_requires_human_review" in r.abstentions


@pytest.mark.parametrize("english_only", [False, True])
def test_single_literal_help_relation_cannot_reverse_roles(payload, english_only):
    payload["scenes"][1]["image_prompt_en"] = "A fox helps a rabbit retrieve a ball."
    if not english_only:
        payload["scenes"][1]["caption_vi"] = "Cáo giúp thỏ lấy quả bóng."
    r = check(payload)
    assert r.blocked and r.semantic_validity == "failed"
    assert any(i.code == "CHARACTER_ROLE_MISMATCH" for i in r.issues)
    assert any(i.location == ("scenes", 1, "image_prompt_en") for i in r.issues)


def test_clear_fox_subject_with_empty_refs_is_blocked_without_inserting_id(payload):
    payload["scenes"][0]["characters"] = []
    before = deepcopy(payload)
    r = check(payload)
    assert r.blocked and r.semantic_validity == "not_checked"
    issues = [i for i in r.issues if i.code == "SCENE_CHARACTER_REFERENCE_MISSING"]
    assert {i.source for i in issues} == {"storyboard", "scene_prompts"}
    assert all(i.expected_character_id == "a" and i.actual_references == () for i in issues)
    assert payload == before


def test_rabbit_with_wrong_existing_id_is_not_guessed_or_rewritten(payload):
    payload["scenes"][1]["characters"] = ["a"]
    r = check(payload)
    assert r.blocked and any(i.expected_character_id == "b" for i in r.issues)
    assert payload["scenes"][1]["characters"] == ["a"]


def test_prompt_builder_reference_loss_is_detectable_at_its_own_location(payload):
    board = Storyboard.model_validate(payload)
    prompts = LegacyPromptBuilderAdapter(PromptBuilder()).build(board)
    prompts[0] = replace(prompts[0], character_ids=())
    r = check(payload, prompts)
    assert len(r.issues) == 1
    assert r.issues[0].source == "scene_prompts" and r.issues[0].location == (0, "character_ids")


def test_multiple_same_species_catalog_ids_abstain_instead_of_choosing_one(payload):
    payload["characters"].append({"id": "c", "visual": "A white fox with black paws"})
    payload["scenes"][0]["characters"] = []
    r = check(payload)
    assert not r.blocked and "scene_1_catalog_identity_not_unique" in r.abstentions


@pytest.mark.parametrize("summary", [
    "Lan đi dạo rồi về nhà.", "Một chú cáo có thể là con thỏ.", "Một chú cáo biến thành con thỏ.",
    'Một chú cáo nói "con thỏ".', "Không có chú cáo trong vườn.", "Một con cáo bay ngủ.",
    "Hai con cáo đi gặp một con thỏ.", "Một chú cáo Đỏ gặp một con thỏ.",
    "Một chú cáo đi gặp một chú cáo.",
])
def test_unrelated_ambiguous_compound_groups_or_names_abstain(payload, summary):
    payload["summary"] = summary
    payload["scenes"][0]["characters"] = []
    r = check(payload)
    assert not r.blocked and r.semantic_validity == "not_checked" and r.abstentions


def test_other_literal_animals_are_supported_without_forcing_fox_rabbit(payload):
    text = json.dumps(payload, ensure_ascii=False).replace("cáo", "chó").replace("Cáo", "Chó").replace("thỏ", "mèo").replace("Thỏ", "Mèo").replace("fox", "dog").replace("rabbit", "cat")
    data = json.loads(text)
    assert not check(data).blocked
    data["scenes"][0]["characters"] = []
    assert check(data).blocked


@pytest.mark.parametrize("visual", ["A fox-like toy", "A fox and a rabbit", "An animal with orange fur"])
def test_ambiguous_catalog_never_establishes_an_id_mapping(payload, visual):
    payload["characters"][0]["visual"] = visual
    payload["scenes"][0]["characters"] = []
    report = check(payload)
    if visual == "A fox and a rabbit":
        # New explicit catalog contract rejects a group, while ID alignment still abstains.
        assert report.blocked and any(i.code == "CHARACTER_CATALOG_COMPOSITE" for i in report.issues)
        assert not any(i.expected_character_id == "a" for i in report.issues)
    else:
        assert not report.blocked


def test_reciprocal_or_passive_help_relations_do_not_invent_role_alignment(payload):
    payload["summary"] += " Cáo giúp thỏ đi về."
    payload["scenes"][1]["image_prompt_en"] = "A fox helps a rabbit retrieve a ball."
    assert not any(i.code == "CHARACTER_ROLE_MISMATCH" for i in check(payload).issues)
    payload["scenes"][1]["image_prompt_en"] = "The fox is helped by a rabbit."
    assert not check(payload).blocked


def test_reciprocal_help_in_one_sentence_abstains(payload):
    payload["summary"] = "Một con thỏ giúp một chú cáo rồi cáo giúp thỏ."
    payload["scenes"][1]["image_prompt_en"] = "A fox helps a rabbit retrieve a ball."
    r = check(payload)
    assert not any(i.code == "CHARACTER_ROLE_MISMATCH" for i in r.issues)
    assert "source_help_relation_not_unique" in r.abstentions


def test_conditional_source_help_is_not_an_asserted_event(payload):
    payload["summary"] = "Một chú cáo đi dạo. Một con thỏ giúp cáo lấy bóng nếu cây đổ."
    payload["scenes"][1]["image_prompt_en"] = "A fox helps a rabbit retrieve a ball."
    r = check(payload)
    assert not r.blocked and r.semantic_validity == "not_checked"
    assert r.abstentions


@pytest.mark.parametrize("bad", ["a", "a, b", '["a"]', ["missing"]])
def test_historical_string_types_and_unknown_references_remain_strict(payload, bad):
    payload["scenes"][0]["characters"] = bad
    with pytest.raises(ValidationError):
        Storyboard.model_validate(payload)


def test_evidence_quotes_resolve_and_display_error_does_not_expose_story(payload):
    payload["scenes"][0]["characters"] = []
    r = check(payload)
    for issue in r.issues:
        for evidence in issue.evidence:
            value = payload["summary"] if evidence.source == "original_summary" else payload
            for part in evidence.location:
                value = value[part]
            assert evidence.quote in value
    error = ContentConsistencyError(r)
    assert error.report is r and error.stage == "content_consistency"
    assert payload["summary"] not in str(error) and "A red fox" not in str(error)


def test_ending_reminder_only_comes_from_independent_input_and_keeps_raw(payload):
    source = payload["summary"]
    messages = build_grounded_story_messages(source)
    data = json.loads(messages[1]["content"])
    hint = data["ending_grounding"]
    assert hint["quote"] == source[hint["start"]:hint["end"]]
    assert source not in messages[0]["content"] and data["summary"] == source
    feedback = RepairFeedback(original_summary=source, previous_raw_output="wrong candidate ending in failure",
        attempt_index=1, errors=[ValidationIssue(code="INVALID_JSON", severity="error", location=(), message="Synthetic", evidence={})])
    before = feedback.model_dump(mode="python")
    repair = json.loads(build_grounded_repair_messages(feedback)[1]["content"])
    assert repair["ending_grounding"] == hint
    assert repair["previous_raw_output"] == feedback.previous_raw_output
    assert feedback.model_dump(mode="python") == before
    assert derive_ending_grounding("Một người làm vườn.").abstentions


@pytest.mark.parametrize("needs_schema_repair", [False, True])
def test_no_semantic_triggered_retry_and_structured_gate_evidence(runtime_factory, payload, tmp_path, needs_schema_repair):
    from src.factory import PipelineConfig, build_pipeline
    from scripts import real_e2e_smoke as harness
    import src.pipeline as pipeline_module

    payload["scenes"][0]["characters"] = []
    text = " \n" + json.dumps(payload, ensure_ascii=False) + "\n "
    outputs = ["{bad", text] if needs_schema_repair else [text]
    rig = runtime_factory(*outputs)
    images, renderer = Mock(), Mock()
    pipeline = build_pipeline(PipelineConfig(story_backend="qwen", story_device="cuda:0", image_device="cpu", output_dir=tmp_path),
        qwen_loader=rig.loader, image_backend=images, renderer_backend=renderer)
    original_check = pipeline_module.check_content_consistency
    with harness.observe(tmp_path) as state:
        with pytest.raises(ContentConsistencyError):
            pipeline.generate(payload["summary"])
    assert pipeline_module.check_content_consistency is original_check
    assert len(rig.model.calls) == len(outputs) and len(rig.load_calls) == 1
    assert [a.raw_output for a in state["controller_result"].attempts] == outputs
    assert state["controller_result"].max_retries == 2
    assert state["controller_result"].original_summary == payload["summary"]
    assert state["content_gate_blocked"] and state["counts"]["sdxl_scene"] == 0
    images.generate_all.assert_not_called()
    renderer.render.assert_not_called()
    renderer.save.assert_not_called()
    assert not list(tmp_path.rglob("*.png"))
    archived = harness.create_archive(tmp_path)
    with zipfile.ZipFile(archived) as z:
        checks = json.loads(z.read("checksums.json"))
        for name in ["content_gate.json", "semantic_gate.json"]:
            assert hashlib.sha256(z.read(name)).hexdigest() == checks[name]
        assert json.loads(z.read("content_gate.json"))["blocked"] is True


def test_gradio_caught_content_failure_retains_report_and_never_loads_sdxl(monkeypatch, runtime_factory, payload, tmp_path):
    from scripts import real_e2e_smoke as harness
    from src.story_generator.qwen_backend import QwenStoryBackend
    from test_real_e2e_smoke import direct_ui

    monkeypatch.setenv("GRADIO_ANALYTICS_ENABLED", "False")
    payload["scenes"][0]["characters"] = []
    rig = runtime_factory(json.dumps(payload, ensure_ascii=False))

    class InjectedQwen(QwenStoryBackend):
        def __init__(self, **kwargs):
            super().__init__(**dict(kwargs, loader=rig.loader))

    monkeypatch.setattr("src.story_generator.qwen_backend.QwenStoryBackend", InjectedQwen)
    monkeypatch.setattr("src.image_generator.sdxl_generator._load_pipeline", lambda config: pytest.fail("No SDXL load"))
    result = harness.execute({"original_summary": payload["summary"], "prompt_profile": "character_grounded"},
                             tmp_path, transport=direct_ui)
    assert result["error_category"] == "ContentConsistencyError"
    assert result["counts"]["sdxl_scene"] == result["counts"]["repair"] == 0
    assert len(rig.model.calls) == 1
    assert json.loads((tmp_path / "semantic_gate.json").read_text())["blocked"] is True
    assert json.loads((tmp_path / "content_gate.json").read_text())["human_review_required"] is True
