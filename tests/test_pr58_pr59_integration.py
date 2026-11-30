"""Combined production paths with CPU doubles only; no model-quality claims."""
import json
from pathlib import Path

import pytest
from PIL import Image

import app
import src.pipeline as pipeline_module
from src.image_generator.sdxl_generator import SDXLImageGenerator
from src.story_generator.repair import BoundedRepairController
from test_real_run_observation import isolated_ui, setup, records
from test_storyboard_actor_planning import board


def control():
    p = board()
    # Four independent, source-consistent moments; use supported English for this control.
    p['scenes'][2]['image_prompt_en'] = 'A boy brings a book into a box beside a girl.'
    p['scenes'][3]['image_prompt_en'] = 'A girl closes a box together with a boy.'
    return p


def trace(monkeypatch, rig):
    events = []
    original_generate = rig.model.generate
    def generate(**kwargs):
        events.append('initial' if not rig.model.calls else 'repair')
        return original_generate(**kwargs)
    monkeypatch.setattr(rig.model, 'generate', generate)
    original_controller = BoundedRepairController.generate
    def controller(self, summary):
        events.append('controller')
        result = original_controller(self, summary)
        events.append(result.status)
        return result
    monkeypatch.setattr(BoundedRepairController, 'generate', controller)
    for name, attribute in [('character', 'check_character_consistency'),
                            ('content', 'check_content_consistency'),
                            ('language', 'check_storyboard_text')]:
        original = getattr(pipeline_module, attribute)
        def check(*args, _name=name, _original=original):
            events.append(_name)
            return _original(*args)
        monkeypatch.setattr(pipeline_module, attribute, check)
    original_image = SDXLImageGenerator.generate
    def image(self, prompt, seed):
        events.append('image')
        return original_image(self, prompt, seed)
    monkeypatch.setattr(SDXLImageGenerator, 'generate', image)
    return events


@pytest.mark.parametrize('repairs', [0, 1, 2])
def test_valid_control_traverses_combined_pipeline_once(monkeypatch, tmp_path, repairs):
    p = control(); raw = ' \n' + json.dumps(p, ensure_ascii=False) + '\n '
    pipeline, rig, loads, calls = setup(p, tmp_path, ['{bad'] * repairs + [raw])
    events = trace(monkeypatch, rig)
    out = app.run_generation(pipeline, p['summary'], expected_image_backend='sdxl', record_private_raw=True)
    data = records()[0]
    status = 'accepted_after_repair' if repairs else 'accepted_initial'
    assert out.ok and events == ['controller', 'initial'] + ['repair'] * repairs + [status, 'character', 'content', 'language'] + ['image'] * 4
    assert len(rig.model.calls) == 1 + repairs and len(rig.load_calls) == 1
    assert len(loads) == 1 and len(calls) == data['sdxl_scene_calls'] == 4
    assert data['repair_attempts'] == repairs and data['attempts'][-1]['raw_output'] == raw
    assert data['configuration']['initial_prompt_version'] == 'storyboard-v1.4-character-grounded-001'
    assert data['configuration']['repair_prompt_version'] == 'storyboard-repair-v1.4-character-grounded-001'
    assert data['gates']['content']['rule_version'] == 'literal-content-consistency-v2'
    assert all(g['executed'] and g['execution_state'] == 'completed' for g in data['gates'].values())
    assert data['gates']['language']['status'] == 'supported_english'
    assert data['semantic_validity'] == 'not_checked'
    assert [r['generator'] for r in calls] == [43, 44, 45, 46]
    with Image.open(Path(out.comic_path)) as im:
        assert im.format == 'PNG' and im.size == (1060, 1320)
        im.verify()


@pytest.mark.parametrize('allow', [False, True])
@pytest.mark.parametrize('kind', ['uncertain', 'unsupported'])
def test_combined_language_policy_after_real_structural_repair(monkeypatch, tmp_path, allow, kind):
    p = control()
    p['scenes'][3]['image_prompt_en'] = ('A gardener carefully polishes the lacquered chair.'
        if kind == 'uncertain' else 'Một người mặc áo xanh.')
    raw = json.dumps(p, ensure_ascii=False)
    pipeline, rig, loads, calls = setup(p, tmp_path, ['{bad', raw], allow_uncertain_language=allow)
    events = trace(monkeypatch, rig)
    out = app.run_generation(pipeline, p['summary'], expected_image_backend='sdxl')
    data = records()[0]; permitted = allow and kind == 'uncertain'
    assert events == ['controller', 'initial', 'repair', 'accepted_after_repair', 'character', 'content', 'language'] + (['image'] * 4 if permitted else [])
    assert out.ok is permitted and len(rig.model.calls) == 2 and data['repair_attempts'] == 1
    assert len(calls) == (4 if permitted else 0) and len(loads) == (1 if permitted else 0)
    gate = data['gates']['language']
    assert gate['status'] == ('uncertain_advisory' if permitted else kind)
    assert gate.get('operator_override', False) is permitted
    assert gate['blocked'] is (not permitted)
    if permitted:
        assert gate['strict_policy_blocked'] is True
    assert data['semantic_validity'] == 'not_checked'


@pytest.mark.parametrize('defect', ['composite', 'reference'])
def test_advisory_never_bypasses_v2_content_gate(monkeypatch, tmp_path, defect):
    p = control()
    if defect == 'composite':
        p['characters'].append({'id': 'pair', 'visual': 'A girl and a boy standing together.'})
        p['scenes'][0]['characters'].append('pair')
    else:
        p['scenes'][1]['characters'] = ['Bình']
    pipeline, rig, loads, calls = setup(p, tmp_path, allow_uncertain_language=True)
    events = trace(monkeypatch, rig)
    out = app.run_generation(pipeline, p['summary'], expected_image_backend='sdxl')
    data = records()[0]
    assert not out.ok and events == ['controller', 'initial', 'accepted_initial', 'character', 'content']
    assert data['gates']['content']['blocked'] and data['gates']['language']['execution_state'] == 'not_reached'
    assert not loads and not calls and len(rig.model.calls) == 1


def test_exhausted_repairs_never_reach_gates_or_images(monkeypatch, tmp_path):
    p = control(); pipeline, rig, loads, calls = setup(p, tmp_path, ['bad'] * 3, allow_uncertain_language=True)
    events = trace(monkeypatch, rig)
    out = app.run_generation(pipeline, p['summary'], expected_image_backend='sdxl')
    data = records()[0]
    assert not out.ok and events == ['controller', 'initial', 'repair', 'repair', 'budget_exhausted']
    assert len(rig.model.calls) == 3 and data['repair_attempts'] == 2
    assert not loads and not calls and all(not g['executed'] for g in data['gates'].values())


def test_advisory_cannot_bypass_character_contradiction(monkeypatch, tmp_path):
    p = {'summary': 'Một chú cáo đi trong rừng.',
         'characters': [{'id': 'f', 'visual': 'A fox with orange fur.'}],
         'scenes': [{'index': i, 'caption_vi': 'Chú cáo đi trong rừng.',
                     'image_prompt_en': 'A cow walks in a forest.', 'characters': ['f']}
                    for i in range(1, 5)]}
    pipeline, rig, loads, calls = setup(p, tmp_path, allow_uncertain_language=True)
    events = trace(monkeypatch, rig)
    out = app.run_generation(pipeline, p['summary'], expected_image_backend='sdxl')
    data = records()[0]
    assert not out.ok and events == ['controller', 'initial', 'accepted_initial', 'character']
    assert data['gates']['character']['blocked'] and data['semantic_validity'] == 'failed'
    assert not data['gates']['content']['executed'] and not data['gates']['language']['executed']
    assert not loads and not calls and len(rig.model.calls) == 1
