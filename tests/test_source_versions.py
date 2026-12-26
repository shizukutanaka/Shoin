import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from shoin import chunk
from shoin.cli import main
from shoin.ingest import extract_file
from shoin.pipeline import _NoEmbed, index_source, refresh_all_sources
from shoin.qa import ask, build_context
from shoin.search import retrieve
from shoin.store import Store, StoreError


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
    def test_fts_replacement_matches_full_rebuild_with_and_without_reusable_ids(self) -> None:
        def rebuild(
            store: Store, sid: int, texts: list[str], contexts: list[str] | None,
        ) -> list[int]:
            store.conn.execute("DELETE FROM chunks WHERE source_id=?", (sid,))
            return [
                int(store.conn.execute(
                    "INSERT INTO chunks(source_id, seq, text, context) VALUES (?,?,?,?)",
                    (sid, seq, text, contexts[seq] if contexts is not None else ""),
                ).lastrowid)
                for seq, text in enumerate(texts)
            ]

        def replace(store: Store, move_ids: bool) -> tuple[object, ...]:
            nb = store.create_notebook("Test").id
            other = store.create_notebook("Other").id
            src = store.add_source(nb, "txt", "Manual", "local", "original")
            first = store.add_source(other, "txt", "Before", "local", "before")
            store.add_chunks(first.id, ["unrelatedbefore"])
            ids = store.add_chunks(
                src.id, ["保守点検 stayanchor", "staleanchor", "same body", "removedanchor"],
                ["Manual > 設備 > 夜間", "", "Manual > oldheading", ""],
            )
            for cid in ids:
                store.set_embedding(cid, [1.0, 2.0])
            if move_ids:
                later = store.add_source(other, "txt", "Later", "local", "later")
                store.add_chunks(later.id, ["unrelatedlater"])

            store.conn.executescript(
                "CREATE TEMP TABLE deleted_ids(id INTEGER);"
                "CREATE TEMP TRIGGER replacement_deletes AFTER DELETE ON chunks BEGIN"
                " INSERT INTO deleted_ids VALUES(old.id); END;"
            )
            new_ids = store.replace_chunks_for_source(
                src.id, ["保守点検 stayanchor", "freshanchor", "same body"],
                contexts=["Manual > 設備 > 夜間", "", "Manual > newheading"], sha256="replacement",
            )
            deletes = [row[0] for row in store.conn.execute("SELECT id FROM deleted_ids")]
            self.assertTrue(all(i not in new_ids for i in ids) if move_ids else new_ids == ids[:3])
            self.assertEqual(store.source_revisions(src.id), [0])
            rows = store.source_revision_rows(src.id, 0, limit=20, offset=0)
            self.assertEqual([r[0] for r in rows], ids)
            self.assertIsNone(store.get_chunk(new_ids[0]).embedding)
            store.conn.execute(
                "INSERT INTO chunks_fts(chunks_fts, rank) VALUES('integrity-check', 1)",
            )
            results = {
                query: build_context(store, retrieve(store, nb, query), query=query)
                for query in (
                    "stayanchor", "staleanchor", "freshanchor", "removedanchor",
                    "oldheading", "newheading",
                )
            }
            self.assertEqual(results["stayanchor"].source_chunk_ids, [[new_ids[0]]])
            self.assertEqual(results["stayanchor"].source_contexts, ["設備 > 夜間"])
            for missing in ("staleanchor", "removedanchor", "oldheading"):
                self.assertIsNone(store.conn.execute(
                    "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?", (missing,),
                ).fetchone())
            self.assertEqual(results["newheading"].source_chunk_ids, [[new_ids[2]]])
            return new_ids, deletes, rows, store.chunks_for_source(src.id), results

        for move_ids in (False, True):
            with self.subTest(move_ids=move_ids), Store() as legacy, Store() as updated:
                with patch.object(Store, "_replace_live_chunks", rebuild):
                    old_ids, old_deletes, *old_result = replace(legacy, move_ids)
                ids, deletes, *result = replace(updated, move_ids)
                self.assertEqual((ids, result), (old_ids, old_result))
                self.assertEqual(deletes, old_deletes if move_ids else old_deletes[1:])

    def test_fts_replacement_rolls_back_retained_vectors_deleted_postings_and_history(self) -> None:
        with Store() as store:
            nb = store.create_notebook("Test").id
            src = store.add_source(nb, "txt", "Manual", "local", "original")
            kept, changed, failed = store.add_chunks(
                src.id, ["keepanchor", "changeanchor", "failanchor"],
            )
            store.set_embedding(kept, [1.0, 2.0])
            old = store.chunks_for_source(src.id)
            store.conn.executescript(
                "CREATE TEMP TRIGGER fail_replacement BEFORE INSERT ON chunks"
                " WHEN new.text='breakanchor' BEGIN SELECT RAISE(ABORT, 'injected failure'); END;"
            )
            with self.assertRaises(StoreError) as exc:
                store.replace_chunks_for_source(
                    src.id, ["keepanchor", "newanchor", "breakanchor"], sha256="replacement",
                )
            self.assertEqual(exc.exception.code, "SYSTEM_INTERNAL_ERROR")
            self.assertEqual(store.get_source(src.id), src)
            self.assertEqual(store.source_revisions(src.id), [])
            self.assertEqual(store.chunks_for_source(src.id), old)
            row = store.conn.execute("SELECT embedding_norm FROM chunks WHERE id=?", (kept,))
            self.assertAlmostEqual(row.fetchone()[0], 5**0.5)
            for term, cid in (
                ("keepanchor", kept), ("changeanchor", changed), ("failanchor", failed),
            ):
                [row] = store.conn.execute(
                    "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?", (term,),
                )
                self.assertEqual(row[0], cid)
            self.assertIsNone(store.conn.execute(
                "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'newanchor'",
            ).fetchone())
            store.conn.execute(
                "INSERT INTO chunks_fts(chunks_fts, rank) VALUES('integrity-check', 1)",
            )

    def test_chunking_matches_previous_boundaries_and_citations_after_reextract(self) -> None:
        old_cuts = re.compile(
            r"(?<=[。．！？!?\n；｡।॥။។།༎۔؟።፧፨᠃։׃])|(?<=\.)(?=\s)"
        )

        def old_estimate(text: str) -> int:
            return sum(map(chunk.is_cjk, text)) + sum(
                1 + max(0, (len(word) - 37) // 4)
                for word in re.findall(r"[A-Za-z0-9_]+", text)
            )

        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            "os.environ", {"SHOIN_CHUNK_TOKENS": "128", "SHOIN_CHUNK_OVERLAP": "16"},
        ):
            root = Path(tmp)
            md = root / "manual.md"
            md.write_text(
                "# Response manual\n\n## 夜間\n\n"
                "守衛室は避難集合場所です。!\n"
                + ("設備点検。 Check 3.14 units.\u3000Then report.\n" * 60)
                + "X" * 909
                + "\n\n## 日中\n\n受付窓口は管理課です。\n",
                encoding="utf-8",
            )
            csv = root / "records.csv"
            csv.write_text(
                'item,detail\n0,"非常電源は中央倉庫です。\nUse backup power."\n'
                + "1,設備台帳。:: token_123!!\n" * 80,
                encoding="utf-8",
            )

            def snapshot(store: Store, notebook: int) -> tuple[object, object]:
                rows = [tuple(row) for row in store.conn.execute(
                    "SELECT c.id, c.source_id, c.seq, c.context, c.text FROM chunks c "
                    "JOIN sources s ON s.id=c.source_id WHERE s.notebook_id=? "
                    "ORDER BY c.source_id, c.seq", (notebook,),
                )]
                self.assertGreater(len(rows), 10)
                contexts = []
                for query in ("避難集合場所", "非常電源"):
                    context = build_context(store, retrieve(store, notebook, query), query=query)
                    self.assertTrue(context.source_chunk_ids)
                    contexts.append(context)
                return rows, contexts

            with Store() as previous, Store() as current:
                old_nb = previous.create_notebook("Test").id
                new_nb = current.create_notebook("Test").id
                with (
                    patch.object(chunk, "_sentence_parts", lambda text: iter(old_cuts.split(text))),
                    patch.object(chunk, "estimate_tokens", old_estimate),
                ):
                    for path in (md, csv):
                        index_source(previous, old_nb, str(path))
                    before = snapshot(previous, old_nb)
                with patch.object(chunk.accel, "_ENABLED", False):
                    for path in (md, csv):
                        index_source(current, new_nb, str(path))
                    self.assertEqual(snapshot(current, new_nb), before)
                    for store, nb in ((previous, old_nb), (current, new_nb)):
                        for src in store.sources_for_notebook(nb):
                            store.update_chunk_text(store.chunks_for_source(src.id)[0].id, "Stale")
                    with (
                        patch.object(chunk, "_sentence_parts",
                                     lambda text: iter(old_cuts.split(text))),
                        patch.object(chunk, "estimate_tokens", old_estimate),
                    ):
                        old_result = refresh_all_sources(previous, old_nb, reextract=True)
                        old_snapshot = snapshot(previous, old_nb)
                    self.assertEqual(
                        refresh_all_sources(current, new_nb, reextract=True), old_result,
                    )
                    self.assertEqual([r["status"] for r in old_result], ["refreshed"] * 2)
                    self.assertEqual(snapshot(current, new_nb), old_snapshot)

    def test_relink_all_matches_relative_paths_and_continues_after_failures(self) -> None:
        text = "夜間の受付は守衛室です。"
        edited = "夜間の受付は本館の守衛室です。"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "旧台帳"
            old.mkdir()
            (old / "手順").mkdir()
            db = str(root / "index.db")
            with Store(db) as store:
                nb = store.create_notebook("総務")
                other = store.create_notebook("別台帳")

                def add(notebook: int, relative: str, content: str) -> tuple[int, int]:
                    path = root / relative
                    path.write_text(content, encoding="utf-8")
                    src = store.add_source(
                        notebook, "txt", path.stem, str(path), extract_file(path).sha256,
                    )
                    [cid] = store.add_chunks(src.id, [content])
                    return src.id, cid

                missing, _ = add(nb.id, "旧台帳/見つからない.txt", "予備電源は中央倉庫です。")
                changed, _ = add(nb.id, "旧台帳/変更済み.txt", "入館窓口は正面玄関です。")
                kept, cid = add(nb.id, "旧台帳/手順/受付.txt", text)
                store.update_chunk_text(cid, edited)
                outside, _ = add(nb.id, "別の資料.txt", "作業票は管理課へ提出します。")
                other_id, _ = add(other.id, "旧台帳/別台帳.txt", "別台帳の資料です。")
                url = store.add_source(nb.id, "url", "Web資料", "https://example.org/", "url")

            new = old.rename(root / "新台帳")
            (new / "見つからない.txt").unlink()
            (new / "変更済み.txt").write_text("入館窓口は南口です。", encoding="utf-8")
            args = ["--db", db, "source", "relink-all", str(nb.id), str(old), str(new)]
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                self.assertEqual(main(args, _NoEmbed()), 1)
            lines = output.getvalue().splitlines()
            self.assertTrue(any(
                f"[{kept}]" in line and str(new / "手順/受付.txt") in line for line in lines
            ))
            for sid, code in (
                (missing, "INGEST_FETCH_FAILED"), (changed, "VALIDATION_FIELD_FORMAT_INVALID"),
            ):
                self.assertTrue(any(f"[{sid}]" in line and code in line for line in lines))
            for sid in (other_id, outside, url.id):
                self.assertFalse(any(f"[{sid}]" in line for line in lines))
            with Store(db) as store:
                self.assertEqual(store.get_source(kept).origin, str(new / "手順/受付.txt"))
                self.assertEqual(store.get_source(kept).content_rev, 1)
                self.assertEqual(store.id_seq_text_chunks_for_source(kept), [(cid, 0, edited)])
                self.assertEqual(store.source_revisions(kept), [0])
                for sid, path in (
                    (missing, old / "見つからない.txt"), (changed, old / "変更済み.txt"),
                    (other_id, old / "別台帳.txt"), (outside, root / "別の資料.txt"),
                ):
                    self.assertEqual(store.get_source(sid).origin, str(path))
                self.assertEqual(store.get_source(url.id).origin, url.origin)

    def test_relink_moved_original_keeps_citations_edits_and_history(self) -> None:
        old = "夜間の受付は守衛室です。"
        edited = "夜間の受付は本館の守衛室です。"
        revised = "夜間の受付は北口の防災室です。"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = str(root / "index.db")
            original = root / "受付.txt"
            original.write_text(old, encoding="utf-8")
            with Store(db) as store:
                nb = store.create_notebook("総務")
                src = store.add_source(
                    nb.id, "txt", "受付案内", str(original), extract_file(original).sha256,
                )
                [cid] = store.add_chunks(src.id, [old])
                store.update_chunk_text(cid, edited)
                result = ask(store, _NoEmbed(), nb.id, "守衛室")
                self.assertEqual(result.report["source_chunk_ids"]["S1"], [cid])
                messages = store.list_messages(nb.id)

            moved = original.rename(root / "移動した受付.txt")
            wrong = root / "別の受付.txt"
            wrong.write_text(revised, encoding="utf-8")
            wrong_kind = root / "受付.md"
            wrong_kind.write_text(old, encoding="utf-8")

            def source_command(action: str, *args: str) -> tuple[int, str]:
                output = io.StringIO()
                with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                    status = main(
                        ["--db", db, "source", action, str(src.id), *args], _NoEmbed(),
                    )
                return status, output.getvalue()

            self.assertEqual(source_command("refresh")[0], 1)
            status, output = source_command("relink", str(moved))
            self.assertEqual(status, 0, output)
            self.assertIn(str(moved), output)
            for candidate in (wrong, wrong_kind):
                status, output = source_command("relink", str(candidate))
                self.assertEqual(status, 1)
                self.assertIn("VALIDATION_FIELD_FORMAT_INVALID", output)
            with Store(db) as store:
                current = store.get_source(src.id)
                self.assertEqual(
                    (current.origin, current.title, current.sha256, current.content_rev),
                    (str(moved), src.title, src.sha256, 1),
                )
                self.assertEqual(store.id_seq_text_chunks_for_source(src.id), [(cid, 0, edited)])
                self.assertEqual(
                    store.source_revision_rows(src.id, 0, limit=1, offset=0), [(cid, 0, old)],
                )
                self.assertEqual(store.list_messages(nb.id), messages)
            self.assertEqual(source_command("refresh")[0], 0)
            moved.write_text(revised, encoding="utf-8")
            self.assertEqual(source_command("refresh")[0], 0)
            with Store(db) as store:
                self.assertEqual(store.text_chunks_for_source(src.id), [(0, revised)])
                self.assertEqual(store.get_source(src.id).content_rev, 2)

    def test_relink_rejects_url_sources_without_opening_a_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "index.db")
            with Store(db) as store:
                nb = store.create_notebook("総務")
                src = store.add_source(nb.id, "url", "案内", "https://example.org/", "url")
            with patch("shoin.pipeline.local_file_fingerprint") as read:
                output = io.StringIO()
                with contextlib.redirect_stderr(output):
                    status = main(
                        ["--db", db, "source", "relink", str(src.id), "案内.html"], _NoEmbed(),
                    )
                self.assertEqual(status, 1)
                self.assertIn("VALIDATION_FIELD_FORMAT_INVALID", output.getvalue())
                read.assert_not_called()

    def test_merge_keeps_same_live_text_separate_when_either_source_has_history(self) -> None:
        old = "夜間の避難経路は東階段です。"
        current = "夜間の避難経路は西階段です。"
        for versioned_side in ("target", "incoming"):
            with self.subTest(versioned_side=versioned_side), Store(":memory:") as store:
                target = store.create_notebook("防災台帳").id
                incoming = store.create_notebook("夜間の避難手順").id
                for side, notebook in (("target", target), ("incoming", incoming)):
                    src = store.add_source(notebook, "txt", side, "手順.txt", "same-hash")
                    versioned = side == versioned_side
                    [cid] = store.add_chunks(src.id, [old if versioned else current])
                    if versioned:
                        store.update_chunk_text(cid, current)
                    ask(store, _NoEmbed(), notebook, "夜間の避難経路は？")

                store.merge_notebooks(target, incoming)
                sources = {src.title: src for src in store.sources_for_notebook(target)}
                self.assertEqual(set(sources), {"target", "incoming"})
                reports = [
                    json.loads(row["citation_report"]) for row in store.list_messages(target)
                    if row["role"] == "assistant"
                ]
                for side, report in zip(("target", "incoming"), reports, strict=True):
                    src = sources[side]
                    versioned = side == versioned_side
                    self.assertEqual(store.source_revisions(src.id), [0] if versioned else [])
                    self.assertEqual(report["source_id_map"], {"S1": src.id})
                    self.assertEqual(report["source_revisions"], {"S1": int(versioned)})
                    [cid] = report["source_chunk_ids"]["S1"]
                    self.assertEqual(
                        store.id_seq_text_chunks_for_source(src.id), [(cid, 0, current)],
                    )

    def test_tree_import_rejects_invalid_revision_rows(self) -> None:
        with Store(":memory:") as store:
            nb = store.create_notebook("防災").id
            source = store.add_source(nb, "txt", "避難手順", "手順.txt", "hash")
            [cid] = store.add_chunks(source.id, ["指定避難先は旧体育館です。"])
            store.update_chunk_text(cid, "指定避難先は中央公民館です。")
            doc = store.export_notebook(nb)
            [row] = doc["source_history"]
            invalid = (
                None, [row, row], [{**row, "source_id": source.id + 1}],
                [{**row, "rev": 1}], [{**row, "rev": True}],
                [{**row, "seq": 2**63}], [{**row, "text": ["invalid"]}],
            )
            for rows in invalid:
                with self.subTest(rows=rows), self.assertRaises(StoreError) as exc:
                    store.import_notebook({**doc, "source_history": rows})
                self.assertEqual(exc.exception.code, "NOTEBOOK_IMPORT_INVALID")
            self.assertEqual([n.id for n in store.list_notebooks()], [nb])

    def test_tree_import_does_not_conflate_different_histories_with_same_live_text(self) -> None:
        with Store(":memory:") as store:
            nb = store.create_notebook("防災").id
            current = "指定避難先は中央公民館です。"
            old = ["指定避難先は旧体育館です。", "指定避難先は学校です。"]
            for i, text in enumerate(old):
                source = store.add_source(nb, "txt", f"避難手順{i}", f"{i}.txt", f"hash{i}")
                [cid] = store.add_chunks(source.id, [text])
                store.update_chunk_text(cid, current)
            doc = store.export_notebook(nb)
            doc["sources"][1]["sha256"] = doc["sources"][0]["sha256"]
            copied = store.import_notebook(doc)
            copies = store.sources_for_notebook(copied.id)
            self.assertEqual(len(copies), 2)
            for source, text in zip(copies, old, strict=True):
                [(cid, _, archived)] = store.source_revision_rows(
                    source.id, 0, limit=1, offset=0,
                )
                self.assertEqual(archived, text)
                self.assertEqual(store.text_chunks_for_source(source.id), [(0, current)])

    def test_reextract_same_bytes_repairs_japanese_index_and_keeps_history(self) -> None:
        evidence = "設備異常時の連絡先は夜間受付の内線３１７です。"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "設備点検引継ぎ.txt"
            data = evidence.encode("iso2022_jp")
            path.write_bytes(data)
            stale = data.decode("utf-8")
            db = str(Path(tmp) / "index.db")
            with Store(db) as store:
                nb = store.create_notebook("点検記録")
                digest = extract_file(path).sha256
                src = store.add_source(nb.id, "txt", "引継ぎ資料", str(path), digest)
                [old_id] = store.add_chunks(src.id, [stale])

            backend = _NoEmbed()

            def refresh(*flags: str) -> None:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(
                        main(["--db", db, "source", "refresh", str(src.id), *flags], backend), 0
                    )

            refresh()
            with Store(db) as store:
                self.assertEqual(store.text_chunks_for_source(src.id), [(0, stale)])
                self.assertEqual(store.get_source(src.id).content_rev, 0)
            refresh("--reextract")
            with Store(db) as store:
                [current] = store.sources_for_notebook(nb.id)
                self.assertEqual((current.id, current.title, current.sha256, current.content_rev),
                                 (src.id, src.title, src.sha256, 1))
                self.assertEqual(
                    store.source_revision_rows(src.id, 0, limit=1, offset=0), [(old_id, 0, stale)]
                )
                answer = ask(store, backend, nb.id, "設備異常時の連絡先", k=1, persist=False)
                self.assertIn("[S1]", answer.text)
                self.assertIn(evidence, answer.text)
                self.assertNotIn("\x1b", answer.text)
            refresh("--reextract")
            with Store(db) as store:
                self.assertEqual(store.get_source(src.id).content_rev, 1)

    def test_batch_reextract_repairs_local_sources_without_fetching_urls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = str(root / "index.db")
            stale = "旧索引の本文"
            with Store(db) as store:
                nb = store.create_notebook("設備台帳").id
                local_ids = {}
                for name, text in (
                    ("受付.txt", "夜間の受付は守衛室です。"),
                    ("保管.txt", "非常用電源は中央倉庫にあります。"),
                ):
                    path = root / name
                    path.write_text(text, encoding="utf-8")
                    source = store.add_source(nb, "txt", name, str(path), extract_file(path).sha256)
                    [chunk_id] = store.add_chunks(source.id, [stale])
                    local_ids[source.id] = (name, text, chunk_id)
                remote = store.add_source(nb, "url", "Web資料", "https://example.org/", "url")
                missing = store.add_source(
                    nb, "txt", "移動済み", str(root / "missing.txt"), "missing",
                )
                store.add_chunks(remote.id, ["保存済みのウェブ資料"])
                store.add_chunks(missing.id, ["保存済みのローカル資料"])

            args = ["--db", db, "source", "refresh-all", str(nb), "--reextract"]
            with patch("shoin.pipeline.extract_url") as fetch:
                for status in ("refreshed", "unchanged"):
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        self.assertEqual(main(args, _NoEmbed()), 0)
                    for source_id, (name, _, _) in local_ids.items():
                        self.assertIn(f"[{source_id}] {name}: {status}", output.getvalue())
                    self.assertIn(f"[{remote.id}] Web資料: skipped", output.getvalue())
                    self.assertIn(f"[{missing.id}] 移動済み: skipped", output.getvalue())
                fetch.assert_not_called()

            with Store(db) as store:
                for source_id, (_, text, chunk_id) in local_ids.items():
                    self.assertEqual(store.get_source(source_id).content_rev, 1)
                    self.assertEqual(store.text_chunks_for_source(source_id), [(0, text)])
                    self.assertEqual(
                        store.source_revision_rows(source_id, 0, limit=1, offset=0),
                        [(chunk_id, 0, stale)],
                    )
                for source in (remote, missing):
                    self.assertEqual(store.get_source(source.id).content_rev, 0)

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
