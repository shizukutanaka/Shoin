import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from shoin.cli import main
from shoin.llm import LLMError
from shoin.qa import run_saved_question
from shoin.store import Store, StoreError


class LocalLLM:
    embedding_model = ""
    model = "test"

    def __init__(self) -> None:
        self.reply = "日当は三千円です [S1]。"
        self.prompt = ""
        self.offline = False

    def chat(self, messages: list[dict[str, str]]) -> str:
        self.prompt = "\n".join(message["content"] for message in messages)
        if self.offline:
            raise LLMError("SYSTEM_SERVICE_UNAVAILABLE", "local model stopped")
        return self.reply


class SavedQuestionTest(unittest.TestCase):
    def test_duplicate_keeps_saved_questions_and_independent_baselines(self) -> None:
        question = "出張規程の日当はいくらですか？"
        unrun = "出張規程の申請期限はいつですか？"
        old = "出張規程：日当は三千円です。"
        new = "出張規程：日当は五千円です。"
        llm = LocalLLM()
        with Store(":memory:") as store:
            original = store.create_notebook("出張規程").id
            source = store.add_source(original, "txt", "出張規程", "出張規程.txt", "policy")
            store.add_chunks(source.id, [old])
            original_id = store.add_saved_question(original, question)
            store.add_saved_question(original, unrun)
            _, last_run_at, _ = run_saved_question(store, llm, original, original_id)
            self.assertIsNotNone(last_run_at)

            copy = store.duplicate_notebook(original, "改定案").id
            copied_questions = store.list_saved_questions(copy)
            self.assertEqual(
                [(row["question"], row["last_run_at"]) for row in copied_questions],
                [(question, last_run_at), (unrun, None)],
            )
            copy_id = copied_questions[0]["id"]
            self.assertNotEqual(copy_id, original_id)
            _, _, changed = run_saved_question(store, llm, copy, copy_id)
            self.assertEqual(changed, {"text": False, "evidence": False})

            [copied_source] = store.sources_for_notebook(copy)
            [(copied_chunk, _, _)] = store.id_seq_text_chunks_for_source(copied_source.id)
            store.update_chunk_text(copied_chunk, new)
            llm.reply = "日当は五千円です [S1]。"
            answer, _, changed = run_saved_question(store, llm, copy, copy_id)
            self.assertEqual(changed, {"text": True, "evidence": True})
            self.assertEqual(answer.report["source_excerpts"]["S1"], new)

            llm.reply = "日当は三千円です [S1]。"
            answer, _, changed = run_saved_question(store, llm, original, original_id)
            self.assertEqual(changed, {"text": False, "evidence": False})
            self.assertEqual(answer.report["source_excerpts"]["S1"], old)

    def test_merge_preserves_saved_questions_in_destination_and_trash(self) -> None:
        question = "出張規程の日当はいくらですか？"
        shared = "出張規程の日当の金額を確認してください。"
        old = "出張規程：日当は三千円です。"
        new = "出張規程：日当は五千円です。"
        llm = LocalLLM()
        with Store(":memory:") as store:
            target = store.create_notebook("総務台帳").id
            incoming = store.create_notebook("出張規程").id
            source = store.add_source(incoming, "txt", "出張規程", "規程.txt", "policy")
            store.add_chunks(source.id, [old])
            retained_id = store.add_saved_question(target, shared)
            _, retained_run, _ = run_saved_question(store, llm, target, retained_id)
            imported_id = store.add_saved_question(incoming, question)
            _, imported_run, _ = run_saved_question(store, llm, incoming, imported_id)
            shared_id = store.add_saved_question(incoming, shared)
            _, shared_run, _ = run_saved_question(store, llm, incoming, shared_id)
            self.assertIsNotNone(imported_run)
            self.assertIsNotNone(retained_run)
            self.assertIsNotNone(shared_run)

            store.merge_notebooks(target, incoming)
            questions = store.list_saved_questions(target)
            self.assertEqual([row["question"] for row in questions], [shared, question])
            retained, imported = questions
            self.assertEqual(retained, {
                "id": retained_id, "question": shared, "last_run_at": retained_run,
            })
            self.assertNotEqual(imported["id"], imported_id)
            self.assertEqual(imported["last_run_at"], imported_run)
            self.assertEqual(
                run_saved_question(store, llm, target, retained_id)[2],
                {"text": True, "evidence": True},
            )
            [merged] = store.sources_for_notebook(target)
            [(cid, _, _)] = store.id_seq_text_chunks_for_source(merged.id)
            store.update_chunk_text(cid, new)
            answer, _, changed = run_saved_question(store, llm, target, imported["id"])
            self.assertEqual(changed, {"text": False, "evidence": True})
            self.assertEqual(answer.report["source_excerpts"]["S1"], new)

            [archived] = store.trash_list()
            store.trash_restore(archived["id"])
            [restored, restored_shared] = store.list_saved_questions(incoming)
            self.assertEqual(
                [(row["question"], row["last_run_at"]) for row in (restored, restored_shared)],
                [(question, imported_run), (shared, shared_run)],
            )
            self.assertEqual(
                run_saved_question(store, llm, incoming, restored_shared["id"])[2],
                {"text": False, "evidence": False},
            )

    def test_tree_import_rejects_malformed_saved_questions(self) -> None:
        with Store(":memory:") as store:
            nb = store.create_notebook("総務").id
            store.add_saved_question(nb, "日当はいくらですか？")
            doc = store.export_notebook(nb)
            [row] = doc["saved_questions"]
            for malformed in (
                None,
                [row, row],
                [{**row, "question": " "}],
                [{**row, "question": 42}],
                [{**row, "last_run_at": "2026-12-21T00:00:00+00:00"}],
            ):
                with self.subTest(malformed=malformed), self.assertRaises(StoreError) as exc:
                    store.import_notebook({**doc, "saved_questions": malformed})
                self.assertEqual(exc.exception.code, "NOTEBOOK_IMPORT_INVALID")
            self.assertEqual([notebook.id for notebook in store.list_notebooks()], [nb])

    def test_comparison_distinguishes_answer_and_evidence(self) -> None:
        old = "出張規程：日当は三千円です。"
        new = "出張規程：日当は五千円です。"
        llm = LocalLLM()
        with Store(":memory:") as store:
            nb = store.create_notebook("総務").id
            src = store.add_source(nb, "txt", "出張規程", "出張規程.txt", "hash")
            chunk_id = store.add_chunks(src.id, [old])[0]
            store.add_message(nb, "user", "過去の会話の目印")
            store.add_message(nb, "assistant", "古い回答の目印")
            qid = store.add_saved_question(nb, "出張規程の日当はいくらですか？")
            _, timestamp, changed = run_saved_question(store, llm, nb, qid)
            self.assertIsNotNone(timestamp)
            self.assertIsNone(changed)
            self.assertNotIn("過去の会話の目印", llm.prompt)
            self.assertNotIn("古い回答の目印", llm.prompt)

            store.update_chunk_text(chunk_id, new)
            answer, _, changed = run_saved_question(store, llm, nb, qid)
            self.assertEqual(changed, {"text": False, "evidence": True})
            self.assertEqual(answer.report["source_excerpts"]["S1"], new)
            self.assertIn(new, llm.prompt)
            self.assertNotIn(old, llm.prompt)

            llm.reply = "日当は五千円です [S1]。"
            self.assertEqual(
                run_saved_question(store, llm, nb, qid)[2], {"text": True, "evidence": False}
            )
            last = store.list_saved_questions(nb)[0]["last_run_at"]
            llm.offline = True
            answer, timestamp, changed = run_saved_question(store, llm, nb, qid)
            self.assertTrue(answer.degraded)
            self.assertIsNone(timestamp)
            self.assertIsNone(changed)
            self.assertEqual(store.list_saved_questions(nb)[0]["last_run_at"], last)
            llm.offline = False
            self.assertEqual(
                run_saved_question(store, llm, nb, qid)[2], {"text": False, "evidence": False}
            )
            self.assertEqual(len(store.list_messages(nb)), 2)

            store.delete_notebook(nb)
            store.trash_restore(store.trash_list()[0]["id"])
            restored = store.list_saved_questions(nb)
            self.assertEqual(len(restored), 1)
            self.assertEqual(restored[0]["question"], "出張規程の日当はいくらですか？")
            self.assertEqual(
                run_saved_question(store, llm, nb, restored[0]["id"])[2],
                {"text": False, "evidence": False},
            )

    def test_run_all_reports_each_question_and_preserves_baselines_offline(self) -> None:
        llm = LocalLLM()
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"SHOIN_LANG": "ja"}):
            db = str(Path(tmp) / "test.db")
            questions = ("出張規程の日当はいくらですか？", "出張規程を確認してください。")
            with Store(db) as store:
                nb = store.create_notebook("総務").id
                src = store.add_source(nb, "txt", "出張規程", "出張規程.txt", "hash")
                store.add_chunks(src.id, ["出張規程：日当は三千円です。"])
                ids = [store.add_saved_question(nb, question) for question in questions]
                other = store.create_notebook("別の台帳").id
                store.add_saved_question(other, "別の質問")

            def run_all() -> str:
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(
                        main(["--db", db, "saved-questions", "run-all", str(nb)], llm=llm), 0,
                    )
                return output.getvalue()

            initial = run_all()
            headers = [f"[{qid}] {question}" for qid, question in zip(ids, questions, strict=True)]
            self.assertEqual([line for line in initial.splitlines() if line in headers], headers)
            self.assertNotIn("別の質問", initial)
            self.assertEqual(initial.count("初回の回答を比較基準にしました。"), 2)
            with Store(db) as store:
                saved = store.list_saved_questions(nb)
                self.assertTrue(all(row["last_run_at"] for row in saved))
                self.assertIsNone(store.list_saved_questions(other)[0]["last_run_at"])
            llm.offline = True
            offline = run_all()
            self.assertIn("日当は三千円です。", offline)
            self.assertEqual(
                offline.count("回答が不完全なため、比較基準は更新されませんでした。"), 2,
            )
            with Store(db) as store:
                self.assertEqual(store.list_saved_questions(nb), saved)
            llm.offline = False
            self.assertEqual(
                run_all().count("前回と比べて回答本文と引用根拠に変更はありません。"), 2,
            )

    def test_saved_question_cli_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "test.db")
            question = "出張規程の日当はいくらですか？"
            llm = LocalLLM()
            with Store(db) as store:
                nb = store.create_notebook("総務").id
                src = store.add_source(nb, "txt", "出張規程", "出張規程.txt", "hash")
                store.add_chunks(src.id, ["出張規程：日当は三千円です。"])

            def run(*args: str) -> str:
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(main(["--db", db, "saved-questions", *args], llm=llm), 0)
                return output.getvalue()

            qid = run("add", str(nb), question).strip()
            self.assertEqual(run("add", str(nb), question).strip(), qid)
            self.assertIn(f"[{qid}] {question}", run("list", str(nb)))
            self.assertIn("三千円", run("run", str(nb), qid))
            run("delete", str(nb), qid)
            self.assertEqual(run("list", str(nb)), "")
