"""Offline tests for the opt-in YouTube caption import."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import types
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import Mock, patch

from shoin import cli, youtube
from shoin.config import MAX_UPLOAD_BYTES, URL_TIMEOUT_SEC
from shoin.ingest import IngestError
from shoin.pipeline import refresh_source, source_is_refreshable
from shoin.store import Store

_WATCH = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
_JA = "https://www.youtube.com/api/timedtext?lang=ja"
_EN = "https://www.youtube.com/api/timedtext?lang=en"
_DATA = b"WEBVTT\n\n00:00:00.000 --> 00:00:03.000\n<c>Indexed caption</c>\n"


def _info():
    return {
        "title": "Video title",
        "subtitles": {"en-US": [{"ext": "vtt", "url": _EN}]},
        "automatic_captions": {"ja": [{"ext": "vtt", "url": _JA}]},
    }


class TestYouTube(unittest.TestCase):
    def test_rejects_non_video_and_spoofed_urls_before_metadata(self) -> None:
        with patch("shoin.youtube._video_info") as info:
            for url in (
                "http://youtu.be/dQw4w9WgXcQ",
                "https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ",
                "https://user@youtube.com/watch?v=dQw4w9WgXcQ",
                "https://youtube.com:443/watch?v=dQw4w9WgXcQ",
                "https://127.0.0.1/watch?v=dQw4w9WgXcQ",
                "https://youtube.com/playlist?list=id",
                "https://youtube.com/watch?v=dQw4w9WgXcQ&v=AAAAAAAAAAA",
                "https://youtu.be/dQw4w9WgXcQ/extra",
            ):
                with self.subTest(url=url), self.assertRaises(IngestError) as caught:
                    youtube.fetch_youtube_caption(url)
                self.assertEqual(caught.exception.code, "INGEST_URL_BLOCKED")
            info.assert_not_called()

    def test_default_and_explicit_language_priority(self) -> None:
        info = _info()
        with (
            patch("shoin.youtube._video_info", return_value=info) as metadata,
            patch("shoin.youtube.fetch_url", return_value=(_DATA, "text/vtt", _JA)) as fetch,
        ):
            result = youtube.fetch_youtube_caption("https://youtube.com/shorts/dQw4w9WgXcQ")
            metadata.assert_called_once_with(_WATCH)
            fetch.assert_called_once_with(_JA, allow_url=youtube._is_caption_url)
            self.assertEqual(result.text, "Indexed caption")
            self.assertEqual(result.origin, _WATCH)
            info["automatic_captions"]["en"] = [{"ext": "vtt", "url": _JA}]
            youtube.fetch_youtube_caption(_WATCH, ("en",))
            fetch.assert_called_with(_EN, allow_url=youtube._is_caption_url)
            info["automatic_captions"].clear()
            youtube.fetch_youtube_caption(_WATCH)
            fetch.assert_called_with(_EN, allow_url=youtube._is_caption_url)

    def test_fetch_pins_caption_url_and_checks_size(self) -> None:
        with (
            patch("shoin.youtube._video_info", return_value=_info()),
            patch("shoin.ingest.validate_public_url") as validate,
            patch("shoin.ingest._PinnedHTTPSConnection") as connect,
        ):
            validate.return_value = (urllib.parse.urlparse(_JA), "203.0.113.1")
            reply = connect.return_value.getresponse.return_value
            reply.status = 302
            reply.getheader.return_value = "https://127.0.0.1/test"
            with self.assertRaises(IngestError) as blocked:
                youtube.fetch_youtube_caption(_WATCH)
            self.assertEqual(blocked.exception.code, "INGEST_URL_BLOCKED")
            validate.assert_called_once_with(_JA)
            self.assertEqual(connect.call_args.args[:4], (
                "www.youtube.com", 443, "203.0.113.1", URL_TIMEOUT_SEC,
            ))
            reply.status = 200
            reply.read.return_value = b"x" * (MAX_UPLOAD_BYTES + 1)
            with self.assertRaises(IngestError) as oversized:
                youtube.fetch_youtube_caption(_WATCH)
            self.assertEqual(oversized.exception.code, "INGEST_FILE_TOO_LARGE")
            reply.read.assert_called_once_with(MAX_UPLOAD_BYTES + 1)

    def test_missing_extra_and_extractor_errors(self) -> None:
        with patch.dict(sys.modules, {"yt_dlp": None}), self.assertRaises(IngestError) as missing:
            youtube.fetch_youtube_caption(_WATCH)
        self.assertEqual(missing.exception.code, "INGEST_YOUTUBE_DEPENDENCY_MISSING")
        self.assertIn("pip install 'shoin[youtube]'", str(missing.exception))

        class DownloadError(Exception):
            pass

        yt_dlp = types.ModuleType("yt_dlp")
        utils = types.ModuleType("yt_dlp.utils")
        utils.DownloadError = DownloadError
        with patch.dict(sys.modules, {"yt_dlp": yt_dlp, "yt_dlp.utils": utils}):
            with patch.object(yt_dlp, "YoutubeDL", create=True) as factory:
                downloader = factory.return_value.__enter__.return_value
                for error, code in (
                    ("This video is private", "INGEST_YOUTUBE_PRIVATE"),
                    ("connection timed out", "INGEST_FETCH_FAILED"),
                ):
                    downloader.extract_info.side_effect = DownloadError(error)
                    with self.assertRaises(IngestError) as caught:
                        youtube.fetch_youtube_caption(_WATCH)
                    self.assertEqual(caught.exception.code, code)
                downloader.extract_info.assert_called_with(_WATCH, download=False, process=False)
                self.assertEqual(factory.call_args.args[0]["socket_timeout"], URL_TIMEOUT_SEC)
                self.assertTrue(factory.call_args.args[0]["skip_download"])

    def test_no_captions_and_empty_webvtt_are_coded(self) -> None:
        with (
            patch("shoin.youtube._video_info", return_value=_info()),
            patch("shoin.youtube.fetch_url", return_value=(b"WEBVTT\n", "text/vtt", _EN)) as fetch,
        ):
            with self.assertRaises(IngestError) as missing:
                youtube.fetch_youtube_caption(_WATCH, ("de",))
            self.assertEqual(missing.exception.code, "INGEST_YOUTUBE_NO_CAPTIONS")
            fetch.assert_not_called()
            with self.assertRaises(IngestError) as empty:
                youtube.fetch_youtube_caption(_WATCH)
            self.assertEqual(empty.exception.code, "INGEST_YOUTUBE_NO_CAPTIONS")

    def test_dedicated_command_indexes_locally_and_never_refetches_on_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = root / ".index.db"
            with Store(db) as store:
                notebook = str(store.create_notebook("Notebook").id)
            args = ["--db", str(db)]
            local = root / "local.vtt"
            local.write_bytes(_DATA.replace(b"Indexed caption", b"Local caption"))
            with (
                patch("shoin.youtube._video_info", return_value=_info()) as info,
                patch("shoin.youtube.fetch_url", return_value=(_DATA, "text/vtt", _JA)) as fetch,
                patch("shoin.pipeline.extract_url") as generic_url,
                patch("shoin.cli.LLMClient", return_value=Mock(embeddings_enabled=False)),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(cli.main(args + ["watch", notebook, directory, "--once"]), 0)
                info.assert_not_called()
                fetch.assert_not_called()
                self.assertEqual(cli.main(args + ["add-youtube", notebook, _WATCH]), 0)
                with Store(db) as store:
                    source, = [s for s in store.sources_for_notebook(int(notebook))
                               if s.origin == _WATCH]
                    self.assertEqual(source.kind, "vtt")
                    self.assertEqual(source.title, "Video title")
                    self.assertIn("Indexed caption", store.text_chunks_for_source(source.id)[0][1])
                    self.assertFalse(source_is_refreshable(source))
                    with self.assertRaises(IngestError) as blocked:
                        refresh_source(store, source.id)
                    self.assertEqual(blocked.exception.code, "INGEST_UNSUPPORTED_FORMAT")
                generic_url.assert_not_called()
