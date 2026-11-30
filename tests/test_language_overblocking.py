"""Synthetic reproductions, NOT the unavailable prompts of the three Kaggle runs."""

import hashlib
import json

import pytest

import app
import src.pipeline as pipeline_module
from src.storyboard.visual_text_policy import check_text
from test_real_run_observation import isolated_ui, payload, records, setup


# Three independently constructed failure shapes: not invented raw Kaggle data.
ENGLISH_SHAPES = (
    "A resourceful gardener retrieves a wicker basket beside the turbulent creek.",
    "An elderly craftsman with calloused hands and a threadbare waistcoat.",
    "Lan carries an ornate astrolabe beneath the effervescent aurora.",
)


@pytest.mark.parametrize("text", ENGLISH_SHAPES)
def test_english_open_vocabulary_in_bounded_frames(text):
    report = check_text(text, ("synthetic",), original_summary="Lan đi dạo.")
    assert report.status == "supported_english"
    assert report.sha256 == hashlib.sha256(text.encode()).hexdigest()


@pytest.mark.parametrize("text", ENGLISH_SHAPES)
def test_repaired_real_wiring_with_open_vocabulary(tmp_path, text):
    p = payload()
    p["characters"][0]["visual"] = text
    for scene in p["scenes"]:
        scene["image_prompt_en"] = text
    raw = json.dumps(p, ensure_ascii=False)
    pipeline, rig, loads, calls = setup(p, tmp_path, ["{invalid", raw])
    output = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl", record_private_raw=True)
    data = records()[0]
    assert output.ok and len(loads) == 1 and len(calls) == 4
    assert data["controller_status"] == "accepted_after_repair"
    assert data["attempt_count"] == len(rig.model.calls) == 2
    assert data["repair_attempts"] == 1
    assert data["attempts"][1]["raw_output"] == raw
    assert data["gates"]["language"]["status"] == "supported_english"
    for name in ("character", "content"):
        gate = data["gates"][name]
        assert gate["executed"] is True and gate["execution_state"] == "completed"
        assert gate["status"] != "not_reached" and not gate["blocked"]
    assert data["semantic_validity"] == "not_checked"


@pytest.mark.parametrize("text,summary,status", [
    ("José carries an ornate astrolabe beside the café.", "José đi dạo.", "supported_english"),
    ("Hạnh is wearing a finely embroidered waistcoat.", "Hạnh đi dạo.", "supported_english"),
    ("A naïve gardener carries a basket near the café.", "", "supported_english"),
    ("A fox walks beside the creek, người làm vườn mặc áo xanh.", "", "unsupported"),
    ("Một người làm vườn mặc áo xanh.", "", "unsupported"),
    ("Nguoi lam vuon mac ao xanh.", "", "unsupported"),
    ("A fox walks beside a stream. qzx vbn zxc.", "", "uncertain"),
    ("A fox walks beside a stream, qzx vbn zxc.", "", "uncertain"),
    ("Un jardinero con camisa azul.", "", "uncertain"),
    ("A fox walks in a forest. Một người.", "", "unsupported"),
    ("qzx vbn zxc", "", "uncertain"),
    ("Olivia carries an ornate astrolabe.", "Lan đi dạo.", "uncertain"),
    ("A gardener mặc a coat.", "", "uncertain"),
    ("A fox walks into the 森林.", "", "uncertain"),
    ("A fox\x00 walks.", "", "unsupported"),
    ("A fox\u202e walks.", "", "unsupported"),
    ("A fox\ud800 walks.", "", "unsupported"),
    ("", "", "uncertain"),
    (None, "", "unsupported"),
])
def test_context_and_transport_policy(text, summary, status):
    assert check_text(text, ("synthetic",), original_summary=summary).status == status


@pytest.mark.parametrize("bad_field", ["visual", "scene4"])
def test_one_unsupported_field_still_blocks_all_images(tmp_path, bad_field):
    p = payload()
    for scene in p["scenes"]:
        scene["image_prompt_en"] = ENGLISH_SHAPES[0]
    if bad_field == "visual":
        p["characters"][0]["visual"] = "Một người mặc áo xanh."
    else:
        p["scenes"][3]["image_prompt_en"] = "Một người mặc áo xanh."
    pipeline, rig, loads, calls = setup(p, tmp_path)
    assert not app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl").ok
    data = records()[0]
    assert len(rig.model.calls) == 1 and not loads and not calls
    assert data["gates"]["character"]["executed"] and data["gates"]["content"]["executed"]
    assert data["gates"]["language"]["blocked"]


def test_recorded_abstention_is_not_an_unreached_gate(tmp_path):
    p = payload(); pipeline, rig, loads, calls = setup(p, tmp_path)
    assert app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl").ok
    gate = records()[0]["gates"]["character"]
    assert gate["executed"] and gate["execution_state"] == "completed"
    assert gate["status"] == "abstained" and gate["checked_comparisons"] == 0
    assert gate["semantic_validity"] == "not_checked" and gate["abstentions"]


def test_throwing_gate_is_executed_error_not_not_reached(monkeypatch, tmp_path):
    p = payload(); pipeline, rig, loads, calls = setup(p, tmp_path)
    def crash(*args):
        raise RuntimeError("PRIVATE_TEST_DIAGNOSTIC")
    monkeypatch.setattr(pipeline_module, "check_character_consistency", crash)
    output = app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl")
    data = records()[0]
    assert not output.ok and not loads and not calls
    assert data["gates"]["character"]["status"] == "error"
    assert data["gates"]["character"]["executed"]
    assert data["gates"]["content"]["status"] == "not_reached"
    assert data["gates"]["language"]["status"] == "not_reached"
    assert "PRIVATE_TEST_DIAGNOSTIC" not in output.status + output.run_info


def test_structural_exhaustion_keeps_all_gates_unreached(tmp_path):
    p = payload(); pipeline, rig, loads, calls = setup(p, tmp_path, ["bad"] * 3)
    assert not app.run_generation(pipeline, p["summary"], expected_image_backend="sdxl").ok
    data = records()[0]
    assert len(rig.model.calls) == 3 and not loads and not calls
    assert all(g["executed"] is False and g["status"] == "not_reached" for g in data["gates"].values())


@pytest.mark.parametrize('pattern', ['one_visual_four_scenes', 'three_visuals_partial', 'two_visuals_known_first_scene'])
def test_three_redacted_inventory_shapes_are_not_claimed_raw_replays(tmp_path, pattern):
    """Synthetic text; only field-inventory shapes come from the reported incidents."""
    p = payload()
    count = {'one_visual_four_scenes': 1, 'three_visuals_partial': 3,
             'two_visuals_known_first_scene': 2}[pattern]
    p['characters'] = [{'id': f'person{i}', 'visual': ENGLISH_SHAPES[i]} for i in range(count)]
    if pattern == 'three_visuals_partial':
        p['characters'][1]['visual'] = 'A gardener wears a blue shirt.'
    for i, scene in enumerate(p['scenes']):
        scene['characters'] = [c['id'] for c in p['characters']]
        scene['image_prompt_en'] = ENGLISH_SHAPES[i % 3]
    if pattern == 'two_visuals_known_first_scene':
        p['scenes'][0]['image_prompt_en'] = 'A gardener waters a plant.'
    raw = json.dumps(p, ensure_ascii=False)
    pipeline, rig, loads, calls = setup(p, tmp_path, ['{invalid', raw])
    output = app.run_generation(pipeline, p['summary'], expected_image_backend='sdxl')
    data = records()[0]
    assert output.ok and data['attempt_count'] == 2 and data['repair_attempts'] == 1
    assert len(rig.model.calls) == 2 and len(loads) == 1 and len(calls) == 4
    assert len(data['gates']['language']['fields']) == count + 4 + 8
    assert all(g['executed'] and g['execution_state'] == 'completed' for g in data['gates'].values())
    assert data['semantic_validity'] == 'not_checked'


@pytest.mark.parametrize('text', [
    'A qzx vbn zxc jkl walks with the book.',
    'A qzx with zxc.',
    'A qzx with a zxc.',
    'A qzx walks with a zxc.',
    'A fox walks in a forest; lorem ipsum dolor sit amet.',
    'A fox walks beside a stream. 1234 !!!',
    'A fox walks qzx vbn zxc.',
    'A fox walks with an astrolabe. Él camina por el bosque.',
    'A fox walks in the forest, anh ấy nhặt chiếc giỏ.',
])
def test_unknown_or_foreign_fragments_cannot_borrow_english_context(text):
    assert check_text(text, ('synthetic',)).status != 'supported_english'


def test_gate_error_and_completed_states_are_safe_in_public_ui(monkeypatch, tmp_path, caplog):
    p = payload(); pipeline, rig, loads, calls = setup(p, tmp_path)
    def crash(*args):
        raise ValueError('PRIVATE_GATE_STORY_SENTINEL')
    monkeypatch.setattr(pipeline_module, 'check_content_consistency', crash)
    out = app.run_generation(pipeline, p['summary'], expected_image_backend='sdxl')
    gate = records()[0]['gates']
    assert gate['character']['execution_state'] == 'completed'
    assert gate['content']['execution_state'] == 'error'
    assert gate['language']['execution_state'] == 'not_reached'
    assert 'content=error' in out.run_info
    assert 'PRIVATE_GATE_STORY_SENTINEL' not in out.status + out.run_info + caplog.text
    assert not loads and not calls


def test_checked_gate_and_blocked_gate_have_distinct_nonsemantic_statuses(tmp_path):
    p = {'summary': 'Một chú cáo đi trong rừng.',
         'characters': [{'id': 'f', 'visual': 'A fox with orange fur.'}],
         'scenes': [{'index': i, 'caption_vi': 'Chú cáo đi trong rừng.',
                     'image_prompt_en': 'A fox walks in a forest.', 'characters': []}
                    for i in range(1, 5)]}
    pipeline, rig, loads, calls = setup(p, tmp_path)
    out = app.run_generation(pipeline, p['summary'], expected_image_backend='sdxl')
    data = records()[0]
    assert not out.ok and not loads and not calls
    assert data['gates']['character']['checked_comparisons'] > 0
    assert data['gates']['character']['status'] == 'checked_with_abstentions'
    assert data['gates']['content']['status'] == 'blocked'
    assert data['gates']['language']['executed'] is False
    assert data['semantic_validity'] == 'not_checked'
