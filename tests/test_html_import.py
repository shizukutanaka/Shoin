"""Offline import of Japanese HTML documents."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import shoin.ingest as ing
from shoin.ingest import extract_file
from shoin.pipeline import _NoEmbed, index_source
from shoin.qa import ask, build_context
from shoin.search import Hit
from shoin.store import Store


class TestHtmlImport(unittest.TestCase):
    def test_local_html_table_row_keeps_label_and_value_together_in_citation(self) -> None:
        html = (
            "<title>設備連絡網</title><h1>夜間対応</h1>"
            "<table><tr><th>設備故障<td><strong>守衛室</strong><br>内線３１７<td> "
            "<tr><th>入館手続<td>正面受付</table>"
        )
        with TemporaryDirectory() as tmp, Store() as store:
            path = Path(tmp) / "設備連絡網.html"
            path.write_text(html, encoding="utf-8")
            nb = store.create_notebook("総務")
            index_source(store, nb.id, str(path))
            result = ask(store, _NoEmbed(), nb.id, "設備故障", persist=False, use_history=False)
            self.assertIn("設備故障 | 守衛室 内線３１７", result.report["source_excerpts"]["S1"])
            self.assertEqual(result.report["source_contexts"]["S1"], "夜間対応")
            self.assertEqual(
                extract_file(path).text.splitlines(),
                ["# 夜間対応", "設備故障 | 守衛室 内線３１７", "入館手続 | 正面受付"],
            )
        self.assertIn("設備故障\n守衛室\n内線３１７", ing.html_to_text(html)[1])

    def test_local_html_table_with_nested_row_keeps_content_in_order(self) -> None:
        html = (
            "<table><tr><td>親項目</td><td><table><tr><td>内側項目</td><td>内側値</td>"
            "</tr></table>親の続き</td></tr><tr><td>次の項目</td><td>次の値</td></tr>"
            "</table><p>表の後</p>"
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "表.html"
            path.write_text(html, encoding="utf-8")
            self.assertEqual(
                extract_file(path).text.splitlines(),
                ["親項目", "内側項目", "内側値", "親の続き", "次の項目 | 次の値", "表の後"],
            )

    def test_local_html_citations_stay_with_their_heading(self) -> None:
        day = "日中の受付窓口は管理課です。"
        night = "夜間の受付窓口は守衛室です。"
        html = (
            "<title>施設案内</title><nav><h1>メニュー</h1></nav>"
            f"<h1>受付案内</h1><h2>日中の手順</h2><p>{day}</p>"
            f"<h2>夜間の<br><em>手順</em></h2><p>{night}</p>"
        )
        with TemporaryDirectory() as tmp, Store() as store:
            path = Path(tmp) / "受付.html"
            path.write_text(html, encoding="utf-8")
            nb = store.create_notebook("総務")
            source = index_source(store, nb.id, str(path)).source
            result = ask(store, _NoEmbed(), nb.id, "守衛室", persist=False, use_history=False)
            self.assertEqual(
                result.report.get("source_contexts", {}).get("S1"), "受付案内 > 夜間の 手順",
            )
            excerpt = result.report["source_excerpts"]["S1"]
            self.assertIn(night, excerpt)
            self.assertNotIn(day, excerpt)
            self.assertNotIn("メニュー", excerpt)
            rows = store.id_context_text_chunks_for_source(source.id)
            hits = [
                Hit(cid, source.id, text, 1.0, context=context, seq=seq)
                for seq, (cid, context, text) in enumerate(rows)
            ]
            excerpt = build_context(store, hits).source_bodies[0]
            self.assertIn(f"§ 受付案内 > 日中の手順\n## 日中の手順\n{day}", excerpt)
            self.assertIn(f"§ 受付案内 > 夜間の 手順\n## 夜間の 手順\n{night}", excerpt)
        self.assertEqual(
            ing.html_to_text(html)[1], f"受付案内\n日中の手順\n{day}\n夜間の\n手順\n{night}",
        )

    def test_comment_heavy_report_checks_only_nearby_comment_spans(self) -> None:
        class CountedSpans:
            def __init__(self, spans: list[tuple[int, int]]) -> None:
                self.spans = spans
                self.reads = 0

            def __len__(self) -> int:
                return len(self.spans)

            def __getitem__(self, index: int) -> tuple[int, int]:
                self.reads += 1
                return self.spans[index]

        rows = 512
        record = "夜間の巡回点検を記録しました。"
        answer = "非常用発電機の鍵は防災室にあります。"
        html = (
            "<!-- <template>未公開の見出し</template> -->"
            f"<p>{record}</p><template>補助情報</template>"
        ) * rows + f"<p>{answer}</p>"
        spans = CountedSpans(ing._comment_spans(html))
        with patch.object(ing, "_comment_spans", return_value=spans):
            _, text = ing.html_to_text(html)
        self.assertEqual(text, "\n".join([record] * rows + [answer]))
        self.assertLess(spans.reads, 48 * rows)

    def test_declared_legacy_japanese_html_is_searchable_and_citable(self) -> None:
        passage = "夜間の受け付けは北口の管理室です。"
        title = "夜間の受付案内"
        for encoding, meta in (
            ("iso2022_jp", '<meta charset="ISO-2022-JP">'),
            ("euc_jp", '<meta http-equiv="Content-Type" content="text/html; charset=EUC-JP">'),
        ):
            with self.subTest(encoding=encoding), TemporaryDirectory() as tmp, Store() as store:
                path = Path(tmp) / "夜間受付.html"
                path.write_bytes((
                    '<!doctype html><html lang="ja"><head><!-- <meta charset="utf-8"> -->'
                    f"{meta}<title>{title}</title></head><body><p>{passage}</p></body></html>"
                ).encode(encoding))
                extracted = extract_file(path)
                self.assertEqual((extracted.title, extracted.text), (title, passage))
                nb = store.create_notebook("施設案内")
                index_source(store, nb.id, str(path))
                result = ask(store, _NoEmbed(), nb.id, "管理室", persist=False, use_history=False)
                self.assertIn(f"[S1] …{passage}", result.text)

        for name, meta in (
            (
                "unknown first",
                '<meta charset="x-unknown"><meta charset="EUC-JP">',
            ),
            (
                "duplicate first wins",
                '<meta charset="EUC-JP" charset="UTF-8">',
            ),
            (
                "unmatched quote",
                '<meta http-equiv="Content-Type" content="text/html; charset=\'SHIFT_JIS">'
                '<meta charset="EUC-JP">',
            ),
            (
                "mismatched quote",
                '<meta http-equiv="Content-Type" content="text/html; charset=\'SHIFT_JIS&quot;">'
                '<meta charset="EUC-JP">',
            ),
            (
                "quoted semicolon boundary",
                '<meta http-equiv="Content-Type" content="text/html; charset=\'SHIFT_JIS; x=y\'">'
                '<meta charset="EUC-JP">',
            ),
        ):
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                path = Path(tmp) / "legacy.html"
                path.write_bytes((
                    '<!doctype html><html lang="ja"><head>'
                    f"{meta}<title>夜間案内</title></head><body><p>{passage}</p></body></html>"
                ).encode("euc_jp"))
                self.assertEqual(extract_file(path).text, passage)

    def test_unicode_bom_takes_precedence_over_legacy_meta(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "案内.html"
            html = '<meta charset="EUC-JP"><p>管理室はこちらです。</p>'
            path.write_bytes(html.encode("utf-8-sig"))
            self.assertEqual(extract_file(path).text, "管理室はこちらです。")

    def test_url_html_meta_euc_jp_is_searchable_and_citable(self) -> None:
        passage = "夜間の受け付けは北口の管理室です。"
        title = "夜間の受付案内"
        url = "https://example.jp/yakan.html"
        body = (
            '<!doctype html><html lang="ja"><head><meta charset="EUC-JP">'
            f"<title>{title}</title></head><body><p>{passage}</p></body></html>"
        ).encode("euc_jp")
        with Store() as store, patch.object(
            ing, "fetch_url", return_value=(body, "text/html", url)
        ):
            extracted = ing.extract_url(url)
            self.assertEqual((extracted.title, extracted.text), (title, passage))
            nb = store.create_notebook("施設案内")
            index_source(store, nb.id, url)
            result = ask(store, _NoEmbed(), nb.id, "管理室", persist=False, use_history=False)
            self.assertIn(f"[S1] …{passage}", result.text)

    def test_url_html_http_equiv_iso2022jp_is_decoded(self) -> None:
        passage = "休日の相談窓口は東口です。"
        title = "休日案内"
        url = "https://example.jp/holiday.html"
        body = (
            '<!doctype html><html lang="ja"><head>'
            '<meta http-equiv="Content-Type" content="text/html; charset=ISO-2022-JP">'
            f"<title>{title}</title></head><body><p>{passage}</p></body></html>"
        ).encode("iso2022_jp")
        with patch.object(ing, "fetch_url", return_value=(body, "text/html", url)):
            extracted = ing.extract_url(url)
        self.assertEqual((extracted.title, extracted.text), (title, passage))

        conflicting = (
            '<!doctype html><html lang="ja"><head><meta charset="EUC-JP">'
            f"<title>{title}</title></head><body><p>{passage}</p></body></html>"
        ).encode("iso2022_jp")
        with patch.object(
            ing, "fetch_url",
            return_value=(conflicting, "text/html; charset=ISO-2022-JP", url),
        ):
            extracted = ing.extract_url(url)
        self.assertEqual((extracted.title, extracted.text), (title, passage))
