"""Literal animal translation hints from the independent input, never a candidate."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field

GROUNDING_VERSION = "input-animal-species-v1"
_WORDS = {"cáo": "fox", "thỏ": "rabbit", "bò": "cow", "chó": "dog",
          "mèo": "cat", "rùa": "turtle", "sói": "wolf"}
_PREFIX = re.compile(r"\b(?:chú|con|cô)\s+(?P<word>[^\W\d_]+)", re.IGNORECASE)
_AMBIGUOUS = re.compile(
    r"không phải|chẳng phải|biến thành|hóa thành|giả làm|đóng vai|cải trang|mơ thấy|"
    r"đồ chơi|bức tượng|mặt nạ|ẩn dụ|có thể là|có lẽ là|không rõ|tưởng là|như (?:một )?(?:chú|con|cô)|"
    r"\b(?:cáo|thỏ|bò|chó|mèo|rùa|sói)\s+hay\s+", re.IGNORECASE,
)
_COMPOUND = re.compile(r"^(?:bò (?:cạp|sát|biển)|chó (?:sói|biển)|mèo (?:biển|máy)|thỏ biển|cáo bay)\b", re.IGNORECASE)
_NEXT_WORD = re.compile(r"^\s+([^\W\d_]+)")
_SAFE_FOLLOWERS = frozenset((
    "và rồi đang đi chạy đứng ngồi nằm bơi ăn uống gặp giúp nhìn thấy tìm lấy mang làm kéo đẩy "
    "đến trở cùng ở trong bên bị được có đã sẽ tên nhỏ lớn nâu trắng đen đỏ xám vàng"
).split())


class SpeciesHint(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    source: Literal["original_summary"] = "original_summary"
    quote: str
    start: int
    end: int
    vietnamese_animal: str
    preferred_english_species: str


class CharacterGrounding(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    version: Literal["input-animal-species-v1"] = GROUNDING_VERSION
    scope: Literal["nonexhaustive_species_hints_not_entity_inventory"] = "nonexhaustive_species_hints_not_entity_inventory"
    hints: tuple[SpeciesHint, ...] = ()
    abstentions: tuple[str, ...] = ()
    semantic_validity: Literal["not_checked"] = "not_checked"

    @computed_field
    @property
    def status(self) -> Literal["grounded_hints", "partial", "abstained"]:
        if not self.hints:
            return "abstained"
        return "partial" if self.abstentions else "grounded_hints"


def derive_character_grounding(original_summary: str) -> CharacterGrounding:
    """Preserve exact strings/spans; no closed roster, inferred IDs, events or labels.

    Supported literal noun phrases are chú/con/cô + one of seven animal names.
    Compounds, quotations and identity ambiguity abstain rather than invent a
    translation. Repeated mentions do not imply multiple distinct individuals.
    """
    if not isinstance(original_summary, str) or not original_summary.strip():
        raise ValueError("Independent nonblank summary required.")
    try:
        original_summary.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("Summary must support UTF-8 transport.") from exc
    if (_AMBIGUOUS.search(original_summary) or any(q in original_summary for q in '\"\'“”‘’')
            or '?' in original_summary):
        return CharacterGrounding(abstentions=("identity_or_literal_reading_uncertain",))
    hints = []
    reasons = []
    for match in _PREFIX.finditer(original_summary):
        word = match.group("word")
        tail = original_summary[match.end():]
        follower = _NEXT_WORD.match(tail)
        uncertain_boundary = (bool(follower and follower.group(1).casefold() not in _SAFE_FOLLOWERS)
                              or bool(tail and not tail[0].isspace() and tail[0] not in ",.;:!?"))
        if (word.casefold() not in _WORDS or uncertain_boundary
                or _COMPOUND.match(original_summary[match.start("word"):])):
            reasons.append("noun_phrase_outside_supported_species_profile")
            continue
        hints.append(SpeciesHint(quote=match.group(0), start=match.start(), end=match.end(),
                                 vietnamese_animal=word, preferred_english_species=_WORDS[word.casefold()]))
    if not hints and not reasons:
        reasons.append("no_supported_literal_animal_mention")
    return CharacterGrounding(hints=tuple(hints), abstentions=tuple(reasons))
