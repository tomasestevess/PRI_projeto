"""Finds which aspects of configs/aspects.json a query asks for, in English or Portuguese.

A query without any aspect gets no boost, so it is ranked exactly as without the aspect signals. An aspect that the
query rejects ("no parking needed", "sem varanda") does not count.

Usage: python scripts/query_aspects.py "<query>" ["<query>" ...]
"""
import json
import re
import sys
import unicodedata
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "configs" / "aspects.json"
# A negation right before the aspect, or "not needed" right after it
NEGATED_BEFORE = re.compile(r"(?:\b(?:no|not|without|nao|sem)|n['’]t)\s+(?:(?:need|want|care|preciso|quero|de|about|for|"
                            r"a|an|any|the|um|uma)\s+){0,3}$", re.I)
NEGATED_AFTER = re.compile(r"^\s+(?:is |are )?(?:not (?:needed|necessary|required|important)|unnecessary)", re.I)


def load_aspects(path=CONFIG):
    return json.loads(Path(path).read_text(encoding="utf-8"))["aspects"]


def fold(text):
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


def detect(query, aspects):
    """The names of the aspects that the query asks for."""
    text = fold(query)
    found = []
    for name, spec in aspects.items():
        if any(not NEGATED_BEFORE.search(text[:m.start()]) and not NEGATED_AFTER.match(text[m.end():])
               for m in re.finditer(spec["query"], text, re.I)):
            found.append(name)
    return found


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    aspects = load_aspects()
    for q in sys.argv[1:]:
        print(f"{', '.join(detect(q, aspects)) or '-':20} {q}")
