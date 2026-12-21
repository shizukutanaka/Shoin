"""Turn a saved briefing into a local WAV with Piper or VOICEVOX."""

from __future__ import annotations

import http.client
import io
import json
import os
import re
import subprocess
import tempfile
import urllib.parse
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

from .httpwire import connection_field_is_malformed, connection_options
from .store import Store

_BRACKETS = re.compile(r"[\[［]([^\[［\]］\n]+)[\]］]")
_SOURCE_NUMBER = re.compile(r"[SsＳｓ]\s*[0-9０-９]+")
_CITATION_SEPARATOR = re.compile(r"[,，、;；]|and", re.IGNORECASE)
_PIPER_TIMEOUT_SEC = 180
_VOICEVOX_TIMEOUT_SEC = 180
_VOICEVOX_QUERY_LIMIT = 1024 * 1024
MAX_AUDIO_WAV_BYTES = 64 * 1024 * 1024
_VOICEVOX_SEGMENT_CHARS = 1024
MAX_BRIEFING_AUDIO_CHARS = 16 * _VOICEVOX_SEGMENT_CHARS


class AudioError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _BareCRRejectingReader:
    """Reject bare CR while response status/header lines are being read."""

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
                    raise AudioError(
                        "AUDIO_VOICEVOX_FAILED",
                        "VOICEVOX response protocol element contains a bare CR",
                    )
            if not line.endswith(b"\n"):
                raise AudioError(
                    "AUDIO_VOICEVOX_FAILED",
                    "truncated response header block",
                )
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


class _VoicevoxHTTPResponse(http.client.HTTPResponse):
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


_OBS_FOLD_RE = re.compile(r"\r?\n[ \t]+")
_TRANSFER_CODING_TOKEN_RE = re.compile(r"\A[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
_CHUNK_LINE_MAX = 65536


def _unfold_header_value(value: str) -> str:
    return _OBS_FOLD_RE.sub(" ", value)


def _response_header_values(resp: object, name: str) -> list[str]:
    headers = getattr(resp, "headers", None)
    get_all = getattr(headers, "get_all", None) if headers is not None else None
    if callable(get_all):
        values = get_all(name)
        if isinstance(values, list):
            return [_unfold_header_value(str(value)) for value in values]
    getheader = getattr(resp, "getheader", None)
    if not callable(getheader):
        return []
    value = getheader(name)
    if not isinstance(value, str) or value == "":
        return []
    return [_unfold_header_value(value)]


def _response_status(resp: object) -> int:
    status = getattr(resp, "status", 200)
    return status if isinstance(status, int) and not isinstance(status, bool) else 200


def _validate_content_length_headers(resp: object, limit: int) -> None:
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
        raise AudioError(
            "AUDIO_VOICEVOX_FAILED",
            "VOICEVOX response has invalid or conflicting Content-Length headers",
        )
    cap_text = str(limit + 1)
    if len(first) > len(cap_text) or (len(first) == len(cap_text) and first > cap_text):
        cast(Any, resp).length = limit + 1
    else:
        cast(Any, resp).length = int(first)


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


_CONNECTION_END_TO_END_FIELDS = frozenset({"content-length"})


def _validate_connection_header(resp: object) -> None:
    """Refuse malformed or connection-local response framing metadata."""
    values = _response_header_values(resp, "Connection")
    malformed = connection_field_is_malformed(values)
    nominated = connection_options(values)
    conflicts = [
        name
        for name in sorted(_CONNECTION_END_TO_END_FIELDS & nominated)
        if _response_header_values(resp, name)
    ]
    if malformed or conflicts:
        raise AudioError(
            "AUDIO_VOICEVOX_FAILED",
            "VOICEVOX response has a malformed Connection field"
            if malformed
            else "VOICEVOX response marks end-to-end header as hop-by-hop: "
            + ", ".join(conflicts),
        )


def _validate_transfer_encoding(resp: object) -> bool:
    status = _response_status(resp)
    if 100 <= status < 200 or status in (204, 304):
        return False
    if not _response_header_values(resp, "Transfer-Encoding"):
        return False
    entries = _transfer_encoding_entries(resp)
    if not entries:
        raise AudioError("AUDIO_VOICEVOX_FAILED", "VOICEVOX response has empty Transfer-Encoding")
    if any(not valid_token for _name, _has_parameters, valid_token in entries):
        raise AudioError(
            "AUDIO_VOICEVOX_FAILED", "VOICEVOX response has invalid Transfer-Encoding"
        )
    if len(entries) == 1 and entries[0] == ("chunked", False, True):
        return True
    if any(name == "chunked" and has_parameters for name, has_parameters, _valid in entries):
        raise AudioError(
            "AUDIO_VOICEVOX_FAILED",
            "VOICEVOX response has parameterized chunked Transfer-Encoding",
        )
    if all(name == "chunked" for name, _has_parameters, _valid in entries):
        raise AudioError(
            "AUDIO_VOICEVOX_FAILED", "VOICEVOX response repeats the chunked transfer coding"
        )
    names = ", ".join(name for name, _has_parameters, _valid in entries)
    raise AudioError(
        "AUDIO_VOICEVOX_FAILED", f"unsupported VOICEVOX Transfer-Encoding: {names}"
    )


def _read_chunk_line(stream: io.BufferedReader) -> bytes:
    line = stream.readline(_CHUNK_LINE_MAX + 1)
    if len(line) > _CHUNK_LINE_MAX:
        raise AudioError("AUDIO_VOICEVOX_FAILED", "VOICEVOX chunked response line too long")
    if not line.endswith(b"\r\n"):
        raise AudioError(
            "AUDIO_VOICEVOX_FAILED", "incomplete or malformed VOICEVOX chunked response"
        )
    return line[:-2]


def _read_exact(stream: io.BufferedReader, size: int) -> bytes:
    out = bytearray()
    while len(out) < size:
        piece = stream.read(size - len(out))
        if not piece:
            raise AudioError("AUDIO_VOICEVOX_FAILED", "truncated VOICEVOX chunked response")
        out += piece
    return bytes(out)


def _read_chunked_body(resp: http.client.HTTPResponse, read_limit: int) -> bytes:
    stream = resp.fp
    if stream is None:
        raise AudioError("AUDIO_VOICEVOX_FAILED", "VOICEVOX response body is unavailable")
    out = bytearray()
    while True:
        line = _read_chunk_line(stream)
        size_text = line.partition(b";")[0].rstrip(b" \t")
        if not size_text or any(ch not in b"0123456789abcdefABCDEF" for ch in size_text):
            raise AudioError("AUDIO_VOICEVOX_FAILED", "invalid chunk size in VOICEVOX response")
        size = int(size_text, 16)
        if size == 0:
            while _read_chunk_line(stream):
                pass
            return bytes(out)
        if len(out) + size > read_limit:
            out += _read_exact(stream, read_limit - len(out))
            return bytes(out)
        out += _read_exact(stream, size)
        if _read_exact(stream, 2) != b"\r\n":
            raise AudioError(
                "AUDIO_VOICEVOX_FAILED", "VOICEVOX chunk data is not CRLF-terminated"
            )


def _remaining_length(resp: object) -> int:
    length = getattr(resp, "length", None)
    return length if isinstance(length, int) and length > 0 else 0


def _omit_citation(match: re.Match[str]) -> str:
    labels = _CITATION_SEPARATOR.split(match[1])
    return "" if all(_SOURCE_NUMBER.fullmatch(label.strip()) for label in labels) else match[0]


def _run_piper(text: str, model: Path, wav_path: Path) -> None:
    try:
        subprocess.run(
            ["piper", "-m", str(model), "-f", str(wav_path)],
            input=text + "\n",
            encoding="utf-8",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=_PIPER_TIMEOUT_SEC,
        )
    except FileNotFoundError as exc:
        raise AudioError("AUDIO_PIPER_NOT_FOUND", "install Piper and add it to PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise AudioError("AUDIO_PIPER_TIMEOUT", "Piper timed out while generating audio") from exc
    except subprocess.CalledProcessError as exc:
        raise AudioError(
            "AUDIO_PIPER_FAILED", f"Piper exited with status {exc.returncode}"
        ) from exc


def _voicevox_post(path: str, limit: int, body: bytes | None = None) -> bytes:
    # The fixed loopback address and direct HTTP connection bypass proxies and redirects.
    conn = http.client.HTTPConnection("127.0.0.1", 50021, timeout=_VOICEVOX_TIMEOUT_SEC)
    cast(Any, conn).response_class = _VoicevoxHTTPResponse
    try:
        conn.request("POST", path, body, {"Content-Type": "application/json"} if body else {})
        with conn.getresponse() as resp:
            if resp.status != 200:
                raise AudioError("AUDIO_VOICEVOX_FAILED", f"VOICEVOX returned HTTP {resp.status}")
            _validate_connection_header(resp)
            transfer_chunked = _validate_transfer_encoding(resp)
            _validate_content_length_headers(resp, limit)
            if transfer_chunked:
                data = _read_chunked_body(resp, limit + 1)
            else:
                data = resp.read(limit + 1)
                if _remaining_length(resp):
                    raise AudioError(
                        "AUDIO_VOICEVOX_FAILED",
                        "VOICEVOX response body ended before its Content-Length",
                    )
            if len(data) > limit:
                raise AudioError(
                    "AUDIO_VOICEVOX_FAILED", "VOICEVOX response exceeds the size limit"
                )
            return data
    except (OSError, http.client.HTTPException) as exc:
        raise AudioError(
            "AUDIO_VOICEVOX_UNAVAILABLE", "check the local VOICEVOX engine at 127.0.0.1:50021"
        ) from exc
    finally:
        conn.close()


def _voicevox_segments(text: str) -> Iterator[str]:
    while len(text) > _VOICEVOX_SEGMENT_CHARS:
        end = _VOICEVOX_SEGMENT_CHARS
        for index in range(end - 1, end // 2 - 1, -1):
            if text[index] in "\n。！？!? ":
                end = index + 1
                break
        yield text[:end]
        text = text[end:]
    if text.strip():
        yield text


def _run_voicevox(text: str, speaker: int, wav_path: Path) -> None:
    if len(text) > MAX_BRIEFING_AUDIO_CHARS:
        raise AudioError("AUDIO_VOICEVOX_FAILED", "briefing exceeds the VOICEVOX narration limit")
    query: dict[str, Any] = {}
    for segment in _voicevox_segments(text):
        params = urllib.parse.urlencode({"text": segment, "speaker": speaker})
        data = _voicevox_post(f"/audio_query?{params}", _VOICEVOX_QUERY_LIMIT)
        try:
            part = json.loads(data)
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise AudioError("AUDIO_VOICEVOX_FAILED", "VOICEVOX returned an invalid query") from exc
        if not isinstance(part, dict) or not isinstance(part.get("accent_phrases"), list):
            raise AudioError("AUDIO_VOICEVOX_FAILED", "VOICEVOX returned an invalid query")
        if not query:
            query = part
        else:
            query["accent_phrases"].extend(part["accent_phrases"])
            query["kana"] = None
    wav_path.write_bytes(
        _voicevox_post(
            f"/synthesis?speaker={speaker}", MAX_AUDIO_WAV_BYTES, json.dumps(query).encode()
        )
    )


def latest_briefing(store: Store, notebook_id: int) -> str | None:
    with store.read_snapshot():
        store.get_notebook(notebook_id)
        for row in store.latest_studio_outputs(notebook_id):
            if row["kind"] == "briefing":
                return str(row["body"])
    return None


def write_briefing_audio(body: str, voice: Path | int, output: Path) -> None:
    text = _BRACKETS.sub(_omit_citation, body).strip()
    if not text:
        raise AudioError("AUDIO_BRIEFING_EMPTY", "the saved briefing has no text to narrate")
    if isinstance(voice, Path):
        voice = voice.expanduser().absolute()
        config = voice.with_name(voice.name + ".json")
        if not voice.is_file() or not config.is_file():
            raise AudioError(
                "AUDIO_VOICE_NOT_FOUND", "provide a local Piper .onnx voice and its .onnx.json"
            )
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise AudioError("AUDIO_OUTPUT_ALREADY_EXISTS", "choose a new output path")

    with tempfile.TemporaryDirectory(prefix=".shoin-audio-", dir=output.parent) as staging:
        wav_path = Path(staging) / "briefing.wav"
        if isinstance(voice, Path):
            _run_piper(text, voice, wav_path)
        else:
            _run_voicevox(text, voice, wav_path)

        try:
            with wave.open(str(wav_path), "rb") as wav:
                if wav.getnframes():
                    wav.setpos(wav.getnframes() - 1)
                if len(wav.readframes(1)) != wav.getsampwidth() * wav.getnchannels():
                    raise AudioError("AUDIO_INVALID_WAV", "the engine produced incomplete audio")
        except (FileNotFoundError, EOFError, wave.Error) as exc:
            raise AudioError("AUDIO_INVALID_WAV", "the engine did not produce a valid WAV") from exc
        wav_path.chmod(0o600)
        try:
            os.link(wav_path, output)
        except FileExistsError as exc:
            raise AudioError("AUDIO_OUTPUT_ALREADY_EXISTS", "choose a new output path") from exc
