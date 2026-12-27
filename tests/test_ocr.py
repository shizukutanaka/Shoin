from __future__ import annotations

import os
import subprocess
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, local
from unittest.mock import patch

from shoin import ingest, ocr
from shoin.ingest import IngestError, extract_file, pdf_to_text
from shoin.pipeline import index_source
from shoin.search import retrieve
from shoin.store import Store

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" + b"\x00\x00\x00\x40" * 2
JPEG = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x40\x00\x40\x01\x01\x11\x00"
JAPANESE_TEXT = "予備電源は中央倉庫です。"


def fake_ocr(command: list[str], *, stdout: int, **options: object) -> None:
    assert options["check"] and 0 < float(str(options["timeout"])) <= 15
    assert options["stdin"] == subprocess.DEVNULL and not options.get("shell")
    env = options["env"]
    assert isinstance(env, dict) and env["OMP_THREAD_LIMIT"] == "1"
    if command[1] == "--list-langs":
        os.write(stdout, b"List of available languages (2):\neng\njpn\n")
    elif command[0] == "pdftoppm":
        assert command[1:5] == ["-f", command[2], "-l", command[2]]
        Path(command[-1]).with_suffix(".png").write_bytes(PNG)
    else:
        assert command[3:] == ["-l", "jpn+eng"]
        assert Path(command[1]).is_file()
        Path(command[2]).with_suffix(".txt").write_text(JAPANESE_TEXT, encoding="utf-8")


class TestOCR(unittest.TestCase):
    def test_pdf_pool_preserves_page_order_and_falls_back_on_spawn_failure(self) -> None:
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        writer = PdfWriter()
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        for i in range(1, 5):
            page = writer.add_blank_page(200, 200)
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            })
            content = DecodedStreamObject()
            content.set_data(f"BT /F1 10 Tf 20 80 Td (Inspection record {i}) Tj ET".encode())
            page[NameObject("/Contents")] = content
        stream = BytesIO()
        writer.write(stream)
        data = stream.getvalue()
        expected = ("\n\n".join(f"Inspection record {i}" for i in range(1, 5)), 0)
        with patch("shoin.ingest.ProcessPoolExecutor") as pool:
            self.assertEqual(pdf_to_text(data), expected)
            pool.assert_not_called()
        with (
            patch("shoin.ingest._PDF_PARALLEL_MIN_PAGES", 4),
            patch("shoin.ingest.os.cpu_count", return_value=3),
            patch("shoin.ingest._pdf_page_text", side_effect=AssertionError("serial read")),
        ):
            self.assertEqual(pdf_to_text(data), expected)
        with (
            patch("shoin.ingest._PDF_PARALLEL_MIN_PAGES", 4),
            patch("shoin.ingest.os.cpu_count", return_value=3),
            patch("shoin.ingest.ProcessPoolExecutor", side_effect=OSError("spawn failed")) as pool,
        ):
            self.assertEqual(pdf_to_text(data), expected)
            pool.assert_called_once()

    def test_encrypted_pdf_stays_on_the_serial_path(self) -> None:
        with (
            patch("shoin.ingest._PDF_PARALLEL_MIN_PAGES", 2),
            patch("shoin.ingest.os.cpu_count", return_value=5),
            patch("pypdf.PdfReader") as reader,
            patch("shoin.ingest.ProcessPoolExecutor") as pool,
            patch("shoin.ingest._pdf_page_text", return_value=("native text", "", "", False)),
        ):
            reader.return_value.pages = [object(), object()]
            reader.return_value.is_encrypted = True
            self.assertEqual(pdf_to_text(b"pdf"), ("native text\n\nnative text", 0))
            pool.assert_not_called()

    def test_images_and_configured_executable(self) -> None:
        with (
            TemporaryDirectory() as temp, patch.dict(os.environ, SHOIN_TESSERACT="/local/ocr"),
            patch("shoin.ocr.subprocess.run", side_effect=fake_ocr) as run,
        ):
            for ext, data in (("png", PNG), ("jpg", JPEG), ("jpeg", JPEG)):
                file = Path(temp) / f"点検.{ext}"
                file.write_bytes(data)
                extracted = extract_file(file)
                self.assertEqual(extracted.sections, (("Page 1 (OCR)", JAPANESE_TEXT),))
                self.assertIn("Page 1 (OCR)", extracted.text)
            self.assertEqual([call.args[0][0] for call in run.call_args_list], ["/local/ocr"] * 6)

    def test_pdf_only_renders_textless_pages_and_cites_original_page(self) -> None:
        with (
            TemporaryDirectory() as temp, Store(Path(temp) / "index.db") as store,
            patch("shoin.ingest._pdf_page_text", side_effect=[
                ("避難経路は北階段です。", "", "", False),
                ValueError("broken page"), ("", "", "", False),
            ]),
            patch("pypdf.PdfReader") as reader,
            patch("shoin.ocr.subprocess.run", side_effect=fake_ocr) as run,
        ):
            reader.return_value.pages = [object(), object(), object()]
            file = Path(temp) / "資料.pdf"
            file.write_bytes(b"test pdf")
            nb = store.create_notebook("防災")
            result = index_source(store, nb.id, str(file), title="資料" * 160)
            self.assertEqual(result.pages_failed, 1)
            renders = [c.args[0][1:5] for c in run.call_args_list if c.args[0][0] == "pdftoppm"]
            self.assertEqual(renders, [["-f", "3", "-l", "3"]])
            scanned = retrieve(store, nb.id, "中央倉庫", k=1)[0]
            native = retrieve(store, nb.id, "北階段", k=1)[0]
            self.assertTrue(scanned.context.endswith(" > Page 3 (OCR)"), scanned.context)
            self.assertTrue(native.context.endswith(" > Page 1"), native.context)
            self.assertNotIn("北階段", scanned.text)
            store.update_source_title(result.source.id, "改訂版", str(file))
            renamed = retrieve(store, nb.id, "中央倉庫", k=1)[0]
            self.assertEqual(renamed.context, "改訂版 > Page 3 (OCR)")

    def test_missing_tesseract_has_filename_and_setup_instructions(self) -> None:
        with (
            TemporaryDirectory() as temp,
            patch("shoin.ocr.subprocess.run", side_effect=FileNotFoundError),
        ):
            file = Path(temp) / "点検.png"
            file.write_bytes(PNG)
            with self.assertRaises(IngestError) as raised:
                extract_file(file)
            self.assertEqual(raised.exception.code, "INGEST_OCR_SETUP")
            self.assertIn(file.name, str(raised.exception))
            self.assertIn("SHOIN_TESSERACT", str(raised.exception))

    def test_mixed_pdf_survives_unavailable_ocr_but_not_scan_only(self) -> None:
        def no_renderer(command: list[str], *, stdout: int, **options: object) -> None:
            if command[0] == "pdftoppm":
                raise FileNotFoundError
            fake_ocr(command, stdout=stdout, **options)

        with (
            TemporaryDirectory() as temp,
            patch("shoin.ingest._pdf_pages") as pages,
            patch("shoin.ocr.subprocess.run", side_effect=no_renderer),
        ):
            file = Path(temp) / "点検.pdf"
            file.write_bytes(b"test pdf")
            pages.return_value = ([(1, "避難経路"), (2, "")], 0, [])
            extracted = extract_file(file)
            self.assertEqual((extracted.text, extracted.pages_failed), ("避難経路", 1))
            self.assertEqual(extracted.sections, (("Page 1", "避難経路"),))
            pages.return_value = ([(1, "")], 0, [])
            with self.assertRaises(IngestError) as raised:
                extract_file(file)
            self.assertEqual(raised.exception.code, "INGEST_OCR_SETUP")
            self.assertIn("pdftoppm", str(raised.exception))

    def test_missing_japanese_data_does_not_silently_use_only_english(self) -> None:
        def english_only(command: list[str], *, stdout: int, **options: object) -> None:
            self.assertEqual(command[1:], ["--list-langs"])
            os.write(stdout, b"List of available languages (1):\neng\n")

        with (
            TemporaryDirectory() as temp,
            patch("shoin.ocr.subprocess.run", side_effect=english_only) as run,
        ):
            file = Path(temp) / "点検.png"
            file.write_bytes(PNG)
            with self.assertRaises(IngestError) as raised:
                extract_file(file)
            self.assertEqual(raised.exception.code, "INGEST_OCR_SETUP")
            self.assertIn("jpn", str(raised.exception))
            run.assert_called_once()

    def test_page_budget_and_timeout(self) -> None:
        with TemporaryDirectory() as temp, patch("shoin.ingest._pdf_pages") as pages:
            file = Path(temp) / "点検.pdf"
            file.write_bytes(b"test pdf")
            pages.return_value = ([(n, "") for n in range(1, 24)], 0, [])
            with patch("shoin.ocr.subprocess.run", side_effect=fake_ocr) as run:
                extracted = extract_file(file)
                self.assertEqual((len(extracted.sections), extracted.pages_failed), (20, 3))
                self.assertEqual(run.call_count, 1 + 2 * 20)
            with patch("shoin.ocr.subprocess.run", side_effect=subprocess.TimeoutExpired([], 15)):
                with self.assertRaises(IngestError) as raised:
                    extract_file(file)
                self.assertEqual(raised.exception.code, "INGEST_OCR_TIMEOUT")

    def test_parallel_ocr_keeps_input_order(self) -> None:
        second_page = Event()

        def page_text(_binary: str, _source: Path, page: int, _deadline: float) -> str:
            if page == 2:
                second_page.set()
            if page == 4:
                self.assertTrue(second_page.wait(5))
            return str(page)

        with (
            patch("shoin.ocr.os.cpu_count", return_value=5),
            patch("shoin.ocr.subprocess.run", side_effect=fake_ocr),
            patch("shoin.ocr._scan_page", side_effect=page_text),
            patch("shoin.ocr.ThreadPoolExecutor", wraps=ocr.ThreadPoolExecutor) as pool,
        ):
            result = ocr.scan(b"pdf", "pdf", pages=[4, 2, 3, 1])
        pool.assert_called_once_with(max_workers=2)
        self.assertEqual(list(result.items()), [(4, "4"), (2, "2"), (3, "3"), (1, "1")])

    def test_parallel_ocr_keeps_pages_completed_before_shared_deadline(self) -> None:
        clock = local()

        def page_text(_binary: str, _source: Path, page: int, deadline: float) -> str:
            self.assertEqual(deadline, 60)
            clock.now = 61 if page == 3 else 1
            if page == 1:
                raise ocr.OCRError("INGEST_OCR_TIMEOUT", "timeout")
            return str(page)

        with (
            patch("shoin.ocr.os.cpu_count", return_value=32),
            patch("shoin.ocr.subprocess.run", side_effect=fake_ocr),
            patch("shoin.ocr.time") as timer,
            patch("shoin.ocr._scan_page", side_effect=page_text),
            patch("shoin.ingest._pdf_pages", return_value=(
                [(page, "") for page in range(1, 5)], 0, [],
            )),
            patch("shoin.ocr.ThreadPoolExecutor", wraps=ocr.ThreadPoolExecutor) as pool,
        ):
            timer.monotonic.side_effect = lambda: getattr(clock, "now", 0)
            self.assertEqual(
                ingest._ocr_sections(b"pdf", "pdf"),
                ((("Page 2 (OCR)", "2"), ("Page 4 (OCR)", "4")), 2),
            )
        pool.assert_called_once_with(max_workers=4)

    def test_ocr_uses_serial_for_small_jobs_or_unavailable_pool(self) -> None:
        for cpus, pages, starts in ((12, [1, 2, 3], False), (3, [1, 2, 3, 4], False),
                                    (4, [1, 2, 3, 4], True)):
            with (
                self.subTest(cpus=cpus, pages=pages),
                patch("shoin.ocr.os.cpu_count", return_value=cpus),
                patch("shoin.ocr.subprocess.run", side_effect=fake_ocr),
                patch("shoin.ocr.ThreadPoolExecutor", side_effect=RuntimeError("pool")) as pool,
            ):
                self.assertEqual(list(ocr.scan(b"pdf", "pdf", pages=pages)), pages)
                self.assertEqual(pool.called, starts)

    def test_worker_failure_retries_only_that_page_with_the_original_deadline(self) -> None:
        calls: list[tuple[int, float]] = []

        def page_text(_binary: str, _source: Path, page: int, deadline: float) -> str:
            calls.append((page, deadline))
            if page == 1 and calls.count((page, deadline)) == 1:
                raise RuntimeError("worker")
            return str(page)

        with (
            patch("shoin.ocr.os.cpu_count", return_value=4),
            patch("shoin.ocr.subprocess.run", side_effect=fake_ocr),
            patch("shoin.ocr._scan_page", side_effect=page_text),
        ):
            result = ocr.scan(b"pdf", "pdf", pages=[1, 2, 3, 4])
        self.assertEqual(list(result.items()), [(1, "1"), (2, "2"), (3, "3"), (4, "4")])
        self.assertCountEqual([page for page, _ in calls], [1, 1, 2, 3, 4])
        self.assertEqual(len({deadline for _, deadline in calls}), 1)

    def test_oversized_image_rejected_before_ocr(self) -> None:
        with TemporaryDirectory() as temp, patch("shoin.ocr.subprocess.run") as run:
            file = Path(temp) / "点検.png"
            file.write_bytes(PNG[:16] + (20_000).to_bytes(4, "big") * 2)
            with self.assertRaises(IngestError) as raised:
                extract_file(file)
            self.assertEqual(raised.exception.code, "INGEST_FILE_TOO_LARGE")
            run.assert_not_called()
