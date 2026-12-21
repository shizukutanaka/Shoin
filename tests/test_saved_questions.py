import contextlib
import io
import tempfile
import unittest
from pathlib import Path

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
