"""Dense vectors of the listings for setup 3, as in tutorial 7 (07-semantic-search/get_embeddings.py).

As in the tutorial: sentence-transformers with all-MiniLM-L6-v2 (384 dimensions), one vector per document from some
of its text fields joined by spaces (here the name, the description and the amenities, instead of the course title,
objectives and learning outcomes). Two changes: the model is loaded once and the listings are encoded in batches,
and the vectors go to a file (ids and float32 matrix) that solr_index.py adds to the listings, instead of a new copy
of the documents. The vectors are normalised, so cosine and dot product give the same ranking.

The model reads at most 256 word pieces (max_seq_length); the rest of a long text is cut, so the amenities, which
come last, are the first to be lost. The script prints how many texts are cut.

query_vector() gives the vector of a query in the format of the knn query parser ("[0.1,0.2,...]"); solr_query.py
uses it for the setups with an "embedding" block.

Usage: python scripts/get_embeddings.py [--setup configs/setup3.json] [--batch 64] [--limit N]
Writes the file named in the setup's "embedding" block (data/processed/listing_vectors.npz).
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


def query_vector(text, name):
    vector = model(name).encode(text, normalize_embeddings=True)
    return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--setup", default="configs/setup3.json")
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--limit", type=int, help="only the first N listings, to try the script")
    args = ap.parse_args()
    spec = json.loads((ROOT / args.setup).read_text(encoding="utf-8"))["embedding"]

    ids, texts = [], []
    with open(DOCS, encoding="utf-8") as f:
        for line in f:
            doc = json.loads(line)
            ids.append(doc["id"])
            texts.append(listing_text(doc, spec["fields"]))
            if args.limit and len(ids) == args.limit:
                break

    encoder = model(spec["model"])
    longest = encoder.max_seq_length
    cut = sum(len(encoder.tokenizer(t, add_special_tokens=True)["input_ids"]) > longest for t in texts)
    print(f"{len(texts)} listings; {cut} texts longer than {longest} word pieces are cut", flush=True)

    start = time.time()
    vectors = encoder.encode(texts, batch_size=args.batch, normalize_embeddings=True, show_progress_bar=True,
                             convert_to_numpy=True).astype(np.float32)
    out = ROOT / spec["file"]
    np.savez(out, ids=np.array(ids), vectors=vectors)
    print(f"wrote {out.relative_to(ROOT)}: {vectors.shape[0]} vectors of {vectors.shape[1]} dimensions "
          f"in {time.time() - start:.0f} s")


if __name__ == "__main__":
    main()
