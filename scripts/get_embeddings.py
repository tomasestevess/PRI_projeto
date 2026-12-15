"""Dense vectors of the listings, as in tutorial 7 (07-semantic-search/get_embeddings.py), expanded.

As in the tutorial: sentence-transformers, one vector of 384 dimensions per listing from some of its text fields
joined by spaces (here the name, the amenities and the description, instead of the course title, objectives and
learning outcomes). The model is loaded once, the listings are encoded in batches, and the vectors go to a file (ids
and float32 matrix) that solr_index.py adds to the listings. The vectors are normalised, so cosine and dot product
give the same ranking.

Each entry of the setup's "embeddings" list is one vector field of the core:
  field           name of the vector field in Solr ("vector")
  param           request parameter that carries the vector of the query to the knn query ("query_vector")
  model           sentence-transformers model
  query_prefix    text put before the query, and passage_prefix before each listing: the e5 models were trained
  passage_prefix  with "query: " and "passage: " and lose quality without them; all-MiniLM-L6-v2 has none
  fields          fields of the listing, in order; the text past the model's limit is cut without warning, so the
                  amenities (short, and where "Elevator" is) go before the long description
  file            where the vectors are written

The dense setup uses intfloat/multilingual-e5-small (multilingual, 512 word pieces) in `vector`, and all-MiniLM-L6-v2 (the
model of tutorial 7, English only, 256 word pieces) in `vector_minilm`, for the ablation of the model. The script
prints how many texts each model cuts. The vectors are saved in parts of 2000 listings as they finish, so
running it again after an interruption resumes from the last part.

query_vector() gives the vector of a query in the format of the knn query parser ("[0.1,0.2,...]"); solr_query.py
uses it for every vector parameter that the query of a setup refers to.

Usage: python scripts/get_embeddings.py [--setup configs/dense.json] [--field vector] [--batch 64] [--limit N]
Without --field, writes the file of every entry of the setup's "embeddings" list.
"""
import argparse
import json
import re
import time
from functools import cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "data" / "processed" / "documents.jsonl"
PART = 2000  # listings per saved part


@cache
def model(name):
    from sentence_transformers import SentenceTransformer  # slow import, only when a vector is needed
    return SentenceTransformer(name, device="cpu")


def listing_text(doc, fields):
    """The fields of a listing joined by spaces; a list (amenities) is joined by commas, and HTML tags removed."""
    parts = []
    for field in fields:
        value = doc.get(field) or ""
        if isinstance(value, list):
            value = ", ".join(value)
        parts.append(re.sub(r"<[^>]+>", " ", value))
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def query_vector(text, spec):
    vector = model(spec["model"]).encode(spec.get("query_prefix", "") + text, normalize_embeddings=True)
    return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


def encode(spec, docs, batch):
    encoder = model(spec["model"])
    texts = [spec.get("passage_prefix", "") + listing_text(d, spec["fields"]) for d in docs]
    longest = encoder.max_seq_length
    cut = sum(len(encoder.tokenizer(t, add_special_tokens=True)["input_ids"]) > longest for t in texts)
    print(f"{spec['field']} ({spec['model']}): {len(texts)} listings; {cut} texts longer than {longest} word pieces "
          f"are cut", flush=True)
    start, out = time.time(), ROOT / spec["file"]
    # Encoded in parts saved as they finish, so an interrupted run resumes from the last part instead of from zero
    parts = out.parent / f"{out.stem}_parts"
    parts.mkdir(exist_ok=True)
    chunks = []
    for n, first in enumerate(range(0, len(texts), PART)):
        part = parts / f"{n:03d}_{len(texts)}.npy"
        if not part.exists():
            vectors = encoder.encode(texts[first:first + PART], batch_size=batch, normalize_embeddings=True,
                                     convert_to_numpy=True).astype(np.float32)
            np.save(part.with_suffix(".tmp.npy"), vectors)
            part.with_suffix(".tmp.npy").replace(part)
            print(f"  {min(first + PART, len(texts))}/{len(texts)} ({time.time() - start:.0f} s)", flush=True)
        chunks.append(np.load(part))
    vectors = np.concatenate(chunks)
    np.savez(out, ids=np.array([d["id"] for d in docs]), vectors=vectors)
    for part in parts.glob("*.npy"):
        part.unlink()
    parts.rmdir()
    print(f"wrote {out.relative_to(ROOT)}: {vectors.shape[0]} vectors of {vectors.shape[1]} dimensions "
          f"in {time.time() - start:.0f} s", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--setup", default="configs/dense.json")
    ap.add_argument("--field", nargs="+", help="only these vector fields")
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--limit", type=int, help="only the first N listings, to try the script")
    args = ap.parse_args()
    specs = json.loads((ROOT / args.setup).read_text(encoding="utf-8"))["embeddings"]
    specs = [s for s in specs if not args.field or s["field"] in args.field]
    if not specs:
        raise SystemExit(f"no vector field {args.field} in {args.setup}")

    docs = []
    with open(DOCS, encoding="utf-8") as f:
        for line in f:
            doc = json.loads(line)
            docs.append({k: doc.get(k) for k in ["id", *{f for s in specs for f in s["fields"]}]})
            if args.limit and len(docs) == args.limit:
                break
    for spec in specs:
        encode(spec, docs, args.batch)


if __name__ == "__main__":
    main()
