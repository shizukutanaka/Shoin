"""Exercise a local Shoin server and sample its live resources (macOS/Linux)."""

import argparse
import gc
import http.client
import json
import math
import os
import resource
import sqlite3
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shoin import server  # noqa: E402
from shoin.config import MAX_CHUNKS_PER_NOTEBOOK  # noqa: E402
from shoin.pipeline import _NoEmbed, index_source, refresh_source  # noqa: E402
from shoin.store import Store  # noqa: E402

QUERY = "evacuation generator"
API = "/api/notebooks"
LARGE_SEARCH = "generator"
LARGE_WRITERS = 4


def large_document(chunks: int, revision: int) -> bytes:
    return "".join(
        f"# Section {i}\n\nEquipment inspection record {i}. Revision {revision}.\n\n"
        for i in range(chunks)
    ).encode()


class Connections:
    def __init__(self) -> None:
        self.live = 0
        self.peak = 0
        self.lock = threading.Lock()
        self.connect = sqlite3.connect

    def open(self, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        owner = self

        class Tracked(sqlite3.Connection):
            def close(self) -> None:
                super().close()
                with owner.lock:
                    owner.live -= 1

        conn = self.connect(*args, **kwargs, factory=Tracked)
        with self.lock:
            self.live += 1
            self.peak = max(self.peak, self.live)
        return conn


def seed(root: Path, chunks: int, large_chunks: int = 0) -> tuple[Path, int, list[int]]:
    db = root / "soak.db"
    path = root / "manual.txt"
    path.write_text("The evacuation generator starts automatically.", encoding="utf-8")
    replacements = []
    with Store(db) as store:
        nb = store.create_notebook("Offline soak")
        for start in range(0, chunks - 1, 500):
            src = store.add_source(nb.id, "txt", "設備記録", "local", str(start))
            store.add_chunks(src.id, [
                f"設備を点検し、台帳に記録します。Inspect the equipment. Record {i}."
                for i in range(start, min(start + 500, chunks - 1))
            ])
        src = index_source(store, nb.id, str(path)).source
        store.add_saved_question(nb.id, QUERY)
        if large_chunks:
            large = root / "records.md"
            for i in range(LARGE_WRITERS):
                large.write_bytes(large_document(large_chunks, -i - 1))
                indexed = index_source(store, nb.id, str(large))
                assert indexed.n_chunks == large_chunks
                replacements.append(indexed.source.id)
    return db, src.id, replacements


def request(
    port: int, method: str, path: str, status: int, body: bytes | None = None,
    headers: dict[str, str] | None = None, *, disconnect: bool = False,
) -> Any:
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=30)) as conn:
        conn.request(method, path, body, headers or {})
        with conn.getresponse() as response:
            if response.status != status:
                raise UnexpectedStatus(response.status, response.read()[:500])
            if disconnect:
                assert response.readline() == b"event: meta\n"
                return None
            data = response.read()
            if response.headers.get_content_type() == "text/event-stream":
                assert b"event: done" in data and b'"degraded": true' in data
                return None
            return json.loads(data)


class UnexpectedStatus(RuntimeError):
    def __init__(self, status: int, body: bytes) -> None:
        super().__init__(status, body)
        self.status = status
        self.body = body.lower()


class ServerErrors:
    def __init__(self) -> None:
        self.sqlite_busy = 0
        self.stderr = sys.stderr
        self.lock = threading.Lock()

    def write(self, message: str) -> int:
        with self.lock:
            if any(f"OperationalError: {reason}" in message for reason in (
                "database is locked", "database table is locked", "database schema is locked",
                "database is busy",
            )):
                self.sqlite_busy += 1
            return self.stderr.write(message)

    def flush(self) -> None:
        self.stderr.flush()


def concurrent_load(
    port: int, source: int, requests: int, seconds: float, clients: int, large_chunks: int,
    replacements: list[int],
) -> None:
    nb = f"{API}/1"
    payload = json.dumps({"question": LARGE_SEARCH if large_chunks else QUERY}).encode()
    content = {"Content-Type": "application/json"}
    lock = threading.Lock()
    stop = threading.Event()
    ready = threading.Barrier(clients)
    peak_threads = threading.active_count()
    elapsed: dict[str, list[float]] = defaultdict(list)
    errors: Counter[tuple[str, str]] = Counter()
    writers_done = threading.Event()
    writers_left = len(replacements)

    def observe_threads() -> None:
        nonlocal peak_threads
        while not stop.wait(0.005):
            peak_threads = max(peak_threads, threading.active_count())

    def measure(kind: str, operation: Callable[[], Any]) -> Any:
        start = time.monotonic()
        try:
            return operation()
        except (UnexpectedStatus, OSError, http.client.HTTPException, ValueError,
                AssertionError, TypeError, KeyError) as exc:
            with lock:
                if isinstance(exc, UnexpectedStatus):
                    errors[kind, f"http_{exc.status}"] += 1
                else:
                    errors[kind, type(exc).__name__] += 1
            return None
        finally:
            with lock:
                elapsed[kind].append((time.monotonic() - start) * 1000)

    def search() -> None:
        assert request(port, "POST", f"{nb}/search", 200, payload, content)["hits"]

    def ask() -> None:
        answer = request(port, "POST", f"{nb}/saved-questions/1/run", 200)
        assert answer["degraded"] and "[S1]" in answer["answer"]

    def upload(path: str, status: int, text: str) -> None:
        body = large_document(large_chunks, int(text)) if large_chunks else text.encode()
        name = "records.md" if large_chunks else "entry.txt"
        result = request(port, "POST", path, status, body, {"X-Filename": name})
        assert result["n_chunks"] == (large_chunks or 1)

    def notes() -> None:
        note = measure("note_add", lambda: request(
            port, "POST", f"{nb}/notes", 201, b'{"title":"Inspection"}', content,
        ))
        if note is not None:
            measure("note_delete", partial(request, port, "DELETE", f"/api/notes/{note['id']}", 200))

    def large_worker(client: int) -> None:
        nonlocal writers_left
        if client >= len(replacements):
            while not writers_done.is_set() and time.monotonic() < deadline:
                if client % 2:
                    measure("search", search)
                else:
                    notes()
                writers_done.wait(0.02)
            return
        try:
            for i in range(client, requests, clients):
                if time.monotonic() >= deadline:
                    break
                if i == client:
                    measure("upload", partial(upload, f"{nb}/upload", 201, str(i)))
                else:
                    measure("reextract", partial(
                        upload, f"/api/sources/{replacements[client]}/replace", 200, str(i),
                    ))
        finally:
            with lock:
                writers_left -= 1
                if writers_left == 0:
                    writers_done.set()

    def worker(client: int) -> None:
        ready.wait()
        if large_chunks:
            large_worker(client)
            return
        for i in range(client, requests, clients):
            if time.monotonic() >= deadline:
                break
            # Offset each client's cycle so a multiple of the cycle length
            # doesn't permanently assign a worker to one endpoint.
            slot = (i // clients + client) % 10
            if slot < 2:
                measure("notebook", lambda: request(port, "GET", nb, 200))
            elif slot < 4:
                measure("search", search)
            elif slot == 4:
                measure("ask", ask)
            elif slot == 5:
                measure("sse", lambda: request(port, "POST", f"{nb}/ask", 200, payload, content))
            elif slot == 6:
                measure("upload", partial(upload, f"{nb}/upload", 201, f"Entry {i}."))
            elif slot == 7:
                measure("reextract", partial(
                    upload,
                    f"/api/sources/{source}/replace", 200,
                    f"The evacuation generator starts automatically. Revision {i}.",
                ))
            else:
                notes()

    observer = threading.Thread(target=observe_threads)
    observer.start()
    started = time.monotonic()
    deadline = started + seconds
    server_errors = ServerErrors()
    try:
        with redirect_stderr(cast(Any, server_errors)), ThreadPoolExecutor(max_workers=clients) as pool:
            list(pool.map(worker, range(clients)))
    finally:
        stop.set()
        observer.join()
    endpoints = {}
    for kind, times in sorted(elapsed.items()):
        times.sort()
        endpoints[kind] = {
            "requests": len(times),
            "ms": [round(times[math.ceil(len(times) * q) - 1], 2) for q in (.50, .95, .99)],
            "errors": {label: count for (endpoint, label), count in errors.items()
                       if endpoint == kind},
        }
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    attempts = sum(map(len, elapsed.values()))
    failures = sum(errors.values())
    print(json.dumps({
        "clients": clients, "seconds": round(time.monotonic() - started, 2),
        "large_source_chunks": large_chunks,
        "requests": attempts, "errors": failures, "error_rate": failures / attempts if attempts else 0,
        "http_5xx": sum(n for (_, label), n in errors.items() if label.startswith("http_5")),
        "sqlite_busy": server_errors.sqlite_busy,
        "peak_rss_mib": round(peak / (1024**2 if sys.platform == "darwin" else 1024), 2),
        "peak_threads": peak_threads, "endpoints": endpoints,
    }), flush=True)


def sample(
    completed: int, counts: Counter[str], connections: Connections, cache: int,
) -> None:
    gc.collect()
    rss = int(subprocess.check_output(
        ["ps", "-o", "rss=", "-p", str(os.getpid())], text=True,
    ))
    fd_dir = "/proc/self/fd" if sys.platform == "linux" else "/dev/fd"
    print(json.dumps({
        "completed": completed, "rss_mib": round(rss / 1024, 2),
        "fds": len(os.listdir(fd_dir)), "threads": threading.active_count(),
        "sqlite": connections.live, "sqlite_peak": connections.peak,
        "question_cache": cache, "mix": counts,
    }), flush=True)


def soak(
    root: Path, chunks: int, requests: int, seconds: float, every: int, clients: int,
    large_chunks: int = 0,
) -> None:
    db, source, replacements = seed(root, chunks, large_chunks)
    connections = Connections()
    counts: Counter[str] = Counter()
    with (
        patch("shoin.store.sqlite3.connect", connections.open),
        server.make_server(db=str(db), llm=_NoEmbed()) as httpd,
    ):
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        port = httpd.server_address[1]
        handler = cast(type[server._Handler], httpd.RequestHandlerClass)
        deadline = time.monotonic() + seconds
        payload = json.dumps({"question": QUERY}).encode()
        content = {"Content-Type": "application/json"}
        nb = f"{API}/1"
        completed = 0
        cache_notebook = 0
        try:
            if clients > 1:
                concurrent_load(port, source, requests, seconds, clients, large_chunks, replacements)
                return
            sample(0, counts, connections, len(handler.questions_cache))
            while completed < requests and time.monotonic() < deadline:
                slot = completed % 12
                if slot < 4:
                    request(port, "GET", nb, 200)
                    kind = "notebook"
                elif slot == 4:
                    assert request(port, "POST", f"{nb}/search", 200, payload, content)["hits"]
                    kind = "search"
                elif slot == 5:
                    answer = request(port, "POST", f"{nb}/saved-questions/1/run", 200)
                    assert answer["degraded"] and "[S1]" in answer["answer"]
                    kind = "ask"
                elif slot in (6, 7):
                    request(port, "POST", f"{nb}/ask", 200, payload, content, disconnect=slot == 7)
                    kind = "disconnect" if slot == 7 else "sse"
                elif slot == 8:
                    request(port, "POST", f"{nb}/search", 400, b"{}", content)
                    kind = "error"
                elif slot == 9:
                    upload = f"Inspection entry {completed}.".encode()
                    request(port, "POST", f"{nb}/upload", 201, upload, {"X-Filename": "entry.txt"})
                    kind = "upload"
                elif slot == 10:
                    with Store(db) as store:
                        refresh_source(store, source, reextract=True)
                    request(port, "POST", f"/api/sources/{source}/refresh", 200)
                    kind = "reextract+refresh"
                else:
                    with Store(db) as store:
                        scratch = store.create_notebook(f"Scratch {cache_notebook}")
                        src = store.add_source(scratch.id, "txt", "Scratch", "local", "scratch")
                        store.add_chunks(src.id, [f"Offline inspection notes {cache_notebook}."])
                    cache_notebook += 1
                    request(port, "GET", f"{API}/{scratch.id}/questions", 200)
                    kind = "suggestions"
                completed += 1
                counts[kind] += 1
                if completed % every == 0:
                    sample(completed, counts, connections, len(handler.questions_cache))
            if completed % every:
                sample(completed, counts, connections, len(handler.questions_cache))
        finally:
            httpd.shutdown()
            thread.join()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunks", type=int, default=49_000)
    parser.add_argument("--requests", type=int, default=2400, help="workload iterations (not HTTP attempts)")
    parser.add_argument("--seconds", type=float, default=240)
    parser.add_argument("--sample-every", type=int, default=300)
    parser.add_argument("--clients", type=int, default=1, help="concurrent clients; 1 uses the serial soak")
    parser.add_argument("--large-source-chunks", type=int, default=0,
                        help="chunks per large upload/re-extraction; requires at least 6 clients")
    parser.add_argument("--root", type=Path)
    args = parser.parse_args()
    if sys.platform not in ("darwin", "linux"):
        parser.error("requires macOS or Linux")
    if min(args.requests, args.seconds, args.sample_every, args.clients) <= 0:
        parser.error("requests, seconds, sample interval and clients must be positive")
    if args.large_source_chunks < 0 or (args.large_source_chunks and (
        args.clients < LARGE_WRITERS + 2 or args.requests < args.clients + LARGE_WRITERS
    )):
        parser.error("large-source mode requires at least 6 clients and 4 replacement iterations")
    if args.large_source_chunks:
        uploads = 2 * LARGE_WRITERS * args.large_source_chunks
    elif args.clients == 1:
        uploads = args.requests // 12
    else:
        uploads = args.clients * math.ceil(args.requests / (10 * args.clients))
    if not (2 <= args.chunks and args.chunks + uploads <= MAX_CHUNKS_PER_NOTEBOOK):
        parser.error("leave room under the notebook cap for uploads and replacement fixtures")
    with TemporaryDirectory(dir=args.root) as directory:
        soak(Path(directory), args.chunks, args.requests, args.seconds,
             args.sample_every, args.clients, args.large_source_chunks)


if __name__ == "__main__":
    main()
