"""Translates the Wikipedia articles from Portuguese to English, with the same models and code as the reviews
(scripts/translate_reviews.py: CTranslate2 and the Argos Translate pt->en model, on the CPU).

98% of the articles are in Portuguese and the queries are in English, so the words of a query rarely match an
article. The English Wikipedia is not used instead because more than half of the articles have no English version.
The translations are indexed in `wikipedia_text_en` (p2_synonyms), next to the Portuguese `wikipedia_text`.

Each paragraph is translated sentence by sentence; the section titles ("== História ==") lose their "=" first.
Articles already in English are copied as they are. Writes data/processed/wikipedia_en.jsonl, one
{"url", "qid", "title", "text"} per article; the POIs link to their article by `wikipedia_url`. If it is interrupted,
run it again and it resumes. It takes about half an hour.

Usage: python scripts/translate_wikipedia.py [--limit N]
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.data.translate_reviews import load_cpp_runtime, model_dir, translate  # noqa: E402

ARTICLES = Path("data/processed/wikipedia_clean.jsonl")
OUT = Path("data/processed/wikipedia_en.jsonl")
HEADING = re.compile(r"^=+\s*(.*?)\s*=+$")


def load_done():
    done = set()
    if OUT.exists():
        with open(OUT, encoding="utf-8") as f:
            for line in f:
                try:
                    done.add(json.loads(line)["url"])
                except json.JSONDecodeError:  # cut short by an interruption
                    continue
    return done


def load_translations():
    """url -> English text of the article, as translated so far."""
    texts = {}
    if OUT.exists():
        with open(OUT, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                texts[row["url"]] = row["text"]
    return texts


def paragraphs(text):
    """The non-empty paragraphs of an article, with the section titles as plain text."""
    out = []
    for p in text.split("\n"):
        p = HEADING.sub(r"\1", p.strip())
        if p:
            out.append(p)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help="articles to translate, for a quick test")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--beam", type=int, default=1)
    args = ap.parse_args()

    with open(ARTICLES, encoding="utf-8") as f:
        articles = [json.loads(line) for line in f if line.strip()]
    done = load_done()
    pending = [a for a in articles if a.get("url") and a["url"] not in done]
    if args.limit:
        pending = pending[:args.limit]
    print(f"{len(articles)} articles, {len(done)} already translated, {len(pending)} to go", flush=True)
    if not pending:
        return

    load_cpp_runtime()
    import ctranslate2
    import sentencepiece
    path = model_dir("pt")
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(path / "sentencepiece.model"))
    translator = ctranslate2.Translator(str(path / "model"), device="cpu", compute_type="int8",
                                        inter_threads=args.workers, intra_threads=args.threads)
    start = time.time()
    with open(OUT, "a", encoding="utf-8") as out:
        out.write("\n")  # after an interrupted line, if there is one
        for i, a in enumerate(pending, 1):
            paras = paragraphs(a.get("text") or "")
            english = paras if a["lang"] == "en" else translate(translator, tokenizer, paras, args.beam)
            row = {"url": a["url"], "qid": a["qid"], "title": a["title"], "text": "\n".join(english)}
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            if i % 10 == 0 or i == len(pending):
                rate = i / (time.time() - start)
                print(f"{i}/{len(pending)} articles ({rate * 60:.0f}/min, "
                      f"{(len(pending) - i) / rate / 60:.0f} min left)", flush=True)


if __name__ == "__main__":
    main()
