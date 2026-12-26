"""Measure offline lexical retrieval on deterministic bilingual notebooks."""

import argparse
import cProfile
import hashlib
import json
import statistics
import sys
import time
import tracemalloc
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shoin.search import retrieve  # noqa: E402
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


def run(chunks: int, repeats: int, profile: bool) -> None:
    with TemporaryDirectory() as tmp, Store(str(Path(tmp) / "benchmark.db")) as store:
        nb = store.create_notebook("Benchmark")
        bodies = [
            f"{BACKGROUND[i % len(BACKGROUND)] * 8} 記録 {i}."
            for i in range(chunks - len(CASES))
        ]
        for i in range(0, len(bodies), 500):
            source = store.add_source(nb.id, "txt", "Records", "local", f"records-{i}")
            store.add_chunks(source.id, bodies[i:i + 500])
        expected = {}
        for name, _, passage in CASES:
            source = store.add_source(nb.id, "txt", "Evidence", "local", name)
            expected[name] = store.add_chunks(source.id, [passage])[0]
        del bodies

        for name, query, _ in CASES:
            hits = retrieve(store, nb.id, query)
            payload = json.dumps(
                [(h.chunk_id, h.source_id, h.seq, h.context, h.text, h.score) for h in hits],
                ensure_ascii=False,
            )
            fingerprint = hashlib.sha256(payload.encode()).hexdigest()[:16]
            durations = []
            for _ in range(repeats):
                start = time.perf_counter()
                retrieve(store, nb.id, query)
                durations.append(time.perf_counter() - start)
            tracemalloc.start()
            retrieve(store, nb.id, query)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            recall = int(any(h.chunk_id == expected[name] for h in hits))
            print(
                f"{chunks:6} {name:10} {statistics.median(durations) * 1000:9.2f} ms"
                f"  {peak / 1024:8.1f} KiB  recall@8={recall}  {fingerprint}",
                flush=True,
            )
            if profile and name == CASES[0][0]:
                profiler = cProfile.Profile()
                profiler.runcall(retrieve, store, nb.id, query)
                profiler.print_stats(sort="cumulative")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunks", type=int, nargs="+", default=[5000, 20000])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()
    if any(not len(CASES) <= n <= 50000 for n in args.chunks) or args.repeats < 1:
        parser.error("require 3–50,000 chunks and at least one repetition")
    for chunks in args.chunks:
        run(chunks, args.repeats, args.profile)


if __name__ == "__main__":
    main()
