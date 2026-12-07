"""Regression for Japanese keyword queries with large needle expansions."""

import random
import unittest
from unittest.mock import patch

from shoin.config import MAX_QUESTION_LEN
from shoin.pipeline import _NoEmbed
from shoin.qa import ask
from shoin.search import _fallback_needles
from shoin.store import Store


class TestLongJapaneseQuery(unittest.TestCase):
    def test_offline_answer_keeps_short_term_at_end_of_long_query(self) -> None:
        kana = (
            "あいうえおかきくけこさしすせそたちつてとなにぬねの"
            "はひふへほまみむめもやゆよらりるれろわをん"
        )
        query = "受付 " + "".join(random.Random(123).choices(kana, k=800)) + " 備蓄"
        passage = "備蓄用の飲料水は体育館にあります。"
        self.assertLessEqual(len(query), MAX_QUESTION_LEN)
        self.assertGreater(len(_fallback_needles(query)), 1000)
        with Store() as store, patch("shoin.search.accel.available", return_value=False):
            nb = store.create_notebook("避難所運営").id
            src = store.add_source(nb, "txt", "備品台帳", "備品台帳.txt", "inventory")
            [chunk_id] = store.add_chunks(src.id, [passage])

            result = ask(store, _NoEmbed(), nb, query, persist=False, use_history=False)
            self.assertEqual([hit.chunk_id for hit in result.hits], [chunk_id])
            self.assertIn(f"[S1] …{passage}", result.text)
            self.assertEqual(result.report["invalid"], [])
