"""Shoin configuration: constants and environment-derived settings."""

from __future__ import annotations

import ipaddress
import json
import os
import urllib.parse
from pathlib import Path

VERSION = "0.2.750"
API_VERSION = "1"  # X-Shoin-API response header; bump only on breaking changes


DEFAULT_PORT = 7440
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # REQ-002: 10MB upload limit
MAX_QUESTION_LEN = 2000  # chars; a longer FTS5 OR-expression becomes pathologically slow
MAX_NAME_LEN = 200       # chars; notebook names and note titles
MAX_TITLE_LEN = 500      # chars; source titles silently truncated (external content)
# v0.2.713: per-row bound on free-text bodies (note/message/studio output
# bodies, citation_report JSON, edited chunk text). NB_*_LIMIT caps bound
# the COUNT of rows embedded in GET /api/notebooks/{id} but nothing bound
# the BYTES each row carries — the request-side 10MB cap let one ~10MB
# body persist verbatim, and 500 such rows made every detail fetch build
# a multi-GB JSON body (write once, amplified on every read). 100k chars
# is far beyond legitimate content (LLM outputs are bounded by
# MAX_TOKENS≈16KB; notes are memos) while keeping the worst-case embed
# at ~50MB instead of ~5GB.
MAX_BODY_LEN = 100_000   # chars; note/message/studio/chunk-edit bodies
CHUNK_TOKENS = 512  # REQ-003: target tokens per chunk
CHUNK_OVERLAP = 64  # REQ-003: overlap tokens between chunks
TOP_K = 8  # default retrieval depth
SEARCH_K_MAX = 50  # /search k cap — hits carry full chunk text; unbounded k dumps the corpus
URL_TIMEOUT_SEC = 15
URL_MAX_REDIRECTS = 3
# Bound on any single blocking socket op on an accepted connection. Without it a
# client that opens a socket and sends nothing (or a partial body) holds its
# request thread forever — unbounded local connection leaks exhaust threads.
REQUEST_SOCKET_SEC = 120
# v0.2.691: bound on in-flight HTTP connections. ThreadingHTTPServer spawns
# one handler thread per accepted connection with no ceiling — the socket
# timeout caps each connection's LIFETIME but nothing caps the COUNT, so a
# local process holding thousands of connections exhausts threads/memory
# long before any timeout frees them. 64 slots turn excess connections into
# kernel-backlog queueing (a bounded wait) instead of unbounded threads;
# every slot's hold is still capped by REQUEST_SOCKET_SEC, so the pool
# cannot deadlock — a stalled slot always frees within the timeout.
MAX_IN_FLIGHT_REQUESTS = 64
MAX_CHUNKS_PER_NOTEBOOK = 50_000  # spec.md STRIDE DoS control; generous headroom
# v0.2.681: bound on a JSON document the CLI slurps into memory at once —
# the `shoin import` file/stdin and (v0.2.691) the `shoin eval` cases file.
# Both used to be read in full uncapped, so a hostile or accidental giant
# document OOM-killed the process mid-parse. 1 GiB leaves headroom over
# the largest legit export (~50k chunks × text + base64 embedding ≈ a few
# hundred MB) while bounding the resident set a hostile document can force.
MAX_IMPORT_BYTES = 1 << 30
NB_MESSAGES_LIMIT = 500  # messages embedded in GET /api/notebooks/{id} (UI history view)
NB_NOTES_LIMIT = 500  # notes embedded in GET /api/notebooks/{id} (UI notes pane)
# v0.2.694: sources embed in GET /api/notebooks/{id} had no cap — the only
# list left unbounded on the detail payload, so every detail fetch grew
# with the source count (the list doubles as the UI's scope checkboxes, so
# it gets a more generous bound than notes/messages). Beyond the cap the
# oldest rows move to GET /api/notebooks/{id}/sources?offset&limit.
NB_SOURCES_LIMIT = 2000  # newest sources embedded in GET /api/notebooks/{id} (v0.2.694);
# the list doubles as the UI's scope checkboxes, so it gets a more
# generous bound than notes/messages. Beyond the cap the oldest rows
# move to GET /api/notebooks/{id}/sources?offset&limit.

# GET /api/sources/{id}/text previously materialized every chunk — fine for
# ingest-produced sources (a 10MB file yields ~10MB of text) but import
# documents bound chunk COUNT, not text length, so a crafted export could
# put ~1GiB of text behind one source id and every viewer click would fetch
# all of it (fetchall materializes it, json.dumps doubles it, and up to
# MAX_IN_FLIGHT_REQUESTS such responses can be in flight). Cap the response
# at 32MiB of chunk text — ~3x above anything the ingest path can produce
# (10MB file -> <=~10MB text), far below the hostile ceiling. Anything past
# the cap stays reachable via ?offset paging (row position, seq order) and
# is disclosed by `truncated` + `next_offset` (v0.2.695).
SRC_TEXT_BYTES_MAX = 32 * 1024 * 1024

# v0.2.716: bounds on the PDF-internal amplification — MAX_UPLOAD_BYTES
# bounds the FILE, not what extraction produces from it. A page object
# costs ~200 file bytes but one extract_text() call each (a crafted 10MB
# PDF holds tens of thousands of pages of CPU), and per-page content
# streams are flate-compressed, so extracted text can run ~100x the
# file size before chunk() ever sees it.
MAX_PDF_PAGES = 2000  # page-count bound on PDF text extraction
MAX_EXTRACT_CHARS = 64 * 1024 * 1024  # total extracted chars (~64MB)
# Rows fetched per batch while accumulating toward the byte cap — bounds the
# working set without a SQL-side byte limit.
SRC_TEXT_BATCH = 512

# v0.2.696: the two remaining unbounded LIST responses — GET /api/notebooks
# and GET /api/trash returned every row with no cap. Notebook and trash-item
# counts are accretive (one POST/delete each, not bulk-imported), so the cap
# is a bound on the worst case, not a restriction on realistic use — every
# dashboard load and trash-pane open was refetching the full row set.
# `?offset&limit` (0..i64-1 / 1..LIMIT) pages past it; `total` discloses.
NB_LIST_LIMIT = 2000  # notebooks per GET /api/notebooks page
TRASH_LIST_LIMIT = 2000  # trash rows per GET /api/trash page

QUERY_VEC_CACHE_SIZE = 64  # LRU entries for question embeddings (per model+question)
# v0.2.745: MMR rebuilds the same 24 folded bigram sets on every query (chunk
# text is immutable once indexed); the LRU keeps the rebuild cost at one pass
# per DISTINCT window instead of one per query. ~25KB/entry measured (600-char
# key + ~250-599 two-char frozenset elements). Capacity must cover one full
# MMR pool — max(k*3, 12) at the /search k cap (SEARCH_K_MAX=50) is 150 —
# or a repeated max-k query thrashes the LRU (sequential scan larger than
# capacity evicts every entry before its next use: zero hits plus eviction
# overhead). 160 covers the pool with headroom, <= ~4MB, a fixed bound,
# not corpus-proportional.
BIGRAM_CACHE_SIZE = 160
# v0.2.688: bound on a request's source_ids scope list. _optional_id_list has
# no element cap, so a ~10MB ask/search body could name millions of ids and the
# per-id get_source loop burned one SELECT each — an unbounded-CPU vector on a
# request thread. 4096 far exceeds any real notebook's source count while
# keeping the validation loop (and the json_each scan) trivially cheap.
MAX_SCOPE_IDS = 4096
EMBED_MODEL_SETTING_KEY = "embed_model"  # settings key for the stored-vector builder model
# REQ-004: per-source retrieval weight bound. The weight multiplies a source's
# fused [0,1] retrieval score — 1.0 is neutral, >1 promotes, <1 demotes, 0 pins
# the source's chunks to the pool floor. Bounded so one source can dominate a
# ranking but never overflow it; store/server/CLI share this same bound.
SOURCE_WEIGHT_MAX = 8.0
# REQ-002: per-source metadata (author/year/…) serialized JSON byte bound.
# Meta is descriptive citation data a user writes via PATCH/CLI — unbounded
# it would become a per-source blob column; 4KB covers a reference manager's
# worth of fields with headroom while keeping detail responses small.
SOURCE_META_MAX = 4096

# REQ-004: per-notebook retrieval overrides (v0.2.659, product-review #20).
# notebooks.settings is a freeform JSON object, but only these keys act;
# bounds mirror the global defaults they override (qa.py's
# MIN_PER_SOURCE_TOKENS=64 floor and CONTEXT_TOKENS=2400 total budget, and
# SEARCH_K_MAX above). The settings writer whitelists keys so a typo'd key
# is a coded 400, not a silently inert setting.
NB_SETTING_KEYS = ("top_k", "source_text_tokens")
NB_SOURCE_TEXT_TOKENS_MIN = 64
NB_SOURCE_TEXT_TOKENS_MAX = 2400


def config_file() -> Path:
    """Path to the optional JSON config file, per README.md's documented location."""
    return Path.home() / ".config" / "shoin" / "config.json"


def _file_config() -> dict[str, str]:
    """Best-effort load of the optional JSON config file.

    README.md has documented "環境変数または ~/.config/shoin/config.json" (environment
    variables OR config.json) as the two configuration paths since v0.1.0, but no code
    ever actually read the file — every setting was environment-variable-only. Missing
    or malformed files are silently ignored: config.json is optional, and callers
    (_get) always let a set environment variable take precedence.
    """
    try:
        raw = config_file().read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    # Every non-string JSON value is a well-formed value, not a malformed file —
    # but blindly str()-ing it can silently produce a wrong-but-truthy setting
    # instead of falling through to env/default the way an absent key correctly
    # does (the v0.2.102 fix only caught null; this generalizes it): null and
    # containers (list/dict) never correspond to a sensible scalar setting, so
    # they're dropped entirely (behave like an absent key). bool is checked
    # before the int/float allowlist since bool is an int subclass in Python —
    # str(True) == "True" is not a value any setting expects. Plain numbers
    # (int/float) ARE allowed through: {"SHOIN_PORT": 8080} without quotes is
    # the natural, common way to write a port number in JSON.
    result: dict[str, str] = {}
    for k, v in data.items():
        if v is None or isinstance(v, (bool, list, dict)):
            continue
        if isinstance(v, (str, int, float)):
            result[str(k)] = str(v)
    return result


def _get(key: str, default: str) -> str:
    """Environment variable, then config.json, then the built-in default."""
    env = os.environ.get(key)
    if env is not None:
        return env
    return _file_config().get(key, default)


def data_dir() -> Path:
    """Resolve the data directory (SHOIN_DATA_DIR > config.json > XDG > ~/.local/share)."""
    env = _get("SHOIN_DATA_DIR", "")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base / "shoin"


def db_path() -> Path:
    return data_dir() / "shoin.sqlite3"


def llm_url() -> str:
    return _get("SHOIN_LLM_URL", "http://localhost:11434/v1")


def is_http_url(value: str) -> bool:
    """True when value carries an http(s) scheme.

    URL schemes are ASCII-case-insensitive (RFC 3986 §3.1). This is only
    the dispatch/classification test; URL syntax and authority semantics
    remain validate_public_url()'s parser-driven job. lower() is deliberate
    here: casefold() would turn U+017F (long s) into ASCII s, falsely
    recognizing 'httpſ://' as https.
    """
    return value.lower().startswith(("http://", "https://"))


def endpoint_is_external(url: str) -> bool:
    """True when an endpoint URL is NOT this machine (v0.2.674).

    The product promise is that document text and questions never leave
    the host — a non-loopback base_url silently breaks it (chunk text to
    the embeddings route, context+questions to chat). Loopback literals,
    `localhost` names and unspecified bind addresses count as local;
    anything else — LAN hosts, public IPs, DNS names — is external. A
    malformed URL reports False: it fails loudly at request time anyway
    and "cannot send anywhere" is not a leak.
    """
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True  # a DNS name other than localhost — never this machine
    return not (ip.is_loopback or ip.is_unspecified)


_C0_CONTROL_OR_SPACE = "".join(chr(i) for i in range(0x21))


def _split_authority(url: str) -> tuple[str, str, str]:
    """(prefix, authority, tail): prefix is 'scheme://' — or '//' for a
    schemeless network-path reference — authority the host/userinfo span
    before the first '/', '?' or '#', tail everything after it. Purely
    lexical — never raises on malformed input, which is the whole point
    for the error paths that use it.
    Leading C0 controls/spaces are dropped and ASCII tab/CR/LF are removed
    before scanning because urllib.parse — the parser that decides which
    authority is actually fetched — applies both preprocessing steps before
    it recognizes the scheme or authority."""
    scan = url.lstrip(_C0_CONTROL_OR_SPACE)
    for unsafe in "\t\r\n":
        scan = scan.replace(unsafe, "")
    if scan.startswith("//"):
        prefix, rest = "//", scan[2:]
    else:
        scheme, sep, rest = scan.partition("://")
        if not sep:
            return "", "", url
        prefix = f"{scheme}://"
    end = len(rest)
    for delim in "/?#":
        i = rest.find(delim)
        if 0 <= i < end:
            end = i
    return prefix, rest[:end], rest[end:]


def url_userinfo(url: str) -> str:
    """The userinfo (user:pass) portion of a URL — '' when absent (v0.2.678).

    Needed by callers that must know the exact credential substring a URL
    embeds (e.g. to scrub it from a server echo), where the redacted form
    is not enough."""
    _prefix, authority, _tail = _split_authority(url)
    if "@" not in authority:
        return ""
    return authority.rsplit("@", 1)[0]


def url_has_userinfo(url: str) -> bool:
    """True when the URL authority carries a userinfo part — even an empty
    one (`http://@host`). The empty form embeds no secret, but it is the
    same userinfo shape: it breaks loopback proxy-bypass matching (the
    host key becomes `@host`) and confuses authority parsing downstream,
    so the reject/redact paths treat every '@' in the authority alike.
    Purely lexical like _split_authority — never raises on malformed input."""
    prefix, authority, _tail = _split_authority(url)
    return bool(prefix) and "@" in authority


def redact_url_credentials(url: str) -> str:
    """Strip userinfo (user:pass@) from a URL for display (v0.2.675).

    OpenAI-compatible gateways behind proxies take credentials in the
    endpoint URL userinfo (the user:pass@ prefix before the host).
    Every user-visible surface
    that echoes the endpoint — stderr warnings, LLMError messages, the
    health line — must show WHERE requests go without echoing the secret.
    Authority ends at the first '/', '?' or '#'; an '@' inside the query
    or fragment is data, not a credential, and stays untouched. A URL
    without '//' has no authority to carry userinfo — returned as-is
    (the '@' a bare path contains is not a credential).
    """
    prefix, authority, tail = _split_authority(url)
    if not prefix or "@" not in authority:
        return url
    return f"{prefix}{authority.rsplit('@', 1)[1]}{tail}"


def llm_model() -> str:
    return _get("SHOIN_LLM_MODEL", "qwen3:4b")


def embed_model() -> str:
    """Embedding model name. Empty string disables vector search (BM25 only)."""
    return _get("SHOIN_EMBED_MODEL", "nomic-embed-text")


def llm_api_key() -> str:
    """Bearer credential for auth-gated LLM gateways (SHOIN_LLM_API_KEY).

    Empty by default: local runtimes (Ollama/llama.cpp) ignore auth, and a
    stray `Authorization: Bearer ` header is itself a malformed-credential
    signal to strict gateways — so the header is attached only when set.
    """
    return _get("SHOIN_LLM_API_KEY", "")


def llm_retries() -> int:
    """Extra chat/embed attempts on transport failure (SHOIN_LLM_RETRIES, 0-5).

    Default 2 — catches the transient blip (endpoint restarting, a refused
    connection racing its own listen). Invalid or out-of-range values fall
    back to the default rather than disabling retries (same invalid->default
    contract as port()); an explicit 0 disables.
    """
    try:
        n = int(_get("SHOIN_LLM_RETRIES", "2"))
    except (ValueError, TypeError):
        return 2
    return n if 0 <= n <= 5 else 2


def ui_lang() -> str:
    return _get("SHOIN_LANG", "ja")


def tesseract_binary() -> str:
    return _get("SHOIN_TESSERACT", "tesseract") or "tesseract"


def ocr_process_env() -> dict[str, str]:
    return {**os.environ, "OMP_THREAD_LIMIT": "1"}


def theme_css_path() -> Path:
    """User theme stylesheet, served verbatim at /api/theme.css (v0.2.643).

    SHOIN_THEME_CSS > config.json > ~/.config/shoin/theme.css — next to
    config.json by default so one directory carries all optional config.
    """
    env = _get("SHOIN_THEME_CSS", "")
    if env:
        return Path(env).expanduser()
    return config_file().parent / "theme.css"


def port() -> int:
    try:
        n = int(_get("SHOIN_PORT", "") or DEFAULT_PORT)
    except (ValueError, TypeError):
        return DEFAULT_PORT
    # Same invalid->default contract as chunk_tokens()/embed_batch(): an
    # out-of-range port would otherwise reach HTTPServer as OverflowError
    # (not the OSError cli.main() catches) — a raw traceback at startup.
    return n if 0 <= n <= 65535 else DEFAULT_PORT


def multi_query_enabled() -> bool:
    """Opt-in switch for multi-query RAG-Fusion retrieval (SHOIN_MULTI_QUERY).

    Default OFF: rewriting the question costs one extra LLM call per ask, a
    real multi-second latency on the 4B-class local models this project targets
    ("Lightweight First"). Users who prefer recall over latency opt in with
    SHOIN_MULTI_QUERY=1. When the LLM is unreachable the feature silently
    degrades to single-query retrieval either way.
    """
    return _get("SHOIN_MULTI_QUERY", "").strip().lower() in ("1", "true", "yes", "on")


def embed_batch() -> int | None:
    """Optional override for the embedding batch size (SHOIN_EMBED_BATCH).

    Returns None when unset/invalid so pipeline.py falls back to its EMBED_BATCH
    module default (16). Lets users tune batch size to their endpoint's capacity
    (larger for fast endpoints, smaller for memory-constrained ones) — previously
    a hardcoded constant with no override, per CLAUDE.md's own known-gap note.
    """
    raw = _get("SHOIN_EMBED_BATCH", "").strip()
    if not raw:
        return None
    try:
        n = int(raw)
    except (ValueError, TypeError):
        return None
    return n if n >= 1 else None


def chunk_tokens() -> int:
    """Target tokens per chunk (SHOIN_CHUNK_TOKENS), default CHUNK_TOKENS (512).

    Chunk size is a first-order retrieval-quality knob but was hardcoded, so the
    `shoin eval` measurement v0.2.141 shipped could not actually be run against
    different chunk sizes on the user's own corpus. This exposes it, mirroring
    SHOIN_EMBED_BATCH: an invalid or non-positive value falls back to the default.
    Takes effect on the next index/reindex (existing chunks keep their size).
    """
    raw = _get("SHOIN_CHUNK_TOKENS", "").strip()
    if not raw:
        return CHUNK_TOKENS
    try:
        n = int(raw)
    except (ValueError, TypeError):
        return CHUNK_TOKENS
    return n if n >= 1 else CHUNK_TOKENS


def chunk_overlap() -> int:
    """Overlap tokens between chunks (SHOIN_CHUNK_OVERLAP), default CHUNK_OVERLAP (64).

    The companion knob to chunk_tokens(). A 2026 systematic study found overlap
    gave no measurable benefit on one benchmark while the usual advice is 10-20%,
    and Shoin's own measurement (CLAUDE.md v0.2.141) showed it raises adjacent-chunk
    similarity — i.e. feeds the MMR redundancy penalty — so whether it helps *here*
    is exactly the kind of corpus-specific question `shoin eval` exists to answer.
    Invalid/negative values, or any value >= the effective chunk size (which would
    make chunks overlap wholly or stall progress), fall back to the default.
    """
    raw = _get("SHOIN_CHUNK_OVERLAP", "").strip()
    if not raw:
        return CHUNK_OVERLAP
    try:
        n = int(raw)
    except (ValueError, TypeError):
        return CHUNK_OVERLAP
    if n < 0 or n >= chunk_tokens():
        return CHUNK_OVERLAP
    return n

def log_json_enabled() -> bool:
    """Opt-in structured logging switch (SHOIN_LOG_JSON, v0.2.652).

    When truthy, shoin/log.py's emit() writes one JSON object per event to
    stderr — the machine-readable observability half that complements
    SHOIN_DEBUG's human-readable diagnostics. Default OFF (stderr quiet)."""
    return _get("SHOIN_LOG_JSON", "").strip().lower() in ("1", "true", "yes", "on")


def accel_enabled() -> bool:
    """Optional Rust accelerator switch (SHOIN_ACCEL).

    Default ON: when the optional `shoin._shoin_accel` native module (the
    Rust kernels under rust/shoin-accel/) is importable, search and ingest
    route their compute-bound kernels through it. The module is never a
    requirement — absence or any failure falls back to the pure-Python
    path with identical results — and SHOIN_ACCEL=0 (or false/no/off)
    disables it entirely for users who want the stdlib-only code path
    even when the artifact is present."""
    return _get("SHOIN_ACCEL", "1").strip().casefold() not in (
        "0", "false", "no", "off")


def vector_matrix_budget_bytes() -> int:
    """Process-wide native vector matrix budget (SHOIN_VECTOR_MATRIX_MIB)."""
    try:
        mib = int(_get("SHOIN_VECTOR_MATRIX_MIB", "192"))
    except ValueError:
        mib = 192
    return max(0, mib) * 1024 * 1024


def export_credit_enabled() -> bool:
    """Attribution line on human-readable exports (SHOIN_EXPORT_CREDIT).

    Default ON: Markdown exports gain a one-line footer and BibTeX exports
    a one-line `%` comment naming Shoin and its repository, so a shared
    export still says where it came from. The line is plain text in the
    output (delete it and nothing changes), and SHOIN_EXPORT_CREDIT=0
    (or false/no/off) turns it off entirely. Machine-readable formats
    (the JSON tree export, RIS) never carry it."""
    return _get("SHOIN_EXPORT_CREDIT", "1").strip().casefold() not in (
        "0", "false", "no", "off")
