import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from shoin.cli import main
from shoin.qa import ask
from shoin.search import retrieve
from shoin.store import Store


class LocalLLM:
    model = "test"
    embedding_model = ""

    def __init__(self) -> None:
        self.reply = ""
        self.prompt = ""

    def available(self) -> bool:
        return True

    def chat(self, messages: list[dict[str, str]]) -> str:
        self.prompt = messages[-1]["content"]
        return self.reply


class SourceVersionTest(unittest.TestCase):
    def test_trash_restore_preserves_japanese_revisions_and_saved_citations(self) -> None:
        old = "指定避難先は旧体育館です。"
        new = "指定避難先は中央公民館です。"
        for scope in ("source", "notebook", "merge"):
            with self.subTest(scope=scope), Store(":memory:") as store:
                nb = store.create_notebook("防災").id
                other = store.create_notebook("別の台帳").id
                src = store.add_source(nb, "txt", "避難手順", "避難手順.txt", "hash")
                cid = store.add_chunks(src.id, [old], ["第1章"])[0]
                llm = LocalLLM()
                llm.reply = "指定避難先は旧体育館です [S1]。"
                answer = ask(store, llm, nb, "指定避難先は？")
                self.assertEqual(answer.report["source_revisions"], {"S1": 0})
                store.update_chunk_text(cid, new)
                llm.reply = "指定避難先は中央公民館です [S1]。"
                ask(store, llm, nb, "指定避難先は？")
                if scope == "source":
                    unrelated = store.add_source(
                        other, "txt", "別資料", "別資料.txt", "other",
                    )
                    store.delete_source(src.id)
                    self.assertEqual(store.add_chunks(unrelated.id, ["別の本文"])[0], cid)
                elif scope == "notebook":
                    store.delete_notebook(nb)
                    # Reuse the deleted source ID in a different notebook.
                    self.assertEqual(
                        store.add_source(other, "txt", "別資料", "別資料.txt", "other").id,
                        src.id,
                    )
                else:
                    store.merge_notebooks(other, nb)
                store.trash_restore(store.trash_list()[0]["id"])

                [restored] = store.sources_for_notebook(nb)
                if scope != "source":
                    self.assertNotEqual(restored.id, src.id)
                self.assertEqual(restored.content_rev, 1)
                self.assertEqual(
                    store.source_revision_rows(restored.id, 0, limit=1, offset=0),
                    [(cid, 0, old)],
                )
                self.assertEqual(
                    list(store.source_passage_changes(restored.id, 0)),
                    [("-", "第1章", old), ("+", "第1章", new)],
                )
                self.assertEqual(retrieve(store, nb, "旧体育館", k=1), [])
                self.assertEqual(retrieve(store, nb, "中央公民館", k=1)[0].text, new)
                reports = [
                    json.loads(row["citation_report"]) for row in store.list_messages(nb)
                    if row["role"] == "assistant"
                ]
                self.assertEqual([r["source_revisions"] for r in reports], [{"S1": 0}, {"S1": 1}])
                self.assertEqual([r["source_id_map"] for r in reports], [{"S1": restored.id}] * 2)
                self.assertEqual(reports[0]["source_chunk_ids"], {"S1": [cid]})
                if scope != "source":
                    current_id = reports[1]["source_chunk_ids"]["S1"][0]
                    self.assertEqual(store.get_chunk(current_id).text, new)

    def test_add_and_watch_archive_and_answer_from_current(self) -> None:
        old = "出張規程：日当は三千円です。"
        new = "出張規程：日当は五千円です。"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "規程"
            folder.mkdir()
            path = folder / "出張規程.txt"
            db = str(Path(tmp) / "test.db")
            llm = LocalLLM()
            with Store(db) as store:
                direct = store.create_notebook("手動").id
                watched = store.create_notebook("監視").id

            def cli(*args: str) -> str:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(main(["--db", db, *args], llm=llm), 0)
                return out.getvalue()

            path.write_text(old, encoding="utf-8")
            cli("add", str(direct), str(path))
            cli("watch", str(watched), str(folder), "--once")
            with Store(db) as store:
                before = {nb: store.sources_for_notebook(nb)[0].id for nb in (direct, watched)}
            llm.reply = "日当は三千円です [S1]。"
            cli("ask", str(direct), "出張規程の日当")

            path.write_text(new, encoding="utf-8")
            cli("add", str(direct), str(path))
            cli("add", str(direct), str(path))
            cli("watch", str(watched), str(folder), "--once")
            for nb, sid in before.items():
                with Store(db) as store:
                    self.assertEqual(
                        [(s.id, s.content_rev) for s in store.sources_for_notebook(nb)], [(sid, 1)]
                    )
                    self.assertEqual(store.source_revisions(sid), [0])
                    self.assertEqual(store.text_chunks_for_source(sid), [(0, new)])
                diff = cli("source", "diff", str(sid), "--from-rev", "0")
                self.assertIn(f"- {old}", diff)
                self.assertIn(f"+ {new}", diff)

            llm.reply = "日当は五千円です [S1]。"
            cli("ask", str(direct), "出張規程の日当")
            self.assertIn(new, llm.prompt)
            self.assertNotIn(old, llm.prompt)
            with Store(db) as store:
                reports = [
                    json.loads(row["citation_report"]) for row in store.list_messages(direct)
                    if row["role"] == "assistant"
                ]
                self.assertEqual([r["source_revisions"] for r in reports], [{"S1": 0}, {"S1": 1}])
                self.assertEqual(reports[0]["confirmed"], [1])
                sid = before[direct]
                old_id = reports[0]["source_chunk_ids"]["S1"][0]
                self.assertEqual(
                    store.source_revision_rows(sid, 0, limit=1, offset=0), [(old_id, 0, old)]
                )

    def test_chunk_edit_keeps_original_and_diff_counts_repeated_passages(self) -> None:
        with Store(":memory:") as store:
            nb = store.create_notebook("規程")
            src = store.add_source(nb.id, "txt", "規程", "規程.txt", "hash")
            old = "手順書を確認します。"
            replacement = "責任者に報告します。"
            first, second = store.add_chunks(src.id, [old, old])
            store.update_chunk_text(second, replacement)
            self.assertEqual(
                store.source_revision_rows(src.id, 0, limit=2, offset=0),
                [(first, 0, old), (second, 1, old)],
            )
            self.assertEqual(
                list(store.source_passage_changes(src.id, 0)),
                [("-", "", old), ("+", "", replacement)],
            )
