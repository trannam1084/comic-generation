"""Limited bilingual contradiction gate; absence of a match is never semantic PASS."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field

from src.image_generator.schemas import ScenePrompt
from src.storyboard.schema import Storyboard

RULE_VERSION = "character-subject-translation-v1"

# These are literal noun phrases, not a translator, NER model or opaque-ID lookup.
_VI_SOURCE = re.compile(r"\b(?:chú|con|cô)\s+(cáo|thỏ|bò)\b", re.IGNORECASE)
_VI_SUBJECT = re.compile(r"^(?:một\s+)?(?:(?:chú|con|cô)\s+)?(cáo|thỏ|bò)\b", re.IGNORECASE)
_VI_MENTION = re.compile(r"\b(cáo|thỏ|bò)\b", re.IGNORECASE)
_EN_MENTION = re.compile(r"\b(fox|rabbit|hare|cow|cattle)\b", re.IGNORECASE)
_EN_SUBJECT = re.compile(
    r"^(?:(?:a|an|the)\s+)?(?:(?:small|large|little|brown|red|orange|white|black|fat|young|old|fluffy|friendly)\s+)*"
    r"(fox|rabbit|hare|cow|cattle)\b", re.IGNORECASE,
)
_SPECIES = {"cáo": "fox", "thỏ": "rabbit", "bò": "cow",
            "fox": "fox", "rabbit": "rabbit", "hare": "rabbit", "cow": "cow", "cattle": "cow"}
_AMBIGUOUS_VI = re.compile(
    r"\b(?:không|chẳng|chưa|biến|hóa|giả|tượng|vẽ)\b|đóng vai|cải trang|mơ thấy|đồ chơi|mặt nạ|trang phục|cáo trạng|cáo buộc",
    re.IGNORECASE,
)
_AMBIGUOUS_EN = re.compile(
    r"\b(?:not|no|without|either|or|costume|toy|statue|mask|figurine|puppet|metaphor)\b|\b(?:fox|rabbit|hare|cow|cattle)-like\b",
    re.IGNORECASE,
)


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class CharacterEvidence(_Record):
    source: Literal["original_summary", "storyboard", "scene_prompts"]
    location: tuple[str | int, ...]
    quote: str


class CharacterConsistencyIssue(_Record):
    """Canonical semantic code, without pretending this is an LLM/human review."""

    code: Literal["CHARACTER_IDENTITY_MISMATCH"] = "CHARACTER_IDENTITY_MISMATCH"
    severity: Literal["error"] = "error"
    location: tuple[str | int, ...]
    expected_species: str
    observed_species: str
    evidence: tuple[CharacterEvidence, ...]
    message: str = "Vietnamese character subject and English animal subject contradict."


class CharacterConsistencyReport(_Record):
    rule_version: Literal["character-subject-translation-v1"] = RULE_VERSION
    coverage: Literal["limited_rule_check"] = "limited_rule_check"
    issues: tuple[CharacterConsistencyIssue, ...] = ()
    checked_comparisons: int = 0
    abstentions: tuple[str, ...] = ()

    @computed_field
    @property
    def blocked(self) -> bool:
        return bool(self.issues)

    @computed_field
    @property
    def semantic_validity(self) -> Literal["failed", "not_checked"]:
        # A demonstrated contradiction is enough to fail; no finite lexicon proves validity.
        return "failed" if self.issues else "not_checked"


class CharacterConsistencyError(ValueError):
    """Safe display message; structured evidence remains available on .report."""

    stage = "semantic_character_consistency"

    def __init__(self, report: CharacterConsistencyReport):
        super().__init__("Mâu thuẫn dịch nhân vật rõ ràng; dừng trước Image Generation.")
        self.report = report


def check_character_consistency(
    original_summary: str, storyboard: Storyboard, prompts: list[ScenePrompt],
) -> CharacterConsistencyReport:
    """Compare explicitly aligned primary subjects only; never edit data or repair.

    Input must name an animal with chú/con/cô. A scene must begin with that same
    Vietnamese animal. English base/final prompts must begin with a recognized
    literal animal noun phrase. A visual is aligned only by a single scene reference;
    IDs themselves are opaque. Negation, transformation, quoted or uncertain text
    abstains. Additional actors, actions and endings remain outside this gate.
    """
    if not isinstance(original_summary, str) or not original_summary.strip():
        raise ValueError("Independent original summary required.")
    original_summary.encode("utf-8")
    if not isinstance(storyboard, Storyboard) or storyboard.summary != original_summary:
        raise ValueError("Structurally validated Storyboard and exact independent summary required.")
    storyboard = Storyboard.model_validate(storyboard)
    if (not isinstance(prompts, list) or len(prompts) != 4
            or any(not isinstance(p, ScenePrompt) for p in prompts)
            or any(type(p.scene_index) is not int for p in prompts)
            or [p.scene_index for p in prompts] != [1, 2, 3, 4]):
        raise ValueError("Four aligned ScenePrompts required.")
    sources = {_SPECIES[m.group(1).casefold()]: m.group(0) for m in _VI_SOURCE.finditer(original_summary)}
    source_mentions = {_SPECIES[m.group(1).casefold()] for m in _VI_MENTION.finditer(original_summary)}
    if (not sources or source_mentions - sources.keys() or _AMBIGUOUS_VI.search(original_summary)
            or any(q in original_summary for q in '\"“”‘’')):
        return CharacterConsistencyReport(abstentions=("source_outside_literal_profile",))

    issues = []
    abstentions = []
    checked = 0
    seen = set()
    characters = {c.id: (i, c) for i, c in enumerate(storyboard.characters)}
    for i, (scene, prompt) in enumerate(zip(storyboard.scenes, prompts)):
        caption = scene.caption_vi
        anchor = _VI_SUBJECT.match(caption)
        if not anchor or _AMBIGUOUS_VI.search(caption) or any(q in caption for q in '\"“”‘’'):
            abstentions.append(f"scene_{scene.index}_caption_outside_profile")
            continue
        expected = _SPECIES[anchor.group(1).casefold()]
        if len({_SPECIES[m.group(1).casefold()] for m in _VI_MENTION.finditer(caption)}) > 1:
            abstentions.append(f"scene_{scene.index}_multiple_caption_species")
            continue
        if expected not in sources:
            abstentions.append(f"scene_{scene.index}_subject_not_grounded_in_input")
            continue
        candidates = [(scene.image_prompt_en, "storyboard", ("scenes", i, "image_prompt_en")),
                      (prompt.prompt, "scene_prompts", (i, "prompt"))]
        if len(scene.characters) == 1:
            position, character = characters[scene.characters[0]]
            candidates.append((character.visual, "storyboard", ("characters", position, "visual")))
        else:
            abstentions.append(f"scene_{scene.index}_visual_alignment_ambiguous")
        for text, source, location in candidates:
            text.encode("utf-8")
            subject = _EN_SUBJECT.match(text)
            if (not subject or text[subject.end():].startswith("'") or _AMBIGUOUS_EN.search(text)
                    or any(q in text for q in '\"“”‘’')):
                abstentions.append(f"scene_{scene.index}_english_subject_outside_profile")
                continue
            observed = _SPECIES[subject.group(1).casefold()]
            checked += 1
            if observed == expected:
                continue
            if (observed in sources or expected in
                    {_SPECIES[m.group(1).casefold()] for m in _EN_MENTION.finditer(text)}):
                abstentions.append(f"scene_{scene.index}_actor_alignment_ambiguous")
                continue
            key = (source, location, expected, observed)
            if key in seen:
                continue
            seen.add(key)
            issues.append(CharacterConsistencyIssue(
                location=location, expected_species=expected, observed_species=observed,
                evidence=(CharacterEvidence(source="original_summary", location=(), quote=sources[expected]),
                          CharacterEvidence(source="storyboard", location=("scenes", i, "caption_vi"), quote=anchor.group(0)),
                          CharacterEvidence(source=source, location=location, quote=subject.group(0))),
            ))
    return CharacterConsistencyReport(issues=tuple(issues), checked_comparisons=checked,
                                      abstentions=tuple(abstentions))
