"""Bounded, offline extraction from EPUB and Open XML packages."""

from __future__ import annotations

import io
import posixpath
import urllib.parse
import zipfile
import zlib
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from functools import partial
from itertools import chain
from xml.etree import ElementTree as ET

from .config import MAX_UPLOAD_BYTES

_PACKAGE = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_STRICT_REL = "http://purl.oclc.org/ooxml/officeDocument/relationships"
_CONTAINER = "{urn:oasis:names:tc:opendocument:xmlns:container}"
_OPF = "{http://www.idpf.org/2007/opf}"
_SVG = "{http://www.w3.org/2000/svg}"
_EPUB_HTML_TYPES = frozenset({"application/xhtml+xml", "text/html"})
_EPUB_SVG_TYPES = frozenset({"image/svg+xml"})
_XLSX_BUILTIN_DATES = frozenset({"14", "15", "16", "17"})
_XLSX_CUSTOM_DATES = frozenset({
    "yyyy/mm/dd", "yyyy/m/d", "yyyy-mm-dd", "yyyy-m-d", "yy/mm/dd", "yy/m/d",
    "m/d/yy", "mm/dd/yy", "m/d/yyyy", "mm/dd/yyyy", "dd-mmm-yyyy", "dd-mmm-yy",
    'yyyy"年"m"月"d"日"', 'yyyy"年"mm"月"dd"日"', "yyyy年m月d日", "yyyy年mm月dd日",
})
_XMLENC = "{http://www.w3.org/2001/04/xmlenc#}"
_EPUB_FONT_OBFUSCATION = frozenset({
    "http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC",
})
_EPUB_FONT_TYPES = frozenset({
    "font/otf", "font/ttf", "font/woff", "font/woff2",
    "application/vnd.ms-opentype", "application/font-sfnt", "application/font-woff",
    "application/x-font-otf", "application/x-font-ttf",
})
_ChapterText = Callable[[bytes, Callable[[str], str]], str]


class ArchiveError(Exception):
    def __init__(self, message: str, code: str = "INGEST_PARSE_FAILED") -> None:
        super().__init__(message)
        self.code = code


class _MetadataTree(ET.TreeBuilder):
    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise ArchiveError("archive XML must not contain a DTD")


class _Package:
    def __init__(self, archive: zipfile.ZipFile) -> None:
        self.archive = archive
        self.remaining = MAX_UPLOAD_BYTES
        entries = archive.infolist()
        if len(entries) > 4096:
            raise ArchiveError("too many archive entries", "INGEST_FILE_TOO_LARGE")
        self.entries = {info.filename: info for info in entries}
        if len(self.entries) != len(entries):
            raise ArchiveError("duplicate archive member")
        if any(info.flag_bits & 1 for info in entries):
            raise ArchiveError("encrypted ZIP members", "INGEST_ARCHIVE_ENCRYPTED")

    def read(self, path: str) -> bytes:
        info = self.entries.get(path)
        if info is None or info.is_dir():
            raise ArchiveError(f"missing archive member: {path}")
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ArchiveError("unsupported archive compression")
        if info.file_size > self.remaining:
            raise ArchiveError("expanded archive text exceeds 10 MiB", "INGEST_FILE_TOO_LARGE")
        with self.archive.open(info) as stream:
            data = stream.read(self.remaining + 1)
        self.remaining -= len(data)
        if self.remaining < 0:
            raise ArchiveError("expanded archive text exceeds 10 MiB", "INGEST_FILE_TOO_LARGE")
        return data

    def xml(self, path: str) -> ET.Element:
        return ET.fromstring(self.read(path), parser=ET.XMLParser(target=_MetadataTree()))


def _target(base: str, href: str) -> str:
    uri = urllib.parse.urlsplit(href)
    path = urllib.parse.unquote(uri.path, errors="strict")
    if uri.scheme or uri.netloc or uri.query or not path or "\\" in path or "\x00" in path:
        raise ArchiveError("document links must point to local archive members")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(base), path)).lstrip("/")
    if resolved in (".", "..") or resolved.startswith("../"):
        raise ArchiveError("document link escapes the archive")
    return resolved


def _relationships(pkg: _Package, part: str, *, optional: bool = False) -> dict[str, ET.Element]:
    directory, name = posixpath.split(part)
    path = posixpath.join(directory, "_rels", name + ".rels")
    if optional and path not in pkg.entries:
        return {}
    root = pkg.xml(path)
    rows = root.findall(_PACKAGE + "Relationship")
    result = {el.get("Id", ""): el for el in rows}
    if root.tag != _PACKAGE + "Relationships" or "" in result or len(result) != len(rows):
        raise ArchiveError("invalid package relationships")
    return result


def _related(rel: ET.Element, part: str, kind: str) -> str:
    if (
        rel.get("Type") not in (_REL + "/" + kind, _STRICT_REL + "/" + kind)
        or rel.get("TargetMode", "Internal") != "Internal"
    ):
        raise ArchiveError(f"invalid {kind} relationship")
    return _target(part, rel.get("Target", ""))


def _find_related(
    links: dict[str, ET.Element], part: str, kind: str, *, required: bool = False,
) -> str:
    matches = [
        link for link in links.values()
        if link.get("Type") in (_REL + "/" + kind, _STRICT_REL + "/" + kind)
    ]
    if len(matches) > 1 or (required and not matches):
        raise ArchiveError(f"invalid {kind} relationship count")
    return _related(matches[0], part, kind) if matches else ""


def _ns(root: ET.Element, name: str, transitional: str, strict: str) -> str:
    for namespace in (transitional, strict):
        prefix = "{" + namespace + "}"
        if root.tag == prefix + name:
            return prefix
    raise ArchiveError(f"invalid {name} member")


def _link(links: dict[str, ET.Element], item: ET.Element) -> ET.Element:
    ident = item.get("{" + _REL + "}id") or item.get("{" + _STRICT_REL + "}id") or ""
    rel = links.get(ident)
    if rel is None:
        raise ArchiveError("missing package relationship")
    return rel


def _drawing_text(root: ET.Element, ns: str) -> Iterator[str]:
    for paragraph in root.iter(ns + "p"):
        text = "".join(
            "\n" if item.tag == ns + "br" else (item.text or "")
            for item in paragraph.iter() if item.tag in (ns + "t", ns + "br")
        ).strip()
        if text:
            yield text


def _slide_text(root: ET.Element, ns: str) -> Iterator[str]:
    pending: list[Iterator[ET.Element]] = [iter(root)]
    while pending:
        element = next(pending[-1], None)
        if element is None:
            pending.pop()
        elif element.tag == ns + "p":
            yield from _drawing_text(element, ns)
        elif element.tag == ns + "tbl":
            for row in element.iterfind(ns + "tr"):
                cells = [
                    " ".join(
                        text for body in cell.iterfind(ns + "txBody")
                        for text in _drawing_text(body, ns)
                    )
                    for cell in row.iterfind(ns + "tc")
                ]
                if any(cells):
                    yield " | ".join(cells).strip()
        elif len(element):
            pending.append(iter(element))


def _diagram_text(
    pkg: _Package, slide: str, root: ET.Element, links: dict[str, ET.Element], drawing: str,
) -> Iterator[str]:
    diagram = (
        "{http://purl.oclc.org/ooxml/drawingml/diagram}" if "purl.oclc.org" in drawing
        else "{http://schemas.openxmlformats.org/drawingml/2006/diagram}"
    )
    for ref in root.iter(diagram + "relIds"):
        ident = ref.get("{" + _REL + "}dm") or ref.get("{" + _STRICT_REL + "}dm") or ""
        link = links.get(ident)
        if link is None:
            raise ArchiveError("missing diagram data relationship")
        model = pkg.xml(_related(link, slide, "diagramData"))
        if model.tag != diagram + "dataModel":
            raise ArchiveError("invalid diagram data member")
        for point in model.iterfind(f"{diagram}ptLst/{diagram}pt"):
            if point.get("type", "node") not in ("node", "asst"):
                continue
            props = point.find(diagram + "prSet")
            if props is not None and props.get("phldr") in ("1", "true"):
                continue
            body = point.find(diagram + "t")
            if body is not None:
                yield from _drawing_text(body, drawing)


def _chart_text(
    pkg: _Package, owner: str, root: ET.Element, links: dict[str, ET.Element] | None, drawing: str,
) -> Iterator[str]:
    transitional = "http://schemas.openxmlformats.org/drawingml/2006/chart"
    strict = "http://purl.oclc.org/ooxml/drawingml/chart"
    chart = "{" + (strict if "purl.oclc.org" in drawing else transitional) + "}"
    for ref in root.iterfind(f".//{drawing}graphicData/{chart}chart"):
        if links is None:
            links = _relationships(pkg, owner)
        part = _related(_link(links, ref), owner, "chart")
        space = pkg.xml(part)
        ns = _ns(space, "chartSpace", transitional, strict)
        yield from _drawing_text(space, drawing)
        # The chart XML holds saved labels even when its workbook is unavailable.
        for element in space.iter():
            tag = element.tag
            if tag in (ns + "strCache", ns + "strLit"):
                values = element.iterfind(f"{ns}pt/{ns}v")
            elif tag == ns + "multiLvlStrCache":
                values = element.iterfind(f"{ns}lvl/{ns}pt/{ns}v")
            elif tag == ns + "tx":
                values = element.iterfind(ns + "v")
            else:
                continue
            for value in values:
                text = (value.text or "").strip()
                if text:
                    yield text


def _slides(pkg: _Package) -> Iterator[tuple[str, Iterator[str]]]:
    part = _find_related(_relationships(pkg, ""), "", "officeDocument", required=True)
    presentation = pkg.xml(part)
    ns = _ns(presentation, "presentation",
             "http://schemas.openxmlformats.org/presentationml/2006/main",
             "http://purl.oclc.org/ooxml/presentationml/main")
    drawing = (
        "{http://purl.oclc.org/ooxml/drawingml/main}" if "purl.oclc.org" in ns
        else "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    )
    links = _relationships(pkg, part)
    for number, ref in enumerate(presentation.iterfind(f"{ns}sldIdLst/{ns}sldId"), 1):
        slide = _related(_link(links, ref), part, "slide")
        yield f"Slide {number}", _slide_blocks(pkg, slide, ns, drawing)


def _slide_blocks(pkg: _Package, slide: str, ns: str, drawing: str) -> Iterator[str]:
    root = pkg.xml(slide)
    if root.tag != ns + "sld":
        raise ArchiveError("invalid slide member")
    yield from _slide_text(root, drawing)
    directory, name = posixpath.split(slide)
    if posixpath.join(directory, "_rels", name + ".rels") not in pkg.entries:
        return
    slide_links = _relationships(pkg, slide)
    yield from _diagram_text(pkg, slide, root, slide_links, drawing)
    yield from _chart_text(pkg, slide, root, slide_links, drawing)
    notes = _find_related(slide_links, slide, "notesSlide")
    if notes:
        root = pkg.xml(notes)
        if root.tag != ns + "notes":
            raise ArchiveError("invalid speaker notes member")
        for shape in root.iter(ns + "sp"):
            ph = shape.find(f"{ns}nvSpPr/{ns}nvPr/{ns}ph")
            if ph is None or ph.get("type") == "body":
                yield from _drawing_text(shape, drawing)


def _rich_string(item: ET.Element, ns: str) -> str:
    return "".join(
        (child.text or "") if child.tag == ns + "t" else child.findtext(ns + "t", "")
        for child in item if child.tag in (ns + "t", ns + "r")
    )


def _date_styles(pkg: _Package, part: str, links: dict[str, ET.Element], ns: str) -> set[str]:
    style_part = _find_related(links, part, "styles")
    if not style_part:
        return set()
    styles = pkg.xml(style_part)
    if styles.tag != ns + "styleSheet":
        return set()
    formats = set(_XLSX_BUILTIN_DATES)
    for fmt in styles.iterfind(f"{ns}numFmts/{ns}numFmt"):
        number = fmt.get("numFmtId")
        code = fmt.get("formatCode", "").strip().casefold()
        if code.startswith("[$-"):
            _, _, code = code.partition("]")
        if number and code in _XLSX_CUSTOM_DATES:
            formats.add(number)
    return {
        str(index) for index, style in enumerate(styles.iterfind(f"{ns}cellXfs/{ns}xf"))
        if style.get("applyNumberFormat") not in ("0", "false") and style.get("numFmtId") in formats
    }


def _date_cell(value: str, epoch: int, date_1904: bool) -> str:
    if len(value) > 64:
        return value
    with localcontext() as context:
        context.traps[InvalidOperation] = False
        serial = Decimal(value, context=context)
    if not serial.is_finite() or not (0 if date_1904 else 1) <= serial < 3_000_000:
        return value
    day = int(serial)
    if not date_1904:
        # Excel reserves serial 60 for the nonexistent 1900-02-29.
        if day == 60:
            return value
        day -= day > 60
    ordinal = epoch + day
    if ordinal > date.max.toordinal():
        return value
    day_date = date.fromordinal(ordinal)
    return f"{day_date.year}年{day_date.month}月{day_date.day}日"


def _sheet_notes(
    pkg: _Package, sheet: str, links: dict[str, ET.Element], ns: str,
) -> Iterator[str]:
    part = _find_related(links, sheet, "comments")
    if not part:
        return
    root = pkg.xml(part)
    if root.tag != ns + "comments":
        raise ArchiveError("invalid worksheet notes member")
    # Excel reserves tc={GUID} authors for legacy copies of threaded comments.
    threaded = {
        str(i) for i, author in enumerate(root.iterfind(f"{ns}authors/{ns}author"))
        if (author.text or "").startswith("tc={") and (author.text or "").endswith("}")
    }
    for note in root.iterfind(f"{ns}commentList/{ns}comment"):
        author_id = note.get("authorId", "0").lstrip("0") or "0"
        if author_id in threaded:
            continue
        ref = note.get("ref")
        for body in note.iterfind(ns + "text"):
            value = _rich_string(body, ns).strip()
            if ref and value:
                yield f"{ref} (Note): {value}"


def _sheet_extras(pkg: _Package, sheet: str, root: ET.Element, ns: str) -> Iterator[str]:
    drawings = root.findall(ns + "drawing")
    worksheet = root.tag == ns + "worksheet"
    if not drawings and not worksheet:
        return
    links = _relationships(pkg, sheet, optional=not drawings)
    drawing = (
        "{http://purl.oclc.org/ooxml/drawingml/main}" if "purl.oclc.org" in ns
        else "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    )
    for ref in drawings:
        part = _related(_link(links, ref), sheet, "drawing")
        contents = pkg.xml(part)
        xdr = _ns(
            contents, "wsDr", "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
            "http://purl.oclc.org/ooxml/drawingml/spreadsheetDrawing",
        )
        for body in contents.iterfind(f".//{xdr}sp/{xdr}txBody"):
            yield from _drawing_text(body, drawing)
        yield from _chart_text(pkg, part, contents, None, drawing)
    if worksheet:
        yield from _sheet_notes(pkg, sheet, links, ns)


def _consume_text_budget(remaining: int, size: int) -> int:
    remaining -= size
    if remaining < 0:
        raise ArchiveError("extracted text exceeds 10 MiB", "INGEST_FILE_TOO_LARGE")
    return remaining


def _sheets(pkg: _Package) -> Iterator[tuple[str, Iterator[str]]]:
    part = _find_related(_relationships(pkg, ""), "", "officeDocument", required=True)
    workbook = pkg.xml(part)
    ns = _ns(workbook, "workbook",
             "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
             "http://purl.oclc.org/ooxml/spreadsheetml/main")
    links = _relationships(pkg, part)
    date_styles = _date_styles(pkg, part, links, ns)
    date_1904 = any(
        props.get("date1904") in ("1", "true") for props in workbook.iterfind(ns + "workbookPr")
    )
    epoch = (date(1904, 1, 1) if date_1904 else date(1899, 12, 31)).toordinal()
    shared = _find_related(links, part, "sharedStrings")
    strings: list[str] = []
    if shared:
        table = pkg.xml(shared)
        if table.tag != ns + "sst":
            raise ArchiveError("invalid shared strings member")
        strings = [_rich_string(item, ns) for item in table.findall(ns + "si")]
    for sheet in workbook.findall(f"{ns}sheets/{ns}sheet"):
        name = sheet.get("name", "").strip()
        if not name:
            raise ArchiveError("missing sheet name")
        rel = _link(links, sheet)
        if rel.get("Type") in (_REL + "/chartsheet", _STRICT_REL + "/chartsheet"):
            sheet_part = _related(rel, part, "chartsheet")
            chart = pkg.xml(sheet_part)
            if chart.tag != ns + "chartsheet":
                raise ArchiveError("invalid chart sheet member")
            yield f"Sheet: {name}", chain((name,), _sheet_extras(pkg, sheet_part, chart, ns))
            continue
        sheet_part = _related(rel, part, "worksheet")
        root = pkg.xml(sheet_part)
        if root.tag != ns + "worksheet":
            raise ArchiveError("invalid worksheet member")
        yield f"Sheet: {name}", chain(
            (name,), _worksheet_rows(root, ns, strings, date_styles, epoch, date_1904),
            _sheet_extras(pkg, sheet_part, root, ns),
        )


def _worksheet_rows(
    root: ET.Element, ns: str, strings: list[str], date_styles: set[str],
    epoch: int, date_1904: bool,
) -> Iterator[str]:
    separator = " | "
    for row in root.iterfind(f"{ns}sheetData/{ns}row"):
        cells: list[str] = []
        remaining = MAX_UPLOAD_BYTES - 2
        for cell in row.iterfind(ns + "c"):
            kind = cell.get("t")
            value = cell.findtext(ns + "v", "")
            if kind == "s":
                index = int(value)
                if not 0 <= index < len(strings):
                    raise ArchiveError("invalid shared string index")
                value = strings[index]
            elif kind == "inlineStr":
                inline = cell.find(ns + "is")
                value = _rich_string(inline, ns) if inline is not None else ""
            elif value and kind in (None, "n") and cell.get("s", "0") in date_styles:
                value = _date_cell(value, epoch, date_1904)
            if value:
                ref = cell.get("r")
                text = f"{ref}: {value}" if ref else value
                remaining = _consume_text_budget(
                    remaining, len(text) + (len(separator) if cells else 0),
                )
                cells.append(text)
        if cells:
            yield separator.join(cells)


def _epub_font_obfuscation_only(
    pkg: _Package, part: str, manifest: list[ET.Element],
) -> bool:
    root = pkg.xml("META-INF/encryption.xml")
    if root.tag != _CONTAINER + "encryption" or not len(root):
        return False
    fonts: set[str] = set()
    other = {part, "mimetype", "META-INF/container.xml", "META-INF/encryption.xml"}
    for item in manifest:
        path = _target(part, item.get("href", ""))
        if item.get("media-type") in _EPUB_FONT_TYPES:
            fonts.add(path)
        else:
            other.add(path)
    fonts.difference_update(other)
    for record in root:
        if record.tag != _XMLENC + "EncryptedData":
            return False
        methods = record.findall(_XMLENC + "EncryptionMethod")
        ciphers = record.findall(_XMLENC + "CipherData")
        if len(methods) != 1 or len(ciphers) != 1:
            return False
        if methods[0].get("Algorithm") not in _EPUB_FONT_OBFUSCATION:
            return False
        cipher = ciphers[0]
        if len(cipher) != 1 or cipher[0].tag != _XMLENC + "CipherReference":
            return False
        path = _target("", cipher[0].get("URI", ""))
        entry = pkg.entries.get(path)
        if path not in fonts or entry is None or entry.is_dir():
            return False
    return True


def _svg_text_content(root: ET.Element) -> str:
    inline = {_SVG + "tspan", _SVG + "textPath", _SVG + "a"}
    parts = [root.text or ""]
    pending = [(iter(root), "")]
    while pending:
        children, tail = pending[-1]
        node = next(children, None)
        if node is None:
            pending.pop()
            parts.append(tail)
        elif node.tag in inline and node.get("display") != "none":
            parts.append(node.text or "")
            pending.append((iter(node), node.tail or ""))
        else:
            parts.append(node.tail or "")
    return "".join(parts).strip()


def _svg_page_text(root: ET.Element) -> Iterator[str]:
    if root.tag != _SVG + "svg":
        raise ArchiveError("invalid EPUB SVG document")
    containers = {_SVG + "svg", _SVG + "g", _SVG + "a"}
    pending = [iter((root,))]
    while pending:
        node = next(pending[-1], None)
        if node is None:
            pending.pop()
        elif node.get("display") == "none":
            continue
        elif node.tag == _SVG + "text":
            text = _svg_text_content(node)
            if text:
                yield text
        elif node.tag in containers:
            pending.append(iter(node))


def _epub_spine_item(
    items: dict[str, ET.Element], item_id: str, resolved: dict[str, ET.Element | None],
    media_types: frozenset[str],
) -> ET.Element | None:
    visited: set[str] = set()
    chapter = None
    while item_id and item_id not in visited:
        if item_id in resolved:
            chapter = resolved[item_id]
            break
        item = items.get(item_id)
        if item is None:
            break
        visited.add(item_id)
        if item.get("media-type") in media_types:
            chapter = item
            break
        item_id = item.get("fallback", "")
    for item_id in visited:
        resolved[item_id] = chapter
    return chapter


def _epub_local_path(base: str, href: str) -> str | None:
    try:
        return _target(base, href)
    except (ArchiveError, ValueError):
        return None


def _epub_svg_image(pkg: _Package, chapter: str, svg_paths: set[str], source: str) -> str:
    if "#" in source:
        return ""
    path = _epub_local_path(chapter, source)
    if path is None or path not in svg_paths:
        return ""
    return "\n".join(_svg_page_text(pkg.xml(path)))


def _chapters(pkg: _Package, chapter_text: _ChapterText) -> Iterator[tuple[str, Iterator[str]]]:
    container = pkg.xml("META-INF/container.xml")
    ref = container.find(f"{_CONTAINER}rootfiles/{_CONTAINER}rootfile")
    if container.tag != _CONTAINER + "container" or ref is None:
        raise ArchiveError("missing EPUB package document")
    part = _target("", ref.get("full-path", ""))
    book = pkg.xml(part)
    spine = book.find(_OPF + "spine")
    manifest = book.findall(f"{_OPF}manifest/{_OPF}item")
    items = {item.get("id", ""): item for item in manifest}
    if book.tag != _OPF + "package" or spine is None or "" in items or len(items) != len(manifest):
        raise ArchiveError("invalid EPUB spine or manifest")
    if "META-INF/encryption.xml" in pkg.entries and not _epub_font_obfuscation_only(
        pkg, part, manifest,
    ):
        raise ArchiveError("EPUB declares protected content", "INGEST_ARCHIVE_ENCRYPTED")
    html_items: dict[str, ET.Element | None] = {}
    svg_items: dict[str, ET.Element | None] = {}
    svg_paths = {
        path for item in manifest if item.get("media-type") in _EPUB_SVG_TYPES
        if (path := _epub_local_path(part, item.get("href", ""))) is not None
    }
    for number, entry in enumerate(spine.iterfind(_OPF + "itemref"), 1):
        item_id = entry.get("idref", "")
        if item_id not in items:
            raise ArchiveError("missing EPUB spine item")
        chapter = _epub_spine_item(items, item_id, html_items, _EPUB_HTML_TYPES)
        if chapter is not None:
            path = _target(part, chapter.get("href", ""))
            text = chapter_text(pkg.read(path), partial(_epub_svg_image, pkg, path, svg_paths))
            yield f"Section {number}", iter((text,))
            continue
        svg = _epub_spine_item(items, item_id, svg_items, _EPUB_SVG_TYPES)
        if svg is not None:
            yield f"Section {number}", _svg_page_text(
                pkg.xml(_target(part, svg.get("href", ""))),
            )


def extract_archive(
    data: bytes, kind: str, chapter_text: _ChapterText,
) -> tuple[str, tuple[tuple[str, str], ...]]:
    if kind in ("pptx", "xlsx") and data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise ArchiveError(
            "password-protected or legacy Office document", "INGEST_ARCHIVE_ENCRYPTED",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            pkg = _Package(archive)
            if kind == "pptx":
                sections = _slides(pkg)
            elif kind == "xlsx":
                sections = _sheets(pkg)
            else:
                sections = _chapters(pkg, chapter_text)
            extracted: list[tuple[str, str]] = []
            remaining = MAX_UPLOAD_BYTES
            for label, blocks in sections:
                text: list[str] = []
                for block in blocks:
                    remaining = _consume_text_budget(remaining, len(block) + 2)
                    if block.strip():
                        text.append(block)
                if text:
                    extracted.append((label, "\n\n".join(text)))
            return "\n\n".join(text for _, text in extracted), tuple(
                (label, text) for label, text in extracted if label
            )
    except (
        zipfile.BadZipFile, zlib.error, EOFError, ET.ParseError, LookupError, ValueError,
    ) as exc:
        raise ArchiveError(f"invalid {kind.upper()} archive or document metadata") from exc
