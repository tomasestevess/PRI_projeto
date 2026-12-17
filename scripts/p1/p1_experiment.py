"""Run P1 reranking variants over the setup 2 top-1000 candidates.

Variant ranking uses bounded rank fusion instead of min-max normalisation:

* the setup 2 lexical order gets a reciprocal-rank score (k + 1) / (k + rank) in (0, 1],
  so the weight of the base ranking is stable across queries;
* the elevator amenity and the rule scores are bounded absolute signals (+1/0 and
  [-1, 1]) added with their own weights;
* the cross-encoder only reorders its top `--xenc-depth` candidates and contributes a
  reciprocal-rank score inside that depth; listings below the depth get no
  cross-encoder credit.

The amenity mode can be `boost` (default) or `filter` (hard filter on elevator queries
only). The cross-encoder is optional and requires sentence-transformers.
"""
import argparse
import csv
import json
import re
import statistics
import sys
import time
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.p1.elevator_scoring import combine_polarity, listing_has_elevator  # noqa: E402
from scripts.p1.negation_audit import audit_negative  # noqa: E402
from scripts.solr.solr_query import content_words, run, word_pattern  # noqa: E402

FIELDS = (
    "id,score,description,amenities,has_elevator,elevator_desc_score,"
    "elevator_review_score,elevator_score"
)
XENC_VARIANTS = {"xenc", "all"}
AMENITY_VARIANTS = {"amenity", "all"}
RULE_VARIANTS = {"rules-desc", "rules", "all"}
ELEVATOR_QUERY_RE = re.compile(
    r"\b(?:elevators?|elevador(?:es)?|lifts?|ascensor(?:es)?)\b", re.IGNORECASE
)
DEFAULT_FUSION_K = 60.0
AMENITY_CHARS = 220
DESCRIPTION_CHARS = 700
REVIEW_CHARS = 700
MAX_CHILDREN_REVIEWS = 6


def rank_score(rank: int, fusion_k: float = DEFAULT_FUSION_K) -> float:
    """Bounded reciprocal-rank score in (0, 1]; rank 1 -> 1."""
    return (fusion_k + 1.0) / (fusion_k + float(rank))


def doc_has_elevator(doc: dict) -> bool:
    value = doc.get("has_elevator")
    if value is None:
        return listing_has_elevator(doc.get("amenities"))
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "t", "yes"}
    return bool(value)


def apply_amenity_filter(docs: list[dict], query_text: str) -> list[dict]:
    """Hard-filter non-elevator listings, but only for elevator-related queries."""
    if not ELEVATOR_QUERY_RE.search(query_text):
        return docs
    return [doc for doc in docs if doc_has_elevator(doc)]


def _focused_text(text: str, pattern: re.Pattern | None, budget: int) -> str:
    """Prefer sentences matching the query/elevator, then fill from the beginning."""
    text = (text or "").strip()
    if not text or budget <= 0:
        return ""
    if pattern is None:
        return text[:budget]
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]
    matching = [sentence for sentence in sentences if pattern.search(sentence)]
    remaining = [sentence for sentence in sentences if not pattern.search(sentence)]
    selected: list[str] = []
    used = 0
    for sentence in matching + remaining:
        if used >= budget:
            break
        snippet = sentence[: budget - used]
        if not snippet:
            break
        selected.append(snippet)
        used += len(snippet) + 1
    return " ".join(selected)[:budget]


def listing_text(doc: dict, pattern: re.Pattern | None = None) -> str:
    """Build a bounded cross-encoder input with amenities, description and reviews.

    The previous version put up to 2,500 characters of description first, so reviews
    and amenities were often truncated. Here each field has its own budget and the
    sentences/reviews most likely to mention the elevator or query terms come first.
    """
    amenities = [str(item) for item in (doc.get("amenities") or [])]
    if pattern is not None:
        matching_amenities = [item for item in amenities if pattern.search(item)]
        other_amenities = [item for item in amenities if not pattern.search(item)]
        amenities = matching_amenities + other_amenities
    amenity_text = "; ".join(amenities)[:AMENITY_CHARS]

    description_text = _focused_text(
        str(doc.get("description") or ""), pattern, DESCRIPTION_CHARS
    )

    reviews = (doc.get("top_reviews") or {}).get("docs", []) or []
    if reviews:
        def review_priority(review: dict) -> tuple[bool, str]:
            text = str(review.get("comments_en") or "")
            matching = bool(pattern.search(text)) if pattern else False
            return matching, str(review.get("date") or "")

        ordered_reviews = sorted(reviews, key=review_priority, reverse=True)
    else:
        ordered_reviews = []
    review_parts: list[str] = []
    used = 0
    for review in ordered_reviews[:MAX_CHILDREN_REVIEWS]:
        text = str(review.get("comments_en") or "").strip()
        if not text:
            continue
        date = str(review.get("date") or "")[:10]
        prefix = f"[{date}] " if date else ""
        remaining = REVIEW_CHARS - used - len(prefix)
        if remaining <= 0:
            break
        snippet = text[:remaining]
        review_parts.append(f"{prefix}{snippet}")
        used += len(prefix) + len(snippet) + 2
    review_text = " ".join(review_parts)[:REVIEW_CHARS]

    return "\n".join(
        [
            f"Amenities: {amenity_text}",
            f"Description: {description_text}",
            f"Reviews: {review_text}",
        ]
    )


def _cross_rank(cross_scores: list[float], depth: int) -> dict[int, int]:
    order = sorted(range(depth), key=lambda index: (-cross_scores[index], index))
    return {index: rank for rank, index in enumerate(order, 1)}


def rank_documents(
    docs: list[dict],
    variant: str,
    query_text: str,
    *,
    amenity_weight: float,
    rules_weight: float,
    description_weight: float,
    xenc_weight: float,
    xenc_depth: int,
    cross_scores: list[float] | None = None,
    amenity_mode: str = "boost",
    fusion_k: float = DEFAULT_FUSION_K,
) -> list[dict]:
    if variant == "baseline" or not docs:
        return docs

    is_elevator_query = ELEVATOR_QUERY_RE.search(query_text) is not None
    if variant in AMENITY_VARIANTS and amenity_mode == "filter":
        filtered = apply_amenity_filter(docs, query_text)
        if cross_scores is not None and len(filtered) != len(docs):
            raise ValueError(
                "cross_scores must be computed after applying the amenity filter"
            )
        docs = filtered
    if not docs:
        return docs

    if variant in XENC_VARIANTS:
        if cross_scores is None:
            raise ValueError(f"cross_scores are required for the {variant} variant")
        expected = min(xenc_depth, len(docs))
        if len(cross_scores) < expected:
            raise ValueError(f"expected {expected} cross-encoder scores, got {len(cross_scores)}")

    if variant == "xenc":
        depth = min(xenc_depth, len(docs), len(cross_scores))
        order = sorted(range(depth), key=lambda index: (-cross_scores[index], index))
        return [docs[index] for index in order] + docs[depth:]

    cross_ranks: dict[int, int] = {}
    if variant == "all":
        depth = min(xenc_depth, len(docs), len(cross_scores))
        cross_ranks = _cross_rank(cross_scores, depth)

    final_scores: list[float] = []
    for index, doc in enumerate(docs):
        score = rank_score(index + 1, fusion_k)
        if is_elevator_query and variant in AMENITY_VARIANTS:
            score += amenity_weight * float(doc_has_elevator(doc))
        if is_elevator_query and variant in RULE_VARIANTS:
            description_score = float(doc.get("elevator_desc_score", 0.0) or 0.0)
            if variant == "rules-desc":
                rule_score = description_score
            else:
                review_score = float(doc.get("elevator_review_score", 0.0) or 0.0)
                rule_score = combine_polarity(
                    description_score, review_score, description_weight
                )
            score += rules_weight * rule_score
        if variant == "all" and index in cross_ranks:
            score += xenc_weight * rank_score(cross_ranks[index], fusion_k)
        final_scores.append(score)

    return [
        docs[index]
        for index in sorted(range(len(docs)), key=lambda index: (-final_scores[index], index))
    ]


def attach_children(solr: str, setup: dict, query: dict, docs: list[dict], children: int) -> None:
    """Fetch the best matching reviews/POIs of the given listings only, in one request restricted to their ids,
    and attach them to the docs. The candidate request does not fetch children: asking for 10 children of each
    of 1000 listings took most of the query time, while only the listings the cross-encoder reads (and the
    final top 50, for the audit) need them."""
    ids = [doc["id"] for doc in docs if "top_reviews" not in doc]
    if not ids or children <= 0:
        return
    # Only the ids select the listings (q=*:*), so a listing that does not match the lexical query, such as one
    # found only by the dense setup, still gets its children; the child query is the same either way
    request = {**query, "fields": "id", "limit": len(ids), "filter": ["{!terms f=id}" + ",".join(ids)],
               "params": {**query.get("params", {}), "q": "*:*"}}
    found = {doc["id"]: doc for doc in run(solr, setup, request, children=children)["docs"]}
    for doc in docs:
        for key in ("top_reviews", "top_pois"):
            if key in found.get(doc["id"], {}):
                doc[key] = found[doc["id"]][key]


def load_cross_encoder(model_name: str):
    try:
        package = import_module("sentence_transformers")
    except ImportError as exc:
        raise SystemExit(
            "The xenc/all variants need sentence-transformers. Install it with "
            "`python -m pip install -r scripts/requirements-p1.txt`."
        ) from exc
    return package.CrossEncoder(model_name)


def query_pattern(query_text: str) -> re.Pattern | None:
    pattern = word_pattern(content_words(query_text).split())
    if ELEVATOR_QUERY_RE.search(query_text):
        if pattern is None:
            return ELEVATOR_QUERY_RE
        return re.compile(f"(?:{pattern.pattern})|(?:{ELEVATOR_QUERY_RE.pattern})", re.IGNORECASE)
    return pattern


def score_cross_encoder(model, query_text: str, docs: list[dict], depth: int) -> list[float]:
    candidates = docs[: min(depth, len(docs))]
    pattern = query_pattern(query_text)
    pairs = [(query_text, listing_text(doc, pattern)) for doc in candidates]
    return [float(score) for score in model.predict(pairs, batch_size=16, show_progress_bar=False)]


def write_run(path: Path, qid: str, variant: str, docs: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as output:
        for rank, doc in enumerate(docs, 1):
            output.write(f"{qid} Q0 {doc['id']} {rank} {len(docs) - rank + 1} p1_{variant}\n")


LATENCY_FIELDS = ["variant", "qid", "solr_ms", "rerank_ms", "total_ms"]
SIGNAL_FIELDS = [
    "variant", "qid",
    "top50_audit_negated_description",
    "top50_audit_negated_reviews",
    "top50_audit_negated_either",
    "top50_rule_negated_either",
]


def remove_variant_rows(path: Path, variant: str, fieldnames: list[str]) -> None:
    """Drop previous rows of this variant so reruns are idempotent."""
    if not path.exists() or path.stat().st_size == 0:
        return
    with path.open(encoding="utf-8", newline="") as input_file:
        reader = csv.DictReader(input_file)
        rows = list(reader)
    kept = [row for row in rows if row.get("variant") != variant]
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(kept)


def write_latency(path: Path, row: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=LATENCY_FIELDS)
        if write_header:
            writer.writeheader()
        writer.writerow(row)


def _review_texts(doc: dict) -> list[str]:
    reviews = (doc.get("top_reviews") or {}).get("docs", []) or []
    return [str(review.get("comments_en") or "") for review in reviews]


def top50_signal_counts(docs: list[dict]) -> dict[str, int]:
    """Count negated listings in the top 50 with an independent surface audit."""
    top50 = docs[:50]
    description_flags = [audit_negative(str(doc.get("description") or "")) for doc in top50]
    review_flags = [audit_negative(" ".join(_review_texts(doc))) for doc in top50]
    rule_flags = [
        float(doc.get("elevator_desc_score", 0.0) or 0.0) < 0
        or float(doc.get("elevator_review_score", 0.0) or 0.0) < 0
        for doc in top50
    ]
    return {
        "top50_audit_negated_description": sum(description_flags),
        "top50_audit_negated_reviews": sum(review_flags),
        "top50_audit_negated_either": sum(
            description or reviews
            for description, reviews in zip(description_flags, review_flags)
        ),
        "top50_rule_negated_either": sum(rule_flags),
    }


def write_top50_signals(path: Path, variant: str, qid: str, docs: list[dict]) -> None:
    counts = top50_signal_counts(docs)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=SIGNAL_FIELDS)
        if write_header:
            writer.writeheader()
        writer.writerow({"variant": variant, "qid": qid, **counts})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant",
                        choices=["baseline", "amenity", "rules-desc", "rules", "xenc", "all"],
                        required=True)
    parser.add_argument("--query", help="run one query JSON for development; by default run IN1-IN4")
    parser.add_argument("--queries-dir", default="scripts/queries")
    parser.add_argument("--setup", default="configs/setup2.json")
    parser.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    parser.add_argument("--out", help="TREC run path; defaults to runs/p1-<variant>.run")
    parser.add_argument("--latency-out", default="evaluation/p1_latency.csv")
    parser.add_argument("--amenity-mode", choices=["boost", "filter"], default="boost",
                        help="boost by amenity or hard-filter non-elevator listings (elevator queries only)")
    parser.add_argument("--amenity-weight", type=float, default=0.15)
    parser.add_argument("--rules-weight", type=float, default=0.20)
    parser.add_argument("--description-weight", type=float, default=0.60,
                        help="description share of the combined rules score, from 0 to 1")
    parser.add_argument("--xenc-weight", type=float, default=0.20)
    parser.add_argument("--xenc-depth", type=int, default=100)
    parser.add_argument("--fusion-k", type=float, default=DEFAULT_FUSION_K)
    parser.add_argument("--children", type=int, default=10,
                        help="reviews/POIs requested per listing (for the cross-encoder and audit)")
    parser.add_argument("--model", default="cross-encoder/ms-marco-MiniLM-L-6-v2")
    parser.add_argument("--signals-out", default="evaluation/p1_top50_signals.csv")
    args = parser.parse_args()

    if args.xenc_depth < 1:
        parser.error("--xenc-depth must be positive")
    if args.children < 0:
        parser.error("--children must be non-negative")
    if args.fusion_k <= 0:
        parser.error("--fusion-k must be positive")
    if not 0 <= args.description_weight <= 1:
        parser.error("--description-weight must be between 0 and 1")
    if min(args.amenity_weight, args.rules_weight, args.xenc_weight) < 0:
        parser.error("reranking weights must be non-negative")
    setup = json.loads(Path(args.setup).read_text(encoding="utf-8"))
    queries = [Path(args.query)] if args.query else sorted(Path(args.queries_dir).glob("in*.setup2.json"))
    if not queries:
        parser.error(f"no setup 2 query files found in {args.queries_dir}")
    model = load_cross_encoder(args.model) if args.variant in XENC_VARIANTS else None
    if model is not None:
        content_words("warm up")  # import sklearn before per-query latency measurement
    output = Path(args.out) if args.out else Path("runs") / f"p1-{args.variant}.run"
    output.unlink(missing_ok=True)
    remove_variant_rows(Path(args.latency_out), args.variant, LATENCY_FIELDS)
    remove_variant_rows(Path(args.signals_out), args.variant, SIGNAL_FIELDS)

    total_latencies: list[float] = []
    for query_path in queries:
        query = json.loads(query_path.read_text(encoding="utf-8"))
        query["fields"] = FIELDS
        query["limit"] = max(int(query.get("limit", 1000)), 1000)
        query_text = query["query"]
        started = time.perf_counter()
        solr_started = time.perf_counter()
        response = run(args.solr.rstrip("/"), setup, query)
        solr_ms = (time.perf_counter() - solr_started) * 1000
        docs = response["docs"]

        required_fields = {
            "has_elevator", "elevator_desc_score", "elevator_review_score", "elevator_score",
        }
        if docs:
            missing = required_fields - docs[0].keys()
            if missing:
                names = ", ".join(sorted(missing))
                raise SystemExit(
                    f"P1 fields are absent from Solr results ({names}); reindex setup 2 with "
                    "`python scripts/solr/solr_index.py --setup configs/setup2.json --reset`."
                )

        rerank_started = time.perf_counter()
        if args.variant in AMENITY_VARIANTS and args.amenity_mode == "filter":
            docs = apply_amenity_filter(docs, query_text)
        cross_scores = None
        if model is not None:
            attach_children(args.solr.rstrip("/"), setup, query, docs[: args.xenc_depth], args.children)
            cross_scores = score_cross_encoder(model, query_text, docs, args.xenc_depth)
        ranked = rank_documents(
            docs,
            args.variant,
            query_text,
            amenity_weight=args.amenity_weight,
            rules_weight=args.rules_weight,
            description_weight=args.description_weight,
            xenc_weight=args.xenc_weight,
            xenc_depth=args.xenc_depth,
            cross_scores=cross_scores,
            amenity_mode=args.amenity_mode,
            fusion_k=args.fusion_k,
        )
        rerank_ms = (time.perf_counter() - rerank_started) * 1000
        total_ms = (time.perf_counter() - started) * 1000
        total_latencies.append(total_ms)
        attach_children(args.solr.rstrip("/"), setup, query, ranked[:50], args.children)  # audit, not timed
        qid = query_path.name.split(".", 1)[0].upper()
        write_run(output, qid, args.variant, ranked)
        write_top50_signals(Path(args.signals_out), args.variant, qid, ranked)
        write_latency(Path(args.latency_out), {
            "variant": args.variant,
            "qid": qid,
            "solr_ms": round(solr_ms, 2),
            "rerank_ms": round(rerank_ms, 2),
            "total_ms": round(total_ms, 2),
        })
        print(f"{qid}: {len(ranked)} results; Solr {solr_ms:.1f} ms, rerank {rerank_ms:.1f} ms")
    print(f"Median total query latency ({args.variant}): {statistics.median(total_latencies):.1f} ms")


if __name__ == "__main__":
    main()
