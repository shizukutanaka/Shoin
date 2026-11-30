"""Optional OCR via local executables."""

from __future__ import annotations

import subprocess
import tempfile
import time
from pathlib import Path

from .config import ocr_process_env, tesseract_binary

_MAX_PAGES = 20
_MAX_SECONDS = 60
_COMMAND_SECONDS = 15
_MAX_PIXELS = 12_000_000
_MAX_IMAGE_EDGE = 8192
_RENDER_EDGE = 2500
_MAX_TEXT_BYTES = 256 * 1024
_JPEG_SIZE_MARKERS = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                               0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})


class OCRError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _image_dimensions(data: bytes, kind: str) -> tuple[int, int]:
    if (
        kind == "png" and len(data) >= 24
        and data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR")
    ):
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if kind == "jpeg" and data.startswith(b"\xff\xd8"):
        pos = 2
        while pos + 3 < len(data) and data[pos] == 0xFF:
            while pos < len(data) and data[pos] == 0xFF:
                pos += 1
            if pos + 2 >= len(data):
                break
            marker = data[pos]
            pos += 1
            size = int.from_bytes(data[pos:pos + 2], "big")
            if size < 2 or pos + size > len(data) or marker in (0xDA, 0xD9):
                break
            if marker in _JPEG_SIZE_MARKERS and size >= 8:
                height = int.from_bytes(data[pos + 3:pos + 5], "big")
                width = int.from_bytes(data[pos + 5:pos + 7], "big")
                return width, height
            pos += size
    return 0, 0


def _run(command: list[str], deadline: float, *, stdout: int = subprocess.DEVNULL) -> None:
    seconds = min(_COMMAND_SECONDS, deadline - time.monotonic())
    if seconds <= 0:
        raise OCRError("INGEST_OCR_TIMEOUT", "OCR reached the time limit")
    try:
        subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.DEVNULL,
            env=ocr_process_env(), check=True, timeout=seconds,
        )
    except FileNotFoundError as exc:
        tool = "Poppler (pdftoppm) on PATH" if command[0] == "pdftoppm" else (
            "Tesseract with jpn and eng traineddata on PATH"
            " (or set SHOIN_TESSERACT to its executable path)"
        )
        raise OCRError("INGEST_OCR_SETUP", f"Install {tool} locally") from exc
    except subprocess.TimeoutExpired as exc:
        raise OCRError("INGEST_OCR_TIMEOUT", "OCR command reached the time limit") from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise OCRError("INGEST_OCR_FAILED", "Local OCR command failed") from exc


def _read_text(path: Path) -> str:
    try:
        if path.stat().st_size > _MAX_TEXT_BYTES:
            raise OCRError("INGEST_FILE_TOO_LARGE", "OCR text exceeds the per-page limit")
        return path.read_text(encoding="utf-8", errors="replace").replace("\x00", "").strip()
    except OSError as exc:
        raise OCRError("INGEST_OCR_FAILED", "Cannot read local OCR output") from exc


def _recognize(binary: str, source: Path, output: Path, deadline: float) -> str:
    _run([binary, str(source), str(output), "-l", "jpn+eng"], deadline)
    return _read_text(output.with_suffix(".txt"))


def scan(data: bytes, kind: str, *, pages: list[int] | None = None) -> dict[int, str]:
    """Read an image (page 1) or the given one-based page numbers in a PDF."""
    if kind != "pdf":
        width, height = _image_dimensions(data, kind)
        if not width or not height:
            raise OCRError("INGEST_PARSE_FAILED", "Invalid PNG or JPEG image")
        if max(width, height) > _MAX_IMAGE_EDGE or width * height > _MAX_PIXELS:
            raise OCRError("INGEST_FILE_TOO_LARGE", "Image dimensions exceed OCR limits")
    deadline = time.monotonic() + _MAX_SECONDS
    binary = tesseract_binary()
    result: dict[int, str] = {}
    first_error: OCRError | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="shoin-ocr-") as temp:
            folder = Path(temp)
            source = folder / f"input.{kind}"
            source.write_bytes(data)
            langs = folder / "languages.txt"
            with langs.open(mode="wb") as stream:
                _run([binary, "--list-langs"], deadline, stdout=stream.fileno())
            if not {"jpn", "eng"}.issubset(_read_text(langs).splitlines()):
                raise OCRError(
                    "INGEST_OCR_SETUP", "Install the local Tesseract jpn and eng traineddata",
                )
            for page in (pages if pages is not None else [1])[:_MAX_PAGES]:
                image = source
                try:
                    if kind == "pdf":
                        render = folder / f"page-{page}"
                        image = render.with_suffix(".png")
                        number = str(page)
                        _run(
                            ["pdftoppm", "-f", number, "-l", number, "-scale-to",
                             str(_RENDER_EDGE), "-singlefile", "-png", str(source), str(render)],
                            deadline,
                        )
                    value = _recognize(binary, image, folder / f"text-{page}", deadline)
                    if value:
                        result[page] = value
                except OCRError as exc:
                    first_error = first_error or exc
                    if exc.code in ("INGEST_OCR_SETUP", "INGEST_OCR_TIMEOUT"):
                        break
                finally:
                    if image != source:
                        image.unlink(missing_ok=True)
    except OSError as exc:
        raise OCRError("INGEST_OCR_FAILED", "Cannot read or write local OCR files") from exc
    if not result and first_error is not None:
        raise first_error
    return result
