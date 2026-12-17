"""Independent surface audit of elevator negation in ranked results.

This detector is deliberately kept separate from scripts/p1/elevator_scoring.py. The
latter drives the indexed rule signal and is tuned for precision; counting how many
negated listings remain in a run's top 50 with the same module would be circular.
Here a small fixed set of surface patterns flags an explicit elevator denial or a
failure report, unless a nearby resolution cue clearly resolves that mention.

It is an audit proxy, not ground truth: use it together with the qrels and a manual
inspection of the contrast, and do not turn it into the rule scorer.
"""
import re

AUDIT_NEGATION_RE = re.compile(
    r"\b(?:"
    r"no\s+(?:elevator|lift)s?|"
    r"without\s+(?:an?\s+)?(?:elevator|lift)s?|"
    r"(?:not|doesn't|don't|didn't|does\s+not|do\s+not|did\s+not)\s+have\s+"
    r"(?:an?\s+|any\s+)?(?:elevator|lift)s?|"
    r"not\s+(?:have|has)\s+(?:an?\s+)?(?:elevator|lift)s?|"
    r"(?:elevator|lift)s?\s+(?:is\s+|was\s+|are\s+|were\s+)?"
    r"(?:broken|broke|out\s+of\s+(?:order|service)|"
    r"not\s+(?:working|functioning)|unavailable|closed)|"
    r"(?:elevator|lift)s?\s+"
    r"(?:didn't|did\s+not|doesn't|does\s+not|wasn't|was\s+not|isn't|is\s+not)\s+"
    r"(?:work(?:ing)?|function(?:ing)?|available)|"
    r"sem\s+(?:elevador|ascensor)(?:es)?|"
    r"n[aã]o\s+(?:h[aá]|tem|existe)\s+(?:elevador|ascensor)(?:es)?|"
    r"(?:elevador|ascensor)(?:es)?\s+(?:est[aá]\s+)?"
    r"(?:avariad[oa]|quebrad[oa]|inoperante|fora\s+de\s+servi[cç]o)|"
    r"(?:elevador|ascensor)(?:es)?\s+n[aã]o\s+"
    r"(?:funciona|existe|est[aá]\s+a\s+funcionar)"
    r")\b",
    re.IGNORECASE,
)
AUDIT_RESOLUTION_RE = re.compile(
    r"\b(?:fixed|repaired|replaced|resolved|restored|works?\s+now|working\s+again|"
    r"now\s+(?:it\s+)?works?|arranjad[oa]|reparad[oa]|substitu[ií]d[oa]|resolvid[oa]|"
    r"j[aá]\s+funciona|funciona\s+agora|(?:est[aá]|estava)\s+a\s+funcionar)\b",
    re.IGNORECASE,
)
AUDIT_TAIL_SPLIT_RE = re.compile(
    r"[,;]|\b(?:but|however|and|mas|por[eé]m|e)\b", re.IGNORECASE
)
AUDIT_ABSENCE_RE = re.compile(
    r"\b(?:no\s+(?:elevator|lift)s?|without\s+(?:an?\s+|any\s+)?(?:elevator|lift)s?"
    r"|(?:not|doesn't|don't|didn't|does\s+not|do\s+not|did\s+not)\s+have\s+"
    r"(?:an?\s+|any\s+)?(?:elevator|lift)s?"
    r"|sem\s+(?:elevador|ascensor)(?:es)?"
    r"|n[aã]o\s+(?:h[aá]|tem|existe)\s+(?:elevador|ascensor)(?:es)?)\b",
    re.IGNORECASE,
)
AUDIT_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+")
AUDIT_TOKEN_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)
AUDIT_REFERENCE_RE = re.compile(
    r"^(?:elevators?|elevador(?:es)?|lifts?|ascensor(?:es)?|it|them|they|"
    r"ele|ela|eles|elas|isto|isso)$",
    re.IGNORECASE,
)
AUDIT_NEGATING_WORDS = {
    "not", "never", "no", "without", "não", "nao", "nunca", "sem",
    "isn't", "wasn't", "aren't", "weren't", "doesn't", "don't", "didn't",
    "hasn't", "haven't", "hadn't", "won't", "can't", "cannot",
}
AUDIT_SKIP_WORDS = {
    "the", "a", "an", "this", "that", "these", "those", "our", "my", "his",
    "her", "its", "their", "your", "is", "was", "are", "were", "be", "been",
    "being", "has", "have", "had", "does", "did", "do", "will", "would",
    "can", "could", "should", "must", "may", "might", "not", "never", "no",
    "now", "again", "already", "finally", "just", "then", "soon", "still",
    "properly", "fully", "completely", "and", "but", "or", "so", "yet",
    "working", "work", "works", "functioning", "functions", "function",
    "fixed", "repaired", "replaced", "resolved", "restored",
    "broken", "broke", "faulty", "defective", "unavailable", "closed",
    "missing", "stuck", "out", "of", "order", "service", "non", "functional",
    "o", "os", "as", "um", "uma", "é", "era", "foi", "são", "eram", "foram",
    "está", "estava", "ser", "tem", "tinha", "há", "não", "nao", "nunca",
    "sem", "já", "agora", "ainda", "também", "finalmente", "depois", "então",
    "e", "mas", "ou", "porém", "embora", "funciona", "funcionava", "funcionar",
    "avariado", "avariada", "quebrado", "quebrada", "inoperante", "indisponível",
    "fora", "de", "em", "por", "com", "para", "serviço",
}


def split_sentences(text: str) -> list[str]:
    return [part.strip() for part in AUDIT_SENTENCE_RE.split(text or "") if part.strip()]


def _tokens(text: str) -> list[str]:
    return [match.group(0).lower() for match in AUDIT_TOKEN_RE.finditer(text)]


AUDIT_TARGET_RE = re.compile(
    r"(?:elevators?|elevador(?:es)?|lifts?|ascensor(?:es)?)", re.IGNORECASE
)


def _resolution_refers_to_elevator(sentence: str, match: re.Match) -> bool:
    """Surface check that a resolution cue refers to the elevator, not another noun."""
    tail = AUDIT_TAIL_SPLIT_RE.split(sentence[match.end():], maxsplit=1)[0]
    tail_tokens = _tokens(tail)[:3]
    if tail_tokens:
        if AUDIT_REFERENCE_RE.match(tail_tokens[0]):
            return True
        if len(tail_tokens) > 1 and tail_tokens[0] in {
            "the", "a", "an", "o", "os", "as", "um", "uma"
        }:
            if AUDIT_REFERENCE_RE.match(tail_tokens[1]):
                return True
        if any(AUDIT_TARGET_RE.fullmatch(token) for token in tail_tokens):
            return True
    before = [
        (token, position)
        for token, position in (
            (entry.group(0).lower(), entry.start())
            for entry in AUDIT_TOKEN_RE.finditer(sentence)
        )
        if position < match.start()
    ]
    for index in range(len(before) - 1, max(-1, len(before) - 8), -1):
        token = before[index][0]
        if AUDIT_REFERENCE_RE.match(token):
            if AUDIT_TARGET_RE.fullmatch(token):
                return True
            prefix = [item for item, _ in before[:index]]
            return all(
                item in AUDIT_SKIP_WORDS or AUDIT_REFERENCE_RE.match(item)
                for item in prefix
            )
        if token not in AUDIT_SKIP_WORDS:
            return False
    return False


def _sentence_resolves_elevator(sentence: str) -> bool:
    tokens = [(match.group(0).lower(), match.start())
              for match in AUDIT_TOKEN_RE.finditer(sentence)]
    for resolution in AUDIT_RESOLUTION_RE.finditer(sentence):
        resolution_index = next(
            (index for index, (_, start) in enumerate(tokens) if start >= resolution.start()),
            len(tokens),
        )
        before = [token for token, _ in tokens[max(0, resolution_index - 2):resolution_index]]
        if any(
            token in AUDIT_NEGATING_WORDS or token.endswith("n't")
            for token in before
        ):
            continue
        if _resolution_refers_to_elevator(sentence, resolution):
            return True
    return False


def _negation_is_resolved(sentence: str, negation: re.Match) -> bool:
    tokens = [
        (match.group(0).lower(), match.start())
        for match in AUDIT_TOKEN_RE.finditer(sentence)
    ]
    for resolution in AUDIT_RESOLUTION_RE.finditer(sentence, negation.end()):
        resolution_index = next(
            (index for index, (_, start) in enumerate(tokens) if start >= resolution.start()),
            len(tokens),
        )
        before = [token for token, _ in tokens[max(0, resolution_index - 2):resolution_index]]
        if any(
            token in AUDIT_NEGATING_WORDS or token.endswith("n't")
            for token in before
        ):
            continue
        if _resolution_refers_to_elevator(sentence, resolution):
            return True
    return False


def audit_negative(text: str) -> bool:
    """True when a sentence reports a denied/broken elevator without a resolution."""
    sentences = split_sentences(text)
    for index, sentence in enumerate(sentences):
        for negation in AUDIT_NEGATION_RE.finditer(sentence):
            if _negation_is_resolved(sentence, negation):
                continue
            if (
                not AUDIT_ABSENCE_RE.search(sentence)
                and index + 1 < len(sentences)
                and _sentence_resolves_elevator(sentences[index + 1])
            ):
                continue
            return True
    return False


def audit_listing(description: str, review_texts: list[str] | tuple[str, ...] = ()) -> dict[str, bool]:
    description_negative = audit_negative(description)
    reviews_negative = audit_negative(" ".join(str(text or "") for text in review_texts))
    return {
        "negated_description": description_negative,
        "negated_reviews": reviews_negative,
        "negated_either": description_negative or reviews_negative,
    }
