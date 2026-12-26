"""Benchmark the real local ingest and notebook re-extraction pipeline."""

import argparse
import cProfile
import csv
import hashlib
import json
import statistics
import sys
import time
import tracemalloc
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict
from functools import partial, wraps
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ParamSpec, TypeVar
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shoin import pipeline  # noqa: E402
from shoin.qa import build_context  # noqa: E402
from shoin.search import retrieve  # noqa: E402
from shoin.store import Store  # noqa: E402

P = ParamSpec("P")
T = TypeVar("T")
STAGES = ("extract", "chunk", "insert/FTS", "embed")
LINE = "設備保守の記録。Inspect emergency lighting and record the results. "
QUERIES = ("textanchor", "markdownanchor", "csvanchor", "pdfanchor")


class FakeEmbedder:
    embedding_model = "benchmark-fake-768"

    def chat(self, messages: list[dict[str, str]], temperature: float = 0.2) -> str:
        raise AssertionError("ingest should not call chat")

    def embed_one(self, text: str) -> list[float]:
        seed = hashlib.sha256(text.encode()).digest()
        return [value / 128 - 1 for value in seed] * 24


def fixtures(root: Path, rows: int, pages: int) -> list[Path]:
    txt, md, table, pdf = (root / f"records.{ext}" for ext in ("txt", "md", "csv", "pdf"))
    with txt.open("w", encoding="utf-8") as flat, md.open("w", encoding="utf-8") as headed:
        flat.write("textanchor identifies the evacuation assembly point.\n\n")
        headed.write("# Response manual\n\nmarkdownanchor identifies the drill supervisor.\n\n")
        for i in range(rows):
            body = f"{LINE * 3} Record {i}.\n\n"
            flat.write(body)
            if i % 40 == 0:
                headed.write(f"## 設備記録 {i}\n\n")
            headed.write(body)
    with table.open("w", encoding="utf-8", newline="") as stream:
        csv_writer = csv.writer(stream)
        csv_writer.writerow(("Record", "Description", "Status"))
        csv_writer.writerow((0, "csvanchor identifies the backup power supply.", "verified"))
        for i in range(rows):
            csv_writer.writerow((i + 1, LINE * 3, "reviewed"))

    writer = PdfWriter()
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    fonts = DictionaryObject({NameObject("/F1"): font})
    for i in range(pages):
        page = writer.add_blank_page(612, 792)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
        lines = [
            f"Inspection report {i + 1}: verify ventilation and evacuation equipment item {j}."
            for j in range(28)
        ]
        if i == pages // 2:
            lines[12] = "pdfanchor identifies the illustrated emergency route."
        content = DecodedStreamObject()
        content.set_data(
            ("BT /F1 10 Tf 14 TL 40 750 Td "
             + " T* ".join(f"({line}) Tj" for line in lines) + " ET").encode("ascii")
        )
        page[NameObject("/Contents")] = content
    writer.write(pdf)
    return [txt, md, table, pdf]


class Measurement:
    def __init__(self, memory: bool) -> None:
        self.memory = memory
        self.times = dict.fromkeys(STAGES, 0.0)
        self.peaks = dict.fromkeys(STAGES, 0)

    def wrap(self, stage: str, fn: Callable[P, T]) -> Callable[P, T]:
        @wraps(fn)
        def run(*args: P.args, **kwargs: P.kwargs) -> T:
            if self.memory:
                live, _ = tracemalloc.get_traced_memory()
                tracemalloc.reset_peak()
                result = fn(*args, **kwargs)
                _, peak = tracemalloc.get_traced_memory()
                self.peaks[stage] = max(self.peaks[stage], peak - live)
                return result
            start = time.perf_counter()
            result = fn(*args, **kwargs)
            self.times[stage] += time.perf_counter() - start
            return result

        return run

    def run(self, fn: Callable[[], T]) -> tuple[T, float]:
        with ExitStack() as stack:
            for target, name, stage in (
                (pipeline, "extract_file", "extract"),
                (pipeline, "_source_chunks", "chunk"),
                (Store, "add_chunks", "insert/FTS"),
                (Store, "replace_chunks_for_source", "insert/FTS"),
                (pipeline, "_embed_chunks", "embed"),
            ):
                stack.enter_context(patch.object(target, name, self.wrap(stage, getattr(target, name))))
            if self.memory:
                tracemalloc.start()
            try:
                start = time.perf_counter()
                result = fn()
                return result, time.perf_counter() - start
            finally:
                if self.memory:
                    tracemalloc.stop()


def fingerprint(store: Store, notebook: int) -> str:
    digest = hashlib.sha256()
    for src in store.sources_for_notebook(notebook):
        for row in store.conn.execute(
            "SELECT id, seq, context, text, hex(embedding) FROM chunks "
            "WHERE source_id=? ORDER BY seq", (src.id,),
        ):
            digest.update(json.dumps(tuple(row), ensure_ascii=False).encode())
    for query in QUERIES:
        hits = retrieve(store, notebook, query)
        context = build_context(store, hits, query=query)
        digest.update(json.dumps(asdict(context), sort_keys=True, ensure_ascii=False).encode())
    return digest.hexdigest()[:16]


def trial(
    root: Path, paths: list[Path], memory: bool, profile: bool,
) -> dict[str, tuple[Measurement, float, str]]:
    out: dict[str, tuple[Measurement, float, str]] = {}
    embedder = FakeEmbedder()
    store = Store(root / "notebook.db")
    try:
        nb = store.create_notebook("Offline ingest")
        for path in paths:
            meter = Measurement(memory)
            res, wall = meter.run(partial(pipeline.index_source, store, nb.id, str(path), embedder))
            assert res.n_chunks == res.n_embedded and not res.pages_failed
            out[path.suffix] = (meter, wall, str(res.n_chunks))
        for label, status in (("refresh unchanged", "unchanged"), ("refresh edited", "refreshed")):
            if status == "refreshed":
                for src in store.sources_for_notebook(nb.id):
                    cid = store.chunks_for_source(src.id)[0].id
                    store.update_chunk_text(cid, "Stale indexed text.")
            meter = Measurement(memory)
            results, wall = meter.run(
                lambda: pipeline.refresh_all_sources(store, nb.id, embedder, reextract=True),
            )
            assert len(results) == len(paths) and all(r["status"] == status for r in results)
            if status == "refreshed":
                assert all(r["n_chunks"] == r["n_embedded"] for r in results)
            out[label] = (meter, wall, fingerprint(store, nb.id))
        # Move the CSV source to the rowid tail before timing a second repair
        # of just that source, where the replacement can reuse its old IDs.
        latest = store.sources_for_notebook(nb.id)[2]
        for timed in (False, True):
            cid = store.chunks_for_source(latest.id)[0].id
            store.update_chunk_text(cid, "Stale indexed text.")
            refresh = partial(pipeline.refresh_source, store, latest.id, embedder, reextract=True)
            if timed:
                meter = Measurement(memory)
                res, wall = meter.run(refresh)
                assert res.n_chunks == res.n_embedded
                out["refresh latest CSV"] = (meter, wall, fingerprint(store, nb.id))
            else:
                refresh()
        if profile:
            profiler = cProfile.Profile()
            profiler.runcall(pipeline.refresh_all_sources, store, nb.id, embedder, reextract=True)
            profiler.print_stats(sort="cumulative")
    finally:
        store.close()
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=12000, help="records per text fixture")
    parser.add_argument("--pages", type=int, default=360)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()
    if min(args.rows, args.pages, args.repeats) < 1:
        parser.error("rows, pages and repeats must be positive")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        paths = fixtures(root, args.rows, args.pages)
        print("Source bytes:", *(f"{p.suffix}={p.stat().st_size}" for p in paths), flush=True)
        trials = []
        for i in range(args.repeats + 1):
            with TemporaryDirectory(dir=root) as db:
                trials.append(trial(Path(db), paths, i == args.repeats, args.profile and i == 0))
        memory = trials.pop()
        print("Case                 Wall ms   Stage ms / incremental peak MiB", flush=True)
        for label, (meter, _, signature) in memory.items():
            assert all(run[label][2] == signature for run in trials)
            wall = statistics.median(run[label][1] for run in trials)
            stages = "  ".join(
                f"{s} {statistics.median(run[label][0].times[s] for run in trials) * 1000:.1f}"
                f" / {meter.peaks[s] / 2**20:.2f}" for s in STAGES
            )
            print(f"{label:19} {wall * 1000:8.1f}  {stages}  {signature}", flush=True)


if __name__ == "__main__":
    main()
