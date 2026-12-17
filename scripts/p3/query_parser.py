"""Understands what a query asks for around the listing and where (proposal P3), with a dictionary.

From the text of a query it extracts:
  near          the concepts (geo_features.CONCEPTS) the listing must be near: "beach" in "near the beach"
  mentioned     the concepts that appear without a cue of proximity, so they are not a condition: "with parking"
  city          the city area ("lisboa" or "porto") and
  municipality  the municipality, written as in the index ("PORTO", "Lisboa"), both of the first place named
The query is the one the setups search; the parser only adds these conditions, it never changes the text.

The rules are written here and are the same for every query, so they can be fixed before the evaluation:
  1. Case, accents and punctuation do not matter. English and Portuguese words are in the same dictionary.
  2. The longest phrase wins ("parque de estacionamento" is parking, not a park; "car park" too).
  3. A concept is a condition only if a cue ("near", "close to", "next to", "walking distance", "perto de", "junto a",
     ...) comes before it. A cue reaches the concepts that follow it, with at most WINDOW other words between the cue
     (or the previous concept) and the concept: "near the park and a supermarket" reaches both. A place name counts
     as another word ("near the Porto metro station"). The reach ends at a word of STOPS ("in", "with", "em",
     "com", ...).
  4. Only the first place named is used. A place that is not in the data is ignored.

Municipality names come from data/processed/geo_features.csv (python scripts/p3/geo_features.py), so they are the ones
of the index. To teach the parser a word, add it to CONCEPT_WORDS, CUES or PLACE_ALIASES.

Usage: python scripts/p3/query_parser.py "family apartment close to the beach in Lisbon"
       python scripts/p3/query_parser.py --check      runs the examples of EXAMPLES and the queries of the M2
"""
import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import geo_features as gf

ROOT = Path(__file__).resolve().parents[2]

# Words of each concept of geo_features.CONCEPTS
CONCEPT_WORDS = {
    "beach": ["beach", "beaches", "praia", "praias"],
    "park": ["park", "parks", "garden", "gardens", "parque", "parques", "jardim", "jardins"],
    "supermarket": ["supermarket", "supermarkets", "grocery store", "grocery stores", "supermercado", "supermercados"],
    "parking": ["parking", "parking lot", "car park", "car parks", "estacionamento", "parque de estacionamento",
                "parqueamento"],
    "metro": ["metro", "subway", "underground", "metro station", "subway station", "metropolitano",
              "estacao de metro"],
    "museum": ["museum", "museums", "museu", "museus"],
    "historic": ["historic", "historical", "monument", "monuments", "castle", "castles", "church", "churches",
                 "memorial", "memorials", "historic center", "historic centre", "old town", "monumento",
                 "monumentos", "castelo", "castelos", "igreja", "igrejas", "historico", "historica",
                 "centro historico"],
    "food_drink": ["restaurant", "restaurants", "bar", "bars", "pub", "pubs", "restaurante", "restaurantes"],
}

# Words that ask for something to be close to the listing
CUES = ["near", "nearby", "close", "next", "steps", "walk", "walking distance", "minutes", "perto", "junto",
        "proximo", "ao lado", "a pe", "passos"]

# Words that end the reach of a cue ("near the center WITH parking": parking is not meant to be near)
STOPS = {"in", "em", "with", "com", "without", "sem", "for", "para", "that", "which", "que", "at", "on"}
WINDOW = 3  # other words allowed between a cue (or the previous concept) and a concept

# Other ways to name a municipality of the index (all in lower case, no accents). The source of the data drops the
# accented letter of some names ("Lourinh", "Sobral De Monte Agrao").
PLACE_ALIASES = {
    "lisbon": "lisboa",
    "oporto": "porto",
    "gaia": "vila nova de gaia",
    "lourinha": "lourinh",
    "sobral de monte agraco": "sobral de monte agrao",
}

EXAMPLES = [  # text, near, city, municipality
    ("quiet apartment near historic monuments in Porto", ["historic"], "porto", "PORTO"),
    ("family apartment close to the beach in Lisbon", ["beach"], "lisboa", "Lisboa"),
    ("apartamento perto da praia em Cascais", ["beach"], "lisboa", "Cascais"),
    ("flat close to the metro and a supermarket in Lisbon", ["metro", "supermarket"], "lisboa", "Lisboa"),
    ("walking distance to museums, bars and restaurants in Lisboa", ["museum", "food_drink"], "lisboa", "Lisboa"),
    ("near a big old park in Porto", ["park"], "porto", "PORTO"),
    ("perto do parque de estacionamento em Vila Nova de Gaia", ["parking"], "porto", "VILA NOVA DE GAIA"),
    ("apartamento junto à praia na Lourinhã", ["beach"], "lisboa", "Lourinh"),
    ("next to the car park in Sintra", ["parking"], "lisboa", "Sintra"),
    ("apartment near the historic center with parking", ["historic"], None, None),
    ("apartment with free parking in Oporto", [], "porto", "PORTO"),
    ("quiet flat in the Póvoa  de Varzim", [], "porto", "PÓVOA DE VARZIM"),
    ("apartment with a river view", [], None, None),
    ("apartment 5 minutes from the beach in Porto", ["beach"], "porto", "PORTO"),
    ("a short walk to the metro in Lisbon", ["metro"], "lisboa", "Lisboa"),
    ("apartment near the Porto metro station", ["metro"], "porto", "PORTO"),
    ("walk-in shower near the park", ["park"], None, None),
]


@dataclass
class Parsed:
    query: str
    near: list = field(default_factory=list)
    mentioned: list = field(default_factory=list)
    city: str = None
    municipality: str = None
    matches: list = field(default_factory=list)  # (phrase, kind, value) of every word of the dictionary found


def words_of(text):
    """The words of a text, in lower case and without accents or punctuation."""
    return re.findall(r"[a-z0-9]+", gf.norm(text))


class QueryParser:
    def __init__(self, geo=None):
        geo = gf.load() if geo is None else geo
        places = geo[["city", "municipality", "municipality_key"]].drop_duplicates()
        if places["municipality_key"].duplicated().any():
            raise ValueError("a municipality has the same name in two city areas")
        place = {r.municipality_key: (r.city, r.municipality) for r in places.itertuples()}
        words = {}

        def add(phrase, entry):
            phrase = " ".join(words_of(phrase))
            if words.setdefault(phrase, entry) != entry:
                raise ValueError(f"{phrase!r} means both {words[phrase]} and {entry}")

        for concept, phrases in CONCEPT_WORDS.items():
            if concept not in gf.CONCEPTS:
                raise ValueError(f"{concept!r} is not a concept of geo_features.CONCEPTS")
            for phrase in phrases:
                add(phrase, ("concept", concept))
        for phrase in CUES:
            add(phrase, ("cue", None))
        for key, value in place.items():
            add(key, ("place", value))
        for alias, target in PLACE_ALIASES.items():
            if target not in place:
                raise ValueError(f"the alias {alias!r} is for {target!r}, which is not a municipality of the index")
            add(alias, ("place", place[target]))
        self.words = words
        self.longest = max(len(p.split()) for p in words)

    def parse(self, text):
        tokens = words_of(text)
        result = Parsed(text)
        gap = None  # other words since the cue or the last concept it reached; None when no cue is open
        i = 0
        while i < len(tokens):
            for n in range(min(self.longest, len(tokens) - i), 0, -1):
                entry = self.words.get(" ".join(tokens[i:i + n]))
                if entry:
                    break
            else:
                entry, n = None, 1
            word = " ".join(tokens[i:i + n])
            i += n
            if entry is None:
                if gap is not None:
                    gap = None if word in STOPS or gap >= WINDOW else gap + 1
                continue
            kind, value = entry
            result.matches.append((word, kind, value))
            if kind == "cue":
                gap = 0
            elif kind == "concept":
                target = result.mentioned if gap is None else result.near
                if value not in target:
                    target.append(value)
                gap = None if gap is None else 0
            else:  # a place: it is also one of the other words, as in "near the Porto metro station"
                if result.municipality is None:
                    result.city, result.municipality = value
                if gap is not None:
                    gap = None if gap >= WINDOW else gap + 1
        result.mentioned = [c for c in result.mentioned if c not in result.near]
        return result


def check(parser):
    """Runs EXAMPLES and the queries of the M2 (IN1 and IN2 ask for something near, IN3 and IN4 do not)."""
    cases = list(EXAMPLES)
    for need in ("in1", "in2", "in3", "in4"):
        text = json.loads((ROOT / f"scripts/queries/{need}.setup2.json").read_text(encoding="utf-8"))["query"]
        expected = {"in1": (["historic"], "porto", "PORTO"), "in2": (["beach"], "lisboa", "Lisboa")}
        cases.append((text, *expected.get(need, ([], None, None))))
    failed = 0
    for text, near, city, municipality in cases:
        got = parser.parse(text)
        ok = (got.near, got.city, got.municipality) == (near, city, municipality)
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {text!r}")
        if not ok:
            print(f"     expected near={near} city={city} municipality={municipality}")
            print(f"     got      near={got.near} city={got.city} municipality={got.municipality}")
    print(f"\n{len(cases) - failed} of {len(cases)} as expected")
    return failed


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query", nargs="?", help="the text of the query")
    ap.add_argument("--check", action="store_true", help="run the examples")
    args = ap.parse_args()
    if not gf.OUT.exists():
        sys.exit(f"{gf.OUT} does not exist: run python scripts/p3/geo_features.py first")
    parser = QueryParser()
    if args.check:
        sys.exit(1 if check(parser) else 0)
    if not args.query:
        ap.error("give the text of a query or --check")
    print(json.dumps(asdict(parser.parse(args.query)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
