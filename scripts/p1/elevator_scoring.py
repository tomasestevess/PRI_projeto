"""Rule-based elevator mention scores for listing descriptions and reviews.

The rules are deliberately simple and local. They detect mentions of an elevator,
look for a language-appropriate negation cue in the same clause, and neutralise a
negated mention when a resolution cue in the same sentence clearly refers back to
the elevator. English and Portuguese cues are covered because descriptions are
often in Portuguese, while reviews are translated to English in setup 2.
Portuguese text is detected so the Portuguese contraction "no" ("in the") is not
mistaken for the English negator "no".

Reviews use recency precedence: when reviews disagree, the newest review that
mentions an elevator determines the review signal (docs/relevance-criteria.md, IN4).
Older mentions do not dilute a clear newer review and a resolved mention is neutral,
not positive.
"""
import re
from collections.abc import Iterable

TARGET_PATTERN = r"(?:elevators?|elevador(?:es)?|lifts?|ascensor(?:es)?)"
TARGET_RE = re.compile(rf"\b{TARGET_PATTERN}\b", re.IGNORECASE)

# Cues are looked for in a local clause window around the mention (before: 5 tokens,
# after: up to 7 tokens before a comma/semicolon or a new-clause contrast marker).
FRONT_WORDS = 5
BACK_WORDS = 7
RESOLUTION_TOKEN_LIMIT = 20
RESOLUTION_WINDOW_BEFORE = 8

# English negation cues. Bare "no" and "without" only count before the target
# ("no elevator", "without an elevator"); after the target "elevator without wifi"
# is not a denial of the elevator. "no longer working/available" is covered separately.
EN_NEGATION_CORE = (
    r"not|never|lack(?:s|ing)?|missing|unavailable|closed|faulty|defective|"
    r"broken|broke|out\s+of\s+(?:order|service)|non[- ]?functional|"
    r"doesn't|don't|didn't|isn't|aren't|wasn't|weren't|won't|can't|cannot|"
    r"couldn't|shouldn't|hasn't|haven't|hadn't|"
    r"does\s+not|do\s+not|did\s+not|is\s+not|are\s+not|was\s+not|were\s+not|"
    r"will\s+not|can\s+not|could\s+not|has\s+not|have\s+not|had\s+not|"
    r"not\s+(?:working|functioning|available|present|in\s+service|operating)|"
    r"(?:doesn't|don't|didn't|does\s+not|do\s+not|did\s+not)\s+(?:work|function)|"
    r"no\s+longer\s+(?:works?|working|functions?|functioning)"
)
EN_NEGATION_BEFORE_RE = re.compile(
    rf"\b(?:{EN_NEGATION_CORE}|no|without)\b", re.IGNORECASE
)
EN_NEGATION_AFTER_RE = re.compile(
    rf"\b(?:{EN_NEGATION_CORE}|"
    r"no\s+(?:longer\s+)?(?:works?|working|functions?|functioning|available|access|service))\b",
    re.IGNORECASE,
)

# Portuguese negation cues. The contraction "no" (em + o) is deliberately absent.
PT_NEGATION_CORE = (
    r"n[aã]o|nunca|falta(?:m)?|avariad[oa]|avariou|quebrad[oa]|quebrou|inoperante|"
    r"indispon[ií]vel|fora\s+de\s+servi[cç]o|com\s+defeito|estragad[oa]|"
    r"n[aã]o\s+(?:funciona|est[aá]\s+a\s+funcionar|trabalha)|"
    r"n[aã]o\s+(?:h[aá]|tem|existe)"
)
PT_NEGATION_BEFORE_RE = re.compile(
    rf"\b(?:{PT_NEGATION_CORE}|sem)\b", re.IGNORECASE
)
PT_NEGATION_AFTER_RE = re.compile(rf"\b(?:{PT_NEGATION_CORE})\b", re.IGNORECASE)

# Phrases that look like a negator but are positive (pseudo-negation or a negated
# negative state such as "not broken" / "não está avariado"). Removing them before
# the negation search keeps ordinary sentences neutral/positive as appropriate.
PSEUDO_NEGATION_RE = re.compile(
    r"\b(?:"
    r"no\s+(?:problems?|issues?|troubles?|complaints?|worries|faults?)"
    r"|without\s+(?:any\s+)?(?:problems?|issues?|troubles?|complaints?|worries)"
    r"|(?:not|never|no)\s+(?:a\s+|an\s+|any\s+)?"
    r"(?:problems?|issues?|troubles?|complaints?|worries|faults?)"
    r"|(?:not|never)\s+(?:been\s+|be\s+|being\s+)?(?:a\s+|an\s+|any\s+)?"
    r"(?:broken|broke|defective|faulty|unavailable|closed|missing|stuck|"
    r"non[- ]?functional|out\s+of\s+(?:order|service))"
    r"|(?:isn't|wasn't|aren't|weren't|hasn't\s+been|haven't\s+been|hadn't\s+been)\s+"
    r"(?:a\s+|an\s+|any\s+)?(?:broken|broke|defective|faulty|unavailable|closed|"
    r"missing|stuck|non[- ]?functional|out\s+of\s+(?:order|service))"
    r"|n[aã]o\s+(?:est[aá]|estava|[eé]|era|foi)\s+(?:avariad[oa]|quebrad[oa]|"
    r"inoperante|indispon[ií]vel|fora\s+de\s+servi[cç]o|estragad[oa])"
    r"|n[aã]o\s+(?:avariou|quebrou)"
    r"|nunca\s+(?:esteve|foi|est[aá])\s+(?:avariad[oa]|quebrad[oa]|inoperante)"
    r"|sem\s+(?:problemas?|avarias?|issues?)"
    r"|n[aã]o\s+(?:h[aá]|tem|[eé])\s+(?:problemas?|avarias?|issues?)"
    r")\b",
    re.IGNORECASE,
)
NOT_ONLY_RE = re.compile(r"\b(?:not\s+only|n[aã]o\s+(?:s[oó]|apenas))\b", re.IGNORECASE)

# Resolution cues are unambiguous phrases: bare "works"/"working" would also match
# "not working" or "didn't work" and wrongly neutralise a negative mention. A cue
# preceded by a negator ("not fixed", "never repaired", "sem ser reparado") is
# ignored in _is_resolved.
RESOLUTION_RE = re.compile(
    r"\b(?:"
    r"fixed|repaired|replaced|resolved|restored|reinstated|"
    r"works?\s+(?:now|again|properly|fine)|"
    r"working\s+(?:now|again|properly|fine)|"
    r"now\s+(?:it\s+)?(?:works?|working|functions?|functioning)|"
    r"functioning\s+(?:now|again|properly)|"
    r"no\s+longer\s+(?:broken|out\s+of\s+(?:order|service)|not\s+working|unavailable)|"
    r"arranjad[oa]|reparad[oa]|substitu[ií]d[oa]|resolvid[oa]|j[aá]\s+funciona|"
    r"funciona(?:va)?\s+(?:agora|novamente|de\s+novo|bem)|"
    r"(?:est[aá]|estava)\s+(?:a\s+funcionar|operacional|a\s+trabalhar)|"
    r"voltou\s+a\s+funcionar|a\s+funcionar\s+novamente|agora\s+funciona"
    r")\b",
    re.IGNORECASE,
)
RESOLUTION_TAIL_SPLIT_RE = re.compile(
    r"[,;]|\b(?:but|however|whereas|although|though|while|and|mas|por[eé]m|"
    r"contudo|embora|e)\b",
    re.IGNORECASE,
)
ABSENCE_NEGATION_RE = re.compile(
    rf"\b(?:"
    rf"no\s+(?:an?\s+|any\s+)?(?:working\s+|functioning\s+)?{TARGET_PATTERN}"
    rf"|without\s+(?:an?\s+|any\s+)?(?:working\s+|functioning\s+)?{TARGET_PATTERN}"
    rf"|(?:not|doesn't|don't|didn't|does\s+not|do\s+not|did\s+not)\s+have\s+"
    rf"(?:an?\s+|any\s+)?{TARGET_PATTERN}"
    rf"|(?:isn't|aren't|wasn't|weren't)\s+(?:an?\s+|any\s+)?{TARGET_PATTERN}"
    rf"|n[aã]o\s+(?:h[aá]|tem|existe)\s+(?:um\s+|uma\s+)?{TARGET_PATTERN}"
    rf"|sem\s+(?:um\s+|uma\s+)?{TARGET_PATTERN}"
    r")\b",
    re.IGNORECASE,
)
NEGATING_WORDS = {
    "not", "never", "no", "without", "cannot", "can't", "isn't", "aren't",
    "wasn't", "weren't", "don't", "doesn't", "didn't", "won't", "hasn't",
    "haven't", "hadn't", "sem", "não", "nao", "nunca",
}
REFERENCE_RE = re.compile(
    rf"^(?:{TARGET_PATTERN}|it|them|they|this|that|which|these|those|"
    r"ele|ela|eles|elas|isto|isso)$",
    re.IGNORECASE,
)
TOKEN_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+")
AMENITY_RE = re.compile(
    r"^(?:elevators?|elevador(?:es)?|ascensor(?:es)?)(?:\b|$)", re.IGNORECASE
)

# Strong Portuguese word cues, used to choose the cue set for a sentence. The
# target word itself ("elevador"/"ascensor") is a clear signal; "no" is excluded
# because it is also an English negator. Diacritics alone are not used: English
# descriptions often contain Portuguese place names such as "São Bento" or
# "Luís I bridge", which must not switch the cue set to Portuguese.
PORTUGUESE_HINT_RE = re.compile(
    r"\b(?:n[aã]o|nunca|sem|elevador(?:es)?|ascensor(?:es)?|edif[ií]cio|pr[eé]dio|"
    r"apartamento|est[aá]|estava|[eé]|era|foi|foram|tem|tinha|h[aá]|avariad[oa]|"
    r"avariou|quebrad[oa]|inoperante|indispon[ií]vel|servi[cç]o|funciona(?:va)?|"
    r"funcionar|mas|tamb[eé]m|muito|para|pelo|pela|dos|das)\b",
    re.IGNORECASE,
)

# Clause boundaries for the local context around a target mention.
CLAUSE_BOUNDARY_RE = re.compile(
    r"[,;]|\b(?:but|however|whereas|although|though|while|mas|por[eé]m|contudo|embora)\b",
    re.IGNORECASE,
)
CONTRAST_RE = re.compile(
    r"\b(?:but|however|whereas|although|though|while|and|mas|por[eé]m|contudo|embora|e)\b",
    re.IGNORECASE,
)
AND_RE = re.compile(r"\b(?:and|e)\b", re.IGNORECASE)
DETERMINER_TAIL_RE = re.compile(
    r"^(?:the|a|an|this|that|these|those|our|my|his|her|its|their|your|"
    r"o|a|os|as|um|uma|este|esta|esse|essa)(?:\s+\w+){0,2}$",
    re.IGNORECASE,
)
DETERMINERS = {"the", "a", "an", "our", "my", "his", "her", "its", "their", "your",
               "this", "that", "these", "those", "o", "a", "os", "as", "um", "uma"}
SAME_SUBJECT_START_RE = re.compile(
    r"^(?:it|they|this|that|which|these|those|ele|ela|eles|elas|isto|isso|"
    r"is|was|are|were|be|been|being|has|have|had|does|did|do|will|would|can|"
    r"could|should|must|may|might|isn't|wasn't|aren't|weren't|doesn't|don't|"
    r"didn't|won't|can't|couldn't|shouldn't|hasn't|haven't|hadn't|"
    r"not|never|no|without|still|now|again|also|always|sometimes|then|just|"
    r"only|already|finally|properly|fully|completely|broken|broke|faulty|"
    r"defective|unavailable|closed|missing|stuck|out|working|works?|working|"
    r"functioning|functions?|function|fixed|repaired|replaced|resolved|restored|"
    r"n[aã]o|nunca|sem|est[aá]|estava|[eé]|era|foi|tem|tinha|funciona(?:va)?|"
    r"trabalha(?:va)?|avariad[oa]|quebrad[oa]|inoperante|indispon[ií]vel|"
    r"fora|ainda|j[aá]|tamb[eé]m)\b",
    re.IGNORECASE,
)

# Tokens that may stand between the elevator reference and a resolution cue in the
# same clause: auxiliaries, adverbs, connectors and elevator state words. A new
# noun such as "wifi" is not skipped, so "lift broken, wifi fixed" stays negative.
RESOLUTION_SUBJECT_SKIP = {
    "the", "a", "an", "our", "my", "his", "her", "its", "their", "your",
    "this", "that", "these", "those",
    "is", "was", "are", "were", "be", "been", "being", "am",
    "has", "have", "had", "does", "did", "do", "will", "would", "can",
    "could", "should", "must", "may", "might", "cannot",
    "isn't", "wasn't", "aren't", "weren't", "doesn't", "don't", "didn't",
    "won't", "can't", "couldn't", "shouldn't", "hasn't", "haven't", "hadn't",
    "not", "never", "no", "without", "now", "again", "already", "finally",
    "just", "then", "soon", "still", "properly", "fully", "completely",
    "eventually", "later", "also", "only", "and", "but", "or", "so", "yet",
    "working", "work", "works", "functioning", "functions", "function",
    "fixed", "repaired", "replaced", "resolved", "restored", "reinstated",
    "broken", "broke", "faulty", "defective", "unavailable", "closed",
    "missing", "stuck", "out", "of", "order", "service", "non", "functional",
    "problem", "problems", "issue", "issues", "trouble", "troubles",
    "day", "days", "week", "weeks", "month", "months", "year", "years",
    "hour", "hours", "minute", "minutes", "night", "nights", "morning",
    "evening", "afternoon", "time", "times", "one", "two", "three", "four",
    "five", "six", "seven", "eight", "nine", "ten", "few", "several", "couple",
    "o", "os", "as", "um", "uma", "este", "esta", "esse", "essa", "isso",
    "isto", "ele", "ela", "eles", "elas", "é", "era", "foi", "são", "eram",
    "foram", "está", "estava", "estiveram", "estar", "ser", "tem", "tinha",
    "tinham", "teve", "há", "havia", "não", "nao", "nunca", "sem", "já",
    "agora", "ainda", "também", "finalmente", "depois", "então", "bem", "mal",
    "totalmente", "completamente", "novamente", "e", "mas", "ou", "porém",
    "contudo", "embora", "funciona", "funcionava", "funcionar", "funcionando",
    "trabalha", "trabalhava", "trabalhar", "avariado", "avariada", "avariou",
    "quebrado", "quebrada", "inoperante", "indisponível", "indisponivel",
    "fechado", "fechada", "estragado", "estragada", "preso", "presa",
    "fora", "de", "em", "por", "com", "para", "serviço", "servico",
}


def split_sentences(text: str) -> list[str]:
    """Split text into simple sentence-sized units for local polarity cues."""
    return [part.strip() for part in SENTENCE_RE.split(text or "") if part.strip()]


def _tokens(sentence: str) -> list[tuple[str, int, int]]:
    return [(m.group(0).lower(), m.start(), m.end()) for m in TOKEN_RE.finditer(sentence)]


def _first_token_after(tokens: list[tuple[str, int, int]], position: int) -> int:
    for index, (_, start, _) in enumerate(tokens):
        if start >= position:
            return index
    return len(tokens)


def _last_token_before(tokens: list[tuple[str, int, int]], position: int) -> int:
    for index in range(len(tokens) - 1, -1, -1):
        if tokens[index][2] <= position:
            return index
    return 0


def _same_subject_continuation(remainder: str) -> bool:
    """Whether text after a contrast/coordinator keeps the elevator as subject."""
    tokens = [match.group(0).lower() for match in TOKEN_RE.finditer(remainder)]
    if not tokens:
        return False
    first = tokens[0]
    if SAME_SUBJECT_START_RE.match(first):
        return True
    if REFERENCE_RE.match(first):
        return True
    if first in DETERMINERS and len(tokens) > 1 and REFERENCE_RE.match(tokens[1]):
        return True
    return False


def _before_clause(sentence: str, start: int) -> str:
    prefix = sentence[:start]
    boundary = 0
    for match in CLAUSE_BOUNDARY_RE.finditer(prefix):
        boundary = match.end()
    # "not working and the elevator is fine" starts a new clause after "and";
    # only split on "and/e" when the target has its own determiner phrase.
    for match in AND_RE.finditer(prefix):
        if match.start() < boundary:
            continue
        remainder = prefix[match.end():].strip()
        if not remainder or DETERMINER_TAIL_RE.fullmatch(remainder):
            boundary = match.end()
    return " ".join(prefix[boundary:].split()[-FRONT_WORDS:])


def _comma_continues_same_subject(remainder: str) -> bool:
    """Whether a comma introduces an elliptical continuation of the same subject."""
    text = remainder.lstrip()
    marker = CONTRAST_RE.match(text)
    if marker:
        text = text[marker.end():].lstrip()
    return _same_subject_continuation(text)


def _after_clause(sentence: str, end: int) -> str:
    suffix = sentence[end:]
    boundary = len(suffix)
    for separator in re.finditer(r"[,;]", suffix):
        if separator.group(0) == "," and _comma_continues_same_subject(
            suffix[separator.end():]
        ):
            continue
        boundary = separator.start()
        break
    for match in CONTRAST_RE.finditer(suffix[:boundary]):
        if not _same_subject_continuation(suffix[match.end():]):
            boundary = match.start()
            break
    return " ".join(suffix[:boundary].split()[:BACK_WORDS])


def _is_portuguese(sentence: str) -> bool:
    return PORTUGUESE_HINT_RE.search(sentence) is not None


def _cue_is_negated(tokens: list[tuple[str, int, int]], resolution_start: int) -> bool:
    preceding = tokens[max(0, resolution_start - 2):resolution_start]
    return any(
        token in NEGATING_WORDS or token.endswith("n't")
        for token, _, _ in preceding
    )


def _cue_refers_to_target(
    sentence: str,
    tokens: list[tuple[str, int, int]],
    match: re.Match,
    resolution_start: int,
    target_index: int | None,
) -> bool:
    """True when the resolution cue's subject/object is the elevator or an anaphor."""
    if resolution_start >= len(tokens):
        return False
    # Object reference directly after the cue: "fixed it", "repaired the lift".
    # Stop at a conjunction so "fixed and it works now" is not read as "fixed it".
    tail = RESOLUTION_TAIL_SPLIT_RE.split(sentence[match.end():], maxsplit=1)[0]
    tail_tokens = [token for token, _, _ in _tokens(tail)[:3]]
    if tail_tokens:
        if REFERENCE_RE.match(tail_tokens[0]):
            return True
        if (
            tail_tokens[0] in DETERMINERS
            and len(tail_tokens) > 1
            and REFERENCE_RE.match(tail_tokens[1])
        ):
            return True
        if any(TARGET_RE.fullmatch(token) for token in tail_tokens):
            return True

    # Subject reference before the cue: "the lift was repaired", "it works now".
    limit = max(-1, resolution_start - RESOLUTION_WINDOW_BEFORE)
    if target_index is not None:
        limit = max(limit, target_index - 1)
    for index in range(resolution_start - 1, limit, -1):
        token = tokens[index][0]
        if REFERENCE_RE.match(token):
            if TARGET_RE.fullmatch(token):
                return True
            if target_index is None:
                # In a following sentence, an anaphor is only trusted when it is
                # not preceded by another topic noun ("The host fixed it", "It works").
                prefix = [item for item, _, _ in tokens[:index]]
                return all(item in RESOLUTION_SUBJECT_SKIP for item in prefix)
            # In the same sentence, an anaphor must not follow an unrelated noun
            # such as "wifi" between the elevator mention and the anaphor.
            between = [item for item, _, _ in tokens[target_index + 1:index]]
            return all(
                item in RESOLUTION_SUBJECT_SKIP or TARGET_RE.fullmatch(item)
                for item in between
            )
        if token not in RESOLUTION_SUBJECT_SKIP:
            return False
    return False


def _resolution_cue_resolves(
    sentence: str, match: re.Match, tokens: list[tuple[str, int, int]],
    target_index: int | None = None,
) -> bool:
    resolution_start = _first_token_after(tokens, match.start())
    if resolution_start >= len(tokens):
        return False
    if _cue_is_negated(tokens, resolution_start):
        return False
    return _cue_refers_to_target(sentence, tokens, match, resolution_start, target_index)


def _is_resolved(sentence: str, target_end: int) -> bool:
    """True when a resolution cue after the mention refers back to the elevator."""
    tokens = _tokens(sentence)
    target_index = _last_token_before(tokens, target_end)
    portuguese = _is_portuguese(sentence)
    after_re = PT_NEGATION_AFTER_RE if portuguese else EN_NEGATION_AFTER_RE
    # A resolution before a later negation ("repaired but not working") does not
    # resolve the later failure. Look for resolution cues after the last negation.
    search_from = target_end
    for negation in after_re.finditer(sentence, target_end):
        search_from = max(search_from, negation.end())
    for match in RESOLUTION_RE.finditer(sentence, search_from):
        resolution_start = _first_token_after(tokens, match.start())
        if resolution_start - target_index > RESOLUTION_TOKEN_LIMIT:
            break
        if _resolution_cue_resolves(sentence, match, tokens, target_index):
            return True
    return False


def _sentence_resolves_elevator(sentence: str) -> bool:
    """True when a following sentence has a resolution cue referring to the elevator."""
    tokens = _tokens(sentence)
    for match in RESOLUTION_RE.finditer(sentence):
        if _resolution_cue_resolves(sentence, match, tokens):
            return True
    return False


def _is_absence_denial(sentence: str) -> bool:
    """True for a denial of presence ("no lift", "sem elevador"), not a failure."""
    return ABSENCE_NEGATION_RE.search(sentence) is not None


def sentence_polarity(sentence: str) -> int | None:
    """Return +1, -1, or 0 for an elevator mention; None means no elevator was mentioned."""
    matches = list(TARGET_RE.finditer(sentence))
    if not matches:
        return None
    portuguese = _is_portuguese(sentence)
    before_re = PT_NEGATION_BEFORE_RE if portuguese else EN_NEGATION_BEFORE_RE
    after_re = PT_NEGATION_AFTER_RE if portuguese else EN_NEGATION_AFTER_RE

    polarities: list[int] = []
    for match in matches:
        before = _before_clause(sentence, match.start())
        after = _after_clause(sentence, match.end())
        before = NOT_ONLY_RE.sub(" ", before)
        after = NOT_ONLY_RE.sub(" ", after)
        before = PSEUDO_NEGATION_RE.sub(" ", before)
        after = PSEUDO_NEGATION_RE.sub(" ", after)

        if not before_re.search(before) and not after_re.search(after):
            polarities.append(1)
            continue
        if _is_resolved(sentence, match.end()):
            polarities.append(0)
        else:
            polarities.append(-1)

    total = sum(polarities)
    return 1 if total > 0 else -1 if total < 0 else 0


def score_texts(texts: Iterable[str]) -> float:
    """Aggregate sentence polarities with one unit of smoothing toward neutral."""
    observations: list[int] = []
    for text in texts:
        sentences = split_sentences(text)
        for index, sentence in enumerate(sentences):
            polarity = sentence_polarity(sentence)
            if polarity is None:
                continue
            if (
                polarity < 0
                and not _is_absence_denial(sentence)
                and index + 1 < len(sentences)
                and _sentence_resolves_elevator(sentences[index + 1])
            ):
                polarity = 0
            observations.append(polarity)
    if not observations:
        return 0.0
    return sum(observations) / (len(observations) + 1)


def _review_items(reviews: Iterable[object] | None) -> list[tuple[str, str]]:
    """Normalise review inputs: strings, (date, text) pairs, or indexed review dicts."""
    items: list[tuple[str, str]] = []
    for review in reviews or ():
        if isinstance(review, dict):
            date = str(review.get("date") or review.get("review_date") or "")
            text = str(review.get("comments_en") or review.get("comments") or "")
        elif isinstance(review, (tuple, list)) and len(review) == 2:
            date, text = str(review[0] or ""), str(review[1] or "")
        else:
            date, text = "", str(review or "")
        items.append((date, text))
    return items


def has_elevator_mention(text: str) -> bool:
    return TARGET_RE.search(text or "") is not None


def score_reviews(reviews: Iterable[object] | None, *, recency: bool = True) -> float:
    """Score review evidence; the newest review that mentions an elevator wins.

    Reviews with an ISO date are ordered newest first. Reviews without a date are
    treated as older than dated ones. If no review carries a date, the mentioning
    reviews are averaged as before.
    """
    mentioning = [(date, text) for date, text in _review_items(reviews)
                  if has_elevator_mention(text)]
    if not mentioning:
        return 0.0
    if not recency:
        return score_texts(text for _, text in mentioning)

    mentioning.sort(key=lambda item: item[0], reverse=True)
    newest_date = mentioning[0][0]
    if not newest_date:
        # No dates available: fall back to averaging the mentioning reviews.
        return score_texts(text for _, text in mentioning)
    newest = [text for date, text in mentioning if date == newest_date]
    return score_texts(newest)


def listing_has_elevator(amenities: Iterable[str] | None) -> bool:
    """Read the elevator amenity without interpreting free-form description text."""
    if isinstance(amenities, str):
        amenities = [amenities]
    return any(AMENITY_RE.search(str(item).strip()) for item in (amenities or ()))


def combine_polarity(
    description_score: float, review_score: float, description_weight: float = 0.60
) -> float:
    """Combine description and review evidence, letting a negative newest review win.

    A description can still describe the building, while a newer review reports that
    the elevator is broken or absent. In that case the negative review must not be
    diluted into a positive combined score (docs/relevance-criteria.md, IN4).
    """
    combined = (
        description_weight * description_score
        + (1 - description_weight) * review_score
    )
    if review_score < 0:
        combined = min(combined, review_score)
    return max(-1.0, min(1.0, combined))


def score_listing(
    description: str, reviews: Iterable[object] | None, amenities: Iterable[str] | None
) -> dict[str, float | int]:
    """Return the amenity flag and separate/combined polarity scores for a listing."""
    description_score = score_texts([description])
    review_score = score_reviews(reviews)
    combined_score = combine_polarity(description_score, review_score)
    return {
        "has_elevator": int(listing_has_elevator(amenities)),
        "elevator_desc_score": description_score,
        "elevator_review_score": review_score,
        "elevator_score": combined_score,
    }
