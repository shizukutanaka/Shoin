"""Shared exact-wire helpers for HTTP header fields."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

_OBS_FOLD_RE = re.compile(r"\r?\n[ \t]+")
_TOKEN_RE = re.compile(r"\A[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
_CONNECTION_OPTION_RE = _TOKEN_RE


def is_http_token(value: str) -> bool:
    """Return whether value is exactly one HTTP token."""
    return bool(_TOKEN_RE.fullmatch(value))


def connection_field_is_malformed(field_values: Iterable[str]) -> bool:
    """Return whether Connection carries a non-empty non-token list element.

    Empty comma-list elements carry no item and remain valid surface. A
    non-empty element that is not one token has no connection-option meaning;
    recipients of such a field cannot know which fields the sender intended
    to mark connection-local. Security-sensitive callers use this fail-closed
    signal instead of silently dropping the malformed text.
    """
    for field_value in field_values:
        unfolded = _OBS_FOLD_RE.sub(" ", field_value)
        for piece in unfolded.split(","):
            item = piece.strip(" \t")
            if item and not _CONNECTION_OPTION_RE.fullmatch(item):
                return True
    return False


def connection_options(field_values: Iterable[str]) -> frozenset[str]:
    """Return the case-folded connection-options a Connection field denotes.

    Connection is a comma-list field: repetitions combine, empty list elements
    carry no item, optional whitespace is not part of a token, and obsolete
    line folding denotes whitespace. Non-token text has no connection-option
    meaning and is ignored here rather than being fuzzy-matched as control
    data. The result is the exact set used to detect fields the sender marked
    hop-by-hop; connection persistence policy remains a caller decision.
    """
    options: set[str] = set()
    for field_value in field_values:
        unfolded = _OBS_FOLD_RE.sub(" ", field_value)
        for piece in unfolded.split(","):
            item = piece.strip(" \t")
            if item and _CONNECTION_OPTION_RE.fullmatch(item):
                options.add(item.casefold())
    return frozenset(options)


@dataclass(frozen=True)
class MediaType:
    """One syntactically valid HTTP media type."""

    type: str
    subtype: str
    parameters: tuple[tuple[str, str], ...]


def _is_token(value: str) -> bool:
    return is_http_token(value)


def _qdtext_char(ch: str) -> bool:
    code = ord(ch)
    return (
        ch in "\t "
        or ch == "!"
        or 0x23 <= code <= 0x5B
        or 0x5D <= code <= 0x7E
        or 0x80 <= code <= 0xFF
    )


def _quoted_pair_char(ch: str) -> bool:
    code = ord(ch)
    return ch in "\t " or 0x21 <= code <= 0x7E or 0x80 <= code <= 0xFF


def _parse_quoted_string(value: str, pos: int) -> tuple[str, int] | None:
    """Parse one RFC 9110 quoted-string at pos, returning its unescaped value."""
    if pos >= len(value) or value[pos] != '"':
        return None
    pos += 1
    out: list[str] = []
    while pos < len(value):
        ch = value[pos]
        if ch == '"':
            return "".join(out), pos + 1
        if ch == "\\":
            pos += 1
            if pos >= len(value) or not _quoted_pair_char(value[pos]):
                return None
            out.append(value[pos])
            pos += 1
            continue
        if not _qdtext_char(ch):
            return None
        out.append(ch)
        pos += 1
    return None


def parse_media_type(value: str) -> MediaType | None:
    """Parse the exact HTTP media-type grammar, or return None when invalid.

    Parameters are semicolon-delimited name/value pairs. Whitespace around the
    semicolon is OWS, but the parameter production itself admits no whitespace
    around ``=``. Empty parameter positions are part of the RFC grammar;
    malformed non-empty positions are not skippable because parameters can
    carry the charset that decides representation decoding.
    """
    text = value.strip(" \t")
    type_part, slash, rest = text.partition("/")
    if not slash or not _is_token(type_part):
        return None
    pos = 0
    while pos < len(rest) and rest[pos] not in "; \t":
        pos += 1
    subtype = rest[:pos]
    if not _is_token(subtype):
        return None
    parameters: list[tuple[str, str]] = []
    while pos < len(rest):
        while pos < len(rest) and rest[pos] in " \t":
            pos += 1
        if pos >= len(rest):
            # Trailing OWS was removed above as message-level whitespace;
            # interior OWS must introduce another parameter separator.
            return None
        if rest[pos] != ";":
            return None
        pos += 1
        while pos < len(rest) and rest[pos] in " \t":
            pos += 1
        if pos >= len(rest) or rest[pos] == ";":
            # parameters = *( OWS ";" OWS [ parameter ] )
            continue
        name_start = pos
        while pos < len(rest) and rest[pos] not in "=; \t":
            pos += 1
        name = rest[name_start:pos]
        if not _is_token(name) or pos >= len(rest) or rest[pos] != "=":
            return None
        pos += 1
        if pos < len(rest) and rest[pos] == '"':
            parsed = _parse_quoted_string(rest, pos)
            if parsed is None:
                return None
            parameter_value, pos = parsed
        else:
            value_start = pos
            while pos < len(rest) and rest[pos] not in "; \t":
                pos += 1
            parameter_value = rest[value_start:pos]
            if not _is_token(parameter_value):
                return None
        parameters.append((name.casefold(), parameter_value))
    return MediaType(type_part.casefold(), subtype.casefold(), tuple(parameters))


def split_comma_quoted(value: str) -> list[str]:
    """Split at commas outside double-quoted spans, preserving item text."""
    parts: list[str] = []
    part: list[str] = []
    quoted = False
    escaped = False
    for ch in value:
        if escaped:
            part.append(ch)
            escaped = False
            continue
        if quoted and ch == "\\":
            part.append(ch)
            escaped = True
            continue
        if ch == '"':
            part.append(ch)
            quoted = not quoted
            continue
        if ch == "," and not quoted:
            parts.append("".join(part).strip(" \t"))
            part = []
            continue
        part.append(ch)
    parts.append("".join(part).strip(" \t"))
    return parts


def charset_parameters(media: MediaType) -> tuple[str | None, bool]:
    """Return (charset, conflict), matching parameter names case-insensitively."""
    values = [value for name, value in media.parameters if name == "charset"]
    if not values:
        return None, False
    first = values[0]
    return first, any(value.casefold() != first.casefold() for value in values[1:])
