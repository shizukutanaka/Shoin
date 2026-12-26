"""Exercise a local Shoin server and sample its live resources (macOS/Linux)."""

import argparse
import gc
import http.client
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import closing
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


def seed(root: Path, chunks: int) -> tuple[Path, int]:
    db = root / "soak.db"
    path = root / "manual.txt"
    path.write_text("The evacuation generator starts automatically.", encoding="utf-8")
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
    return db, src.id


def request(
    port: int, method: str, path: str, status: int, body: bytes | None = None,
    headers: dict[str, str] | None = None, *, disconnect: bool = False,
) -> Any:
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
        conn.request(method, path, body, headers or {})
        with conn.getresponse() as response:
            if response.status != status:
                raise RuntimeError((method, path, response.status, response.read()[:300]))
            if disconnect:
                assert response.readline() == b"event: meta\n"
                return None
            data = response.read()
            if response.headers.get_content_type() == "text/event-stream":
                assert b"event: done" in data and b'"degraded": true' in data
                return None
            return json.loads(data)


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


def soak(root: Path, chunks: int, requests: int, seconds: float, every: int) -> None:
    db, source = seed(root, chunks)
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
    parser.add_argument("--requests", type=int, default=2400)
    parser.add_argument("--seconds", type=float, default=240)
    parser.add_argument("--sample-every", type=int, default=300)
    parser.add_argument("--root", type=Path)
    args = parser.parse_args()
    if sys.platform not in ("darwin", "linux"):
        parser.error("requires macOS or Linux")
    if not (2 <= args.chunks and args.chunks + args.requests // 12 <= MAX_CHUNKS_PER_NOTEBOOK):
        parser.error("leave room under the notebook cap for uploads")
    if min(args.requests, args.seconds, args.sample_every) <= 0:
        parser.error("requests, seconds and sample interval must be positive")
    with TemporaryDirectory(dir=args.root) as directory:
        soak(Path(directory), args.chunks, args.requests, args.seconds, args.sample_every)


if __name__ == "__main__":
    main()
