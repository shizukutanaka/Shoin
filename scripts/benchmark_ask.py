"""Profile offline ask requests and citation checks on a synthetic 50k notebook."""

import argparse
import hashlib
import http.client
import json
import random
import sqlite3
import threading
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict
from functools import wraps
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any
from unittest.mock import patch

from shoin import citation, qa, search, server
from shoin.config import EMBED_MODEL_SETTING_KEY
from shoin.pipeline import _NoEmbed, index_source
from shoin.store import Store

DOCS = Path(__file__).resolve().parents[1] / "docs"
BACKGROUND = (
    "設備を点検し、台帳に記録します。令和5年に避難経路を確認した。",
    "The quarterly maintenance log records equipment inspections and repairs.",
    "Inspect the backup equipment. The evacuation route is marked on the map.",
    "予算年度ごとの明細と免疫検査の手順は別紙を参照してください。",
)
LOCAL = threading.local()


class OfflineEmbeddings(_NoEmbed):
    def __init__(self, dimensions: int):
        self.dimensions = dimensions
        self.embedding_model = f"offline-benchmark-{dimensions}"

    def embed_one(self, text: str) -> list[float]:
        rng = random.Random(text)
        return [2 * rng.random() - 1 for _ in range(self.dimensions)]


def track(stage: str, func: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(func)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        times = getattr(LOCAL, "times", None)
        if times is None:
            return func(*args, **kwargs)
        parent = getattr(LOCAL, "child_time", 0.0)
        LOCAL.child_time = 0.0
        start = perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            elapsed = perf_counter() - start
            times[stage] += elapsed - LOCAL.child_time
            LOCAL.child_time = parent + elapsed

    return wrapped


class Connection(sqlite3.Connection):
    def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
        execute = super().execute
        if "bm25(chunks_fts," in sql:
            execute = track("fts", execute)
        return execute(sql, parameters)


class TimedLock:
    def __init__(self, lock: Any, stage: str):
        self.lock = lock
        self.acquire = track(stage, lock.__enter__)

    def __enter__(self) -> None:
        self.acquire()

    def __exit__(self, *exc: object) -> None:
        self.lock.__exit__(*exc)


def seed(
    db: Path, chunks: int, query_set: str = "mixed", dimensions: int = 0, notebooks: int = 1,
) -> list[tuple[int, str, int]]:
    fixtures = DOCS / "retrieval-fixtures"
    mix = [(".", 0), ("crosslingual", 0), ("crosslingual", 8), ("compound", 0),
           ("heldout", 8)]
    questions = [
        json.loads((fixtures / path / "cases.json").read_text(encoding="utf-8"))[i][1]
        for path, i in mix
    ] + ["免疫", "equipment"]
    if query_set == "frequent":
        questions = ["免疫", "避難"]
    elif query_set == "wide":
        questions = questions[3:5]
    requests = []
    with Store(db) as store:
        for _ in range(notebooks):
            nb = store.create_notebook("Offline ask benchmark")
            count = 0
            for folder in sorted({fixtures / path for path, _ in mix}):
                for path in sorted(folder.iterdir()):
                    if path.suffix in {".md", ".csv"}:
                        count += index_source(store, nb.id, str(path)).n_chunks
            if count > chunks:
                raise ValueError(f"benchmark needs at least {count} chunks for the fixture sources")
            for start in range(count, chunks, 500):
                source = store.add_source(nb.id, "txt", "Inspection records", "local", str(start))
                store.add_chunks(source.id, [
                    f"{BACKGROUND[i % len(BACKGROUND)]} Record {i}."
                    for i in range(start, min(start + 500, chunks))
                ])
            requests.append([(nb.id, q, store.add_saved_question(nb.id, q)) for q in questions])
        if dimensions:
            embedder = OfflineEmbeddings(dimensions)
            store.set_setting(EMBED_MODEL_SETTING_KEY, embedder.embedding_model)
            with store.conn:
                for cid, body in store.conn.execute("SELECT id, text FROM chunks"):
                    store.set_embedding(cid, embedder.embed_one(body), commit=False)
    return [item for group in zip(*requests, strict=True) for item in group]


def run(
    db: Path, questions: list[tuple[int, str, int]], clients: int, repeats: int, dimensions: int = 0,
) -> None:
    connect = sqlite3.connect
    samples: dict[str, list[float]] = defaultdict(list)

    def request(i: int) -> dict[str, float]:
        notebook, question, saved = questions[i // 2 % len(questions)]
        sse = i % 2 == 0
        path = f"/api/notebooks/{notebook}"
        path += "/ask" if sse else f"/saved-questions/{saved}/run"
        start = perf_counter()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        try:
            conn.request("POST", path, json.dumps({"question": question}) if sse else None,
                         {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                data = response.read()
                assert response.status == 200, (response.status, data[:500])
                assert not sse or b"event: done" in data
        finally:
            conn.close()
        elapsed = perf_counter() - start
        return {"http_sse" if sse else "http_json": elapsed, "http_all": elapsed}

    handler = server._Handler
    dispatch = track("dispatch_other", handler._dispatch)

    def profiled_dispatch(self: Any, *args: Any, **kwargs: Any) -> Any:
        LOCAL.times = defaultdict(float)
        LOCAL.child_time = 0.0
        try:
            return dispatch(self, *args, **kwargs)
        finally:
            with result_lock:
                stage_results.append(dict(LOCAL.times))
            LOCAL.times = None

    result_lock = threading.Lock()
    stage_results: list[dict[str, float]] = []
    hooks = (
        (search, "fts_query", "expansion"), (search, "_fallback_needles", "expansion"),
        (search, "_search_terms", "expansion"), (search, "_search_variants", "expansion"),
        (search, "_prf_terms", "expansion"),
        (search, "_like_pool_rows", "fallback_other"),
        (search, "_needle_score", "fallback_other"),
        (search, "vector_search", "vector_other"),
        (search, "_rank_vector_rows", "vector_rank"),
        (search, "_hydrate_vector_hits", "vector_hydrate"),
        (search, "_like_pool_accel", "fallback_native"),
        (search, "_sql_pool_rows", "fallback_sql"),
        (search, "_batched_pool_rows", "fallback_batch"),
        (search, "rrf_fuse", "fusion"),
        (search, "_apply_source_weights", "fusion"), (search, "rerank", "rerank"),
        (search, "_facet_coverage", "final_selection"), (search, "mmr", "final_selection"),
        (qa, "expand_query", "expansion"), (server, "expand_query", "expansion"),
        (qa, "_query_vector", "query_embedding"), (server, "_query_vector", "query_embedding"),
        (qa, "prepare_retrieval", "expansion"), (server, "prepare_retrieval", "expansion"),
        (qa, "build_context", "context"), (server, "build_context", "context"),
        (qa, "degraded_context", "context"), (server, "degraded_context", "context"),
        (qa, "make_report", "citation_degraded"), (server, "make_report", "citation_degraded"),
        (Store, "__init__", "store_open"), (Store, "add_message", "message_write"),
        (Store, "record_saved_question_run", "saved_run_write"),
        (handler, "_json", "serialization"), (handler, "_sse", "serialization"),
    )
    with ExitStack() as stack:
        for module, name, stage in hooks:
            stack.enter_context(patch.object(module, name, track(stage, getattr(module, name))))
        stack.enter_context(patch.object(handler, "_dispatch", profiled_dispatch))
        stack.enter_context(patch.object(sqlite3, "connect",
                                        lambda *a, **kw: connect(*a, **kw, factory=Connection)))
        llm = OfflineEmbeddings(dimensions) if dimensions else _NoEmbed()
        httpd = stack.enter_context(server.make_server(db=str(db), llm=llm))
        handler_cls: Any = httpd.RequestHandlerClass
        stack.enter_context(patch.object(
            handler_cls, "generation_lock",
            TimedLock(handler_cls.generation_lock, "generation_wait"),
        ))
        hybrid_lock = getattr(qa, "_HYBRID_RETRIEVAL", None)
        if hybrid_lock is not None:
            stack.enter_context(patch.object(
                qa, "_HYBRID_RETRIEVAL", TimedLock(hybrid_lock, "hybrid_wait"),
            ))
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            for i in range(len(questions) * 2):
                request(i)
            with result_lock:
                stage_results.clear()
            with ThreadPoolExecutor(max_workers=clients) as pool:
                for result in pool.map(request, range(len(questions) * repeats * 2)):
                    for stage, elapsed in result.items():
                        samples[stage].append(elapsed)
        finally:
            httpd.shutdown()
            thread.join()

    stages = {stage for result in stage_results for stage in result}
    for stage in stages:
        samples[stage] = [result.get(stage, 0.0) for result in stage_results]
    for name, parts in (
        ("vector", ("vector_other", "vector_rank", "vector_hydrate")),
        ("fallback", ("fallback_other", "fallback_native", "fallback_sql", "fallback_batch")),
    ):
        samples[name] = [sum(result.get(part, 0.0) for part in parts) for result in stage_results]
    for name in ("vector", "final_selection"):
        samples.setdefault(name, [0.0] * len(stage_results))

    fixture = DOCS / "citation-fixtures"
    cases = json.loads((fixture / "cases.json").read_text(encoding="utf-8"))
    report_cases = [
        (answer, names, [(fixture / f"{name}.txt").read_text(encoding="utf-8") for name in names])
        for _, names, answer, *_ in cases if names
    ]

    def verify(case: tuple[str, list[str], list[str]]) -> float:
        answer, names, bodies = case
        start = perf_counter()
        citation.make_report(answer, names, source_bodies=bodies)
        return perf_counter() - start

    with ThreadPoolExecutor(max_workers=clients) as pool:
        samples["citation_answer"] = list(pool.map(verify, report_cases * repeats))
    for stage, values in sorted(samples.items()):
        print(f"{stage:20} {len(values):4} {median(values) * 1000:9.2f}"
              f" {quantiles(values, n=20)[-1] * 1000:9.2f}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunks", type=int, default=50_000, help="chunks per notebook")
    parser.add_argument("--clients", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=4)
    parser.add_argument("--notebooks", type=int, default=1)
    parser.add_argument("--dimensions", type=int, default=0, help="enable fake offline embeddings")
    parser.add_argument("--query-set", choices=("mixed", "frequent", "wide"), default="mixed")
    parser.add_argument("--fingerprints", action="store_true", help="hash serial, history-free asks")
    args = parser.parse_args()
    if min(args.chunks, args.clients, args.repeats, args.notebooks) < 1:
        parser.error("chunks, clients, repeats and notebooks must be positive")
    if args.dimensions < 0:
        parser.error("dimensions must be non-negative")
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / "ask.db"
        questions = seed(db, args.chunks, args.query_set, args.dimensions, args.notebooks)
        if args.fingerprints:
            digest = hashlib.sha256()
            retrieval = hashlib.sha256()
            llm = OfflineEmbeddings(args.dimensions) if args.dimensions else _NoEmbed()
            with Store(db) as store:
                for notebook, question, _ in questions:
                    answer = qa.ask(store, llm, notebook, question, persist=False, use_history=False)
                    digest.update(json.dumps(
                        asdict(answer), ensure_ascii=False, sort_keys=True,
                    ).encode())
                    if args.dimensions:
                        vec = llm.embed_one(question)
                        hits = (search.vector_search(store, notebook, vec, 24),
                                search.retrieve(store, notebook, question, vec))
                        retrieval.update(json.dumps(
                            [[asdict(hit) for hit in ranked] for ranked in hits],
                            ensure_ascii=False, sort_keys=True,
                        ).encode())
            print(f"ask {args.query_set} SHA256: {digest.hexdigest()}")
            if args.dimensions:
                print(f"vector and hybrid {args.query_set} SHA256: {retrieval.hexdigest()}")
        else:
            run(db, questions, args.clients, args.repeats, args.dimensions)


if __name__ == "__main__":
    main()
