"""Narrow literal checks, not an event extractor or a replacement for human review."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field

from src.image_generator.schemas import ScenePrompt
from src.story_generator.character_grounding import derive_character_grounding
from .character_consistency import CharacterEvidence
from .schema import Storyboard

_SPECIES = {"cáo": "fox", "thỏ": "rabbit", "bò": "cow", "chó": "dog",
            "mèo": "cat", "rùa": "turtle", "sói": "wolf"}
_VI = "(?:" + "|".join(_SPECIES) + ")"
_EN = "(?:fox|rabbit|hare|cow|cattle|dog|cat|turtle|wolf)"
_EN_CANONICAL = {"hare": "rabbit", "cattle": "cow"}
_VI_ACTOR = rf"(?:một\s+)?(?:(?:chú|con|cô)\s+)?({_VI})\b"
_EN_ACTOR = (rf"(?:(?:a|an|the)\s+)?(?:(?:small|large|little|brown|red|orange|white|black|"
             rf"young|old|fluffy|friendly)\s+)*({_EN})\b")
_VI_SUBJECT = re.compile(rf"^\s*{_VI_ACTOR}", re.I)
_EN_SUBJECT = re.compile(rf"^\s*{_EN_ACTOR}", re.I)
_VI_HELP = re.compile(rf"^\s*{_VI_ACTOR}\s+giúp\s+{_VI_ACTOR}", re.I)
_EN_HELP = re.compile(rf"^\s*{_EN_ACTOR}\s+helps?\s+{_EN_ACTOR}", re.I)
_SENTENCE = re.compile(r"[^.!?。！？]+(?:[.!?。！？]+|$)")
_UNCERTAIN = re.compile(
    r"\b(?:không|chẳng|chưa|mơ|giả|tranh|tượng|ẩn dụ|nếu|ước|mong)\b|biến thành|hóa thành|"
    r"có thể|có lẽ|tưởng là|đóng vai|cải trang|đồ chơi|mặt nạ|mong rằng|"
    r"\b(?:not|no|without|either|or|if|might|would|could|may|costume|toy|statue|mask|picture|named|called|pretends?)\b",
    re.I,
)
_FOLLOWERS = frozenset((
    "đi chạy đứng ngồi nằm bơi ăn uống gặp giúp nhìn thấy tìm lấy mang làm kéo đẩy "
    "đến trở cùng ở trong bên bị được có đã sẽ và rồi cảm phát cố"
).split())
_CUES = {"gratitude": re.compile(r"\bcảm\s+ơn\b", re.I),
         "sharing": re.compile(r"\bchia\s+sẻ\b", re.I)}


def _uncertain(text: str) -> bool:
    return bool(_UNCERTAIN.search(text) or any(c in text for c in '\"\'“”‘’?!？'))


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class EndingGrounding(_Record):
    version: Literal["literal-ending-cues-v1"] = "literal-ending-cues-v1"
    source: Literal["original_summary"] = "original_summary"
    quote: str | None = None
    start: int | None = None
    end: int | None = None
    literal_cues: tuple[str, ...] = ()
    abstentions: tuple[str, ...] = ()
    semantic_validity: Literal["not_checked"] = "not_checked"


def derive_ending_grounding(original_summary: str) -> EndingGrounding:
    """Exact final sentence/span for two literal cues; no gold event inventory."""
    if not isinstance(original_summary, str) or not original_summary.strip():
        raise ValueError("Independent original summary required.")
    original_summary.encode("utf-8")
    sentences = [m for m in _SENTENCE.finditer(original_summary) if m.group().strip()]
    if not sentences or _uncertain(original_summary):
        return EndingGrounding(abstentions=("ending_outside_literal_profile",))
    last = sentences[-1]
    cues = tuple(name for name, pattern in _CUES.items() if pattern.search(last.group()))
    if not cues:
        return EndingGrounding(abstentions=("no_supported_literal_ending_cue",))
    return EndingGrounding(quote=last.group(), start=last.start(), end=last.end(), literal_cues=cues)


class ContentIssue(_Record):
    # Missing references are engineering diagnostics, not a ninth human semantic code.
    code: Literal["SCENE_CHARACTER_REFERENCE_MISSING", "CHARACTER_ROLE_MISMATCH", "CHARACTER_CATALOG_COMPOSITE"]
    severity: Literal["error"] = "error"
    source: Literal["storyboard", "scene_prompts"] = "storyboard"
    location: tuple[str | int, ...]
    expected_character_id: str | None = None
    actual_references: tuple[str, ...] | None = None
    evidence: tuple[CharacterEvidence, ...]
    message: str


class ContentConsistencyReport(_Record):
    rule_version: Literal["literal-content-consistency-v2"] = "literal-content-consistency-v2"
    issues: tuple[ContentIssue, ...] = ()
    ending: EndingGrounding
    observed_ending_cues: tuple[str, ...] = ()
    unobserved_ending_cues: tuple[str, ...] = ()
    abstentions: tuple[str, ...] = ()
    human_review_required: Literal[True] = True

    @computed_field
    @property
    def blocked(self) -> bool:
        return bool(self.issues)

    @computed_field
    @property
    def semantic_validity(self) -> Literal["failed", "not_checked"]:
        return "failed" if any(i.code == "CHARACTER_ROLE_MISMATCH" for i in self.issues) else "not_checked"


class ContentConsistencyError(ValueError):
    stage = "content_consistency"

    def __init__(self, report: ContentConsistencyReport):
        super().__init__("Reference hoặc vai trò nhân vật mâu thuẫn rõ ràng; dừng trước Image Generation.")
        self.report = report


def _subject(text: str, english: bool = False):
    if _uncertain(text):
        return None
    match = (_EN_SUBJECT if english else _VI_SUBJECT).match(text)
    if not match or text[match.end():].startswith(("-", "'")):
        return None
    word = re.match(r"\s+(\w+)", text[match.end():])
    if word and ((english and word.group(1).casefold() in {"and", "named"})
                 or (not english and word.group(1).casefold() not in _FOLLOWERS)):
        return None
    species = match.group(1).casefold()
    return (_EN_CANONICAL.get(species, species) if english else _SPECIES[species], match.group())


# Deliberately narrow catalog grammar; not NER, gender inference or event scoring.
_ACTOR_WORD = r"(?:girl|boy|woman|man|fox|rabbit|hare|cow|cattle|dog|cat|turtle|wolf)"
_ACTOR_PHRASE = rf"(?:a|an|the)\s+(?:(?:small|large|little|young|old|brown|red|white|black|orange|fluffy|friendly)\s+)*({_ACTOR_WORD})\b"
_CATALOG_HEAD = re.compile(rf"^\s*{_ACTOR_PHRASE}", re.I)
_ACTOR_MENTION = re.compile(rf"\b{_ACTOR_PHRASE}", re.I)
_NONLITERAL = re.compile(r"\b(?:toy|statue|picture|painting|portrait|costume|mask|shaped|like|dreams?|thinks?|remembers?|imagines?|pretends?|story|about|offscreen|poster)\b", re.I)


def _catalog_reference_issues(summary, board, prompts, source_species_safe):
    """Check explicit catalog declarations; do not claim their identities are true.

    Only exact input-grounded IDs or unique source species permit ID alignment.
    Multiple actors of one kind, nonliteral descriptions and mental scenes abstain.
    """
    issues, abstentions, catalog = [], [], {}
    grounding = derive_character_grounding(summary)
    species = {h.preferred_english_species: h.quote for h in grounding.hints}
    for position, character in enumerate(board.characters):
        visual = character.visual
        if _uncertain(visual) or _NONLITERAL.search(visual):
            abstentions.append(f"catalog_{position}_nonliteral_or_ambiguous")
            continue
        head = _CATALOG_HEAD.match(visual)
        if not head:
            abstentions.append(f"catalog_{position}_outside_singular_profile")
            continue
        other = re.match(rf"\s+and\s+{_ACTOR_PHRASE}", visual[head.end():], re.I)
        if other:
            issues.append(ContentIssue(code="CHARACTER_CATALOG_COMPOSITE",
                location=("characters", position, "visual"),
                evidence=(CharacterEvidence(source="storyboard", location=("characters", position, "visual"),
                    quote=visual[:head.end()+other.end()]),),
                message="One catalog entry declares two coordinated individuals; keep separate IDs, no automatic rewrite."))
            continue
        kind = _EN_CANONICAL.get(head.group(1).lower(), head.group(1).lower())
        catalog.setdefault(kind, []).append((position, character, head.group()))
    for kind, entries in catalog.items():
        if len(entries) != 1 or _uncertain(summary):
            abstentions.append(f"catalog_{kind}_source_or_identity_ambiguous")
            continue
        position, character, quote = entries[0]
        name = (re.search(rf"(?<!\w){re.escape(character.id)}(?!\w)", summary)
                if len(character.id) >= 2 and character.id[0].isupper() and character.id.isalpha() else None)
        source_quote = name.group() if name else species.get(kind) if source_species_safe else None
        if source_quote is None:
            abstentions.append(f"catalog_{position}_no_independent_identity_anchor")
            continue
        for i, (scene, prompt) in enumerate(zip(board.scenes, prompts)):
            text = scene.image_prompt_en
            if _uncertain(text) or _NONLITERAL.search(text):
                abstentions.append(f"scene_{scene.index}_reference_mentions_ambiguous")
                continue
            mention = next((m for m in _ACTOR_MENTION.finditer(text)
                if _EN_CANONICAL.get(m.group(1).lower(), m.group(1).lower()) == kind), None)
            if mention is None:
                continue
            evidence = (CharacterEvidence(source="original_summary", location=(), quote=source_quote),
                CharacterEvidence(source="storyboard", location=("characters", position, "visual"), quote=quote),
                CharacterEvidence(source="storyboard", location=("scenes", i, "image_prompt_en"), quote=mention.group()))
            for refs, owner, location in [(scene.characters, "storyboard", ("scenes", i, "characters")),
                                         (prompt.character_ids, "scene_prompts", (i, "character_ids"))]:
                if character.id not in refs:
                    issues.append(ContentIssue(code="SCENE_CHARACTER_REFERENCE_MISSING", source=owner,
                        location=location, expected_character_id=character.id, actual_references=tuple(refs),
                        evidence=evidence, message="Explicit depicted actor has a unique independently anchored catalog ID missing from references."))
    return issues, abstentions


def check_content_consistency(summary: str, storyboard: Storyboard, prompts: list[ScenePrompt]) -> ContentConsistencyReport:
    """Check uniquely evidenced singular subjects; unknown identities/grammar abstain."""
    ending = derive_ending_grounding(summary)
    if not isinstance(storyboard, Storyboard) or storyboard.summary != summary:
        raise ValueError("Validated Storyboard and independent exact summary required.")
    board = Storyboard.model_validate(storyboard)
    if (not isinstance(prompts, list) or len(prompts) != 4
            or any(not isinstance(p, ScenePrompt) or type(p.scene_index) is not int for p in prompts)
            or [p.scene_index for p in prompts] != [1, 2, 3, 4]):
        raise ValueError("Four aligned ScenePrompts required.")
    observed = tuple(k for k in ending.literal_cues if any(
        not _uncertain(s.caption_vi) and _CUES[k].search(s.caption_vi) for s in board.scenes
    ))
    abstentions = list(ending.abstentions)
    unobserved = tuple(k for k in ending.literal_cues if k not in observed)
    if unobserved:
        abstentions.append("ending_cues_not_demonstrated_paraphrase_requires_human_review")
    grounding = derive_character_grounding(summary)
    source_species = {h.preferred_english_species for h in grounding.hints}
    # Names, compounds, groups and identity ambiguity cannot establish an ID mapping.
    mentions = list(re.finditer(rf"\b{_VI}\b", summary, re.I))
    source_safe = (grounding.status == "grounded_hints" and not _uncertain(summary)
                   and len(source_species) == len(grounding.hints)
                   and not re.search(rf"\b(?:hai|ba|nhiều|các|những|đàn)\s+(?:con|chú|cô)\s+{_VI}\b", summary, re.I))
    for mention in mentions:
        following = re.match(r"\s+(\w+)", summary[mention.end():])
        if following and following.group(1).casefold() not in _FOLLOWERS:
            source_safe = False
        if _SPECIES[mention.group().casefold()] not in source_species:
            source_safe = False
    issues = []
    if not source_safe:
        abstentions.append("source_identity_outside_unique_literal_profile")
    else:
        catalog = {}
        for position, character in enumerate(board.characters):
            actor = _subject(character.visual, True)
            if actor:
                catalog.setdefault(actor[0], []).append((position, character, actor[1]))
        help_frames = [m for sentence in _SENTENCE.finditer(summary)
                       if (m := _VI_HELP.match(sentence.group()))]
        help_count = len(re.findall(r"\bgiúp\b", summary, re.I))
        expected_help = (tuple(_SPECIES[w.casefold()] for w in help_frames[0].groups())
                         if len(help_frames) == help_count == 1 else None)
        if help_count > 1:
            abstentions.append("source_help_relation_not_unique")
        for index, (scene, prompt) in enumerate(zip(board.scenes, prompts)):
            vi, en = _subject(scene.caption_vi), _subject(scene.image_prompt_en, True)
            if not vi or not en or vi[0] != en[0] or vi[0] not in source_species:
                abstentions.append(f"scene_{scene.index}_primary_subject_alignment_ambiguous")
            elif len(catalog.get(vi[0], [])) != 1:
                abstentions.append(f"scene_{scene.index}_catalog_identity_not_unique")
            else:
                position, character, quote = catalog[vi[0]][0]
                source_quote = next(h.quote for h in grounding.hints if h.preferred_english_species == vi[0])
                evidence = (CharacterEvidence(source="original_summary", location=(), quote=source_quote),
                            CharacterEvidence(source="storyboard", location=("characters", position, "visual"), quote=quote),
                            CharacterEvidence(source="storyboard", location=("scenes", index, "caption_vi"), quote=vi[1]),
                            CharacterEvidence(source="storyboard", location=("scenes", index, "image_prompt_en"), quote=en[1]))
                for refs, owner, location in [(scene.characters, "storyboard", ("scenes", index, "characters")),
                                              (prompt.character_ids, "scene_prompts", (index, "character_ids"))]:
                    if character.id not in refs:
                        issues.append(ContentIssue(code="SCENE_CHARACTER_REFERENCE_MISSING", source=owner, location=location,
                            expected_character_id=character.id, actual_references=tuple(refs), evidence=evidence,
                            message="Uniquely aligned depicted primary actor is missing from references; no ID was inserted."))
            if expected_help and expected_help[0] != expected_help[1] and not _uncertain(scene.caption_vi):
                for text, pattern, source, location in [
                    (scene.caption_vi, _VI_HELP, "storyboard", ("scenes", index, "caption_vi")),
                    (scene.image_prompt_en, _EN_HELP, "storyboard", ("scenes", index, "image_prompt_en")),
                ]:
                    match = pattern.match(text)
                    if (not match or _uncertain(text)
                            or len(re.findall(r"\b(?:giúp|helps?|helping)\b", text, re.I)) != 1):
                        continue
                    pair = tuple((_SPECIES[w.casefold()] if pattern is _VI_HELP else
                                  _EN_CANONICAL.get(w.casefold(), w.casefold())) for w in match.groups())
                    if pair == expected_help[::-1]:
                        issues.append(ContentIssue(code="CHARACTER_ROLE_MISMATCH", location=location,
                            evidence=(CharacterEvidence(source="original_summary", location=(), quote=help_frames[0].group()),
                                      CharacterEvidence(source=source, location=location, quote=match.group())),
                            message="Single literal help relation has its helper and recipient reversed."))
    catalog_issues, catalog_abstentions = _catalog_reference_issues(summary, board, prompts, source_safe)
    # Existing primary-subject checks can report the same missing reference.
    seen = {(i.code, i.source, i.location, i.expected_character_id) for i in issues}
    for issue in catalog_issues:
        key = (issue.code, issue.source, issue.location, issue.expected_character_id)
        if key not in seen:
            issues.append(issue)
            seen.add(key)
    return ContentConsistencyReport(issues=tuple(issues), ending=ending, observed_ending_cues=observed,
        unobserved_ending_cues=unobserved, abstentions=tuple(abstentions + catalog_abstentions))
