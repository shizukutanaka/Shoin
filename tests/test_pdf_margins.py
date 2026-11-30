import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from shoin.citation import make_report
from shoin.ingest import pdf_to_text
from shoin.pipeline import index_source
from shoin.qa import build_context
from shoin.search import retrieve
from shoin.store import Store

_HEADER = "Regional Emergency Response and Evacuation Plan"


def _pdf(pages: list[list[tuple[int, str]]]) -> bytes:
    writer = PdfWriter()
    fonts = DictionaryObject({
        NameObject("/F1"): DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }),
    })
    for rows in pages:
        page = writer.add_blank_page(612, 792)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
        stream = DecodedStreamObject()
        stream.set_data("\n".join(
            f"BT /F1 10 Tf 54 {y} Td ({line}) Tj ET" for y, line in rows
        ).encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with BytesIO() as output:
        writer.write(output)
        return output.getvalue()


class TestPdfMargins(unittest.TestCase):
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
