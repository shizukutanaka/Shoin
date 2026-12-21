"""Phase 3 tests: studio outputs, export, ingestion pipeline, CLI."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shoin import cli  # noqa: E402
from shoin.export import export  # noqa: E402
from shoin.ingest import extract_file  # noqa: E402
from shoin.llm import LLMError  # noqa: E402
from shoin.pipeline import _embed_chunks, _NoEmbed, index_source, reindex_notebook  # noqa: E402
from shoin.qa import ask  # noqa: E402
from shoin.store import Store, StoreError  # noqa: E402
from shoin.studio import KINDS, generate, overview_hits, suggest_questions  # noqa: E402


class FakeLLM:
    """Deterministic backend: canned chat reply + optional failing batch embed."""

    def __init__(
        self,
        reply: str = "要点 [S1]。",
        embedding_model: str = "",
        fail_embed_after: int | None = None,
        chat_error: bool = False,
    ) -> None:
        self.reply = reply
        self.embedding_model = embedding_model
        self.fail_embed_after = fail_embed_after
        self.chat_error = chat_error
        self.embed_calls = 0
        self.chat_prompts: list[str] = []

    def chat(self, messages: list[dict[str, str]], temperature: float = 0.2) -> str:
        if self.chat_error:
            raise LLMError("SYSTEM_SERVICE_UNAVAILABLE", "down")
        self.chat_prompts.append(messages[-1]["content"])
        return self.reply

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.embed_calls += 1
        if self.fail_embed_after is not None and self.embed_calls > self.fail_embed_after:
            raise LLMError("LLM_HTTP_ERROR", "embed endpoint down")
        return [[1.0, 0.0, 0.0] for _ in texts]

    def embed_one(self, text: str) -> list[float]:
        return [1.0, 0.0, 0.0]


def seed_notebook(store: Store, n_sources: int = 2, chunks_per_source: int = 4) -> int:
    nb = store.create_notebook("研究")
    for s in range(n_sources):
        src = store.add_source(nb.id, "txt", f"資料{s + 1}", f"/tmp/s{s}.txt", f"sha{s}")
        store.add_chunks(
            src.id, [f"資料{s + 1}の段落{c}。内容テキスト。" for c in range(chunks_per_source)]
        )
    return nb.id


class StudioTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.nb = seed_notebook(self.store)

    def tearDown(self) -> None:
        self.store.close()

    def test_overview_hits_covers_all_sources(self) -> None:
        hits = overview_hits(self.store, self.nb, per_source=3)
        self.assertEqual(len(hits), 6)  # 2 sources × 3 sampled chunks
        self.assertEqual(len({h.source_id for h in hits}), 2)

    def test_overview_hits_equidistant_spans_full_document(self) -> None:
        """Long sources: sampled chunks must include content from end, not just start."""
        store = Store(":memory:")
        nb = store.create_notebook("n")
        src = store.add_source(nb.id, "txt", "長文資料", "/t", "h0")
        texts = [f"段落{i}" for i in range(10)]  # 10 chunks, seq 0–9
        store.add_chunks(src.id, texts)
        hits = overview_hits(store, nb.id, per_source=3)
        seqs = [h.text for h in hits]
        # Must include first and last chunk, not [段落0, 段落1, 段落2]
        self.assertIn("段落0", seqs)
        self.assertIn("段落9", seqs)
        self.assertNotEqual(seqs, ["段落0", "段落1", "段落2"])
        store.close()

    def test_overview_context_splits_budget_evenly(self) -> None:
        """v0.2.552: overview hits have no relevance ranking (score 1.0 in
        source-id order), so the harmonic 1/i decay would arbitrarily give the
        FIRST-added source ~2x+ the last-added one's excerpt in an output
        documented to cover all sources equally."""
        from shoin.qa import build_context

        store = Store(":memory:")
        nb = store.create_notebook("n")
        # Each source holds far more text than any plausible share.
        text = "和紙は楮の繊維から作られる伝統的な紙である。" * 40
        for i in range(3):
            src = store.add_source(nb.id, "txt", f"src{i}", "/t", f"h{i}")
            store.add_chunks(src.id, [text])
        hits = overview_hits(store, nb.id, per_source=3)
        ctx = build_context(store, hits, budget_tokens=900, rank_weighted=False)
        sizes = [len(b) for b in ctx.source_bodies]
        self.assertEqual(len(sizes), 3)
        lo, hi = min(sizes), max(sizes)
        # Equal shares ± truncation-boundary/label slack; harmonic would give
        # roughly a 900*0.6 : 900*0.3 : 900*0.1 spread instead.
        self.assertGreaterEqual(lo, (hi * 2) // 3)
        store.close()

    def test_generate_persists_with_citation_report(self) -> None:
        llm = FakeLLM(reply="ブリーフィング [S1] と [S2]。")
        result = generate(self.store, llm, self.nb, "briefing")
        self.assertEqual(result.report["cited"], [1, 2])
        self.assertEqual(result.report["invalid"], [])
        rows = self.store.latest_studio_outputs(self.nb)
        self.assertEqual(len(rows), 1)
        stored = json.loads(rows[0]["citation_report"])
        self.assertEqual(stored["cited"], [1, 2])

    def test_generate_flags_invalid_citation(self) -> None:
        llm = FakeLLM(reply="正当 [S1]。捏造 [S9]。")
        result = generate(self.store, llm, self.nb, "faq")
        self.assertEqual(result.report["invalid"], [9])

    def test_generate_flags_length_truncation(self) -> None:
        """finish_reason='length' must mark the Studio report truncated, same
        as chat answers (v0.2.245) — a mid-list cut must not read complete."""
        llm = FakeLLM()
        llm.last_finish_reason = "length"
        result = generate(self.store, llm, self.nb, "briefing")
        self.assertTrue(result.report.get("truncated"))

    def test_generate_rejects_unknown_kind(self) -> None:
        with self.assertRaises(StoreError) as ctx:
            generate(self.store, FakeLLM(), self.nb, "poem")
        self.assertEqual(ctx.exception.code, "STUDIO_KIND_INVALID")

    def test_generate_empty_notebook(self) -> None:
        empty = self.store.create_notebook("空")
        with self.assertRaises(StoreError) as ctx:
            generate(self.store, FakeLLM(), empty.id, "briefing")
        self.assertEqual(ctx.exception.code, "NOTEBOOK_EMPTY")

    def test_generate_reads_under_one_snapshot(self) -> None:
        """v0.2.721: the sampling SELECTs and build_context describe one
        commit point — a replace_chunks_for_source landing mid-composition
        must not splice post-commit rows into the persisted output."""
        from typing import Any

        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "t.db")
            with Store(db) as s:
                nb = s.create_notebook("研究")
                src = s.add_source(nb.id, "txt", "資料", "/t", "h0")
                s.add_chunks(src.id, ["ALPHA旧テキスト。"])

            orig = Store.get_notebook
            fired = []

            def inject(self2: Store, *a: Any, **kw: Any) -> Any:
                row = orig(self2, *a, **kw)
                if not fired:
                    fired.append(True)
                    with Store(db) as other:
                        other.replace_chunks_for_source(
                            src.id, ["NEWx新テキスト。"]
                        )
                return row

            with Store(db) as s:
                llm = FakeLLM(reply="要点 [S1]。")
                with patch.object(Store, "get_notebook", inject):
                    generate(s, llm, nb.id, "briefing", persist=False)
            self.assertTrue(fired)
            prompt = llm.chat_prompts[-1]
            self.assertIn("ALPHA旧テキスト", prompt)
            self.assertNotIn("NEWx", prompt)

    def test_suggest_questions_reads_under_one_snapshot(self) -> None:
        """v0.2.721: same one-commit corpus contract for suggested
        questions — the prompt must carry only pre-replace rows."""
        from typing import Any

        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "t.db")
            with Store(db) as s:
                nb = s.create_notebook("研究")
                src = s.add_source(nb.id, "txt", "資料", "/t", "h0")
                s.add_chunks(src.id, ["ALPHA旧テキスト。"])

            orig = Store.get_notebook
            fired = []

            def inject(self2: Store, *a: Any, **kw: Any) -> Any:
                row = orig(self2, *a, **kw)
                if not fired:
                    fired.append(True)
                    with Store(db) as other:
                        other.replace_chunks_for_source(
                            src.id, ["NEWx新テキスト。"]
                        )
                return row

            with Store(db) as s:
                llm = FakeLLM(reply="1. 目的は何か？")
                with patch.object(Store, "get_notebook", inject):
                    suggest_questions(s, llm, nb.id)
            self.assertTrue(fired)
            prompt = llm.chat_prompts[-1]
            self.assertIn("ALPHA旧テキスト", prompt)
            self.assertNotIn("NEWx", prompt)

    def test_questions_fingerprint_reads_under_one_snapshot(self) -> None:
        """v0.2.721: a torn fingerprint (sources@commitA + hits@commitB)
        would label cached questions with a state that never existed —
        both halves read under one snapshot."""
        from typing import Any

        from shoin.studio import questions_fingerprint

        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "t.db")
            with Store(db) as s:
                nb = s.create_notebook("研究")
                src = s.add_source(nb.id, "txt", "資料", "/t", "h0")
                s.add_chunks(src.id, ["ALPHA旧テキスト。"])

            orig = Store.sources_for_notebook
            fired = []

            def inject(self2: Store, *a: Any, **kw: Any) -> Any:
                rows = orig(self2, *a, **kw)
                if not fired:
                    fired.append(True)
                    with Store(db) as other:
                        other.replace_chunks_for_source(
                            src.id, ["NEWx新テキスト。"]
                        )
                return rows

            with Store(db) as s:
                with patch.object(Store, "sources_for_notebook", inject):
                    fp = questions_fingerprint(s, nb.id)
            self.assertTrue(fired)
            hit_texts = {h[2] for h in fp[1]}
            self.assertEqual(hit_texts, {"ALPHA旧テキスト。"})

    def test_suggest_questions_fingerprinted_keys_on_generation_state(self) -> None:
        """v0.2.723: the cache key must describe the corpus state the
        questions were actually generated from. _h_questions used to key on
        a fingerprint computed BEFORE generation — a write landing between
        the lookup and the generation sampled state B but cached under
        state A's key, and a later request at state A was served suggestions
        describing content it never had."""
        from shoin.studio import (
            questions_fingerprint,
            suggest_questions_fingerprinted,
        )

        llm = FakeLLM(reply="生成された質問は何か?\n別の質問か?")
        questions, fp = suggest_questions_fingerprinted(
            self.store, llm, self.nb
        )
        # Unchanged corpus: returned fingerprint is exactly the recomputed one.
        self.assertEqual(fp, questions_fingerprint(self.store, self.nb))
        self.assertEqual(questions, ["生成された質問は何か?", "別の質問か?"])

        # Corpus moved after a pre-lookup fingerprint: the returned key must
        # track the NEW state the questions were generated from, not the
        # stale lookup key the old handler cached under.
        stale_fp = questions_fingerprint(self.store, self.nb)
        src = self.store.sources_for_notebook(self.nb)[0]
        self.store.replace_chunks_for_source(src.id, ["全く別の新本文。"])
        questions, gen_fp = suggest_questions_fingerprinted(
            self.store, llm, self.nb
        )
        self.assertNotEqual(gen_fp, stale_fp)
        self.assertEqual(gen_fp, questions_fingerprint(self.store, self.nb))

    def test_suggest_questions_fallback_titles_share_the_snapshot(self) -> None:
        """v0.2.725 (product-review #109): the title fallback must reuse
        the titles read inside the generation snapshot, not re-read
        sources_for_notebook after it — a rename landing between the two
        reads cached a question naming the NEW title under a fingerprint
        describing the OLD one (the key/content mismatch v0.2.723 closed
        on the primary path). The call-count pin is what keeps the second
        read from silently re-opening the tear."""
        from typing import Any

        calls = 0
        orig = Store.sources_for_notebook

        def spy(self2: Store, *a: Any, **kw: Any) -> Any:
            nonlocal calls
            calls += 1
            return orig(self2, *a, **kw)

        with patch.object(Store, "sources_for_notebook", spy):
            qs = suggest_questions(
                self.store, FakeLLM(chat_error=True), self.nb
            )
        self.assertEqual(calls, 1)
        self.assertEqual(qs, ["「資料1」とは何ですか", "「資料2」とは何ですか"])

    def test_all_kinds_have_instructions(self) -> None:
        llm = FakeLLM(reply="本文 [S1]。")
        for kind in KINDS:
            result = generate(self.store, llm, self.nb, kind, persist=False)
            self.assertEqual(result.kind, kind)

    def test_suggest_questions_parses_lines(self) -> None:
        # NFKC normalization converts full-width ？ → ASCII ? in output questions.
        llm = FakeLLM(
            reply=(
                "1. 目的は何か？\n- 仕組みはどう動きますか?\n"
                "* 装飾のみのノイズ行\n結論として要約\n2. 制約は何か"
            )
        )
        qs = suggest_questions(self.store, llm, self.nb)
        self.assertEqual(qs, ["目的は何か?", "仕組みはどう動きますか?", "制約は何か"])

    def test_suggest_questions_drops_unanswerable_and_duplicate(self) -> None:
        """v0.2.259+: a suggested question must be askable — /ask rejects
        questions over MAX_QUESTION_LEN, so a runaway LLM line that long would
        be a chip the app itself cannot answer. Duplicate lines must not
        render as identical chips."""
        from shoin.config import MAX_QUESTION_LEN

        llm = FakeLLM(
            reply="良い質問か？\n良い質問か？\n"
            + "長い質問" * MAX_QUESTION_LEN + "？\n"
            + "別の質問か？"
        )
        qs = suggest_questions(self.store, llm, self.nb)
        self.assertEqual(qs, ["良い質問か?", "別の質問か?"])

    def test_suggest_questions_dedups_variant_spellings(self) -> None:
        """v0.2.545: chips that differ only in orthography (kana spelling,
        accents, digit rows) answer identically — term_variants bridges
        that spelling at ask time — so showing both is a duplicate chip."""
        llm = FakeLLM(
            reply="データ設計はどうか?\nでーた設計はどうか?\ncafé の要点は何か?\ncafe の要点は何か?"
        )
        qs = suggest_questions(self.store, llm, self.nb)
        self.assertEqual(qs, ["データ設計はどうか?", "café の要点は何か?"])

    def test_suggest_questions_accepts_ka_with_trailing_period(self) -> None:
        """LLMs often append 。 even with 'no decoration' instructions — must not drop."""
        llm = FakeLLM(reply="この書院はどう動くのか。\n内容について説明します。")
        qs = suggest_questions(self.store, llm, self.nb)
        self.assertEqual(qs, ["この書院はどう動くのか。"])

    def test_suggest_questions_accepts_ka_with_fullwidth_period(self) -> None:
        """Fullwidth period ． (U+FF0E) becomes ASCII . after NFKC; rstrip must still strip it."""
        # Before the fix, rstrip("。．!?") contained U+FF0E (fullwidth period) but not
        # U+002E (ASCII period).  After NFKC normalization the string contains U+002E,
        # so the trailing period was never stripped and the question was silently dropped.
        llm = FakeLLM(reply="この書院はどう動くのか．\n内容について説明します。")
        qs = suggest_questions(self.store, llm, self.nb)
        # q is the NFKC-normalised form (fullwidth period → ASCII period); still kept in output.
        self.assertEqual(qs, ["この書院はどう動くのか."])

    def test_suggest_questions_accepts_kudasai_form(self) -> None:
        """Polite request form 〜てください must be accepted as a question.

        Before the fix only '?' and lines ending with 'か' were accepted, so
        a valid question like '主要なポイントを教えてください。' was silently dropped.
        """
        llm = FakeLLM(reply="主要なポイントを教えてください。\n通常の文です。")
        qs = suggest_questions(self.store, llm, self.nb)
        self.assertEqual(qs, ["主要なポイントを教えてください。"])

    def test_suggest_questions_accepts_deshou_form(self) -> None:
        """Soft-question form 〜でしょう (without trailing か) must be accepted."""
        llm = FakeLLM(reply="この方法はどうでしょう。\n普通の文。")
        qs = suggest_questions(self.store, llm, self.nb)
        self.assertEqual(qs, ["この方法はどうでしょう。"])

    def test_suggest_questions_strips_katakana_middle_dot_bullet(self) -> None:
        """Katakana middle dot ・ (U+30FB) must be stripped as a bullet prefix.

        NFKC does NOT convert ・ (U+30FB) to · (U+00B7) — they stay distinct —
        so the regex must include U+30FB explicitly.  Without the fix, questions
        prefixed with ・ were returned with the bullet still attached.
        """
        llm = FakeLLM(reply="・ 目的は何か？\n・仕組みはどう動きますか？\n通常の回答文。")
        qs = suggest_questions(self.store, llm, self.nb)
        # The ・ prefix must be stripped; NFKC converts ？ → ?
        self.assertIn("目的は何か?", qs)
        self.assertIn("仕組みはどう動きますか?", qs)
        # Neither question should retain the ・ bullet
        self.assertFalse(any(q.startswith("・") for q in qs))

    def test_suggest_questions_strips_parenthesized_number_prefix(self) -> None:
        """Full-width （1） is NFKC-normalized to (1) and must be stripped as a list prefix."""
        llm = FakeLLM(reply="（1）目的は何か？\n（2）仕組みはどう動きますか？\n通常の回答文。")
        qs = suggest_questions(self.store, llm, self.nb)
        self.assertIn("目的は何か?", qs)
        self.assertIn("仕組みはどう動きますか?", qs)
        self.assertFalse(
            any(q.startswith("(") for q in qs),
            "parenthesized prefix must be stripped",
        )

    def test_suggest_questions_strips_fullwidth_list_prefixes(self) -> None:
        """CJK-first LLMs often emit １. or ２） prefixes — NFKC normalization must strip them."""
        llm = FakeLLM(
            reply="１. 目的は何か？\n２） 仕組みはどう動きますか？\n３、制約は何か"
        )
        qs = suggest_questions(self.store, llm, self.nb)
        # Full-width numbers/punctuation must be stripped; bare question text remains.
        # NFKC also converts full-width ？ → ASCII ?, so check for ASCII ?.
        self.assertIn("目的は何か?", qs)
        self.assertIn("仕組みはどう動きますか?", qs)
        self.assertIn("制約は何か", qs)

    def test_suggest_questions_preserves_digit_leading_questions(self) -> None:
        """Questions that legitimately start with digits must not be corrupted.

        lstrip("0123456789...") was used before v0.1.66 and stripped any leading
        digit, turning "2024年の出来事は？" into "年の出来事は？".  The regex
        replacement only strips recognised list-prefix patterns (e.g. "1. ", "3、")
        so questions about years or 3D/IPv6 topics survive intact.
        """
        llm = FakeLLM(reply="1. 目的は何か？\n2024年の出来事は？\n3Dモデリングとは何ですか？")
        qs = suggest_questions(self.store, llm, self.nb)
        # numbered prefix must be stripped from first question
        self.assertIn("目的は何か?", qs)
        # year-leading question must not have its digits stripped
        self.assertIn("2024年の出来事は?", qs)
        # alphanumeric-code question must survive intact
        self.assertIn("3Dモデリングとは何ですか?", qs)

    def test_suggest_questions_empty_notebook(self) -> None:
        empty = self.store.create_notebook("空")
        self.assertEqual(suggest_questions(self.store, FakeLLM(), empty.id), [])

    def test_suggest_questions_llm_unavailable_falls_back_to_titles(self) -> None:
        """v0.2.660 (product-review #43): an unreachable model must not
        collapse the suggestion surface to [] — the notebook's own source
        titles yield deterministic skeleton questions (the eval --gen
        shape), answerable by construction."""
        qs = suggest_questions(self.store, FakeLLM(chat_error=True), self.nb)
        self.assertEqual(qs, ["「資料1」とは何ですか", "「資料2」とは何ですか"])

    def test_suggest_questions_fallback_skips_unusable_titles(self) -> None:
        """URL-lookalike, oversized, and fold-duplicate titles are skipped
        rather than quoted verbatim; every title unusable still yields []."""
        nb = self.store.create_notebook("n")
        url = self.store.add_source(nb.id, "txt", "https://example.com/x", "/u", "h1")
        long_ = self.store.add_source(nb.id, "txt", "長" * 61, "/l", "h2")
        good = self.store.add_source(nb.id, "txt", "鍵となる資料", "/g", "h3")
        dup = self.store.add_source(nb.id, "txt", "鍵となる資料", "/g2", "h4")
        for src in (url, long_, good, dup):
            self.store.add_chunks(src.id, ["本文テキスト。"])
        qs = suggest_questions(self.store, FakeLLM(chat_error=True), nb.id)
        self.assertEqual(qs, ["「鍵となる資料」とは何ですか"])

    def test_suggest_questions_offline_names_distinct_sections_and_retrieves_evidence(self) -> None:
        from shoin.qa import ask

        nb = self.store.create_notebook("施設管理").id
        contact = "夜間の緊急連絡先は守衛室の内線３１７です。"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "引継ぎ資料.md"
            path.write_text(
                "# 巡回手順\n"
                + "指定された経路を回り、点検結果を記録簿に記入してください。" * 8
                + "\n\n# 夜間の緊急連絡先\n" + contact,
                encoding="utf-8",
            )
            src = index_source(self.store, nb, str(path)).source
        llm = FakeLLM(chat_error=True)
        with patch.dict("os.environ", {"SHOIN_LANG": "ja"}):
            questions = suggest_questions(self.store, llm, nb)
            self.assertEqual(
                questions, ["「巡回手順」とは何ですか", "「夜間の緊急連絡先」とは何ですか"],
            )
            answer = ask(self.store, llm, nb, questions[1], persist=False)
        self.assertTrue(answer.degraded)
        self.assertEqual(answer.report["source_id_map"], {"S1": src.id})
        self.assertIn(contact, answer.report["source_excerpts"]["S1"])

    def test_suggest_questions_fallback_empty_when_no_clean_titles(self) -> None:
        nb = self.store.create_notebook("n")
        src = self.store.add_source(nb.id, "txt", "https://example.com", "/u", "h1")
        self.store.add_chunks(src.id, ["本文テキスト。"])
        self.assertEqual(
            suggest_questions(self.store, FakeLLM(chat_error=True), nb.id), []
        )

    def test_suggest_questions_fallback_respects_n(self) -> None:
        qs = suggest_questions(
            self.store, FakeLLM(chat_error=True), self.nb, n=1
        )
        self.assertEqual(qs, ["「資料1」とは何ですか"])

    def test_suggest_questions_bare_question_mark_rejected(self) -> None:
        """A lone '?' (1 char) must not be accepted as a question — minimum length is 2."""
        llm = FakeLLM(reply="?\n??\n本当にそうですか?")
        qs = suggest_questions(self.store, llm, self.nb)
        self.assertNotIn("?", qs)
        self.assertIn("本当にそうですか?", qs)
        self.assertIn("??", qs)  # 2-char bare "??" still accepted (edge case, not harmful)

    def test_generate_missing_notebook_raises(self) -> None:
        with self.assertRaises(StoreError) as ctx:
            generate(self.store, FakeLLM(), 99999, "briefing")
        self.assertEqual(ctx.exception.code, "NOTEBOOK_NOT_FOUND")

    def test_generate_empty_llm_response_raises(self) -> None:
        """Empty string from LLM must raise SYSTEM_LLM_BAD_RESPONSE, not silently persist."""
        with self.assertRaises(LLMError) as ctx:
            generate(self.store, FakeLLM(reply=""), self.nb, "briefing")
        self.assertEqual(ctx.exception.code, "SYSTEM_LLM_BAD_RESPONSE")

    def test_generate_whitespace_only_llm_response_raises(self) -> None:
        """Whitespace-only LLM response must also raise SYSTEM_LLM_BAD_RESPONSE."""
        with self.assertRaises(LLMError) as ctx:
            generate(self.store, FakeLLM(reply="   \n  "), self.nb, "briefing")
        self.assertEqual(ctx.exception.code, "SYSTEM_LLM_BAD_RESPONSE")

    def test_suggest_questions_missing_notebook_raises(self) -> None:
        with self.assertRaises(StoreError) as ctx:
            suggest_questions(self.store, FakeLLM(), 99999)
        self.assertEqual(ctx.exception.code, "NOTEBOOK_NOT_FOUND")

    def test_add_studio_output_missing_notebook_raises(self) -> None:
        """add_studio_output must raise NOTEBOOK_NOT_FOUND, not IntegrityError."""
        with self.assertRaises(StoreError) as ctx:
            self.store.add_studio_output(99999, "briefing", "body", "{}")
        self.assertEqual(ctx.exception.code, "NOTEBOOK_NOT_FOUND")

    def test_generate_english_instructions(self) -> None:
        import os

        llm = FakeLLM(reply="Summary [S1].")
        with patch.dict(os.environ, {"SHOIN_LANG": "en"}):
            result = generate(self.store, llm, self.nb, "briefing", persist=False)
        self.assertEqual(result.kind, "briefing")
        # Verify English strings appear in the prompt sent to the LLM.
        prompt = llm.chat_prompts[-1]
        self.assertIn("## Sources", prompt)
        self.assertIn("## Instructions", prompt)
        self.assertIn("Executive Summary", prompt)
        self.assertNotIn("## ソース", prompt)

    def test_suggest_questions_english_prompt(self) -> None:
        import os

        llm = FakeLLM(reply="What is this? How does it work?")
        with patch.dict(os.environ, {"SHOIN_LANG": "en"}):
            suggest_questions(self.store, llm, self.nb)
        prompt = llm.chat_prompts[-1]
        self.assertIn("## Sources", prompt)
        self.assertIn("questions a reader might ask", prompt)
        self.assertNotIn("## ソース", prompt)


class ExportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.nb = seed_notebook(self.store, n_sources=2)
        self.store.add_note(self.nb, "メモ1", "本文{中括弧}付き")
        self.store.add_studio_output(self.nb, "briefing", "要約 [S1]", "{}")

    def tearDown(self) -> None:
        self.store.close()

    def test_markdown_contains_sections(self) -> None:
        md = export(self.store, self.nb, "md")
        self.assertIn("# 研究", md)
        self.assertIn("1. 資料1", md)
        self.assertIn("### メモ1", md)
        self.assertIn("### briefing", md)

    def test_markdown_includes_chat_history(self) -> None:
        import json as _json

        report = _json.dumps({"source_map": {"S1": "資料1"}, "cited": [1], "invalid": []})
        self.store.add_message(self.nb, "user", "質問：主要点は？")
        self.store.add_message(self.nb, "assistant", "要約[S1]。", report)
        md = export(self.store, self.nb, "md")
        self.assertIn("## チャット履歴", md)
        self.assertIn("**User**: 質問：主要点は？", md)
        self.assertIn("**Assistant**", md)
        self.assertIn("S1=資料1", md)
        self.assertIn("要約[S1]。", md)

    def test_bibtex_escapes_braces(self) -> None:
        bib = export(self.store, self.nb, "bibtex")
        self.assertIn("@misc{shoin1,", bib)
        self.assertIn("title = {資料1}", bib)
        self.assertNotIn("{中括弧}", bib)  # braces never leak from titles

    def test_bibtex_escapes_backslashes(self) -> None:
        """Backslashes in titles/origins (e.g. Windows paths) must be doubled."""
        from shoin.export import _bib_escape

        self.assertEqual(_bib_escape("C:\\Users\\file.txt"), "C:\\\\Users\\\\file.txt")
        # Braces escape to {\{} / {\}} (balanced BibTeX groups rendering literal braces
        # in LaTeX); backslash is escaped first to avoid double-escaping the result.
        self.assertEqual(_bib_escape("a\\{b}"), "a\\\\{\\{}b{\\}}")

    def test_bibtex_escapes_tex_special_chars(self) -> None:
        """TeX special characters must be escaped so LaTeX can compile the .bib file.

        % causes silent truncation (comment); & causes a LaTeX error outside tabular;
        $ starts math mode; # is a parameter marker; _ causes errors outside math.
        ^ is the superscript operator; ~ is a non-breaking space (active character).
        """
        from shoin.export import _bib_escape

        # percent sign: most destructive — silently truncates rest of field in TeX
        self.assertEqual(_bib_escape("100%"), "100\\%")
        # URL with percent-encoded space (%20) and ampersand must both be escaped
        url = "https://example.com/page?q=hello%20world&lang=en"
        escaped = _bib_escape(url)
        self.assertIn("\\%20", escaped)   # %20 → \%20 (percent sign escaped, digits untouched)
        self.assertIn("\\&", escaped)     # & → \&
        # ampersand
        self.assertEqual(_bib_escape("foo & bar"), "foo \\& bar")
        # dollar sign
        self.assertEqual(_bib_escape("$5 off"), "\\$5 off")
        # hash
        self.assertEqual(_bib_escape("item #1"), "item \\#1")
        # underscore (common in filenames and URLs)
        self.assertEqual(_bib_escape("my_file.txt"), "my\\_file.txt")
        # backslash before percent must not produce \\% (already escaped)
        self.assertEqual(_bib_escape("\\%"), "\\\\\\%")
        # caret: TeX superscript operator — LaTeX error in text mode.
        # \^{} produces a circumflex accent over an empty box (visually ^).
        # The {} must NOT be corrupted to () by the {/} → (/) substitution.
        self.assertEqual(_bib_escape("O(n^2)"), "O(n\\^{}2)")
        self.assertNotIn("\\^()", _bib_escape("x^y"),
                         "\\^{} must keep LaTeX braces, not () from the literal-brace substitution")
        # tilde: TeX active char (non-breaking space) — common in academic URLs.
        # \~{} produces a tilde accent over an empty box (visually ~).
        url_tilde = "http://example.com/~user/paper.pdf"
        self.assertIn("\\~{}", _bib_escape(url_tilde))
        self.assertEqual(_bib_escape("~"), "\\~{}")

    def test_ris_date_uses_slash_format(self) -> None:
        """RIS 2001 spec requires DA  - YYYY/MM/DD (slashes), not ISO 8601 dashes."""
        ris = export(self.store, self.nb, "ris")
        import re as _re
        # Every DA field must use slashes, not dashes.
        for da_val in _re.findall(r"DA  - (\S+)", ris):
            self.assertRegex(
                da_val, r"^\d{4}/\d{2}/\d{2}$",
                f"DA field {da_val!r} must use YYYY/MM/DD",
            )

    def test_bibtex_note_uses_date_only(self) -> None:
        """BibTeX note field must use just the date (YYYY-MM-DD), not a full timestamp."""
        import re as _re

        bib = export(self.store, self.nb, "bibtex")
        notes = _re.findall(r"note\s*=\s*\{([^}]+)\}", bib)
        self.assertTrue(notes, "no note fields found in BibTeX output")
        for note in notes:
            # The timestamp portion must be date-only (10 chars: YYYY-MM-DD)
            m = _re.search(r"added (\S+)", note)
            self.assertIsNotNone(m, f"'added <date>' not found in note: {note!r}")
            date_val = m.group(1)  # type: ignore[union-attr]
            self.assertRegex(date_val, r"^\d{4}-\d{2}-\d{2}$",
                             f"note date must be YYYY-MM-DD, got {date_val!r}")

    def test_ris_structure(self) -> None:
        ris = export(self.store, self.nb, "ris")
        self.assertEqual(ris.count("TY  - GEN"), 2)
        self.assertEqual(ris.count("ER  -"), 2)

    def test_ris_entries_separated_by_blank_line(self) -> None:
        """RIS 2001 spec requires a blank line between entries (two or more sources)."""
        ris = export(self.store, self.nb, "ris")
        # With 2 sources the output must contain a blank line between the two entries.
        self.assertIn("ER  -\n\nTY  - GEN", ris, "RIS entries must be separated by a blank line")

    def test_ris_escape_handles_crlf(self) -> None:
        """CRLF (Windows) line endings in field values must collapse to a single space."""
        from shoin.export import _ris_escape

        self.assertEqual(_ris_escape("line1\r\nline2"), "line1 line2")
        self.assertEqual(_ris_escape("line1\rline2"), "line1 line2")

    def test_bib_escape_handles_crlf(self) -> None:
        """CRLF (Windows) line endings in BibTeX field values must collapse to a single space."""
        from shoin.export import _bib_escape

        self.assertEqual(_bib_escape("line1\r\nline2"), "line1 line2")

    def test_unknown_format(self) -> None:
        with self.assertRaises(ValueError):
            export(self.store, self.nb, "docx")

    def test_export_missing_notebook_raises_for_all_formats(self) -> None:
        """bibtex and ris must raise NOTEBOOK_NOT_FOUND, not return empty strings."""
        from shoin.store import StoreError

        for fmt in ("md", "bibtex", "ris"):
            with self.assertRaises(StoreError) as cm:
                export(self.store, 99999, fmt)
            self.assertEqual(cm.exception.code, "NOTEBOOK_NOT_FOUND", msg=f"format={fmt}")

    def test_notes_crud(self) -> None:
        notes = self.store.list_notes(self.nb)
        self.assertEqual(len(notes), 1)
        self.store.delete_note(int(notes[0]["id"]))
        self.assertEqual(self.store.list_notes(self.nb), [])

    def test_markdown_invalid_citation_report_ignored(self) -> None:
        """Corrupted citation_report in DB must not crash export_markdown."""
        self.store.conn.execute(
            "INSERT INTO messages(notebook_id, role, body, citation_report, created_at)"
            " VALUES (?, 'assistant', 'reply text', 'NOT_VALID_JSON', '2024-01-01T00:00:00Z')",
            (self.nb,),
        )
        self.store.conn.commit()
        md = export(self.store, self.nb, "md")
        self.assertIn("reply text", md)
        self.assertIn("**Assistant**:", md)

    def test_markdown_english_section_headers(self) -> None:
        import os

        with patch.dict(os.environ, {"SHOIN_LANG": "en"}):
            md = export(self.store, self.nb, "md")
        self.assertIn("## Sources", md)
        self.assertIn("## Notes", md)
        self.assertIn("## Studio Output", md)
        self.assertNotIn("## ソース", md)
        self.assertNotIn("## ノート", md)

    def test_markdown_english_chat_section_and_source_label(self) -> None:
        import json as _json
        import os

        report = _json.dumps({"source_map": {"S1": "Doc1"}, "cited": [1], "invalid": []})
        self.store.add_message(self.nb, "user", "Question?")
        self.store.add_message(self.nb, "assistant", "Answer [S1].", report)
        with patch.dict(os.environ, {"SHOIN_LANG": "en"}):
            md = export(self.store, self.nb, "md")
        self.assertIn("## Chat History", md)
        self.assertNotIn("## チャット履歴", md)
        self.assertIn("(sources:", md)
        self.assertNotIn("(引用元:", md)

    def test_markdown_message_empty_citation_report(self) -> None:
        """Assistant message with empty citation_report '{}' must export without crash."""
        self.store.add_message(self.nb, "user", "Q?")
        self.store.add_message(self.nb, "assistant", "A.", "{}")
        md = export(self.store, self.nb, "md")
        self.assertIn("**Assistant**", md)
        self.assertIn("A.", md)

    def test_markdown_empty_notebook(self) -> None:
        """Notebook with no sources, notes, or messages must still export cleanly."""
        empty_nb = self.store.create_notebook("空白").id
        md = export(self.store, empty_nb, "md")
        self.assertIn("# 空白", md)
        self.assertIn("ソース", md)

    def test_markdown_source_map_sorted_numerically_with_10_plus_sources(self) -> None:
        """source_map legend with S1..S10+ must be sorted numerically, not lexicographically.

        Lexicographic sort gives S1, S10, S2, S3 ... ; numeric gives S1, S2, S3, ... S10.
        """
        import json as _json

        source_map = {f"S{i}": f"資料{i}" for i in range(1, 12)}
        report = _json.dumps({"source_map": source_map, "cited": list(range(1, 12)), "invalid": []})
        self.store.add_message(self.nb, "user", "質問")
        self.store.add_message(self.nb, "assistant", "回答", report)
        md = export(self.store, self.nb, "md")
        # Extract the legend line
        legend_line = next(ln for ln in md.splitlines() if "S1=" in ln and "S10=" in ln)
        keys_in_order = [
            part.split("=")[0]
            for part in legend_line.split("(引用元: ")[-1].rstrip("):").split(", ")
        ]
        expected = [f"S{i}" for i in range(1, 12)]
        self.assertEqual(
            keys_in_order, expected,
            "source_map legend must be in numeric order S1, S2, ..., S10, S11",
        )


class StudioHitsEdgeCaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.nb = seed_notebook(self.store)

    def tearDown(self) -> None:
        self.store.close()

    def test_overview_hits_per_source_zero_returns_empty(self) -> None:
        """per_source=0 must skip all sources and return an empty list."""
        hits = overview_hits(self.store, self.nb, per_source=0)
        self.assertEqual(hits, [])

    def test_overview_hits_single_chunk_source(self) -> None:
        """A source with exactly 1 chunk must return that chunk for any per_source >= 1."""
        store = Store(":memory:")
        nb = store.create_notebook("one-chunk").id
        src = store.add_source(nb, "txt", "tiny", "/t", "h1")
        store.add_chunks(src.id, ["唯一のチャンク"])
        hits = overview_hits(store, nb, per_source=3)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].text, "唯一のチャンク")
        store.close()

    def test_overview_hits_per_source_one_returns_first_chunk(self) -> None:
        """per_source=1 on a multi-chunk source must return exactly one chunk (seq=0)."""
        store = Store(":memory:")
        nb = store.create_notebook("one-sample").id
        src = store.add_source(nb, "txt", "multi", "/m", "h2")
        store.add_chunks(src.id, ["序章", "第一章", "第二章", "結論"])
        hits = overview_hits(store, nb, per_source=1)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].text, "序章")  # seq=0, the first chunk
        store.close()


class PipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.nb = self.store.create_notebook("取込").id

    def tearDown(self) -> None:
        self.store.close()

    def _tmp_txt(self, tmpdir: str, body: str) -> str:
        path = Path(tmpdir) / "doc.txt"
        path.write_text(body, encoding="utf-8")
        return str(path)

    def test_index_source_no_llm(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            result = index_source(self.store, self.nb, self._tmp_txt(td, "段落。" * 50))
        self.assertGreaterEqual(result.n_chunks, 1)
        self.assertEqual(result.n_embedded, 0)
        self.assertEqual(self.store.counts(self.nb)["chunks"], result.n_chunks)

    def test_index_source_with_embedding(self) -> None:
        llm = FakeLLM(embedding_model="nomic-embed-text")
        with tempfile.TemporaryDirectory() as td:
            result = index_source(self.store, self.nb, self._tmp_txt(td, "本文。" * 50), llm)
        self.assertEqual(result.n_embedded, result.n_chunks)

    def test_index_source_rolls_back_orphan_source_on_chunk_failure(self) -> None:
        """v0.2.722: add_source commits before add_chunks — a failure in
        between used to leave a committed source row with zero chunks
        (invisible to retrieval, listed as a source, and blocking re-add
        via the sha256 dedupe). The row is rolled back."""
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(StoreError) as ctx:
                with patch.object(
                    Store,
                    "add_chunks",
                    side_effect=StoreError("SYSTEM_INTERNAL_ERROR", "disk full"),
                ):
                    index_source(
                        self.store, self.nb, self._tmp_txt(td, "本文。" * 50)
                    )
        self.assertEqual(ctx.exception.code, "SYSTEM_INTERNAL_ERROR")
        # No orphan: zero sources committed for this notebook.
        self.assertEqual(self.store.sources_for_notebook(self.nb), [])

    def test_index_source_failure_does_not_delete_prior_source(self) -> None:
        """v0.2.722: the rollback only touches the row this call committed —
        a duplicate-sha re-add attempt fails before add_source and must not
        disturb the existing source."""
        with tempfile.TemporaryDirectory() as td:
            path = self._tmp_txt(td, "本文。" * 50)
            first = index_source(self.store, self.nb, path)
            self.assertEqual(
                len(self.store.sources_for_notebook(self.nb)), 1
            )
            # Same file → same sha256 → SOURCE_ALREADY_EXISTS before any
            # new commit; the original row must survive untouched.
            with self.assertRaises(StoreError) as ctx:
                index_source(self.store, self.nb, path)
            self.assertEqual(ctx.exception.code, "SOURCE_ALREADY_EXISTS")
            rows = self.store.sources_for_notebook(self.nb)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].id, first.source.id)

    def test_embed_partial_failure_keeps_progress(self) -> None:
        src = self.store.add_source(self.nb, "txt", "t", "/tmp/t", "x")
        texts = ["a", "b", "c", "d"]
        ids = self.store.add_chunks(src.id, texts)
        llm = FakeLLM(embedding_model="m", fail_embed_after=1)
        with patch("shoin.pipeline.EMBED_BATCH", 2):
            done = _embed_chunks(self.store, llm, ids, texts)
        self.assertEqual(done, 2)  # first batch persisted, second failed

    def test_embed_partial_failure_records_model(self) -> None:
        """embed_model is recorded even on partial LLM failure so future
        model-change warnings fire."""
        src = self.store.add_source(self.nb, "txt", "tp", "/tmp/tp", "xp")
        texts = ["a", "b", "c", "d"]
        ids = self.store.add_chunks(src.id, texts)
        llm = FakeLLM(embedding_model="nomic-embed-text", fail_embed_after=1)
        with patch("shoin.pipeline.EMBED_BATCH", 2):
            done = _embed_chunks(self.store, llm, ids, texts)
        self.assertEqual(done, 2)
        self.assertEqual(self.store.get_setting("embed_model"), "nomic-embed-text")

    def test_embed_model_change_warns_and_returns_zero(self) -> None:
        """Changing SHOIN_EMBED_MODEL prints a warning and skips embedding to keep DB coherent."""
        src = self.store.add_source(self.nb, "txt", "t2", "/tmp/t2", "y")
        ids = self.store.add_chunks(src.id, ["text"])
        # Seed a first embedding run with model-A.
        self.store.set_setting("embed_model", "model-A")
        llm_b = FakeLLM(embedding_model="model-B")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            done = _embed_chunks(self.store, llm_b, ids, ["text"])
        self.assertIn("model-A", err.getvalue())
        self.assertIn("model-B", err.getvalue())
        # Mismatch must skip all embedding so the DB stays coherent.
        self.assertEqual(done, 0)
        # Stored model must not be updated — old embeddings are still model-A.
        self.assertEqual(self.store.get_setting("embed_model"), "model-A")

    def test_reindex_notebook_re_embeds_all_chunks(self) -> None:
        """reindex_notebook re-embeds every chunk and returns (n, total)."""
        # PipelineTest has no sources by default; seed one first.
        src = self.store.add_source(self.nb, "txt", "t", "/tmp/t", "hash-ri")
        self.store.add_chunks(src.id, ["段落A。", "段落B。", "段落C。"])
        llm = FakeLLM(embedding_model="nomic-embed-text")
        n, total = reindex_notebook(self.store, llm, self.nb)
        self.assertEqual(n, total)
        self.assertGreater(total, 0)
        for chunk in self.store.chunks_for_notebook(self.nb):
            self.assertIsNotNone(chunk.embedding)

    def test_reindex_empty_notebook_returns_zero(self) -> None:
        empty_nb = self.store.create_notebook("空").id
        n, total = reindex_notebook(self.store, FakeLLM(embedding_model="m"), empty_nb)
        self.assertEqual((n, total), (0, 0))

    def test_reindex_missing_notebook_raises(self) -> None:
        with self.assertRaises(StoreError) as cm:
            reindex_notebook(self.store, FakeLLM(embedding_model="m"), 99999)
        self.assertEqual(cm.exception.code, "NOTEBOOK_NOT_FOUND")

    def test_reindex_after_model_change_succeeds(self) -> None:
        """reindex_notebook must bypass the mismatch guard — it IS the migration path.

        Bug introduced in v0.1.61: _embed_chunks returned 0 when stored_model !=
        current_model, blocking the one command meant to fix that mismatch.
        Fix: reindex_notebook passes force=True to _embed_chunks.
        """
        src = self.store.add_source(self.nb, "txt", "t-rm", "/tmp/t-rm", "hash-rm")
        ids = self.store.add_chunks(src.id, ["段落X。"])
        # First pass: embed with model-A, store records "model-A".
        llm_a = FakeLLM(embedding_model="model-A")
        _embed_chunks(self.store, llm_a, ids, ["段落X。"])
        self.assertEqual(self.store.get_setting("embed_model"), "model-A")

        # User switches to model-B and runs reindex — must not be blocked.
        llm_b = FakeLLM(embedding_model="model-B")
        n, total = reindex_notebook(self.store, llm_b, self.nb)

        self.assertEqual(n, total, "reindex must embed all chunks")
        self.assertGreater(total, 0)
        # After reindex the stored model must reflect the new model.
        self.assertEqual(self.store.get_setting("embed_model"), "model-B")

    def test_embed_chunks_chunk_deleted_mid_batch_does_not_raise(self) -> None:
        """set_embedding raises StoreError when a chunk is concurrently deleted.
        _embed_chunks must absorb it (best-effort), not propagate it to the caller."""
        from unittest.mock import patch

        from shoin.store import StoreError as SE

        src = self.store.add_source(self.nb, "txt", "td", "/tmp/td", "zz")
        ids = self.store.add_chunks(src.id, ["a", "b", "c", "d"])
        llm = FakeLLM(embedding_model="model-x")
        call_count = 0

        def _set_embedding_raises_on_third(chunk_id, vec, *, commit=True):
            nonlocal call_count
            call_count += 1
            if call_count == 3:
                raise SE("CHUNK_NOT_FOUND", "chunk deleted mid-batch")

        with patch.object(self.store, "set_embedding", side_effect=_set_embedding_raises_on_third):
            done = _embed_chunks(self.store, llm, ids, ["a", "b", "c", "d"])
        # First batch had 4 chunks; failed on the 3rd → 0 committed from this batch.
        self.assertEqual(done, 0)

    def test_embed_chunks_chunk_deleted_partial_batch_not_committed(self) -> None:
        """When set_embedding raises mid-batch, the uncommitted partial-batch
        writes must be rolled back so they aren't silently flushed by set_setting()."""
        from unittest.mock import patch

        from shoin.store import StoreError as SE

        src = self.store.add_source(self.nb, "txt", "tc", "/tmp/tc", "zz2")
        ids = self.store.add_chunks(src.id, ["p", "q", "r", "s"])
        llm = FakeLLM(embedding_model="model-y")
        call_count = 0

        real_set_embedding = self.store.set_embedding

        def _spy_raises_on_third(chunk_id, vec, *, commit=True):
            nonlocal call_count
            call_count += 1
            if call_count == 3:
                raise SE("CHUNK_NOT_FOUND", "chunk deleted mid-batch")
            real_set_embedding(chunk_id, vec, commit=commit)

        with patch.object(self.store, "set_embedding", side_effect=_spy_raises_on_third):
            _embed_chunks(self.store, llm, ids, ["p", "q", "r", "s"])

        # After the StoreError abort and rollback, no chunks should have embeddings.
        for chunk in self.store.chunks_for_notebook(self.nb):
            self.assertIsNone(chunk.embedding, f"chunk {chunk.id} should not have embedding")


class CliTest(unittest.TestCase):
    def _run(self, argv: list[str], llm: FakeLLM) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(argv, llm=llm)
        return rc, out.getvalue(), err.getvalue()

    def test_full_workflow(self) -> None:
        llm = FakeLLM(reply="回答 [S1]。\n質問ですか？")
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            doc = Path(td) / "memo.txt"
            doc.write_text("会議メモ。決定事項あり。" * 20, encoding="utf-8")

            rc, out, _ = self._run(["--db", db, "notebook", "new", "案件A"], llm)
            self.assertEqual(rc, 0)
            self.assertIn("[1] 案件A", out)

            rc, out, _ = self._run(["--db", db, "add", "1", str(doc)], llm)
            self.assertEqual(rc, 0)
            self.assertIn("✓ memo", out)

            rc, out, _ = self._run(["--db", db, "ask", "1", "決定事項は？"], llm)
            self.assertEqual(rc, 0)
            self.assertIn("回答 [S1]", out)
            self.assertIn("[S1] memo", out)

            rc, out, _ = self._run(["--db", db, "studio", "1", "briefing"], llm)
            self.assertEqual(rc, 0)
            self.assertIn("[S1] memo", out)

            rc, out, _ = self._run(["--db", db, "questions", "1"], llm)
            self.assertEqual(rc, 0)
            self.assertIn("- 質問ですか?", out)

            rc, out, _ = self._run(["--db", db, "export", "1", "--format", "bibtex"], llm)
            self.assertEqual(rc, 0)
            self.assertIn("@misc{shoin1,", out)

            rc, out, _ = self._run(["--db", db, "notebook", "list"], llm)
            self.assertIn("sources=1", out)

    def test_ask_prints_degenerate_only_report(self) -> None:
        """v0.2.262: an answer of the same question repeated is a degenerate-
        only report — uncited filters questions, so cited/invalid/uncited are
        all empty and the old "---" guard silently dropped the loop warning
        that the Web badge shows."""
        llm = FakeLLM(
            reply=(
                "それは本当に有効であると言えますか？それは本当に有効であると言えますか？"
                "それは本当に有効であると言えますか？"
            )
        )
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            doc = Path(td) / "memo.txt"
            doc.write_text("会議メモ。決定事項あり。" * 20, encoding="utf-8")
            self._run(["--db", db, "notebook", "new", "案件A"], llm)
            self._run(["--db", db, "add", "1", str(doc)], llm)

            rc, out, _ = self._run(["--db", db, "ask", "1", "決定事項は？"], llm)
            self.assertEqual(rc, 0)
            self.assertIn("---", out)
            self.assertIn("繰り返し生成", out)

            # rename notebook
            rc, out, _ = self._run(["--db", db, "notebook", "rename", "1", "案件A改"], llm)
            self.assertEqual(rc, 0)
            self.assertIn("案件A改", out)

            # clear messages then verify
            rc, out, _ = self._run(["--db", db, "messages", "clear", "1"], llm)
            self.assertEqual(rc, 0)
            self.assertIn("クリア", out)

            rc, _, _ = self._run(["--db", db, "notebook", "delete", "1"], llm)
            self.assertEqual(rc, 0)

    def test_list_commands_on_missing_notebook_error_not_empty(self) -> None:
        """v0.2.553: `note list`/`messages list` on a nonexistent notebook
        must fail NOTEBOOK_NOT_FOUND like every mutating sibling — printing
        'empty' would silently report a missing notebook as an empty one."""
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            self._run(["--db", db, "notebook", "new", "x"], llm)
            for argv in (
                ["note", "list", "99999"],
                ["messages", "list", "99999"],
            ):
                rc, out, err = self._run(["--db", db, *argv], llm)
                self.assertEqual(rc, 1, argv)
                self.assertIn("NOTEBOOK_NOT_FOUND", err, argv)
            # Real empty notebook still prints the empty marker, not an error.
            rc, out, _ = self._run(["--db", db, "note", "list", "1"], llm)
            self.assertEqual(rc, 0)
            self.assertIn("ノートがありません", out)

    def test_add_directory_indexes_csv_and_preserves_it_in_notebook_import(self) -> None:
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            root = Path(td) / "docs"
            root.mkdir()
            text = '品目,在庫\n"ボルト,大",17'
            (root / "inventory.csv").write_bytes(text.encode("utf-8-sig"))
            self._run(["--db", db, "notebook", "new", "Inventory"], llm)

            rc, out, err = self._run(["--db", db, "add", "1", str(root)], llm)
            self.assertEqual(rc, 0, err)
            self.assertIn("✓ inventory.csv", out)
            with Store(db) as store:
                restored = store.import_notebook(store.export_notebook(1))
                source, = store.sources_for_notebook(restored.id)
                self.assertEqual(source.kind, "csv")
                self.assertIn('"ボルト,大",17', store.chunks_for_source(source.id)[0].text)

    def test_offline_csv_citation_keeps_a_multiline_record_together(self) -> None:
        with tempfile.TemporaryDirectory() as td, Store(":memory:") as store:
            path = Path(td) / "備品.csv"
            path.write_bytes(
                '品目,保管場所,個数\r\n予備電源,"第8保管庫,\r\n北側",9\r\n'
                '携帯無線,南事務所,4\r\n'.encode("cp932")
            )
            nb = store.create_notebook("設備台帳")
            index_source(store, nb.id, str(path))
            answer = ask(store, _NoEmbed(), nb.id, "予備電源", k=1, persist=False)
            self.assertTrue(answer.degraded)
            excerpt = answer.report["source_excerpts"]["S1"]
            self.assertIn('予備電源,"第8保管庫, 北側",9', excerpt.splitlines())
            self.assertIn("携帯無線,南事務所,4", excerpt.splitlines())

    def test_csv_with_unclosed_quote_keeps_original_text(self) -> None:
        text = '品目,保管場所\n予備電源,"第8保管庫\n北側"\n携帯無線,"南事務所'
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "備品.csv"
            path.write_text(text, encoding="utf-8")
            self.assertEqual(extract_file(path).text, text)

    def test_add_directory_expands_and_resyncs(self) -> None:
        """v0.2.748: `add <nb> <dir>` ingests every supported file under the
        folder (dot-entries and unsupported extensions skipped), and a re-run
        is a sync: unchanged files are no-ops, an edited file is refreshed in
        place (no stale second copy), duplicate content is skipped (rc 0)."""
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            root = Path(td) / "docs"
            (root / "sub").mkdir(parents=True)
            (root / ".git").mkdir()
            (root / "a.md").write_text("会議メモ。決定事項あり。" * 5, encoding="utf-8")
            (root / "sub" / "b.txt").write_text("第二の文書。結論は延期。" * 5, encoding="utf-8")
            (root / "sub" / "copy.md").write_text(
                (root / "a.md").read_text(encoding="utf-8"), encoding="utf-8"
            )
            (root / ".git" / "c.md").write_text("hidden", encoding="utf-8")
            (root / ".hidden.md").write_text("hidden", encoding="utf-8")
            (root / "img.bmp").write_bytes(b"BM")
            self._run(["--db", db, "notebook", "new", "x"], llm)

            rc, out, err = self._run(["--db", db, "add", "1", str(root)], llm)
            self.assertEqual(rc, 0, err)
            self.assertIn("✓ a.md", out)
            self.assertIn("✓ b.txt", out)
            self.assertIn("copy.md", out)
            self.assertIn("追加 2 / 更新 0 / 変更なし 0 / 重複 1 / 失敗 0", out)

            (root / "sub" / "b.txt").write_text("改訂版。結論は承認。" * 5, encoding="utf-8")
            (root / "new.html").write_text("<p>新しい資料。</p>", encoding="utf-8")
            rc, out, err = self._run(["--db", db, "add", "1", str(root)], llm)
            self.assertEqual(rc, 0, err)
            self.assertIn("= a.md", out)
            self.assertIn("追加 1 / 更新 1 / 変更なし 1 / 重複 1 / 失敗 0", out)

            store = Store(db)
            try:
                srcs = store.sources_for_notebook(1)
                self.assertEqual(
                    sorted(Path(s.origin).name for s in srcs),
                    ["a.md", "b.txt", "new.html"],
                )
                texts = " ".join(c.text for c in store.chunks_for_notebook(1))
                self.assertIn("改訂版", texts)
                self.assertNotIn("延期", texts)
            finally:
                store.close()

    def test_watch_polls_for_changes_without_removing_missing_sources(self) -> None:
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            base = ["--db", str(Path(td) / "shoin.db")]
            root = Path(td) / "vault"
            (root / "nested").mkdir(parents=True)
            for name in (".obsidian", ".trash"):
                (root / name).mkdir()
                (root / name / "hidden.md").write_text("not a note to index", encoding="utf-8")
            outside = Path(td) / "outside.md"
            outside.write_text("outside the vault", encoding="utf-8")
            (root / "linked.md").symlink_to(outside)
            (root / "extra.bin").write_bytes(b"not supported")
            edited = root / "nested" / "edited.md"
            edited.write_text("First revision.", encoding="utf-8")
            gone = root / "gone.md"
            gone.write_text("Original retained text.", encoding="utf-8")
            renamed = root / "renamed.md"
            new_path = root / "new.md"
            self._run(base + ["notebook", "new", "vault"], llm)
            initial: dict[str, int] = {}
            polls = 0

            def between_polls(_seconds: int) -> None:
                nonlocal polls
                polls += 1
                if polls == 1:
                    with Store(base[1]) as store:
                        initial.update({s.origin: s.id for s in store.sources_for_notebook(1)})
                    gone.rename(renamed)
                    edited.write_text("Second revision.", encoding="utf-8")
                    new_path.write_text("A newly created note.", encoding="utf-8")
                elif polls == 2:
                    # The move alone was deduped. An edit gives the new path its own source.
                    renamed.write_text("Revised text at the new path.", encoding="utf-8")
                    new_path.unlink()
                elif polls == 4:
                    raise KeyboardInterrupt

            with (
                patch("shoin.cli.time.sleep", side_effect=between_polls),
                patch("shoin.cli.index_source", wraps=cli.index_source) as index,
                patch("shoin.cli.refresh_source", wraps=cli.refresh_source) as refresh,
            ):
                rc, _, err = self._run(base + ["watch", "1", str(root)], llm)
            self.assertEqual((rc, err.strip()), (130, ""))
            self.assertEqual(polls, 4)
            self.assertEqual(index.call_count, 5)
            self.assertEqual(refresh.call_count, 1)
            self.assertEqual(set(initial), {str(edited), str(gone)})
            rc, out, err = self._run(base + ["source", "missing", "1", str(root)], llm)
            self.assertEqual((rc, err), (0, ""))
            self.assertIn(f"[{initial[str(gone)]}] gone.md", out)
            self.assertIn("new.md", out)
            with Store(base[1]) as store:
                sources = {s.origin: s.id for s in store.sources_for_notebook(1)}
                self.assertEqual(
                    sources.keys(), {str(edited), str(gone), str(renamed), str(new_path)}
                )
                self.assertEqual(sources[str(edited)], initial[str(edited)])
                self.assertEqual(sources[str(gone)], initial[str(gone)])
                texts = {c.text for c in store.chunks_for_notebook(1)}
                self.assertIn("Original retained text.", texts)
                self.assertIn("Second revision.", texts)
                self.assertNotIn("First revision.", texts)
                self.assertEqual(store.trash_list(), [])

    def test_watch_once_reports_errors_but_processes_other_files(self) -> None:
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            base = ["--db", str(Path(td) / "shoin.db")]
            root = Path(td) / "vault"
            root.mkdir()
            self._run(base + ["notebook", "new", "vault"], llm)
            command = base + ["watch", "1", str(root), "--once"]
            with patch("shoin.cli.time.sleep") as sleep:
                self.assertEqual(self._run(command, llm), (0, "", ""))
                (root / "a-empty.md").touch()
                (root / "z-note.md").write_text("A valid note.", encoding="utf-8")
                rc, out, err = self._run(command, llm)
                sleep.assert_not_called()
            self.assertEqual(rc, 1)
            self.assertIn("INGEST_EMPTY", err)
            self.assertIn("✓ z-note.md", out)
            invalid = base + ["watch", "1", str(root / "absent"), "--once"]
            rc, _, err = self._run(invalid, llm)
            self.assertEqual(rc, 1)
            self.assertIn("VALIDATION_FIELD_FORMAT_INVALID", err)

    def test_watch_interrupt_during_import_does_not_leave_an_orphan(self) -> None:
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            base = ["--db", str(Path(td) / "shoin.db")]
            root = Path(td) / "vault"
            root.mkdir()
            (root / "note.md").write_text("A note to import.", encoding="utf-8")
            self._run(base + ["notebook", "new", "vault"], llm)
            with patch.object(Store, "add_chunks", side_effect=KeyboardInterrupt):
                rc, _, err = self._run(base + ["watch", "1", str(root)], llm)
            self.assertEqual((rc, err.strip()), (130, ""))
            with Store(base[1]) as store:
                self.assertEqual(store.sources_for_notebook(1), [])

    def test_add_directory_without_supported_files_fails(self) -> None:
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            empty = Path(td) / "empty"
            empty.mkdir()
            (empty / "img.bmp").write_bytes(b"BM")
            self._run(["--db", db, "notebook", "new", "x"], llm)
            rc, _, err = self._run(["--db", db, "add", "1", str(empty)], llm)
        self.assertEqual(rc, 1)
        self.assertIn("対応形式のファイルがありません", err)

    def test_add_missing_file_returns_error(self) -> None:
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            self._run(["--db", db, "notebook", "new", "x"], llm)
            rc, _, err = self._run(["--db", db, "add", "1", "/no/such/file.txt"], llm)
        self.assertEqual(rc, 1)
        self.assertIn("✗", err)

    def test_source_missing_is_scoped_and_only_explicit_delete_moves_to_trash(self) -> None:
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "docs"
            nested = root / "nested"
            nested.mkdir(parents=True)
            sibling = Path(td) / "docs-other"
            sibling.mkdir()
            present = root / "present.txt"
            missing = nested / "gone.md"
            outside = sibling / "outside.txt"
            for path in (present, missing, outside):
                path.write_text(f"Text unique to {path.name}.", encoding="utf-8")
            db = str(Path(td) / "shoin.db")
            base = ["--db", db]
            with Store(db) as store:
                nb = store.create_notebook("main")
                other = store.create_notebook("other")
            for argv in (
                ["add", str(nb.id), str(root), str(outside)],
                ["add", str(other.id), str(missing)],
            ):
                rc, _, err = self._run(base + argv, llm)
                self.assertEqual(rc, 0, err)
            with Store(db) as store:
                store.add_source(nb.id, "url", "web", "https://example.invalid/", "web")
                store.add_source(nb.id, "txt", "relative", "old.txt", "old")
                sources = store.sources_for_notebook(nb.id)
                saved = next(src for src in sources if src.origin == str(missing))
                chunks = [c.text for c in store.chunks_for_source(saved.id)]
                self.assertTrue(chunks)
            missing.unlink()
            outside.unlink()

            with patch.dict(os.environ, {"SHOIN_LANG": "en", "HOME": td, "USERPROFILE": td}):
                rc, out, err = self._run(
                    base + ["source", "missing", str(nb.id), "~/docs"], llm
                )
            self.assertEqual((rc, err), (0, ""))
            self.assertIn(f"[{saved.id}] gone.md", out)
            self.assertIn(str(missing), out)
            self.assertIn("shoin source delete <source_id>", out)
            for name in ("present.txt", "outside.txt", "old.txt", "example.invalid"):
                self.assertNotIn(name, out)
            self.assertEqual(sum(line.startswith("[") for line in out.splitlines()), 1)
            with Store(db) as store:
                self.assertEqual(store.sources_for_notebook(nb.id), sources)
                self.assertEqual(store.trash_list(), [])

            rc, _, err = self._run(base + ["source", "delete", str(saved.id)], llm)
            self.assertEqual(rc, 0, err)
            with Store(db) as store:
                trash = store.trash_list()
                self.assertEqual(len(trash), 1)
                self.assertEqual(trash[0]["kind"], "source")
                self.assertEqual(len(store.sources_for_notebook(nb.id)), len(sources) - 1)
                self.assertEqual(len(store.sources_for_notebook(other.id)), 1)
            rc, _, err = self._run(base + ["trash", "restore", str(trash[0]["id"])], llm)
            self.assertEqual(rc, 0, err)
            with Store(db) as store:
                restored = next(
                    src for src in store.sources_for_notebook(nb.id)
                    if src.origin == saved.origin
                )
                self.assertEqual([c.text for c in store.chunks_for_source(restored.id)], chunks)

    def test_source_missing_distinguishes_unchecked_paths_from_missing_files(self) -> None:
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "docs"
            root.mkdir()
            blocked = root / "blocked.md"
            missing = root / "missing.md"
            db = str(Path(td) / "shoin.db")
            base = ["--db", db, "source", "missing"]
            with Store(db) as store:
                nb = store.create_notebook("main")
                empty = store.create_notebook("empty")
                store.add_source(nb.id, "md", "blocked", str(blocked), "first")
                saved = store.add_source(nb.id, "md", "missing", str(missing), "second")
            original_stat = Path.stat

            def stat_with_denial(path, *args, **kwargs):
                if path == blocked:
                    raise PermissionError("denied")
                return original_stat(path, *args, **kwargs)

            with patch.dict(os.environ, {"SHOIN_LANG": "ja"}):
                with patch.object(Path, "stat", stat_with_denial):
                    rc, out, err = self._run(base + [str(nb.id), str(root)], llm)
                self.assertEqual(rc, 1)
                self.assertIn(f"[{saved.id}] missing", out)
                self.assertNotIn("blocked", out)
                self.assertIn("確認できません", err)
                self.assertIn(str(blocked), err)
                rc, out, err = self._run(base + [str(empty.id), str(root)], llm)
                self.assertEqual((rc, err), (0, ""))
                self.assertIn("見つからない元ファイルはありません", out)
                rc, out, err = self._run(base + [str(nb.id), str(root / "unmounted")], llm)
                self.assertEqual((rc, out), (1, ""))
                self.assertIn("フォルダ", err)
                rc, out, err = self._run(base + ["9999", str(root)], llm)
                self.assertEqual((rc, out), (1, ""))
                self.assertIn("NOTEBOOK_NOT_FOUND", err)

    def test_studio_error_surfaces_code(self) -> None:
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            self._run(["--db", db, "notebook", "new", "x"], llm)
            rc, _, err = self._run(["--db", db, "studio", "1", "briefing"], llm)
        self.assertEqual(rc, 1)
        self.assertIn("NOTEBOOK_EMPTY", err)

    def test_ask_shows_confirmed_marker(self) -> None:
        """CLI _print_report surfaces grounding confirmation (three-stage verification)."""
        content = "会議メモ。決定事項あり。" * 20
        llm = FakeLLM(reply="決定事項あり[S1]。")
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            doc = Path(td) / "memo.txt"
            doc.write_text(content, encoding="utf-8")
            self._run(["--db", db, "notebook", "new", "n"], llm)
            self._run(["--db", db, "add", "1", str(doc)], llm)
            rc, out, _ = self._run(["--db", db, "ask", "1", "決定事項は？"], llm)
        self.assertEqual(rc, 0)
        self.assertIn("✓根拠確認済み", out)

    def test_cli_i18n_english_output(self) -> None:
        """SHOIN_LANG=en switches CLI messages to English."""
        import os

        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            env_orig = os.environ.get("SHOIN_LANG")
            os.environ["SHOIN_LANG"] = "en"
            try:
                rc, out, _ = self._run(["--db", db, "notebook", "new", "MyNote"], llm)
                self.assertEqual(rc, 0)
                self.assertIn("Created:", out)
                rc2, out2, _ = self._run(["--db", db, "notebook", "rename", "1", "MyNote2"], llm)
                self.assertEqual(rc2, 0)
                self.assertIn("Renamed:", out2)
                rc3, out3, _ = self._run(["--db", db, "messages", "clear", "1"], llm)
                self.assertIn("Chat history cleared", out3)
                rc4, out4, _ = self._run(["--db", db, "notebook", "delete", "1"], llm)
                self.assertIn("Deleted", out4)
            finally:
                if env_orig is None:
                    os.environ.pop("SHOIN_LANG", None)
                else:
                    os.environ["SHOIN_LANG"] = env_orig

    def test_reindex_cli_command(self) -> None:
        """shoin reindex <id> re-embeds chunks and reports count."""
        llm = FakeLLM(embedding_model="nomic-embed-text")
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            doc = Path(td) / "doc.txt"
            doc.write_text("テスト本文。" * 30, encoding="utf-8")
            self._run(["--db", db, "notebook", "new", "n"], llm)
            self._run(["--db", db, "add", "1", str(doc)], llm)
            rc, out, _ = self._run(["--db", db, "reindex", "1"], llm)
        self.assertEqual(rc, 0)
        self.assertIn("✓", out)
        self.assertIn("/", out)  # "n/total" format

    def test_notebook_list_empty_prints_message(self) -> None:
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            rc, out, _ = self._run(["--db", db, "notebook", "list"], llm)
        self.assertEqual(rc, 0)
        self.assertTrue(out.strip())  # not silent when empty

    def test_reindex_no_embed_model_returns_error(self) -> None:
        """shoin reindex exits with rc=1 and stderr message when no embedding
        model is configured."""
        llm = FakeLLM(embedding_model="")  # no embed model
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            doc = Path(td) / "doc.txt"
            doc.write_text("テスト。" * 30, encoding="utf-8")
            self._run(["--db", db, "notebook", "new", "n"], llm)
            self._run(["--db", db, "add", "1", str(doc)], llm)
            rc, _, err = self._run(["--db", db, "reindex", "1"], llm)
        self.assertEqual(rc, 1)
        self.assertTrue(err.strip(), "stderr must explain why reindex was skipped")

    def test_ris_export_escapes_newlines(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            with Store(db) as s:
                nb = s.create_notebook("n")
                s.add_source(nb.id, "txt", "Title\nLine2", "origin\nline2", "h1")
            result = export(Store(db), nb.id, "ris")
        # Each RIS field must be a single line — no raw newline inside a field value
        ti_line = result.split("TI  - ")[1].split("\n")[0]
        ur_line = result.split("UR  - ")[1].split("\n")[0]
        self.assertNotIn("\n", ti_line)
        self.assertNotIn("\n", ur_line)
        # The escaped text should have been joined with a space
        self.assertIn("Title Line2", ti_line)

    def test_ask_shows_invalid_citation_marker(self) -> None:
        """CLI must print the invalid-citation warning when LLM references [S99]."""
        content = "会議テスト文書の詳細な内容。" * 20
        # LLM cites S99 which doesn't exist — should appear in invalid list
        llm = FakeLLM(reply="回答 [S99]。")
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            doc = Path(td) / "doc.txt"
            doc.write_text(content, encoding="utf-8")
            self._run(["--db", db, "notebook", "new", "n"], llm)
            self._run(["--db", db, "add", "1", str(doc)], llm)
            rc, out, _ = self._run(["--db", db, "ask", "1", "会議テスト文書の内容は？"], llm)
        self.assertEqual(rc, 0)
        # S99 is invalid; the warning line must appear in output
        self.assertIn("S99", out)

    def test_ask_shows_misattr_citation_marker(self) -> None:
        """CLI _print_report must print the misattribution marker for misattributed citations."""
        import contextlib as _cl
        import io as _io

        import shoin.cli as _cli

        report = {
            "cited": [1],
            "invalid": [],
            "confirmed": [],
            "misattributed": [1],
            "source_map": {"S1": "ソースA"},
            "coverage": 0.0,
        }
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            _cli._print_report(report)
        output = buf.getvalue()
        self.assertIn("[S1]", output)
        self.assertIn("ソースA", output)
        # The misattribution i18n key "cite.misattr" must appear as a marker
        from shoin.cli import _t
        self.assertIn(_t("cite.misattr"), output)

    def test_print_report_shows_section_breadcrumb(self) -> None:
        """CLI _print_report must surface the cited source's section breadcrumb
        when the report carries source_contexts (v0.2.131) — CLI parity with the
        seal viewer and Markdown export."""
        import contextlib as _cl
        import io as _io

        import shoin.cli as _cli

        report = {
            "cited": [1, 2],
            "invalid": [],
            "confirmed": [1],
            "misattributed": [],
            "source_map": {"S1": "生物ノート", "S2": "物理ノート"},
            "source_contexts": {"S1": "光合成のしくみ > 明反応"},  # S2 has none
            "coverage": 0.0,
        }
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            _cli._print_report(report)
        output = buf.getvalue()
        self.assertIn("(§ 光合成のしくみ > 明反応)", output)
        # S2 has no section → no stray marker on its line.
        s2_line = next(ln for ln in output.splitlines() if "[S2]" in ln)
        self.assertNotIn("§", s2_line)

    def test_unknown_lang_falls_back_to_english(self) -> None:
        """SHOIN_LANG set to an unknown code must fall back to English, not raise KeyError."""
        import os
        llm = FakeLLM()
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "shoin.db")
            env_orig = os.environ.get("SHOIN_LANG")
            os.environ["SHOIN_LANG"] = "zz"  # unknown language code
            try:
                rc, out, _ = self._run(["--db", db, "notebook", "new", "TestNB"], llm)
            finally:
                if env_orig is None:
                    os.environ.pop("SHOIN_LANG", None)
                else:
                    os.environ["SHOIN_LANG"] = env_orig
        self.assertEqual(rc, 0)
        # English fallback: "Created:" message should appear
        self.assertIn("Created:", out)

    def test_cli_t_fallback_is_english_not_japanese(self) -> None:
        """_t must fall back to English (not Japanese) when a key is absent
        from the active lang dict.

        The old implementation used _STRINGS['ja'][key] as fallback, which would silently
        return Japanese text to English users if a key were ever added to 'ja' but not 'en'.
        The fix uses _STRINGS['en'][key] so the fallback is always English.
        """
        import os
        from unittest.mock import patch

        import shoin.cli as cli_mod

        # Construct a _STRINGS dict where a key exists only in "ja"
        patched = {
            "en": {"existing_key": "English value"},
            "ja": {"existing_key": "日本語の値", "ja_only_key": "日本語のみ"},
        }
        env_orig = os.environ.get("SHOIN_LANG")
        os.environ["SHOIN_LANG"] = "en"
        try:
            with patch.object(cli_mod, "_STRINGS", patched):
                # key present in "en" → English returned
                self.assertEqual(cli_mod._t("existing_key"), "English value")
                # key absent from "en" → must raise KeyError (not silently return Japanese)
                with self.assertRaises(KeyError):
                    cli_mod._t("ja_only_key")
        finally:
            if env_orig is None:
                os.environ.pop("SHOIN_LANG", None)
            else:
                os.environ["SHOIN_LANG"] = env_orig

    def test_keyboard_interrupt_returns_130(self) -> None:
        """KeyboardInterrupt during a command must exit with code 130, not crash."""
        from shoin.cli import main

        with patch("shoin.store.Store.__enter__", side_effect=KeyboardInterrupt):
            rc = main(["--db", ":memory:", "notebook", "list"])
        self.assertEqual(rc, 130)

    def test_overflow_notebook_id_returns_1_not_crash(self) -> None:
        """A notebook ID too large for SQLite int64 must print an error and return 1."""
        import io

        from shoin.cli import main

        huge_id = str(2**64)  # well beyond int64 range
        err = io.StringIO()
        with patch("sys.stderr", err):
            rc = main(["--db", ":memory:", "ask", huge_id, "question?"])
        self.assertEqual(rc, 1)
        self.assertIn("VALIDATION_INTEGER_OVERFLOW", err.getvalue())

    def test_overlong_question_cli_returns_1(self) -> None:
        """A question longer than MAX_QUESTION_LEN must be rejected by the CLI."""
        import io

        from shoin.cli import main

        err = io.StringIO()
        with patch("sys.stderr", err):
            rc = main(["--db", ":memory:", "ask", "1", "あ" * 2001])
        self.assertEqual(rc, 1)
        self.assertIn("VALIDATION_FIELD_FORMAT_INVALID", err.getvalue())


class EvalTest(unittest.TestCase):
    """Retrieval evaluation (v0.2.141): lets a user measure whether a setting
    actually helps THEIR corpus instead of trusting published effect sizes."""

    def _seeded(self):
        from shoin.pipeline import index_source
        from shoin.store import Store

        d = tempfile.mkdtemp()
        s = Store(str(Path(d) / "t.db"))
        nb = s.create_notebook("研究")
        for name, body in [
            ("和紙", "和紙は楮の繊維を漉いて作られる伝統的な紙である。産地により特徴が異なる。"),
            (
                "活版印刷",
                "活版印刷は金属活字を組んで版を作る複製技術である。書物の大量生産を可能にした。",
            ),
        ]:
            p = Path(d) / f"{name}.md"
            p.write_text(f"# {name}\n{body}\n", encoding="utf-8")
            index_source(s, nb.id, str(p))
        return s, nb.id

    def test_evaluate_scores_hits_and_misses(self) -> None:
        from shoin.evaluate import EvalCase, evaluate

        s, nb = self._seeded()
        with s:
            cases = [
                EvalCase("和紙はどう作られるか", [1]),      # should hit
                EvalCase("存在しない話題ZZZQQQ", [1]),      # should miss
            ]
            rep = evaluate(s, FakeLLM(), nb, cases)
        self.assertEqual(len(rep.cases), 2)
        self.assertEqual(rep.cases[0].recall, 1.0)
        self.assertGreater(rep.cases[0].reciprocal_rank, 0.0)
        self.assertEqual(rep.cases[1].recall, 0.0)
        self.assertEqual(rep.cases[1].reciprocal_rank, 0.0)
        self.assertAlmostEqual(rep.recall, 0.5)

    def test_evaluate_flags_missing_expected_ids(self) -> None:
        """v0.2.551: an expected source id absent from the notebook (deleted
        and re-added gets a NEW autoincrement id) makes a case silently
        unwinnable — surface it instead of reading it as a retrieval miss."""
        from shoin.evaluate import EvalCase, evaluate

        s, nb = self._seeded()
        with s:
            rep = evaluate(
                s,
                FakeLLM(),
                nb,
                [
                    EvalCase("和紙はどう作られるか", [1, 99]),   # 99 is not a source
                    EvalCase("活版印刷の仕組みは", [2]),          # all ids present
                    EvalCase("和紙は楮から作られるか", [999]),    # fully missing
                ],
            )
        self.assertEqual(rep.cases[0].missing, [99])
        self.assertEqual(rep.cases[1].missing, [])
        self.assertEqual(rep.cases[2].missing, [999])
        # Scoring is unchanged — the missing id still counts against recall;
        # the field only explains WHY the case can never be won.
        self.assertLess(rep.cases[0].recall, 1.0)
        self.assertEqual(rep.cases[2].recall, 0.0)

    def test_eval_missing_ids_roundtrip(self) -> None:
        """The warning survives --save/--diff serialization; a baseline file
        written before the field existed loads with []."""
        from shoin.evaluate import CaseResult, EvalReport, report_from_dict, report_to_dict

        rep = EvalReport(
            [CaseResult("q", [1, 99], [1], 0.5, 1.0, [99])], recall=0.5, mrr=1.0
        )
        back, _ = report_from_dict(report_to_dict(rep, 8))
        self.assertEqual(back.cases[0].missing, [99])
        # Pre-v0.2.551 baseline: no "missing" key at all — must still parse.
        old = {
            "k": 8,
            "recall": 0.5,
            "mrr": 1.0,
            "cases": [{"q": "q", "expected": [1], "retrieved": [1],
                       "recall": 1.0, "rr": 1.0}],
        }
        back2, _ = report_from_dict(old)
        self.assertEqual(back2.cases[0].missing, [])

    def test_eval_cli_warns_on_missing_expected(self) -> None:
        """The CLI surfaces the unwinnable case instead of a bare ✗ line."""
        import contextlib as _cl
        import io as _io
        import json as _json

        from shoin.cli import main

        s, nb = self._seeded()
        db = s.conn.execute("PRAGMA database_list").fetchone()[2]
        s.close()
        d = tempfile.mkdtemp()
        cases = Path(d) / "cases.json"
        cases.write_text(
            _json.dumps([{"q": "和紙はどう作られるか", "sources": [1, 99]}]),
            encoding="utf-8",
        )
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            rc = main(["--db", db, "eval", str(nb), str(cases)], llm=FakeLLM())
        self.assertEqual(rc, 0)
        self.assertIn("[99]", buf.getvalue())
        self.assertIn("ノートブックに存在しない", buf.getvalue())

    def test_parse_cases_rejects_malformed_input(self) -> None:
        """A silently-skipped bad case would inflate the score, so parsing
        refuses rather than degrades."""
        from shoin.evaluate import parse_cases

        for bad in (
            {"not": "a list"},
            [{"q": "", "sources": [1]}],
            [{"q": "ok", "sources": []}],
            [{"q": "ok", "sources": ["1"]}],
            [{"q": "ok"}],
            [],
        ):
            with self.assertRaises(ValueError):
                parse_cases(bad)

    def test_parse_cases_accepts_valid_input(self) -> None:
        from shoin.evaluate import parse_cases

        cases = parse_cases([{"q": " 質問 ", "sources": [1, 2]}])
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0].question, "質問")
        self.assertEqual(cases[0].expected_source_ids, [1, 2])

    def test_eval_cli_reports_metrics(self) -> None:
        import contextlib as _cl
        import io as _io
        import json as _json

        from shoin.cli import main

        s, nb = self._seeded()
        db = s.conn.execute("PRAGMA database_list").fetchone()[2]
        s.close()
        d = tempfile.mkdtemp()
        cases = Path(d) / "cases.json"
        cases.write_text(
            _json.dumps([{"q": "和紙はどう作られるか", "sources": [1]}]), encoding="utf-8"
        )
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            rc = main(["--db", db, "eval", str(nb), str(cases)], llm=FakeLLM())
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("recall", out)
        self.assertIn("MRR", out)

    def test_eval_report_roundtrip_and_diff(self) -> None:
        """--save must serialize a run faithfully; --diff must pair cases by
        question (not position) and report only the cases that moved."""
        from shoin.evaluate import (
            CaseResult,
            EvalReport,
            diff_reports,
            report_from_dict,
            report_to_dict,
        )

        s, nb = self._seeded()
        with s:
            from shoin.evaluate import EvalCase, evaluate

            rep = evaluate(s, FakeLLM(), nb, [EvalCase("和紙はどう作られるか", [1])])
        blob = report_to_dict(rep, 8)
        self.assertEqual(blob["k"], 8)
        back, back_k = report_from_dict(blob)
        self.assertEqual(back_k, 8)
        self.assertAlmostEqual(back.recall, rep.recall)
        self.assertAlmostEqual(back.mrr, rep.mrr)
        self.assertEqual([c.question for c in back.cases], [c.question for c in rep.cases])

        before = EvalReport(
            [
                CaseResult("hit", [1], [1, 2], 1.0, 1.0),
                CaseResult("miss", [1], [2], 0.0, 0.0),
                CaseResult("same", [1], [1], 1.0, 0.5),
                CaseResult("gone", [1], [1], 1.0, 1.0),
            ],
            recall=0.75,
            mrr=0.625,
        )
        after = EvalReport(
            [
                # Same cases, reordered — question matching must still pair them.
                CaseResult("same", [1], [1], 1.0, 0.5),
                CaseResult("miss", [1], [1, 2], 1.0, 1.0),
                CaseResult("hit", [1], [1, 2], 1.0, 0.5),
                CaseResult("fresh", [1], [1], 1.0, 1.0),
            ],
            recall=1.0,
            mrr=0.75,
        )
        d = diff_reports(before, after)
        # v0.2.252: aggregate deltas compare the SHARED cases ({hit, miss, same})
        # only — the raw means (1.0 - 0.75) would fold the dropped perfect
        # "gone" and the new perfect "fresh" into the score change.
        self.assertAlmostEqual(d.d_recall, 1.0 - (2.0 / 3))  # shared: 2/3 → 3/3
        self.assertAlmostEqual(d.d_mrr, (2.0 / 3) - 0.5)     # shared: 1.5/3 → 2/3
        self.assertEqual(d.matched_questions, 3)
        # CLI comparison rows print these matched-population means, not the
        # report means — otherwise the row would contradict its own delta.
        self.assertAlmostEqual(d.recall_before, 2.0 / 3)
        self.assertAlmostEqual(d.recall_after, 1.0)
        self.assertAlmostEqual(d.mrr_before, 0.5)
        self.assertAlmostEqual(d.mrr_after, 2.0 / 3)
        moved = {cd.question for cd in d.case_deltas}
        self.assertEqual(moved, {"hit", "miss"})  # "same" unchanged → absent
        self.assertEqual(d.new_questions, ["fresh"])
        self.assertEqual(d.dropped_questions, ["gone"])

        for bad in (None, "x", {"no": "cases"}, {"cases": [{"q": "x"}]}):
            with self.assertRaises(ValueError):
                report_from_dict(bad)

    def test_eval_cli_save_and_diff(self) -> None:
        """End-to-end: --save writes a baseline, --diff prints the delta."""
        import contextlib as _cl
        import io as _io
        import json as _json

        from shoin.cli import main

        s, nb = self._seeded()
        db = s.conn.execute("PRAGMA database_list").fetchone()[2]
        s.close()
        d = tempfile.mkdtemp()
        cases = Path(d) / "cases.json"
        cases.write_text(
            _json.dumps([{"q": "和紙はどう作られるか", "sources": [1]}]), encoding="utf-8"
        )
        base = Path(d) / "baseline.json"
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            rc = main(
                ["--db", db, "eval", str(nb), str(cases), "--save", str(base)],
                llm=FakeLLM(),
            )
        self.assertEqual(rc, 0)
        self.assertTrue(base.exists())
        self.assertEqual(_json.loads(base.read_text())["k"], 8)
        with _cl.redirect_stdout(buf):
            rc = main(
                ["--db", db, "eval", str(nb), str(cases), "--diff", str(base)],
                llm=FakeLLM(),
            )
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertTrue("Baseline comparison" in out or "ベースライン比較" in out)

    def test_eval_cli_failing_case_and_diff_tail(self) -> None:
        """v0.2.275: a case whose expected source is absent must print the
        expected-vs-got detail line, and --diff against a k-mismatched,
        question-shifted baseline must print the warn + deltas + matched/new/
        dropped tail."""
        import contextlib as _cl
        import io as _io
        import json as _json

        from shoin.cli import main

        s, nb = self._seeded()
        db = s.conn.execute("PRAGMA database_list").fetchone()[2]
        s.close()
        d = tempfile.mkdtemp()
        cases = Path(d) / "cases.json"
        cases.write_text(
            _json.dumps([
                {"q": "和紙はどう作られるか", "sources": [1]},
                {"q": "存在しない事実について", "sources": [999]},
            ]),
            encoding="utf-8",
        )
        base = Path(d) / "baseline.json"
        base.write_text(
            _json.dumps({
                "k": 4,  # differs from the default 8 → k-mismatch warning
                "recall": 0.5, "mrr": 0.5,
                "cases": [
                    {"q": "和紙はどう作られるか", "expected": [1],
                     "retrieved": [], "recall": 0.0, "rr": 0.0},
                    {"q": "消えた質問", "expected": [1],
                     "retrieved": [1], "recall": 1.0, "rr": 1.0},
                ],
            }),
            encoding="utf-8",
        )
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            rc = main(
                ["--db", db, "eval", str(nb), str(cases), "--diff", str(base)],
                llm=FakeLLM(),
            )
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("存在しない事実について", out)  # NG case + detail
        self.assertTrue("Baseline comparison" in out or "ベースライン比較" in out)

    def test_eval_error_paths(self) -> None:
        """_cmd_eval's uncovered error branches must exit rc 1 with a clean
        [CODE] stderr line — unreadable cases file, non-JSON cases, valid JSON
        of the wrong shape, and the same trio for a --diff baseline."""
        import contextlib as _cl
        import io as _io
        import json as _json

        from shoin.cli import main

        d = tempfile.mkdtemp()
        db = str(Path(d) / "t.db")
        cases = Path(d) / "cases.json"

        def run(argv):
            out, err = _io.StringIO(), _io.StringIO()
            with _cl.redirect_stdout(out), _cl.redirect_stderr(err):
                rc = main(argv, llm=FakeLLM())
            return rc, err.getvalue()

        # Cases file: unreadable -> SYSTEM_IO_ERROR (never a bare traceback).
        rc, err = run(["--db", db, "eval", "1", str(Path(d) / "nope.json")])
        self.assertEqual(rc, 1)
        self.assertIn("SYSTEM_IO_ERROR", err)
        self.assertNotIn("Traceback", err)

        # Cases file: non-JSON -> VALIDATION_FIELD_FORMAT_INVALID.
        cases.write_text("{not json", encoding="utf-8")
        rc, err = run(["--db", db, "eval", "1", str(cases)])
        self.assertEqual(rc, 1)
        self.assertIn("VALIDATION_FIELD_FORMAT_INVALID", err)

        # Cases file: valid JSON, wrong shape -> VALIDATION_FIELD_FORMAT_INVALID.
        cases.write_text("{}", encoding="utf-8")
        rc, err = run(["--db", db, "eval", "1", str(cases)])
        self.assertEqual(rc, 1)
        self.assertIn("VALIDATION_FIELD_FORMAT_INVALID", err)

        # Baseline file errors fire AFTER a successful eval — needs a seeded db.
        s, nb = self._seeded()
        db = s.conn.execute("PRAGMA database_list").fetchone()[2]
        s.close()
        cases.write_text(
            _json.dumps([{"q": "和紙はどう作られるか", "sources": [1]}]),
            encoding="utf-8",
        )
        rc, err = run(
            ["--db", db, "eval", str(nb), str(cases), "--diff", str(Path(d) / "none.json")]
        )
        self.assertEqual(rc, 1)
        self.assertIn("SYSTEM_IO_ERROR", err)

        bad = Path(d) / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        rc, err = run(["--db", db, "eval", str(nb), str(cases), "--diff", str(bad)])
        self.assertEqual(rc, 1)
        self.assertIn("VALIDATION_FIELD_FORMAT_INVALID", err)

        bad.write_text("{}", encoding="utf-8")
        rc, err = run(["--db", db, "eval", str(nb), str(cases), "--diff", str(bad)])
        self.assertEqual(rc, 1)
        self.assertIn("VALIDATION_FIELD_FORMAT_INVALID", err)

    def test_serve_success_returns_zero(self) -> None:
        """`serve` returning normally exits rc 0 — the path opposite the
        port-in-use branch (v0.2.275)."""
        from shoin.cli import main

        with patch("shoin.server.serve") as mock_serve:
            rc = main(["serve", "--port", "0"])
        self.assertEqual(rc, 0)
        mock_serve.assert_called_once()

    def test_pages_failed_printed_on_add_and_refresh(self) -> None:
        """v0.2.275: a partial PDF index must print the pages_failed warning on
        stderr for BOTH `add` and `source refresh` — never a silent ✓."""
        import contextlib as _cl
        import io as _io

        from shoin.cli import main
        from shoin.pipeline import IndexResult
        from shoin.store import Source

        s, nb_id = self._seeded()
        db = s.conn.execute("PRAGMA database_list").fetchone()[2]
        s.close()
        fake = IndexResult(
            Source(id=1, notebook_id=nb_id, kind="pdf", title="broken.pdf",
                   origin="broken.pdf", sha256="x", added_at="now"),
            n_chunks=3, n_embedded=0, pages_failed=2,
        )
        out, err = _io.StringIO(), _io.StringIO()
        with patch("shoin.cli.index_source", return_value=fake), \
                _cl.redirect_stdout(out), _cl.redirect_stderr(err):
            rc = main(["--db", db, "add", str(nb_id), "broken.pdf"], llm=FakeLLM())
        self.assertEqual(rc, 0)
        self.assertIn("2", err.getvalue())

        out, err = _io.StringIO(), _io.StringIO()
        with patch("shoin.cli.refresh_source", return_value=fake), \
                _cl.redirect_stdout(out), _cl.redirect_stderr(err):
            rc = main(["--db", db, "source", "refresh", "1"], llm=FakeLLM())
        self.assertEqual(rc, 0)
        self.assertIn("2", err.getvalue())

    def test_serve_port_in_use_and_keyboard_interrupt(self) -> None:
        """main()'s serve special-case must map OSError to SYSTEM_PORT_IN_USE
        rc 1, and the top-level KeyboardInterrupt handler must exit 130 —
        neither may leak a traceback."""
        import contextlib as _cl
        import io as _io

        from shoin.cli import main

        out, err = _io.StringIO(), _io.StringIO()
        with _cl.redirect_stdout(out), _cl.redirect_stderr(err), \
             patch("shoin.server.serve", side_effect=OSError("address in use")):
            rc = main(["serve", "--port", "1"], llm=FakeLLM())
        self.assertEqual(rc, 1)
        self.assertIn("SYSTEM_PORT_IN_USE", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

        out, err = _io.StringIO(), _io.StringIO()
        with _cl.redirect_stdout(out), _cl.redirect_stderr(err), \
             patch("shoin.cli._cmd_messages", side_effect=KeyboardInterrupt):
            rc = main(
                ["--db", str(Path(tempfile.mkdtemp()) / "t.db"), "messages", "list", "1"],
                llm=FakeLLM(),
            )
        self.assertEqual(rc, 130)
        self.assertNotIn("Traceback", err.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=0)
