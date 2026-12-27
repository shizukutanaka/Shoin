"""Measure passage-level lexical retrieval on the checked-in offline corpus."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import asdict
from math import log2
from pathlib import Path
from statistics import mean

from benchmark_ask import OfflineEmbeddings

from shoin.pipeline import index_source
from shoin.search import retrieve
from shoin.store import Store

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "retrieval-fixtures"
K = 8


def evaluate(fixtures: Path, *, fingerprints: bool = False, dimensions: int = 0) -> None:
    cases = json.loads((fixtures / "cases.json").read_text(encoding="utf-8"))
    scores: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    digest = hashlib.sha256()
    embedder = OfflineEmbeddings(dimensions) if dimensions else None
    with Store() as store:
        notebook = store.create_notebook("Offline retrieval evidence").id
        sources = {}
        for path in sorted(fixtures.iterdir()):
            if path.suffix in {".md", ".csv"}:
                sources[path.stem] = index_source(store, notebook, str(path), embedder).source.id
        for category, question, evidence in cases:
            expected = set()
            for name, excerpt in evidence:
                matching = [
                    chunk.id for chunk in store.chunks_for_source(sources[name])
                    if excerpt in chunk.text
                ]
                if len(matching) != 1:
                    raise ValueError(f"{name}: expected one chunk containing {excerpt!r}")
                expected.add(matching[0])
            vec = embedder.embed_one(question) if embedder else None
            hits = retrieve(store, notebook, question, vec, k=K)
            if fingerprints:
                digest.update(json.dumps(
                    [question, [asdict(hit) for hit in hits]], ensure_ascii=False, sort_keys=True,
                ).encode())
            ranks = [rank for rank, hit in enumerate(hits, 1) if hit.chunk_id in expected]
            recall = len(ranks) / len(expected)
            rr = 1 / ranks[0] if ranks else 0.0
            dcg = sum(1 / log2(rank + 1) for rank in ranks)
            ideal = sum(1 / log2(rank + 1) for rank in range(1, min(len(expected), K) + 1))
            scores[category].append((recall, rr, dcg / ideal))
            print(f"{category:14} ranks={ranks!s:9} {question}")
    overall = [score for group in scores.values() for score in group]
    for label, group in [*scores.items(), ("overall", overall)]:
        recalls, rrs, ndcgs = zip(*group, strict=True)
        complete = mean(recall == 1 for recall in recalls)
        print(
            f"{label:14} n={len(group):2} all-evidence@{K}={complete:.4f} "
            f"per-part@{K}={mean(recalls):.4f} MRR@{K}={mean(rrs):.4f} "
            f"nDCG@{K}={mean(ndcgs):.4f}"
        )
    if fingerprints:
        print(f"ranked-result SHA256: {digest.hexdigest()}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sets = {"dev": FIXTURES, "heldout": FIXTURES / "heldout",
            "crosslingual": FIXTURES / "crosslingual", "compound": FIXTURES / "compound",
            "transfer": FIXTURES / "transfer"}
    parser.add_argument("--set", choices=(*sets, "all"), default="dev")
    parser.add_argument("--fingerprints", action="store_true", help="hash ordered hits and scores")
    parser.add_argument("--dimensions", type=int, default=0, help="enable fake offline embeddings")
    args = parser.parse_args()
    if args.dimensions < 0:
        parser.error("dimensions must be non-negative")
    for label, fixtures in sets.items():
        if args.set in (label, "all"):
            print(f"=== {label} ===")
            evaluate(fixtures, fingerprints=args.fingerprints, dimensions=args.dimensions)


if __name__ == "__main__":
    main()
