"""OpenAI-compatible client for local runtimes (Ollama / llama.cpp / LM Studio).

stdlib-only (urllib). Chat (blocking + SSE streaming) and embeddings. All
failures raise LLMError with stable codes so callers can degrade gracefully
(REQ-008): search keeps working when no LLM endpoint is reachable.
"""

from __future__ import annotations

import http.client
import io
import json
import math
import re
import string
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from typing import IO, Any, cast

from .config import (
    embed_model,
    endpoint_is_external,
    llm_api_key,
    llm_model,
    llm_retries,
    llm_url,
    redact_url_credentials,
    url_has_userinfo,
    url_userinfo,
)
from .httpwire import (
    charset_parameters,
    connection_field_is_malformed,
    connection_options,
    parse_media_type,
    split_comma_quoted,
)

CHAT_TIMEOUT_SEC = 180

# Upper bound on generated tokens per request (v0.2.219).  Without it the
# only stop is the endpoint's own default — llama.cpp's n_predict=-1 and
# Ollama's num_predict=-1 both generate until context exhaustion, so the
# degeneration loops the citation report *detects* also *consume* the whole
# remaining context window (minutes of garbage on CPU-scale hardware).
# max_tokens is a core OpenAI field accepted by llama.cpp, Ollama, vLLM and
# llamafile alike.  4096 is deliberately generous — far above any legitimate
# answer or Studio output for a ~2400-token context budget — so the cap
# bounds runaway generation without shaping real output.
MAX_TOKENS = 4096
EMBED_TIMEOUT_SEC = 60
HEALTH_TIMEOUT_SEC = 3

# 32 MB — guard against a runaway/malicious endpoint. Shared by _post() (single
# resp.read() call) and chat_stream() (cumulative bytes across the SSE loop,
# v0.2.85 — chat_stream() had no cap at all despite handling the identical
# threat model _post() was fixed for in v0.2.37).
_MAX_RESPONSE = 32 * 1024 * 1024
_TRAILER_LINE_MAX = 65536

# Retry budget for _post (v0.2.639): only transport-level codes — a refused
# connection or socket timeout from a local runtime that is restarting or
# still loading its model. HTTP_ERROR and BAD_RESPONSE are deterministic
# server answers; retrying them just multiplies the wait to the same result.
_RETRYABLE = frozenset({"SYSTEM_LLM_TIMEOUT", "SYSTEM_SERVICE_UNAVAILABLE"})
_RETRY_BACKOFF_SEC = 0.25


class _ResponseProtocolError(http.client.HTTPException):
    """Malformed HTTP response protocol element from an LLM endpoint."""


class _BareCRRejectingReader:
    """Readline proxy that rejects bare CR in response protocol elements.

    http.client physically reads status/header lines only up to LF, then the
    email parser applies universal-newline splitting. One wire line can then
    become several framing fields. The guard is active only while begin()
    reads those protocol elements; response body bytes remain opaque content.
    """

    def __init__(self, stream: io.BufferedReader) -> None:
        self._stream = stream
        self.active = True
        self._saw_wire_byte = False

    def readline(self, size: int = -1) -> bytes:
        line = self._stream.readline(size)
        if self.active:
            if not line and not self._saw_wire_byte:
                return line
            if line:
                self._saw_wire_byte = True
            for index, byte in enumerate(line):
                if byte == 0x0D and (index + 1 == len(line) or line[index + 1] != 0x0A):
                    raise _ResponseProtocolError(
                        "response protocol element contains a bare CR"
                    )
            if not line.endswith(b"\n"):
                raise _ResponseProtocolError("truncated response header block")
        return line

    def read(self, size: int | None = -1) -> bytes:
        return self._stream.read(size)

    def read1(self, size: int = -1) -> bytes:
        return self._stream.read1(size)

    def readinto(self, buffer: memoryview) -> int:
        return self._stream.readinto(buffer)

    def peek(self, size: int = 0) -> bytes:
        return self._stream.peek(size)

    def flush(self) -> None:
        self._stream.flush()

    def close(self) -> None:
        self._stream.close()

    def fileno(self) -> int:
        return self._stream.fileno()


class _LLMHTTPResponse(http.client.HTTPResponse):
    """HTTP response with strict protocol-element and SSE line handling.

    The stdlib's chunked readline falls back to IOBase.peek(), whose chunked
    implementation deliberately swallows IncompleteRead and reports EOF. That
    turns a missing terminal chunk into a clean end of stream. Read body lines
    through read(1) instead: buffered sockets make this inexpensive, read()
    preserves chunk-boundary errors, and SSE permits CR, LF, and CRLF line
    endings alike. One lookahead byte is retained when CR is not followed by LF.
    """

    def __init__(
        self,
        sock: Any,
        debuglevel: int = 0,
        method: str | None = None,
        url: str | None = None,
    ) -> None:
        super().__init__(sock, debuglevel, method, url)
        self._bare_cr_reader = _BareCRRejectingReader(self.fp)
        self.fp = cast(io.BufferedReader, self._bare_cr_reader)
        self._line_pushback = b""

    def _read_status(self) -> tuple[str, int, str]:
        """Read the next non-informational status, except terminal 101.

        http.client skips only 100 Continue. Other 1xx blocks (103 Early
        Hints or an unknown 199, for example) would otherwise be exposed as
        the final response; because every 1xx response has a mandated empty
        body, the real final block behind them would never be interpreted.
        Informational blocks have no body, so discard only their header block
        and continue with the next status line. 101 Switching Protocols is
        the boundary case: it terminates HTTP semantics rather than promising
        another response, so leave it for the normal response machinery.
        """
        read_status = cast(
            Callable[[], tuple[str, int, str]], cast(Any, super())._read_status
        )
        version, status, reason = read_status()
        while 100 <= status < 200 and status != http.client.SWITCHING_PROTOCOLS:
            http.client.parse_headers(self.fp)
            version, status, reason = read_status()
        return version, status, reason

    def begin(self) -> None:
        try:
            super().begin()
        finally:
            self._bare_cr_reader.active = False

    def _read_and_discard_trailer(self) -> None:
        """Discard a trailer only after its CRLF/LF terminator actually arrives."""
        while True:
            if self.fp is None:
                raise _ResponseProtocolError("chunked trailer is unavailable")
            line = self.fp.readline(_TRAILER_LINE_MAX + 1)
            if len(line) > _TRAILER_LINE_MAX:
                raise _ResponseProtocolError("chunked trailer line too long")
            if not line:
                raise _ResponseProtocolError("truncated chunked trailer")
            if line in (b"\r\n", b"\n"):
                return

    def _read_line_byte(self) -> bytes:
        if self._line_pushback:
            byte = self._line_pushback
            self._line_pushback = b""
            return byte
        return self.read(1)

    def readline(self, limit: int | None = -1) -> bytes:
        if self.fp is None or getattr(self, "_method", None) == "HEAD":
            return b""
        out = bytearray()
        effective_limit = -1 if limit is None else limit
        while effective_limit < 0 or len(out) < effective_limit:
            byte = self._read_line_byte()
            if not byte:
                break
            out += byte
            if byte == b"\n":
                break
            if byte == b"\r" and (effective_limit < 0 or len(out) < effective_limit):
                following = self._read_line_byte()
                if following == b"\n":
                    out += following
                elif following:
                    self._line_pushback = following
                break
        return bytes(out)


class _LLMHTTPConnection(http.client.HTTPConnection):
    response_class = _LLMHTTPResponse


class _LLMHTTPSConnection(http.client.HTTPSConnection):
    response_class = _LLMHTTPResponse


class _LLMHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(_LLMHTTPConnection, req)


class _LLMHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self) -> None:
        # HTTPSHandler's constructor builds the default SSL context eagerly
        # (CA-bundle file I/O at import time here).  Leave it None instead:
        # http.client.HTTPSConnection builds it only if an HTTPS endpoint is
        # actually configured.
        urllib.request.AbstractHTTPHandler.__init__(self)
        self._context = None

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        # HTTPSHandler.https_open hardcodes http.client.HTTPSConnection, which
        # would bypass response_class both for the origin response and for the
        # CONNECT answer http.client reads while establishing a proxy tunnel.
        return self.do_open(_LLMHTTPSConnection, req, context=self._context)


_REDIRECT_HTTP_NO_AUTHORITY_RE = re.compile(r"\Ahttps?:(?!//)", re.IGNORECASE)
_REDIRECT_EMPTY_AUTHORITY_RE = re.compile(
    r"\A(?:https?:)?//(?:[/?#]|\Z)", re.IGNORECASE
)


def _url_origin(url: str) -> tuple[str, str, int | None] | None:
    """Return the scheme/host/effective-port origin tuple for credential scoping.

    Malformed authorities have no origin this client can safely authenticate;
    the request itself still receives urllib's normal syntax handling.
    """
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    # urlsplit already normalizes scheme and hostname case; keeping those
    # parser-normalized values verbatim avoids a second, divergent fold here.
    scheme = parts.scheme
    host = parts.hostname
    if not scheme or not host:
        return None
    if port is None and scheme in ("http", "https"):
        port = 443 if scheme == "https" else 80
    return scheme, host, port


def _redirect_origin_changed(oldurl: str, newurl: str) -> bool:
    """True when a redirect crosses the origin boundary credentials are scoped to."""
    old = _url_origin(oldurl)
    new = _url_origin(newurl)
    if old is None or new is None:
        return True
    return old != new


class _LLMHTTPRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Keep urllib's redirect policy, but refuse targets framing leaves ambiguous.

    HTTPRedirectHandler intentionally reads only the first repeated Location
    (or URI) field. Those are not comma-list fields: two wire values do not
    denote one redirect target, and choosing the first can send the request to
    a different authority than another standards-aware recipient would choose.
    The stdlib also treats trailing field padding and embedded ASCII controls
    as URL text (or deletes tabs in urlparse), and re-roots hostless authority
    forms on the redirecting host. Normalize the one active field so urllib's
    ordinary redirect policy operates on the target the wire field actually
    denotes.
    """

    @staticmethod
    def _location_problem(field: str, value: str) -> tuple[str, str]:
        value = value.rstrip(" \t")
        if value and any(ch in "\t\r\n" for ch in value):
            return "", f"redirect {field} contains tab or line-break characters"
        if _REDIRECT_HTTP_NO_AUTHORITY_RE.match(value) or _REDIRECT_EMPTY_AUTHORITY_RE.match(
            value
        ):
            return "", f"redirect {field} has no host authority"
        authority_parts = urllib.parse.urlsplit(value)
        if (
            authority_parts.scheme in ("", "http", "https")
            and authority_parts.netloc
            and not authority_parts.hostname
        ):
            return "", f"redirect {field} has no host authority"
        return value, ""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            cross_origin = _redirect_origin_changed(req.full_url, newurl)
            # SHOIN_LLM_API_KEY is a credential for the configured endpoint's
            # origin, not a bearer token for whichever host that endpoint
            # redirects to. urllib copies every non-content request header
            # across redirects; keep that behavior inside one origin but do
            # not let it turn a redirect into credential disclosure.
            # Proxy-Authorization is different again: it authenticates one
            # proxy hop, never the origin server. ProxyHandler re-adds it when
            # the redirect target still uses a proxy, so dropping the copied
            # header here loses nothing and prevents a direct target from
            # receiving the proxy credential when the bypass decision changes.
            for name in tuple(new.headers):
                normalized = name.casefold()
                if normalized == "proxy-authorization" or (
                    cross_origin and normalized == "authorization"
                ):
                    new.headers.pop(name, None)
        return new

    def http_error_302(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
    ) -> Any | None:
        method = req.get_method()
        will_redirect = (
            code in (301, 302, 303, 307, 308) and method in ("GET", "HEAD")
        ) or (code in (301, 302, 303) and method == "POST")
        if not will_redirect:
            return super().http_error_302(req, fp, code, msg, headers)

        locations = _response_header_values(fp, "Location")
        uris = _response_header_values(fp, "URI")
        active_field = "Location" if locations else "URI"
        active_values = locations or uris
        normalized = ""
        problem = _connection_header_problem(fp)
        normalized_values: list[str] = []
        if not problem:
            for value in active_values:
                normalized, problem = self._location_problem(active_field, value)
                if problem:
                    break
                normalized_values.append(normalized)
        if not problem and len(normalized_values) > 1 and any(
            value != normalized_values[0] for value in normalized_values[1:]
        ):
            problem = f"redirect response has conflicting {active_field} headers"
        if not problem and normalized_values:
            normalized = normalized_values[0]
        if problem:
            # The stdlib only closes the redirect response on its follow path;
            # a local containment raise must not leak the accepted socket.
            fp.close()
            raise _ResponseProtocolError(problem)
        if not active_values:
            return None

        # The remainder applies urllib's redirect policy with the already
        # normalized target substituted and with the body drain streamed and
        # framing-checked, except that urllib's legacy FTP allowance stays
        # closed: this opener carries FTPHandler by default, so allowing the
        # scheme here would silently dispatch a non-HTTP protocol connection.
        newurl = normalized
        urlparts = urllib.parse.urlparse(newurl)
        if urlparts.scheme not in ("http", "https", ""):
            fp.close()
            raise _ResponseProtocolError(
                f"redirect target scheme not allowed: {urlparts.scheme!r}"
            )
        if not urlparts.path and urlparts.netloc:
            urlparts = urlparts._replace(path="/")
        newurl = urllib.parse.urlunparse(urlparts)
        newurl = urllib.parse.quote(
            newurl, encoding="iso-8859-1", safe=string.punctuation
        )
        newurl = urllib.parse.urljoin(req.full_url, newurl)

        # A userinfo-bearing redirect target is refused like a userinfo-bearing
        # configured endpoint: the configured endpoint can never carry userinfo
        # (construction rejects it), so userinfo in the joined target was
        # introduced by the redirect itself. Following it would put the
        # credentials on the wire in the request-target authority (proxy form)
        # or die as an opaque DNS failure (direct form) — and the userinfo
        # shape defeats loopback proxy-bypass matching, turning a local-looking
        # target into a proxied one.
        if url_has_userinfo(newurl):
            fp.close()
            raise _ResponseProtocolError(
                "redirect target carries URL userinfo credentials"
            )

        new = self.redirect_request(req, fp, code, msg, headers, newurl)
        if new is None:
            return None
        req_any = cast(Any, req)
        new_any = cast(Any, new)
        if hasattr(req_any, "redirect_dict"):
            visited = new_any.redirect_dict = req_any.redirect_dict
            if (
                visited.get(newurl, 0) >= self.max_repeats
                or len(visited) >= self.max_redirections
            ):
                raise urllib.error.HTTPError(
                    req.full_url, code, self.inf_msg + msg, headers, fp
                )
        else:
            visited = new_any.redirect_dict = req_any.redirect_dict = {}
        visited[newurl] = visited.get(newurl, 0) + 1

        drain_error = ""
        try:
            _validate_response_framing(fp, cap_length=False)
            while True:
                piece = fp.read(65536)
                if not piece:
                    if _remaining_length(fp):
                        drain_error = "redirect response body ended before its Content-Length"
                    break
        except (OSError, http.client.HTTPException) as read_exc:
            drain_error = str(read_exc)
        fp.close()
        if drain_error:
            raise _ResponseProtocolError(drain_error)
        return self.parent.open(new, timeout=req.timeout)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


_LLM_OPENER = urllib.request.build_opener(
    _LLMHTTPRedirectHandler(), _LLMHTTPHandler(), _LLMHTTPSHandler()
)


def _urlopen(req: urllib.request.Request, timeout: int) -> http.client.HTTPResponse:
    """Open through the LLM-only opener (test seam; never the process-global one)."""
    return cast(
        http.client.HTTPResponse,
        _LLM_OPENER.open(req, timeout=timeout),
    )


_OBS_FOLD_RE = re.compile(r"\r?\n[ \t]+")


def _unfold_header_value(value: str) -> str:
    """Replace obsolete line folding with the space it denotes on the wire."""
    return _OBS_FOLD_RE.sub(" ", value)


def _response_header_values(resp: object, name: str) -> list[str]:
    headers = getattr(resp, "headers", None)
    get_all = getattr(headers, "get_all", None) if headers is not None else None
    if callable(get_all):
        values = get_all(name)
        if values is not None:
            return [_unfold_header_value(str(value)) for value in values]
    getheader = getattr(resp, "getheader", None)
    if not callable(getheader):
        return []
    value = getheader(name)
    return [] if value is None or value == "" else [_unfold_header_value(value)]


def _response_status(resp: object) -> int:
    status = getattr(resp, "status", 200)
    return status if isinstance(status, int) and not isinstance(status, bool) else 200


def _validate_content_length_headers(resp: object, *, cap_length: bool = True) -> None:
    """Reject invalid/conflicting Content-Length and restore its wire meaning."""
    status = _response_status(resp)
    if 100 <= status < 200 or status in (204, 304):
        return
    if _response_header_values(resp, "Transfer-Encoding"):
        return
    values: list[str] = []
    for line in _response_header_values(resp, "Content-Length"):
        values.extend(piece.strip(" \t") for piece in line.split(","))
    if not values:
        return
    valid = all(
        value != "" and all("0" <= ch <= "9" for ch in value) for value in values
    )
    normalized = [value.lstrip("0") or "0" for value in values] if valid else []
    first = normalized[0] if normalized else ""
    if not normalized or any(value != first for value in normalized[1:]):
        raise _ResponseProtocolError(
            "response has invalid or conflicting Content-Length headers"
        )
    cap_text = str(_MAX_RESPONSE + 1)
    if (
        cap_length
        and (len(first) > len(cap_text) or (len(first) == len(cap_text) and first > cap_text))
    ):
        cast(Any, resp).length = _MAX_RESPONSE + 1
    else:
        digit_limit = sys.get_int_max_str_digits()
        cast(Any, resp).length = (
            int(first)
            if digit_limit == 0 or len(first) <= digit_limit
            # No feasible endpoint can complete sys.maxsize bytes, so saturating
            # still leaves every truncation check positive without a ValueError.
            else sys.maxsize
        )


_TRANSFER_CODING_TOKEN_RE = re.compile(r"\A[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


def _transfer_encoding_entries(resp: object) -> list[tuple[str, bool, bool]]:
    entries: list[tuple[str, bool, bool]] = []
    for line in _response_header_values(resp, "Transfer-Encoding"):
        for piece in line.split(","):
            item = piece.strip(" \t")
            if not item:
                continue
            name_part, separator, _parameters = item.partition(";")
            name = name_part.strip(" \t").casefold()
            entries.append((name, bool(separator), bool(_TRANSFER_CODING_TOKEN_RE.fullmatch(name))))
    return entries


def _validate_transfer_encoding(resp: object) -> bool:
    """Interpret Transfer-Encoding once instead of stdlib's exact-first-line test."""
    status = _response_status(resp)
    if 100 <= status < 200 or status in (204, 304):
        return False
    if not _response_header_values(resp, "Transfer-Encoding"):
        return False
    entries = _transfer_encoding_entries(resp)
    if not entries:
        raise _ResponseProtocolError("response has empty Transfer-Encoding")
    if any(not valid_token for _name, _has_parameters, valid_token in entries):
        raise _ResponseProtocolError("response has invalid Transfer-Encoding")
    if len(entries) == 1 and entries[0] == ("chunked", False, True):
        return True
    if any(name == "chunked" and has_parameters for name, has_parameters, _valid in entries):
        raise _ResponseProtocolError(
            "response has parameterized chunked Transfer-Encoding"
        )
    if all(name == "chunked" for name, _has_parameters, _valid in entries):
        raise _ResponseProtocolError("response repeats the chunked transfer coding")
    names = ", ".join(name for name, _has_parameters, _valid in entries)
    raise _ResponseProtocolError(f"unsupported Transfer-Encoding: {names}")


_CONNECTION_END_TO_END_FIELDS = frozenset({
    "content-length",
    "content-type",
    "location",
    "uri",
})


def _connection_header_problem(resp: object) -> str:
    """Describe malformed or connection-local end-to-end response metadata."""
    values = _response_header_values(resp, "Connection")
    if connection_field_is_malformed(values):
        return "response has a malformed Connection field"
    nominated = connection_options(values)
    conflicts = [
        name
        for name in sorted(_CONNECTION_END_TO_END_FIELDS & nominated)
        if _response_header_values(resp, name)
    ]
    if not conflicts:
        return ""
    return "response marks end-to-end header as hop-by-hop: " + ", ".join(conflicts)


def _validate_connection_header(resp: object) -> None:
    """Refuse end-to-end response data the wire marks as connection-local."""
    problem = _connection_header_problem(resp)
    if problem:
        raise _ResponseProtocolError(problem)


def _content_type_text(resp: object) -> str:
    """Read and validate Content-Type without combining singleton repetitions."""
    values: list[str] = []
    for line in _response_header_values(resp, "Content-Type"):
        values.extend(split_comma_quoted(line.strip(" \t")))
    if not values:
        return ""
    first = values[0]
    if any(value != first for value in values[1:]):
        raise _ResponseProtocolError("response has conflicting Content-Type headers")
    media = parse_media_type(first)
    if media is None:
        raise _ResponseProtocolError("response has invalid Content-Type")
    _charset, charset_conflict = charset_parameters(media)
    if charset_conflict:
        raise _ResponseProtocolError("response has conflicting Content-Type charset parameters")
    return first


def _validate_response_framing(resp: object, *, cap_length: bool = True) -> None:
    """Validate framing headers before any body byte is interpreted."""
    _validate_connection_header(resp)
    transfer_chunked = _validate_transfer_encoding(resp)
    if transfer_chunked:
        target = cast(Any, resp)
        target.chunked = True
        target.chunk_left = None
        target.length = None
    else:
        _validate_content_length_headers(resp, cap_length=cap_length)


def _remaining_length(resp: object) -> int:
    length = getattr(resp, "length", None)
    return length if isinstance(length, int) and length > 0 else 0


class LLMError(Exception):
    """LLM transport/protocol error with a stable error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


Message = dict[str, str]


def _strip_surrogates(s: str) -> str:
    """Drop code points that cannot encode to UTF-8.

    json.loads materializes *lone* surrogates from \\ud800-style escapes a
    buggy endpoint or proxy can emit (valid pairs are already combined by
    the decoder). A lone surrogate reaching a sqlite bind or an
    ensure_ascii=False response encode escapes as a raw UnicodeEncodeError
    — and text cached or persisted first (questions_cache, messages,
    studio_outputs) re-crashes on every later read. Astral characters are
    unaffected: the JSON decoder pairs them before we ever see the str.
    """
    if s.isascii():
        return s
    return s.encode("utf-8", "ignore").decode("utf-8")


def _message_text(content: object) -> str:
    """Normalize an OpenAI `content` field to plain text.

    The schema allows a string OR an array of parts
    ([{"type": "text", "text": "..."}]) — some compatible servers and
    proxies pass the parts form through verbatim. str() on either shape
    would present Python-repr garbage ("[{'type': 'text', ...}]") as the
    answer text, badges and all.
    """
    if isinstance(content, str):
        return _strip_surrogates(content)
    if isinstance(content, list):
        return _strip_surrogates(
            "".join(
                part["text"]
                for part in content
                if isinstance(part, dict)
                and part.get("type") == "text"
                and isinstance(part.get("text"), str)
            )
        )
    raise LLMError("SYSTEM_LLM_BAD_RESPONSE", "non-text content in LLM response")


class LLMClient:
    """Minimal OpenAI-compatible API client bound to one base URL."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        embedding_model: str | None = None,
    ) -> None:
        self.base_url = (base_url or llm_url()).rstrip("/")
        # URL userinfo (user:pass@) is refused outright rather than
        # silently mishandled: urllib resolves the whole userinfo@host
        # authority as the hostname on a direct connection (the request
        # dies as an opaque DNS failure), while through a proxy the
        # credentials ride the request-target authority onto the wire —
        # and the userinfo shape breaks loopback proxy-bypass matching,
        # so even a local-looking endpoint can leave the machine. Basic
        # auth translation is deliberately NOT offered: SHOIN_LLM_API_KEY
        # is the supported credential channel. The message shows the
        # redacted endpoint only — never the secret.
        if url_has_userinfo(self.base_url):
            raise LLMError(
                "VALIDATION_URL_USERINFO",
                "LLM endpoint URL must not embed credentials (user:pass@)"
                f" — remove them from {redact_url_credentials(self.base_url)}"
                " and use SHOIN_LLM_API_KEY for auth-gated endpoints",
            )
        # v0.2.674 (product-review #58): the product promise is that
        # document text and questions never leave this machine — a
        # non-loopback endpoint silently breaks it. Warn once at client
        # construction (every real surface builds the client once per
        # process) instead of inside the per-request paths.
        if endpoint_is_external(self.base_url):
            print(
                "Warning: LLM endpoint is not local"
                f" ({redact_url_credentials(self.base_url)})"
                " — chunk text and questions"
                " leave this machine",
                file=sys.stderr,
            )
        self.model = model or llm_model()
        self.embedding_model = embedding_model if embedding_model is not None else embed_model()
        # finish_reason of the most recent chat/chat_stream call ("stop",
        # "length", …), or None when the endpoint omitted it or no call ran.
        # "length" means the answer stopped at MAX_TOKENS — callers surface it
        # as report.truncated instead of presenting a clipped answer as whole.
        self.last_finish_reason: str | None = None
        self.retries = llm_retries()
        # After transport retries exhaust, later requests try once until the endpoint responds.
        self._endpoint_down = False
        # Auth gateways (vLLM behind a proxy, hosted OpenAI-compatible) need
        # a Bearer token; local runtimes ignore auth entirely. Attached only
        # when configured — never logged (error paths report codes/details,
        # not request headers).
        key = llm_api_key()
        self._headers = {"Content-Type": "application/json"}
        if key:
            self._headers["Authorization"] = f"Bearer {key}"
        # v0.2.676 (product-review #60): each property alone looks fine —
        # http:// is a legal scheme, an external endpoint is a legal
        # choice (LAN LLM, hosted gateway), an API key is a legal
        # credential — but composed they put the Bearer token on the
        # wire in cleartext where any on-path observer can read it.
        # Loopback http is exempt: plaintext there never leaves the
        # machine.
        if (
            key
            and self.base_url[:7].lower() == "http://"
            and endpoint_is_external(self.base_url)
        ):
            print(
                "Warning: LLM API key travels unencrypted"
                f" ({redact_url_credentials(self.base_url)})"
                " — use an https:// endpoint",
                file=sys.stderr,
            )

    # --- transport ---

    def _scrub_secrets(self, text: str) -> str:
        """Replace the credentials this client sent with "***" (v0.2.678).

        Any server-produced text — an HTTP error body or a chat_stream
        ``{"error": ...}`` frame — can echo the request's headers or URL back
        inside it, reflecting the Bearer token or URL userinfo into every
        surface the error reaches (the 502 JSON envelope, SSE frames, the
        UI toast, stderr, the event log). Scrub the secrets; host and path
        stay visible for diagnosis."""
        for secret in (llm_api_key(), url_userinfo(self.base_url)):
            if secret:
                text = text.replace(secret, "***")
        return text

    def _post(self, path: str, payload: dict[str, Any], timeout: int) -> Any:
        """_post_once + bounded retry on transport failures (v0.2.639).

        Only idempotent callers route here (chat, embed — both unobservable
        until return). chat_stream keeps its own no-retry path: deltas
        already emitted are visible output a retry would duplicate.
        available() is deliberately excluded too — the health probe exists
        to answer "is it up" fast, not to wait for it to come up. After retries
        exhaust on a transport failure, later calls try once until one succeeds.
        """
        budget = 0 if self._endpoint_down else self.retries
        attempt = 0
        while True:
            try:
                result = self._post_once(path, payload, timeout)
            except LLMError as exc:
                if exc.code not in _RETRYABLE or attempt >= budget:
                    self._endpoint_down = exc.code in _RETRYABLE
                    raise
                time.sleep(_RETRY_BACKOFF_SEC * (2**attempt))
                attempt += 1
            else:
                self._endpoint_down = False
                return result

    def _post_once(self, path: str, payload: dict[str, Any], timeout: int) -> Any:
        try:
            # Request() itself parses base_url via urlsplit — a malformed one
            # (unclosed IPv6 bracket) raises ValueError here, not in urlopen,
            # so construction stays inside the try.
            req = urllib.request.Request(
                f"{self.base_url}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers=self._headers,
                method="POST",
            )
            with _urlopen(req, timeout=timeout) as resp:
                _validate_response_framing(resp)
                # Read one byte beyond the limit so len > _MAX_RESPONSE is the correct
                # truncation signal — len == _MAX_RESPONSE means the response fit exactly
                # (no truncation), which was wrongly rejected by the previous == check.
                raw = resp.read(_MAX_RESPONSE + 1)
                if len(raw) > _MAX_RESPONSE:
                    raise LLMError("SYSTEM_LLM_BAD_RESPONSE", "response exceeded 32 MB size limit")
                if _remaining_length(resp):
                    raise LLMError(
                        "SYSTEM_LLM_BAD_RESPONSE",
                        "response body ended before its Content-Length",
                    )
                return json.loads(raw.decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            detail_error = ""
            raw = b""
            error_resp: object | None = None
            try:
                error_resp = exc.fp
                if error_resp is not None:
                    # HTTPError bypasses the success-path validation above, but
                    # its body still has a wire frame. Interpret/confine that
                    # frame before using even the bounded diagnostic excerpt.
                    _validate_response_framing(error_resp, cap_length=False)
                raw = exc.read(300)
            except (OSError, http.client.HTTPException) as read_exc:
                detail_error = str(read_exc)
            finally:
                truncated = (
                    not detail_error
                    and error_resp is not None
                    and len(raw) < 300
                    and bool(_remaining_length(error_resp))
                )
                exc.close()
            if detail_error or truncated:
                detail_error = (
                    detail_error or "error response body ended before its Content-Length"
                )
                raise LLMError(
                    "SYSTEM_LLM_BAD_RESPONSE",
                    f"malformed HTTP error response from {path}: {detail_error}",
                ) from exc
            detail = raw.decode("utf-8", errors="replace")
            # v0.2.678 (product-review #62): the error body is server-produced —
            # see _scrub_secrets. Scrub the secrets this client sent before
            # they propagate; host and path stay visible for diagnosis.
            detail = self._scrub_secrets(detail)
            raise LLMError(
                "SYSTEM_LLM_HTTP_ERROR", f"HTTP {exc.code} from {path}: {detail}"
            ) from exc
        except (json.JSONDecodeError, RecursionError) as exc:
            # Must precede (OSError, ValueError): json.JSONDecodeError is a ValueError
            # subclass and would otherwise be misrouted to SYSTEM_SERVICE_UNAVAILABLE.
            # RecursionError is the same malformed-response signal: a deeply
            # nested body (an endpoint can trivially emit one) overflows the
            # decoder's recursion budget — it is not a service-availability
            # error and must not escape uncoded.
            raise LLMError("SYSTEM_LLM_BAD_RESPONSE", f"invalid JSON from {path}") from exc
        except _ResponseProtocolError as exc:
            raise LLMError(
                "SYSTEM_LLM_BAD_RESPONSE", f"malformed HTTP response from {path}: {exc}"
            ) from exc
        except (OSError, ValueError, http.client.HTTPException) as exc:
            # urllib wraps socket.timeout in URLError(reason=TimeoutError(...));
            # bare TimeoutError also has no .reason, so fall back to exc itself.
            # ValueError is raised for unknown URL schemes (e.g. SHOIN_LLM_URL=file://...).
            # http.client.HTTPException covers IncompleteRead (truncated response body)
            # and BadStatusLine (malformed HTTP status line from a non-HTTP server).
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, TimeoutError):
                raise LLMError(
                    "SYSTEM_LLM_TIMEOUT",
                    f"LLM request timed out after {timeout}s",
                ) from exc
            raise LLMError(
                "SYSTEM_SERVICE_UNAVAILABLE",
                "LLM endpoint unreachable at"
                f" {redact_url_credentials(self.base_url)}: {exc}",
            ) from exc

    # --- capabilities ---

    def available(self) -> bool:
        """Cheap health check against /models."""
        try:
            # Request() construction itself can raise ValueError for a malformed
            # base_url (e.g. an unclosed IPv6 bracket, "http://[::1:11434/v1" —
            # a plausible typo) via urllib.parse.urlsplit(). This MUST be inside
            # the try: it was previously built before the try block began, so
            # this exact ValueError escaped uncaught, despite the except clause
            # below already listing "ValueError: unknown URL scheme" as a case
            # it exists to catch — ADDRESS/SCHEME parsing errors happen at
            # Request() construction time, not just at urlopen() time.
            req = urllib.request.Request(
                f"{self.base_url}/models", headers=self._headers
            )
            with _urlopen(req, timeout=HEALTH_TIMEOUT_SEC) as resp:
                _validate_response_framing(resp)
                # Check Content-Type to distinguish LLM API servers (application/json)
                # from plain HTTP servers (text/html) that also return HTTP 200 on any
                # path.  Without this check, available() returned True for nginx/http.server,
                # causing every subsequent chat() to fail with SYSTEM_LLM_BAD_RESPONSE
                # instead of the graceful SYSTEM_SERVICE_UNAVAILABLE degradation path.
                ct = _content_type_text(resp)
                media = parse_media_type(ct)
                if media is None:
                    return False
                return "json" in f"{media.type}/{media.subtype}"
        except urllib.error.HTTPError as exc:
            exc.close()
            return False
        except (OSError, ValueError, http.client.HTTPException, AttributeError):
            # ValueError: unknown URL scheme.  HTTPException: BadStatusLine from a
            # non-HTTP server occupying the configured port.  AttributeError: urlopen
            # mock/stub without getheader() (also guards against unusual WSGI shims).
            return False

    # --- chat ---

    def chat(self, messages: list[Message], temperature: float = 0.2) -> str:
        self.last_finish_reason = None
        data = self._post(
            "/chat/completions",
            {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "stream": False,
                "max_tokens": MAX_TOKENS,
            },
            CHAT_TIMEOUT_SEC,
        )
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("SYSTEM_LLM_BAD_RESPONSE", "missing choices in response") from exc
        if content is None:
            raise LLMError("SYSTEM_LLM_BAD_RESPONSE", "null content in LLM response")
        content = _message_text(content)
        if isinstance(choice, dict) and isinstance(choice.get("finish_reason"), str):
            self.last_finish_reason = choice["finish_reason"]
        return content

    def chat_stream(self, messages: list[Message], temperature: float = 0.2) -> Iterator[str]:
        """Yield content deltas from an SSE streaming chat completion."""
        total_bytes = 0
        self.last_finish_reason = None
        try:
            # Request() parses base_url eagerly — an unclosed IPv6 bracket
            # raises ValueError here (inside the try), mapping to the same
            # SYSTEM_SERVICE_UNAVAILABLE the unreachable-endpoint path uses.
            req = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=json.dumps(
                    {
                        "model": self.model,
                        "messages": messages,
                        "temperature": temperature,
                        "stream": True,
                        "max_tokens": MAX_TOKENS,
                    }
                ).encode("utf-8"),
                headers=self._headers,
                method="POST",
            )
            with _urlopen(req, timeout=CHAT_TIMEOUT_SEC) as resp:
                _validate_response_framing(resp)
                for raw in resp:
                    total_bytes += len(raw)
                    if total_bytes > _MAX_RESPONSE:
                        raise LLMError(
                            "SYSTEM_LLM_BAD_RESPONSE", "stream exceeded 32 MB size limit"
                        )
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        return
                    try:
                        obj = json.loads(payload)
                        if "error" in obj:
                            err = obj["error"]
                            msg = err if isinstance(err, str) else json.dumps(err)
                            # The frame is server-produced text like the HTTP
                            # error body above — scrub before truncating, or a
                            # secret split by the cut could survive (v0.2.734).
                            raise LLMError(
                                "SYSTEM_LLM_BAD_RESPONSE",
                                "LLM stream error:"
                                f" {self._scrub_secrets(str(msg))[:200]}",
                            )
                        # choices[0].finish_reason arrives on the final chunk
                        # (None on intermediate ones); keep the last one. A
                        # finish chunk may omit "delta" entirely, so capture
                        # before the delta read — the truncation signal must
                        # not hinge on an unrelated field being present.
                        choice = obj["choices"][0]
                        if isinstance(choice, dict) and isinstance(
                            choice.get("finish_reason"), str
                        ):
                            self.last_finish_reason = choice["finish_reason"]
                        raw_delta = choice["delta"]
                        if isinstance(raw_delta, dict):
                            delta = raw_delta.get("content")
                        elif isinstance(raw_delta, str):
                            # Compatible servers may emit the delta as a bare
                            # string instead of the OpenAI object shape.
                            delta = raw_delta
                        else:
                            delta = None
                        if isinstance(delta, list):
                            delta = _message_text(delta)
                    except LLMError:
                        raise
                    except (
                        json.JSONDecodeError,
                        KeyError,
                        IndexError,
                        TypeError,
                        RecursionError,
                    ):
                        # RecursionError too: a deeply nested frame is a
                        # malformed delta — drop it like every other parse
                        # failure rather than letting it abort the stream.
                        continue
                    # A malformed non-text delta is dropped rather than
                    # str()-coerced — repr garbage mid-stream would land in the
                    # persisted answer text (same shape as chat()'s fix above).
                    if isinstance(delta, str):
                        delta = _strip_surrogates(delta)
                        if delta:
                            yield delta
                if _remaining_length(resp):
                    raise LLMError(
                        "SYSTEM_LLM_BAD_RESPONSE",
                        "stream body ended before its Content-Length",
                    )
        except urllib.error.HTTPError as exc:
            # urllib raises HTTPError before the response can enter the ``with``
            # above, but ``raise ... from exc`` keeps that response reachable
            # through exception chaining for as long as the error survives.
            # Close it before raising so a retained error/log cannot retain the
            # socket too; the HTTP status-to-code mapping is unchanged.
            exc.close()
            raise LLMError("SYSTEM_LLM_HTTP_ERROR", f"HTTP {exc.code} (stream)") from exc
        except _ResponseProtocolError as exc:
            raise LLMError(
                "SYSTEM_LLM_BAD_RESPONSE", f"malformed HTTP stream response: {exc}"
            ) from exc
        except (OSError, ValueError, http.client.HTTPException) as exc:
            # http.client.HTTPException covers IncompleteRead raised when the TCP
            # connection is dropped before the SSE stream sends data: [DONE].
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, TimeoutError):
                raise LLMError(
                    "SYSTEM_LLM_TIMEOUT",
                    f"LLM stream timed out after {CHAT_TIMEOUT_SEC}s",
                ) from exc
            raise LLMError(
                "SYSTEM_SERVICE_UNAVAILABLE",
                "LLM endpoint unreachable at"
                f" {redact_url_credentials(self.base_url)}: {exc}",
            ) from exc

    # --- embeddings ---

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed *texts*. Raises LLMError if no embedding model is configured."""
        if not (self.embedding_model or "").strip():
            raise LLMError("SYSTEM_EMBED_DISABLED", "no embedding model configured")
        data = self._post(
            "/embeddings",
            {"model": self.embedding_model, "input": texts},
            EMBED_TIMEOUT_SEC,
        )
        try:
            raw_indexed = []
            for d in data["data"]:
                index = d.get("index", 0)
                if isinstance(index, bool) or not isinstance(index, int):
                    index = -1
                raw_indexed.append((index, d))
            indexed = sorted(raw_indexed, key=lambda pair: pair[0])
            if len(indexed) != len(texts) or [i for i, _ in indexed] != list(
                range(len(texts))
            ):
                raise LLMError(
                    "SYSTEM_LLM_BAD_RESPONSE",
                    f"embedding count/index mismatch: got {len(indexed)}, expected {len(texts)}",
                )
            vecs = []
            for _, item in indexed:
                raw_vec = item["embedding"]
                if (
                    not isinstance(raw_vec, list)
                    or not raw_vec
                    or any(
                        isinstance(x, bool)
                        or not isinstance(x, (int, float))
                        or not math.isfinite(float(x))
                        for x in raw_vec
                    )
                    or not any(float(x) != 0.0 for x in raw_vec)
                ):
                    raise LLMError(
                        "SYSTEM_LLM_BAD_RESPONSE", "invalid embedding vector in response"
                    )
                vecs.append([float(x) for x in raw_vec])
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as exc:
            raise LLMError("SYSTEM_LLM_BAD_RESPONSE", "missing embeddings in response") from exc
        dims = {len(v) for v in vecs}
        if len(dims) > 1:
            raise LLMError(
                "SYSTEM_LLM_BAD_RESPONSE",
                f"inconsistent embedding dimensions in response: {dims}",
            )
        return vecs

    def embed_one(self, text: str) -> list[float]:
        return self.embed([text])[0]
