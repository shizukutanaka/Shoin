"""Authenticated SQLite containers for single-command, in-memory CLI use."""

from __future__ import annotations

import contextlib
import getpass
import hashlib
import os
import sqlite3
import tempfile
import warnings
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Protocol

from .store import Store, StoreError, snapshot_image

_MAGIC = b"SHOIN-ENCRYPTED\x01"
_SALT_BYTES = 16
_NONCE_BYTES = 12
_TAG_BYTES = 16
_MAX_IMAGE_BYTES = 128 * 1024 * 1024


class _Cipher(Protocol):
    def encrypt(self, nonce: bytes, data: bytes, associated_data: bytes) -> bytes: ...
    def decrypt(self, nonce: bytes, data: bytes, associated_data: bytes) -> bytes: ...


def is_encrypted(path: Path) -> bool:
    try:
        if not path.is_file():
            return False
        with path.open(mode="rb") as stream:
            return stream.read(len(_MAGIC)) == _MAGIC
    except FileNotFoundError:
        return False


def _crypto() -> tuple[Callable[[bytes], _Cipher], type[Exception]]:
    try:
        from cryptography.exceptions import (
            InvalidTag,  # type: ignore[import-not-found,unused-ignore]
        )
        from cryptography.hazmat.primitives.ciphers import (
            aead,  # type: ignore[import-not-found,unused-ignore]
        )
    except ImportError as exc:
        raise StoreError(
            "ENCRYPTION_DEPENDENCY_MISSING",
            "install encryption support: pip install 'shoin[encrypt]'",
        ) from exc
    return aead.AESGCM, InvalidTag


def _passphrase(prompt: str) -> str:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass(prompt)
    except (EOFError, getpass.GetPassWarning) as exc:
        raise StoreError("ENCRYPTION_TERMINAL_REQUIRED", "use an interactive terminal") from exc


def _derive(passphrase: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        passphrase.encode("utf-8"), salt=salt, n=2**17, r=8, p=1,
        dklen=32, maxmem=256 * 1024 * 1024,
    )


def _check_size(size: int) -> None:
    if size > _MAX_IMAGE_BYTES:
        raise StoreError("ENCRYPTION_DB_TOO_LARGE", "encrypted indexes are limited to 128 MiB")


class EncryptedIndex:
    def __init__(self, cipher: _Cipher, header: bytes) -> None:
        self._cipher = cipher
        self._header = header

    def save(self, image: bytes, path: Path, *, replace: bool = False) -> None:
        _check_size(len(image))
        nonce = os.urandom(_NONCE_BYTES)
        sealed = self._cipher.encrypt(nonce, image, self._header)
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".shoin-encrypt-") as directory:
            staged = Path(directory) / "index"
            with staged.open(mode="wb") as stream:
                stream.write(self._header)
                stream.write(nonce)
                stream.write(sealed)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(staged, 0o600)
            if replace:
                os.replace(staged, path)
            else:
                try:
                    os.link(staged, path)
                except FileExistsError as exc:
                    raise StoreError(
                        "ENCRYPTION_DESTINATION_EXISTS", "choose a new destination file"
                    ) from exc


def _check_sqlite() -> None:
    if not hasattr(sqlite3.Connection, "deserialize") or not hasattr(
        sqlite3.Connection, "serialize"
    ):
        raise StoreError(
            "ENCRYPTION_SQLITE_UNSUPPORTED", "SQLite must support serialize and deserialize"
        )


def create_encrypted(source: Path | None, dest: Path) -> None:
    factory, _ = _crypto()
    _check_sqlite()
    if os.path.lexists(dest):
        raise StoreError("ENCRYPTION_DESTINATION_EXISTS", "choose a new destination file")
    if source is not None and not source.is_file():
        raise StoreError("ENCRYPTION_SOURCE_MISSING", "provide an existing SQLite database")
    passphrase = _passphrase("New encryption passphrase: ")
    if not passphrase or passphrase != _passphrase("Repeat encryption passphrase: "):
        raise StoreError(
            "ENCRYPTION_PASSPHRASE_MISMATCH", "enter the same non-empty passphrase twice",
        )
    salt = os.urandom(_SALT_BYTES)
    container = EncryptedIndex(factory(_derive(passphrase, salt)), _MAGIC + salt)
    if source is None:
        with Store() as store:
            image = store.conn.serialize()
    else:
        image = snapshot_image(source, _check_size)
    container.save(image, dest)


@contextlib.contextmanager
def open_encrypted(path: Path) -> Iterator[tuple[Store, EncryptedIndex]]:
    factory, invalid_tag = _crypto()
    _check_sqlite()
    path = path.resolve(strict=True)
    lock = path.with_name(path.name + ".lock")
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise StoreError(
            "ENCRYPTION_DB_LOCKED", "encrypted index is in use or has a stale .lock directory"
        ) from exc
    try:
        with path.open(mode="rb") as stream:
            header = stream.read(len(_MAGIC) + _SALT_BYTES)
            nonce = stream.read(_NONCE_BYTES)
            body = stream.read(_MAX_IMAGE_BYTES + _TAG_BYTES + 1)
        _check_size(len(body) - _TAG_BYTES)
        if (
            not header.startswith(_MAGIC)
            or len(header) != len(_MAGIC) + _SALT_BYTES
            or len(nonce) != _NONCE_BYTES
            or len(body) < _TAG_BYTES
        ):
            raise StoreError("ENCRYPTION_INVALID", "invalid or truncated Shoin encrypted index")
        cipher = factory(_derive(_passphrase("Encryption passphrase: "), header[len(_MAGIC):]))
        try:
            image = cipher.decrypt(nonce, body, header)
        except invalid_tag as exc:
            raise StoreError(
                "ENCRYPTION_UNLOCK_FAILED", "wrong passphrase or damaged encrypted index"
            ) from exc
        container = EncryptedIndex(cipher, header)
        with Store(image=image) as store:
            page_size = int(store.conn.execute("PRAGMA page_size").fetchone()[0])
            store.conn.execute(f"PRAGMA max_page_count = {_MAX_IMAGE_BYTES // page_size}")
            yield store, container
            updated = store.conn.serialize()
            if updated != image:
                container.save(updated, path, replace=True)
    finally:
        lock.rmdir()
