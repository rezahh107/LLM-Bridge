"""Durable append-only Mission Candidate state registry.

The registry never deletes or rewrites a record. It persists the pre-registration
states separately from the durable REGISTERING boundary and makes cleanup
prohibition monotonic. Any incomplete, conflicting, or unprovable journal is
preserved and reported as recovery-required.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import os
import re
import sys
import threading
import time
from typing import Callable, Iterator
from uuid import uuid4

from git_runtime import native_process_identity
from journal_store import JournalBusy, exclusive_file_lock
from filesystem import (
    FileIdentity,
    FilesystemConflict,
    FilesystemError,
    FilesystemIdentityError,
    FilesystemIntegrityError,
    SafeDirectory,
    StorageDurability,
    atomic_write_no_replace,
    same_filesystem_mount,
    sha256_bytes,
)


SCHEMA_VERSION = 1
MAX_RECORD_BYTES = 1024 * 1024
ZERO_SHA256 = "0" * 64
LOCK_CONTENT = b"LLM-BRIDGE-CANDIDATE-REGISTRY-LOCK-v1\n"
_CANDIDATE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_RECORD_NAME = re.compile(r"record-(\d{20})\.json\Z")
_LEASE_NAME = re.compile(r"lease-(\d{8})-(intent|outcome|reconciliation)\.json\Z")
DEFAULT_LEASE_SECONDS = 300.0
MAX_LEASE_SECONDS = 3600.0


class CandidateRegistryError(RuntimeError):
    """Base class for registry failures."""


class RegistryConflict(CandidateRegistryError):
    """The requested state transition or sequence lost a concurrent race."""


class InvalidTransition(CandidateRegistryError):
    """The requested state edge is not in the approved state machine."""


class RegistryCorrupt(CandidateRegistryError):
    """Journal content, identity, sequence, or hash-chain is inconsistent."""


class RegistryRecoveryRequired(CandidateRegistryError):
    """Incomplete or ambiguous artifacts exist; automatic recovery is prohibited."""


class CandidateRemoved(RegistryRecoveryRequired):
    """The Candidate folder is absent below its unchanged parent, for example after
    ``git worktree remove``. The recorded state stays valid evidence."""

    def __init__(self, message: str, snapshot: "CandidateSnapshot"):
        super().__init__(message)
        self.snapshot = snapshot


class RegistryBusy(CandidateRegistryError):
    """Another registry writer currently holds the cooperative writer lock."""


class LeaseReconciliationRequired(RegistryRecoveryRequired):
    """An earlier Git-mutation lease has no proven effect; inspect Git before retrying."""


class LeaseExpired(CandidateRegistryError):
    """The lease deadline passed. This says nothing about process termination."""


class LeaseStatus(str, Enum):
    """What the lease holder observed; none of these implies another."""

    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    INTERRUPTED = "INTERRUPTED"
    UNRECORDED = "UNRECORDED"  # Only derived: the holder never published an outcome.


class LeaseEffect(str, Enum):
    """Reconciled repository state after an uncertain lease."""

    NO_EFFECT = "NO_EFFECT"
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    AMBIGUOUS = "AMBIGUOUS"


class ProcessCompletion(str, Enum):
    PROVEN_ENDED = "PROVEN_ENDED"
    ACTIVE = "ACTIVE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class LeaseReconciliation:
    """An inspector's read-only finding about the actual repository and processes."""

    effect: LeaseEffect
    processes: ProcessCompletion
    evidence: dict[str, object]


class CandidateState(str, Enum):
    REQUESTED = "REQUESTED"
    CREATING = "CREATING"
    CREATION_FAILED = "CREATION_FAILED"
    REGISTERING = "REGISTERING"
    REGISTERED = "REGISTERED"
    APPLYING = "APPLYING"
    READY_FOR_OWNER_REVIEW = "READY_FOR_OWNER_REVIEW"
    OWNER_OWNED = "OWNER_OWNED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    CLEANUP_PENDING = "CLEANUP_PENDING"


_TRANSITIONS = {
    CandidateState.REQUESTED: {
        CandidateState.CREATING,
    },
    CandidateState.CREATING: {
        CandidateState.REGISTERING, CandidateState.CREATION_FAILED,
    },
    CandidateState.REGISTERING: {
        CandidateState.REGISTERED, CandidateState.REVIEW_REQUIRED,
        CandidateState.CLEANUP_PENDING,
    },
    CandidateState.REGISTERED: {
        CandidateState.APPLYING, CandidateState.REVIEW_REQUIRED,
        CandidateState.CLEANUP_PENDING,
    },
    CandidateState.APPLYING: {
        CandidateState.READY_FOR_OWNER_REVIEW, CandidateState.REVIEW_REQUIRED,
        CandidateState.CLEANUP_PENDING,
    },
    CandidateState.READY_FOR_OWNER_REVIEW: {
        CandidateState.OWNER_OWNED, CandidateState.REVIEW_REQUIRED,
        CandidateState.CLEANUP_PENDING,
    },
    CandidateState.CREATION_FAILED: set(),
    CandidateState.OWNER_OWNED: set(),
    CandidateState.REVIEW_REQUIRED: set(),
    CandidateState.CLEANUP_PENDING: set(),
}


# States that assert a successful Git effect. REVIEW_REQUIRED stays reachable.
_PROVEN_EFFECT_STATES = frozenset({
    CandidateState.REGISTERED, CandidateState.APPLYING, CandidateState.READY_FOR_OWNER_REVIEW,
})


@dataclass(frozen=True)
class CandidateSnapshot:
    candidate_id: str
    generation_id: str
    sequence: int
    state: CandidateState
    cleanup_prohibited: bool
    record_sha256: str
    record_identity: FileIdentity
    data: dict[str, object]
    timestamp_utc: str
    registration_data: dict[str, object] | None = None

    @property
    def git_mutation_permitted(self) -> bool:
        return self.state in {
            CandidateState.REGISTERING,
            CandidateState.REGISTERED,
            CandidateState.APPLYING,
        } and self.cleanup_prohibited


@dataclass(frozen=True)
class LeaseRecord:
    """Durable evidence for one Git-mutation lease."""

    lease_sequence: int
    lease_id: str
    intent: dict[str, object]
    intent_sha256: str
    outcome: dict[str, object] | None
    reconciliation: dict[str, object] | None

    @property
    def status(self) -> LeaseStatus:
        return LeaseStatus(self.outcome["status"]) if self.outcome else LeaseStatus.UNRECORDED

    @property
    def resolved(self) -> bool:
        """Only a proven complete or absent effect lets later work proceed."""
        if self.status is LeaseStatus.COMPLETED:
            return True
        return self.reconciliation is not None and self.reconciliation["effect"] in {
            LeaseEffect.NO_EFFECT.value, LeaseEffect.COMPLETE.value}


class GitMutationLease:
    """The live capability to run bounded Git operations for one Candidate state."""

    def __init__(self, snapshot: CandidateSnapshot, lease_id: str, timeout_seconds: float):
        self.snapshot = snapshot
        self.lease_id = lease_id
        self.timeout_seconds = timeout_seconds
        self.operations: list[dict[str, object]] = []
        self._deadline = time.monotonic() + timeout_seconds
        self._live = True

    candidate_id = property(lambda self: self.snapshot.candidate_id)
    state = property(lambda self: self.snapshot.state)
    sequence = property(lambda self: self.snapshot.sequence)
    data = property(lambda self: self.snapshot.data)
    cleanup_prohibited = property(lambda self: self.snapshot.cleanup_prohibited)
    git_mutation_permitted = property(lambda self: self.snapshot.git_mutation_permitted)

    @property
    def deadline_passed(self) -> bool:
        return time.monotonic() >= self._deadline

    def remaining_seconds(self) -> float:
        if not self._live:
            raise CandidateRegistryError("The Git-mutation lease has ended.")
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise LeaseExpired(
                "The Git-mutation lease deadline passed; no further Git operation may start.")
        # A coarse clock and rounding must not add even a fraction to the bound.
        return min(remaining, self.timeout_seconds)

    def execute(self, runtime, args, *, timeout_seconds: float | None = None, **options):
        """Run one Git operation with a deadline that never exceeds the lease."""
        remaining = self.remaining_seconds()
        bound = remaining if timeout_seconds is None else min(remaining, timeout_seconds)
        try:
            result = runtime.execute(args, timeout_seconds=bound, **options)
        except BaseException as error:
            self._note(args, getattr(error, "record", None), type(error).__name__)
            raise
        self._note(args, result.record, None)
        return result

    def unproven_operations(self) -> list[dict[str, object]]:
        return [item for item in self.operations if item["failure_kind"]]

    def _note(self, args, record, error_type: str | None) -> None:
        self.operations.append({
            "command": args[0] if args else "",
            "operation_id": getattr(record, "operation_id", None),
            "exit_code": getattr(record, "exit_code", None),
            "failure_kind": getattr(record, "failure_kind", None) or error_type,
            "root_process_reaped": getattr(record, "root_process_reaped", None),
            "process_tree_drained": getattr(record, "process_tree_drained", None),
        })


_REGISTERING_FIELDS = {
    "source_repository_identity",
    "source_commit_oid",
    "source_tree_oid",
    "candidate_branch",
    "candidate_path",
    "candidate_path_identity",
    "parent_directory_identity",
    "expected_worktree_identity",
    "git_metadata_snapshot",
    "worktree_registration_snapshot",
    "expected_postconditions",
    "branch_reference_absent",
    "worktree_registration_absent",
    "candidate_path_available",
}


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RegistryCorrupt(f"Duplicate JSON key {key!r}.")
        result[key] = value
    return result


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as error:
        raise CandidateRegistryError("Registry values must be finite canonical JSON.") from error


def _stable_identity(identity: FileIdentity) -> dict[str, str]:
    return {
        "platform": identity.platform,
        "volume_id": identity.volume_id,
        "file_id": identity.file_id,
        "generation": identity.generation,
        "kind": identity.kind,
    }


def _file_identity_matches(value: object, actual: FileIdentity) -> bool:
    try:
        expected = FileIdentity.from_dict({
            **value,
            "size": actual.size,
            "change_time_ns": actual.change_time_ns,
        })
    except (TypeError, FilesystemError, KeyError) as error:
        raise RegistryCorrupt("Malformed identity evidence in journal.") from error
    return expected.same_durable_object(actual)


def _validate_candidate_id(candidate_id: str) -> str:
    if not isinstance(candidate_id, str) or not _CANDIDATE_ID.fullmatch(candidate_id):
        raise CandidateRegistryError("Candidate ID must be a safe single path component.")
    if (candidate_id.lower() != candidate_id or ".." in candidate_id
            or candidate_id.endswith(".") or candidate_id.lower().endswith(".lock")
            or "@{" in candidate_id):
        raise CandidateRegistryError("Candidate ID is not portable as a Git reference and filesystem component.")
    stem = candidate_id.split(".", 1)[0].upper()
    reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    reserved.update(f"COM{i}" for i in range(1, 10))
    reserved.update(f"LPT{i}" for i in range(1, 10))
    if stem in reserved:
        raise CandidateRegistryError("Candidate ID conflicts with a reserved Windows device name.")
    return candidate_id


def _validate_registering_data(
    data: dict[str, object],
    *,
    candidate_id: str | None = None,
    verify_paths: bool = False,
) -> None:
    missing = sorted(_REGISTERING_FIELDS - set(data))
    if missing:
        raise CandidateRegistryError(
            "REGISTERING intent is missing mandatory evidence: " + ", ".join(missing)
        )
    for key in ("branch_reference_absent", "worktree_registration_absent", "candidate_path_available"):
        if data.get(key) is not True:
            raise CandidateRegistryError(f"REGISTERING requires {key}=true.")
    for key in ("source_repository_identity", "git_metadata_snapshot",
                "worktree_registration_snapshot", "expected_postconditions"):
        if not isinstance(data.get(key), dict) or not data[key]:
            raise CandidateRegistryError(f"REGISTERING requires a non-empty {key} object.")
    for key in ("candidate_path_identity", "parent_directory_identity", "expected_worktree_identity"):
        value = data.get(key)
        if not isinstance(value, dict):
            raise CandidateRegistryError(f"REGISTERING requires {key} identity.")
        try:
            identity = FileIdentity.from_dict(value)
        except FilesystemError as error:
            raise CandidateRegistryError(f"Invalid {key}.") from error
        if identity.kind != "directory":
            raise CandidateRegistryError(f"{key} must identify a directory.")
    source_identity = data["source_repository_identity"]
    for field in ("repository_id", "git_common_dir", "object_format"):
        if not isinstance(source_identity.get(field), str) or not source_identity[field]:
            raise CandidateRegistryError(f"REGISTERING requires source repository {field}.")
    if not os.path.isabs(source_identity["git_common_dir"]):
        raise CandidateRegistryError("Source Git common directory must be an absolute path.")

    identities = {
        key: FileIdentity.from_dict(data[key])
        for key in ("candidate_path_identity", "parent_directory_identity", "expected_worktree_identity")
    }
    if not identities["candidate_path_identity"].same_object(identities["expected_worktree_identity"]):
        raise CandidateRegistryError("Candidate path and expected Worktree identities must match.")

    for key in ("source_commit_oid", "source_tree_oid"):
        oid = data.get(key)
        if not isinstance(oid, str) or not _OID.fullmatch(oid):
            raise CandidateRegistryError(f"REGISTERING requires a full lowercase {key}.")
        expected_length = 40 if source_identity["object_format"] == "sha1" else (
            64 if source_identity["object_format"] == "sha256" else None
        )
        if expected_length is None or len(oid) != expected_length:
            raise CandidateRegistryError(f"{key} does not match the declared Git object format.")
    branch = data.get("candidate_branch")
    if (not isinstance(branch, str)
            or not re.fullmatch(r"bridge/mission-candidate/[A-Za-z0-9][A-Za-z0-9._-]{0,63}", branch)):
        raise CandidateRegistryError("Invalid Mission Candidate branch name.")
    if candidate_id is not None and branch != f"bridge/mission-candidate/{candidate_id}":
        raise CandidateRegistryError("Candidate branch must be derived from the exact Candidate ID.")
    path = data.get("candidate_path")
    if not isinstance(path, str) or not path or not os.path.isabs(path):
        raise CandidateRegistryError("REGISTERING requires an absolute candidate_path.")
    if os.path.normpath(path) != path:
        raise CandidateRegistryError("Candidate path must be normalized before REGISTERING.")

    if verify_paths:
        parent_path = os.path.dirname(path)
        try:
            with SafeDirectory.open(parent_path) as parent:
                if not parent.identity.same_object(identities["parent_directory_identity"]):
                    raise CandidateRegistryError("Candidate parent directory identity changed before REGISTERING.")
                with SafeDirectory.open(path) as candidate:
                    if not candidate.identity.same_object(identities["candidate_path_identity"]):
                        raise CandidateRegistryError("Candidate path identity changed before REGISTERING.")
                    if not same_filesystem_mount(candidate.identity, parent.identity):
                        raise CandidateRegistryError("Candidate path and parent must be on the same volume.")
                    if candidate.list_names():
                        raise CandidateRegistryError(
                            "Candidate path must be an empty Bridge-prepared directory before REGISTERING."
                        )
        except (FilesystemIdentityError, FilesystemIntegrityError, OSError) as error:
            raise CandidateRegistryError(
                "Candidate path or parent cannot be verified through no-follow filesystem handles."
            ) from error


def _transition_allowed(previous: CandidateState, target: CandidateState) -> bool:
    return target in _TRANSITIONS[previous]


def _cleanup_required(state: CandidateState) -> bool:
    return state in {
        CandidateState.REGISTERING,
        CandidateState.REGISTERED,
        CandidateState.APPLYING,
        CandidateState.READY_FOR_OWNER_REVIEW,
        CandidateState.OWNER_OWNED,
        CandidateState.REVIEW_REQUIRED,
        CandidateState.CLEANUP_PENDING,
    }


class CandidateRegistry:
    """An append-only registry backed by a pinned directory and a cooperative lock."""

    def __init__(
        self,
        store: SafeDirectory,
        directory: SafeDirectory,
        candidate_id: str,
        generation_id: str,
        store_identity: FileIdentity,
        directory_identity: FileIdentity,
        lock_identity: FileIdentity,
    ):
        self.store = store
        self.directory = directory
        self.candidate_id = candidate_id
        self.generation_id = generation_id
        self.store_identity = store_identity
        self.directory_identity = directory_identity
        self.lock_identity = lock_identity
        self._closed = False
        self._lease_local = threading.local()

    @classmethod
    def create(
        cls,
        store_path: str | os.PathLike[str],
        candidate_id: str,
        *,
        request: dict[str, object] | None = None,
        durability: StorageDurability = StorageDurability.DURABLE,
        fault_hook=None,
    ) -> "CandidateRegistry":
        candidate_id = _validate_candidate_id(candidate_id)
        store = SafeDirectory.open(store_path)
        try:
            store.require_storage(durability)
            directory = store.create_directory_exclusive(candidate_id)
        except FilesystemConflict as error:
            store.close()
            raise RegistryConflict("Candidate ID already has a registry directory.") from error
        except BaseException:
            store.close()
            raise
        generation_id = uuid4().hex
        store_identity = store.identity
        directory_identity = directory.identity
        registry = None
        try:
            # Lock creation is itself create-only. A partially initialized registry
            # is never removed automatically; subsequent open classifies it for review.
            with directory.create_file_exclusive("writer.lock") as lock_file:
                lock_file.write_all(LOCK_CONTENT)
                lock_file.flush()
                lock_identity = lock_file.identity
            directory.flush()
            registry = cls(
                store, directory, candidate_id, generation_id,
                store_identity, directory_identity, lock_identity,
            )
            with registry._writer_guard():
                registry._append_record(
                    sequence=0,
                    previous_sha256=ZERO_SHA256,
                    previous_state=None,
                    target_state=CandidateState.REQUESTED,
                    cleanup_prohibited=False,
                    event="REQUESTED",
                    data=request or {},
                    fault_hook=fault_hook,
                )
                loaded = registry._read_records()
                if len(loaded) != 1 or loaded[0].state is not CandidateState.REQUESTED:
                    raise RegistryCorrupt("Initial REQUESTED record failed durable read-back.")
            return registry
        except BaseException:
            # Release only in-memory handles; never delete partial durable artifacts.
            if registry is not None:
                registry.close()
            else:
                directory.close()
                store.close()
            raise

    @classmethod
    def open(
        cls,
        store_path: str | os.PathLike[str],
        candidate_id: str,
        *,
        durability: StorageDurability = StorageDurability.DURABLE,
    ) -> "CandidateRegistry":
        candidate_id = _validate_candidate_id(candidate_id)
        store = SafeDirectory.open(store_path)
        try:
            store.require_storage(durability)
            directory = store.open_directory(candidate_id)
        except BaseException:
            store.close()
            raise
        registry = None
        try:
            names_before_lock = directory.list_names()
            if "writer.lock" not in names_before_lock:
                if not names_before_lock:
                    raise RegistryBusy(
                        "Candidate registry initialization has not published its writer lock yet; retry open."
                    )
                raise RegistryRecoveryRequired(
                    "Candidate registry writer lock is missing; preserve all artifacts for recovery."
                )
            with directory.open_file("writer.lock", read_write=True) as live_lock:
                if live_lock.read_all(max_bytes=256) != LOCK_CONTENT:
                    raise RegistryCorrupt("Writer lock file content is invalid.")
                live_lock_identity = live_lock.identity

            registry = cls(
                store, directory, candidate_id, "",
                store.identity, directory.identity, live_lock_identity,
            )
            with registry._writer_guard():
                names = directory.list_names()
                if any(name.startswith(".pending-") for name in names):
                    raise RegistryRecoveryRequired(
                        "Incomplete publication artifacts exist; preserve them for manual recovery."
                    )
                first_name = "record-00000000000000000000.json"
                if first_name not in names:
                    if set(names) == {"writer.lock"}:
                        raise RegistryBusy(
                            "Candidate registry initialization has not committed its initial record yet; retry open."
                        )
                    raise RegistryRecoveryRequired(
                        "Registry has no durable initial Candidate state record."
                    )
                with directory.open_file(first_name) as first_file:
                    first_bytes = first_file.read_all(MAX_RECORD_BYTES)
                    first_actual_identity = first_file.identity
                first = _decode_record(first_bytes)
                if not _file_identity_matches(first.get("record_identity"), first_actual_identity):
                    raise RegistryCorrupt(
                        "Initial record File ID/generation does not match its journal evidence."
                    )
                if first.get("candidate_id") != candidate_id:
                    raise RegistryCorrupt("Registry directory and Candidate ID disagree.")
                if not _identity_dict_matches(first.get("store_identity"), registry.store_identity):
                    raise RegistryCorrupt("Bridge store directory identity changed.")
                if not _identity_dict_matches(
                    first.get("registry_directory_identity"), registry.directory_identity
                ):
                    raise RegistryCorrupt("Candidate registry directory identity changed.")
                try:
                    durable_lock_identity = FileIdentity.from_dict({
                        **first["writer_lock_identity"],
                        "size": 0,
                        "change_time_ns": 0,
                    })
                except (TypeError, KeyError, FilesystemError) as error:
                    raise RegistryCorrupt("Initial writer-lock identity evidence is malformed.") from error
                if not durable_lock_identity.same_durable_object(live_lock_identity):
                    raise RegistryCorrupt("Initial writer-lock identity does not match the live lock file.")
                if (first.get("schema_version") != SCHEMA_VERSION
                        or first.get("state") != CandidateState.REQUESTED.value):
                    raise RegistryCorrupt("Registry must begin with a Mission REQUESTED record.")
                generation_id = first.get("generation_id")
                if not isinstance(generation_id, str) or not generation_id:
                    raise RegistryCorrupt("Initial Candidate generation identity is invalid.")
                registry.generation_id = generation_id
                registry.lock_identity = live_lock_identity
                records = registry._read_records()
                registry._verify_live_candidate_path(records[-1])
            return registry
        except BaseException:
            if registry is not None:
                registry.close()
            else:
                directory.close()
                store.close()
            raise

    def _ensure_open(self) -> None:
        if self._closed:
            raise CandidateRegistryError("Registry is closed.")

    @contextmanager
    def _writer_guard(self) -> Iterator[None]:
        self._ensure_open()
        lock = self.directory.open_file("writer.lock", read_write=True)
        try:
            if not lock.identity.same_object(self.lock_identity):
                raise RegistryCorrupt("Writer lock file identity changed.")
            if lock.read_all(max_bytes=256) != LOCK_CONTENT:
                raise RegistryCorrupt("Writer lock file content is invalid.")
            try:
                acquired = exclusive_file_lock(lock)
                acquired.__enter__()
            except JournalBusy as error:
                raise RegistryBusy("Another Candidate registry writer holds the lock.") from error
            try:
                yield
            finally:
                acquired.__exit__(None, None, None)
        finally:
            lock.close()

    def _verify_lock_file(self) -> None:
        with self.directory.open_file("writer.lock") as lock:
            if not lock.identity.same_object(self.lock_identity):
                raise RegistryCorrupt("Writer lock file identity changed.")
            if lock.read_all(max_bytes=256) != LOCK_CONTENT:
                raise RegistryCorrupt("Writer lock file content is invalid.")

    def _append_record(
        self,
        *,
        sequence: int,
        previous_sha256: str,
        previous_state: CandidateState | None,
        target_state: CandidateState,
        cleanup_prohibited: bool,
        event: str,
        data: dict[str, object],
        fault_hook=None,
    ) -> CandidateSnapshot:
        self._ensure_open()
        if not isinstance(data, dict):
            raise CandidateRegistryError("Registry event data must be a JSON object.")
        if not isinstance(event, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", event):
            raise CandidateRegistryError("Registry event names must be uppercase identifiers.")
        # Validate JSON now so no native filesystem artifact is created for invalid data.
        _canonical_json(data)
        timestamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        file_name = f"record-{sequence:020d}.json"

        def build(identity: FileIdentity) -> bytes:
            body = {
                "schema_version": SCHEMA_VERSION,
                "candidate_id": self.candidate_id,
                "generation_id": self.generation_id,
                "sequence": sequence,
                "previous_record_sha256": previous_sha256,
                "previous_state": previous_state.value if previous_state else None,
                "state": target_state.value,
                "cleanup_prohibited": cleanup_prohibited,
                "event": event,
                "timestamp_utc": timestamp,
                "store_identity": _stable_identity(self.store_identity),
                "registry_directory_identity": _stable_identity(self.directory_identity),
                "writer_lock_identity": _stable_identity(self.lock_identity),
                "record_identity": _stable_identity(identity),
                "data": data,
            }
            digest = sha256_bytes(_canonical_json(body))
            return _canonical_json({**body, "record_sha256": digest})

        try:
            identity = atomic_write_no_replace(
                self.directory, file_name, build, fault_hook=fault_hook
            )
        except FilesystemConflict as error:
            raise RegistryConflict(f"Registry sequence {sequence} already exists.") from error
        except (FilesystemError, OSError) as error:
            raise RegistryRecoveryRequired(
                "Registry publication failed; all partial artifacts are preserved."
            ) from error
        # Verify the durable record by reopening it through the pinned directory handle.
        with self.directory.open_file(file_name) as published:
            raw = published.read_all(MAX_RECORD_BYTES)
            if not published.identity.same_object(identity):
                raise RegistryCorrupt("Published journal file identity changed during read-back.")
        record = _decode_record(raw)
        if record.get("record_sha256") != _record_digest(record):
            raise RegistryCorrupt("Published record hash failed read-back verification.")
        snapshot = _snapshot_from_record(record, identity)
        return snapshot

    def _verify_live_candidate_path(self, snapshot: CandidateSnapshot) -> None:
        """Revalidate the recorded parent and Candidate object before recovery or Git mutation.

        This check is read-only and uses no-follow, handle-relative directory opens.
        Any missing, replaced, redirected, or cross-volume object is preserved and
        reported as recovery-required; no path is recreated or cleaned automatically.
        """
        if not snapshot.cleanup_prohibited:
            return
        data = snapshot.registration_data if snapshot.registration_data is not None else snapshot.data
        path = data.get("candidate_path")
        parent_evidence = data.get("parent_directory_identity")
        candidate_evidence = data.get("candidate_path_identity")
        if not isinstance(path, str) or not os.path.isabs(path) or os.path.normpath(path) != path:
            raise RegistryRecoveryRequired("Registered Candidate path evidence is invalid.")
        parent_path, candidate_name = os.path.dirname(path), os.path.basename(path)
        if not parent_path or not candidate_name:
            raise RegistryRecoveryRequired("Registered Candidate path has no verified parent/name boundary.")
        try:
            with SafeDirectory.open(parent_path) as parent:
                if not _identity_dict_matches(parent_evidence, parent.identity):
                    raise RegistryRecoveryRequired(
                        "Candidate parent directory identity changed; preserve the Candidate and review."
                    )
                if candidate_name.casefold() not in {name.casefold() for name in parent.list_names()}:
                    raise CandidateRemoved("The Candidate folder was removed or moved.", snapshot)
                with parent.open_directory(candidate_name) as candidate:
                    if not _identity_dict_matches(candidate_evidence, candidate.identity):
                        raise RegistryRecoveryRequired(
                            "Candidate directory identity changed; preserve all Candidate data."
                        )
                    if not same_filesystem_mount(candidate.identity, parent.identity):
                        raise RegistryRecoveryRequired(
                            "Candidate moved across volumes; automatic recovery is prohibited."
                        )
        except RegistryRecoveryRequired:
            raise
        except (FilesystemError, OSError, ValueError) as error:
            raise RegistryRecoveryRequired(
                "Candidate parent/path cannot be reopened without following redirects; preserve all evidence."
            ) from error

    def _read_records(self) -> list[CandidateSnapshot]:
        self._ensure_open()
        self.store.assert_identity()
        self.directory.assert_identity()
        self._verify_lock_file()
        names = self.directory.list_names()
        pending = [name for name in names if name.startswith(".pending-")]
        if pending:
            raise RegistryRecoveryRequired(
                "Incomplete journal publication exists; no automatic cleanup is permitted."
            )
        if "writer.lock" not in names:
            raise RegistryCorrupt("The durable registry writer lock is missing.")
        record_names = []
        unknown = []
        for name in names:
            if name == "writer.lock":
                continue
            match = _RECORD_NAME.fullmatch(name)
            if _LEASE_NAME.fullmatch(name):
                continue  # Validated separately by _read_leases().
            if match:
                record_names.append((int(match.group(1)), name))
            else:
                unknown.append(name)
        if unknown:
            raise RegistryRecoveryRequired(
                "Unrecognized registry artifacts exist and will not be deleted: "
                + ", ".join(sorted(unknown))
            )
        record_names.sort()
        if not record_names or record_names[0][0] != 0:
            raise RegistryRecoveryRequired("Initial journal record is missing.")
        snapshots: list[CandidateSnapshot] = []
        previous_sha = ZERO_SHA256
        previous_state = None
        durable_registration_data: dict[str, object] | None = None
        for expected_sequence, (sequence, name) in enumerate(record_names):
            if sequence != expected_sequence:
                raise RegistryCorrupt("Journal sequence contains a gap or duplicate.")
            with self.directory.open_file(name) as file:
                before = file.identity
                raw = file.read_all(MAX_RECORD_BYTES)
                after = file.identity
            if not before.same_object(after):
                raise RegistryCorrupt("A journal record changed while being read.")
            record = _decode_record(raw)
            if not _file_identity_matches(record.get("record_identity"), after):
                raise RegistryCorrupt("Journal File ID/generation does not match its record evidence.")
            self._validate_record(
                record, sequence=sequence, previous_sha=previous_sha,
                previous_state=previous_state,
            )
            snapshot = _snapshot_from_record(record, after)
            if snapshot.state is CandidateState.REGISTERING:
                durable_registration_data = dict(record["data"])
            if durable_registration_data is not None:
                snapshot = replace(snapshot, registration_data=dict(durable_registration_data))
            snapshots.append(snapshot)
            previous_sha = snapshot.record_sha256
            previous_state = snapshot.state
        return snapshots

    def _validate_record(
        self,
        record: dict[str, object],
        *,
        sequence: int,
        previous_sha: str,
        previous_state: CandidateState | None,
    ) -> None:
        required = {
            "schema_version", "candidate_id", "generation_id", "sequence",
            "previous_record_sha256", "previous_state", "state",
            "cleanup_prohibited", "event", "timestamp_utc",
            "store_identity", "registry_directory_identity", "writer_lock_identity",
            "record_identity", "data", "record_sha256",
        }
        if set(record) != required:
            raise RegistryCorrupt("Journal record schema keys are missing or unexpected.")
        if record["schema_version"] != SCHEMA_VERSION:
            raise RegistryCorrupt("Unsupported Mission Candidate registry schema version.")
        if record["candidate_id"] != self.candidate_id or record["generation_id"] != self.generation_id:
            raise RegistryCorrupt("Candidate or generation identity changed within the journal.")
        if type(record["sequence"]) is not int or record["sequence"] != sequence:
            raise RegistryCorrupt("Journal sequence number mismatch.")
        if record["previous_record_sha256"] != previous_sha:
            raise RegistryCorrupt("Journal hash-chain link mismatch.")
        expected_previous = previous_state.value if previous_state else None
        if record["previous_state"] != expected_previous:
            raise RegistryCorrupt("Journal previous-state link mismatch.")
        try:
            state = CandidateState(record["state"])
        except (TypeError, ValueError) as error:
            raise RegistryCorrupt("Unknown Mission Candidate state.") from error
        if type(record["cleanup_prohibited"]) is not bool:
            raise RegistryCorrupt("cleanup_prohibited must be a JSON boolean.")
        expected_cleanup = _cleanup_required(state)
        if record["cleanup_prohibited"] != expected_cleanup:
            raise RegistryCorrupt("cleanup_prohibited does not match the durable state boundary.")
        if previous_state is None:
            if state is not CandidateState.REQUESTED or sequence != 0 or previous_sha != ZERO_SHA256:
                raise RegistryCorrupt("The first record must be REQUESTED.")
        elif not _transition_allowed(previous_state, state):
            raise RegistryCorrupt("Journal contains an illegal state transition.")
        if state is CandidateState.CREATION_FAILED:
            data = record["data"]
            if not isinstance(data, dict) or data.get("git_mutation_possible") is not False:
                raise RegistryCorrupt("CREATION_FAILED requires evidence that no Git mutation was possible.")
        if state is CandidateState.REGISTERING:
            if not isinstance(record["data"], dict):
                raise RegistryCorrupt("REGISTERING evidence must be an object.")
            _validate_registering_data(record["data"], candidate_id=self.candidate_id)
        for key, expected_identity in (
            ("store_identity", self.store_identity),
            ("registry_directory_identity", self.directory_identity),
            ("writer_lock_identity", self.lock_identity),
        ):
            if not _identity_dict_matches(record.get(key), expected_identity):
                raise RegistryCorrupt(f"Journal {key} does not match the pinned directory/lock.")
        if not isinstance(record["event"], str) or not record["event"]:
            raise RegistryCorrupt("Journal event is invalid.")
        if state is CandidateState.OWNER_OWNED and record["event"] != "OWNER_OPENED_CANDIDATE":
            raise RegistryCorrupt(
                "Mission OWNER_OWNED journal records require the OWNER_OPENED_CANDIDATE event."
            )
        if not isinstance(record["timestamp_utc"], str) or not record["timestamp_utc"].endswith("+00:00"):
            raise RegistryCorrupt("Journal timestamp is not an explicit UTC timestamp.")
        if not isinstance(record["data"], dict):
            raise RegistryCorrupt("Journal data must be an object.")
        if not isinstance(record["record_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", record["record_sha256"]):
            raise RegistryCorrupt("Journal record digest is malformed.")
        if record["record_sha256"] != _record_digest(record):
            raise RegistryCorrupt("Journal record digest mismatch.")

    def current(self) -> CandidateSnapshot:
        with self._writer_guard():
            records = self._read_records()
            self._verify_live_candidate_path(records[-1])
            return records[-1]

    def history(self) -> tuple[CandidateSnapshot, ...]:
        with self._writer_guard():
            records = self._read_records()
            self._verify_live_candidate_path(records[-1])
            return tuple(records)

    def transition(
        self,
        target_state: CandidateState | str,
        *,
        event: str,
        data: dict[str, object] | None = None,
        expected_sequence: int | None = None,
        expected_state: CandidateState | str | None = None,
        fault_hook=None,
    ) -> CandidateSnapshot:
        self._ensure_open()
        try:
            target = CandidateState(target_state)
        except (ValueError, TypeError) as error:
            raise InvalidTransition("Unknown Mission Candidate target state.") from error
        payload = {} if data is None else data
        if not isinstance(payload, dict):
            raise CandidateRegistryError("Transition data must be a JSON object.")
        guard = nullcontext() if getattr(self._lease_local, "active", False) else self._writer_guard()
        with guard:
            records = self._read_records()
            latest = records[-1]
            self._verify_live_candidate_path(latest)
            if expected_sequence is not None and latest.sequence != expected_sequence:
                raise RegistryConflict("Candidate registry sequence changed before transition.")
            if expected_state is not None:
                try:
                    expected = CandidateState(expected_state)
                except (ValueError, TypeError) as error:
                    raise RegistryConflict("Expected state is not a Mission Candidate state.") from error
                if latest.state is not expected:
                    raise RegistryConflict("Candidate state changed before transition.")
            # Preserve identity and ownership anchors across all later events.
            durable_data = dict(latest.data)
            durable_data.update(payload)
            if not _transition_allowed(latest.state, target):
                raise InvalidTransition(
                    f"Transition {latest.state.value} -> {target.value} is not permitted."
                )
            if target in _PROVEN_EFFECT_STATES:
                lease = getattr(self._lease_local, "lease", None)
                if lease is None:
                    self._require_resolved_leases()
                elif lease.unproven_operations():
                    # A swallowed failure or timeout must not become a success.
                    raise LeaseReconciliationRequired(
                        "A Git operation in this lease has no proven successful effect; "
                        "its actual repository state must be reconciled first.")
            if target is CandidateState.OWNER_OWNED and event != "OWNER_OPENED_CANDIDATE":
                raise InvalidTransition(
                    "Mission OWNER_OWNED must be recorded by the explicit Open Candidate action."
                )
            if (target is CandidateState.CREATION_FAILED
                    and durable_data.get("git_mutation_possible") is not False):
                raise InvalidTransition(
                    "CREATION_FAILED is permitted only when Git mutation was impossible."
                )
            if target is CandidateState.REGISTERING:
                _validate_registering_data(
                    durable_data, candidate_id=self.candidate_id, verify_paths=True
                )
            cleanup = latest.cleanup_prohibited or _cleanup_required(target)
            if latest.cleanup_prohibited and not cleanup:
                raise RegistryCorrupt("cleanup_prohibited cannot be cleared.")
            new_snapshot = self._append_record(
                sequence=latest.sequence + 1,
                previous_sha256=latest.record_sha256,
                previous_state=latest.state,
                target_state=target,
                cleanup_prohibited=cleanup,
                event=event,
                data=durable_data,
                fault_hook=fault_hook,
            )
            # Independently replay the append and re-check the live Candidate identity.
            verified = self._read_records()
            self._verify_live_candidate_path(verified[-1])
            if (verified[-1].sequence != new_snapshot.sequence
                    or verified[-1].record_sha256 != new_snapshot.record_sha256
                    or verified[-1].state is not target):
                raise RegistryRecoveryRequired(
                    "Registry changed during durable transition; preserve all records."
                )
            return verified[-1]

    # ------------------------------------------------------------ Git-mutation leases

    def _publish_lease_evidence(self, lease_sequence: int, kind: str,
                                body: dict[str, object]) -> str:
        name = f"lease-{lease_sequence:08d}-{kind}.json"

        def build(identity: FileIdentity) -> bytes:
            evidence = {
                "schema_version": SCHEMA_VERSION, "kind": kind,
                "candidate_id": self.candidate_id, "generation_id": self.generation_id,
                "lease_sequence": lease_sequence,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                "file_identity": _stable_identity(identity), **body,
            }
            digest = sha256_bytes(_canonical_json(evidence))
            return _canonical_json({**evidence, "record_sha256": digest})

        try:
            atomic_write_no_replace(self.directory, name, build)
        except (FilesystemError, OSError) as error:
            raise RegistryRecoveryRequired(
                "Lease evidence could not be published; all artifacts are preserved.") from error
        with self.directory.open_file(name) as file:
            return _decode_record(file.read_all(MAX_RECORD_BYTES))["record_sha256"]

    def _read_leases(self) -> list[LeaseRecord]:
        found: dict[int, dict[str, dict[str, object]]] = {}
        for name in self.directory.list_names():
            match = _LEASE_NAME.fullmatch(name)
            if not match:
                continue
            number, kind = int(match[1]), match[2]
            with self.directory.open_file(name) as file:
                record = _decode_record(file.read_all(MAX_RECORD_BYTES))
                identity = file.identity
            if (record.get("record_sha256") != _record_digest(record)
                    or record.get("kind") != kind or record.get("lease_sequence") != number
                    or record.get("schema_version") != SCHEMA_VERSION
                    or record.get("candidate_id") != self.candidate_id
                    or record.get("generation_id") != self.generation_id
                    or not _identity_dict_matches(record.get("file_identity"), identity)):
                raise RegistryCorrupt("Lease evidence failed integrity verification.")
            found.setdefault(number, {})[kind] = record
        if sorted(found) != list(range(len(found))):
            raise RegistryCorrupt("The lease sequence has a gap.")
        leases = []
        for number in sorted(found):
            intent = found[number].get("intent")
            if intent is None:
                raise RegistryCorrupt("Lease evidence has no durable intent.")
            outcome, reconciliation = (found[number].get(k) for k in ("outcome", "reconciliation"))
            for evidence in (outcome, reconciliation):
                if evidence is not None and evidence.get("intent_sha256") != intent["record_sha256"]:
                    raise RegistryCorrupt("Lease evidence belongs to another intent.")
            try:
                if outcome is not None:
                    LeaseStatus(outcome["status"])
                if reconciliation is not None:
                    LeaseEffect(reconciliation["effect"])
            except (KeyError, ValueError) as error:
                raise RegistryCorrupt("Lease evidence has an unknown status.") from error
            leases.append(LeaseRecord(number, intent["lease_id"], intent,
                                      intent["record_sha256"], outcome, reconciliation))
        return leases

    def leases(self) -> tuple[LeaseRecord, ...]:
        """Return the durable lease history without changing it."""
        guard = nullcontext() if getattr(self._lease_local, "active", False) else self._writer_guard()
        with guard:
            return tuple(self._read_leases())

    def _require_resolved_leases(self) -> list[LeaseRecord]:
        leases = self._read_leases()
        unresolved = [lease for lease in leases if not lease.resolved]
        if unresolved:
            lease = unresolved[0]
            raise LeaseReconciliationRequired(
                f"Git-mutation lease {lease.lease_id} ended as {lease.status.value}; its actual "
                "repository effect must be reconciled before another lease or a success state.")
        return leases

    @contextmanager
    def assert_git_mutation_allowed(
        self, *, purpose: str = "GIT_MUTATION",
        timeout_seconds: float = DEFAULT_LEASE_SECONDS,
    ) -> Iterator[GitMutationLease]:
        """Hold the cross-process writer lease for the complete sensitive Git effect.

        The entire mutation and its durable result transition belong inside this
        context; a competing transition gets RegistryBusy until it ends. A durable
        intent precedes the effect and a durable outcome follows it. Without a
        COMPLETED outcome, no later lease is issued until reconcile_lease() has
        recorded the actual repository state. A free lock or an unobservable
        previous owner is not evidence about its effect.
        """
        self._ensure_open()
        if getattr(self._lease_local, "active", False):
            raise CandidateRegistryError("Nested Mission Git-mutation leases are not supported.")
        if (type(timeout_seconds) not in (int, float)
                or not 0 < timeout_seconds <= MAX_LEASE_SECONDS):
            raise CandidateRegistryError(
                f"A lease requires an explicit bound of at most {MAX_LEASE_SECONDS:g} seconds.")
        if not isinstance(purpose, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", purpose):
            raise CandidateRegistryError("Lease purposes must be uppercase identifiers.")
        with self._writer_guard():
            records = self._read_records()
            snapshot = records[-1]
            self._verify_live_candidate_path(snapshot)
            if not snapshot.git_mutation_permitted:
                raise InvalidTransition(
                    "Mission Git mutation is forbidden before durable REGISTERING."
                )
            number = len(self._require_resolved_leases())
            lease_id = uuid4().hex
            creation, source = native_process_identity(os.getpid())
            intent_sha = self._publish_lease_evidence(number, "intent", {
                "lease_id": lease_id, "purpose": purpose, "state": snapshot.state.value,
                "state_record_sequence": snapshot.sequence,
                "state_record_sha256": snapshot.record_sha256,
                "timeout_seconds": float(timeout_seconds),
                "owner_process": {"pid": os.getpid(), "platform": sys.platform,
                                  "creation_identity": creation, "identity_source": source},
            })
            lease = GitMutationLease(snapshot, lease_id, timeout_seconds)
            self._lease_local.active = True
            self._lease_local.lease = lease
            error: BaseException | None = None
            try:
                yield lease
            except BaseException as caught:
                error = caught
                raise
            finally:
                self._lease_local.active = False
                self._lease_local.lease = None
                late = lease.deadline_passed
                lease._live = False
                kinds = [item["failure_kind"] for item in lease.unproven_operations()]
                if "timeout" in kinds:
                    status = LeaseStatus.TIMED_OUT
                elif kinds:
                    status = LeaseStatus.FAILED
                elif error is not None:
                    status = LeaseStatus.INTERRUPTED
                else:
                    status = LeaseStatus.COMPLETED
                self._publish_lease_evidence(number, "outcome", {
                    "lease_id": lease_id, "intent_sha256": intent_sha, "status": status.value,
                    "deadline_passed": late, "operations": lease.operations,
                    "error_type": type(error).__name__ if error is not None else None,
                })

    def reconcile_lease(
        self, inspector: Callable[[CandidateSnapshot, LeaseRecord], LeaseReconciliation],
    ) -> LeaseRecord | None:
        """Durably record what an unresolved lease actually did to the repository.

        The inspector must only read. A finding is recorded only when every process
        of the lease is proven to have ended; until then the lease stays unresolved
        and nothing is retried. PARTIAL and AMBIGUOUS findings never resolve it.
        """
        with self._writer_guard():
            snapshot = self._read_records()[-1]
            pending = [lease for lease in self._read_leases() if not lease.resolved]
            if not pending:
                return None
            lease = pending[0]
            if lease.reconciliation is not None:
                return lease
            finding = inspector(snapshot, lease)
            if not isinstance(finding, LeaseReconciliation):
                raise CandidateRegistryError("The lease inspector returned no reconciliation.")
            if finding.processes is not ProcessCompletion.PROVEN_ENDED:
                raise LeaseReconciliationRequired(
                    f"Lease {lease.lease_id} processes are {finding.processes.value}; "
                    "its repository effect is not final.")
            self._publish_lease_evidence(lease.lease_sequence, "reconciliation", {
                "lease_id": lease.lease_id, "intent_sha256": lease.intent_sha256,
                "effect": LeaseEffect(finding.effect).value,
                "processes": finding.processes.value, "evidence": finding.evidence,
            })
            return self._read_leases()[lease.lease_sequence]

    def recover(self) -> CandidateSnapshot:
        """Reconstruct the latest state without modifying or cleaning any artifact."""
        return self.current()

    def close(self) -> None:
        if self._closed:
            return
        self.directory.close()
        self.store.close()
        self._closed = True

    def __enter__(self) -> "CandidateRegistry":
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False


def _decode_record(raw: bytes) -> dict[str, object]:
    if not isinstance(raw, bytes) or len(raw) > MAX_RECORD_BYTES:
        raise RegistryCorrupt("Journal record is not bounded bytes.")
    try:
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_pairs)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise RegistryRecoveryRequired("Journal record is incomplete or invalid JSON.") from error
    if not isinstance(record, dict):
        raise RegistryCorrupt("Journal record must be a JSON object.")
    if _canonical_json(record) != raw:
        raise RegistryCorrupt("Journal record is not canonical JSON.")
    return record


def _record_digest(record: dict[str, object]) -> str:
    body = {key: value for key, value in record.items() if key != "record_sha256"}
    return sha256_bytes(_canonical_json(body))


def _identity_dict_matches(value: object, actual: FileIdentity) -> bool:
    if not isinstance(value, dict):
        return False
    try:
        expected = FileIdentity.from_dict({
            **value, "size": actual.size, "change_time_ns": actual.change_time_ns,
        })
    except (TypeError, FilesystemError, KeyError):
        return False
    return expected.same_durable_object(actual)


def _snapshot_from_record(record: dict[str, object], identity: FileIdentity) -> CandidateSnapshot:
    return CandidateSnapshot(
        candidate_id=record["candidate_id"],
        generation_id=record["generation_id"],
        sequence=record["sequence"],
        state=CandidateState(record["state"]),
        cleanup_prohibited=record["cleanup_prohibited"],
        record_sha256=record["record_sha256"],
        record_identity=identity,
        data=dict(record["data"]),
        timestamp_utc=record["timestamp_utc"],
    )
