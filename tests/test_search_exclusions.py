"""Regressions for exclusions in ranked local search."""

import unittest

from shoin.pipeline import _NoEmbed
from shoin.qa import ask
from shoin.search import bm25_search
from shoin.store import Store


class TestSearchExclusions(unittest.TestCase):
    def test_fts_cap_counts_only_eligible_chunks(self) -> None:
        passage = "避難経路は東通用口を通って中央公民館へ向かいます。"
        obsolete = "避難経路 避難経路 避難経路は西門です。"
        with Store() as store:
            nb = store.create_notebook("防災マニュアル").id
            old = store.add_source(nb, "txt", "避難経路 旧版", "old.txt", "old")
            current = store.add_source(nb, "txt", "現行手順", "current.txt", "current")
            store.add_chunks(old.id, [obsolete] * 30, ["旧版 > 避難経路"] * 30)
            store.add_chunks(current.id, [passage])

            self.assertEqual(
                [h.source_id for h in bm25_search(store, nb, "避難経路", 24)],
                [old.id] * 24,
            )
            query = "避難経路 -旧版"
            self.assertEqual([h.text for h in bm25_search(store, nb, query, 1)], [passage])
            result = ask(store, _NoEmbed(), nb, query, persist=False, use_history=False)
            self.assertIn(f"[S1] …{passage}", result.text)
            self.assertNotIn("西門", result.text)
