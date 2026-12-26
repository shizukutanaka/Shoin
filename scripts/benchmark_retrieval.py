"""Measure offline lexical, vector, and hybrid retrieval on bilingual notebooks."""

import argparse
import cProfile
import hashlib
import json
import random
import statistics
import sys
import time
import tracemalloc
from collections.abc import Callable
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shoin.search import Hit, retrieve, vector_search  # noqa: E402
from shoin.store import Store  # noqa: E402

CASES = (
    ("予算年度", "令和6年の予算", "令和6年の予算は236万円です。"),
    ("短い日本語", "免疫", "免疫検査の確定結果は陰性です。"),
    ("English", "evacuation generator", "The evacuation generator starts automatically."),
)
BACKGROUND = (
    "年度別の予算は資料を参照。令和5年に設備点検を実施した。",
    "設備の保守記録と月別の稼働時間。作業の予定は別紙を参照する。",
    "The quarterly maintenance log records equipment inspections and repairs.",
    "Check inventory and coordination procedures before dispatching supplies.",
)
COMPOUND = (
    "When does the evacuation generator start? What is the quarterly maintenance policy?",
    "The quarterly maintenance policy requires a signed inspection report.",
)


def measure(
    search: Callable[[], list[Hit]], expected: set[int], label: str, repeats: int, profile: bool,
) -> None:
    hits = search()
    payload = json.dumps(
        [(h.chunk_id, h.source_id, h.seq, h.context, h.text, h.score, h.vec, h.detail)
         for h in hits],
        ensure_ascii=False,
        sort_keys=True,
    )
    fingerprint = hashlib.sha256(payload.encode()).hexdigest()[:16]
    durations = []
    for _ in range(repeats):
        start = time.perf_counter()
        search()
        durations.append(time.perf_counter() - start)
    tracemalloc.start()
    search()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    recall = int(expected <= {h.chunk_id for h in hits})
    print(
        f"{label} {statistics.median(durations) * 1000:9.2f} ms"
        f"  {peak / 1024:8.1f} KiB  recall@8={recall}  {fingerprint}",
        flush=True,
    )
    if profile:
        profiler = cProfile.Profile()
        profiler.runcall(search)
        profiler.print_stats(sort="cumulative")


def run(chunks: int, repeats: int, profile: bool, embeddings: bool) -> None:
    with TemporaryDirectory() as tmp, Store(str(Path(tmp) / "benchmark.db")) as store:
        nb = store.create_notebook("Benchmark")
        rng = random.Random(233)
        queries = {
            name: [rng.random() - 0.5 for _ in range(768)] for name, _, _ in CASES
        } if embeddings else {}
        bodies = [
            f"{BACKGROUND[i % len(BACKGROUND)] * 8} 記録 {i}."
            for i in range(chunks - len(CASES) - 1)
        ]
        for i in range(0, len(bodies), 500):
            source = store.add_source(nb.id, "txt", "Records", "local", f"records-{i}")
            ids = store.add_chunks(source.id, bodies[i:i + 500])
            if embeddings:
                with store.conn:
                    for cid in ids:
                        vec = [rng.random() - 0.5 for _ in range(768)]
                        store.set_embedding(cid, vec, commit=False)
        expected = {}
        for name, _, passage in CASES:
            source = store.add_source(nb.id, "txt", "Evidence", "local", name)
            expected[name] = store.add_chunks(source.id, [passage])[0]
            if embeddings:
                store.set_embedding(expected[name], queries[name])
        del bodies
        source = store.add_source(nb.id, "txt", "Policy", "local", "policy")
        policy = store.add_chunks(source.id, [COMPOUND[1]])[0]

        for name, query, _ in CASES:
            want_profile = profile and name == CASES[0][0]
            if embeddings:
                query_vec = queries[name]
                measure(
                    partial(vector_search, store, nb.id, query_vec, 8),
                    {expected[name]}, f"{chunks:6} {name:10} vector", repeats, want_profile,
                )
                measure(
                    partial(retrieve, store, nb.id, query, query_vec),
                    {expected[name]}, f"{chunks:6} {name:10} hybrid", repeats, want_profile,
                )
            else:
                measure(
                    partial(retrieve, store, nb.id, query),
                    {expected[name]}, f"{chunks:6} {name:10}", repeats, want_profile,
                )
        if not embeddings:
            measure(
                partial(retrieve, store, nb.id, COMPOUND[0]),
                {expected["English"], policy}, f"{chunks:6} compound  ", repeats, False,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunks", type=int, nargs="+", default=[5000, 20000])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--embeddings", action="store_true")
    args = parser.parse_args()
    if any(not len(CASES) <= n <= 50000 for n in args.chunks) or args.repeats < 1:
        parser.error("require 3–50,000 chunks and at least one repetition")
    for chunks in args.chunks:
        run(chunks, args.repeats, args.profile, args.embeddings)


if __name__ == "__main__":
    main()
