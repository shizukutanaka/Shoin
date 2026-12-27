"""Source ingestion: text extraction for files and URLs with SSRF guards.

All extraction is local; URL fetch is the only network path and is restricted
to public http(s) hosts.
"""

from __future__ import annotations

import csv
import hashlib
import html
import http.client
import io
import ipaddress
import multiprocessing
import os
import re
import socket
import ssl
import tempfile
import threading
import urllib.parse
import zipfile
import zlib
from bisect import bisect_right
from collections import Counter, deque
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast
from xml.etree import ElementTree as ET

from .archive import ArchiveError, _related, extract_archive
from .config import (
    MAX_EXTRACT_CHARS,
    MAX_PDF_PAGES,
    MAX_UPLOAD_BYTES,
    URL_MAX_REDIRECTS,
    URL_TIMEOUT_SEC,
    VERSION,
    redact_url_credentials,
)
from .httpwire import (
    MediaType,
    charset_parameters,
    connection_field_is_malformed,
    connection_options,
    is_http_token,
    parse_media_type,
    split_comma_quoted,
)
from .ocr import OCRError, scan

_EXT_KIND = {
    ".txt": "txt",
    ".csv": "csv",
    ".md": "md",
    ".markdown": "md",
    ".html": "html",
    ".htm": "html",
    ".pdf": "pdf",
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".docx": "docx",
    ".pptx": "pptx",
    ".xlsx": "xlsx",
    ".epub": "epub",
    ".vtt": "vtt",
}

_BLOCK_TAGS = frozenset(
    "p div br li ul ol h1 h2 h3 h4 h5 h6"
    " tr td th table caption thead tbody tfoot"
    " section article header aside main"
    " blockquote pre dd dt dl figure figcaption".split()
)
_HEADING_TAGS = frozenset(("h1", "h2", "h3", "h4", "h5", "h6"))

# Boilerplate chrome whose text is navigation chrome, not document content:
# menus, cookie/related-link lists, and page footers get chunked, embedded,
# and cited as if they were part of the source — the classic noise trafilatura
# / readability-style extraction removes before retrieval. Skipping is done at
# the parser level via _skip_depth, and _SKIP_TAG_BALANCE below neutralizes an
# unclosed opener so a malformed <nav> can't swallow the rest of the page.
# <header>/<aside> deliberately stay: articles use them for lead paragraphs
# and substantive sidebars, not just boilerplate.
_BOILERPLATE_TAGS = frozenset("nav footer form".split())


class IngestError(Exception):
    """Ingestion failure with a stable error code (spec: error code scheme)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Extracted:
    kind: str
    title: str
    text: str
    origin: str
    sha256: str
    # Pages skipped during native extraction or OCR (PDF only). Surfaced so the ingest
    # caller can warn: the graceful per-page fallback means a corrupt page's
    # content silently vanishes from the index without this signal.
    pages_failed: int = 0
    sections: tuple[tuple[str, str], ...] = ()


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_size(data: bytes) -> None:
    if len(data) > MAX_UPLOAD_BYTES:
        raise IngestError(
            "INGEST_FILE_TOO_LARGE",
            f"source exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)}MB limit",
        )


def _decode(data: bytes, charset: str | None = None) -> str:
    candidates = []
    if charset:
        candidates.append(charset)
    # BOM detection: cp932 accepts any byte sequence so it would silently produce
    # mojibake for UTF-16/32 content. Detect BOM-prefixed content explicitly before
    # the cp932 fallback so the correct codec is used. UTF-32 MUST be checked before
    # UTF-16: the UTF-32 LE BOM (FF FE 00 00) begins with the UTF-16 LE BOM (FF FE),
    # so a 2-byte-first test misdetects UTF-32 LE as UTF-16 and decodes every
    # character interleaved with a null (Unicode BOM FAQ's documented ambiguity),
    # and the UTF-32 BE BOM (00 00 FE FF) is missed entirely and falls to cp932
    # garbage. Longest BOM first is the correct precedence.
    if data[:4] in (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"):
        candidates.append("utf-32")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        candidates.append("utf-16")
    # v0.2.673: BOM-less UTF-16/32 — a wide encoding saved without its
    # signature leaks NUL bytes in a fixed position pattern (every other
    # byte for UTF-16, three of four for UTF-32, on the side opposite the
    # payload). utf-8 would decode UTF-16 ASCII text as alternating NULs
    # (readable only after the post-strip) and cp932 would decode UTF-16
    # CJK as mojibake — guess the wide codec from the dominant NUL side
    # BEFORE the lossy fallbacks. Honored only without an explicit
    # charset declaration. Longest-unit first, mirroring the BOM order.
    if not charset:
        sample = data[:4096]
        quads = len(sample) // 4
        if quads >= 8:
            nul4 = [
                sum(1 for i in range(r, len(sample), 4) if sample[i] == 0)
                / quads
                for r in range(4)
            ]
            if (
                nul4[0] < 0.05
                and nul4[1] > 0.25
                and nul4[2] > 0.25
                and nul4[3] > 0.25
            ):
                candidates.append("utf-32-le")
            elif (
                nul4[3] < 0.05
                and nul4[0] > 0.25
                and nul4[1] > 0.25
                and nul4[2] > 0.25
            ):
                candidates.append("utf-32-be")
        pairs = len(sample) // 2
        if pairs >= 4:
            nul_even = sum(
                1 for i in range(0, len(sample), 2) if sample[i] == 0
            ) / pairs
            nul_odd = sum(
                1 for i in range(1, len(sample), 2) if sample[i] == 0
            ) / pairs
            if nul_odd > 0.08 and nul_even < 0.05:
                candidates.append("utf-16-le")
            elif nul_even > 0.08 and nul_odd < 0.05:
                candidates.append("utf-16-be")
    # utf-8-sig handles plain UTF-8 and BOM-prefixed UTF-8 (Windows Notepad);
    # cp932 covers Shift-JIS, the dominant legacy encoding for Japanese content.
    candidates.extend(["utf-8-sig", "cp932"])
    text = ""
    for enc in candidates:
        try:
            text = data.decode(enc)
            break
        except (ValueError, LookupError):
            # UnicodeDecodeError is a ValueError subclass; the plain-ValueError
            # branch covers malformed codec names — a charset parameter with an
            # embedded NUL (reachable via a hostile server's Content-Type
            # header) raises ValueError("embedded null character"), not the
            # LookupError an unknown-but-wellformed name raises.
            continue
    else:
        text = data.decode("utf-8", errors="replace")
    # v0.2.673: binary guard — utf-8/cp932 plus errors="replace" mean EVERY
    # byte stream decodes to *something*, so binary content indexed as
    # mojibake chunks (replacement chars, C0/C1 control runs) that wasted
    # the chunk budget and poisoned BM25. The signature is replacement +
    # control density; \n\r\t are legit text controls and real binary is
    # far denser than 20%. Checked on the first 4K decoded chars — magic
    # headers live at the head.
    probe = text[:4096]
    if probe:
        noise = sum(
            1
            for ch in probe
            if ch == "\ufffd"
            or (ord(ch) < 32 and ch not in "\n\r\t")
            or 127 <= ord(ch) <= 159
        )
        if noise / len(probe) > 0.20:
            raise IngestError(
                "INGEST_BINARY",
                "content appears to be binary"
                " (replacement/control characters exceed 20%)",
            )
    return text


class _HTMLText(HTMLParser):
    """Minimal stdlib HTML -> text extractor (skips script/style and boilerplate, keeps blocks)."""

    # Remove "title" from Python's RCDATA_CONTENT_ELEMENTS so the tokenizer does
    # not enter raw-text mode on <title> — otherwise </noscript> (or any other tag)
    # inside an unclosed <title> is consumed as text rather than fired as a closing
    # tag, leaving _skip_depth permanently > 0 and silently swallowing the body.
    # typeshed marks this attribute Final for internal-implementation-detail reasons;
    # HTMLParser itself does not enforce that at runtime, and this override is the
    # documented, tested mechanism for the <title> raw-text fix above.
    RCDATA_CONTENT_ELEMENTS = ("textarea",)  # type: ignore[misc]

    def __init__(
        self, image_text: Callable[[str], str] | None = None, *,
        keep_headings: bool = False, keep_table_rows: bool = False,
    ) -> None:
        super().__init__(convert_charrefs=True)
        self._image_text = image_text
        self._keep_headings = keep_headings
        self._keep_table_rows = keep_table_rows
        self._heading: tuple[int, int] | None = None
        self._table_depth = 0
        self._row_cells: list[int] | None = None
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        # Open skip elements by name, innermost last. A bare counter can't
        # tell which element a stray endtag refers to: </nav> must not close
        # an enclosing <noscript>, and </footer> must not pop a <form>.
        self._skip_stack: list[str] = []
        self._in_title = False
        self._saw_head = False
        self._ruby_depth = 0
        self._ruby_annotation: tuple[int, str] | None = None

    @property
    def _skip_depth(self) -> int:
        return len(self._skip_stack)

    def _block_break(self, tag: str, *, opening: bool) -> None:
        if not self._skip_depth:
            if tag == "br" and self._ruby_annotation is not None:
                return
            if tag != "br":
                self.finish_heading()
                self._ruby_depth = 0
                self._ruby_annotation = None
            if self._keep_table_rows:
                self._table_boundary(tag, opening=opening)
        self.parts.append("\n")

    def finish_heading(self) -> None:
        if self._heading is not None:
            start, level = self._heading
            title = " ".join("".join(self.parts[start:]).split())
            self.parts[start:] = [f"{'#' * level} {title}"] if title else []
            self._heading = None

    def finish_table_row(self) -> None:
        if self._row_cells:
            starts = self._row_cells
            ends = [*starts[1:], len(self.parts)]
            cells = [
                " ".join("".join(self.parts[start:end]).split())
                for start, end in zip(starts, ends, strict=True)
            ]
            row = " | ".join(cell for cell in cells if cell)
            self.parts[starts[0]:] = [row] if row else []
        self._row_cells = None

    def _table_boundary(self, tag: str, *, opening: bool) -> None:
        if tag == "table":
            if opening:
                self._row_cells = None
                self._table_depth += 1
            elif self._table_depth:
                self.finish_table_row()
                self._table_depth -= 1
        elif self._table_depth == 1:
            if tag in ("tr", "thead", "tbody", "tfoot"):
                self.finish_table_row()
                if opening and tag == "tr":
                    self._row_cells = []
            elif opening and self._row_cells is not None:
                if tag in ("td", "th"):
                    self._row_cells.append(len(self.parts))
                elif tag in _HEADING_TAGS or tag == "pre":
                    self._row_cells = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript", "template") or tag in _BOILERPLATE_TAGS:
            self._skip_stack.append(tag)
        elif tag == "ruby" and not self._skip_depth:
            self._ruby_depth += 1
        elif tag in ("rt", "rp") and self._ruby_depth and not self._skip_depth:
            if self._ruby_annotation is None or self._ruby_annotation[0] == self._ruby_depth:
                self._ruby_annotation = (self._ruby_depth, tag)
        elif tag == "title" and not self._skip_depth:
            self._in_title = True
        elif tag == "head":
            self._saw_head = True
        elif (
            tag == "img" and self._image_text is not None and not self._skip_depth
            and not self._in_title and self._ruby_annotation is None
        ):
            attributes = dict(attrs)
            source = attributes.get("src")
            if source and "hidden" not in attributes:
                text = self._image_text(source)
                if text:
                    self.parts.extend(("\n", text, "\n"))
        elif tag in _BLOCK_TAGS:
            if self._in_title:
                self._in_title = False  # implicit close: block content can't appear inside <title>
            self._block_break(tag, opening=True)
            if self._keep_headings and not self._skip_depth and tag in _HEADING_TAGS:
                self._heading = (len(self.parts), int(tag[1]))
        elif tag in ("body", "html") and self._in_title:
            self._in_title = False  # structural tag implies <title> was never properly closed

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "template") or tag in _BOILERPLATE_TAGS:
            # Pop through the matching opener, DOM-style: an endtag closes
            # its element plus anything implicitly nested inside it; a stray
            # endtag for a tag that isn't open is ignored entirely.
            if tag in self._skip_stack:
                while self._skip_stack.pop() != tag:
                    pass
        elif tag == "ruby" and self._ruby_depth and not self._skip_depth:
            if self._ruby_annotation is not None and self._ruby_annotation[0] == self._ruby_depth:
                self._ruby_annotation = None
            self._ruby_depth -= 1
        elif tag in ("rt", "rp") and not self._skip_depth:
            if self._ruby_annotation == (self._ruby_depth, tag):
                self._ruby_annotation = None
        elif tag == "title":
            self._in_title = False
        elif tag == "head" and self._saw_head:
            # An unclosed <noscript>/<script>/<style> in <head> must not leak into
            # <body> and swallow all body text.  Reset both guards at </head> so
            # malformed markup like <noscript>fallback</head><body>Content</body>
            # still extracts "Content" rather than raising INGEST_EMPTY. Gated on
            # a real <head> opener: a stray </head> inside some other unclosed
            # element would otherwise zero the skip depth mid-element and leak
            # the rest of its text.
            self._skip_stack.clear()
            if self._in_title:
                self._in_title = False  # </head> without </title> implicitly closes the title
        elif tag in _BLOCK_TAGS:
            self._block_break(tag, opening=False)

    def handle_data(self, data: str) -> None:
        if self._skip_depth or self._ruby_annotation is not None:
            return
        if self._in_title:
            self.title_parts.append(data)
        else:
            self.parts.append(data)


_SKIP_TAG_BALANCE = (
    # (open regex, close regex, tag name). script/style are deliberately
    # excluded: an unclosed <script>/<style> legitimately swallows the rest
    # of the document per real browser tokenizer behavior (they're CDATA
    # content elements), so that's not a defect to neutralize. noscript and
    # template are NOT CDATA elements — an unclosed or mismatched-closer one
    # (e.g. a typo'd </noscript-analytics> from a broken analytics snippet)
    # is purely an artifact of this module's own balanced-counter _skip_depth
    # tracking having no recovery path, unlike <head> (which already resets
    # _skip_depth at </head>, v0.2.40) — this covers the same class of bug
    # when it happens inside <body> instead.
    (re.compile(r"<noscript\b", re.I), re.compile(r"</noscript\s*>", re.I), "noscript"),
    (re.compile(r"<template\b", re.I), re.compile(r"</template\s*>", re.I), "template"),
    # nav/footer/form are now skip-depth elements too (v0.2.256): an unclosed
    # one would swallow the entire rest of the document, which is strictly
    # worse than keeping its boilerplate text — the closer injection below
    # degrades to the old keep-the-text behavior for malformed markup.
    (re.compile(r"<nav\b", re.I), re.compile(r"</nav\s*>", re.I), "nav"),
    (re.compile(r"<footer\b", re.I), re.compile(r"</footer\s*>", re.I), "footer"),
    (re.compile(r"<form\b", re.I), re.compile(r"</form\s*>", re.I), "form"),
)


def _outside_tag(html: str, pos: int) -> bool:
    """True when pos is not inside a '<...>' tag region.

    Regexes see tag-like text inside attribute values or malformed markup
    (e.g. the "</nav" of "<a title='x'</nav>"), but HTMLParser never fires
    such matches — they are attribute junk, not tags. Neutralization pairing
    must ignore them or it simulates a different document than the parser
    will see. A bare "<" only opens a tag when followed by a tag-start char
    (ASCII letter, "/", "!", "?" — matching HTMLParser's tagfind); "< 2",
    "<3", or a non-ASCII letter like "<テ" is literal text — so the scan
    walks back to the most recent *valid* opener before comparing ">"s.
    """
    lt = html.rfind("<", 0, pos)
    while lt != -1:
        nxt = html[lt + 1 : lt + 2]
        if nxt and ((nxt.isascii() and nxt.isalpha()) or nxt in "/!?"):
            break
        lt = html.rfind("<", 0, lt)
    if lt == -1:
        return True
    return lt <= html.rfind(">", 0, pos)


def _comment_spans(html: str) -> list[tuple[int, int]]:
    """Return (start, end) spans of <!--...--> comments.

    A "<!--" inside a tag's attribute region is attribute text, not a
    comment opener, so openers are filtered; a "-->" once inside a comment
    closes it regardless of tags. An unclosed comment runs to end-of-
    document, matching HTMLParser's buffering behavior.
    """
    spans: list[tuple[int, int]] = []
    start = -1
    for m in re.finditer(r"<!--|-->", html):
        if start == -1:
            # A "<!--" inside a tag's attribute region is attribute text,
            # not a comment opener — keep the parser-aligned filter on it.
            if m.group() == "<!--" and _outside_tag(html, m.start()):
                start = m.start()
        else:
            # Inside a comment the first "-->" is the closer at parse
            # level — comment content is CDATA-ish and does not respect
            # tag boundaries, so no outside-tag filter applies here.
            if m.group() == "-->":
                spans.append((start, m.end()))
                start = -1
    if start != -1:
        spans.append((start, len(html)))
    return spans


def _live(html: str, pos: int, spans: list[tuple[int, int]]) -> bool:
    """True when pos fires as markup — outside tags and outside comments."""
    if not _outside_tag(html, pos):
        return False
    previous = bisect_right(spans, (pos, len(html))) - 1
    return previous < 0 or pos >= spans[previous][1]


def html_to_text(
    html: str, *, image_text: Callable[[str], str] | None = None,
    keep_headings: bool = False, keep_table_rows: bool = False,
) -> tuple[str, str]:
    """Return (title, text) extracted from an HTML document."""
    # An unclosed <!-- comment causes stdlib html.parser.HTMLParser to buffer
    # everything from "<!--" through end-of-document and flush it as one
    # comment payload on close() (verified against the stdlib directly) —
    # _HTMLText has no handle_comment override, so that payload, and every
    # real tag/text node inside it, is silently discarded with no error and
    # no INGEST_EMPTY signal (text before the dangling "<!--" already made it
    # through). A truncated network fetch or one forgotten "-->" would
    # otherwise drop the rest of the document with zero indication anything
    # was lost. Neutralize a genuinely unbalanced "<!--" by closing it
    # immediately (an empty comment) so real content after it still parses.
    # Every "<!--" that never sees a "-->" before the next "<!--" or EOF is an
    # unclosed comment — neutralize EACH of them (right-to-left so earlier
    # offsets stay valid). Closing only the LAST one leaves an earlier open to
    # swallow everything up to the injected comment's own "-->".
    opens = [m.start() for m in re.finditer(r"<!--", html) if _outside_tag(html, m.start())]
    for i in range(len(opens) - 1, -1, -1):
        pos = opens[i]
        end = opens[i + 1] if i + 1 < len(opens) else len(html)
        # The first "-->" after an opener is its closer at parse level —
        # comment content does not respect tag regions, so no outside-tag
        # filter applies (an "<!--" open inside a tag can't exist here:
        # such candidates were already excluded from `opens`).
        closed = re.search(r"-->", html[pos + 4 : end]) is not None
        if not closed:
            html = html[:pos] + "<!---->" + html[pos + 4 :]
    # Same neutralization technique for an unbalanced <noscript>/<template>:
    # find the last unmatched opening tag and inject a synthetic closer
    # immediately after it (converting it to an empty, already-closed
    # element), so _skip_depth doesn't stay elevated for the rest of the
    # document and swallow all subsequent body content.
    for open_re, close_re, tag in _SKIP_TAG_BALANCE:
        # Pair opens/closes in document order with a stack: closer injection
        # must target the *unmatched* opener. Putting all missing closers
        # after the LAST opener breaks when an earlier open was left unclosed
        # but the last one is properly paired — the injected closer converts
        # the well-formed element into an empty one and its boilerplate text
        # leaks into the output.
        spans = _comment_spans(html)
        events = sorted(
            [(m.end(), True) for m in open_re.finditer(html) if _live(html, m.start(), spans)]
            + [(m.end(), False) for m in close_re.finditer(html) if _live(html, m.start(), spans)]
        )
        unmatched: list[int] = []
        for end, is_open in events:
            if is_open:
                unmatched.append(end)
            elif unmatched:
                unmatched.pop()
        # Insert right-to-left so earlier offsets stay valid.
        for end in reversed(unmatched):
            gt = html.find(">", end)
            if gt != -1:
                # One injected closer per unmatched open so the skip-depth
                # counter returns to zero rather than staying elevated for
                # the rest of the document.
                html = html[: gt + 1] + f"</{tag}>" + html[gt + 1 :]
    parser = _HTMLText(image_text, keep_headings=keep_headings, keep_table_rows=keep_table_rows)
    parser.feed(html)
    parser.finish_heading()
    parser.finish_table_row()
    raw = "".join(parser.parts)
    lines = [ln.strip() for ln in raw.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    return "".join(parser.title_parts).strip(), text


_PDF_SOFT_HYPHEN = re.compile(r"(?<=\w)\u00ad[ \t]*\r?\n[ \t]*(?=\w)|\u00ad")
_PDF_PAGE_LABEL = re.compile(
    r"(?:(.*?\|)\s*)?(?:page\s+)?([0-9０-９]+)"
    r"(?:\s*(?:of|[/／])\s*([0-9０-９]+))?(?:\s*ページ)?", re.I
)


def _pdf_page_text(page: Any) -> tuple[str, str, str, bool]:
    first: list[tuple[str, float | None]] = []
    last: deque[tuple[str, float | None]] = deque(maxlen=2)
    inline_image = [False]

    def visit_operator(operator: bytes, _args: object, _cm: object, _tm: object) -> None:
        if operator == b"INLINE IMAGE":
            inline_image[0] = True

    def visit(text: str, cm: list[float], tm: list[float], _font: object, _size: object) -> None:
        text = text.strip()
        if not text:
            return
        y = None
        if cm[1] == cm[2] == tm[1] == tm[2] == 0 and cm[3] > 0 and tm[3] > 0:
            y = tm[5] * cm[3] + cm[5]
        row = (text, y)
        if len(first) < 2:
            first.append(row)
        last.append(row)

    raw: str = page.extract_text(visitor_text=visit, visitor_operand_before=visit_operator) or ""
    has_inline_image = inline_image[0]
    text = raw.strip()
    if not first:
        return raw, "", "", has_inline_image
    try:
        if page.rotation != 0:
            return raw, "", "", has_inline_image
        low, high = float(page.cropbox.bottom), float(page.cropbox.top)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return raw, "", "", has_inline_image
    margin = min(36.0, (high - low) / 20)
    if margin <= 0:
        return raw, "", "", has_inline_image
    if len(first) == 1:
        fragment, y = first[0]
        if text == fragment and len(text) <= 120 and y is not None and low <= y <= low + margin:
            return raw, "", text, has_inline_image
    if len(first) < 2 or text.count("\n") < 2:
        return raw, "", "", has_inline_image

    def candidate(
        line: str, row: tuple[str, float | None], neighbor: tuple[str, float | None], *, top: bool,
    ) -> str:
        fragment, y = row
        _, body_y = neighbor
        line = line.strip()
        if (not line or len(line) > 120 or line != fragment or y is None or body_y is None
                or not low + margin < body_y < high - margin):
            return ""
        if top:
            return line if high - margin <= y <= high and y - body_y >= 24 else ""
        return line if low <= y <= low + margin and body_y - y >= 24 else ""

    return (
        raw,
        candidate(text.partition("\n")[0], first[0], first[1], top=True),
        candidate(text.rpartition("\n")[2], last[-1], last[0], top=False),
        has_inline_image,
    )


def _pdf_footer_key(text: str, number: int, total: int) -> tuple[str, bool]:
    label = _PDF_PAGE_LABEL.fullmatch(text)
    if label and int(label[2]) == number and (label[3] is None or int(label[3]) == total):
        return (label[1] or "", True)
    return text, False


def _pdf_has_image_xobject(page: Any) -> bool:
    from pypdf.errors import PdfReadError

    pending = [page]
    seen: set[int] = set()
    try:
        while pending:
            resources = pending.pop().get("/Resources")
            if resources is None:
                continue
            xobjects = resources.get_object().get("/XObject")
            if xobjects is None:
                continue
            for ref in xobjects.get_object().values():
                obj = ref.get_object()
                subtype = obj.get("/Subtype")
                if subtype == "/Image":
                    return True
                if subtype == "/Form" and id(obj) not in seen:
                    seen.add(id(obj))
                    pending.append(obj)
        return False
    except (
        AttributeError, IndexError, KeyError, PdfReadError, RecursionError, TypeError, ValueError,
    ):
        return False


_PDF_PARALLEL_MIN_PAGES = 1000
_PDF_PARALLEL_RANGE_CHARS = 4 * 1024 * 1024
_PDF_POOL_LOCK = threading.Lock()


def _pdf_read_range(
    args: tuple[str, int, int, int],
) -> list[tuple[str, str, str, bool]] | None:
    from pypdf import PdfReader

    path, start, end, total = args
    with open(path, "rb") as stream, PdfReader(stream) as reader:
        pages = reader.pages
        rows = []
        chars = 0
        for i in range(start, end):
            page = pages[i]
            raw, header, footer, image = _pdf_page_text(page)
            chars += len(raw)
            if chars > min(MAX_EXTRACT_CHARS, _PDF_PARALLEL_RANGE_CHARS):
                return None
            if (
                footer and raw.strip() == footer
                and _pdf_footer_key(footer, i + 1, total) == ("", True)
            ):
                image = image or _pdf_has_image_xobject(page)
            rows.append((raw, header, footer, image))
        return rows


def _pdf_read_parallel(
    data: bytes, pages: int, workers: int,
) -> list[tuple[str, str, str, bool]] | None:
    if not _PDF_POOL_LOCK.acquire(blocking=False):
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="shoin-pdf-") as directory:
            path = Path(directory) / "document.pdf"
            path.write_bytes(data)
            width = (pages + workers - 1) // workers
            jobs = [
                (str(path), start, min(start + width, pages), pages)
                for start in range(0, pages, width)
            ]
            with ProcessPoolExecutor(
                max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
            ) as pool:
                pending = [pool.submit(_pdf_read_range, job) for job in jobs]
                rows = []
                chars = 0
                for future in pending:
                    if future.exception() is not None:
                        return None
                    part = future.result()
                    if part is None:
                        return None
                    chars += sum(len(row[0]) for row in part)
                    if chars > MAX_EXTRACT_CHARS:
                        return None
                    rows.extend(part)
                return rows
    except (OSError, RuntimeError, ValueError):
        # Re-read serially to retain the original parse errors and per-page recovery.
        return None
    finally:
        _PDF_POOL_LOCK.release()


def pdf_to_text(data: bytes) -> tuple[str, int]:
    """Extract native PDF text and count unreadable pages, without running OCR."""
    pages, failed, _ = _pdf_pages(data)
    return "\n\n".join(text for _, text in pages if text), failed


def _pdf_pages(data: bytes) -> tuple[list[tuple[int, str]], int, list[int]]:
    """Extract text per page, tolerating per-page failures.

    Discretionary hyphens are removed within each page; hard hyphens remain.

    Returns (numbered page text, n_failed_pages): pages whose extract_text() raised are
    dropped — a malformed content stream on one page must not discard the
    rest — but the caller learns HOW MANY were lost so it can warn instead
    of silently indexing a partial document. Also return page numbers for
    raster pages whose only native text is their bottom-margin page label."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise IngestError(
            "INGEST_PDF_SUPPORT_MISSING",
            "pypdf is not installed; install with: pip install pypdf",
        ) from exc
    try:
        reader = PdfReader(BytesIO(data))
    except Exception as exc:
        raise IngestError("INGEST_PARSE_FAILED", f"PDF parse failed: {exc}") from exc
    # Extract each page independently: a malformed content stream, bad font,
    # or corrupt xref entry on ONE page (a real pypdf failure mode) must not
    # discard every other page's perfectly good text — matches the project's
    # own graceful-degradation principle (CLAUDE.md: "Studio outputs have
    # fallback text... History_messages() survives malformed chats"), already
    # applied the same way to per-batch embedding failures in pipeline.py.
    # Iterate by index: pypdf resolves page objects lazily, so `pages[i]` itself
    # can raise (corrupt xref entry) before extract_text() is ever reached —
    # an iterator would abort the whole document on that page instead of
    # skipping it. Enumerating the sequence at all is the document-level
    # failure case and maps to the same parse error as construction.
    try:
        page_seq = reader.pages
        n_pages = len(page_seq)
    except Exception as exc:
        raise IngestError("INGEST_PARSE_FAILED", f"PDF page list failed: {exc}") from exc
    # v0.2.716: bound what extraction produces, not just the file — the
    # 10MB upload cap says nothing about a page object costing ~200 bytes
    # but one extract_text() call each (a crafted file holds tens of
    # thousands of pages of CPU) or about flate-compressed content
    # streams inflating extracted text ~100x past the file size. Reject
    # like the byte cap does: INGEST_FILE_TOO_LARGE is the shared "input
    # exceeds ingest limits" code.
    if n_pages > MAX_PDF_PAGES:
        raise IngestError(
            "INGEST_FILE_TOO_LARGE",
            f"PDF has {n_pages} pages (max {MAX_PDF_PAGES})",
        )
    pages: list[tuple[int, str, str, tuple[str, bool]]] = []
    numbered_scans: list[int] = []
    n_failed = 0
    total = 0
    parallel = None
    if n_pages >= _PDF_PARALLEL_MIN_PAGES and not reader.is_encrypted:
        workers = min(4, (os.cpu_count() or 1) - 1)
        if workers > 1:
            parallel = _pdf_read_parallel(data, n_pages, workers)
    for i in range(n_pages):
        if parallel is None:
            try:
                page = page_seq[i]
                raw, header, footer_line, inline_image = _pdf_page_text(page)
            except Exception:
                n_failed += 1
                continue
        else:
            raw, header, footer_line, inline_image = parallel[i]
        total += len(raw)
        if total > MAX_EXTRACT_CHARS:
            raise IngestError(
                "INGEST_FILE_TOO_LARGE",
                "extracted PDF text exceeds"
                f" {MAX_EXTRACT_CHARS // (1024 * 1024)}MB limit",
            )
        text = raw.strip()
        footer = _pdf_footer_key(footer_line, i + 1, n_pages)
        if footer_line and text == footer_line:
            if footer == ("", True) and (
                inline_image or (parallel is None and _pdf_has_image_xobject(page))
            ):
                numbered_scans.append(i + 1)
            footer = ("", False)
        pages.append((i + 1, text, header, footer))
    min_repeat = max(4, (n_pages * 3 + 3) // 4)
    headers = Counter(header for _, _, header, _ in pages if header)
    footers = Counter(footer for _, _, _, footer in pages if footer != ("", False))
    cleaned = []
    for number, text, header, footer in pages:
        had_text = bool(text)
        if headers[header] >= min_repeat:
            text = text.partition("\n")[2]
        if footers[footer] >= min_repeat:
            text = text.rpartition("\n")[0]
        text = _PDF_SOFT_HYPHEN.sub("", text).strip()
        if text or not had_text:
            cleaned.append((number, text))
    return cleaned, n_failed, numbered_scans


def _ocr_sections(
    data: bytes, kind: str,
) -> tuple[tuple[tuple[str, str], ...], int]:
    if kind != "pdf":
        text = scan(data, kind).get(1, "")
        return ((("Page 1 (OCR)", text),) if text else ()), 0
    pages, failed, numbered_scans = _pdf_pages(data)
    targets = [number for number, text in pages if not text] + numbered_scans
    if not targets:
        return tuple((f"Page {number}", text) for number, text in pages), failed
    try:
        scanned = scan(data, kind, pages=targets)
    except OCRError:
        if not any(text for _, text in pages):
            raise
        scanned = {}
    failed += len(targets) - len(scanned)
    return tuple(
        (f"Page {number} (OCR)", scanned[number]) if number in scanned
        else (f"Page {number}", text)
        for number, text in pages if text or number in scanned
    ), failed


# --- SSRF guard -----------------------------------------------------------

# RFC 6598 shared address space (100.64.0.0/10, carrier-grade NAT).
# ipaddress.is_private does not include this range, so it must be named
# explicitly or CGNAT addresses pass the public-address check below.
_SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")

# Port Control Protocol anycast address (192.0.0.9/32, RFC 7723).
# ipaddress reports it as global (is_private/is_reserved are both False), so
# the address must be named explicitly or protocol-signaling endpoints pass
# the check below.
_PCP_ANYCAST_V4 = ipaddress.ip_network("192.0.0.9/32")

# TURN anycast address (192.0.0.10/32, RFC 8155). ipaddress reports it as
# global (is_private/is_reserved are both False), so the address must be
# named explicitly or protocol-signaling endpoints pass the check below.
_TURN_ANYCAST_V4 = ipaddress.ip_network("192.0.0.10/32")

# AS112-v4 range (192.31.196.0/24, RFC 7535). ipaddress reports these as
# global (is_private/is_reserved are both False), so the range must be named
# explicitly or sinkhole-service addresses pass the check below.
_AS112_V4 = ipaddress.ip_network("192.31.196.0/24")

# AMT range (192.52.193.0/24, RFC 7450). ipaddress reports these as global
# (is_private/is_reserved are both False), so the range must be named
# explicitly or multicast-tunneling addresses pass the check below.
_AMT_V4 = ipaddress.ip_network("192.52.193.0/24")

# AS112 direct delegation range (192.175.48.0/24, RFC 7534). ipaddress
# reports these as global (is_private/is_reserved are both False), so the
# range must be named explicitly or sinkhole-service addresses pass the
# check below.
_AS112_DIRECT_V4 = ipaddress.ip_network("192.175.48.0/24")

# Deprecated 6to4 relay anycast range (192.88.99.0/24, RFC 7526). ipaddress
# reports these as global (is_private/is_reserved are both False), so the
# range must be named explicitly or deprecated relay-anycast addresses pass
# the check below.
_SIXTO4_RELAY_ANYCAST_V4 = ipaddress.ip_network("192.88.99.0/24")

# Deprecated IPv6 site-local range (fec0::/10, RFC 3879). ipaddress reports
# these as global (is_private/is_reserved are both False), so the range must
# be named explicitly or site-local addresses pass the check below.
_SITE_LOCAL_V6 = ipaddress.ip_network("fec0::/10")

# IPv6 documentation range (3fff::/20, RFC 9637). ipaddress reports these as
# global (is_private/is_reserved are both False), so the range must be named
# explicitly or documentation-only addresses pass the check below.
_DOCUMENTATION_V6 = ipaddress.ip_network("3fff::/20")

# Port Control Protocol anycast address (2001:1::1/128, RFC 7723).
# ipaddress reports it as global (is_private/is_reserved are both False), so
# the address must be named explicitly or protocol-signaling endpoints pass
# the check below.
_PCP_ANYCAST_V6 = ipaddress.ip_network("2001:1::1/128")

# TURN anycast address (2001:1::2/128, RFC 8155). ipaddress reports it as
# global (is_private/is_reserved are both False), so the address must be
# named explicitly or protocol-signaling endpoints pass the check below.
_TURN_ANYCAST_V6 = ipaddress.ip_network("2001:1::2/128")

# AMT range (2001:3::/32, RFC 7450). ipaddress reports these as global
# (is_private/is_reserved are both False), so the range must be named
# explicitly or multicast-tunneling addresses pass the check below.
_AMT_V6 = ipaddress.ip_network("2001:3::/32")

# AS112-v6 range (2001:4:112::/48, RFC 7535). ipaddress reports these as
# global (is_private/is_reserved are both False), so the range must be named
# explicitly or sinkhole-service addresses pass the check below.
_AS112_V6 = ipaddress.ip_network("2001:4:112::/48")

# AS112 direct delegation range (2620:4f:8000::/48, RFC 7534). ipaddress
# reports these as global (is_private/is_reserved are both False), so the
# range must be named explicitly or sinkhole-service addresses pass the
# check below.
_AS112_DIRECT_V6 = ipaddress.ip_network("2620:4f:8000::/48")

# ORCHIDv2 range (2001:20::/28, RFC 7343). ipaddress reports these as global
# (is_private/is_reserved are both False), so the range must be named
# explicitly or cryptographic-identifier addresses pass the check below.
_ORCHID_V2 = ipaddress.ip_network("2001:20::/28")

# Drone Remote ID Protocol Entity Tags prefix (2001:30::/28, RFC 9374).
# ipaddress reports these as global (is_private/is_reserved are both False),
# so the range must be named explicitly or cryptographic-identifier
# addresses pass the check below.
_DET_V6 = ipaddress.ip_network("2001:30::/28")


def _validate_resolved(host: str) -> str:
    """Resolve a host, reject any non-public address, return one validated IP.

    The returned IP literal is what callers must connect to: resolving once and
    pinning the result closes the DNS-rebinding window between check and connect.
    """
    try:
        infos = socket.getaddrinfo(host, None)
    except UnicodeError as exc:
        # getaddrinfo raises UnicodeError (not gaierror) when the IDNA codec
        # rejects a label before resolution — an invalid-host input rejection,
        # not a DNS reachability failure, and never a raw 500-class escape.
        raise IngestError("INGEST_URL_BLOCKED", f"invalid host: {host!r}") from exc
    except socket.gaierror as exc:
        raise IngestError("INGEST_FETCH_FAILED", f"DNS resolution failed: {host}") from exc
    chosen = ""
    for info in infos:
        raw_addr = info[4][0]
        try:
            ip = ipaddress.ip_address(raw_addr)
        except ValueError as exc:
            # Zone-scoped link-local addresses (e.g. "fe80::1%eth0") are not
            # accepted by ip_address(). They are inherently non-public, so
            # reject them with the same error as other blocked addresses.
            raise IngestError(
                "INGEST_URL_BLOCKED",
                f"host resolves to non-public address: {raw_addr!r}",
            ) from exc
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
            or ip in _SHARED_ADDRESS_SPACE
            or ip in _PCP_ANYCAST_V4
            or ip in _TURN_ANYCAST_V4
            or ip in _AS112_V4
            or ip in _AMT_V4
            or ip in _AS112_DIRECT_V4
            or ip in _SIXTO4_RELAY_ANYCAST_V4
            or ip in _SITE_LOCAL_V6
            or ip in _DOCUMENTATION_V6
            or ip in _PCP_ANYCAST_V6
            or ip in _TURN_ANYCAST_V6
            or ip in _AMT_V6
            or ip in _AS112_V6
            or ip in _AS112_DIRECT_V6
            or ip in _ORCHID_V2
            or ip in _DET_V6
        ):
            raise IngestError("INGEST_URL_BLOCKED", f"host resolves to non-public address: {ip}")
        if not chosen:
            chosen = str(info[4][0])
    if not chosen:
        raise IngestError("INGEST_FETCH_FAILED", f"no address for host: {host}")
    return chosen


def validate_public_url(url: str) -> tuple[urllib.parse.SplitResult, str]:
    """Reject non-http(s) schemes and hosts resolving to non-public addresses.

    Returns (parsed_url, pinned_ip) so callers can connect to the validated IP
    directly without a second DNS lookup.
    """
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError as exc:
        # urlsplit validates bracketed hosts eagerly (e.g. "http://[::1"):
        # ValueError must not escape as a 500-class leak — map to the same
        # coded rejection as every other malformed URL (v0.2.45 defect class).
        raise IngestError("INGEST_URL_BLOCKED", f"invalid URL: {exc}") from exc
    if parsed.scheme not in ("http", "https"):
        raise IngestError("INGEST_URL_BLOCKED", f"scheme not allowed: {parsed.scheme!r}")
    if not parsed.hostname:
        raise IngestError("INGEST_URL_BLOCKED", "URL has no host")
    try:
        # .port is lazy: urlparse does not validate the port field until it is
        # accessed, so ':abc' / out-of-range / negative ports raise ValueError
        # here rather than mid-request (fetch_url reads .port outside its
        # IngestError handling — this is the same 400-vs-500 defect class as
        # the zone-scoped IPv6 fix, v0.2.45).
        _ = parsed.port
    except ValueError as exc:
        raise IngestError("INGEST_URL_BLOCKED", f"invalid port: {exc}") from exc
    pinned = _validate_resolved(parsed.hostname)
    return parsed, pinned


class _BareCRRejectingReader:
    """Readline proxy that rejects a bare CR in response protocol elements.

    The stdlib physically reads status and header lines only up to LF, then
    hands the accumulated bytes to email.parser — whose universal-newline
    treatment regards a lone CR as another line break. A single physical line
    can therefore be reinterpreted as several protocol fields, or the bytes of
    a malformed header-block terminator can consume the body while searching
    for LF. Neither layer can recover one unambiguous wire meaning once that
    divergence exists. HTTP itself does not permit a bare CR in these protocol
    elements, so fail closed before the email parser can reinterpret it. The
    check is active only while HTTPResponse.begin() reads the status line and
    header block; response body bytes are opaque content and may contain CR.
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
                    raise IngestError(
                        "INGEST_FETCH_FAILED",
                        "response protocol element contains a bare CR",
                    )
            if not line.endswith(b"\n"):
                raise IngestError(
                    "INGEST_FETCH_FAILED",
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


class _BareCRRejectingHTTPResponse(http.client.HTTPResponse):
    """HTTPResponse using the bare-CR guard while protocol elements are read."""

    def __init__(
        self,
        sock: socket.socket,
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


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection that connects to a pre-validated IP, not a fresh lookup."""

    response_class = _BareCRRejectingHTTPResponse

    def __init__(self, host: str, port: int, pinned_ip: str, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS variant: connect to the pinned IP but keep SNI/cert on the hostname."""

    response_class = _BareCRRejectingHTTPResponse

    def __init__(
        self,
        host: str,
        port: int,
        pinned_ip: str,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip
        self._ssl_context = context

    def connect(self) -> None:
        raw = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        try:
            self.sock = self._ssl_context.wrap_socket(
                raw, server_hostname=self.host
            )
        except Exception:
            # On handshake failure the SSLSocket may never take ownership of
            # the fd — close the raw socket so each failed TLS attempt does
            # not leak one fd.
            raw.close()
            raise


_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
# urljoin() treats every false-y netloc as absent. For these two malformed
# shapes that erases a semantic boundary instead of preserving it:
#   http:/path  — an explicit http(s) URI with no authority component
#   ///path     — a network-path reference whose authority is explicitly empty
# Both are hostless targets, but urljoin() would silently re-root them on the
# redirecting host. Detect them lexically before resolution; valid //host
# references are unaffected.
_REDIRECT_HTTP_NO_AUTHORITY_RE = re.compile(r"\Ahttps?:(?!//)", re.IGNORECASE)
_REDIRECT_EMPTY_AUTHORITY_RE = re.compile(
    r"\A(?:https?:)?//(?:[/?#]|\Z)", re.IGNORECASE
)


def _location_text(location: str) -> str:
    """Decode a Location header's wire bytes as UTF-8 when they are valid UTF-8.

    http.client exposes header bytes through Latin-1, which is lossless for the
    wire bytes but not the character interpretation web servers use when they
    emit a raw UTF-8 URL. Reversing that first decode preserves invalid or
    non-UTF-8 bytes exactly as before; valid UTF-8 is interpreted as the same
    Unicode URL a user could have entered directly, where the existing input
    policy then applies unchanged.
    """
    if any(ord(ch) > 0xFF for ch in location):
        return location
    wire = location.encode("latin-1")
    try:
        return wire.decode("utf-8")
    except UnicodeDecodeError:
        return location


_OBS_FOLD_RE = re.compile(r"\r?\n[ \t]+")


def _unfold_header_value(value: str) -> str:
    """Replace obsolete line folding with the space it denotes on the wire.

    Python's email-based header parser preserves a continuation as its line
    ending plus leading whitespace inside the value. RFC 9112 requires a
    recipient to reject obs-fold or replace it with whitespace before
    interpreting it; doing the latter here keeps the downstream singleton,
    list, and framing checks operating on the value the wire form denotes.
    http.client also accepts a bare LF as a line terminator (the RFC's
    recipient-side leniency), so the same continuation can arrive as LF plus
    whitespace. Neither CRLF nor LF can otherwise occur inside one parsed
    field value, so this rewrite is unambiguous at this layer.
    """
    return _OBS_FOLD_RE.sub(" ", value)


def _response_header_values(resp: http.client.HTTPResponse, name: str) -> list[str]:
    """Return repeated field lines separately when the real header map is present."""
    headers = getattr(resp, "headers", None)
    get_all = getattr(headers, "get_all", None) if headers is not None else None
    if callable(get_all):
        values = get_all(name)
        if values is not None:
            return [_unfold_header_value(str(value)) for value in values]
    value = resp.getheader(name)
    # Response test doubles commonly use an empty-string default for absence;
    # a real HTTPResponse is handled through get_all() above, so this fallback
    # cannot confuse that shim with a present empty field line.
    return [] if value is None or value == "" else [_unfold_header_value(value)]


_CONNECTION_END_TO_END_FIELDS = frozenset({
    "content-encoding",
    "content-length",
    "content-type",
    "location",
})


def _validate_connection_header(resp: http.client.HTTPResponse) -> None:
    """Refuse end-to-end response data the wire marks as connection-local.

    A Connection option naming a present header field declares that field
    hop-by-hop. Content-Type/Content-Encoding/Location are consumed here as
    representation or redirect metadata, and Content-Length is part of the
    message frame forwarded through the fetch interpretation. Treating those
    nominated fields as ordinary end-to-end data would let connection-local
    bytes decide the stored document or the next origin, so the malformed
    combination has no safe product interpretation.
    """
    values = _response_header_values(resp, "Connection")
    malformed = connection_field_is_malformed(values)
    nominated = connection_options(values)
    conflicts = [
        name
        for name in sorted(_CONNECTION_END_TO_END_FIELDS & nominated)
        if _response_header_values(resp, name)
    ]
    if malformed or conflicts:
        raise IngestError(
            "INGEST_FETCH_FAILED",
            "response has a malformed Connection field"
            if malformed
            else "response marks end-to-end header as hop-by-hop: " + ", ".join(conflicts),
        )


def _location_values(resp: http.client.HTTPResponse) -> list[str]:
    """Return Location values without combining singleton headers.

    HTTPResponse.getheader() deliberately comma-joins duplicates. Location is
    not a list-valued field, and fragments make that combination dangerous:
    the invented comma+space is never sent on the wire, so two conflicting
    fragment-bearing Locations can become one successful fetch whose persisted
    final URL was never any single server-supplied target.
    """
    return _response_header_values(resp, "Location")


def _validate_content_length_headers(resp: http.client.HTTPResponse) -> None:
    """Contain invalid or conflicting Content-Length values before bounded reading.

    http.client's framing layer reads only the first field line, treats a
    comma-combined line as an invalid integer rather than as the repeated decimal
    values HTTP defines, and treats every other invalid integer as no length at
    all. A shorter first value therefore truncates silently, and an invalid or
    combined line makes even an unambiguous length close-delimited. Validate the
    decimal value first; when it is unambiguous, restore the framing length the
    wire form denotes. Transfer-Encoding takes precedence, so those responses
    are outside this check.
    """
    if 100 <= resp.status < 200 or resp.status in (204, 304):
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
        raise IngestError(
            "INGEST_FETCH_FAILED",
            "response has invalid or conflicting Content-Length headers",
        )
    cap_text = str(MAX_UPLOAD_BYTES + 1)
    if len(first) > len(cap_text) or (len(first) == len(cap_text) and first > cap_text):
        resp.length = MAX_UPLOAD_BYTES + 1
    else:
        resp.length = int(first)


_TRANSFER_CODING_TOKEN_RE = re.compile(r"\A[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
_CHUNK_LINE_MAX = 65536


def _transfer_encoding_entries(resp: http.client.HTTPResponse) -> list[tuple[str, bool, bool]]:
    """Read Transfer-Encoding as the ordered list the wire field denotes.

    Empty list elements do not contribute elements under HTTP's recipient list
    rules. Each returned tuple is (casefolded coding name, has-parameters,
    is-token); parameters are not interpreted because only a single bare
    `chunked` coding is supported by the fetch path.
    """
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


def _validate_transfer_encoding(resp: http.client.HTTPResponse) -> bool:
    """Validate Transfer-Encoding before selecting the response body reader.

    http.client recognizes only the exact string "chunked" in the first field
    line. Trailing OWS and empty list elements are wire-equivalent surface forms
    of the same one coding, while repeated field lines and comma combination are
    the same ordered list. Interpret that list once here: a single bare chunked
    coding is supported; repeated/parameterized chunked is invalid, and every
    other transfer coding is unsupported rather than indexing transport bytes.
    """
    if 100 <= resp.status < 200 or resp.status in (204, 304):
        return False
    if not _response_header_values(resp, "Transfer-Encoding"):
        return False
    entries = _transfer_encoding_entries(resp)
    if not entries:
        raise IngestError("INGEST_FETCH_FAILED", "response has empty Transfer-Encoding")
    if any(not valid_token for _name, _has_parameters, valid_token in entries):
        raise IngestError("INGEST_FETCH_FAILED", "response has invalid Transfer-Encoding")
    if len(entries) == 1 and entries[0] == ("chunked", False, True):
        return True
    if any(name == "chunked" and has_parameters for name, has_parameters, _valid in entries):
        raise IngestError(
            "INGEST_FETCH_FAILED", "response has parameterized chunked Transfer-Encoding"
        )
    if all(name == "chunked" for name, _has_parameters, _valid in entries):
        raise IngestError(
            "INGEST_FETCH_FAILED", "response repeats the chunked transfer coding"
        )
    names = ", ".join(name for name, _has_parameters, _valid in entries)
    raise IngestError("INGEST_UNSUPPORTED_FORMAT", f"unsupported Transfer-Encoding: {names}")


def _read_chunk_line(stream: io.BufferedReader) -> bytes:
    """Read one CRLF-terminated chunking line without accepting EOF as a terminator."""
    line = stream.readline(_CHUNK_LINE_MAX + 1)
    if len(line) > _CHUNK_LINE_MAX:
        raise IngestError("INGEST_FETCH_FAILED", "chunked response line too long")
    if not line.endswith(b"\r\n"):
        raise IngestError("INGEST_FETCH_FAILED", "incomplete or malformed chunked response")
    return line[:-2]


def _read_exact(stream: io.BufferedReader, size: int) -> bytes:
    """Read exactly size bytes or contain the short read as a fetch failure."""
    out = bytearray()
    while len(out) < size:
        piece = stream.read(size - len(out))
        if not piece:
            raise IngestError("INGEST_FETCH_FAILED", "truncated chunked response")
        out += piece
    return bytes(out)


def _read_chunked_body(resp: http.client.HTTPResponse, limit: int) -> bytes:
    """Decode a chunked response body with its framing strictly bounded.

    The stdlib reader discards whichever two bytes follow chunk-data and treats
    EOF inside the trailer as successful termination. Those bytes are the frame
    itself: accepting them can turn a truncated or malformed wire body into a
    shorter document with no error signal. Validate each CRLF boundary and the
    final empty line while decoding, preserving valid extensions and trailers.
    """
    stream = resp.fp
    out = bytearray()
    while True:
        line = _read_chunk_line(stream)
        size_text = line.partition(b";")[0].rstrip(b" \t")
        if not size_text or any(ch not in b"0123456789abcdefABCDEF" for ch in size_text):
            raise IngestError("INGEST_FETCH_FAILED", "invalid chunk size in response")
        size = int(size_text, 16)
        if size == 0:
            while _read_chunk_line(stream):
                pass
            return bytes(out)
        if len(out) + size > limit:
            # The caller only needs limit+1 bytes to apply the ordinary source
            # size cap; the connection is closed immediately after that coded
            # rejection, so the rest of this oversized body need not be consumed.
            out += _read_exact(stream, limit + 1 - len(out))
            return bytes(out)
        out += _read_exact(stream, size)
        if _read_exact(stream, 2) != b"\r\n":
            raise IngestError("INGEST_FETCH_FAILED", "chunk data is not CRLF-terminated")


def _content_type_text(resp: http.client.HTTPResponse) -> str:
    """Read and validate Content-Type without interpreting a comma-combined singleton.

    Content-Type is defined as one media-type, not a list field. Repeating the
    same field line — directly or through the combined comma form — is redundant
    but unambiguous; preserving that single value keeps its charset effective.
    Conflicting repetitions have no single wire interpretation. A malformed
    media type or parameter is likewise not a partially ignorable value: the
    same surface carries both type dispatch and the charset used to decode the
    representation, so dropping malformed items can change the stored document.
    """
    values: list[str] = []
    for line in _response_header_values(resp, "Content-Type"):
        values.extend(split_comma_quoted(line.strip(" \t")))
    if not values:
        return ""
    first = values[0]
    if any(value != first for value in values[1:]):
        raise IngestError(
            "INGEST_FETCH_FAILED", "response has conflicting Content-Type headers"
        )
    _parse_content_type(first)
    return first


def _parse_content_type(ctype: str) -> MediaType:
    """Parse one Content-Type value, rejecting malformed or ambiguous parameters."""
    media = parse_media_type(ctype)
    if media is None:
        raise IngestError("INGEST_FETCH_FAILED", "response has invalid Content-Type")
    _charset, charset_conflict = charset_parameters(media)
    if charset_conflict:
        raise IngestError(
            "INGEST_FETCH_FAILED",
            "response has conflicting Content-Type charset parameters",
        )
    return media


def _redirect_location_text(resp: http.client.HTTPResponse) -> str:
    """Read one Location field as the URI-reference its field value denotes."""
    locations = _location_values(resp)
    if len(locations) > 1:
        raise IngestError(
            "INGEST_FETCH_FAILED", "redirect with multiple Location headers"
        )
    location = locations[0] if locations else None
    if not location:
        raise IngestError("INGEST_FETCH_FAILED", "redirect without Location")
    # HTTP field-value syntax excludes leading/trailing optional whitespace
    # (OWS) from the value itself. Python's parser already discards leading
    # OWS but preserves trailing OWS; remove the latter before interpreting
    # the field as a URI-reference. Interior whitespace is not OWS and is
    # never valid URI-reference text.
    location = location.strip(" \t")
    if not location:
        raise IngestError("INGEST_FETCH_FAILED", "redirect without Location")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in location):
        raise IngestError(
            "INGEST_FETCH_FAILED",
            "redirect Location contains ASCII whitespace/control characters",
        )
    if _REDIRECT_HTTP_NO_AUTHORITY_RE.match(location) or _REDIRECT_EMPTY_AUTHORITY_RE.match(
        location
    ):
        raise IngestError(
            "INGEST_FETCH_FAILED", "redirect Location has no host authority"
        )
    return _location_text(location)


def _inflate(body: bytes, wbits: int, *, multi_member: bool = False) -> bytes:
    """Inflate with the output bounded DURING decompression: a small encoded body
    can expand ~1000x per layer, so checking the size afterwards is too late."""
    out = b""
    data = body
    while True:
        d = zlib.decompressobj(wbits)
        out += d.decompress(data, MAX_UPLOAD_BYTES + 1 - len(out))
        _check_size(out)
        if not d.eof:
            raise zlib.error("incomplete or truncated stream")
        data = d.unused_data.lstrip(b"\x00")
        if not (multi_member and data):
            return out


def _content_encoding_text(resp: http.client.HTTPResponse) -> str | None:
    """Read Content-Encoding as one list field with obs-fold semantics restored."""
    values = _response_header_values(resp, "Content-Encoding")
    return ", ".join(values) if values else None


def _decode_content_encoding(header: str | None, body: bytes) -> bytes:
    """Decode a Content-Encoding response body; refuse what we cannot decode.

    fetch_url never sends Accept-Encoding, so a spec-compliant server replies
    unencoded — but some hosts and CDNs gzip unconditionally, and http.client
    does not decode it transparently. Raw gzip bytes would then reach
    _decode()'s cp932 fallback (which accepts any byte sequence) and index
    mojibake into the notebook with zero signal. Encodings are applied in
    reverse order (the header lists them in application order); anything we
    cannot decode (br, zstd, …) fails cleanly rather than poisoning the index.
    Empty comma-list positions are valid HTTP list surface, but every
    non-empty content-coding must be one token; otherwise it is malformed
    wire metadata rather than an unknown coding name.
    """
    encodings: list[str] = []
    for piece in (header or "").split(","):
        item = piece.strip(" \t")
        if not item:
            continue
        if not is_http_token(item):
            raise IngestError("INGEST_FETCH_FAILED", "response has invalid Content-Encoding")
        encodings.append(item.lower())
    for enc in reversed(encodings):
        if enc == "identity":
            continue
        if enc in ("gzip", "x-gzip"):
            try:
                body = _inflate(body, 16 + zlib.MAX_WBITS, multi_member=True)
            except zlib.error as exc:
                raise IngestError("INGEST_FETCH_FAILED", f"corrupt gzip body: {exc}") from exc
        elif enc == "deflate":
            try:
                body = _inflate(body, zlib.MAX_WBITS)
            except zlib.error:
                try:
                    body = _inflate(body, -zlib.MAX_WBITS)
                except zlib.error as exc:
                    raise IngestError(
                        "INGEST_FETCH_FAILED", f"corrupt deflate body: {exc}"
                    ) from exc
        else:
            raise IngestError("INGEST_UNSUPPORTED_FORMAT", f"unsupported Content-Encoding: {enc}")
    if encodings:
        # The wire cap bounded the encoded form; bound the inflated form too.
        _check_size(body)
    return body


def fetch_url(url: str) -> tuple[bytes, str, str]:
    """Fetch a public URL. Returns (body, content_type, final_url).

    Every hop is re-validated and the connection is pinned to the validated IP,
    so a host cannot rebind DNS to a private address between check and connect.
    """
    current = url
    seen_urls: set[str] = set()
    for _ in range(URL_MAX_REDIRECTS + 1):
        if current in seen_urls:
            raise IngestError("INGEST_URL_BLOCKED", "redirect cycle detected")
        seen_urls.add(current)
        parsed, pinned = validate_public_url(current)
        host = parsed.hostname or ""
        default_port = 443 if parsed.scheme == "https" else 80
        port = parsed.port if parsed.port is not None else default_port
        # RFC 7230 §5.4: Host header must include port when non-default.
        header_host = f"[{host}]" if ":" in host else host
        host_header = header_host if port == default_port else f"{header_host}:{port}"
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        if parsed.scheme == "https":
            conn: http.client.HTTPConnection = _PinnedHTTPSConnection(
                host, port, pinned, URL_TIMEOUT_SEC, ssl.create_default_context()
            )
        else:
            conn = _PinnedHTTPConnection(host, port, pinned, URL_TIMEOUT_SEC)
        resp: http.client.HTTPResponse | None = None
        try:
            conn.request(
                "GET",
                path,
                headers={"User-Agent": f"shoin/{VERSION}", "Host": host_header},
            )
            resp = conn.getresponse()
            _validate_connection_header(resp)
            if resp.status in _REDIRECT_CODES:
                current = urllib.parse.urljoin(current, _redirect_location_text(resp))
                continue
            if resp.status >= 400:
                raise IngestError(
                    "INGEST_FETCH_FAILED",
                    f"HTTP {resp.status} for {redact_url_credentials(current)}",
                )
            transfer_chunked = _validate_transfer_encoding(resp)
            _validate_content_length_headers(resp)
            if transfer_chunked:
                body = _read_chunked_body(resp, MAX_UPLOAD_BYTES + 1)
            else:
                body = resp.read(MAX_UPLOAD_BYTES + 1)
            if not body:
                raise IngestError(
                    "INGEST_EMPTY",
                    "server returned empty body for"
                    f" {redact_url_credentials(current)}",
                )
            _check_size(body)
            body = _decode_content_encoding(_content_encoding_text(resp), body)
            ctype = _content_type_text(resp)
            # v0.2.677 (product-review #61): the returned URL becomes the
            # source's stored origin — persisted in the DB and propagated
            # to exports/backups. Userinfo credentials are never used for
            # the fetch itself (requests carry no Authorization), so they
            # are dead weight that must never be persisted.
            return body, ctype, redact_url_credentials(parsed.geturl())
        except UnicodeError as exc:
            # http.client serializes the request target as ASCII and header
            # values as Latin-1. Raw non-ASCII input (directly or via a
            # redirect Location) is therefore rejected by the stdlib as
            # UnicodeEncodeError — a ValueError, outside the OSError /
            # HTTPException pair below. Keep the same rejection, but deliver
            # it in the product's coded form rather than as a raw escape.
            raise IngestError(
                "INGEST_URL_BLOCKED",
                f"URL cannot be encoded for an HTTP request: {exc}",
            ) from exc
        except (OSError, http.client.HTTPException) as exc:
            raise IngestError("INGEST_FETCH_FAILED", f"fetch failed: {exc}") from exc
        finally:
            try:
                # A connection-close response can own the socket's file
                # independently of the HTTPConnection after getresponse().
                if resp is not None:
                    resp.close()
            finally:
                conn.close()
    raise IngestError("INGEST_URL_BLOCKED", "too many redirects")


# --- public API -----------------------------------------------------------


_VTT_TIMESTAMP = re.compile(r"(?:[0-9]{2,}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3}")
_VTT_CUE_TAG = re.compile(
    r"<(?:/?(?:b|i|u|c|v|lang|ruby|rt)(?:[. \t][^<>\n]*)?"
    r"|(?:[0-9]{2,}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3})>"
)


def _vtt_to_text(data: bytes) -> str:
    text = _decode(data).replace("\r\n", "\n").replace("\r", "\n")
    header, _, _ = text.partition("\n")
    if header != "WEBVTT" and not header.startswith(("WEBVTT ", "WEBVTT\t")):
        return ""
    blocks = re.split(r"\n[ \t]*\n", text)
    captions: list[str] = []
    for block in blocks[1:]:
        lines = block.strip().split("\n")
        first = lines[0]
        if first in ("NOTE", "STYLE", "REGION") or first.startswith(("NOTE ", "NOTE\t")):
            continue
        timing_index = 0 if "-->" in first else 1
        if len(lines) <= timing_index + 1:
            continue
        start, arrow, end_with_settings = lines[timing_index].partition("-->")
        end = end_with_settings.split(maxsplit=1)
        if not (
            arrow and end
            and _VTT_TIMESTAMP.fullmatch(start.strip())
            and _VTT_TIMESTAMP.fullmatch(end[0])
        ):
            continue
        caption = html.unescape(_VTT_CUE_TAG.sub("", "\n".join(lines[timing_index + 1:]))).strip()
        if caption:
            captions.append(caption)
    return "\n".join(captions)


def _csv_record_text(text: str) -> str:
    source = io.StringIO(text, newline="")
    output: list[str] = []
    start = copied = 0
    try:
        for fields in csv.reader(source, strict=True):
            end = source.tell()
            if any("\n" in field or "\r" in field for field in fields):
                body = text[start:end].rstrip("\r\n")
                output.append(text[copied:start])
                output.append(body.replace("\r\n", " ").replace("\r", " ").replace("\n", " "))
                copied = start + len(body)
            start = end
    except csv.Error:
        return text
    if not output:
        return text
    output.append(text[copied:])
    return "".join(output)


def _read_local_file(path: Path | str) -> tuple[Path, str, bytes]:
    p = Path(path)
    kind = _EXT_KIND.get(p.suffix.lower())
    if kind is None:
        raise IngestError("INGEST_UNSUPPORTED_FORMAT", f"unsupported extension: {p.suffix!r}")
    try:
        # Size-gate on stat() before the bounded read — a huge local file must
        # be rejected without loading it into memory just to learn it is over
        # the limit. The capped stream read still feeds _check_size below: the
        # file could grow between the stat and the read.
        if p.stat().st_size > MAX_UPLOAD_BYTES:
            raise IngestError(
                "INGEST_FILE_TOO_LARGE",
                f"source exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)}MB limit",
            )
        # v0.2.680: refuse anything that is not a regular file before the
        # read. A FIFO, device node, or unix socket named e.g. "x.txt"
        # reports st_size 0 — passing the size gate above — then read_bytes()
        # blocks forever waiting for a writer that never comes (a local-file
        # read carries no timeout): the CLI hangs and a serve request thread
        # is consumed for good. is_file() follows symlinks, so a symlink to
        # a real document still extracts.
        if not p.is_file():
            raise IngestError(
                "INGEST_FETCH_FAILED", f"not a regular file: {p}"
            )
        with p.open(mode="rb") as stream:
            data = stream.read(MAX_UPLOAD_BYTES + 1)
    except OSError as exc:
        raise IngestError("INGEST_FETCH_FAILED", f"cannot read file: {exc}") from exc
    _check_size(data)
    return p, kind, data


def local_file_fingerprint(path: Path | str) -> tuple[str, str, str]:
    """Return (absolute path, kind, digest) without extracting text."""
    p, kind, data = _read_local_file(path)
    return os.path.abspath(os.fspath(p)), kind, _digest(data)


def extract_file(path: Path | str) -> Extracted:
    """Extract text from a local file (kind inferred from extension)."""
    p, kind, data = _read_local_file(path)
    title = p.name
    pages_failed = 0
    sections: tuple[tuple[str, str], ...] = ()
    if kind in ("pdf", "png", "jpeg"):
        try:
            parts, pages_failed = _ocr_sections(data, kind)
        except OCRError as exc:
            raise IngestError(exc.code, f"{p.name}: {exc}") from exc
        if any(label.endswith(" (OCR)") for label, _ in parts):
            text = "\n\n".join(f"{label}\n\n{body}" for label, body in parts)
        else:
            text = "\n\n".join(body for _, body in parts)
        sections = tuple((label, body.replace("\x00", "")) for label, body in parts)
    elif kind == "docx":
        text = _docx_to_text(data)
    elif kind in ("pptx", "xlsx", "epub"):
        try:
            text, parts = extract_archive(data, kind, _chapter_text)
            sections = tuple((label, body.replace("\x00", "")) for label, body in parts)
        except ArchiveError as exc:
            raise IngestError(exc.code, f"{p.name}: {exc}") from exc
    elif kind == "html":
        html_title, text = html_to_text(
            _decode_local_html(data), keep_headings=True, keep_table_rows=True,
        )
        title = html_title or title
    elif kind == "vtt":
        text = _vtt_to_text(data)
    else:
        jis = (
            (b"\x1b$B" in data or b"\x1b$@" in data)
            and data.isascii() and b"\x00" not in data
        )
        text = _decode(data, "iso2022_jp" if jis else None)
        if kind == "csv":
            text = _csv_record_text(text)
    # Strip null bytes (U+0000): str.strip() skips them (category Cc, not whitespace),
    # so a file containing only \x00 bytes would pass the `not text` guard without this.
    text = text.replace("\x00", "").strip()
    if not text:
        raise IngestError("INGEST_EMPTY", f"no extractable text in {p.name}")
    # The returned origin becomes the source's persisted locator — the only
    # thing refresh_source() has to re-read the file later. Storing the path
    # as given (str(p)) keeps a relative path relative to whatever cwd the
    # *refresh* happens to run from: `shoin add ./a.pdf` run from ~ then
    # refreshed via `shoin serve` started elsewhere would either fail the
    # read or silently re-ingest a different file sitting at that relative
    # path. Anchor it absolute at extraction time (abspath, not resolve:
    # the user's own path — including a symlink they may repoint — is the
    # locator they intend).
    return Extracted(
        kind, title, text, os.path.abspath(os.fspath(p)), _digest(data), pages_failed, sections
    )


def _chapter_text(data: bytes, image_text: Callable[[str], str]) -> str:
    has_declaration, encoding = _xml_declaration_encoding(data)
    if not has_declaration:
        decoded = _decode_local_html(data)
    else:
        declared = (encoding or "").strip().casefold()
        charset = _JAPANESE_HTML_CODECS.get(declared, encoding) if encoding else None
        decoded = _decode(data, charset)
    return html_to_text(decoded, image_text=image_text)[1]


def _charset_from_ctype(ctype: str) -> str | None:
    """Extract the charset parameter from a syntactically valid Content-Type value."""
    media = parse_media_type(ctype)
    if media is None:
        return None
    charset, conflict = charset_parameters(media)
    return None if conflict else charset


_WHATWG_ENCODING_LABELS = frozenset("""
866 ansi_x3.4-1968 arabic ascii asmo-708 big5 big5-hkscs chinese cn-big5 cp1250 cp1251 cp1252
cp1253 cp1254 cp1255 cp1256 cp1257 cp1258 cp819 cp866 csbig5 cseuckr cseucpkdfmtjapanese
csgb2312 csibm866 csiso2022jp csiso2022kr csiso58gb231280 csiso88596e csiso88596i csiso88598e
csiso88598i csisolatin1 csisolatin2 csisolatin3 csisolatin4 csisolatin5 csisolatin6 csisolatin9
csisolatinarabic csisolatincyrillic csisolatingreek csisolatinhebrew cskoi8r csksc56011987
csmacintosh csshiftjis csunicode cyrillic dos-874 ecma-114 ecma-118 elot_928 euc-jp euc-kr
gb18030 gb2312 gb_2312 gb_2312-80 gbk greek greek8 hebrew hz-gb-2312 ibm819 ibm866
iso-10646-ucs-2 iso-2022-cn iso-2022-cn-ext iso-2022-jp iso-2022-kr iso-8859-1 iso-8859-10
iso-8859-11 iso-8859-13 iso-8859-14 iso-8859-15 iso-8859-16 iso-8859-2 iso-8859-3 iso-8859-4
iso-8859-5 iso-8859-6 iso-8859-6-e iso-8859-6-i iso-8859-7 iso-8859-8 iso-8859-8-e iso-8859-8-i
iso-8859-9 iso-ir-100 iso-ir-101 iso-ir-109 iso-ir-110 iso-ir-126 iso-ir-127 iso-ir-138
iso-ir-144 iso-ir-148 iso-ir-149 iso-ir-157 iso-ir-58 iso8859-1 iso8859-10 iso8859-11
iso8859-13 iso8859-14 iso8859-15 iso8859-2 iso8859-3 iso8859-4 iso8859-5 iso8859-6 iso8859-7
iso8859-8 iso8859-9 iso88591 iso885910 iso885911 iso885913 iso885914 iso885915 iso88592
iso88593 iso88594 iso88595 iso88596 iso88597 iso88598 iso88599 iso_8859-1 iso_8859-15
iso_8859-1:1987 iso_8859-2 iso_8859-2:1987 iso_8859-3 iso_8859-3:1988 iso_8859-4
iso_8859-4:1988 iso_8859-5 iso_8859-5:1988 iso_8859-6 iso_8859-6:1987 iso_8859-7
iso_8859-7:1987 iso_8859-8 iso_8859-8:1988 iso_8859-9 iso_8859-9:1989 koi koi8 koi8-r koi8-ru
koi8-u koi8_r korean ks_c_5601-1987 ks_c_5601-1989 ksc5601 ksc_5601 l1 l2 l3 l4 l5 l6 l9 latin1
latin2 latin3 latin4 latin5 latin6 logical mac macintosh ms932 ms_kanji replacement shift-jis
shift_jis sjis sun_eu_greek tis-620 ucs-2 unicode unicode-1-1-utf-8 unicode11utf8 unicode20utf8
unicodefeff unicodefffe us-ascii utf-16 utf-16be utf-16le utf-8 utf8 visual windows-1250
windows-1251 windows-1252 windows-1253 windows-1254 windows-1255 windows-1256 windows-1257
windows-1258 windows-31j windows-874 windows-949 x-cp1250 x-cp1251 x-cp1252 x-cp1253 x-cp1254
x-cp1255 x-cp1256 x-cp1257 x-cp1258 x-euc-jp x-gbk x-mac-cyrillic x-mac-roman x-mac-ukrainian
x-sjis x-unicode20utf8 x-user-defined x-x-big5
""".split())

_META_CHARSET_RE = re.compile("charset", re.IGNORECASE | re.ASCII)
_HTML_SPACE_CHARS = " \t\n\f\r"


def _html_encoding_label(value: str) -> str | None:
    label = value.strip(_HTML_SPACE_CHARS)
    if not label.isascii():
        return None
    label = label.casefold()
    return label if label in _WHATWG_ENCODING_LABELS else None


def _charset_from_meta_content(content: str) -> str | None:
    """Extract a charset from HTML meta content using its historically lenient form.

    This is not wire Content-Type grammar: local legacy HTML commonly omits the
    media type or leaves whitespace around ``=``. The strict parser above is for
    the HTTP surface only; this helper keeps those valid legacy forms while
    applying the HTML quote-boundary and encoding-label rules deterministically.
    """
    position = 0
    while True:
        match = _META_CHARSET_RE.search(content, position)
        if match is None:
            return None
        start = match.start()
        position = match.end()
        while position < len(content) and content[position] in _HTML_SPACE_CHARS:
            position += 1
        if position >= len(content) or content[position] != "=":
            position = start + 1
            continue
        position += 1
        while position < len(content) and content[position] in _HTML_SPACE_CHARS:
            position += 1
        if position >= len(content):
            return None
        if content[position] in "\"'":
            quote = content[position]
            end = content.find(quote, position + 1)
            if end < 0:
                return None
            label = content[position + 1:end]
        else:
            end = position
            while end < len(content) and content[end] not in _HTML_SPACE_CHARS + ";":
                end += 1
            label = content[position:end]
        return _html_encoding_label(label)


class _HTMLCharset(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.charset: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta" or self.charset:
            return
        got_pragma = False
        need_pragma: bool | None = None
        encoding_state = "null"
        encoding: str | None = None
        seen: set[str] = set()
        for name, raw_value in attrs:
            if name in seen:
                continue
            seen.add(name)
            value = raw_value or ""
            if name == "http-equiv":
                if value.casefold() == "content-type":
                    got_pragma = True
            elif name == "content":
                extracted = _charset_from_meta_content(value)
                if extracted is not None and encoding_state == "null":
                    encoding = extracted
                    encoding_state = "value"
                    need_pragma = True
            elif name == "charset":
                encoding = _html_encoding_label(value)
                encoding_state = "failure" if encoding is None else "value"
                need_pragma = False
        if need_pragma is None or (need_pragma and not got_pragma):
            return
        if encoding_state == "value":
            self.charset = encoding


_XML_DECLARATION = re.compile(r"\A<\?xml[ \t\r\n][^?>]{0,768}\?>", re.IGNORECASE)
_XML_ENCODING = re.compile(
    r"\bencoding[ \t\r\n]*=[ \t\r\n]*([\"\'])([A-Za-z][A-Za-z0-9._-]{0,99})\1",
    re.IGNORECASE,
)
_XML_DECLARATION_SCAN_BYTES = 1024


def _xml_declaration_encoding(data: bytes) -> tuple[bool, str | None]:
    head = data[:_XML_DECLARATION_SCAN_BYTES].decode("latin-1")
    declaration = _XML_DECLARATION.match(head)
    if declaration is None:
        return False, None
    match = _XML_ENCODING.search(declaration.group(0))
    if match is None:
        return True, None
    return True, match.group(2)


_JAPANESE_HTML_CODECS = MappingProxyType({
    "iso-2022-jp": "iso2022_jp",
    "csiso2022jp": "iso2022_jp",
    "euc-jp": "euc_jp",
    "x-euc-jp": "euc_jp",
    "cseucpkdfmtjapanese": "euc_jp",
    "shift_jis": "cp932",
    "shift-jis": "cp932",
    "sjis": "cp932",
    "windows-31j": "cp932",
})


def _decode_local_html(data: bytes) -> str:
    if data.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")):
        return _decode(data)
    meta = _HTMLCharset()
    for segment in data[:1024].split(b">")[:-1]:
        meta.feed(segment.decode("latin-1") + ">")
        if meta.charset:
            break
    return _decode(data, _JAPANESE_HTML_CODECS.get((meta.charset or "").strip().casefold()))


def extract_url(url: str) -> Extracted:
    """Fetch and extract text from a public URL (html / pdf / plain text)."""
    body, ctype, final_url = fetch_url(url)
    media = _parse_content_type(ctype) if ctype else None
    # Parameters are auxiliary metadata, not part of type/subtype dispatch:
    # their text must not turn a plain representation into pdf/html processing.
    low = f"{media.type}/{media.subtype}" if media is not None else ""
    charset = _charset_from_ctype(ctype)
    pages_failed = 0
    if "pdf" in low or body.lstrip()[:4] == b"%PDF":
        text, pages_failed = pdf_to_text(body)
        title = final_url
    elif "html" in low or body.lstrip()[:1] == b"<":
        decoded = _decode(body, charset) if charset is not None else _decode_local_html(body)
        title, text = html_to_text(decoded)
        title = title or final_url
    else:
        text, title = _decode(body, charset), final_url
    # Strip null bytes (U+0000): str.strip() skips them (category Cc, not
    # whitespace), so content containing only \x00 bytes would pass `not text`
    # unchanged.  The same guard was applied to extract_file() in v0.2.50.
    text = text.replace("\x00", "").strip()
    if not text:
        raise IngestError(
            "INGEST_EMPTY",
            f"no extractable text at {redact_url_credentials(url)}",
        )
    return Extracted("url", title, text, final_url, _digest(body), pages_failed)


_DOCX_NAMESPACES = frozenset({
    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
    "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
})
_DOCX_PACKAGE_NS = "http://schemas.openxmlformats.org/package/2006"
_DOCX_MAIN_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
_DOCX_REL_NAMESPACES = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "http://purl.oclc.org/ooxml/officeDocument/relationships",
)
_DOCX_MAIN_REL_TYPES = tuple(uri + "/officeDocument" for uri in _DOCX_REL_NAMESPACES)
_DOCX_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_DOCX_CHOICE_NAMESPACES = frozenset(ns[1:-1] for ns in _DOCX_NAMESPACES) | {
    "http://schemas.microsoft.com/office/word/2010/wordprocessingShape",
    "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup",
}


class _DocxTree(ET.TreeBuilder):
    def __init__(self) -> None:
        super().__init__()
        self.namespaces: dict[str, list[str]] = {}
        self.supported_choices: set[ET.Element] = set()

    def start_ns(self, prefix: str, uri: str) -> None:
        self.namespaces.setdefault(prefix, []).append(uri)

    def end_ns(self, prefix: str) -> None:
        bindings = self.namespaces[prefix]
        bindings.pop()
        if not bindings:
            self.namespaces.pop(prefix)

    def end(self, tag: str) -> ET.Element:
        element = super().end(tag)
        if tag == _DOCX_MC + "Choice":
            requires = element.get("Requires", "").split()
            if requires and all(
                prefix in self.namespaces
                and self.namespaces[prefix][-1] in _DOCX_CHOICE_NAMESPACES
                for prefix in requires
            ):
                self.supported_choices.add(element)
        elif tag == _DOCX_MC + "AlternateContent":
            branch = next((child for child in element if child in self.supported_choices), None)
            if branch is None:
                branch = next(element.iterfind(_DOCX_MC + "Fallback"), None)
            self.supported_choices.difference_update(element)
            element[:] = [branch] if branch is not None else []
        return element

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise IngestError("INGEST_PARSE_FAILED", "DOCX XML must not contain a DTD")


def _docx_parts(data: bytes) -> tuple[dict[str, ET.Element], dict[str, list[ET.Element]]]:
    if data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise IngestError("INGEST_DOCX_ENCRYPTED", "password-protected or legacy Word file")
    parts: dict[str, ET.Element] = {}
    margins: dict[str, list[ET.Element]] = {"header": [], "footer": []}
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 4096:
                raise IngestError("INGEST_FILE_TOO_LARGE", "too many DOCX archive entries")
            if any(info.flag_bits & 1 for info in entries):
                raise IngestError("INGEST_DOCX_ENCRYPTED", "password-protected Word file")
            remaining = MAX_UPLOAD_BYTES

            def read(info: zipfile.ZipInfo, budget: int) -> int:
                if info.filename in parts or info.compress_type not in (
                    zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED,
                ):
                    raise IngestError("INGEST_PARSE_FAILED", "invalid DOCX archive entry")
                if info.file_size > budget:
                    raise IngestError("INGEST_FILE_TOO_LARGE", "DOCX XML exceeds 10MB limit")
                with archive.open(info) as part:
                    xml = part.read(budget + 1)
                budget -= len(xml)
                if budget < 0:
                    raise IngestError("INGEST_FILE_TOO_LARGE", "DOCX XML exceeds 10MB limit")
                parts[info.filename] = ET.fromstring(xml, parser=ET.XMLParser(target=_DocxTree()))
                return budget

            for info in entries:
                if info.filename in (
                    "[Content_Types].xml", "_rels/.rels",
                    "word/document.xml", "word/styles.xml",
                    "word/footnotes.xml", "word/endnotes.xml",
                ):
                    remaining = read(info, remaining)
            doc = parts.get("word/document.xml")
            if doc is not None and _docx_has_main_part(parts):
                ns = doc.tag.removesuffix("document")
                refs = list(_docx_section_refs(doc, ns)) if ns in _DOCX_NAMESPACES else []
                if refs:
                    rels_path = "word/_rels/document.xml.rels"
                    for info in entries:
                        if info.filename == rels_path:
                            remaining = read(info, remaining)
                    targets = _docx_margin_targets(parts.get(rels_path), refs)
                    for info in entries:
                        if info.filename in targets:
                            remaining = read(info, remaining)
                    for part, kind in targets.items():
                        root = parts.get(part)
                        if root is None or root.tag != ns + ("hdr" if kind == "header" else "ftr"):
                            raise IngestError(
                                "INGEST_PARSE_FAILED", f"missing or invalid Word {kind}",
                            )
                        margins[kind].append(root)
    except (
        zipfile.BadZipFile, zlib.error, EOFError, ET.ParseError,
        LookupError, NotImplementedError, ValueError, ArchiveError,
    ) as exc:
        raise IngestError("INGEST_PARSE_FAILED", "invalid Word document") from exc
    return parts, margins


def _docx_has_main_part(parts: dict[str, ET.Element]) -> bool:
    types = parts.get("[Content_Types].xml")
    rels = parts.get("_rels/.rels")
    type_ns = "{" + _DOCX_PACKAGE_NS + "/content-types}"
    rel_ns = "{" + _DOCX_PACKAGE_NS + "/relationships}"
    return (
        types is not None and types.tag == type_ns + "Types"
        and any(
            el.get("PartName") == "/word/document.xml"
            and el.get("ContentType") == _DOCX_MAIN_TYPE
            for el in types.findall(type_ns + "Override")
        )
        and rels is not None and rels.tag == rel_ns + "Relationships"
        and any(
            el.get("Target") in ("word/document.xml", "/word/document.xml")
            and el.get("Type") in _DOCX_MAIN_REL_TYPES
            and el.get("TargetMode", "Internal") == "Internal"
            for el in rels.findall(rel_ns + "Relationship")
        )
    )


def _docx_elements(root: ET.Element, stop: tuple[str, ...], ns: str) -> Iterator[ET.Element]:
    pending: list[Iterator[ET.Element]] = [iter((root,))]
    omitted = {ns + tag for tag in ("del", "moveFrom", "rt", "pPr")}
    while pending:
        element = next(pending[-1], None)
        if element is None:
            pending.pop()
        elif element.tag == ns + "tr" and element.find(f"{ns}trPr/{ns}del") is not None:
            continue
        elif element.tag not in omitted:
            yield element
            if element.tag not in stop and len(element):
                pending.append(iter(element))


def _docx_section_refs(doc: ET.Element, ns: str) -> Iterator[tuple[str, str]]:
    def references(section: ET.Element) -> Iterator[tuple[str, str]]:
        for child in section:
            for kind in ("header", "footer"):
                if child.tag == ns + kind + "Reference":
                    ids = (child.get("{" + uri + "}id", "") for uri in _DOCX_REL_NAMESPACES)
                    yield kind, next((ident for ident in ids if ident), "")

    for body in doc.iterfind(ns + "body"):
        for paragraph in _docx_elements(body, (ns + "p",), ns):
            if paragraph.tag == ns + "p":
                for section in paragraph.iterfind(f"{ns}pPr/{ns}sectPr"):
                    yield from references(section)
        for section in body.iterfind(ns + "sectPr"):
            yield from references(section)


def _docx_margin_targets(
    root: ET.Element | None, refs: list[tuple[str, str]],
) -> dict[str, str]:
    rel_ns = "{" + _DOCX_PACKAGE_NS + "/relationships}"
    rows = root.findall(rel_ns + "Relationship") if root is not None else []
    links = {row.get("Id", ""): row for row in rows}
    if (
        root is None or root.tag != rel_ns + "Relationships"
        or "" in links or len(links) != len(rows)
    ):
        raise IngestError("INGEST_PARSE_FAILED", "missing or invalid Word document relationships")
    targets = {}
    for kind, ident in dict.fromkeys(refs):
        link = links.get(ident)
        if link is None:
            raise IngestError("INGEST_PARSE_FAILED", f"missing Word {kind} relationship")
        targets[_related(link, "word/document.xml", kind)] = kind
    return targets


def _docx_outline(properties: ET.Element, ns: str) -> int | None:
    node = properties.find(ns + "outlineLvl")
    level = node.get(ns + "val", "") if node is not None else ""
    if len(level) == 1 and level in "012345678":
        return min(int(level) + 1, 6)
    return 0 if level == "9" else None


def _docx_heading_name(style: str) -> int:
    name = style.casefold().replace(" ", "")
    return min(int(name[-1]), 6) if re.fullmatch(r"heading[1-9]", name) else 0


def _docx_paragraphs(
    root: ET.Element, ns: str, styles: dict[str, int], refs: dict[str, list[str]],
    *, headings: bool = True,
) -> list[str]:
    blocks: list[str] = []
    for paragraph in _docx_elements(root, (ns + "p",), ns):
        if paragraph.tag != ns + "p":
            continue
        pieces = []
        for node in _docx_elements(paragraph, (), ns):
            if node.tag == ns + "t":
                pieces.append(node.text or "")
            elif node.tag in (ns + "tab", ns + "br", ns + "cr"):
                pieces.append("\t" if node.tag == ns + "tab" else "\n")
            elif (ref := node.tag.removeprefix(ns)) in refs:
                if (note_id := node.get(ns + "id")) is not None:
                    refs[ref].append(note_id)
        text = "".join(pieces).strip()
        if not text:
            continue
        props = paragraph.find(ns + "pPr") if headings else None
        if props is not None:
            heading = _docx_outline(props, ns)
            style = props.find(ns + "pStyle")
            if heading is None and style is not None:
                key = style.get(ns + "val", "")
                heading = styles.get(key, _docx_heading_name(key))
            if heading:
                text = "#" * heading + " " + text
        blocks.append(text)
    return blocks


def _docx_blocks(
    root: ET.Element, ns: str, styles: dict[str, int], refs: dict[str, list[str]],
) -> list[str]:
    paragraph, row, cell, table = (ns + tag for tag in ("p", "tr", "tc", "tbl"))
    blocks: list[str] = []
    for element in _docx_elements(root, (paragraph, row), ns):
        if element.tag == paragraph:
            blocks.extend(_docx_paragraphs(element, ns, styles, refs))
        elif element.tag == row:
            if next(element.iter(table), None) is not None:
                blocks.extend(_docx_paragraphs(element, ns, styles, refs))
                continue
            cells = [
                " ".join(" ".join(text.split()) for text in paragraphs)
                for child in _docx_elements(element, (cell,), ns) if child.tag == cell
                if (paragraphs := _docx_paragraphs(child, ns, styles, refs, headings=False))
            ]
            if cells:
                blocks.append(" | ".join(cells))
    return blocks


def _docx_to_text(data: bytes) -> str:
    parts, margins = _docx_parts(data)
    doc = parts.get("word/document.xml")
    if doc is None or not _docx_has_main_part(parts):
        raise IngestError("INGEST_PARSE_FAILED", "missing or invalid Word document part")
    ns = doc.tag.removesuffix("document")
    body = doc.find(ns + "body") if ns in _DOCX_NAMESPACES else None
    if body is None:
        raise IngestError("INGEST_PARSE_FAILED", "invalid Word document body")

    styles: dict[str, int] = {}
    style_root = parts.get("word/styles.xml")
    if style_root is not None:
        for style in style_root.findall(ns + "style"):
            props = style.find(ns + "pPr")
            level = _docx_outline(props, ns) if props is not None else None
            if level is None:
                name = style.find(ns + "name")
                level = _docx_heading_name(name.get(ns + "val", "")) if name is not None else 0
            styles[style.get(ns + "styleId", "")] = level

    refs: dict[str, list[str]] = {"footnoteReference": [], "endnoteReference": []}
    blocks = _docx_blocks(body, ns, styles, refs)
    for kind in ("footnote", "endnote"):
        ids = refs[kind + "Reference"]
        if not ids:
            continue
        root = parts.get(f"word/{kind}s.xml")
        notes = {
            n.get(ns + "id"): n for n in root.findall(ns + kind)
            if n.get(ns + "type", "normal") == "normal"
        } if root is not None else {}
        note_blocks = []
        for note_id in dict.fromkeys(ids):
            if note_id not in notes:
                raise IngestError("INGEST_PARSE_FAILED", f"missing Word {kind}")
            note_blocks.extend(_docx_blocks(notes[note_id], ns, styles, {}))
        if note_blocks:
            blocks.extend([f"## {kind.title()}s", *note_blocks])
    for kind, roots in margins.items():
        margin_blocks = [
            block for root in roots for block in _docx_blocks(root, ns, styles, {})
        ]
        if margin_blocks:
            blocks.extend([f"## {kind.title()}s", *margin_blocks])
    return "\n\n".join(blocks)
