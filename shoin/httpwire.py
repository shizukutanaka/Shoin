"""Shared exact-wire helpers for HTTP header fields."""

from __future__ import annotations

import re
from collections.abc import Iterable

_OBS_FOLD_RE = re.compile(r"\r?\n[ \t]+")
_CONNECTION_OPTION_RE = re.compile(r"\A[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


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
