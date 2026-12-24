"""Neutral durable-journal mechanics shared by the separate Candidate lifecycles.

This module knows nothing about lifecycle states. It provides one cross-process
writer lock and an append-only, hash-chained journal. The Mission and Patch
Candidate registries keep their own states, transitions and recovery rules.
Nothing here deletes, rewrites or repairs an artifact.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import threading
from typing import Callable, Iterator
from uuid import uuid4

from filesystem import (
    FileIdentity, FilesystemConflict, FilesystemError, SafeDirectory, SafeFile,
    StorageDurability, atomic_write_no_replace, sha256_bytes,
)

SCHEMA_VERSION = 1
MAX_RECORD_BYTES = 8 * 1024 * 1024
ZERO_SHA256 = "0" * 64
LOCK_NAME = "writer.lock"
LOCK_CONTENT = b"LLM-BRIDGE-JOURNAL-LOCK-v1\n"
# The coordination byte is outside the lock file's validated contents; Windows
# permits locking beyond EOF without extending the file.
WINDOWS_LOCK_OFFSET = 0x10000
_RECORD_NAME = re.compile(r"record-(\d{20})\.json\Z")
_KIND = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")
_FIELDS = {
    "schema_version", "journal_type", "journal_id", "generation_id", "sequence",
    "previous_record_sha256", "kind", "timestamp_utc", "directory_identity",
    "writer_lock_identity", "record_identity", "data", "record_sha256",
}


class JournalError(RuntimeError):
    """Base class for journal failures."""


class JournalBusy(JournalError):
    """Another writer holds the journal lock."""


class JournalConflict(JournalError):
    """A create-only journal or sequence already exists."""


class JournalCorrupt(JournalError):
    """Identity, sequence, schema or hash-chain evidence is inconsistent."""


class JournalRecoveryRequired(JournalError):
    """Incomplete or unknown artifacts exist and have been preserved."""


def canonical_json(value: object) -> bytes:
    """Encode finite JSON in one reproducible byte form."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def strict_json(raw: bytes) -> object:
    """Decode canonical JSON, rejecting duplicate keys and any other byte form."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"Duplicate JSON key {key!r}.")
            result[key] = value
        return result
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)
    if canonical_json(value) != raw:
        raise ValueError("JSON evidence is not canonical.")
    return value


def stable_identity(identity: FileIdentity) -> dict[str, str]:
    """Return the identity fields that content changes and remounts do not affect."""
    volume = identity.volume_id
    if identity.platform == "linux":
        volume = ":".join(volume.split(":")[:2])  # The mount ID is not durable.
    return {
        "platform": identity.platform, "volume_id": volume,
        "file_id": identity.file_id, "generation": identity.generation,
        "kind": identity.kind,
    }


def identity_matches(value: object, actual: FileIdentity) -> bool:
    if not isinstance(value, dict):
        return False
    try:
        return FileIdentity.from_dict({
            **value, "size": actual.size, "change_time_ns": actual.change_time_ns,
        }).same_durable_object(actual)
    except (TypeError, FilesystemError):
        return False


def default_state_root() -> Path:
    """Return the private per-user directory for Candidate state."""
    override = os.environ.get("LLM_BRIDGE_STATE_DIR")
    if override:
        root = Path(override)
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            raise JournalError("LOCALAPPDATA is required for Candidate state.")
        root = Path(base) / "LLM-Bridge"
    else:
        base = os.environ.get("XDG_STATE_HOME")
        root = (Path(base) if base and Path(base).is_absolute()
                else Path.home() / ".local/state") / "llm-bridge"
    if not root.is_absolute():
        raise JournalError("The Candidate state directory must be an absolute path.")
    return root


@dataclass(frozen=True)
class CandidateStorage:
    """Durable Bridge-private storage, separate from every repository."""

    root: Path
    durability: StorageDurability = StorageDurability.DURABLE

    @classmethod
    def default(cls) -> "CandidateStorage":
        return cls(default_state_root())

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    def require_separate(self, *others: str | os.PathLike[str]) -> None:
        """Refuse state that overlaps a repository or the Bridge installation."""
        root = self.root.resolve()
        for other in others:
            other = Path(other).resolve()
            if root.is_relative_to(other) or other.is_relative_to(root):
                raise JournalError(f"Candidate state must be separate from {other}.")

    def directory(self, *parts: str) -> SafeDirectory:
        """Open a state directory, creating missing levels without following links."""
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        current = SafeDirectory.open(self.root.resolve())
        try:
            current.require_storage(self.durability)
            for part in parts:
                try:
                    child = current.create_directory_exclusive(part)
                except FilesystemConflict:
                    child = current.open_directory(part)
                current.close()
                current = child
            return current
        except BaseException:
            current.close()
            raise


@contextmanager
def exclusive_file_lock(file: SafeFile) -> Iterator[None]:
    """Hold a nonblocking cross-process lock on an open, writable lock file."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Overlapped(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
                ("hEvent", wintypes.HANDLE),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.LockFileEx.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
            wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(Overlapped)]
        kernel.LockFileEx.restype = wintypes.BOOL
        kernel.UnlockFileEx.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
            wintypes.DWORD, ctypes.POINTER(Overlapped)]
        kernel.UnlockFileEx.restype = wintypes.BOOL
        region = Overlapped()
        region.Offset = WINDOWS_LOCK_OFFSET
        # LOCKFILE_FAIL_IMMEDIATELY | LOCKFILE_EXCLUSIVE_LOCK
        if not kernel.LockFileEx(file._handle, 0x3, 0, 1, 0, ctypes.byref(region)):
            code = ctypes.get_last_error()
            if code in (33, 36):  # lock violation / sharing buffer exceeded
                raise JournalBusy("Another writer holds the lock.")
            raise OSError(code, "LockFileEx failed.")
        try:
            yield
        finally:
            kernel.UnlockFileEx(file._handle, 0, 1, 0, ctypes.byref(region))
    else:
        import fcntl
        try:
            fcntl.flock(file._handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise JournalBusy("Another writer holds the lock.") from error
        try:
            yield
        finally:
            fcntl.flock(file._handle, fcntl.LOCK_UN)


@dataclass(frozen=True)
class JournalRecord:
    sequence: int
    kind: str
    data: dict[str, object]
    timestamp_utc: str
    record_sha256: str


class JournalStore:
    """One append-only journal in one pinned directory."""

    def __init__(self, directory: SafeDirectory, journal_type: str, journal_id: str,
                 generation_id: str, lock_identity: FileIdentity):
        self.directory = directory
        self.journal_type = journal_type
        self.journal_id = journal_id
        self.generation_id = generation_id
        self.lock_identity = lock_identity
        self._local = threading.local()
        self._closed = False

    @classmethod
    def create(cls, parent: SafeDirectory, journal_type: str, journal_id: str,
               kind: str, data: dict[str, object], *,
               durability: StorageDurability = StorageDurability.DURABLE,
               fault_hook: Callable[[str], None] | None = None) -> "JournalStore":
        parent.require_storage(durability)
        try:
            directory = parent.create_directory_exclusive(journal_id)
        except FilesystemConflict as error:
            raise JournalConflict("The journal identifier already exists.") from error
        try:
            with directory.create_file_exclusive(LOCK_NAME) as lock:
                lock.write_all(LOCK_CONTENT)
                lock.flush()
                identity = lock.identity
            directory.flush()
            store = cls(directory, journal_type, journal_id, uuid4().hex, identity)
            with store.exclusive(_initial=True):
                store.append(kind, data, fault_hook=fault_hook)
            return store
        except BaseException:
            directory.close()  # Partial durable artifacts stay for review.
            raise

    @classmethod
    def open(cls, parent: SafeDirectory, journal_type: str, journal_id: str, *,
             durability: StorageDurability = StorageDurability.DURABLE) -> "JournalStore":
        parent.require_storage(durability)
        directory = parent.open_directory(journal_id)
        try:
            names = directory.list_names()
            if LOCK_NAME not in names:
                raise JournalRecoveryRequired("The journal has no writer lock; artifacts are preserved.")
            with directory.open_file(LOCK_NAME) as lock:
                identity = lock.identity
            store = cls(directory, journal_type, journal_id, "", identity)
            with store.exclusive():
                pass
            return store
        except BaseException:
            directory.close()
            raise

    # ------------------------------------------------------------------ locking

    @contextmanager
    def exclusive(self, *, _initial: bool = False) -> Iterator["JournalStore"]:
        """Hold the writer lock and a freshly verified replay; reentrant per thread."""
        if self._closed:
            raise JournalError("The journal is closed.")
        if getattr(self._local, "depth", 0):
            self._local.depth += 1
            try:
                yield self
            finally:
                self._local.depth -= 1
            return
        with self.directory.open_file(LOCK_NAME, read_write=True) as lock:
            if not lock.identity.same_object(self.lock_identity) or lock.read_all(256) != LOCK_CONTENT:
                raise JournalCorrupt("The journal writer lock changed.")
            with exclusive_file_lock(lock):
                self._local.records = [] if _initial else self._replay()
                self._local.depth = 1
                try:
                    yield self
                finally:
                    self._local.depth = 0
                    self._local.records = None

    # ------------------------------------------------------------------ records

    def records(self) -> tuple[JournalRecord, ...]:
        with self.exclusive():
            return tuple(self._local.records)

    def append(self, kind: str, data: dict[str, object], *,
               fault_hook: Callable[[str], None] | None = None) -> JournalRecord:
        """Durably publish the next record and verify it through a new handle."""
        if not isinstance(kind, str) or not _KIND.fullmatch(kind):
            raise JournalError("Journal record kinds must be uppercase identifiers.")
        if not isinstance(data, dict):
            raise JournalError("Journal data must be a JSON object.")
        try:
            decoded = strict_json(canonical_json(data))
            if decoded != data:  # For example, a non-string key that JSON would rewrite.
                raise ValueError("Journal data does not survive JSON encoding unchanged.")
            data = decoded
        except (TypeError, ValueError, UnicodeError) as error:
            raise JournalError("Journal data must be finite JSON.") from error
        with self.exclusive():
            records = self._local.records
            sequence = len(records)
            self._check_names(sequence)
            name = f"record-{sequence:020d}.json"
            previous = records[-1].record_sha256 if records else ZERO_SHA256
            timestamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")

            def build(identity: FileIdentity) -> bytes:
                body = {
                    "schema_version": SCHEMA_VERSION, "journal_type": self.journal_type,
                    "journal_id": self.journal_id, "generation_id": self.generation_id,
                    "sequence": sequence, "previous_record_sha256": previous, "kind": kind,
                    "timestamp_utc": timestamp,
                    "directory_identity": stable_identity(self.directory.identity),
                    "writer_lock_identity": stable_identity(self.lock_identity),
                    "record_identity": stable_identity(identity), "data": data,
                }
                return canonical_json({**body, "record_sha256": sha256_bytes(canonical_json(body))})

            try:
                atomic_write_no_replace(self.directory, name, build, fault_hook=fault_hook)
            except FilesystemConflict as error:
                raise JournalConflict(f"Journal sequence {sequence} already exists.") from error
            except (FilesystemError, OSError) as error:
                raise JournalRecoveryRequired(
                    "Journal publication failed; partial artifacts are preserved.") from error
            record = self._load(name, sequence, previous)
            records.append(record)
            return record

    def _check_names(self, count: int | None = None) -> int:
        names = set(self.directory.list_names())
        if LOCK_NAME not in names:
            raise JournalCorrupt("The journal writer lock is missing.")
        names.discard(LOCK_NAME)
        unknown = sorted(name for name in names if not _RECORD_NAME.fullmatch(name))
        if unknown:
            raise JournalRecoveryRequired(
                "Incomplete or unknown journal artifacts are preserved: " + ", ".join(unknown))
        if names != {f"record-{number:020d}.json" for number in range(len(names))}:
            raise JournalCorrupt("The journal sequence has a gap.")
        if count is not None and len(names) != count:
            raise JournalConflict("The journal changed outside its writer lock.")
        return len(names)

    def _load(self, name: str, sequence: int, previous: str) -> JournalRecord:
        with self.directory.open_file(name) as file:
            raw = file.read_all(MAX_RECORD_BYTES)
            identity = file.identity
        try:
            record = strict_json(raw)
        except (ValueError, UnicodeError) as error:
            raise JournalCorrupt("A journal record is not canonical JSON.") from error
        if not isinstance(record, dict) or set(record) != _FIELDS:
            raise JournalCorrupt("A journal record has missing or unexpected fields.")
        body = {key: value for key, value in record.items() if key != "record_sha256"}
        if sequence == 0 and not self.generation_id:
            generation = record["generation_id"]
            if not isinstance(generation, str) or not re.fullmatch(r"[0-9a-f]{32}", generation):
                raise JournalCorrupt("The journal generation identity is invalid.")
            self.generation_id = generation
        checks = (
            record["schema_version"] == SCHEMA_VERSION,
            record["journal_type"] == self.journal_type,
            record["journal_id"] == self.journal_id,
            record["generation_id"] == self.generation_id,
            type(record["sequence"]) is int and record["sequence"] == sequence,
            record["previous_record_sha256"] == previous,
            isinstance(record["kind"], str) and bool(_KIND.fullmatch(record["kind"])),
            isinstance(record["data"], dict),
            isinstance(record["timestamp_utc"], str),
            record["record_sha256"] == sha256_bytes(canonical_json(body)),
            identity_matches(record["record_identity"], identity),
            identity_matches(record["directory_identity"], self.directory.identity),
            identity_matches(record["writer_lock_identity"], self.lock_identity),
        )
        if not all(checks):
            raise JournalCorrupt(f"Journal record {sequence} failed integrity verification.")
        return JournalRecord(sequence, record["kind"], record["data"],
                             record["timestamp_utc"], record["record_sha256"])

    def _replay(self) -> list[JournalRecord]:
        self.directory.assert_identity()
        count = self._check_names()
        if not count:
            raise JournalRecoveryRequired("The journal has no initial record.")
        records: list[JournalRecord] = []
        previous = ZERO_SHA256
        for sequence in range(count):
            record = self._load(f"record-{sequence:020d}.json", sequence, previous)
            records.append(record)
            previous = record.record_sha256
        return records

    def close(self) -> None:
        if not self._closed:
            self.directory.close()
            self._closed = True

    def __enter__(self) -> "JournalStore":
        return self

    def __exit__(self, *_error) -> bool:
        self.close()
        return False
