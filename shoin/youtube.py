"""Opt-in acquisition of caption snapshots from YouTube."""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

from .config import URL_TIMEOUT_SEC
from .ingest import Extracted, IngestError, extract_webvtt, fetch_url

_VIDEO_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def _watch_url(raw: str) -> str:
    try:
        url = urllib.parse.urlsplit(raw)
    except ValueError as exc:
        raise IngestError("INGEST_URL_BLOCKED", "invalid YouTube URL") from exc
    host = url.netloc.casefold()
    ids: list[str] = []
    if url.scheme == "https":
        if host == "youtu.be":
            ids = [url.path.removeprefix("/")]
        elif host in _VIDEO_HOSTS:
            if url.path == "/watch":
                ids = urllib.parse.parse_qs(url.query, keep_blank_values=True).get("v", [])
            elif url.path.startswith("/shorts/"):
                ids = [url.path.removeprefix("/shorts/")]
    if len(ids) != 1 or not _VIDEO_ID.fullmatch(ids[0]):
        raise IngestError(
            "INGEST_URL_BLOCKED", "provide a YouTube HTTPS watch, shorts, or youtu.be video URL",
        )
    return f"https://www.youtube.com/watch?v={ids[0]}"


class _QuietLogger:
    def debug(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        pass

    def error(self, message: str) -> None:
        pass


def _video_info(watch_url: str) -> dict[str, Any]:
    try:
        from yt_dlp import YoutubeDL  # type: ignore[import-not-found,import-untyped,unused-ignore]
        from yt_dlp.utils import DownloadError  # type: ignore[import-not-found,import-untyped,unused-ignore]
    except ImportError as exc:
        raise IngestError(
            "INGEST_YOUTUBE_DEPENDENCY_MISSING",
            "install YouTube support: pip install 'shoin[youtube]'",
        ) from exc
    options = {
        "allowed_extractors": ["youtube"],
        "noplaylist": True,
        "skip_download": True,
        "cachedir": False,
        "proxy": "",
        "js_runtimes": {},
        "remote_components": [],
        "extractor_args": {"youtube": {"skip": ["hls", "dash", "translated_subs"]}},
        "socket_timeout": URL_TIMEOUT_SEC,
        "retries": 0,
        "extractor_retries": 0,
        "logger": _QuietLogger(),
    }
    try:
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(watch_url, download=False, process=False)
    except DownloadError as exc:
        reason = str(exc).casefold()
        if "private video" in reason or "video is private" in reason:
            raise IngestError("INGEST_YOUTUBE_PRIVATE", "this YouTube video is private") from exc
        raise IngestError(
            "INGEST_FETCH_FAILED",
            "could not retrieve YouTube video metadata; check connection and video availability",
        ) from exc
    if not isinstance(info, dict):
        raise IngestError("INGEST_FETCH_FAILED", "YouTube returned no video metadata")
    return info


def _caption_url(info: dict[str, Any], languages: tuple[str, ...]) -> str | None:
    for preferred in languages:
        for group in ("subtitles", "automatic_captions"):
            tracks = info.get(group)
            if not isinstance(tracks, dict):
                continue
            for language in sorted(tracks, key=lambda tag: tag.casefold() != preferred):
                tag = language.casefold()
                if tag != preferred and not tag.startswith(preferred + "-"):
                    continue
                for track in tracks[language]:
                    url = track.get("url")
                    if track.get("ext") == "vtt" and isinstance(url, str):
                        return url
    return None


def _is_caption_url(raw: str) -> bool:
    try:
        url = urllib.parse.urlsplit(raw)
    except ValueError:
        return False
    return (
        url.scheme == "https" and url.netloc.casefold() in _VIDEO_HOSTS
        and url.path == "/api/timedtext"
    )


def fetch_youtube_caption(
    raw_url: str, languages: tuple[str, ...] = ("ja", "en"),
) -> Extracted:
    watch_url = _watch_url(raw_url)
    info = _video_info(watch_url)
    if info.get("availability") == "private":
        raise IngestError("INGEST_YOUTUBE_PRIVATE", "this YouTube video is private")
    caption_url = _caption_url(info, languages)
    if caption_url is None:
        raise IngestError(
            "INGEST_YOUTUBE_NO_CAPTIONS", "no WebVTT caption track for the requested languages",
        )
    try:
        data, _, _ = fetch_url(caption_url, allow_url=_is_caption_url)
    except IngestError as exc:
        messages = {
            "INGEST_EMPTY": (
                "INGEST_YOUTUBE_NO_CAPTIONS", "YouTube returned an empty caption track",
            ),
            "INGEST_URL_BLOCKED": (exc.code, "YouTube caption URL or redirect was blocked"),
            "INGEST_FILE_TOO_LARGE": (exc.code, str(exc)),
        }
        code, msg = messages.get(
            exc.code, ("INGEST_FETCH_FAILED", "YouTube caption download failed"),
        )
        raise IngestError(code, msg) from exc
    title = info.get("title")
    try:
        return extract_webvtt(data, title if isinstance(title, str) else watch_url, watch_url)
    except IngestError as exc:
        if exc.code == "INGEST_EMPTY":
            raise IngestError(
                "INGEST_YOUTUBE_NO_CAPTIONS", "YouTube returned no readable WebVTT cues",
            ) from exc
        raise
