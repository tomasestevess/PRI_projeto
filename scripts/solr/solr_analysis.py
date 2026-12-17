"""Text analysis for a Solr core: the field types of a setup (configs/<setup>.json, key "analysis") and the
query-time synonyms (key "synonyms").

Each entry of "analysis" has a `name` and a `kind`:
  simple   standard tokenizer, lowercase, asciiFolding. No stemming, stop words or synonyms. (Setup 1)
  multi    for text of mixed languages: like simple, plus the synonyms of the languages in `synonyms`
           (query side only). No stemming, as one stemmer would damage the other languages.
  derived  `<base>_fold`, built from Solr's own type `base` (text_en, text_pt...): the same tokenizer and
           filters, plus asciiFolding right after the stop filter (before the stemmer, so stop words keep
           matching) and, for the query side, the synonyms of `lang` right after the first lowercase filter
           (before the stop filter, so synonyms are written with their accents).

Synonyms are stored in managed resources (one per language, `syn_<lang>`), loaded from SYNONYMS below.
Setups 1 and 2 (M2) list none; p2_synonyms uses the English ones (scripts/synonyms_wiki_ablation.py compares it with
and without them). They are single words: with sow=true (setup 2 and p2_synonyms) eDisMax analyses each word of the query
alone, so a multi-word synonym such as "air conditioning" never matches.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

FOLD = {"name": "asciiFolding"}
# Terms in one list are equivalent to each other. Reviews are searched in English (the other languages are
# translated), so English has the longest list, with the variants that the translations produce (air conditioner,
# subway, elevator); pt is for the Portuguese listing texts and the Wikipedia articles.
SYNONYMS = {
    "en": [["air conditioning", "air conditioner", "ac", "aircon"], ["apartment", "flat"],
           ["quiet", "peaceful", "calm", "silent"], ["dirty", "filthy", "unclean"],
           ["broken", "faulty", "malfunctioning"], ["breakfast", "brunch"], ["noisy", "loud"],
           ["wifi", "internet"], ["metro", "subway"], ["elevator", "lift"],
           # general travel vocabulary (p2_synonyms): words that guests and hosts use for the same thing
           ["monument", "landmark"], ["beach", "seaside"], ["children", "kids"],
           ["easy", "smooth", "effortless"], ["functioning", "working", "operational"]],
    "pt": [["ar condicionado", "ac", "climatização"], ["apartamento", "flat"],
           ["sossegado", "tranquilo", "silencioso", "calmo"], ["sujo", "imundo"],
           ["avariado", "estragado", "partido", "avariada", "estragada"],
           ["pequeno almoço", "pequeno-almoço", "pequeno almoco"], ["barulhento", "ruidoso"]],
}


def _call(url, payload=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"}, method=method)
    for attempt in range(5):  # the connection to Solr in Docker sometimes drops: try again
        try:
            return json.loads(urllib.request.urlopen(req, timeout=600).read())
        except urllib.error.HTTPError:
            raise
        except (ConnectionError, urllib.error.URLError):
            if attempt == 4:
                raise
            time.sleep(30)


def _syn(lang):
    return {"class": "solr.ManagedSynonymGraphFilterFactory", "managed": lang_resource(lang)}


def _filter_names(filters):
    return [f.get("name") for f in filters]


def _simple(spec):
    analyzer = {"tokenizer": {"name": "standard"}, "filters": [{"name": "lowercase"}, FOLD]}
    return analyzer, analyzer


def _multi(spec):
    index = {"tokenizer": {"name": "standard"}, "filters": [{"name": "lowercase"}, FOLD]}
    query = {"tokenizer": {"name": "standard"},
             "filters": [{"name": "lowercase"}] + [_syn(l) for l in spec.get("synonyms", [])] + [FOLD]}
    return index, query


def _derived(spec):
    t = _call(f"{_solr}/schema/fieldtypes/{spec['base']}")["fieldType"]
    src = t.get("indexAnalyzer") or t["analyzer"]
    filters = [f for f in src["filters"] if f.get("name") != "synonymGraph"]  # text_en ships a no-op one
    filters.insert(_filter_names(filters).index("stop") + 1, FOLD)
    query_filters = list(filters)
    if spec.get("synonyms"):
        query_filters.insert(_filter_names(query_filters).index("lowercase") + 1, _syn(spec["synonyms"]))
    return ({"tokenizer": src["tokenizer"], "filters": filters},
            {"tokenizer": src["tokenizer"], "filters": query_filters})


KINDS = {"simple": _simple, "multi": _multi, "derived": _derived}


def _put_type(ftype):
    exists = any(t["name"] == ftype["name"] for t in _call(f"{_solr}/schema/fieldtypes")["fieldTypes"])
    cmd = "replace-field-type" if exists else "add-field-type"
    r = _call(f"{_solr}/schema", {cmd: ftype})
    assert "errors" not in r, r


def field_types(solr, analysis):
    """The text field types of a setup, as Schema API definitions. `derived` types read their base from Solr."""
    global _solr
    _solr = solr
    types = []
    for spec in analysis:
        index, query = KINDS[spec["kind"]](spec)
        types.append({"name": spec["name"], "class": "solr.TextField", "positionIncrementGap": "100",
                      "indexAnalyzer": index, "queryAnalyzer": query})
    return types


def define_analysis(solr, analysis, synonym_langs, types=None):
    """Adds or replaces the text field types (computed with field_types unless given) and loads the synonyms."""
    global _solr
    _solr = solr
    for ftype in types if types is not None else field_types(solr, analysis):
        _put_type(ftype)
    if synonym_langs:
        load_synonyms(solr, synonym_langs)


def load_synonyms(solr, langs):
    """Fills the managed synonym resources, then reloads the core, as Solr only applies them on reload."""
    for lang in langs:
        for terms in SYNONYMS[lang]:
            _call(f"{solr}/schema/analysis/synonyms/{lang_resource(lang)}", terms, method="PUT")
    core = solr.rstrip("/").rsplit("/", 1)[1]
    root = solr.rstrip("/").rsplit("/", 1)[0]
    _call(f"{root}/admin/cores?action=RELOAD&core={urllib.parse.quote(core)}")


def lang_resource(lang):
    return f"syn_{lang}"
