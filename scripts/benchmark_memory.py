"""Measure offline Shoin operations in fresh processes (macOS or Linux)."""

import argparse
import json
import os
import resource
import shutil
import statistics
import subprocess
import sys
import time
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shoin import accel, pipeline  # noqa: E402
from shoin import store as storage  # noqa: E402
from shoin.config import MAX_CHUNKS_PER_NOTEBOOK  # noqa: E402
from shoin.llm import LLMError  # noqa: E402
from shoin.qa import ask  # noqa: E402
from shoin.search import retrieve  # noqa: E402
from shoin.server import _notebook_json  # noqa: E402

QUERY = "When does the evacuation generator start?"
PASSAGE = "The evacuation generator starts automatically after a power failure."
RECORDS = (
    "設備保守の記録。Inspect emergency lighting and record the results. ",
    "Monthly records describe equipment inspection and repair procedures. ",
    "備品を点検し、結果を台帳に記入します。"
    "Check the inventory before dispatch. ",
)
LONG_TEXT = "maintenance.txt"
FLOWS = ("ingest", "reextract", "bm25", "hybrid-python", "hybrid-native", "ask", "notebook")


def digest(result: object) -> str:
    body = json.dumps(result, ensure_ascii=False, sort_keys=True)
    return sha256(body.encode()).hexdigest()[:16]


def vector(seed: int) -> list[float]:
    values = sha256(str(seed).encode()).digest()
    return [(value - 128) / 128 for value in values] * 24


def make_source(path: Path) -> None:
    with path.open("w", encoding="utf-8") as out:
        out.write(PASSAGE + "\n\n")
        for i in range(9500):
            out.write(f"{RECORDS[i % len(RECORDS)] * 12} Record {i}.\n\n")


def setup(root: Path, size: int) -> None:
    path = root / LONG_TEXT
    make_source(path)
    with storage.Store(root / "probe.db") as probe:
        nb = probe.create_notebook("Probe")
        incoming = pipeline.index_source(probe, nb.id, str(path)).n_chunks
    if size <= incoming:
        raise ValueError(f"notebook must fit the {incoming:,}-chunk large source")
    vecs = [vector(i) for i in range(64)]
    with storage.Store(root / "seed.db") as store:
        nb = store.create_notebook("Memory benchmark")
        for start in range(0, size - incoming, 1000):
            source = store.add_source(nb.id, "txt", "Inspection records", "local", f"seed-{start}")
            rows = [
                (PASSAGE if i == 0 else RECORDS[i % len(RECORDS)] * 6) + f" Entry {i}."
                for i in range(start, min(start + 1000, size - incoming))
            ]
            ids = store.add_chunks(source.id, rows)
            with store.conn:
                for i, cid in enumerate(ids, start):
                    store.set_embedding(cid, vecs[i % len(vecs)], commit=False)


class OfflineBackend:
    embedding_model = ""

    def embed_one(self, text: str) -> list[float]:
        raise AssertionError("retrieval-only benchmark attempted to embed")

    def chat(self, messages: list[dict[str, str]], temperature: float = 0.2) -> str:
        raise LLMError("OFFLINE", "benchmark has no chat backend")


def source_signature(store: storage.Store, source: int) -> str:
    fingerprint = sha256()
    for row in store.conn.execute(
        "SELECT id, seq, context, text FROM chunks WHERE source_id=? ORDER BY seq", (source,),
    ):
        fingerprint.update(json.dumps(tuple(row), ensure_ascii=False).encode())
    return fingerprint.hexdigest()[:16]


def worker(root: Path, flow: str, size: int) -> None:
    if flow == "setup":
        setup(root, size)
        return
    if flow == "hybrid-native" and not accel.available():
        print("null")
        return
    with storage.Store(root / "active.db") as store:
        nb = 1
        path = str(root / LONG_TEXT)
        start = time.perf_counter()
        if flow == "ingest":
            indexed = pipeline.index_source(store, nb, path)
        elif flow == "reextract":
            source = next(src for src in store.sources_for_notebook(nb) if src.origin == path)
            indexed = pipeline.refresh_source(store, source.id, reextract=True)
            assert indexed.source.content_rev > source.content_rev
        elif flow == "ask":
            answer = ask(store, OfflineBackend(), nb, QUERY, persist=False)
            assert answer.degraded and answer.hits
        elif flow == "notebook":
            payload = _notebook_json(store, nb)
            encoded = json.dumps(payload, ensure_ascii=False)
        else:
            hits = retrieve(store, nb, QUERY, vector(0) if flow.startswith("hybrid") else None)
            assert hits
        elapsed = time.perf_counter() - start
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_mib = rss / (2**20 if sys.platform == "darwin" else 2**10)
        assert store.counts(nb)["chunks"] == size
        if flow in ("ingest", "reextract"):
            signature = source_signature(store, indexed.source.id)
        elif flow == "ask":
            signature = digest(asdict(answer))
        elif flow == "notebook":
            canonical = json.loads(encoded)
            for entry in canonical["sources"]:
                if entry["origin"] == path:
                    entry["origin"] = LONG_TEXT
            signature = digest(canonical)
        else:
            signature = digest([asdict(hit) for hit in hits])
        print(json.dumps([elapsed, peak_mib, signature]))


def launch(root: Path, size: int, flow: str) -> tuple[float, float, str] | None:
    env = dict(os.environ, SHOIN_ACCEL="1" if flow == "hybrid-native" else "0")
    data = subprocess.check_output(
        [sys.executable, __file__, "--worker", flow, "--root", str(root), "--chunks", str(size)],
        text=True, env=env,
    )
    if flow == "setup":
        return None
    result = json.loads(data)
    return None if result is None else (float(result[0]), float(result[1]), str(result[2]))


def run(root: Path, size: int, repeats: int) -> None:
    launch(root, size, "setup")
    results: dict[str, list[tuple[float, float, str]]] = {flow: [] for flow in FLOWS}
    for _ in range(repeats):
        shutil.copyfile(root / "seed.db", root / "active.db")
        for flow in FLOWS:
            if flow == "reextract":
                with storage.Store(root / "active.db") as store, store.conn:
                    store.conn.execute(
                        "UPDATE chunks SET text='Stale indexed text.' WHERE id=(SELECT MAX(id)"
                        " FROM chunks)"
                    )
            result = launch(root, size, flow)
            if result is not None:
                results[flow].append(result)
    for flow, samples in results.items():
        if not samples:
            print(f"{size:7} {flow:14} unavailable", flush=True)
            continue
        elapsed, rss, signatures = zip(*samples, strict=True)
        assert len(set(signatures)) == 1, (flow, signatures)
        print(
            f"{size:7} {flow:14} {statistics.median(elapsed) * 1000:10.1f} ms "
            f"{statistics.median(rss):8.1f} MiB {signatures[0]}", flush=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunks", type=int, nargs="+", default=[50_000, 200_000])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--root", type=Path, help="parent for temporary benchmark databases")
    parser.add_argument("--worker", choices=("setup", *FLOWS), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform not in ("darwin", "linux"):
        parser.error("peak RSS units are supported on macOS and Linux")
    if args.repeats < 1 or min(args.chunks) < 1:
        parser.error("chunks and repeats must be positive")
    if args.worker:
        if args.root is None:
            parser.error("worker requires a root")
        size = args.chunks[0]
        cap = max(size, MAX_CHUNKS_PER_NOTEBOOK)
        with (
            patch.object(pipeline, "MAX_CHUNKS_PER_NOTEBOOK", cap),
            patch.object(storage, "MAX_CHUNKS_PER_NOTEBOOK", cap),
        ):
            worker(args.root, args.worker, size)
        return
    for size in args.chunks:
        with TemporaryDirectory(dir=args.root) as tmp:
            run(Path(tmp), size, args.repeats)


if __name__ == "__main__":
    main()
