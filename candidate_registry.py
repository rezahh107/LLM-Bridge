"""Durable append-only Mission Candidate state registry.

The registry never deletes or rewrites a record.  It persists the pre-registration
states separately from the durable REGISTERING boundary and makes cleanup
prohibition monotonic.  Any incomplete, conflicting, or unprovable journal is
preserved and reported as recovery-required.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import os
import re
import sys
from typing import Iterator
from uuid import uuid4

from filesystem import (
    FileIdentity,
    FilesystemConflict,
    FilesystemError,
    FilesystemIdentityError,
    FilesystemIntegrityError,
    SafeDirectory,
    atomic_write_no_replace,
    sha256_bytes,
)


SCHEMA_VERSION = 2
MAX_RECORD_BYTES = 1024 * 1024
ZERO_SHA256 = "0" * 64
LOCK_CONTENT = b"LLM-BRIDGE-CANDIDATE-REGISTRY-LOCK-v1\n"
_CANDIDATE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_RECORD_NAME = re.compile(r"record-(\d{20})\.json\Z")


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


class RegistryBusy(CandidateRegistryError):
    """Another registry writer currently holds the cooperative writer lock."""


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


class PatchCandidateState(str, Enum):
    BUNDLE_PERSISTED = "BUNDLE_PERSISTED"
    ALLOCATING = "ALLOCATING"
    CLONING = "CLONING"
    CLONED_UNVERIFIED = "CLONED_UNVERIFIED"
    BASELINE_VERIFIED = "BASELINE_VERIFIED"
    BRANCH_READY = "BRANCH_READY"
    TRANSFORMING = "TRANSFORMING"
    TRANSFORMED = "TRANSFORMED"
    VERIFYING = "VERIFYING"
    READY_STAGED = "READY_STAGED"
    HANDOFF_PENDING = "HANDOFF_PENDING"
    OWNER_OWNED = "OWNER_OWNED"
    OWNER_ACTIVE = "OWNER_ACTIVE"
    OWNER_REMOVED = "OWNER_REMOVED"
    HANDOFF_UNKNOWN = "HANDOFF_UNKNOWN"
    QUARANTINED = "QUARANTINED"


_PATCH_TRANSITIONS = {
    PatchCandidateState.BUNDLE_PERSISTED: {PatchCandidateState.ALLOCATING, PatchCandidateState.QUARANTINED},
    PatchCandidateState.ALLOCATING: {PatchCandidateState.CLONING, PatchCandidateState.QUARANTINED},
    PatchCandidateState.CLONING: {PatchCandidateState.CLONED_UNVERIFIED, PatchCandidateState.QUARANTINED},
    PatchCandidateState.CLONED_UNVERIFIED: {PatchCandidateState.BASELINE_VERIFIED, PatchCandidateState.QUARANTINED},
    PatchCandidateState.BASELINE_VERIFIED: {PatchCandidateState.BRANCH_READY, PatchCandidateState.QUARANTINED},
    PatchCandidateState.BRANCH_READY: {PatchCandidateState.TRANSFORMING, PatchCandidateState.QUARANTINED},
    PatchCandidateState.TRANSFORMING: {PatchCandidateState.TRANSFORMED, PatchCandidateState.QUARANTINED},
    PatchCandidateState.TRANSFORMED: {PatchCandidateState.VERIFYING, PatchCandidateState.QUARANTINED},
    PatchCandidateState.VERIFYING: {PatchCandidateState.READY_STAGED, PatchCandidateState.QUARANTINED},
    PatchCandidateState.READY_STAGED: {PatchCandidateState.HANDOFF_PENDING, PatchCandidateState.QUARANTINED},
    PatchCandidateState.HANDOFF_PENDING: {
        PatchCandidateState.OWNER_OWNED, PatchCandidateState.HANDOFF_UNKNOWN,
        PatchCandidateState.QUARANTINED,
    },
    PatchCandidateState.OWNER_OWNED: {PatchCandidateState.OWNER_ACTIVE, PatchCandidateState.OWNER_REMOVED},
    PatchCandidateState.OWNER_ACTIVE: {PatchCandidateState.OWNER_REMOVED},
    PatchCandidateState.OWNER_REMOVED: set(),
    PatchCandidateState.HANDOFF_UNKNOWN: set(),
    PatchCandidateState.QUARANTINED: set(),
}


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


@dataclass(frozen=True)
class CandidateSnapshot:
    candidate_id: str
    generation_id: str
    sequence: int
    state: CandidateState | PatchCandidateState
    lifecycle: str
    cleanup_prohibited: bool
    record_sha256: str
    record_identity: FileIdentity
    data: dict[str, object]
    timestamp_utc: str
    registration_data: dict[str, object] | None = None

    @property
    def git_mutation_permitted(self) -> bool:
        if self.lifecycle == "mission":
            return self.state in {
                CandidateState.REGISTERING,
                CandidateState.REGISTERED,
                CandidateState.APPLYING,
            } and self.cleanup_prohibited
        return self.state in {
            PatchCandidateState.CLONING,
            PatchCandidateState.BASELINE_VERIFIED,
            PatchCandidateState.BRANCH_READY,
            PatchCandidateState.TRANSFORMING,
            PatchCandidateState.TRANSFORMED,
            PatchCandidateState.VERIFYING,
        } and self.cleanup_prohibited

    @property
    def review_required(self) -> bool:
        return (
            self.lifecycle == "patch"
            and self.state is PatchCandidateState.OWNER_OWNED
            and self.data.get("review_required") is True
        )




def _validate_patch_bundle_data(
    data: dict[str, object],
    *,
    verify_bundle: bool = False,
) -> None:
    required = {
        "bundle_path", "bundle_parent_path", "bundle_parent_identity",
        "bundle_identity", "bundle_sha256", "source_repository_identity",
        "source_commit_oid", "source_tree_oid", "object_format",
        "object_closure_verified",
    }
    missing = sorted(required - set(data))
    if missing:
        raise CandidateRegistryError(
            "BUNDLE_PERSISTED is missing mandatory evidence: " + ", ".join(missing)
        )
    if data["object_closure_verified"] is not True:
        raise CandidateRegistryError("BUNDLE_PERSISTED requires independently verified object closure.")
    digest = data["bundle_sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise CandidateRegistryError("Bundle SHA-256 must be a full lowercase digest.")
    source = data["source_repository_identity"]
    if not isinstance(source, dict):
        raise CandidateRegistryError("Source Repository Identity must be an object.")
    for key in ("repository_id", "git_common_dir"):
        if not isinstance(source.get(key), str) or not source[key]:
            raise CandidateRegistryError(f"Source Repository Identity requires {key}.")
    if not os.path.isabs(source["git_common_dir"]):
        raise CandidateRegistryError("Source Git common directory must be absolute.")
    object_format = data["object_format"]
    oid_length = 40 if object_format == "sha1" else 64 if object_format == "sha256" else None
    if oid_length is None:
        raise CandidateRegistryError("Unsupported Patch Candidate object format.")
    for key in ("source_commit_oid", "source_tree_oid"):
        value = data[key]
        if not isinstance(value, str) or len(value) != oid_length or not _OID.fullmatch(value):
            raise CandidateRegistryError(f"{key} does not match the declared object format.")
    bundle_path = data["bundle_path"]
    parent_path = data["bundle_parent_path"]
    if (not isinstance(bundle_path, str) or not os.path.isabs(bundle_path)
            or os.path.normpath(bundle_path) != bundle_path):
        raise CandidateRegistryError("Bundle path must be absolute and normalized.")
    if (not isinstance(parent_path, str) or not os.path.isabs(parent_path)
            or os.path.normpath(parent_path) != parent_path
            or os.path.dirname(bundle_path) != parent_path):
        raise CandidateRegistryError("Bundle must reside directly inside its recorded parent directory.")
    try:
        parent_identity = FileIdentity.from_dict(data["bundle_parent_identity"])
        bundle_identity = FileIdentity.from_dict(data["bundle_identity"])
    except (FilesystemError, TypeError) as error:
        raise CandidateRegistryError("Bundle and parent filesystem identities are malformed.") from error
    if parent_identity.kind != "directory" or bundle_identity.kind != "file":
        raise CandidateRegistryError("Bundle parent must be a directory and Bundle must be a regular file.")
    if parent_identity.volume_id != bundle_identity.volume_id:
        raise CandidateRegistryError("Bundle and its parent must be on the same volume.")
    if verify_bundle:
        try:
            with SafeDirectory.open(parent_path) as parent:
                if not _identity_dict_matches(data["bundle_parent_identity"], parent.identity):
                    raise CandidateRegistryError("Bundle parent identity changed before registration.")
                with parent.open_file(os.path.basename(bundle_path)) as bundle:
                    if not _identity_dict_matches(data["bundle_identity"], bundle.identity):
                        raise CandidateRegistryError("Persisted Bundle identity changed.")
                    if bundle.sha256() != digest:
                        raise CandidateRegistryError("Persisted Bundle digest does not match its bytes.")
        except (FilesystemError, OSError) as error:
            raise CandidateRegistryError(
                "Persisted Bundle cannot be verified through its recorded parent handle."
            ) from error


def _validate_patch_candidate_directory(
    data: dict[str, object],
    *,
    verify_paths: bool,
    candidate_id: str,
) -> None:
    path = data.get("candidate_path")
    parent_path = data.get("candidate_parent_path")
    if (not isinstance(path, str) or not os.path.isabs(path) or os.path.normpath(path) != path
            or not isinstance(parent_path, str) or not os.path.isabs(parent_path)
            or os.path.normpath(parent_path) != parent_path or os.path.dirname(path) != parent_path):
        raise CandidateRegistryError("Patch Candidate path evidence is missing or non-canonical.")
    if os.path.basename(path) != candidate_id:
        raise CandidateRegistryError("Patch Candidate directory name must match Candidate ID.")
    parent_evidence = data.get("candidate_parent_directory_identity")
    try:
        parent_identity = FileIdentity.from_dict(parent_evidence)
    except (FilesystemError, TypeError) as error:
        raise CandidateRegistryError("Patch Candidate parent identity is malformed.") from error
    if parent_identity.kind != "directory":
        raise CandidateRegistryError("Patch Candidate parent must be a directory.")
    candidate_evidence = data.get("candidate_directory_identity")
    if candidate_evidence is None:
        if verify_paths:
            try:
                with SafeDirectory.open(parent_path) as parent:
                    if not _identity_dict_matches(parent_evidence, parent.identity):
                        raise CandidateRegistryError("Patch Candidate parent directory identity changed.")
                    if os.path.basename(path) not in parent.list_names():
                        raise CandidateRegistryError("Patch Candidate directory was not allocated.")
            except (FilesystemError, OSError) as error:
                raise CandidateRegistryError("Patch Candidate parent cannot be verified.") from error
        return
    try:
        candidate_identity = FileIdentity.from_dict(candidate_evidence)
    except (FilesystemError, TypeError) as error:
        raise CandidateRegistryError("Patch Candidate directory identity is malformed.") from error
    if (candidate_identity.kind != "directory"
            or candidate_identity.volume_id != parent_identity.volume_id):
        raise CandidateRegistryError("Patch Candidate directory must be on its recorded parent volume.")
    if verify_paths:
        try:
            with SafeDirectory.open(parent_path) as parent:
                if not _identity_dict_matches(parent_evidence, parent.identity):
                    raise CandidateRegistryError("Patch Candidate parent directory identity changed.")
                with parent.open_directory(os.path.basename(path)) as candidate:
                    if not candidate.identity.same_object(candidate_identity):
                        raise CandidateRegistryError("Patch Candidate directory identity changed.")
        except (FilesystemError, OSError) as error:
            raise CandidateRegistryError("Patch Candidate directory cannot be reopened safely.") from error


def _validate_patch_transition(
    previous,
    target,
    event: str,
    data: dict[str, object],
    *,
    candidate_id: str,
    verify_paths: bool = False,
) -> None:
    def require_true(key: str) -> None:
        if data.get(key) is not True:
            raise CandidateRegistryError(f"{target.value} requires {key}=true.")

    def require_text(key: str) -> str:
        value = data.get(key)
        if not isinstance(value, str) or not value:
            raise CandidateRegistryError(f"{target.value} requires non-empty {key}.")
        return value

    def require_digest(key: str) -> str:
        value = require_text(key)
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise CandidateRegistryError(f"{key} must be a full lowercase SHA-256 digest.")
        return value

    def require_identity(key: str, kind: str):
        try:
            identity = FileIdentity.from_dict(data[key])
        except (KeyError, FilesystemError, TypeError) as error:
            raise CandidateRegistryError(f"{target.value} requires valid {key}.") from error
        if identity.kind != kind:
            raise CandidateRegistryError(f"{key} must identify a {kind}.")
        return identity

    if target is PatchCandidateState.BUNDLE_PERSISTED:
        _validate_patch_bundle_data(data, verify_bundle=verify_paths)
    elif target is PatchCandidateState.ALLOCATING:
        require_true("allocation_intent_durable")
        require_true("candidate_slot_absent")
        path = require_text("candidate_path")
        parent_path = require_text("candidate_parent_path")
        if not os.path.isabs(path) or os.path.normpath(path) != path:
            raise CandidateRegistryError("Candidate path must be absolute and normalized.")
        if not os.path.isabs(parent_path) or os.path.normpath(parent_path) != parent_path:
            raise CandidateRegistryError("Candidate parent path must be absolute and normalized.")
        if os.path.dirname(path) != parent_path or os.path.basename(path) != candidate_id:
            raise CandidateRegistryError("Candidate path must be a direct child of its recorded parent and use its ID.")
        require_identity("candidate_parent_directory_identity", "directory")
        if verify_paths:
            try:
                with SafeDirectory.open(parent_path) as parent:
                    if not _identity_dict_matches(data["candidate_parent_directory_identity"], parent.identity):
                        raise CandidateRegistryError("Candidate parent directory identity changed.")
                    if os.path.basename(path) in parent.list_names():
                        raise CandidateRegistryError("Candidate allocation slot already exists; preserve and review.")
            except (FilesystemError, OSError) as error:
                raise CandidateRegistryError("Candidate parent cannot be verified by its pinned handle.") from error
    elif target is PatchCandidateState.CLONING:
        require_true("clone_intent_durable")
        _validate_patch_candidate_directory(data, verify_paths=verify_paths, candidate_id=candidate_id)
        require_identity("candidate_directory_identity", "directory")
    elif target is PatchCandidateState.CLONED_UNVERIFIED:
        require_true("repository_import_completed")
        require_true("common_directory_is_independent")
        require_true("object_database_is_independent")
        require_true("no_object_alternates")
        require_true("no_shared_worktree_registration")
        _validate_patch_candidate_directory(data, verify_paths=verify_paths, candidate_id=candidate_id)
        require_identity("git_directory_identity", "directory")
        require_identity("common_directory_identity", "directory")
        require_identity("object_database_identity", "directory")
        require_identity("index_identity", "file")
    elif target is PatchCandidateState.BASELINE_VERIFIED:
        require_true("baseline_verified")
        require_true("object_closure_verified")
        require_true("git_metadata_independence_verified")
        require_true("alternates_absent")
        require_true("shared_common_directory_absent")
        if require_text("baseline_commit_oid") != data.get("source_commit_oid"):
            raise CandidateRegistryError("Baseline Commit must equal the persisted Source Commit.")
        if require_text("baseline_tree_oid") != data.get("source_tree_oid"):
            raise CandidateRegistryError("Baseline Tree must equal the persisted Source Tree.")
        require_digest("baseline_metadata_sha256")
        require_digest("baseline_object_closure_sha256")
    elif target is PatchCandidateState.BRANCH_READY:
        require_true("branch_created")
        require_true("tracking_branch_absent")
        require_true("upstream_absent")
        if require_text("candidate_branch") != f"bridge/patch-candidate/{candidate_id}":
            raise CandidateRegistryError("Patch Candidate branch must match its exact Candidate ID.")
        if require_text("head_oid") != data.get("source_commit_oid"):
            raise CandidateRegistryError("Patch Candidate HEAD must equal the pinned Source Commit.")
        remote = data.get("canonical_remote")
        if remote is not None:
            from urllib.parse import urlsplit
            if not isinstance(remote, str):
                raise CandidateRegistryError("Canonical remote must be a credential-free network URL.")
            parsed = urlsplit(remote)
            if (parsed.scheme not in {"https", "ssh"} or not parsed.hostname
                    or parsed.username or parsed.password or parsed.query or parsed.fragment):
                raise CandidateRegistryError("Patch Candidate remote contains an unsupported or credential-bearing destination.")
    elif target is PatchCandidateState.TRANSFORMING:
        require_true("transform_intent_durable")
    elif target is PatchCandidateState.TRANSFORMED:
        require_true("transform_completed")
        require_text("expected_tree_oid")
        require_digest("expected_worktree_manifest_sha256")
        require_digest("patch_manifest_sha256")
    elif target is PatchCandidateState.VERIFYING:
        require_true("marker_durable")
        if require_text("marker_relative_path") != ".git/bridge-meta/patch-candidate/handoff-marker.v1.json":
            raise CandidateRegistryError("Patch Candidate Handoff Marker path is not canonical.")
        require_identity("marker_identity", "file")
        require_digest("marker_sha256")
    elif target is PatchCandidateState.READY_STAGED:
        require_true("expected_tree_verified")
        require_true("working_tree_bytes_verified")
        require_true("metadata_inventory_verified")
        require_true("configuration_verified")
        require_digest("verification_attestation_sha256")
        require_digest("working_tree_manifest_sha256")
        require_digest("metadata_inventory_sha256")
    elif target is PatchCandidateState.HANDOFF_PENDING:
        require_true("handoff_intent_durable")
        require_true("same_volume_activation")
        require_text("handoff_token")
        staging_path = require_text("staging_path")
        ready_path = require_text("ready_path")
        if (not os.path.isabs(staging_path) or os.path.normpath(staging_path) != staging_path
                or not os.path.isabs(ready_path) or os.path.normpath(ready_path) != ready_path):
            raise CandidateRegistryError("Staging and Ready paths must be absolute and normalized.")
        staging_identity = require_identity("staging_directory_identity", "directory")
        staging_parent = require_identity("staging_parent_directory_identity", "directory")
        ready_parent = require_identity("ready_parent_directory_identity", "directory")
        if staging_identity.volume_id != ready_parent.volume_id or staging_parent.volume_id != ready_parent.volume_id:
            raise CandidateRegistryError("Staging and Ready parent must be on the same volume.")
        if verify_paths:
            try:
                with SafeDirectory.open(os.path.dirname(staging_path)) as source_parent:
                    if not source_parent.identity.same_object(staging_parent):
                        raise CandidateRegistryError("Staging parent identity changed before activation.")
                    with source_parent.open_directory(os.path.basename(staging_path)) as staging:
                        if not staging.identity.same_object(staging_identity):
                            raise CandidateRegistryError("Staging directory identity changed before activation.")
                with SafeDirectory.open(os.path.dirname(ready_path)) as target_parent:
                    if not target_parent.identity.same_object(ready_parent):
                        raise CandidateRegistryError("Ready parent identity changed before activation.")
                    if os.path.basename(ready_path) in target_parent.list_names():
                        raise CandidateRegistryError("Ready activation slot already exists; no-replace activation forbidden.")
            except (FilesystemError, OSError) as error:
                raise CandidateRegistryError("Handoff paths cannot be verified through pinned directory handles.") from error
    elif target is PatchCandidateState.OWNER_OWNED:
        if previous is PatchCandidateState.OWNER_OWNED:
            require_true("review_required")
            require_text("review_reason")
        else:
            require_true("activation_rename_succeeded")
            if event != "ACTIVATION_RENAME_SUCCEEDED":
                raise CandidateRegistryError(
                    "Patch ownership transfers only on the confirmed successful no-replace rename event."
                )
            ready_path = require_text("ready_path")
            if not os.path.isabs(ready_path) or os.path.normpath(ready_path) != ready_path:
                raise CandidateRegistryError("Ready path must be absolute and normalized.")
            ready_identity = require_identity("ready_directory_identity", "directory")
            staging_identity = require_identity("staging_directory_identity", "directory")
            if not ready_identity.same_object(staging_identity):
                raise CandidateRegistryError("Ready Directory Identity must equal the pre-activation Staging Identity.")
            # Rename success is the ownership boundary. Do not re-open or post-validate
            # the Ready path before recording OWNER_OWNED: the Owner may already be
            # using or changing it. Post-activation failures are recorded afterward
            # as a same-state review-required event and never reverse ownership.
    elif target is PatchCandidateState.OWNER_ACTIVE:
        require_true("positive_owner_activity")
        if event != "OWNER_ACTIVITY_CONFIRMED":
            raise CandidateRegistryError("OWNER_ACTIVE requires positive evidence of Owner activity.")
    elif target is PatchCandidateState.OWNER_REMOVED:
        require_true("receipt_registered")
        require_true("managed_ready_path_absent")
        if event != "OWNER_REMOVED_CONFIRMED":
            raise CandidateRegistryError("OWNER_REMOVED requires a verified receipt and absent managed path.")
        ready_path = require_text("ready_path")
        ready_parent = require_identity("ready_parent_directory_identity", "directory")
        if not os.path.isabs(ready_path) or os.path.normpath(ready_path) != ready_path:
            raise CandidateRegistryError("OWNER_REMOVED requires an absolute normalized Ready path.")
        if verify_paths:
            try:
                with SafeDirectory.open(os.path.dirname(ready_path)) as parent:
                    if not parent.identity.same_object(ready_parent):
                        raise CandidateRegistryError("Ready parent identity changed before OWNER_REMOVED.")
                    if os.path.basename(ready_path) in parent.list_names():
                        raise CandidateRegistryError("Managed Ready path still exists; OWNER_REMOVED is not proven.")
            except (FilesystemError, OSError) as error:
                raise CandidateRegistryError("Managed Ready path absence cannot be verified safely.") from error
    elif target is PatchCandidateState.HANDOFF_UNKNOWN:
        require_text("reason")
    elif target is PatchCandidateState.QUARANTINED:
        require_text("reason")
    if previous is PatchCandidateState.OWNER_OWNED and target is previous:
        require_true("review_required")
        require_text("review_reason")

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
    return expected.same_object(actual)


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
                    if candidate.identity.volume_id != parent.identity.volume_id:
                        raise CandidateRegistryError("Candidate path and parent must be on the same volume.")
                    if candidate.list_names():
                        raise CandidateRegistryError(
                            "Candidate path must be an empty Bridge-prepared directory before REGISTERING."
                        )
        except (FilesystemIdentityError, FilesystemIntegrityError, OSError) as error:
            raise CandidateRegistryError(
                "Candidate path or parent cannot be verified through no-follow filesystem handles."
            ) from error


def _initial_state(lifecycle: str):
    if lifecycle == "mission":
        return CandidateState.REQUESTED
    if lifecycle == "patch":
        return PatchCandidateState.BUNDLE_PERSISTED
    raise CandidateRegistryError("Unknown Candidate lifecycle namespace.")


def _state_from_value(lifecycle: str, value: object):
    try:
        if lifecycle == "mission":
            return CandidateState(value)
        if lifecycle == "patch":
            return PatchCandidateState(value)
    except (TypeError, ValueError) as error:
        raise RegistryCorrupt("Unknown Candidate state for its lifecycle namespace.") from error
    raise RegistryCorrupt("Unknown Candidate lifecycle namespace.")


def _transition_allowed(lifecycle: str, previous, target, *, event: str = "", data=None) -> bool:
    transitions = _TRANSITIONS if lifecycle == "mission" else _PATCH_TRANSITIONS
    if lifecycle == "patch" and previous is PatchCandidateState.OWNER_OWNED and target is previous:
        return event == "POST_ACTIVATION_REVIEW_REQUIRED" and isinstance(data, dict) and data.get("review_required") is True
    return target in transitions.get(previous, set())


def _cleanup_required(lifecycle: str, state) -> bool:
    if lifecycle == "mission":
        return state in {
            CandidateState.REGISTERING, CandidateState.REGISTERED,
            CandidateState.APPLYING, CandidateState.READY_FOR_OWNER_REVIEW,
            CandidateState.OWNER_OWNED, CandidateState.REVIEW_REQUIRED,
            CandidateState.CLEANUP_PENDING,
        }
    return state is not PatchCandidateState.BUNDLE_PERSISTED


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
        *,
        lifecycle: str = "mission",
    ):
        if lifecycle not in {"mission", "patch"}:
            raise CandidateRegistryError("Unknown Candidate lifecycle namespace.")
        self.lifecycle = lifecycle
        self.store = store
        self.directory = directory
        self.candidate_id = candidate_id
        self.generation_id = generation_id
        self.store_identity = store_identity
        self.directory_identity = directory_identity
        self.lock_identity = lock_identity
        self._closed = False

    @classmethod
    def create(
        cls,
        store_path: str | os.PathLike[str],
        candidate_id: str,
        *,
        request: dict[str, object] | None = None,
        fault_hook=None,
    ) -> "CandidateRegistry":
        candidate_id = _validate_candidate_id(candidate_id)
        store = SafeDirectory.open(store_path)
        try:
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
                lifecycle="mission",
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
    def create_patch(
        cls,
        store_path: str | os.PathLike[str],
        candidate_id: str,
        bundle_evidence: dict[str, object],
        *,
        fault_hook=None,
    ) -> "CandidateRegistry":
        """Create the independent Patch Candidate journal at BUNDLE_PERSISTED."""
        candidate_id = _validate_candidate_id(candidate_id)
        if not isinstance(bundle_evidence, dict):
            raise CandidateRegistryError("Patch Candidate requires Source Bundle evidence.")
        _validate_patch_bundle_data(bundle_evidence, verify_bundle=True)
        store = SafeDirectory.open(store_path)
        try:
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
            with directory.create_file_exclusive("writer.lock") as lock_file:
                lock_file.write_all(LOCK_CONTENT)
                lock_file.flush()
                lock_identity = lock_file.identity
            directory.flush()
            registry = cls(
                store, directory, candidate_id, generation_id,
                store_identity, directory_identity, lock_identity,
                lifecycle="patch",
            )
            with registry._writer_guard():
                registry._append_record(
                    sequence=0,
                    previous_sha256=ZERO_SHA256,
                    previous_state=None,
                    target_state=PatchCandidateState.BUNDLE_PERSISTED,
                    cleanup_prohibited=False,
                    event="BUNDLE_PERSISTED",
                    data=dict(bundle_evidence),
                    fault_hook=fault_hook,
                )
                loaded = registry._read_records()
                if (len(loaded) != 1
                        or loaded[0].state is not PatchCandidateState.BUNDLE_PERSISTED
                        or loaded[0].lifecycle != "patch"):
                    raise RegistryCorrupt("Initial BUNDLE_PERSISTED record failed durable read-back.")
                registry._verify_live_candidate_path(loaded[0])
            return registry
        except BaseException:
            if registry is not None:
                registry.close()
            else:
                directory.close()
                store.close()
            raise

    @classmethod
    def open_mission(
        cls,
        store_path: str | os.PathLike[str],
        candidate_id: str,
    ) -> "CandidateRegistry":
        """Open only a Mission Candidate registry; reject Patch records explicitly."""
        registry = cls.open(store_path, candidate_id)
        if registry.lifecycle != "mission":
            registry.close()
            raise RegistryCorrupt("The selected registry is not a Mission Candidate lifecycle.")
        return registry

    @classmethod
    def open_patch(
        cls,
        store_path: str | os.PathLike[str],
        candidate_id: str,
    ) -> "CandidateRegistry":
        registry = cls.open(store_path, candidate_id)
        if registry.lifecycle != "patch":
            registry.close()
            raise RegistryCorrupt("The selected registry is not a Patch Candidate lifecycle.")
        return registry

    @classmethod
    def open(
        cls,
        store_path: str | os.PathLike[str],
        candidate_id: str,
    ) -> "CandidateRegistry":
        candidate_id = _validate_candidate_id(candidate_id)
        store = SafeDirectory.open(store_path)
        try:
            directory = store.open_directory(candidate_id)
        except BaseException:
            store.close()
            raise
        registry = None
        try:
            names = directory.list_names()
            if any(name.startswith(".pending-") for name in names):
                raise RegistryRecoveryRequired(
                    "Incomplete publication artifacts exist; preserve them for manual recovery."
                )
            first_name = "record-00000000000000000000.json"
            if first_name not in names:
                raise RegistryRecoveryRequired("Registry has no durable initial REQUESTED record.")
            with directory.open_file(first_name) as first_file:
                first_bytes = first_file.read_all(MAX_RECORD_BYTES)
                first_actual_identity = first_file.identity
            first = _decode_record(first_bytes)
            if not _file_identity_matches(first.get("record_identity"), first_actual_identity):
                raise RegistryCorrupt("Initial record File ID/generation does not match its journal evidence.")
            if first.get("candidate_id") != candidate_id:
                raise RegistryCorrupt("Registry directory and Candidate ID disagree.")
            lifecycle = first.get("lifecycle", "mission")
            if lifecycle not in {"mission", "patch"}:
                raise RegistryCorrupt("Initial record contains an unknown Candidate lifecycle namespace.")
            if first.get("schema_version") == 1 and lifecycle != "mission":
                raise RegistryCorrupt("Legacy schema can only represent Mission Candidate records.")
            store_identity = store.identity
            directory_identity = directory.identity
            if not _identity_dict_matches(first.get("store_identity"), store_identity):
                raise RegistryCorrupt("Bridge store directory identity changed.")
            if not _identity_dict_matches(first.get("registry_directory_identity"), directory_identity):
                raise RegistryCorrupt("Candidate registry directory identity changed.")
            lock_identity = FileIdentity.from_dict({
                **first["writer_lock_identity"],
                "size": 0,
                "change_time_ns": 0,
            })
            registry = cls(
                store, directory, candidate_id, first["generation_id"],
                store_identity, directory_identity, lock_identity,
                lifecycle=lifecycle,
            )
            registry._verify_lock_file()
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
        lock = self.directory.open_file("writer.lock")
        acquired = False
        try:
            if not lock.identity.same_object(self.lock_identity):
                raise RegistryCorrupt("Writer lock file identity changed.")
            if lock.read_all(max_bytes=256) != LOCK_CONTENT:
                raise RegistryCorrupt("Writer lock file content is invalid.")
            if os.name == "nt":
                import ctypes
                from ctypes import wintypes
                class _Overlapped(ctypes.Structure):
                    _fields_ = [
                        ("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                        ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
                        ("hEvent", wintypes.HANDLE),
                    ]
                kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel.LockFileEx.argtypes = [
                    wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                    wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_Overlapped),
                ]
                kernel.LockFileEx.restype = wintypes.BOOL
                overlapped = _Overlapped()
                if not kernel.LockFileEx(
                    wintypes.HANDLE(lock._handle), 0x3, 0, 1, 0, ctypes.byref(overlapped)
                ):
                    code = ctypes.get_last_error()
                    if code in (33, 36):  # lock violation / sharing buffer exceeded
                        raise RegistryBusy("Another Candidate registry writer holds the lock.")
                    raise OSError(code, "LockFileEx failed.")
                acquired = True
                try:
                    yield
                finally:
                    if acquired:
                        kernel.UnlockFileEx(
                            wintypes.HANDLE(lock._handle), 0, 1, 0, ctypes.byref(overlapped)
                        )
            else:
                import fcntl
                try:
                    fcntl.flock(lock._handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise RegistryBusy("Another Candidate registry writer holds the lock.") from error
                acquired = True
                try:
                    yield
                finally:
                    if acquired:
                        fcntl.flock(lock._handle, fcntl.LOCK_UN)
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
        previous_state: CandidateState | PatchCandidateState | None,
        target_state: CandidateState | PatchCandidateState,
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
                "lifecycle": self.lifecycle,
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
        if self.lifecycle == "patch":
            self._verify_live_patch_candidate(snapshot)
            return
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
                with parent.open_directory(candidate_name) as candidate:
                    if not _identity_dict_matches(candidate_evidence, candidate.identity):
                        raise RegistryRecoveryRequired(
                            "Candidate directory identity changed; preserve all Candidate data."
                        )
                    if candidate.identity.volume_id != parent.identity.volume_id:
                        raise RegistryRecoveryRequired(
                            "Candidate moved across volumes; automatic recovery is prohibited."
                        )
        except RegistryRecoveryRequired:
            raise
        except (FilesystemError, OSError, ValueError) as error:
            raise RegistryRecoveryRequired(
                "Candidate parent/path cannot be reopened without following redirects; preserve all evidence."
            ) from error

    def _verify_live_patch_candidate(self, snapshot: CandidateSnapshot) -> None:
        """Revalidate the persisted bundle and pre-handoff Candidate path without mutation."""
        data = snapshot.data
        if snapshot.state in {
            PatchCandidateState.OWNER_OWNED,
            PatchCandidateState.OWNER_ACTIVE,
            PatchCandidateState.OWNER_REMOVED,
            PatchCandidateState.HANDOFF_UNKNOWN,
            PatchCandidateState.QUARANTINED,
        }:
            # After ownership transfer, or under an ambiguous terminal state, do not
            # inspect the Owner's live repository or require the original Bundle.
            return
        try:
            _validate_patch_bundle_data(data, verify_bundle=True)
        except CandidateRegistryError as error:
            raise RegistryRecoveryRequired(
                "Persisted Source Bundle evidence changed; preserve the registry and Candidate."
            ) from error
        if snapshot.state is PatchCandidateState.BUNDLE_PERSISTED:
            return
        path = data.get("candidate_path")
        parent_path = data.get("candidate_parent_path")
        parent_evidence = data.get("candidate_parent_directory_identity")
        if (not isinstance(path, str) or not os.path.isabs(path) or os.path.normpath(path) != path
                or not isinstance(parent_path, str) or not os.path.isabs(parent_path)
                or os.path.normpath(parent_path) != parent_path or os.path.dirname(path) != parent_path):
            raise RegistryRecoveryRequired("Patch Candidate path evidence is incomplete or non-canonical.")
        try:
            with SafeDirectory.open(parent_path) as parent:
                if not _identity_dict_matches(parent_evidence, parent.identity):
                    raise RegistryRecoveryRequired(
                        "Patch Candidate parent identity changed; preserve the Candidate for review."
                    )
                candidate_name = os.path.basename(path)
                if snapshot.state is PatchCandidateState.ALLOCATING:
                    if candidate_name in parent.list_names():
                        raise RegistryRecoveryRequired(
                            "A path appeared in the reserved Patch Candidate slot before its identity was recorded."
                        )
                    return
                candidate_evidence = data.get("candidate_directory_identity")
                if candidate_evidence is None:
                    raise RegistryRecoveryRequired(
                        "Patch Candidate directory identity is missing after allocation."
                    )
                expected = FileIdentity.from_dict(candidate_evidence)
                with parent.open_directory(candidate_name) as candidate:
                    if not candidate.identity.same_object(expected):
                        raise RegistryRecoveryRequired(
                            "Patch Candidate directory identity changed; preserve all data."
                        )
                    if candidate.identity.volume_id != parent.identity.volume_id:
                        raise RegistryRecoveryRequired(
                            "Patch Candidate moved across volumes; automatic recovery is prohibited."
                        )
        except RegistryRecoveryRequired:
            raise
        except (FilesystemError, OSError, ValueError) as error:
            raise RegistryRecoveryRequired(
                "Patch Candidate path cannot be reopened without following redirects."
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
        previous_state: CandidateState | PatchCandidateState | None,
    ) -> None:
        required = {
            "schema_version", "candidate_id", "generation_id", "sequence",
            "previous_record_sha256", "previous_state", "state",
            "cleanup_prohibited", "event", "timestamp_utc",
            "store_identity", "registry_directory_identity", "writer_lock_identity",
            "record_identity", "data", "record_sha256",
        }
        schema_version = record.get("schema_version")
        if schema_version == 1:
            if self.lifecycle != "mission" or set(record) != required:
                raise RegistryCorrupt("Legacy journal schema is valid only for Mission Candidates.")
        elif schema_version == SCHEMA_VERSION:
            if set(record) != required | {"lifecycle"}:
                raise RegistryCorrupt("Journal record schema keys are missing or unexpected.")
            if record.get("lifecycle") != self.lifecycle:
                raise RegistryCorrupt("Journal lifecycle namespace changed within the registry.")
        else:
            raise RegistryCorrupt("Unsupported Candidate registry schema version.")
        if record["candidate_id"] != self.candidate_id or record["generation_id"] != self.generation_id:
            raise RegistryCorrupt("Candidate or generation identity changed within the journal.")
        if type(record["sequence"]) is not int or record["sequence"] != sequence:
            raise RegistryCorrupt("Journal sequence number mismatch.")
        if record["previous_record_sha256"] != previous_sha:
            raise RegistryCorrupt("Journal hash-chain link mismatch.")
        expected_previous = previous_state.value if previous_state else None
        if record["previous_state"] != expected_previous:
            raise RegistryCorrupt("Journal previous-state link mismatch.")
        state = _state_from_value(self.lifecycle, record["state"])
        if type(record["cleanup_prohibited"]) is not bool:
            raise RegistryCorrupt("cleanup_prohibited must be a JSON boolean.")
        expected_cleanup = _cleanup_required(self.lifecycle, state)
        if record["cleanup_prohibited"] != expected_cleanup:
            raise RegistryCorrupt("cleanup_prohibited does not match the durable state boundary.")
        if previous_state is None:
            if state is not _initial_state(self.lifecycle) or sequence != 0 or previous_sha != ZERO_SHA256:
                raise RegistryCorrupt(f"The first record must be {_initial_state(self.lifecycle).value}.")
        elif not _transition_allowed(
            self.lifecycle, previous_state, state,
            event=str(record.get("event", "")), data=record.get("data"),
        ):
            raise RegistryCorrupt("Journal contains an illegal state transition.")
        if self.lifecycle == "mission" and state is CandidateState.CREATION_FAILED:
            data = record["data"]
            if not isinstance(data, dict) or data.get("git_mutation_possible") is not False:
                raise RegistryCorrupt("CREATION_FAILED requires evidence that no Git mutation was possible.")
        if self.lifecycle == "mission" and state is CandidateState.REGISTERING:
            if not isinstance(record["data"], dict):
                raise RegistryCorrupt("REGISTERING evidence must be an object.")
            _validate_registering_data(record["data"], candidate_id=self.candidate_id)
        if self.lifecycle == "patch":
            if not isinstance(record["data"], dict):
                raise RegistryCorrupt("Patch Candidate evidence must be an object.")
            _validate_patch_transition(
                previous_state, state, str(record["event"]), record["data"],
                candidate_id=self.candidate_id, verify_paths=False,
            )
        for key, expected_identity in (
            ("store_identity", self.store_identity),
            ("registry_directory_identity", self.directory_identity),
            ("writer_lock_identity", self.lock_identity),
        ):
            if not _identity_dict_matches(record.get(key), expected_identity):
                raise RegistryCorrupt(f"Journal {key} does not match the pinned directory/lock.")
        if not isinstance(record["event"], str) or not record["event"]:
            raise RegistryCorrupt("Journal event is invalid.")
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
            target = _state_from_value(self.lifecycle, target_state)
        except (ValueError, RegistryCorrupt, TypeError) as error:
            raise InvalidTransition("Unknown target state for this Candidate lifecycle.") from error
        payload = {} if data is None else data
        if not isinstance(payload, dict):
            raise CandidateRegistryError("Transition data must be a JSON object.")
        with self._writer_guard():
            records = self._read_records()
            latest = records[-1]
            # A successful native no-replace rename consumes the Staging path.
            # Do not re-open that old path before recording the ownership event.
            rename_ownership_event = (
                self.lifecycle == "patch"
                and latest.state is PatchCandidateState.HANDOFF_PENDING
                and target is PatchCandidateState.OWNER_OWNED
                and event == "ACTIVATION_RENAME_SUCCEEDED"
            )
            allocation_completion_event = (
                self.lifecycle == "patch"
                and latest.state is PatchCandidateState.ALLOCATING
                and target is PatchCandidateState.CLONING
                and "candidate_directory_identity" in payload
            )
            if not (rename_ownership_event or allocation_completion_event):
                self._verify_live_candidate_path(latest)
            if expected_sequence is not None and latest.sequence != expected_sequence:
                raise RegistryConflict("Candidate registry sequence changed before transition.")
            if expected_state is not None:
                try:
                    expected = _state_from_value(self.lifecycle, expected_state)
                except (ValueError, RegistryCorrupt, TypeError) as error:
                    raise RegistryConflict("Expected state belongs to another lifecycle namespace.") from error
                if latest.state is not expected:
                    raise RegistryConflict("Candidate state changed before transition.")
            # Preserve all previously established ownership and path evidence.
            # Event payloads may add/update facts, but later state changes must not
            # erase the durable identity anchors required for recovery.
            durable_data = dict(latest.data)
            durable_data.update(payload)
            if not _transition_allowed(
                self.lifecycle, latest.state, target, event=event, data=durable_data
            ):
                raise InvalidTransition(
                    f"Transition {latest.state.value} -> {target.value} is not permitted."
                )
            if self.lifecycle == "mission":
                if target is CandidateState.OWNER_OWNED and event != "OWNER_OPENED_CANDIDATE":
                    raise InvalidTransition(
                        "Mission OWNER_OWNED must be recorded by the explicit Open Candidate action."
                    )
                if target is CandidateState.CREATION_FAILED and durable_data.get("git_mutation_possible") is not False:
                    raise InvalidTransition(
                        "CREATION_FAILED is permitted only when Git mutation was impossible."
                    )
                if target is CandidateState.REGISTERING:
                    _validate_registering_data(
                        durable_data, candidate_id=self.candidate_id, verify_paths=True
                    )
            else:
                _validate_patch_transition(
                    latest.state, target, event, durable_data,
                    candidate_id=self.candidate_id, verify_paths=True,
                )
            cleanup = latest.cleanup_prohibited or _cleanup_required(self.lifecycle, target)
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
            # A second independent scan catches an external edit that raced the append.
            verified = self._read_records()
            self._verify_live_candidate_path(verified[-1])
            if (verified[-1].sequence != new_snapshot.sequence
                    or verified[-1].record_sha256 != new_snapshot.record_sha256
                    or verified[-1].state is not target):
                raise RegistryRecoveryRequired(
                    "Registry changed during durable transition; preserve all records."
                )
            return verified[-1]

    def assert_git_mutation_allowed(self) -> CandidateSnapshot:
        """Return only after this lifecycle's durable Git-mutation boundary is verified."""
        snapshot = self.current()
        if not snapshot.git_mutation_permitted:
            if self.lifecycle == "mission":
                message = "Mission Git mutation is forbidden before durable REGISTERING."
            else:
                message = "Patch Candidate Git mutation is forbidden outside its approved active states."
            raise InvalidTransition(message)
        return snapshot

    def assert_patch_git_mutation_allowed(self) -> CandidateSnapshot:
        if self.lifecycle != "patch":
            raise InvalidTransition("This operation requires a Patch Candidate registry.")
        return self.assert_git_mutation_allowed()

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
    return expected.same_object(actual)


def _snapshot_from_record(record: dict[str, object], identity: FileIdentity) -> CandidateSnapshot:
    return CandidateSnapshot(
        candidate_id=record["candidate_id"],
        generation_id=record["generation_id"],
        sequence=record["sequence"],
        state=_state_from_value(record.get("lifecycle", "mission"), record["state"]),
        lifecycle=record.get("lifecycle", "mission"),
        cleanup_prohibited=record["cleanup_prohibited"],
        record_sha256=record["record_sha256"],
        record_identity=identity,
        data=dict(record["data"]),
        timestamp_utc=record["timestamp_utc"],
    )
