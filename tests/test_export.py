import json
import os
import unittest
from unittest.mock import patch

from shoin.export import export_markdown
from shoin.store import Store


class TestNotebookMarkdownEvidence(unittest.TestCase):
    def test_exports_saved_evidence_for_chat_and_studio_citations(self) -> None:
        with Store(":memory:") as store:
            nb = store.create_notebook("夜間設備引継ぎ").id
            source = store.add_source(nb, "txt", "夜間連絡表", "連絡表.txt", "test")
            old = "夜間は守衛室（内線３１７）に連絡してください。"
            store.add_chunks(source.id, [old])
            store.add_answer(nb, "夜の連絡先は？", "守衛室に連絡します。[S1] [S1]", {
                "cited": [1],
                "source_map": {"S1": "夜間連絡表", "S2": "別紙"},
                "source_excerpts": {"S1": old, "S2": "引用されなかった別紙の記述"},
            })
            store.replace_chunks_for_source(
                source.id, ["夜間の受付窓口は内線４０１に変更しました。"],
            )
            briefing_report = json.dumps({
                "cited": [1],
                "source_map": {"S1": "点検手順"},
                "source_excerpts": {"S1": "点検前の持ち物\n［鍵］と[記録簿]を持参してください。"},
            })
            store.add_studio_output(
                nb, "briefing", "点検時には記録簿を持参します。[S1]", briefing_report,
            )
            with patch.dict(os.environ, {"SHOIN_LANG": "ja"}):
                md = export_markdown(store, nb)

        studio, chat = md.split("## チャット履歴", 1)
        expected_label = "**引用箇所**\n\n**S1**\n\n"
        self.assertIn(
            expected_label + "> 点検前の持ち物\n> ［鍵］と\\[記録簿\\]を持参してください。",
            studio,
        )
        self.assertIn(expected_label + "> " + old, chat)
        self.assertEqual(chat.count(old), 1)
        self.assertNotIn("変更しました。", md)
        self.assertNotIn("引用されなかった別紙の記述", md)

    def test_legacy_and_malformed_reports_keep_legends_without_excerpts(self) -> None:
        with Store(":memory:") as store:
            nb = store.create_notebook("引継ぎ").id
            store.add_answer(nb, "旧記録", "担当者は夜間受付です。[S1]", {
                "cited": [1],
                "source_map": {"S1": "旧資料"},
            })
            store.add_studio_output(nb, "briefing", "不完全な引用記録", json.dumps({
                "cited": [True, {"x": 1}, "1", 2],
                "source_map": {"S1": "参考資料", "S2": "調査資料"},
                "source_excerpts": {"S1": "候補のみ", "S2": ["文字列ではない"]},
            }))
            with patch.dict(os.environ, {"SHOIN_LANG": "ja"}):
                md = export_markdown(store, nb)

        self.assertIn("S1=旧資料", md)
        self.assertIn("担当者は夜間受付です。[S1]", md)
        self.assertIn("不完全な引用記録", md)
        self.assertNotIn("引用箇所", md)
        self.assertNotIn("候補のみ", md)
