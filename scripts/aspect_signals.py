"""Computes, for each listing, how well its reviews speak of each aspect of configs/aspects.json.

Only the reviews that setup 2 indexes are read: those in English and the translated ones. For each aspect:
  praise, complaint = reviews that praise it and reviews that complain about it (a review can do both)
  smoothed          = (count + m * mean) / (reviews + m), so a listing with few reviews stays close to the mean
  signal            = percentile of smoothed praise - smoothed complaint among the listings with reviews, from 0 to
                      1, so every aspect has the same scale; 0 for a listing without reviews
`mean` is the mean share of the listings with at least `prior_min_reviews` reviews, and m comes from how much their
shares vary beyond what chance explains (beta-binomial prior, method of moments). Neither uses the judgements.

Usage: python scripts/aspect_signals.py [--sample N] [--every K]
Writes data/processed/aspects.csv (one row per listing) and evaluation/aspects_prior.csv (mean and m of each count).
--sample N also writes N random reviews of each count to evaluation/aspects_sample.csv, with an empty `correct`
column, to measure by hand the precision of the words. --every K reads one review in K and writes only the sample,
to try the words quickly.
"""
import argparse
import csv
import json
import math
import random
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from translate_reviews import load_translations

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "processed"


class Rule:
    """The words of an aspect (praise or complaint) and the expressions to ignore."""

    def __init__(self, spec, requires=None):
        self.requires = re.compile(requires, re.I) if requires else None
        self.match = re.compile(spec["match"], re.I)
        self.exclude = re.compile("|".join(spec["exclude"]), re.I) if spec["exclude"] else None

    def find(self, text):
        if self.requires and not self.requires.search(text):
            return None
        match = self.match.search(text)
        if match and self.exclude:
            # Blanked with the same length, so the positions stay valid in the original text
            match = self.match.search(self.exclude.sub(lambda m: "." * len(m[0]), text))
        return match


def english_reviews():
    translations = load_translations()
    csv.field_size_limit(2**31 - 1)
    with open(DATA / "reviews_clean.csv", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            text = row["comments"] if row["lang"] == "en" else translations.get(f"review_{row['id']}")
            if text:
                yield int(row["listing_id"]), row["id"], text


def prior(mentions, reviews):
    share = mentions / reviews
    mean = share.mean()
    by_chance = (mean * (1 - mean) / reviews).mean()
    between = share.var(ddof=0) - by_chance
    if between <= 0:  # no more variation than by chance: the count does not separate the listings
        return mean, math.inf
    return mean, mean * (1 - mean) / between - 1


def smooth(mentions, reviews, mean, m):
    return (mentions + m * mean) / (reviews + m) if math.isfinite(m) else mentions * 0 + mean


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="configs/aspects.json")
    ap.add_argument("--sample", type=int, default=0, metavar="N")
    ap.add_argument("--every", type=int, default=1, metavar="K")
    args = ap.parse_args()
    config = json.loads((ROOT / args.config).read_text(encoding="utf-8"))
    rules = {f"{name}_{side}": Rule(spec[side], spec.get("requires")) for name, spec in config["aspects"].items()
             for side in ("praise", "complaint") if spec[side]}

    ids = pd.read_csv(DATA / "listings_clean.csv", usecols=["id"])["id"]
    counts = {i: [0] * (1 + len(rules)) for i in ids}
    rng, seen, samples = random.Random(53), dict.fromkeys(rules, 0), {name: [] for name in rules}
    for n, (listing, review, text) in enumerate(english_reviews()):
        if n % args.every:
            continue
        row = counts[listing]
        row[0] += 1
        for k, (name, rule) in enumerate(rules.items(), 1):
            match = rule.find(text)
            if not match:
                continue
            row[k] += 1
            seen[name] += 1
            # Reservoir sampling
            j = len(samples[name]) if len(samples[name]) < args.sample else rng.randrange(seen[name])
            if j < args.sample:
                item = {"rule": name, "review_id": review, "match": match[0], "text": text, "correct": ""}
                samples[name][j:j + 1] = [item]
    if args.sample:
        pd.DataFrame([s for name in rules for s in samples[name]]).to_csv(
            ROOT / "evaluation" / "aspects_sample.csv", index=False)
    if args.every > 1:
        print({name: f"{c} ({c / sum(r[0] for r in counts.values()):.1%})" for name, c in seen.items()})
        return

    df = pd.DataFrame.from_dict(counts, orient="index", columns=["reviews", *rules]).rename_axis("id")
    enough = df[df["reviews"] >= config["prior_min_reviews"]]
    priors, smoothed = [], {}
    for name in rules:
        mean, m = prior(enough[name], enough["reviews"])
        smoothed[name] = smooth(df[name], df["reviews"], mean, m)
        priors.append({"count": name, "reviews": df[name].sum(), "share": df[name].sum() / df["reviews"].sum(),
                       "mean": mean, "m": m, "listings_with_none": (df[name] == 0).sum()})
    for name, spec in config["aspects"].items():
        net = smoothed[f"{name}_praise"] - smoothed.get(f"{name}_complaint", 0)
        net = net.where(df["reviews"] > 0)  # without reviews there is no evidence, so no boost
        df[f"{name}_net"] = net
        df[spec["field"]] = ((net.rank() - 1) / (net.count() - 1)).fillna(0)
    df.round(6).to_csv(DATA / "aspects.csv")
    pd.DataFrame(priors).round(4).to_csv(ROOT / "evaluation" / "aspects_prior.csv", index=False)
    print(f"{df['reviews'].sum()} reviews, {len(df)} listings, {(df['reviews'] == 0).sum()} without reviews, "
          f"{len(enough)} used for the prior")
    print(pd.DataFrame(priors).round(4).to_string(index=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
