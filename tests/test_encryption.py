"""CLI coverage for authenticated, memory-only notebook databases."""

from __future__ import annotations

import builtins
import contextlib
import importlib.util
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from shoin import cli, encryption
from shoin.store import Store


class TestOptionalEncryption(unittest.TestCase):
    def test_missing_extra_has_install_instructions(self) -> None:
        original_import = builtins.__import__

        def without_crypto(name, *args, **kwargs):
            if name.startswith("cryptography"):
                raise ImportError(name)
            return original_import(name, *args, **kwargs)

        with (
            tempfile.TemporaryDirectory() as directory,
            patch("builtins.__import__", side_effect=without_crypto),
            patch("shoin.encryption.getpass.getpass") as prompt,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            dest = Path(directory) / "index.shoin"
            self.assertEqual(cli.main(["encrypt", str(dest), "--empty"]), 1)
            self.assertIn("pip install 'shoin[encrypt]'", err.getvalue())
            self.assertFalse(dest.exists())
            prompt.assert_not_called()


@unittest.skipUnless(importlib.util.find_spec("cryptography"), "shoin[encrypt] is not installed")
class TestEncryptedIndex(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "index.shoin"

    def invoke(self, args: list[str], phrase: str = "example passphrase") -> tuple[int, str, str]:
        with (
            patch("shoin.encryption.getpass.getpass", return_value=phrase),
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            rc = cli.main(args)
        return rc, out.getvalue(), err.getvalue()

    def test_migration_includes_wal_and_original_stays_readable(self) -> None:
        plain = self.root / "plain.db"
        with Store(plain) as store:
            nb = store.create_notebook("Migration private title")
            store.add_note(nb.id, "Private note", "Still in the WAL")
            self.assertTrue(plain.with_name("plain.db-wal").exists())
            rc, _, err = self.invoke(["--db", str(plain), "encrypt", str(self.db)])
            self.assertEqual(rc, 0, err)
            self.assertEqual(store.get_notebook(nb.id).name, "Migration private title")
        raw = self.db.read_bytes()
        self.assertNotIn(b"SQLite format 3", raw)
        self.assertNotIn(b"Migration private title", raw)
        self.assertNotIn(b"Still in the WAL", raw)
        rc, out, err = self.invoke(["--db", str(self.db), "note", "list", str(nb.id)])
        self.assertEqual(rc, 0, err)
        self.assertIn("Private note", out)
        with sqlite3.connect(plain) as check:
            self.assertEqual(check.execute("SELECT COUNT(*) FROM notes").fetchone(), (1,))

    def test_updates_backups_wrong_passphrase_and_tampering(self) -> None:
        self.assertEqual(self.invoke(["encrypt", str(self.db), "--empty"])[0], 0)
        db_args = ["--db", str(self.db)]
        before = self.db.read_bytes()
        rc, _, err = self.invoke(db_args + ["notebook", "new", "Unique protected title"])
        self.assertEqual(rc, 0, err)
        on_disk = self.db.read_bytes()
        self.assertNotEqual(on_disk, before)
        self.assertNotIn(b"Unique protected title", on_disk)
        rc, _, err = self.invoke(db_args + ["check"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.db.read_bytes(), on_disk)

        backup = self.root / "backup.shoin"
        rc, _, err = self.invoke(db_args + ["backup", str(backup)])
        self.assertEqual(rc, 0, err)
        self.assertTrue(encryption.is_encrypted(backup))
        self.assertNotEqual(backup.read_bytes(), on_disk)
        rc, out, err = self.invoke(["--db", str(backup), "notebook", "list"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Unique protected title", out)
        rc, _, err = self.invoke(db_args + ["backup", str(backup)])
        self.assertEqual(rc, 1)
        self.assertIn("ENCRYPTION_DESTINATION_EXISTS", err)
        rc, _, err = self.invoke(db_args + ["notebook", "list"], "wrong phrase")
        self.assertEqual(rc, 1)
        self.assertIn("wrong passphrase", err)
        self.assertEqual(self.db.read_bytes(), on_disk)

        self.db.write_bytes(on_disk[:-1] + bytes([on_disk[-1] ^ 1]))
        rc, _, err = self.invoke(db_args + ["notebook", "list"])
        self.assertEqual(rc, 1)
        self.assertIn("ENCRYPTION_UNLOCK_FAILED", err)
        self.assertEqual(
            sorted(p.name for p in self.root.iterdir()), ["backup.shoin", "index.shoin"],
        )

    def test_failed_session_does_not_replace_index(self) -> None:
        self.assertEqual(self.invoke(["encrypt", str(self.db), "--empty"])[0], 0)
        before = self.db.read_bytes()
        with (
            patch("shoin.encryption.getpass.getpass", return_value="example passphrase"),
            self.assertRaises(KeyboardInterrupt),
            encryption.open_encrypted(self.db) as (store, _),
        ):
            store.create_notebook("Interrupted command")
            raise KeyboardInterrupt
        self.assertEqual(self.db.read_bytes(), before)
        lock = self.db.with_name(self.db.name + ".lock")
        self.assertFalse(lock.exists())
        lock.mkdir()
        db_args = ["--db", str(self.db)]
        rc, _, err = self.invoke(db_args + ["check"])
        self.assertEqual(rc, 1)
        self.assertIn("in use or has a stale .lock directory", err)
        rc, _, err = self.invoke(db_args + ["serve"])
        self.assertEqual(rc, 1)
        self.assertIn("ENCRYPTION_CLI_ONLY", err)

    def test_unlock_requires_a_non_echoing_terminal(self) -> None:
        self.assertEqual(self.invoke(["encrypt", str(self.db), "--empty"])[0], 0)
        before = self.db.read_bytes()
        with (
            patch("shoin.encryption.getpass.getpass", side_effect=EOFError),
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(cli.main(["--db", str(self.db), "notebook", "list"]), 1)
        self.assertIn("ENCRYPTION_TERMINAL_REQUIRED", err.getvalue())
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(self.db.with_name(self.db.name + ".lock").exists())
