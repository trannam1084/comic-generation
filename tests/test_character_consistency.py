"""Synthetic CPU fixtures, not human gold or copied experiment data."""
from types import SimpleNamespace
from dataclasses import replace

import pytest

from src.image_generator.schemas import ScenePrompt
from src.pipeline import ComicPipeline
from src.storyboard.schema import Storyboard


def board(subject='cow', *, visual='A red fox', summary='Một chú cáo đi bộ.', caption='Chú cáo đi bộ.'):
    return Storyboard.model_validate({'summary': summary,
        'characters': [{'id': 'hero', 'visual': visual}],
        'scenes': [{'index': i, 'caption_vi': caption,
                    'image_prompt_en': f'A {subject} walking through a garden',
                    'characters': ['hero']} for i in range(1, 5)]})


def test_translation_conflict_stops_before_image_backend():
    generated = board()
    calls = []
    prompts = [ScenePrompt(scene_index=i, prompt='A cow walking through a garden',
                           negative_prompt='', character_ids=['hero']) for i in range(1, 5)]
    def image_call(values):
        calls.append('images')
        raise RuntimeError('Downstream must not be reached')
    pipeline = ComicPipeline(SimpleNamespace(generate=lambda summary: generated),
                             SimpleNamespace(build=lambda storyboard: prompts),
                             SimpleNamespace(generate=image_call), SimpleNamespace(render=lambda panels: None))
    with pytest.raises(Exception):
        pipeline.generate(generated.summary)
    assert calls == [], 'Known fox-to-cow conflict reached image generation'

from pydantic import ValidationError
from src.storyboard.character_consistency import (
    CharacterConsistencyError, check_character_consistency,
)
from src.storyboard.compat import LegacyPromptBuilderAdapter
from src.image_generator.prompt_builder import PromptBuilder
from src.storyboard.validator import StoryboardValidator


def check(generated, prompts=None):
    if prompts is None:
        prompts = LegacyPromptBuilderAdapter(PromptBuilder()).build(generated)
    return check_character_consistency(generated.summary, generated, prompts)


@pytest.mark.parametrize('vi,en', [('cáo', 'fox'), ('thỏ', 'rabbit'), ('thỏ', 'hare'), ('bò', 'cow')])
def test_matching_literal_subjects_never_claim_semantic_pass(vi, en):
    generated = board(en, visual=f'A small {en}', summary=f'Một chú {vi} đi bộ.', caption=f'Chú {vi} đi bộ.')
    report = check(generated)
    assert not report.blocked and report.semantic_validity == 'not_checked'
    assert report.checked_comparisons > 0


@pytest.mark.parametrize('vi,en', [('cáo', 'cow'), ('cáo', 'cattle'), ('thỏ', 'cow')])
def test_grounded_subject_conflicts_have_traceable_evidence(vi, en):
    generated = board(en, summary=f'Một chú {vi} đi bộ.', caption=f'Chú {vi} đi bộ.')
    before = generated.model_dump()
    report = check(generated)
    assert report.blocked and report.semantic_validity == 'failed'
    assert all(i.code == 'CHARACTER_IDENTITY_MISMATCH' for i in report.issues)
    assert any(i.location == ('scenes', 0, 'image_prompt_en') for i in report.issues)
    for issue in report.issues:
        for evidence in issue.evidence:
            if evidence.source == 'original_summary':
                assert evidence.location == () and evidence.quote in generated.summary
            elif evidence.source == 'storyboard':
                value = before
                for part in evidence.location:
                    value = value[part]
                assert evidence.quote in value
    assert generated.model_dump() == before


def test_valid_opaque_character_id_wrong_visual_is_blocked_once():
    generated = board('fox', visual='A fat cow with a long tail')
    report = check(generated)
    visuals = [i for i in report.issues if i.location == ('characters', 0, 'visual')]
    assert len(visuals) == 1
    assert generated.characters[0].id == 'hero'


def test_prompt_builder_injected_conflict_cannot_bypass_gate():
    generated = board('fox')
    prompts = LegacyPromptBuilderAdapter(PromptBuilder()).build(generated)
    prompts[0] = replace(prompts[0], prompt='A cow walking through a garden')
    report = check(generated, prompts)
    issue = next(i for i in report.issues if i.location == (0, 'prompt'))
    assert issue.evidence[-1].source == 'scene_prompts'
    assert not any(i.location == ('scenes', 0, 'image_prompt_en') for i in report.issues)


@pytest.mark.parametrize('changes', [
    {'summary': 'Một chú cáo biến thành con bò.'},
    {'summary': 'Một chú cáo không phải con bò.'},
    {'summary': 'Một chú cáo mang đồ chơi hình bò.'},
    {'summary': 'Một chú cáo nói "cow".'},
    {'summary': 'Một em bé đọc báo cáo.'},
    {'summary': 'A fox walks in a garden.'},
    {'caption': 'Chú cáo và thỏ đi cùng nhau.'},
    {'caption': 'Cảnh đầu tiên.'},
])
def test_ambiguous_or_unrelated_cases_abstain(changes):
    generated = board('cow', **changes)
    report = check(generated)
    assert not report.blocked and report.semantic_validity == 'not_checked'
    assert report.abstentions


@pytest.mark.parametrize('prompt', ['A vulpine animal walking', 'A cowboy walking',
                                    'A foxglove in a garden', 'A cow costume worn by a fox',
                                    'A cow standing beside a fox', 'A cow or a fox'])
def test_unknown_terms_and_nonliteral_english_are_not_contradiction_claims(prompt):
    generated = board('fox')
    for scene in generated.scenes:
        scene.image_prompt_en = prompt
    report = check(generated)
    assert not report.blocked and report.semantic_validity == 'not_checked'


def test_known_second_actor_does_not_become_false_translation_error():
    generated = board('cow', summary='Một chú cáo đi gặp một con bò.')
    report = check(generated)
    assert not report.blocked and report.semantic_validity == 'not_checked'


def test_conflict_exception_has_safe_message_and_structured_report():
    report = check(board())
    error = CharacterConsistencyError(report)
    assert error.report is report and error.stage == 'semantic_character_consistency'
    assert 'Một chú cáo' not in str(error) and 'A cow' not in str(error)
    with pytest.raises(ValidationError):
        report.issues[0].observed_species = 'fox'


def test_gate_does_not_change_deterministic_acceptance_or_trigger_repairs():
    import json
    from src.story_generator.repair import BoundedRepairController
    from src.pipeline_adapters import RepairStoryStageAdapter
    generated = board()
    raw = generated.model_dump_json()
    calls = []
    initial = SimpleNamespace(generate=lambda summary: (calls.append(summary), raw)[1])
    repair = SimpleNamespace(generate_repair=lambda feedback: pytest.fail('Semantic-triggered repair forbidden'))
    controller = BoundedRepairController(initial, repair, max_retries=2)
    story_stage = RepairStoryStageAdapter(controller)
    class Images:
        def generate(self, prompts):pytest.fail('No image call after semantic conflict')
    class Render:
        def render(self, panels):pytest.fail('No render after semantic conflict')
    pipeline = ComicPipeline(story_stage, LegacyPromptBuilderAdapter(PromptBuilder()), Images(), Render())
    with pytest.raises(CharacterConsistencyError) as caught:
        pipeline.generate(generated.summary)
    assert caught.value.report.blocked and calls == [generated.summary]
    deterministic = StoryboardValidator().validate_raw(raw, expected_summary=generated.summary)
    assert deterministic.production_success is True and deterministic.semantic_validity == 'not_checked'
    assert json.loads(raw) == generated.model_dump(mode='json')


@pytest.mark.parametrize('bad', [None, '', True])
def test_invalid_original_summary_rejected(bad):
    generated = board()
    prompts = LegacyPromptBuilderAdapter(PromptBuilder()).build(generated)
    with pytest.raises((ValueError, TypeError)):
        check_character_consistency(bad, generated, prompts)


def test_harness_preserves_gate_report_even_when_gradio_catches_error(monkeypatch, tmp_path):
    import json
    from scripts import real_e2e_smoke as harness
    generated = board()
    pipeline = ComicPipeline(SimpleNamespace(generate=lambda summary: generated),
                             LegacyPromptBuilderAdapter(PromptBuilder()),
                             SimpleNamespace(generate=lambda prompts: pytest.fail('Images not reached')),
                             SimpleNamespace(render=lambda panels: pytest.fail('Render not reached')))
    # Same observer boundary used by the real localhost callback; no GPU runtime.
    with harness.observe(tmp_path) as state:
        try:
            pipeline.generate(generated.summary)
        except CharacterConsistencyError:
            pass  # Gradio converts this exception to an error response.
    assert state['semantic_gate_blocked'] and state['counts']['pipeline'] == 1
    assert state['counts']['sdxl_scene'] == 0
    saved = json.loads((tmp_path/'semantic_gate.json').read_text(encoding='utf-8'))
    assert saved['blocked'] and saved['semantic_validity'] == 'failed'
    assert (tmp_path/'semantic_gate.json').read_text(encoding='utf-8')
    archive = harness.create_archive(tmp_path)
    import zipfile
    with zipfile.ZipFile(archive) as z:
        assert 'semantic_gate.json' in z.namelist() and z.testzip() is None


def test_supported_subject_runs_actual_cpu_mock_images_and_renderer(tmp_path):
    from PIL import Image
    from src.factory import PipelineConfig, build_pipeline
    generated = board('fox', summary='Một chú cáo gặp một con thỏ.')
    initial_calls = []
    initial = SimpleNamespace(generate=lambda summary: (initial_calls.append(summary), generated.model_dump_json())[1])
    pipeline = build_pipeline(PipelineConfig(output_dir=tmp_path), initial_backend=initial)
    result = pipeline.generate(generated.summary)
    assert initial_calls == [generated.summary]
    assert len(result.images) == len(result.prompts) == 4
    assert all(image.backend == 'mock' for image in result.images)
    with Image.open(result.comic_path) as image:
        assert image.format == 'PNG' and image.size == (1060, 1320)


def test_unaligned_multiple_character_references_do_not_guess_visual_identity():
    generated = board('fox')
    generated.characters.append(type(generated.characters[0])(id='second', visual='A cow'))
    for scene in generated.scenes:
        scene.characters = ['hero', 'second']
    report = check(generated)
    assert not report.blocked and report.semantic_validity == 'not_checked'
    assert any('visual_alignment_ambiguous' in reason for reason in report.abstentions)

from test_qwen_repair_backend import factory as runtime_factory


def test_real_factory_harness_gate_through_cpu_gradio_callback(monkeypatch, tmp_path, runtime_factory):
    import json
    from scripts import real_e2e_smoke as harness
    from src.story_generator.qwen_backend import QwenStoryBackend
    from test_real_e2e_smoke import direct_ui
    generated = board()
    rig = runtime_factory(generated.model_dump_json())
    class InjectedQwen(QwenStoryBackend):
        def __init__(self, **kwargs):
            super().__init__(**dict(kwargs, loader=rig.loader))
    monkeypatch.setattr('src.story_generator.qwen_backend.QwenStoryBackend', InjectedQwen)
    monkeypatch.setattr('src.image_generator.sdxl_generator._load_pipeline',
                        lambda config: pytest.fail('Semantic gate must stop before SDXL loading'))
    result = harness.execute({'original_summary': generated.summary}, tmp_path, transport=direct_ui)
    assert result['error_category'] == 'CharacterConsistencyError'
    assert result['gpu_e2e_status'] == 'failed' and result['counts']['initial'] == 1
    assert result['counts']['repair'] == result['counts']['sdxl_scene'] == 0
    assert len(rig.model.calls) == 1
    assert not list(tmp_path.rglob('*.png'))
    report = json.loads((tmp_path/'semantic_gate.json').read_text(encoding='utf-8'))
    assert report['blocked'] and report['issues']
    assert json.loads((tmp_path/'controller_result.json').read_text(encoding='utf-8'))['status'] == 'accepted_initial'
