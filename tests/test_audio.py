from __future__ import annotations

import io
import json
import socket
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
import wave
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from shoin.cli import main
from shoin.store import Store


def raw_audio_response(
    headers: tuple[tuple[bytes, bytes], ...], body: bytes, *, declare_length: bool = False
) -> bytes:
    lines = [b"HTTP/1.1 200 OK"]
    lines.extend(name + b": " + value for name, value in headers)
    if declare_length:
        lines.append(b"Content-Length: " + str(len(body)).encode())
    lines.append(b"Connection: close")
    return b"\r\n".join(lines) + b"\r\n\r\n" + body


def chunked_audio_body(parts: tuple[bytes, ...], *, final: bytes = b"\r\n") -> bytes:
    return (
        b"".join(
            format(len(part), "x").encode() + b"\r\n" + part + b"\r\n"
            for part in parts
        )
        + b"0\r\n"
        + final
    )


class TestAudioCLI(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.root / "notebooks.sqlite3"
        self.model = self.root / "voice with spaces.onnx"
        self.model.touch()
        self.config = self.model.with_suffix(".onnx.json")
        self.config.touch()
        self.output = self.root / "briefing.wav"
        with Store(self.db) as store:
            self.notebook = store.create_notebook("Local research").id

    def invoke(
        self, notebook_id: int | None = None, *, voice: list[str] | None = None,
    ) -> tuple[int, str, str]:
        args = [
            "--db", str(self.db), "audio", str(notebook_id or self.notebook),
            *(["--model", str(self.model)] if voice is None else voice),
            "--output", str(self.output),
        ]
        with (
            patch("sys.stdout", new_callable=io.StringIO) as out,
            patch("sys.stderr", new_callable=io.StringIO) as err,
        ):
            rc = main(args)
        return rc, out.getvalue(), err.getvalue()

    def invoke_raw_voicevox(self, responses: list[bytes]) -> tuple[int, str, str, list[bytes]]:
        """Invoke the CLI against exact-byte responses from a loopback listener."""
        listener = socket.socket()
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(len(responses))
        listener.settimeout(0.2)
        port = listener.getsockname()[1]
        requests: list[bytes] = []

        def serve() -> None:
            accepted = 0
            with listener:
                while accepted < len(responses):
                    try:
                        conn, _addr = listener.accept()
                    except TimeoutError:
                        if accepted:
                            break
                        continue
                    except OSError:
                        break
                    with conn:
                        conn.settimeout(1)
                        data = b""
                        try:
                            while b"\r\n\r\n" not in data and len(data) < 65536:
                                piece = conn.recv(4096)
                                if not piece:
                                    break
                                data += piece
                            head, separator, rest = data.partition(b"\r\n\r\n")
                            if separator:
                                want = 0
                                for line in head.split(b"\r\n")[1:]:
                                    if line.lower().startswith(b"content-length:"):
                                        want = int(line.split(b":", 1)[1].strip())
                                while len(rest) < want:
                                    piece = conn.recv(4096)
                                    if not piece:
                                        break
                                    rest += piece
                                data = head + separator + rest
                        except OSError:
                            pass
                        requests.append(data)
                        try:
                            conn.sendall(responses[accepted])
                        except (BrokenPipeError, ConnectionResetError):
                            pass
                        accepted += 1

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()

        def connection(host: str, port_arg: int, *, timeout: float) -> HTTPConnection:
            self.assertEqual((host, port_arg), ("127.0.0.1", 50021))
            return HTTPConnection(host, port, timeout=timeout)

        try:
            with patch("shoin.audio.http.client.HTTPConnection", side_effect=connection):
                rc, out, err = self.invoke(voice=["--voicevox-speaker", "0"])
        finally:
            thread.join(1)
            if thread.is_alive():
                listener.close()
                thread.join(1)
        return rc, out, err, requests

    def save_briefing(self, body: str) -> None:
        with Store(self.db) as store:
            store.add_studio_output(self.notebook, "briefing", body, "{}")

    def test_narrates_only_latest_briefing_locally(self) -> None:
        self.save_briefing("Old briefing.")
        self.save_briefing("新しい研究 ［Ｓ１、S2］\nUseful result [S2 and S3].")
        with Store(self.db) as store:
            store.add_studio_output(self.notebook, "faq", "Not an overview.", "{}")

        def synthesize(argv: list[str], **kwargs: object) -> None:
            self.assertEqual(argv[:4], ["piper", "-m", str(self.model), "-f"])
            self.assertEqual(kwargs["input"], "新しい研究 \nUseful result .\n")
            self.assertEqual(kwargs["encoding"], "utf-8")
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            with wave.open(argv[4], "wb") as audio:
                audio.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
                audio.writeframes(b"\x01\x00")

        with patch("shoin.audio.subprocess.run", side_effect=synthesize) as piper:
            rc, out, err = self.invoke()
        self.assertEqual((rc, err), (0, ""))
        self.assertIn(str(self.output), out)
        piper.assert_called_once()
        with wave.open(str(self.output), "rb") as audio:
            self.assertEqual(audio.readframes(1), b"\x01\x00")
        self.assertEqual(list(self.root.glob(".shoin-audio-*")), [])

    def test_missing_notebook_and_briefing_do_not_run_piper(self) -> None:
        with Store(self.db) as store:
            other = store.create_notebook("Other notebook").id
            store.add_studio_output(other, "briefing", "Not this notebook.", "{}")
        with patch("shoin.audio.subprocess.run") as piper:
            for nb, code in (
                (self.notebook, "AUDIO_BRIEFING_NOT_FOUND"),
                (other + 1, "NOTEBOOK_NOT_FOUND"),
            ):
                with self.subTest(code=code):
                    rc, out, err = self.invoke(nb)
                    self.assertEqual((rc, out), (1, ""))
                    self.assertIn(code, err)
        piper.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_rejects_missing_voice_config_and_existing_output(self) -> None:
        self.save_briefing("A briefing.")
        self.config.unlink()
        with patch("shoin.audio.subprocess.run") as piper:
            rc, _, err = self.invoke()
            self.assertEqual(rc, 1)
            self.assertIn("AUDIO_VOICE_NOT_FOUND", err)
            self.config.touch()
            self.output.write_bytes(b"existing recording")
            rc, _, err = self.invoke()
            self.assertEqual(rc, 1)
            self.assertIn("AUDIO_OUTPUT_ALREADY_EXISTS", err)
        piper.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"existing recording")

    def test_citation_only_briefing_does_not_run_piper(self) -> None:
        self.save_briefing("[S1] [S2, S3]")
        with patch("shoin.audio.subprocess.run") as piper:
            rc, out, err = self.invoke()
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("AUDIO_BRIEFING_EMPTY", err)
        piper.assert_not_called()

    def test_failed_piper_run_leaves_no_partial_output(self) -> None:
        self.save_briefing("A private briefing.")

        def fail(argv: list[str], **kwargs: object) -> None:
            Path(argv[4]).write_bytes(b"partial")
            raise subprocess.CalledProcessError(2, argv, stderr=b"A private briefing.")

        with patch("shoin.audio.subprocess.run", side_effect=fail):
            rc, out, err = self.invoke()
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("AUDIO_PIPER_FAILED", err)
        self.assertNotIn("A private briefing.", err)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob(".shoin-audio-*")), [])

    def test_piper_missing_timeout_and_invalid_wav(self) -> None:
        self.save_briefing("A briefing.")
        for error, code in (
            (FileNotFoundError(), "AUDIO_PIPER_NOT_FOUND"),
            (subprocess.TimeoutExpired("piper", 180), "AUDIO_PIPER_TIMEOUT"),
            (None, "AUDIO_INVALID_WAV"),
        ):
            with self.subTest(code=code), patch("shoin.audio.subprocess.run", side_effect=error):
                rc, out, err = self.invoke()
                self.assertEqual((rc, out), (1, ""))
                self.assertIn(code, err)
                self.assertFalse(self.output.exists())

    @staticmethod
    def voicevox_wav() -> bytes:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as audio:
            audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\x01\x00" * 2)
        return buffer.getvalue()

    def test_voicevox_narrates_japanese_using_only_the_local_engine(self) -> None:
        first = "研究結果" * 250 + "。"
        second = "次の調査 & 実験。"
        self.save_briefing("Older briefing.")
        self.save_briefing(f"{first}［Ｓ１］\n{second} [S2]")
        calls: list[tuple[str, dict[str, list[str]], bytes, str | None]] = []
        wav = self.voicevox_wav()

        class Engine(BaseHTTPRequestHandler):
            def log_message(self, _format: str, *args: object) -> None:
                pass

            def do_POST(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                params = urllib.parse.parse_qs(parsed.query)
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                calls.append((parsed.path, params, body, self.headers.get("Content-Type")))
                reply = wav if parsed.path == "/synthesis" else json.dumps({
                    "accent_phrases": [{"id": len(calls)}], "kana": "カナ", "speedScale": 1,
                }).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

        with HTTPServer(("127.0.0.1", 0), Engine) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def connection(host: str, port: int, *, timeout: float) -> HTTPConnection:
                self.assertEqual((host, port), ("127.0.0.1", 50021))
                return HTTPConnection(host, server.server_port, timeout=timeout)

            try:
                with (
                    patch("shoin.audio.http.client.HTTPConnection", side_effect=connection),
                    patch("shoin.audio.subprocess.run") as piper,
                ):
                    rc, out, err = self.invoke(voice=["--voicevox-speaker", "0"])
                piper.assert_not_called()
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual((rc, err), (0, ""))
        self.assertIn(str(self.output), out)
        self.assertEqual([path for path, *_ in calls], ["/audio_query", "/synthesis"])
        self.assertEqual(calls[0][1], {"text": [first + "\n" + second], "speaker": ["0"]})
        self.assertEqual(calls[1][1], {"speaker": ["0"]})
        self.assertEqual(calls[1][3], "application/json")
        self.assertEqual(json.loads(calls[1][2])["accent_phrases"], [{"id": 1}])
        self.assertEqual(self.output.read_bytes(), wav)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.root.glob(".shoin-audio-*")), [])

    def test_long_briefing_combines_voicevox_queries_and_validates_wav(self) -> None:
        first = "研究結果" * 250 + "。"
        second = "次の実験" * 20 + "。"
        self.save_briefing(f"{first}\n{second}")
        for truncate in (False, True):
            wav = self.voicevox_wav()
            phrases = [{"id": 1}, {"id": 2}]
            replies = [
                json.dumps({"accent_phrases": [p], "kana": "カナ"}).encode() for p in phrases
            ]
            with (
                self.subTest(truncate=truncate),
                patch("shoin.audio._voicevox_post", side_effect=[
                    *replies, wav[:-2] if truncate else wav,
                ]) as post,
            ):
                rc, _, err = self.invoke(voice=["--voicevox-speaker", "3"])
                self.assertEqual(post.call_count, 3)
                parts = [
                    urllib.parse.parse_qs(urllib.parse.urlsplit(call.args[0]).query)["text"][0]
                    for call in post.call_args_list[:2]
                ]
                self.assertEqual(parts, [first + "\n", second])
                self.assertEqual(
                    json.loads(post.call_args.args[2]), {"accent_phrases": phrases, "kana": None}
                )
                if truncate:
                    self.assertEqual(rc, 1)
                    self.assertIn("AUDIO_INVALID_WAV", err)
                    self.assertFalse(self.output.exists())
                else:
                    self.assertEqual((rc, err), (0, ""))
                    self.assertEqual(self.output.read_bytes(), wav)
                    self.output.unlink()

    def test_voicevox_raw_valid_framing_forms_publish_audio(self) -> None:
        self.save_briefing("テスト。")
        wav = self.voicevox_wav()
        query = json.dumps({"accent_phrases": [], "kana": "カナ"}).encode()

        def framed(header_value: bytes | None, body: bytes) -> bytes:
            if header_value is None:
                return raw_audio_response((), body)
            wire = chunked_audio_body((body[:5], body[5:]))
            return raw_audio_response(((b"Transfer-Encoding", header_value),), wire)

        shapes = []
        exact = tuple(
            raw_audio_response(((b"Content-Length", str(len(body)).encode()),), body)
            for body in (query, wav)
        )
        shapes.append(("exact Content-Length", exact))
        shapes.append(("close-delimited", tuple(framed(None, body) for body in (query, wav))))
        for label, lines in (
            ("equal duplicate Content-Length", lambda body: (
                (b"Content-Length", str(len(body)).encode()),
                (b"Content-Length", str(len(body)).encode()),
            )),
            ("equal comma-combined Content-Length", lambda body: (
                (
                    b"Content-Length",
                    str(len(body)).encode() + b", " + str(len(body)).encode(),
                ),
            )),
        ):
            shapes.append((
                label,
                tuple(raw_audio_response(lines(body), body) for body in (query, wav)),
            ))
        for coding in (
            b"chunked", b"Chunked", b"chunked ", b"chunked,", b"chunked\r\n ,", b"chunked\n ,",
        ):
            shapes.append((
                f"Transfer-Encoding {coding!r}",
                tuple(framed(coding, body) for body in (query, wav)),
            ))
        for label, responses in shapes:
            with self.subTest(label=label):
                rc, out, err, requests = self.invoke_raw_voicevox(list(responses))
                self.assertEqual((rc, err), (0, ""))
                self.assertIn(str(self.output), out)
                self.assertEqual(self.output.read_bytes(), wav)
                self.assertEqual(len(requests), 2)
                self.output.unlink()

    def test_voicevox_connection_nominated_content_length_is_contained(self) -> None:
        """A connection-local Content-Length cannot frame bytes that become the WAV."""
        self.save_briefing("テスト。")
        wav = self.voicevox_wav()
        query = json.dumps({"accent_phrases": [], "kana": "カナ"}).encode()
        query_response = raw_audio_response(
            ((b"Content-Length", str(len(query)).encode()),), query
        )
        wav_response = raw_audio_response(
            (
                (b"Connection", b"content-length"),
                (b"Content-Length", str(len(wav)).encode()),
            ),
            wav,
        )
        rc, out, err, requests = self.invoke_raw_voicevox([query_response, wav_response])
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("AUDIO_VOICEVOX_FAILED", err)
        self.assertIn("hop-by-hop", err)
        self.assertFalse(self.output.exists())
        self.assertEqual(len(requests), 2)

    def test_voicevox_malformed_connection_field_is_refused(self) -> None:
        """A non-token Connection surface cannot bypass hop-by-hop containment."""
        self.save_briefing("テスト。")
        wav = self.voicevox_wav()
        query = json.dumps({"accent_phrases": [], "kana": "カナ"}).encode()
        query_response = raw_audio_response(
            ((b"Content-Length", str(len(query)).encode()),), query
        )
        shapes = (
            b"Content Length",
            b"Content\tLength",
            b'"Content-Length"',
            b"Content=Length",
            "Content-Lenぐth".encode(),
            b"X-Debug, Content Length",
        )
        for connection_value in shapes:
            with self.subTest(connection_value=connection_value):
                wav_response = raw_audio_response(
                    (
                        (b"Connection", connection_value),
                        (b"Content-Length", str(len(wav)).encode()),
                    ),
                    wav,
                )
                rc, out, err, requests = self.invoke_raw_voicevox(
                    [query_response, wav_response]
                )
                self.assertEqual((rc, out), (1, ""))
                self.assertIn("AUDIO_VOICEVOX_FAILED", err)
                self.assertIn("malformed Connection field", err)
                self.assertFalse(self.output.exists())
                self.assertEqual(len(requests), 2)

    def test_voicevox_eof_before_query_header_end_is_contained(self) -> None:
        """EOF inside the audio-query response head is not its empty-line end."""
        self.save_briefing("private text")
        status = b"HTTP/1.1 200 OK\r\n"
        shapes = (
            ("mid-status", b"HTTP/1.1 200 O"),
            ("status-only", status),
            ("mid-header", status + b"Content-Type: application/js"),
            ("after-header-line", status + b"Content-Type: application/json\r\n"),
        )
        for label, response in shapes:
            with self.subTest(label=label):
                rc, out, err, requests = self.invoke_raw_voicevox([response])
                self.assertEqual((rc, out), (1, ""))
                self.assertIn("AUDIO_VOICEVOX_FAILED", err)
                self.assertIn("truncated response header", err)
                self.assertNotIn("private text", err)
                self.assertFalse(self.output.exists())
                self.assertEqual(len(requests), 1)

    def test_voicevox_eof_before_synthesis_header_end_is_contained(self) -> None:
        """A truncated synthesis head cannot become empty audio input downstream."""
    def test_voicevox_informational_chain_reaches_final_response(self) -> None:
        """Non-terminal 1xx blocks must not become the engine's final response."""
        self.save_briefing("テスト。")
        wav = self.voicevox_wav()
        query = json.dumps({"accent_phrases": [], "kana": "カナ"}).encode()
        query_response = raw_audio_response(
            ((b"Content-Length", str(len(query)).encode()),), query
        )
        wav_response = raw_audio_response(
            ((b"Content-Length", str(len(wav)).encode()),), wav
        )
        shapes = (
            ("100", b"HTTP/1.1 100 Continue\r\nX-Interim: audio\r\n\r\n"),
            ("103", b"HTTP/1.1 103 Early Hints\r\nLink: </style.css>\r\n\r\n"),
            (
                "100+103",
                b"HTTP/1.1 100 Continue\r\n\r\n"
                b"HTTP/1.1 103 Early Hints\r\nLink: </style.css>\r\n\r\n",
            ),
            ("199", b"HTTP/1.1 199 Unknown\r\nX-Interim: yes\r\n\r\n"),
        )
        for label, interim in shapes:
            with self.subTest(label=label):
                rc, out, err, requests = self.invoke_raw_voicevox(
                    [interim + query_response, interim + wav_response]
                )
                self.assertEqual((rc, err), (0, ""))
                self.assertIn(str(self.output), out)
                self.assertEqual(self.output.read_bytes(), wav)
                self.assertEqual(len(requests), 2)
                self.output.unlink()

    def test_voicevox_switching_protocols_remains_terminal(self) -> None:
        """101 is not skipped as informational even if further HTTP bytes follow."""
        self.save_briefing("private text")
        query = json.dumps({"accent_phrases": [], "kana": "カナ"}).encode()
        query_response = raw_audio_response(
            ((b"Content-Length", str(len(query)).encode()),), query
        )
        partial = b"HTTP/1.1 200 OK\r\nContent-Type: audio/wav\r\n"
        rc, out, err, requests = self.invoke_raw_voicevox([query_response, partial])
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("AUDIO_VOICEVOX_FAILED", err)
        self.assertIn("truncated response header", err)
        self.assertNotIn("private text", err)
        self.assertFalse(self.output.exists())
        self.assertEqual(len(requests), 2)
        switching = (
            b"HTTP/1.1 101 Switching Protocols\r\n"
            b"Connection: Upgrade\r\nUpgrade: websocket\r\n\r\n"
        )
        rc, out, err, requests = self.invoke_raw_voicevox([switching + query_response])
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("AUDIO_VOICEVOX_FAILED", err)
        self.assertIn("HTTP 101", err)
        self.assertNotIn("private text", err)
        self.assertFalse(self.output.exists())
        self.assertEqual(len(requests), 1)

    def test_voicevox_raw_malformed_query_framing_is_coded(self) -> None:
        self.save_briefing("private text")
        query = json.dumps({"accent_phrases": [], "kana": "カナ"}).encode()
        length = str(len(query)).encode()
        shapes = (
            (
                "conflicting duplicate Content-Length",
                raw_audio_response(
                    (
                        (b"Content-Length", length),
                        (b"Content-Length", str(len(query) + 10).encode()),
                    ),
                    query + b" trailing",
                ),
            ),
            (
                "conflicting comma-combined Content-Length",
                raw_audio_response(
                    ((b"Content-Length", length + b", " + str(len(query) + 10).encode()),),
                    query,
                ),
            ),
            (
                "Content-Length short read",
                raw_audio_response(
                    ((b"Content-Length", str(len(query) + 10).encode()),), query
                ),
            ),
            (
                "single invalid Content-Length",
                raw_audio_response(((b"Content-Length", b"invalid"),), query),
            ),
            (
                "bare CR injected Content-Length",
                b"HTTP/1.1 200 OK\r\n"
                b"X-Prologue: alpha\rContent-Length: " + length + b"\r\n"
                b"Connection: close\r\n\r\n" + query + b'{"trailing":true}',
            ),
            (
                "unsupported transfer coding",
                raw_audio_response(
                    ((b"Transfer-Encoding", b"x-coding"), (b"Content-Length", length)), query
                ),
            ),
            (
                "repeated chunked coding",
                raw_audio_response(
                    (
                        (b"Transfer-Encoding", b"chunked"),
                        (b"Transfer-Encoding", b"chunked"),
                    ),
                    chunked_audio_body((query,)),
                ),
            ),
            (
                "missing chunked final blank line",
                raw_audio_response(
                    ((b"Transfer-Encoding", b"chunked"),),
                    chunked_audio_body((query,), final=b""),
                ),
            ),
        )
        for label, response in shapes:
            with self.subTest(label=label):
                rc, out, err, requests = self.invoke_raw_voicevox([response])
                self.assertEqual((rc, out), (1, ""))
                self.assertIn("AUDIO_VOICEVOX_FAILED", err)
                self.assertNotIn("private text", err)
                self.assertFalse(self.output.exists())
                self.assertEqual(len(requests), 1)

    def test_voicevox_raw_malformed_synthesis_framing_is_coded(self) -> None:
        self.save_briefing("private text")
        query = json.dumps({"accent_phrases": [], "kana": "カナ"}).encode()
        wav = self.voicevox_wav()
        query_response = raw_audio_response(
            ((b"Content-Length", str(len(query)).encode()),), query
        )
        wav_length = str(len(wav)).encode()
        wrong_terminator = (
            format(len(wav), "x").encode() + b"\r\n" + wav + b"XX0\r\n\r\n"
        )
        shapes = (
            (
                "Content-Length short read",
                raw_audio_response(
                    ((b"Content-Length", str(len(wav) + 10).encode()),), wav
                ),
            ),
            (
                "conflicting duplicate Content-Length",
                raw_audio_response(
                    (
                        (b"Content-Length", wav_length),
                        (b"Content-Length", str(len(wav) + 10).encode()),
                    ),
                    wav + b" trailing",
                ),
            ),
            (
                "missing chunked final blank line",
                raw_audio_response(
                    ((b"Transfer-Encoding", b"chunked"),),
                    chunked_audio_body((wav,), final=b""),
                ),
            ),
            (
                "chunk data wrong terminator",
                raw_audio_response(
                    ((b"Transfer-Encoding", b"chunked"),), wrong_terminator
                ),
            ),
            (
                "repeated chunked coding",
                raw_audio_response(
                    (
                        (b"Transfer-Encoding", b"chunked"),
                        (b"Transfer-Encoding", b"chunked"),
                    ),
                    chunked_audio_body((wav,)),
                ),
            ),
            (
                "unsupported transfer coding",
                raw_audio_response(
                    ((b"Transfer-Encoding", b"x-coding"), (b"Content-Length", wav_length)), wav
                ),
            ),
        )
        for label, response in shapes:
            with self.subTest(label=label):
                rc, out, err, requests = self.invoke_raw_voicevox([query_response, response])
                self.assertEqual((rc, out), (1, ""))
                self.assertIn("AUDIO_VOICEVOX_FAILED", err)
                self.assertNotIn("private text", err)
                self.assertFalse(self.output.exists())
                self.assertEqual(len(requests), 2)

    def test_voicevox_errors_do_not_publish_audio_or_disclose_text(self) -> None:
        self.save_briefing("private text")
        for status, body, code in (
            (307, b"private text", "AUDIO_VOICEVOX_FAILED"),
            (200, b"private text", "AUDIO_VOICEVOX_FAILED"),
            (200, b"{}", "AUDIO_VOICEVOX_FAILED"),
            (200, b"x" * (1024 * 1024 + 1), "AUDIO_VOICEVOX_FAILED"),
            (None, b"", "AUDIO_VOICEVOX_UNAVAILABLE"),
        ):
            with self.subTest(status=status), patch("shoin.audio.http.client.HTTPConnection") as c:
                conn = c.return_value
                resp = conn.getresponse.return_value.__enter__.return_value
                resp.status = status
                resp.read.return_value = body
                if status is None:
                    conn.request.side_effect = ConnectionRefusedError("private text")
                rc, out, err = self.invoke(voice=["--voicevox-speaker", "3"])
                self.assertEqual((rc, out), (1, ""))
                self.assertIn(code, err)
                self.assertNotIn("private text", err)
                self.assertFalse(self.output.exists())
                conn.request.assert_called_once()
                conn.close.assert_called_once()
        self.assertEqual(list(self.root.glob(".shoin-audio-*")), [])

    def test_audio_engine_options_are_mutually_exclusive(self) -> None:
        for voice in ([], ["--voicevox-speaker", "-1"], [
            "--model", str(self.model), "--voicevox-speaker", "3",
        ]):
            with self.subTest(voice=voice), self.assertRaises(SystemExit) as err:
                self.invoke(voice=voice)
            self.assertEqual(err.exception.code, 2)

    def test_serve_accepts_local_audio_engine_options(self) -> None:
        for args, voice in (
            ([], None),
            (["--piper-model", str(self.model)], self.model),
            (["--voicevox-speaker", "0"], 0),
        ):
            with self.subTest(voice=voice), patch("shoin.server.serve") as serve:
                self.assertEqual(main(["--db", str(self.db), "serve", "--port", "0", *args]), 0)
                serve.assert_called_once_with(0, str(self.db), audio_voice=voice)
