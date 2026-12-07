import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
)

from shoin.citation import make_report
from shoin.ingest import extract_file, pdf_to_text
from shoin.ocr import OCRError
from shoin.pipeline import index_source
from shoin.qa import build_context
from shoin.search import retrieve
from shoin.store import Store

_HEADER = "Regional Emergency Response and Evacuation Plan"


def _pdf(
    pages: list[list[tuple[int, str]]], *,
    japanese: bool = False, scanned: frozenset[int] = frozenset(),
    form_depth: int = 0,
    inline_scanned: frozenset[int] = frozenset(),
) -> bytes:
    writer = PdfWriter()
    fonts = DictionaryObject({
        NameObject("/F1"): DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }),
    })
    if japanese:
        fonts[NameObject("/F1")] = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type0"),
            NameObject("/BaseFont"): NameObject("/HeiseiKakuGo-W5"),
            NameObject("/Encoding"): NameObject("/Identity-H"),
            NameObject("/DescendantFonts"): ArrayObject([DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/CIDFontType0"),
                NameObject("/BaseFont"): NameObject("/HeiseiKakuGo-W5"),
            })]),
        })

    def encoded(line: str) -> str:
        return f"<{line.encode('utf-16-be').hex()}>" if japanese else f"({line})"

    for number, rows in enumerate(pages, 1):
        page = writer.add_blank_page(612, 792)
        resources = DictionaryObject({NameObject("/Font"): fonts})
        page[NameObject("/Resources")] = resources
        commands = []
        if number in scanned:
            image = DecodedStreamObject()
            image.update({
                NameObject("/Type"): NameObject("/XObject"),
                NameObject("/Subtype"): NameObject("/Image"),
                NameObject("/Width"): NumberObject(1),
                NameObject("/Height"): NumberObject(1),
                NameObject("/BitsPerComponent"): NumberObject(8),
                NameObject("/ColorSpace"): NameObject("/DeviceGray"),
            })
            image.set_data(b"\xff")
            resources[NameObject("/XObject")] = DictionaryObject({
                NameObject("/Scan"): writer._add_object(image),
            })
            for _ in range(form_depth):
                form = DecodedStreamObject()
                form.update({
                    NameObject("/Type"): NameObject("/XObject"),
                    NameObject("/Subtype"): NameObject("/Form"),
                    NameObject("/BBox"): ArrayObject([NumberObject(v) for v in (0, 0, 1, 1)]),
                    NameObject("/Resources"): DictionaryObject({
                        NameObject("/XObject"): resources["/XObject"],
                    }),
                })
                form.set_data(b"/Scan Do")
                resources[NameObject("/XObject")] = DictionaryObject({
                    NameObject("/Scan"): writer._add_object(form),
                })
            commands.append("q 612 0 0 792 0 0 cm /Scan Do Q")
        if number in inline_scanned:
            commands.append("q 612 0 0 792 0 0 cm BI /W 1 /H 1 /BPC 8 /CS /G /F /AHx ID ff> EI Q")
        stream = DecodedStreamObject()
        commands.extend(
            f"BT /F1 10 Tf 54 {y} Td {encoded(line)} Tj ET" for y, line in rows
        )
        stream.set_data("\n".join(commands).encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with BytesIO() as output:
        writer.write(output)
        return output.getvalue()


class TestPdfMargins(unittest.TestCase):
    def test_numbered_inline_scan_uses_ocr_without_replacing_native_body_text(self) -> None:
        data = _pdf(
            [[(24, "1")], [(695, "受付は本館です。"), (24, "2")]],
            japanese=True, inline_scanned=frozenset({1, 2}),
        )
        body = "予備電源は中央倉庫にあります。"
        with TemporaryDirectory() as folder, Store(":memory:") as store:
            path = Path(folder) / "防災点検報告書.pdf"
            path.write_bytes(data)
            native = "受付は本館です。\n2"
            self.assertEqual(pdf_to_text(data), (f"1\n\n{native}", 0))
            nb = store.create_notebook("防災")
            with patch("shoin.ingest.scan", return_value={1: body}) as scan:
                result = index_source(store, nb.id, str(path))
            scan.assert_called_once_with(data, "pdf", pages=[1])
            self.assertEqual(result.pages_failed, 0)
            [hit] = retrieve(store, nb.id, "中央倉庫", k=1)
            self.assertEqual(hit.text, body)
            self.assertTrue(hit.context.endswith(" > Page 1 (OCR)"))

            with patch("shoin.ingest.scan", side_effect=OCRError("INGEST_OCR_SETUP", "offline")):
                extracted = extract_file(path)
            self.assertEqual(extracted.sections, (("Page 1", "1"), ("Page 2", native)))
            self.assertEqual(extracted.pages_failed, 1)

    def test_numbered_scan_inside_nested_forms_uses_ocr(self) -> None:
        body = "予備電源は中央倉庫にあります。"
        data = _pdf([[(24, "1")]], scanned=frozenset({1}), form_depth=2)
        with TemporaryDirectory() as folder, Store(":memory:") as store:
            path = Path(folder) / "防災点検報告書.pdf"
            path.write_bytes(data)
            self.assertEqual(pdf_to_text(data), ("1", 0))
            nb = store.create_notebook("防災")
            with patch("shoin.ingest.scan", return_value={1: body}) as scan:
                result = index_source(store, nb.id, str(path))
            scan.assert_called_once_with(data, "pdf", pages=[1])
            self.assertEqual(result.pages_failed, 0)
            [hit] = retrieve(store, nb.id, "中央倉庫", k=1)
            self.assertEqual(hit.text, body)
            self.assertTrue(hit.context.endswith(" > Page 1 (OCR)"))

            with patch("shoin.ingest.scan", side_effect=OCRError("INGEST_OCR_SETUP", "offline")):
                extracted = extract_file(path)
            self.assertEqual(extracted.sections, (("Page 1", "1"),))
            self.assertEqual(extracted.pages_failed, 1)

    def test_numbered_scan_uses_ocr_and_retains_page_label_without_tools(self) -> None:
        body = "指定避難先は中央公民館です。"
        data = _pdf(
            [[(24, "1")], [(600, "2")], [(24, "3")], [(24, "Room 4")]],
            scanned=frozenset({1, 2, 4}),
        )
        with TemporaryDirectory() as folder, Store(":memory:") as store:
            path = Path(folder) / "避難手順.pdf"
            path.write_bytes(data)
            self.assertEqual(pdf_to_text(data), ("1\n\n2\n\n3\n\nRoom 4", 0))
            nb = store.create_notebook("防災")
            with patch("shoin.ingest.scan", return_value={1: body}) as scan:
                result = index_source(store, nb.id, str(path))
            scan.assert_called_once_with(data, "pdf", pages=[1])
            self.assertEqual(result.pages_failed, 0)
            [hit] = retrieve(store, nb.id, "中央公民館", k=1)
            self.assertEqual(hit.text, body)
            self.assertTrue(hit.context.endswith(" > Page 1 (OCR)"))

            with patch("shoin.ingest.scan", side_effect=OCRError("INGEST_OCR_SETUP", "offline")):
                extracted = extract_file(path)
            self.assertEqual(extracted.sections[0], ("Page 1", "1"))
            self.assertEqual(extracted.pages_failed, 1)

    def test_localized_page_labels_route_only_matching_scanned_footers_to_ocr(self) -> None:
        labels = ("１／５ページ", "２ページ", "３／４ページ", "会議室４", "５ページ")
        data = _pdf(
            [[(24, label)] for label in labels], japanese=True, scanned=frozenset({1, 2, 3, 4}),
        )
        with TemporaryDirectory() as folder:
            path = Path(folder) / "防災点検報告書.pdf"
            path.write_bytes(data)
            self.assertEqual(pdf_to_text(data), ("\n\n".join(labels), 0))
            scanned = {1: "予備電源は中央倉庫にあります。", 2: "避難経路は北階段です。"}
            with patch("shoin.ingest.scan", return_value=scanned) as scan:
                extracted = extract_file(path)
            scan.assert_called_once_with(data, "pdf", pages=[1, 2])
            self.assertEqual(extracted.sections, (
                ("Page 1 (OCR)", scanned[1]),
                ("Page 2 (OCR)", scanned[2]),
                ("Page 3", labels[2]),
                ("Page 4", labels[3]),
                ("Page 5", labels[4]),
            ))
            self.assertEqual(extracted.pages_failed, 0)

            with patch("shoin.ingest.scan", side_effect=OCRError("INGEST_OCR_SETUP", "offline")):
                extracted = extract_file(path)
            self.assertEqual(
                extracted.sections,
                tuple((f"Page {i}", label) for i, label in enumerate(labels, 1)),
            )
            self.assertEqual(extracted.pages_failed, 2)

    def test_native_japanese_pdf_citations_keep_page_boundaries(self) -> None:
        first = "各部署で緊急連絡先を確認します。"
        second = "指定避難先は中央公民館です。"
        data = _pdf([[(695, first)], [(695, second)]], japanese=True)
        with TemporaryDirectory() as folder, Store(":memory:") as store:
            path = Path(folder) / "避難手順.pdf"
            path.write_bytes(data)
            self.assertEqual(extract_file(path).text, f"{first}\n\n{second}")
            nb = store.create_notebook("防災")
            indexed = index_source(store, nb.id, str(path), title="避難手順" * 60)
            self.assertEqual(indexed.n_chunks, 2)
            [page_two] = retrieve(store, nb.id, "中央公民館", k=1)
            [page_one] = retrieve(store, nb.id, "緊急連絡先", k=1)
            self.assertEqual(page_two.text, second)
            ctx = build_context(store, [page_two, page_one], query="中央公民館")
            self.assertIn(f"§ Page 1\n{first}", ctx.source_bodies[0])
            self.assertIn(f"§ Page 2\n{second}", ctx.source_bodies[0])
            report = make_report(
                "指定避難先は中央公民館です [S1]。",
                ctx.source_titles, source_bodies=ctx.source_bodies,
                source_contexts=ctx.source_contexts,
            )
            self.assertEqual(report["source_contexts"], {"S1": "Page 2"})
            self.assertEqual(report["confirmed"], [1])

    def test_running_margins_do_not_consume_excerpt_budget(self) -> None:
        pages = [
            [
                (770, _HEADER),
                (695, f"Section {i}: Facility operations"),
                (650, "Staff carry radios during overnight maintenance."),
                (625, "Every operation must be recorded in the shift log."),
                (600, f"For site {i}, use the north gate for deliveries."),
                (575, f"The alternate control room for site {i} is room ZX-{73 + i}."),
                (24, f"Emergency Management Office | Page {i} of 8"),
            ]
            for i in range(1, 9)
        ]
        data = _pdf(pages)
        control, _ = pdf_to_text(_pdf([page[1:-1] for page in pages]))
        self.assertEqual(pdf_to_text(data), (control, 0))
        with TemporaryDirectory() as folder, Store(":memory:") as store:
            path = Path(folder) / "operations.pdf"
            path.write_bytes(data)
            nb = store.create_notebook("operations")
            index_source(store, nb.id, str(path))
            question = "What is the alternate control room for site 8?"
            hits = retrieve(store, nb.id, question)
            context = build_context(store, hits, budget_tokens=350, query=question)
            excerpts = context.source_bodies
            self.assertIn("ZX-81", "\n".join(excerpts))
            self.assertNotIn(_HEADER, "\n".join(excerpts))
            report = make_report(
                "The alternate control room for site 8 is room ZX-81 [S1].",
                context.source_titles,
                source_bodies=excerpts,
            )
            self.assertEqual(report.get("confirmed"), [1])
            self.assertNotIn("numeric_mismatch", report)

    def test_retains_body_with_identical_wording_and_nonrunning_edges(self) -> None:
        pages = [
            [
                (770, _HEADER if i < 6 else "Appendix"),
                (710, _HEADER),
                (680, f"Unique body {i}"),
                (30, f"Record {i}"),
            ]
            for i in range(8)
        ]
        text, failed = pdf_to_text(_pdf(pages))
        self.assertEqual(failed, 0)
        self.assertEqual(text.count(_HEADER), 8)
        self.assertEqual(text.count("Appendix"), 2)
        self.assertEqual(text.count("Record "), 8)
        small, _ = pdf_to_text(_pdf(pages[:3]))
        self.assertEqual(small.count(_HEADER), 6)

    def test_bare_page_numbers_are_removed_only_in_sequence(self) -> None:
        pages = [[(695, "Body first line"), (650, "Body second line"), (24, str(i))]
                 for i in range(1, 5)]
        text, _ = pdf_to_text(_pdf(pages))
        self.assertEqual(text, "\n\n".join(["Body first line\nBody second line"] * 4))
        text, _ = pdf_to_text(_pdf(list(reversed(pages))))
        self.assertEqual(text.splitlines()[2], "4")
