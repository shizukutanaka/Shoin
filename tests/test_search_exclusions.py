"""Regressions for exclusions in ranked local search."""

import unittest
from unittest.mock import patch

from shoin.pipeline import _NoEmbed
from shoin.qa import ask
from shoin.search import bm25_search, retrieve, retrieve_multi, vector_search
from shoin.store import Store


class TestSearchExclusions(unittest.TestCase):
    def test_vector_cap_counts_only_eligible_chunks(self) -> None:
        class LocalEmbedding(_NoEmbed):
            embedding_model = "vector-exclusion-fixture"

            def embed_one(self, text: str) -> list[float]:
                return [1.0, 0.0]

        passage = "指定の集合場所は中央公民館です。"
        query = "避難経路 -旧版"
        vec = [1.0, 0.0]
        with Store() as store:
            nb = store.create_notebook("避難所案内").id
            old = store.add_source(nb, "txt", "旧版", "old.txt", "old")
            current = store.add_source(nb, "txt", "最新版", "new.txt", "new")
            old_ids = store.add_chunks(
                old.id, ["旧版：西門に集合します。"] * 12 + ["西門に集合します。"] * 12,
                [""] * 12 + ["旧版 > 案内"] * 12,
            )
            [current_id] = store.add_chunks(current.id, [passage])
            for cid in old_ids:
                store.set_embedding(cid, vec)
            store.set_embedding(current_id, [0.8, 0.6])

            self.assertEqual(bm25_search(store, nb, query, 24), [])
            with patch("shoin.search.accel.vector_topk", return_value=None):
                hits = vector_search(store, nb, vec, 25)
                self.assertEqual([hit.chunk_id for hit in hits], [*old_ids, current_id])
                self.assertEqual([hit.text for hit in retrieve(store, nb, query, vec)], [passage])
                hits = retrieve_multi(store, nb, [query, "緊急時の行き先"], [None, vec])
                self.assertEqual([hit.text for hit in hits], [passage])
                result = ask(store, LocalEmbedding(), nb, query, persist=False, use_history=False)
                self.assertIn(f"[S1] …{passage}", result.text)
                self.assertEqual(result.report["invalid"], [])

            def native_topk(_query, rows, k):
                self.assertEqual([row[0] for row in rows], [current_id])
                self.assertEqual(k, 24)
                return [(current_id, 0.8)]

            with patch("shoin.search.accel.vector_topk", side_effect=native_topk) as native:
                self.assertEqual([hit.text for hit in retrieve(store, nb, query, vec)], [passage])
                native.assert_called_once()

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

    def test_short_term_and_exclusion_only_caps_count_only_eligible_chunks(self) -> None:
        passage = "受付は東通用口です。"
        obsolete = "受付 受付 受付は西門です。"
        with Store() as store:
            nb = store.create_notebook("避難所受付").id
            old = store.add_source(nb, "txt", "旧版", "old.txt", "old")
            current = store.add_source(nb, "txt", "現行", "new.txt", "new")
            store.add_chunks(old.id, [obsolete] * 2000, ["旧版 > 手順"] * 2000)
            store.add_chunks(current.id, [passage])

            self.assertEqual([h.text for h in bm25_search(store, nb, "受付", 1)], [obsolete])
            for query in ("受付 -旧版", "-旧版"):
                with self.subTest(query=query):
                    self.assertEqual([h.text for h in bm25_search(store, nb, query, 1)], [passage])
                    result = ask(store, _NoEmbed(), nb, query, persist=False, use_history=False)
                    self.assertIn(f"[S1] …{passage}", result.text)
                    self.assertNotIn("西門", result.text)

            wide_query = "受付 " + " ".join(f"sentinel{i}" for i in range(16)) + " -旧版"
            with (
                patch("shoin.search.accel.available", return_value=True),
                patch(
                    "shoin.search.accel.needle_pool",
                    side_effect=lambda rows, *_: [row[0] for row in rows],
                ) as native_pool,
            ):
                hits = bm25_search(store, nb, wide_query, 1)
                native_pool.assert_called_once()
                self.assertEqual([h.text for h in hits], [passage])
