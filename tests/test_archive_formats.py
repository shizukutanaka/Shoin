import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from pypdf import PdfWriter

from shoin.cli import main
from shoin.ingest import IngestError, extract_file
from shoin.pipeline import _NoEmbed
from shoin.qa import ask
from shoin.search import retrieve
from shoin.store import Store

_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
_PPT = "http://schemas.openxmlformats.org/presentationml/2006/main"
_DRAWING = "http://schemas.openxmlformats.org/drawingml/2006/main"
_CHART = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_XLS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
_CHART_TEXT = "\n\n".join(("避難所の備蓄拠点", "飲料水", "中央公民館", "北地区防災倉庫"))


def _zip(members: dict[str, str]) -> bytes:
    with BytesIO() as output:
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            for name, text in members.items():
                archive.writestr(name, text)
        return output.getvalue()


def _rels(*links: tuple[str, str, str]) -> str:
    return (
        f'<Relationships xmlns="{_PACKAGE}">'
        + "".join(
            f'<Relationship Id="{ident}" Type="{_REL}/{kind}" Target="{target}"/>'
            for ident, kind, target in links
        )
        + "</Relationships>"
    )


def sample_pptx() -> bytes:
    def slide(text: str) -> str:
        return (
            f'<p:sld xmlns:p="{_PPT}" xmlns:a="{_DRAWING}"><p:cSld><p:spTree>'
            f'<p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>'
            '</p:spTree></p:cSld></p:sld>'
        )

    return _zip({
        "_rels/.rels": _rels(("main", "officeDocument", "ppt/presentation.xml")),
        "ppt/presentation.xml": (
            f'<p:presentation xmlns:p="{_PPT}" xmlns:r="{_REL}"><p:sldIdLst>'
            '<p:sldId id="256" r:id="second"/><p:sldId id="257" r:id="first"/>'
            '</p:sldIdLst></p:presentation>'
        ),
        "ppt/_rels/presentation.xml.rels": _rels(
            ("first", "slide", "slides/slide1.xml"), ("second", "slide", "/ppt/slides/slide2.xml")
        ),
        "ppt/slides/slide1.xml": slide("連絡先は管理課です。"),
        "ppt/slides/slide2.xml": slide("避難経路をご案内します。"),
        "ppt/slides/_rels/slide2.xml.rels": _rels(
            ("notes", "notesSlide", "../notesSlides/notesSlide7.xml")
        ),
        "ppt/notesSlides/notesSlide7.xml": (
            f'<p:notes xmlns:p="{_PPT}" xmlns:a="{_DRAWING}"><p:cSld><p:spTree>'
            '<p:sp><p:nvSpPr><p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr>'
            '<p:txBody><a:p><a:r><a:t>北階段を使います。</a:t></a:r></a:p></p:txBody></p:sp>'
            '<p:sp><p:nvSpPr><p:nvPr><p:ph type="sldNum"/></p:nvPr></p:nvSpPr>'
            '<p:txBody><a:p><a:r><a:t>不要なページ番号</a:t></a:r></a:p></p:txBody></p:sp>'
            '</p:spTree></p:cSld></p:notes>'
        ),
    })


def sample_chart_pptx(slide_text: str = "", label_kind: str = "strCache") -> bytes:
    shape = (
        f"<p:sp><p:txBody><a:p><a:r><a:t>{slide_text}</a:t></a:r></a:p></p:txBody></p:sp>"
        if slide_text else ""
    )
    points = (
        '<c:pt idx="0"><c:v>中央公民館</c:v></c:pt>'
        '<c:pt idx="1"><c:v>北地区防災倉庫</c:v></c:pt>'
    )
    count = '<c:ptCount val="2"/>'
    categories = {
        "strCache": (
            "<c:strRef><c:f>備蓄表!$A$2:$A$3</c:f>"
            f"<c:strCache>{count}{points}</c:strCache></c:strRef>"
        ),
        "strLit": f"<c:strLit>{count}{points}</c:strLit>",
        "multiLvlStrCache": (
            "<c:multiLvlStrRef><c:f>備蓄表!$A$2:$A$3</c:f><c:multiLvlStrCache>"
            f"{count}<c:lvl>{points}</c:lvl></c:multiLvlStrCache></c:multiLvlStrRef>"
        ),
    }
    return _zip({
        "_rels/.rels": _rels(("main", "officeDocument", "ppt/presentation.xml")),
        "ppt/presentation.xml": (
            f'<p:presentation xmlns:p="{_PPT}" xmlns:r="{_REL}"><p:sldIdLst>'
            '<p:sldId id="256" r:id="slide"/></p:sldIdLst></p:presentation>'
        ),
        "ppt/_rels/presentation.xml.rels": _rels(("slide", "slide", "slides/slide1.xml")),
        "ppt/slides/slide1.xml": (
            f'<p:sld xmlns:p="{_PPT}" xmlns:a="{_DRAWING}" xmlns:c="{_CHART}" '
            f'xmlns:r="{_REL}"><p:cSld><p:spTree>{shape}'
            f'<p:graphicFrame><a:graphic><a:graphicData uri="{_CHART}">'
            '<c:chart r:id="inventory"/></a:graphicData></a:graphic></p:graphicFrame>'
            '</p:spTree></p:cSld></p:sld>'
        ),
        "ppt/slides/_rels/slide1.xml.rels": _rels(
            ("inventory", "chart", "../charts/chart2.xml"),
            ("unused", "chart", "../charts/chart1.xml"),
        ),
        "ppt/charts/chart1.xml": (
            f'<c:chartSpace xmlns:c="{_CHART}" xmlns:a="{_DRAWING}"><c:chart>'
            '<c:title><c:tx><c:rich><a:p><a:r><a:t>旧集計</a:t></a:r></a:p>'
            '</c:rich></c:tx></c:title></c:chart></c:chartSpace>'
        ),
        "ppt/charts/chart2.xml": (
            f'<c:chartSpace xmlns:c="{_CHART}" xmlns:a="{_DRAWING}" xmlns:r="{_REL}">'
            '<c:chart><c:title><c:tx><c:rich><a:bodyPr/><a:p>'
            '<a:r><a:t>避難所の備蓄拠点</a:t></a:r></a:p></c:rich></c:tx></c:title>'
            '<c:plotArea><c:pieChart><c:ser><c:idx val="0"/><c:order val="0"/>'
            '<c:tx><c:v>飲料水</c:v></c:tx>'
            f"<c:cat>{categories[label_kind]}</c:cat>"
            '<c:val><c:numLit><c:ptCount val="2"/><c:pt idx="0"><c:v>20</c:v></c:pt>'
            '<c:pt idx="1"><c:v>30</c:v></c:pt></c:numLit></c:val></c:ser>'
            '</c:pieChart></c:plotArea></c:chart>'
            '<c:externalData r:id="workbook"/></c:chartSpace>'
        ),
        "ppt/charts/_rels/chart2.xml.rels": (
            f'<Relationships xmlns="{_PACKAGE}"><Relationship Id="workbook"'
            f' Type="{_REL}/package" Target="file:///備蓄表.xlsx" TargetMode="External"/>'
            '</Relationships>'
        ),
    })


def sample_xlsx() -> bytes:
    return _zip({
        "_rels/.rels": _rels(("main", "officeDocument", "xl/workbook.xml")),
        "xl/workbook.xml": (
            f'<workbook xmlns="{_XLS}" xmlns:r="{_REL}"><sheets>'
            '<sheet name="備品台帳" sheetId="2" r:id="inventory"/>'
            '<sheet name="保管場所" sheetId="1" r:id="location"/>'
            '</sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": _rels(
            ("location", "worksheet", "worksheets/sheet1.xml"),
            ("inventory", "worksheet", "worksheets/sheet2.xml"),
            ("strings", "sharedStrings", "sharedStrings.xml"),
        ),
        "xl/sharedStrings.xml": (
            f'<sst xmlns="{_XLS}"><si><r><t>予備</t></r><r><t>電源</t></r>'
            '<rPh sb="0" eb="2"><t>よび</t></rPh></si></sst>'
        ),
        "xl/worksheets/sheet2.xml": (
            f'<worksheet xmlns="{_XLS}"><sheetData><row>'
            '<c r="A1" t="s"><v>0</v></c>'
            '<c r="C1"><f>2+2</f><v>9</v></c><c r="D1"><f>6+6</f></c>'
            '</row></sheetData></worksheet>'
        ),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{_XLS}"><sheetData><row><c r="B1" t="inlineStr">'
            '<is><t>中央倉庫</t></is></c></row></sheetData></worksheet>'
        ),
    })


def sample_cell_note_xlsx() -> bytes:
    content = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    return _zip({
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{content}sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            f'ContentType="{content}worksheet+xml"/>'
            f'<Override PartName="/xl/comments1.xml" ContentType="{content}comments+xml"/>'
            '</Types>'
        ),
        "_rels/.rels": _rels(("main", "officeDocument", "xl/workbook.xml")),
        "xl/workbook.xml": (
            f'<workbook xmlns="{_XLS}" xmlns:r="{_REL}"><sheets>'
            '<sheet name="消防設備" sheetId="1" r:id="sheet"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": _rels(("sheet", "worksheet", "worksheets/sheet1.xml")),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{_XLS}"><sheetData><row r="4">'
            '<c r="A4" t="inlineStr"><is><t>点検担当は設備管理課です。</t></is></c>'
            '<c r="B4" t="inlineStr"><is><t>消火ポンプ</t></is></c>'
            '</row></sheetData></worksheet>'
        ),
        "xl/worksheets/_rels/sheet1.xml.rels": _rels(("notes", "comments", "../comments1.xml")),
        "xl/comments1.xml": (
            f'<comments xmlns="{_XLS}"><authors><author>設備管理課</author>'
            '<author>tc={7253A519-7404-45EB-9D4A-36FD11278FD7}</author></authors><commentList>'
            '<comment ref="B4" authorId="0"><text><r><t>消火ポンプの</t></r>'
            '<r><t>手動起動キーは北口防災室にあります。</t></r></text></comment>'
            '<comment ref="C4" authorId="1"><text><t>スレッドの互換表示</t></text></comment>'
            '</commentList></comments>'
        ),
    })


def sample_textbox_xlsx() -> bytes:
    def drawing(text: str) -> str:
        return (
            f'<xdr:wsDr xmlns:xdr="{_XDR}" xmlns:a="{_DRAWING}">'
            '<xdr:absoluteAnchor><xdr:pos x="0" y="0"/><xdr:ext cx="5000000" cy="500000"/>'
            '<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="1" name="保守用オブジェクト名"/>'
            '<xdr:cNvSpPr txBox="1"/></xdr:nvSpPr><xdr:spPr/>'
            '<xdr:txBody><a:bodyPr/><a:lstStyle/><a:p>'
            f'<a:r><a:t>夜間の</a:t></a:r><a:r><a:t>{text}</a:t></a:r>'
            '</a:p></xdr:txBody></xdr:sp><xdr:clientData/></xdr:absoluteAnchor></xdr:wsDr>'
        )

    content = "application/vnd.openxmlformats-officedocument."
    return _zip({
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            f'ContentType="{content}spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            f'ContentType="{content}spreadsheetml.worksheet+xml"/>'
            f'<Override PartName="/xl/drawings/drawing1.xml" ContentType="{content}drawing+xml"/>'
            f'<Override PartName="/xl/drawings/orphan.xml" ContentType="{content}drawing+xml"/>'
            '</Types>'
        ),
        "_rels/.rels": _rels(("main", "officeDocument", "xl/workbook.xml")),
        "xl/workbook.xml": (
            f'<workbook xmlns="{_XLS}" xmlns:r="{_REL}"><sheets>'
            '<sheet name="引継ぎ" sheetId="1" r:id="sheet"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": _rels(("sheet", "worksheet", "worksheets/sheet1.xml")),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{_XLS}" xmlns:r="{_REL}"><sheetData><row r="1">'
            '<c r="A1" t="inlineStr"><is><t>点検担当は設備管理課です。</t></is></c>'
            '</row></sheetData><drawing r:id="visual"/></worksheet>'
        ),
        "xl/worksheets/_rels/sheet1.xml.rels": _rels(
            ("visual", "drawing", "../drawings/drawing1.xml"),
            ("unused", "drawing", "../drawings/orphan.xml"),
        ),
        "xl/drawings/drawing1.xml": drawing("漏水時の緊急連絡先は守衛室の内線３１７です。"),
        "xl/drawings/orphan.xml": drawing("廃止済みの連絡先は内線９９９です。"),
    })


def sample_chart_xlsx(*, chart_sheet: bool) -> bytes:
    sheet = "chartsheet" if chart_sheet else "worksheet"
    part = f"{sheet}s/sheet1.xml"
    data = "" if chart_sheet else '<sheetData><row r="1"><c r="A1"><v>12</v></c></row></sheetData>'
    xdr = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
    return _zip({
        "_rels/.rels": _rels(("main", "officeDocument", "xl/workbook.xml")),
        "xl/workbook.xml": (
            f'<workbook xmlns="{_XLS}" xmlns:r="{_REL}"><sheets>'
            '<sheet name="月次点検" sheetId="1" r:id="report"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": _rels(("report", sheet, part)),
        f"xl/{part}": (
            f'<{sheet} xmlns="{_XLS}" xmlns:r="{_REL}">'
            f'{data}<drawing r:id="visual"/></{sheet}>'
        ),
        f"xl/{sheet}s/_rels/sheet1.xml.rels": _rels(
            ("visual", "drawing", "../drawings/drawing1.xml"),
        ),
        "xl/drawings/drawing1.xml": (
            f'<xdr:wsDr xmlns:xdr="{xdr}" xmlns:a="{_DRAWING}" xmlns:c="{_CHART}" xmlns:r="{_REL}">'
            '<xdr:absoluteAnchor><xdr:pos x="0" y="0"/><xdr:ext cx="4200000" cy="3000000"/>'
            '<xdr:graphicFrame><xdr:nvGraphicFramePr><xdr:cNvPr id="1" name="点検グラフ"/>'
            '<xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr>'
            '<xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm>'
            f'<a:graphic><a:graphicData uri="{_CHART}"><c:chart r:id="chart"/>'
            '</a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/>'
            '</xdr:absoluteAnchor></xdr:wsDr>'
        ),
        "xl/drawings/_rels/drawing1.xml.rels": _rels(
            ("chart", "chart", "../charts/chart1.xml"),
            ("orphan", "chart", "../charts/orphan.xml"),
        ),
        "xl/charts/chart1.xml": (
            f'<c:chartSpace xmlns:c="{_CHART}" xmlns:a="{_DRAWING}"><c:chart>'
            '<c:title><c:tx><c:rich><a:bodyPr/><a:p>'
            '<a:r><a:t>非常用発電機の予備燃料は北地区防災倉庫にあります。</a:t></a:r>'
            '</a:p></c:rich></c:tx></c:title>'
            '<c:plotArea><c:pieChart><c:ser><c:idx val="0"/><c:order val="0"/>'
            '<c:cat><c:strLit><c:ptCount val="1"/><c:pt idx="0"><c:v>軽油</c:v></c:pt>'
            '</c:strLit></c:cat><c:val><c:numLit><c:formatCode>General</c:formatCode>'
            '<c:ptCount val="1"/><c:pt idx="0"><c:v>12</c:v></c:pt>'
            '</c:numLit></c:val></c:ser></c:pieChart></c:plotArea></c:chart></c:chartSpace>'
        ),
        "xl/charts/orphan.xml": (
            f'<c:chartSpace xmlns:c="{_CHART}"><c:chart><c:title>'
            '<c:tx><c:v>旧版の指示</c:v></c:tx></c:title></c:chart></c:chartSpace>'
        ),
    })


def _dated_xlsx(date_1904: bool) -> bytes:
    flag, serial = (1, 44731) if date_1904 else (0, 46193)
    return _zip({
        "_rels/.rels": _rels(("main", "officeDocument", "xl/workbook.xml")),
        "xl/workbook.xml": (
            f'<workbook xmlns="{_XLS}" xmlns:r="{_REL}"><workbookPr date1904="{flag}"/>'
            '<sheets><sheet name="防災台帳" sheetId="1" r:id="inspection"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": _rels(
            ("inspection", "worksheet", "worksheets/sheet1.xml"), ("style", "styles", "styles.xml"),
        ),
        "xl/styles.xml": (
            f'<styleSheet xmlns="{_XLS}"><numFmts count="2">'
            '<numFmt numFmtId="164"'
            ' formatCode="[$-ja-JP]yyyy&quot;年&quot;m&quot;月&quot;d&quot;日&quot;"/>'
            '<numFmt numFmtId="165" formatCode="yyyy/mm/dd hh:mm"/></numFmts>'
            '<cellXfs count="4"><xf numFmtId="0"/><xf numFmtId="164"/>'
            '<xf numFmtId="14"/><xf numFmtId="165"/></cellXfs></styleSheet>'
        ),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{_XLS}"><sheetData><row r="1">'
            '<c r="A1" t="inlineStr"><is><t>次回消防点検日</t></is></c>'
            f'<c r="B1" s="1"><v>{serial}.5</v></c>'
            f'<c r="C1"><v>{serial}</v></c>'
            f'<c r="D1" s="2" t="n"><f>TODAY()</f><v>{serial}</v></c>'
            '<c r="E1" s="2"><v>60</v></c>'
            '<c r="F1" s="2"><v>0</v></c>'
            '<c r="G1" s="2"><v>1e9999999</v></c>'
            f'<c r="H1" s="3"><v>{serial}.5</v></c>'
            '<c r="I1" s="2"><f>TODAY()</f></c>'
            '<c r="J1" s="2"><v>1</v></c>'
            '<c r="K1" s="2"><v>61</v></c>'
            '</row></sheetData></worksheet>'
        ),
    })


def _epub_with_protection(*records: tuple[str, str], font_href: str = "fonts/和文.otf") -> bytes:
    with ZipFile(BytesIO(sample_epub())) as book:
        members = {name: book.read(name).decode() for name in book.namelist()}
    font = f'<item id="font" media-type="font/otf" href="{font_href}"/>'
    members["OPS/book.opf"] = members["OPS/book.opf"].replace("</manifest>", font + "</manifest>")
    members["OPS/fonts/和文.otf"] = "unused bundled font"
    entries = [
        f'<e:EncryptedData><e:EncryptionMethod Algorithm="{algorithm}"/>'
        f'<e:CipherData><e:CipherReference URI="{path}"/></e:CipherData></e:EncryptedData>'
        for algorithm, path in records
    ]
    members["META-INF/encryption.xml"] = (
        '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"'
        ' xmlns:e="http://www.w3.org/2001/04/xmlenc#">' + "".join(entries) + "</encryption>"
    )
    return _zip(members)


def sample_epub(
    second: str = "開館時刻は午前九時です。", *, protected: bool = False,
) -> bytes:
    members = {
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": (
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OPS/book.opf"'
            ' media-type="application/oebps-package+xml"/></rootfiles></container>'
        ),
        "OPS/book.opf": (
            '<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
            '<item id="a" media-type="application/xhtml+xml" href="text/a.xhtml"/>'
            '<item id="b" media-type="application/xhtml+xml" href="text/b%20page.xhtml"/>'
            '<item id="nav" media-type="application/xhtml+xml" href="navigation.xhtml"/>'
            '</manifest><spine><itemref idref="b"/><itemref idref="a"/></spine></package>'
        ),
        "OPS/text/a.xhtml": (
            '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>蔵書は'
            '<ruby>和紙<rp>（</rp><rt>わし</rt><rp>）</rp></ruby>で修復しました。'
            '</p></body></html>'
        ),
        "OPS/text/b page.xhtml": (
            f'<html xmlns="http://www.w3.org/1999/xhtml"><body><p>{second}</p></body></html>'
        ),
        "OPS/navigation.xhtml": "<html><body>索引には含めない</body></html>",
    }
    if protected:
        members["META-INF/encryption.xml"] = "<encryption/>"
    return _zip(members)


def _epub_with_spine_fallback(*, broken: bool = False) -> bytes:
    passage = "非常用発電機の鍵は防災室にあります。"
    with ZipFile(BytesIO(sample_epub(passage))) as book:
        members = {name: book.read(name).decode() for name in book.namelist()}
    fallback = "foreign" if broken else "b"
    spine = '<itemref idref="foreign"/>'
    if broken:
        spine += '<itemref idref="a"/>'
    members["OPS/book.opf"] = members["OPS/book.opf"].replace(
        "</manifest>",
        '<item id="foreign" media-type="application/pdf" href="handbook.pdf" fallback="alternate"/>'
        f'<item id="alternate" media-type="application/pdf" href="alternate.pdf"'
        f' fallback="{fallback}"/>'
        "</manifest>",
    ).replace('<itemref idref="b"/><itemref idref="a"/>', spine)
    output = BytesIO(_zip(members))
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    foreign_pdf = BytesIO()
    writer.write(foreign_pdf)
    with ZipFile(output, "a", ZIP_DEFLATED) as book:
        for name in ("handbook.pdf", "alternate.pdf"):
            book.writestr(f"OPS/{name}", foreign_pdf.getvalue())
    return output.getvalue()


def sample_svg_epub(*, fallback: bool = False) -> bytes:
    with ZipFile(BytesIO(sample_epub("日本語の代替本文を表示します。"))) as book:
        members = {name: book.read(name).decode() for name in book.namelist()}
    fallback_attr = ' fallback="b"' if fallback else ""
    members["OPS/book.opf"] = members["OPS/book.opf"].replace(
        "</manifest>",
        '<item id="svg" media-type="image/svg+xml" href="pages/停電.svg"'
        f'{fallback_attr}/></manifest>',
    ).replace('<itemref idref="b"/><itemref idref="a"/>', '<itemref idref="svg"/>')
    members["OPS/pages/停電.svg"] = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600">'
        '<title>内部プレビュー名</title><defs><text>未使用の図版</text></defs>'
        '<g><text x="20" y="60">非常用発電機の<tspan>鍵</tspan>'
        '<desc>表示しない説明</desc>は防災室にあります。</text></g>'
        '<g display="none"><text>廃止された案内</text></g>'
        '<text x="20" y="100">受付に声をかけてください。</text>'
        '</svg>'
    )
    return _zip(members)


def sample_embedded_svg_epub() -> bytes:
    with ZipFile(BytesIO(sample_svg_epub())) as book:
        members = {name: book.read(name).decode() for name in book.namelist()}
    members["OPS/book.opf"] = members["OPS/book.opf"].replace(
        "</manifest>",
        '<item id="unused" media-type="image/svg+xml" href="pages/旧版.svg"/></manifest>',
    ).replace('<itemref idref="svg"/>', '<itemref idref="b"/>')
    members["OPS/text/b page.xhtml"] = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>停電対応</title></head><body>'
        '<p>受付簿は管理室にあります。</p>'
        '<img src="../pages/%E5%81%9C%E9%9B%BB.svg" alt="停電時手順"/>'
        '<img src="https://example.invalid/remote.svg" alt="外部画像"/>'
        '<template><img src="../pages/旧版.svg" alt="旧版"/></template>'
        '<img src="../pages/旧版.svg" hidden="hidden"/>'
        '<img src="../pages/旧版.svg#preview" alt="部分表示"/>'
        '<img src="../pages/未登録.svg" alt="未登録"/>'
        '<p>点検結果を記録してください。</p></body></html>'
    )
    obsolete = '<svg xmlns="http://www.w3.org/2000/svg"><text>索引に不要な文章</text></svg>'
    members["OPS/pages/旧版.svg"] = obsolete
    members["OPS/pages/未登録.svg"] = obsolete
    return _zip(members)


def _epub_with_chapter(chapter: bytes) -> bytes:
    with ZipFile(BytesIO(sample_epub())) as book:
        members = {name: book.read(name) for name in book.namelist()}
    members["OPS/text/b page.xhtml"] = chapter
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return output.getvalue()


class TestArchiveFormats(unittest.TestCase):
    def test_epub_offline_citations_identify_reading_order_sections(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "図書館案内.epub"
            path.write_bytes(sample_epub())
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("図書館案内").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                [source] = store.sources_for_notebook(nb)
                for query, section, passage, other in (
                    ("開館時刻", "Section 1", "開館時刻は午前九時です。", "蔵書"),
                    ("和紙で修復", "Section 2", "蔵書は和紙で修復しました。", "開館時刻"),
                ):
                    with self.subTest(section=section):
                        answer = ask(store, _NoEmbed(), nb, query, persist=False)
                        self.assertTrue(answer.degraded)
                        self.assertEqual(answer.report.get("source_contexts"), {"S1": section})
                        excerpt = answer.report["source_excerpts"]["S1"]
                        self.assertIn(passage, excerpt)
                        self.assertNotIn(other, excerpt)
                store.update_source_title(source.id, "図書館改訂版" * 50, source.origin)
                answer = ask(store, _NoEmbed(), nb, "和紙で修復", persist=False)
                self.assertEqual(answer.report.get("source_contexts"), {"S1": "Section 2"})

    def test_xlsx_offline_citations_identify_the_matched_worksheet(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "備品.xlsx"
            path.write_bytes(sample_xlsx())
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("備品").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                [source] = store.sources_for_notebook(nb)
                for query, sheet, expected, unexpected in (
                    (
                        "予備電源", "備品台帳",
                        "A1: 予備電源 | C1: 9", "B1: 中央倉庫",
                    ),
                    ("中央倉庫", "保管場所", "B1: 中央倉庫", "A1: 予備電源"),
                ):
                    with self.subTest(sheet=sheet):
                        answer = ask(store, _NoEmbed(), nb, query, persist=False)
                        self.assertTrue(answer.degraded)
                        self.assertEqual(
                            answer.report.get("source_contexts"), {"S1": f"Sheet: {sheet}"},
                        )
                        excerpt = answer.report["source_excerpts"]["S1"]
                        self.assertIn(expected, excerpt)
                        self.assertNotIn(unexpected, excerpt)
                store.update_source_title(source.id, "備品改訂版" * 60, source.origin)
                answer = ask(store, _NoEmbed(), nb, "中央倉庫", persist=False)
                self.assertEqual(
                    answer.report.get("source_contexts"), {"S1": "Sheet: 保管場所"},
                )

    def test_xlsx_offline_citation_keeps_same_row_cells_together(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "備品.xlsx"
            path.write_bytes(sample_xlsx())
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("備品台帳").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                answer = ask(store, _NoEmbed(), nb, "予備電源")
            self.assertTrue(answer.degraded)
            excerpt = answer.report["source_excerpts"]["S1"]
            self.assertIn("A1: 予備電源 | C1: 9", excerpt)
            self.assertIn(excerpt, answer.text)

    def test_pptx_offline_citations_name_the_slide_in_presentation_order(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "館内案内.pptx"
            path.write_bytes(sample_pptx())
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("館内案内").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                [source] = store.sources_for_notebook(nb)
                for question, slide, excerpt in (
                    ("北階段", "Slide 1", "北階段を使います。"),
                    ("連絡先 管理課", "Slide 2", "連絡先は管理課です。"),
                ):
                    with self.subTest(slide=slide):
                        answer = ask(store, _NoEmbed(), nb, question, persist=False)
                        self.assertTrue(answer.degraded)
                        self.assertEqual(answer.report.get("source_contexts"), {"S1": slide})
                        self.assertIn(excerpt, answer.report["source_excerpts"]["S1"])
                        if slide == "Slide 1":
                            self.assertNotIn(
                                "連絡先は管理課です。", answer.report["source_excerpts"]["S1"],
                            )
                store.update_source_title(source.id, "改訂版" * 85, source.origin)
                answer = ask(store, _NoEmbed(), nb, "北階段", persist=False)
                self.assertEqual(answer.report.get("source_contexts"), {"S1": "Slide 1"})

    def test_pptx_table_keeps_japanese_labels_and_values_in_the_same_citation(self) -> None:
        def paragraph(text: str) -> str:
            return f"<a:p><a:r><a:t>{text}</a:t></a:r></a:p>"

        rows = [
            ("受付区分", "連絡先", "備考"),
            ("夜間の設備故障", "守衛室の内線３１７", ""),
            ("日中の設備故障", "設備管理課の内線２０１", "平日のみ"),
        ]
        table = (
            "<a:tbl><a:tblPr/><a:tblGrid>"
            + '<a:gridCol w="1200000"/>' * 3
            + "</a:tblGrid>"
            + "".join(
                '<a:tr h="450000">' + "".join(
                    "<a:tc><a:txBody><a:bodyPr/><a:lstStyle/>"
                    + paragraph(text) + "</a:txBody><a:tcPr/></a:tc>"
                    for text in row
                ) + "</a:tr>"
                for row in rows
            )
            + "</a:tbl>"
        )
        path_members = {
            "_rels/.rels": _rels(("main", "officeDocument", "ppt/presentation.xml")),
            "ppt/presentation.xml": (
                f'<p:presentation xmlns:p="{_PPT}" xmlns:r="{_REL}"><p:sldIdLst>'
                '<p:sldId id="256" r:id="slide"/></p:sldIdLst></p:presentation>'
            ),
            "ppt/_rels/presentation.xml.rels": _rels(("slide", "slide", "slides/slide1.xml")),
            "ppt/slides/slide1.xml": (
                f'<p:sld xmlns:p="{_PPT}" xmlns:a="{_DRAWING}"><p:cSld><p:spTree>'
                f'<p:sp><p:txBody>{paragraph("連絡先一覧")}</p:txBody></p:sp>'
                f'<p:graphicFrame><a:graphic><a:graphicData uri="{_DRAWING}/table">'
                f'{table}</a:graphicData></a:graphic></p:graphicFrame>'
                f'<p:sp><p:txBody>{paragraph("受付後は担当者へ共有します。")}</p:txBody></p:sp>'
                '</p:spTree></p:cSld></p:sld>'
            ),
        }
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "設備引継ぎ.pptx"
            path.write_bytes(_zip(path_members))
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("設備引継ぎ").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                answer = ask(store, _NoEmbed(), nb, "夜間の設備故障 連絡先")
            self.assertTrue(answer.degraded)
            excerpt = answer.report["source_excerpts"]["S1"]
            self.assertIn("夜間の設備故障 | 守衛室の内線３１７", excerpt)
            self.assertIn(excerpt, answer.text)
            self.assertEqual(
                extract_file(path).text.split("\n\n"),
                [
                    "連絡先一覧",
                    *(" | ".join(row).strip() for row in rows),
                    "受付後は担当者へ共有します。",
                ],
            )

    def test_pptx_chart_only_slide_imports_saved_japanese_labels(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "備蓄拠点.pptx"
            path.write_bytes(sample_chart_pptx())
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("避難所の備蓄").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                hits = retrieve(store, nb, "北地区防災倉庫", k=1)
            self.assertEqual(len(hits), 1)
            self.assertIn("北地区防災倉庫", hits[0].text)
            self.assertEqual(extract_file(path).text, _CHART_TEXT)

    def test_pptx_chart_indexes_inline_and_multilevel_labels(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "備蓄拠点.pptx"
            for kind in ("strLit", "multiLvlStrCache"):
                with self.subTest(kind=kind):
                    path.write_bytes(sample_chart_pptx(label_kind=kind))
                    self.assertEqual(extract_file(path).text, _CHART_TEXT)

    def test_pptx_import_indexes_japanese_smartart(self) -> None:
        diagram = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
        passage = "非常用発電機の鍵は防災室にあります。"
        pptx = _zip({
            "_rels/.rels": _rels(("office", "officeDocument", "ppt/presentation.xml")),
            "ppt/presentation.xml": (
                f'<p:presentation xmlns:p="{_PPT}" xmlns:r="{_REL}"><p:sldIdLst>'
                '<p:sldId id="256" r:id="slide"/></p:sldIdLst></p:presentation>'
            ),
            "ppt/_rels/presentation.xml.rels": _rels(("slide", "slide", "slides/slide1.xml")),
            "ppt/slides/slide1.xml": (
                f'<p:sld xmlns:p="{_PPT}" xmlns:a="{_DRAWING}" xmlns:dgm="{diagram}" '
                f'xmlns:r="{_REL}"><p:cSld><p:spTree>'
                '<p:sp><p:txBody><a:p><a:r><a:t>停電時の手順</a:t></a:r></a:p></p:txBody></p:sp>'
                f'<p:graphicFrame><a:graphic><a:graphicData uri="{diagram}">'
                '<dgm:relIds r:dm="nodes"/></a:graphicData></a:graphic></p:graphicFrame>'
                '</p:spTree></p:cSld></p:sld>'
            ),
            "ppt/slides/_rels/slide1.xml.rels": _rels(
                ("nodes", "diagramData", "../diagrams/data1.xml"),
            ),
            "ppt/diagrams/data1.xml": (
                f'<dgm:dataModel xmlns:dgm="{diagram}" xmlns:a="{_DRAWING}"><dgm:ptLst>'
                '<dgm:pt modelId="1"><dgm:t><a:p>'
                f'<a:r><a:t>{passage}</a:t></a:r></a:p></dgm:t></dgm:pt>'
                '<dgm:pt modelId="2"><dgm:prSet phldr="1"/><dgm:t><a:p><a:r>'
                '<a:t>ここに文字を入力</a:t></a:r></a:p></dgm:t></dgm:pt>'
                '</dgm:ptLst></dgm:dataModel>'
            ),
        })
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "停電手順.pptx"
            path.write_bytes(pptx)
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("停電時手順").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                hits = retrieve(store, nb, "非常用発電機の鍵", k=1)
            self.assertEqual(len(hits), 1)
            self.assertIn(passage, hits[0].text)
            self.assertEqual(extract_file(path).text, f"停電時の手順\n\n{passage}")

    def test_epub_xml_declared_legacy_japanese_chapters_are_readable(self) -> None:
        passage = "夜間の受付は管理室です。"
        for encoding, declared in (
            ("euc_jp", "EUC-JP"),
            ("iso2022_jp", "ISO-2022-JP"),
        ):
            chapter = (
                f'<?xml version="1.0" encoding="{declared}"?>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                f"<p>{passage}</p>"
                "</body></html>"
            ).encode(encoding)
            with self.subTest(encoding=encoding), TemporaryDirectory() as tmp:
                path = Path(tmp) / "資料.epub"
                path.write_bytes(_epub_with_chapter(chapter))
                self.assertEqual(
                    extract_file(path).text,
                    f"{passage}\n\n蔵書は和紙で修復しました。",
                )

    def test_epub_meta_declared_euc_jp_chapter_is_readable(self) -> None:
        passage = "休日の相談窓口は東口です。"
        chapter = (
            '<html xmlns="http://www.w3.org/1999/xhtml"><head>'
            '<meta charset="EUC-JP"/></head><body>'
            f"<p>{passage}</p>"
            "</body></html>"
        ).encode("euc_jp")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "資料.epub"
            path.write_bytes(_epub_with_chapter(chapter))
            self.assertEqual(
                extract_file(path).text,
                f"{passage}\n\n蔵書は和紙で修復しました。",
            )

    def test_epub_undeclared_shift_jis_and_utf8_chapters_still_decode(self) -> None:
        passage = "開館時刻は午前九時です。"
        for encoding in ("shift_jis", "utf-8"):
            chapter = (
                '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                f"<p>{passage}</p>"
                "</body></html>"
            ).encode(encoding)
            with self.subTest(encoding=encoding), TemporaryDirectory() as tmp:
                path = Path(tmp) / "資料.epub"
                path.write_bytes(_epub_with_chapter(chapter))
                self.assertEqual(
                    extract_file(path).text,
                    f"{passage}\n\n蔵書は和紙で修復しました。",
                )

    def test_epub_import_indexes_japanese_spine_fallback(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "停電時手順.epub"
            path.write_bytes(_epub_with_spine_fallback())
            passage = "非常用発電機の鍵は防災室にあります。"
            self.assertEqual(extract_file(path).text, passage)
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("停電時手順").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                hits = retrieve(store, nb, "非常用発電機の鍵", k=1)
                self.assertEqual(len(hits), 1)
                self.assertIn(passage, hits[0].text)

    def test_epub_spine_fallback_cycle_does_not_lose_readable_chapter(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "蔵書.epub"
            path.write_bytes(_epub_with_spine_fallback(broken=True))
            self.assertEqual(extract_file(path).text, "蔵書は和紙で修復しました。")

    def test_epub_import_indexes_japanese_svg_spine_text(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "停電時手順.epub"
            path.write_bytes(sample_svg_epub())
            passage = "非常用発電機の鍵は防災室にあります。"
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("停電時手順").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                hits = retrieve(store, nb, "非常用発電機の鍵", k=1)
                answer = ask(store, _NoEmbed(), nb, "非常用発電機の鍵", persist=False)
            self.assertEqual(len(hits), 1)
            self.assertIn(passage, hits[0].text)
            self.assertEqual(answer.report.get("source_contexts"), {"S1": "Section 1"})
            self.assertEqual(extract_file(path).text, f"{passage}\n\n受付に声をかけてください。")

    def test_epub_indexes_manifest_svg_embedded_in_xhtml_reading_order(self) -> None:
        passage = "非常用発電機の鍵は防災室にあります。"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "停電時手順.epub"
            path.write_bytes(sample_embedded_svg_epub())
            self.assertEqual(
                extract_file(path).text,
                f"受付簿は管理室にあります。\n{passage}\n受付に声をかけてください。"
                "\n点検結果を記録してください。",
            )
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("停電時手順").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                [hit] = retrieve(store, nb, "非常用発電機の鍵", k=1)
                self.assertIn(passage, hit.text)

    def test_epub_svg_with_xhtml_fallback_preserves_existing_chapter(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "停電時手順.epub"
            path.write_bytes(sample_svg_epub(fallback=True))
            self.assertEqual(extract_file(path).text, "日本語の代替本文を表示します。")

    def test_xlsx_indexes_saved_japanese_chart_text_on_both_sheet_types(self) -> None:
        passage = "非常用発電機の予備燃料は北地区防災倉庫にあります。"
        for chart_sheet in (True, False):
            with self.subTest(chart_sheet=chart_sheet), TemporaryDirectory() as tmp:
                path = Path(tmp) / "月次点検.xlsx"
                path.write_bytes(sample_chart_xlsx(chart_sheet=chart_sheet))
                cells = "" if chart_sheet else "\n\nA1: 12"
                self.assertEqual(
                    extract_file(path).text, f"月次点検{cells}\n\n{passage}\n\n軽油",
                )
                db = str(Path(tmp) / "index.sqlite3")
                with Store(db) as store:
                    nb = store.create_notebook("防災").id
                with redirect_stdout(StringIO()):
                    self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
                with Store(db) as store:
                    [hit] = retrieve(store, nb, "非常用発電機の予備燃料", k=1)
                    self.assertIn(passage, hit.text)

    def test_xlsx_indexes_japanese_cell_notes_with_cell_references(self) -> None:
        passage = "B4 (Note): 消火ポンプの手動起動キーは北口防災室にあります。"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "消防設備台帳.xlsx"
            path.write_bytes(sample_cell_note_xlsx())
            self.assertEqual(
                extract_file(path).text,
                f"消防設備\n\nA4: 点検担当は設備管理課です。 | B4: 消火ポンプ\n\n{passage}",
            )
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("設備管理").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                [hit] = retrieve(store, nb, "手動起動キー", k=1)
                self.assertIn(passage, hit.text)

    def test_xlsx_indexes_attached_textbox_with_japanese_evidence(self) -> None:
        passage = "夜間の漏水時の緊急連絡先は守衛室の内線３１７です。"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "設備点検引継ぎ.xlsx"
            path.write_bytes(sample_textbox_xlsx())
            self.assertEqual(
                extract_file(path).text, f"引継ぎ\n\nA1: 点検担当は設備管理課です。\n\n{passage}",
            )
            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("設備管理").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                [hit] = retrieve(store, nb, "漏水時の緊急連絡先", k=1)
                self.assertIn(passage, hit.text)

    def test_japanese_date_search_finds_xlsx_calendar_values(self) -> None:
        for date_1904 in (False, True):
            with self.subTest(date_1904=date_1904), TemporaryDirectory() as tmp:
                path = Path(tmp) / "消防点検台帳.xlsx"
                path.write_bytes(_dated_xlsx(date_1904))
                text = extract_file(path).text
                serial = 44731 if date_1904 else 46193
                self.assertIn("A1: 次回消防点検日 | B1: 2026年6月20日", text)
                self.assertIn(f"C1: {serial} | D1: 2026年6月20日", text)
                self.assertIn("E1: 1904年3月1日" if date_1904 else "E1: 60", text)
                self.assertIn("F1: 1904年1月1日" if date_1904 else "F1: 0", text)
                self.assertIn("G1: 1e9999999", text)
                self.assertIn(f"H1: {serial}.5", text)
                self.assertNotIn("TODAY()", text)
                self.assertNotIn("I1:", text)
                self.assertIn("J1: 1904年1月2日" if date_1904 else "J1: 1900年1月1日", text)
                self.assertIn("K1: 1904年3月2日" if date_1904 else "K1: 1900年3月1日", text)
                db = str(Path(tmp) / "index.sqlite3")
                with Store(db) as store:
                    nb = store.create_notebook("防災").id
                with redirect_stdout(StringIO()):
                    args = ["--db", db, "add", str(nb), str(path)]
                    self.assertEqual(main(args, _NoEmbed()), 0)
                with Store(db) as store:
                    hits = retrieve(store, nb, "2026年6月20日", k=1)
                    self.assertEqual(len(hits), 1)
                    self.assertIn("B1: 2026年6月20日", hits[0].text)

    def test_epub_with_obfuscated_japanese_font_imports_readable_chapters(self) -> None:
        target = "OPS/fonts/%E5%92%8C%E6%96%87.otf"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "館内手順.epub"
            path.write_bytes(sample_epub())
            expected = extract_file(path).text
            for algorithm in ("http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"):
                with self.subTest(algorithm=algorithm):
                    path.write_bytes(_epub_with_protection((algorithm, target)))
                    self.assertEqual(extract_file(path).text, expected)

            db = str(Path(tmp) / "index.sqlite3")
            with Store(db) as store:
                nb = store.create_notebook("図書館").id
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", db, "add", str(nb), str(path)], _NoEmbed()), 0)
            with Store(db) as store:
                hit = retrieve(store, nb, "和紙で修復", k=1)[0]
                self.assertIn("蔵書は和紙で修復しました。", hit.text)

    def test_epub_with_protected_chapter_or_unknown_method_is_still_rejected(self) -> None:
        font_algorithm = "http://www.idpf.org/2008/embedding"
        chapter = "OPS/text/a.xhtml"
        font = "OPS/fonts/%E5%92%8C%E6%96%87.otf"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "保護された本.epub"
            cases = (
                (((font_algorithm, font), (font_algorithm, chapter)), "fonts/和文.otf"),
                ((("http://www.w3.org/2001/04/xmlenc#aes128-cbc", font),), "fonts/和文.otf"),
                (((font_algorithm, chapter),), "text/a.xhtml"),
            )
            for records, href in cases:
                with self.subTest(records=records, href=href):
                    path.write_bytes(_epub_with_protection(*records, font_href=href))
                    with self.assertRaises(IngestError) as ctx:
                        extract_file(path)
                    self.assertEqual(ctx.exception.code, "INGEST_ARCHIVE_ENCRYPTED")

    def test_extracts_japanese_text_in_document_order(self) -> None:
        for ext, data, text in (
            (
                "pptx", sample_pptx(),
                "避難経路をご案内します。\n\n北階段を使います。\n\n連絡先は管理課です。",
            ),
            (
                "xlsx", sample_xlsx(),
                "備品台帳\n\nA1: 予備電源 | C1: 9\n\n保管場所\n\nB1: 中央倉庫",
            ),
            ("epub", sample_epub(), "開館時刻は午前九時です。\n\n蔵書は和紙で修復しました。"),
        ):
            with self.subTest(ext=ext), TemporaryDirectory() as tmp:
                path = Path(tmp) / f"資料.{ext}"
                path.write_bytes(data)
                result = extract_file(path)
                self.assertEqual((result.kind, result.title, result.text), (ext, path.name, text))

    def test_folder_import_and_watch_refresh(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "index.sqlite3"
            folder = root / "documents"
            folder.mkdir()
            (folder / "案内.pptx").write_bytes(sample_pptx())
            (folder / "備品.xlsx").write_bytes(sample_xlsx())
            book = folder / "蔵書.epub"
            book.write_bytes(sample_epub())
            with Store(db) as store:
                nb = store.create_notebook("資料")
            with redirect_stdout(StringIO()):
                args = ["--db", str(db), "add", str(nb.id), str(folder)]
                self.assertEqual(main(args, _NoEmbed()), 0)
            with Store(db) as store:
                cases = (("北階段", "pptx"), ("予備電源", "xlsx"), ("和紙で修復", "epub"))
                for query, kind in cases:
                    hit = retrieve(store, nb.id, query, k=1)[0]
                    self.assertEqual(store.get_source(hit.source_id).kind, kind)
                source_ids = [s.id for s in store.sources_for_notebook(nb.id)]
            book.write_bytes(sample_epub("開館時刻は午前十時です。"))
            with redirect_stdout(StringIO()):
                self.assertEqual(
                    main(["--db", str(db), "watch", str(nb.id), str(folder), "--once"], _NoEmbed()),
                    0,
                )
            with Store(db) as store:
                self.assertEqual([s.id for s in store.sources_for_notebook(nb.id)], source_ids)
                hit = retrieve(store, nb.id, "午前十時", k=1)[0]
                self.assertIn("開館時刻は午前十時です。", hit.text)

    def test_rejects_corrupt_protected_and_oversized_archives(self) -> None:
        for ext, data, code in (
            ("pptx", b"not a zip", "INGEST_PARSE_FAILED"),
            ("xlsx", bytes.fromhex("D0CF11E0A1B11AE1"), "INGEST_ARCHIVE_ENCRYPTED"),
            ("epub", sample_epub(protected=True), "INGEST_ARCHIVE_ENCRYPTED"),
            ("pptx", _zip({"_rels/.rels": "<!DOCTYPE example><example/>"}), "INGEST_PARSE_FAILED"),
            ("epub", sample_epub("長文" * 2048), "INGEST_FILE_TOO_LARGE"),
        ):
            with self.subTest(ext=ext, code=code), TemporaryDirectory() as tmp:
                path = Path(tmp) / f"資料.{ext}"
                path.write_bytes(data)
                with patch("shoin.archive.MAX_UPLOAD_BYTES", 2048):
                    with self.assertRaises(IngestError) as ctx:
                        extract_file(path)
                self.assertEqual(ctx.exception.code, code)
                self.assertIn(path.name, str(ctx.exception))

    def test_direct_cli_import_mentions_corrupt_filename(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "index.sqlite3"
            path = root / "破損.xlsx"
            path.write_bytes(b"not a zip")
            with Store(db) as store:
                nb = store.create_notebook("資料")
            with redirect_stderr(StringIO()) as err:
                args = ["--db", str(db), "add", str(nb.id), str(path)]
                self.assertEqual(main(args, _NoEmbed()), 1)
            self.assertIn(path.name, err.getvalue())
            self.assertIn("INGEST_PARSE_FAILED", err.getvalue())
