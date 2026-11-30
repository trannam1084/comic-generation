"""Conservative SDXL text eligibility, not general language or semantic validation."""

import hashlib
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field

VERSION = "sdxl-english-eligibility-v2"
_WORDS = re.compile(r"[^\W\d_]+", re.UNICODE)
# Reviewed prose/style vocabulary, not a claim to recognize every English word.
_ENGLISH = frozenset("""
a an the this that these those and or of in on at to from by with without for into
near beside under above over through across behind between next together while as
is are was were has have its their his her they he she it two three four one
small large little big young old brown red orange white black blue green yellow
purple grey gray pink light dark golden wooden round narrow long short soft warm
beautiful friendly happy sad worried smiling tall curly straight hair eyes face fur
ears tail shell shirt dress trousers pants shoes jacket hat wearing wears worn
fox rabbit hare turtle tortoise cow cattle dog cat wolf bird mouse lion boy girl man
woman person child children gardener carpenter farmer neighbor friend brother sister
forest river stream bank riverbank grass garden tree plant flower field hill road
path house home room school classroom book page notebook table chair leg bench
basket food apple fruit ball water wallet key keys bag bridge village village chief
vase cup tool hammer seed tent rain wind sunlight sky mountain stone leaves leaf
finds find walks walk walking runs run running stands stand standing sits sit sitting
looks look looking sees see helps help helping carries carry carrying holds hold
holding picks pick picking retrieves retrieve retrieving drops drop dropping falls
fall falling gives give giving shares share sharing thanks thank thanking smiles
smile sleeping sleeps sleep wakes wake reaches reach wins win losing loses goes go
waters water watering plants planting grows growing repairs repair repairing cuts
cut cutting measures measure measuring reads read reading writes write writing
opens open opening closes close closing returns return returning brings bring
brings takes take taking says say asks ask shows show points point points
character characters scene scenes synthetic test illustration comic book clean line
art vibrant colors consistent design watercolor detailed cinematic style portrait
view wide close shot full body background foreground composition illustration
text letters watermark signature blurry low quality deformed extra limbs negative
caption panel panels image images english prompt visual descriptions cap scarf coat
named called café naive naïve colorful coloured colored color glasses family
gets getting down up out back off away again each every all both many some no not
but then until after before finally first second third fourth end ending
holds holding tries try trying carefully gently slowly quickly safely happily
same only single left right side front back inside outside empty full new broken
damaged torn tired asleep awake muddy wet dry daylight nighttime morning evening
traditional rural urban vietnamese asian comicbook hands hand feet foot head heads
clothes clothing blackboard desk shelf shelves wooden whitewall grassland meadow
sun sunny blue sky human humans animal animals repairable success accepted
""".split())
_VERBS = frozenset("""
is are was were wears wearing walks walking runs running stands standing sits sitting
looks looking finds sees helps helping carries carrying holds holding picks retrieves
retrieve retrieving drops falls gives shares thanks smiles sleeping sleeps wakes
reaches wins goes waters planting plants repairs repairing cuts measures reads writes
opens closes returns brings takes says asks shows points tries
""".split())
_DETERMINERS = {"a", "an", "the", "two", "three", "four", "one", "his", "her", "their"}
# Closed grammatical classes, not an expanding dictionary of animals/adjectives.
_PREPOSITIONS = frozenset("""with without in on at to from by for into near beside under above over through
across behind between beneath beyond along around against upon within past
""".split())
_CLAUSES = re.compile(r"[.!?;,\r\n]+")
_VI = frozenset("""
một những người nhân vật chú cô con đang mặc áo quần tóc mắt màu lông giỏ thỏ cáo
rùa bò chó mèo vườn cây cảnh giúp đi chạy đứng ngồi nhìn thấy lấy làm rồi cùng trong
trên dưới bên cạnh thức ăn cảm ơn chia sẻ
""".split())
_VI_ASCII = re.compile(r"\b(?:mot (?:nguoi|chu|con)|dang (?:di|chay|ngoi|dung)|"
                       r"mac ao|mau (?:do|xanh|vang)|nguoi (?:dan|tho|lam))\b", re.I)
_SOURCE_STOP = _VI | frozenset("mot chu con toi khi sau neu vi va la co o anh em".split())


class TextEligibility(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    location: tuple[str | int, ...]
    status: Literal["supported_english", "unsupported", "uncertain"]
    reason: str
    sha256: str | None
    evidence_basis: tuple[str, ...] = ()


class LanguageEligibilityReport(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    policy_version: str = VERSION
    fields: tuple[TextEligibility, ...]
    semantic_validity: Literal["not_checked"] = "not_checked"

    @computed_field
    @property
    def status(self) -> Literal["supported_english", "unsupported", "uncertain"]:
        statuses = {f.status for f in self.fields}
        return "unsupported" if "unsupported" in statuses else "uncertain" if "uncertain" in statuses else "supported_english"

    @computed_field
    @property
    def blocked(self) -> bool:
        return self.status != "supported_english"


class VisualTextPolicyError(ValueError):
    stage = "language_eligibility"

    def __init__(self, report):
        super().__init__("Văn bản SDXL chưa đủ điều kiện English; dừng trước tải model ảnh.")
        self.report = report


def _proper_names(summary):
    """Names require independent input evidence; candidate IDs are never authority."""
    summary = unicodedata.normalize("NFC", summary)
    names = {m.group().casefold() for m in _WORDS.finditer(summary)
             if m.group()[0].isupper() and m.group().casefold() not in _SOURCE_STOP}
    names.update(m.group(1).casefold() for m in re.finditer(
        r"\b(?:bạn|tên|chị|anh|cô|ông|bé)\s+([A-ZĐ][^\W\d_]*)", summary))
    return names


def _open_english_frame(words, names):
    """Bounded noun/verb frames allow unfamiliar content words, not arbitrary clauses.

    Require an article/grounded-name subject and a reviewed predicate or a 'with'
    description. Each comma/sentence fragment is assessed separately by the caller.
    Three consecutive unfamiliar tokens is the maximum supported term span. This
    is positive syntactic eligibility evidence, not proof of language or meaning.
    """
    if not words or len(words) > 80 or words[0] not in _DETERMINERS | names:
        return False
    pivots = [i for i, w in enumerate(words) if i > 0 and w in _VERBS | {"with"}]
    if not pivots:
        return False
    pivot = pivots[0]
    if not 1 <= pivot <= 7 or (pivot == 1 and words[0] in _DETERMINERS):
        return False
    # A 'with' visual must contain both a subject and a descriptive complement.
    if words[pivot] == "with" and pivot + 1 == len(words):
        return False
    anchors = _DETERMINERS | _PREPOSITIONS | _VERBS | {"and", "or", "is", "are"}
    if sum(w in anchors for w in words) < 3:
        return False
    if not any(w in names or w in _ENGLISH - anchors for w in words):
        return False
    # A verb alone cannot turn an arbitrary unknown tail into eligible English.
    tail = words[pivot + 1:]
    if any(w not in _ENGLISH and w not in names for w in tail) and not any(w in anchors for w in tail) and words[pivot] != "with":
        return False
    # At least half the tokens must have reviewed lexical or input-name support;
    # unknown vocabulary alone is never positive language evidence.
    unknown = [w not in _ENGLISH and w not in names and w not in anchors for w in words]
    if sum(unknown) * 2 > len(words):
        return False
    run = 0
    for unfamiliar in unknown:
        run = run + 1 if unfamiliar else 0
        if run > 3:
            return False
    return True


def check_text(text, location, *, original_summary="", allow_empty=False):
    """Classify transport, literal foreign clauses, reviewed words and English term slots."""
    if not isinstance(text, str):
        return TextEligibility(location=location, status="unsupported", reason="invalid_text_type", sha256=None)
    digest = hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()
    def result(status, reason, *basis):
        return TextEligibility(location=location, status=status, reason=reason, sha256=digest, evidence_basis=basis)
    try:
        text.encode("utf-8")
    except UnicodeError:
        return result("unsupported", "invalid_utf8_transport")
    if any(unicodedata.category(c).startswith("C") and c not in "\t\r\n" for c in text):
        return result("unsupported", "unsafe_control_character")
    if not text.strip():
        return result("supported_english" if allow_empty else "uncertain", "empty_optional" if allow_empty else "empty_required")
    analysis = unicodedata.normalize("NFC", text)
    words = [m.group().casefold() for m in _WORDS.finditer(analysis)]
    names = _proper_names(original_summary)
    vietnamese = [w for w in words if w in _VI and w not in names]
    if len(vietnamese) >= 2 or _VI_ASCII.search(analysis):
        return result("unsupported", "literal_vietnamese_clause", "lexical_construction_not_unicode")
    # Non-Latin script is unknown here, not automatically Vietnamese.
    if any(any("LATIN" not in unicodedata.name(c, "") for c in w if c.isalpha())
           for w in words if w not in names):
        return result("uncertain", "script_outside_supported_profile")
    if not words:
        return result("uncertain", "no_language_evidence")
    if vietnamese:
        return result("uncertain", "mixed_or_ambiguous_lexeme")
    used_open_frame = False
    for fragment in _CLAUSES.split(analysis):
        part = [m.group().casefold() for m in _WORDS.finditer(fragment)]
        if not part:
            if fragment.strip():
                return result("uncertain", "fragment_without_language_evidence")
            continue
        unknown = [i for i, w in enumerate(part) if w not in _ENGLISH and w not in names]
        if not unknown:
            continue
        # Preserve the original isolated technical-noun support; do not grow its
        # vocabulary. A separate bounded grammar covers longer English prose.
        content_words = _ENGLISH - (_VERBS | _DETERMINERS | _PREPOSITIONS | {"and", "or"})
        framed = (any(w in _VERBS for w in part) and any(w in _DETERMINERS for w in part)
                  and any(w in names or w in content_words for w in part))
        slots = all(i > 0 and part[i-1] in _DETERMINERS and
                    (i+1 == len(part) or part[i+1] in _ENGLISH or part[i+1] in names)
                    for i in unknown)
        if not (framed and slots) and not _open_english_frame(part, names):
            return result("uncertain", "insufficient_english_context")
        used_open_frame = True
    return result("supported_english", "bounded_english_frame" if used_open_frame else "reviewed_vocabulary",
                  "bounded_clause_grammar" if used_open_frame else "reviewed_english_terms",
                  *(('input_grounded_names',) if names.intersection(words) else ()))


def check_prompt_batch(prompts, *, original_summary=""):
    """Audit all final/negative prompts before any image loader in a batch."""
    from src.image_generator.image_generator import validate_scene_prompts
    validate_scene_prompts(prompts)
    fields = []
    for i, p in enumerate(prompts):
        fields.append(check_text(p.prompt, ("scene_prompts", i, "prompt"), original_summary=original_summary))
        fields.append(check_text(p.negative_prompt, ("scene_prompts", i, "negative_prompt"), original_summary=original_summary, allow_empty=True))
    return LanguageEligibilityReport(fields=tuple(fields))


def check_storyboard_text(storyboard, prompts):
    """Required base prompts + only referenced visuals + assembled four-prompt batch."""
    fields = []
    used = {cid for s in storyboard.scenes for cid in s.characters}
    for i, c in enumerate(storyboard.characters):
        if c.id in used:
            fields.append(check_text(c.visual, ("characters", i, "visual"), original_summary=storyboard.summary))
    for i, s in enumerate(storyboard.scenes):
        fields.append(check_text(s.image_prompt_en, ("scenes", i, "image_prompt_en"), original_summary=storyboard.summary))
    fields.extend(check_prompt_batch(prompts, original_summary=storyboard.summary).fields)
    return LanguageEligibilityReport(fields=tuple(fields))
