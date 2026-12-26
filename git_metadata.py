"""Recorded Git operations and the phase-aware Patch Candidate metadata inventory.

A Git metadata file is never accepted because of its name alone. Before the
handoff, every entry must be explained by the recorded baseline or by a recorded
Bridge operation whose complete process tree has ended. Locks and temporaries
belong only to an active recorded operation; leftovers are preserved for review.
After the handoff the Owner's ordinary Git activity is legitimate, so none of
these rules is enforced and nothing is ever repaired or removed.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
import os
from pathlib import Path
import re
import stat
from typing import Mapping, Sequence

from filesystem import FileIdentity, FilesystemError, SafeDirectory, sha256_bytes
from git_runtime import GitRuntime, GitRuntimeError, RepositoryEnvironment
from journal_store import JournalStore, canonical_json, stable_identity

METADATA_POLICY_ID = "patch-metadata-files-backend-v1"
CONFIG_POLICY_ID = "patch-config-allowlist-v1"
MARKER_PATH = "bridge-meta/patch-candidate/handoff-marker.v1.json"
MAX_SMALL_FILE = 16 * 1024 * 1024


class GitEffectUnproven(RuntimeError):
    """A Git process tree has no proven end, so its effect is not final."""

    owner_message = True  # Written for the Owner; holds no private data.


class MetadataDrift(RuntimeError):
    """Git metadata is not explained by the recorded operations."""

    owner_message = True  # Written for the Owner; holds no private data.

    def __init__(self, message: str, paths: Sequence[str] = ()):
        super().__init__(message)
        self.paths = tuple(paths)


class EntryStatus(str, Enum):
    STABLE_EXPECTED = "STABLE_EXPECTED"
    OPERATION_IN_FLIGHT = "OPERATION_IN_FLIGHT"
    OPERATION_COMPLETED = "OPERATION_COMPLETED"
    INTERRUPTED_ARTIFACT = "INTERRUPTED_ARTIFACT"
    UNEXPECTED = "UNEXPECTED"


class OwnerClass(str, Enum):
    GIT_STABLE = "GIT_STABLE"
    GIT_TEMPORARY = "GIT_TEMPORARY"
    BRIDGE = "BRIDGE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class MetadataEntry:
    relative_path: str
    metadata_category: str
    owner_class: OwnerClass
    filesystem_object_type: str
    file_identity: str
    volume_identity: str
    generation: str
    size: int
    content_digest: str | None
    semantic_validation_result: str = "NOT_CHECKED"
    lifecycle_state: str = ""
    operation_id: str = ""
    permitted_mutation_scope: str = "NONE"

    def same_file(self, other: "MetadataEntry") -> bool:
        return (self.file_identity, self.volume_identity, self.generation,
                self.filesystem_object_type, self.content_digest) == (
                    other.file_identity, other.volume_identity, other.generation,
                    other.filesystem_object_type, other.content_digest)


Inventory = Mapping[str, MetadataEntry]


@dataclass(frozen=True)
class MetadataOperation:
    """What one recorded operation may change, as full-match path patterns."""

    name: str
    mutable: tuple[str, ...] = ()
    transient: tuple[str, ...] = ()

    def permits(self, path: str) -> bool:
        return any(re.fullmatch(pattern, path) for pattern in self.mutable)

    def permits_transient(self, path: str) -> bool:
        return any(re.fullmatch(pattern, path) for pattern in self.transient)


READ_ONLY = MetadataOperation("READ_ONLY")
CLONE = MetadataOperation(
    "CLONE",
    mutable=(r"HEAD", r"config", r"refs(/.*)?", r"objects(/.*)?"),
    transient=(r"HEAD\.lock", r"config\.lock", r"refs/.*\.lock", r"packed-refs\.lock",
               r"objects/(.*/)?tmp_(obj|pack|idx)_[^/]+", r"objects/pack/pack-[0-9a-f]+\.keep"))
CREATE_BRANCH = MetadataOperation(
    "CREATE_BRANCH",
    mutable=(r"refs/heads(/.*)?", r"refs/bridge(/.*)?", r"logs(/.*)?"),
    transient=(r"HEAD\.lock", r"refs/.*\.lock", r"packed-refs\.lock", r"packed-refs\.new"))
POPULATE_INDEX = MetadataOperation(
    "POPULATE_INDEX", mutable=(r"index",), transient=(r"index\.lock",))
WRITE_CONFIG = MetadataOperation(
    "WRITE_CONFIG", mutable=(r"config",), transient=(r"config\.lock",))
INSTALL_MARKER = MetadataOperation(
    "INSTALL_MARKER",
    mutable=(r"bridge-meta", r"bridge-meta/patch-candidate", re.escape(MARKER_PATH)),
    transient=(r"bridge-meta/patch-candidate/\.marker-[0-9a-f]{32}\.tmp",))

_FORBIDDEN = {
    "FETCH_HEAD", "ORIG_HEAD", "MERGE_HEAD", "REBASE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD",
    "BISECT_LOG", "AUTO_MERGE", "shallow", "gitdir", "commondir",
    "objects/info/alternates", "objects/info/http-alternates",
}
_FORBIDDEN_TREES = ("sequencer", "rebase-merge", "rebase-apply", "worktrees", "modules", "reftable",
                    "objects/info/commit-graphs")
_FORBIDDEN_SUFFIXES = (".keep", ".promisor", ".mtimes", ".bitmap", ".rev", ".graph")


def classify(path: str) -> tuple[str, OwnerClass]:
    """Name an entry's category. A category is not an acceptance decision."""
    name = path.rsplit("/", 1)[-1]
    if path.startswith("bridge-meta"):
        return "BRIDGE_METADATA", OwnerClass.BRIDGE
    if (path in _FORBIDDEN or any(path == t or path.startswith(t + "/") for t in _FORBIDDEN_TREES)):
        return "GIT_OPERATION_STATE", OwnerClass.UNKNOWN
    if name.endswith(".lock"):
        return "GIT_LOCK", OwnerClass.GIT_TEMPORARY
    if path.startswith("objects/") and name.startswith("tmp_"):
        return "OBJECT_TEMPORARY", OwnerClass.GIT_TEMPORARY
    if path in {"HEAD", "config", "description"}:
        return "REPOSITORY_IDENTITY", OwnerClass.GIT_STABLE
    if path == "index" or path.startswith("sharedindex."):
        return "INDEX", OwnerClass.GIT_STABLE
    if path == "packed-refs" or path == "refs" or path.startswith("refs/"):
        return "REFERENCES", OwnerClass.GIT_STABLE
    if path == "logs" or path.startswith("logs/"):
        return "REFLOGS", OwnerClass.GIT_STABLE
    if path == "objects" or path.startswith("objects/"):
        return "OBJECT_DATABASE", OwnerClass.GIT_STABLE
    if path == "info" or path.startswith("info/"):
        return "REPOSITORY_INFORMATION", OwnerClass.GIT_STABLE
    return "UNCLASSIFIED", OwnerClass.UNKNOWN


def take_inventory(git_dir: SafeDirectory, *, state: str = "", operation_id: str = ""
                   ) -> dict[str, MetadataEntry]:
    """Enumerate the complete Git directory without following any redirect."""
    entries: dict[str, MetadataEntry] = {}

    def record(path: str, identity: FileIdentity, digest: str | None) -> None:
        category, owner = classify(path)
        entries[path] = MetadataEntry(
            path, category, owner, identity.kind, identity.file_id,
            stable_identity(identity)["volume_id"],
            identity.generation, identity.size if digest is not None else 0, digest,
            lifecycle_state=state, operation_id=operation_id)

    def walk(directory: SafeDirectory, prefix: str) -> None:
        for name in directory.list_names():
            path = prefix + name
            try:
                info = os.lstat(os.path.join(directory.path_hint, name))
                if stat.S_ISDIR(info.st_mode):
                    # The handle-relative open rejects links, junctions and mounts.
                    with directory.open_directory(name) as child:
                        record(path, child.identity, None)
                        walk(child, path + "/")
                else:
                    with directory.open_file(name) as file:
                        record(path, file.identity, file.sha256())
            except (FilesystemError, OSError) as error:
                raise MetadataDrift(
                    f"Git metadata entry {path!r} cannot be verified ({type(error).__name__}).",
                    (path,)) from error

    walk(git_dir, "")
    return entries


def inventory_digest(entries: Inventory) -> str:
    return sha256_bytes(canonical_json([
        [e.relative_path, e.filesystem_object_type, e.file_identity, e.volume_identity,
         e.generation, e.content_digest] for _, e in sorted(entries.items())]))


def entry_status(path: str, *, before: MetadataEntry | None, after: MetadataEntry | None,
                 operation: MetadataOperation, active: bool) -> EntryStatus:
    """Classify one entry against the pre-operation snapshot and its operation.

    ``active`` means that the recorded process itself was positively observed to
    be running. A process that is merely assumed to run is not active.
    """
    if before is not None and after is not None and before.same_file(after):
        return EntryStatus.STABLE_EXPECTED
    entry = after or before
    if entry.owner_class is OwnerClass.GIT_TEMPORARY or operation.permits_transient(path):
        if not operation.permits_transient(path):
            return EntryStatus.UNEXPECTED
        return EntryStatus.OPERATION_IN_FLIGHT if active else EntryStatus.INTERRUPTED_ARTIFACT
    if not operation.permits(path):
        return EntryStatus.UNEXPECTED
    return EntryStatus.OPERATION_IN_FLIGHT if active else EntryStatus.OPERATION_COMPLETED


def compare_inventories(before: Inventory, after: Inventory, operation: MetadataOperation,
                        *, active: bool = False) -> dict[str, EntryStatus]:
    return {path: entry_status(path, before=before.get(path), after=after.get(path),
                               operation=operation, active=active)
            for path in sorted(before.keys() | after.keys())}


def require_reconciled(before: Inventory, after: Inventory, operation: MetadataOperation) -> None:
    """Accept only stable entries and completed effects of the ended operation."""
    problems = {path: status for path, status in compare_inventories(before, after, operation).items()
                if status not in {EntryStatus.STABLE_EXPECTED, EntryStatus.OPERATION_COMPLETED}}
    if problems:
        raise MetadataDrift(
            f"Unexplained Git metadata after {operation.name}: "
            + ", ".join(f"{path} ({status.value})" for path, status in problems.items()), problems)


# ------------------------------------------------------------------ stable semantics


@dataclass(frozen=True)
class MetadataExpectation:
    """The exact logical metadata that a pre-handoff Candidate must have."""

    head: str
    refs: Mapping[str, str]
    reflogs: Mapping[str, tuple[tuple[str, str], ...]] = field(default_factory=dict)
    index_present: bool = False
    marker: Mapping[str, object] | None = None  # {"sha256": ..., "identity": {...}}


def _read(git_dir: SafeDirectory, path: str) -> bytes:
    parts = path.split("/")
    opened: list[SafeDirectory] = []
    current = git_dir
    try:
        for part in parts[:-1]:
            current = current.open_directory(part)
            opened.append(current)
        with current.open_file(parts[-1]) as file:
            return file.read_all(MAX_SMALL_FILE)
    finally:
        for directory in reversed(opened):
            directory.close()


def effective_references(git_dir: SafeDirectory, entries: Inventory) -> dict[str, str]:
    """Return loose references layered over packed ones, as Git resolves them."""
    refs: dict[str, str] = {}
    if "packed-refs" in entries:
        for line in _read(git_dir, "packed-refs").decode("ascii").splitlines():
            if line.startswith(("#", "^")):
                continue
            match = re.fullmatch(r"([0-9a-f]{40}|[0-9a-f]{64}) (refs/\S+)", line)
            if not match:
                raise MetadataDrift("packed-refs has an unsupported entry.", ("packed-refs",))
            refs[match[2]] = match[1]
    for path, entry in entries.items():
        if path.startswith("refs/") and entry.filesystem_object_type == "file":
            value = _read(git_dir, path).decode("ascii", "replace")
            if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\n", value):
                raise MetadataDrift(f"Reference {path!r} is not one object ID.", (path,))
            refs[path] = value.strip()
    return refs


def _reflog_transitions(raw: bytes) -> tuple[tuple[str, str], ...]:
    result = []
    for line in raw.decode("utf-8", "replace").splitlines():
        match = re.match(r"([0-9a-f]{40}|[0-9a-f]{64}) ([0-9a-f]{40}|[0-9a-f]{64}) .*<.*> \d+ [+-]\d{4}", line)
        if not match:
            raise MetadataDrift("A reflog has an unsupported entry.")
        result.append((match[1], match[2]))
    return tuple(result)


def validate_stable(git_dir: SafeDirectory, entries: Inventory, expected: MetadataExpectation
                    ) -> dict[str, MetadataEntry]:
    """Validate every entry of a quiescent pre-handoff Git directory."""
    problems: list[str] = []
    ref_dirs = {"refs", "refs/heads", "refs/tags", "refs/bridge", "refs/bridge/pins"}
    log_dirs = {"logs", "logs/refs", "logs/refs/heads"}
    for ref in expected.refs:
        parts = ref.split("/")
        ref_dirs.update("/".join(parts[:n]) for n in range(1, len(parts)))
    for log in expected.reflogs:
        parts = log.split("/")
        log_dirs.update("/".join(["logs", *parts[:n]]) for n in range(1, len(parts)))
    packs: dict[str, set[str]] = {}
    for path, entry in entries.items():
        directory = entry.filesystem_object_type == "directory"
        accepted = False
        if entry.owner_class is OwnerClass.GIT_STABLE:
            pack = re.fullmatch(r"objects/pack/(pack-(?:[0-9a-f]{40}|[0-9a-f]{64}))\.(pack|idx)", path)
            if directory:
                accepted = (path in ref_dirs or (path in log_dirs and bool(expected.reflogs))
                            or bool(re.fullmatch(r"objects(?:/(?:info|pack|[0-9a-f]{2}))?", path)))
            elif path in {"HEAD", "config"}:
                accepted = True
            elif path == "index":
                accepted = expected.index_present
            elif path == "packed-refs":
                accepted = True  # Its effective references are compared below.
            elif path.startswith("refs/"):
                accepted = path in expected.refs
            elif path.startswith("logs/"):
                accepted = path[5:] in expected.reflogs
            elif pack:
                packs.setdefault(pack[1], set()).add(pack[2])
                accepted = True
            else:
                accepted = bool(re.fullmatch(r"objects/[0-9a-f]{2}/(?:[0-9a-f]{38}|[0-9a-f]{62})", path))
        elif entry.owner_class is OwnerClass.BRIDGE and expected.marker is not None:
            accepted = (path == MARKER_PATH if not directory
                        else path in {"bridge-meta", "bridge-meta/patch-candidate"})
        if path.endswith(_FORBIDDEN_SUFFIXES):
            accepted = False
        if not accepted:
            problems.append(path)
    problems += [f"objects/pack/{name}" for name, kinds in packs.items() if kinds != {"pack", "idx"}]
    if problems:
        raise MetadataDrift("Unexpected Git metadata: " + ", ".join(sorted(problems)), sorted(problems))
    required = {"HEAD", "config", "objects", "refs"} | ({"index"} if expected.index_present else set())
    required |= {MARKER_PATH} if expected.marker is not None else set()
    missing = sorted(required - entries.keys())
    if missing:
        raise MetadataDrift("Missing Git metadata: " + ", ".join(missing), missing)
    if _read(git_dir, "HEAD") != f"ref: {expected.head}\n".encode("ascii"):
        raise MetadataDrift("HEAD does not name the expected Candidate branch.", ("HEAD",))
    if effective_references(git_dir, entries) != dict(expected.refs):
        raise MetadataDrift("The effective reference set differs from the recorded set.", ("refs",))
    for log, transitions in expected.reflogs.items():
        path = "logs/" + log
        if path not in entries or _reflog_transitions(_read(git_dir, path)) != tuple(transitions):
            raise MetadataDrift(f"Reflog {log!r} differs from the recorded transitions.", (path,))
    if expected.marker is not None:
        entry = entries[MARKER_PATH]
        identity = expected.marker["identity"]
        if (entry.content_digest != expected.marker["sha256"]
                or entry.file_identity != identity["file_id"]
                or entry.generation != identity["generation"]):
            raise MetadataDrift("The handoff marker differs from its durable record.", (MARKER_PATH,))
    return {path: MetadataEntry(**{**asdict(entry), "owner_class": entry.owner_class,
                                   "semantic_validation_result": "VALID"})
            for path, entry in entries.items()}


_CONFIG_KEYS = {
    "core.repositoryformatversion": r"[01]", "core.filemode": r"true|false", "core.bare": r"false",
    "core.logallrefupdates": r"true", "core.ignorecase": r"true|false", "core.symlinks": r"true|false",
    "core.precomposeunicode": r"true|false", "extensions.objectformat": r"sha1|sha256",
    "extensions.refstorage": r"files",
}


def validate_config(runtime: GitRuntime, root: Path, remote: Mapping[str, str]) -> None:
    """Accept only the initial configuration and the exact recorded origin."""
    expected_remote: dict[str, str] = {}
    if remote.get("fetch_url"):
        expected_remote = {"remote.origin.url": remote["fetch_url"],
                           "remote.origin.fetch": "+refs/heads/*:refs/remotes/origin/*"}
        if remote.get("push_url"):
            expected_remote["remote.origin.pushurl"] = remote["push_url"]
    found_remote: dict[str, str] = {}
    for entry in runtime.inspect_effective_configuration(cwd=root):
        if entry.scope == "command":
            continue
        key = entry.key.lower()
        if entry.scope != "local":
            raise MetadataDrift(f"Git configuration has an unexpected {entry.scope} scope.", ("config",))
        if key in expected_remote and key not in found_remote:
            found_remote[key] = entry.value
        elif key not in _CONFIG_KEYS or not re.fullmatch(_CONFIG_KEYS[key], str(entry.value).lower()):
            raise MetadataDrift(f"Git configuration key {entry.key!r} is not permitted.", ("config",))
    if found_remote != expected_remote:
        raise MetadataDrift("The Candidate origin differs from the recorded policy.", ("config",))


# ------------------------------------------------------------------ recorded operations


def last_operation_completion(journal: JournalStore) -> str:
    """Say whether the newest recorded operation has ended: ENDED, ACTIVE, UNKNOWN."""
    records = journal.records()
    start = next((i for i in range(len(records) - 1, -1, -1)
                  if records[i].kind == "GIT_OPERATION_INTENT"), None)
    if start is None:
        return "ENDED"
    for record in records[start:]:
        if (record.kind == "GIT_OPERATION_COMPLETED"
                or record.kind == "GIT_OPERATION_FAILED"
                and (not record.data["launched"] or record.data["process_tree_drained"] is True)):
            return "ENDED"
    process = {r.data["record"]: r.data["fields"] for r in records[start:] if r.kind == "GIT_PROCESS"}
    if os.name == "nt":
        from windows_runtime import recorded_completion
    else:
        from linux_runtime import recorded_completion
    return recorded_completion(process)


def last_operation_id(journal: JournalStore) -> str:
    """Return the newest recorded Git operation ID for reports."""
    return next((str(r.data["operation_id"]) for r in reversed(journal.records())
                 if r.kind in {"GIT_OPERATION_COMPLETED", "GIT_OPERATION_FAILED"}
                 and r.data["operation_id"]), "")


def run_recorded(journal: JournalStore, runtime: GitRuntime, operation: str, args: Sequence[str], *,
                 cwd: Path, profile: str, input_data: bytes | None = None,
                 repository_environment: RepositoryEnvironment = RepositoryEnvironment(),
                 repository_context=None, inventory_before: Inventory | None = None,
                 timeout_seconds: float | None = None, runner=None, lock=None):
    """Run one Git operation with durable intent, lifecycle and outcome evidence.

    ``runner`` is an optional bounded executor such as GitMutationLease.execute.
    ``lock`` is the held repository lock when the operation changes the Owner's repository.
    The operation counts as complete only when its whole process tree is proven
    to have ended; an exit code is never enough.
    """
    journal.append("GIT_OPERATION_INTENT", {
        "operation": operation, "profile": profile, "cwd": str(cwd),
        "arguments_sha256": sha256_bytes(canonical_json(list(args))),
        "input_sha256": sha256_bytes(input_data) if input_data is not None else None,
        "git_executable": runtime.executable, "git_version": runtime.git_version,
        "metadata_policy_id": METADATA_POLICY_ID,
        "inventory_before_sha256": (inventory_digest(inventory_before)
                                    if inventory_before is not None else None),
    })

    def observe(name: str, fields: dict[str, object]) -> None:
        if lock is not None:
            lock.observe(name, fields)
        journal.append("GIT_PROCESS", {"operation": operation, "record": name, "fields": fields})

    options = dict(cwd=cwd, profile=profile, input_data=input_data,
                   repository_environment=repository_environment,
                   repository_context=repository_context, timeout_seconds=timeout_seconds,
                   lifecycle_observer=observe)
    try:
        result = (runner(args, **options) if runner is not None else runtime.execute(args, **options))
    except GitRuntimeError as error:
        record = error.record
        drained = record.process_tree_drained if record is not None else None
        launched = record is not None and any(
            name == "ROOT_RESUMED" for name, _ in record.containment_records)
        journal.append("GIT_OPERATION_FAILED", {
            "operation": operation, "launched": launched, "process_tree_drained": drained,
            "operation_id": record.operation_id if record is not None else None,
            "exit_code": record.exit_code if record is not None else None,
            "failure_kind": record.failure_kind if record is not None else "rejected"})
        if launched and drained is not True:
            raise GitEffectUnproven(
                f"{operation} has no proven process completion; its effect is not final.") from error
        raise
    if result.record.process_tree_drained is not True:
        raise GitEffectUnproven(f"{operation} has no proven process completion.")
    journal.append("GIT_OPERATION_COMPLETED", {
        "operation": operation, "operation_id": result.record.operation_id,
        "exit_code": result.record.exit_code, "process_tree_drained": True,
        "stdout_sha256": sha256_bytes(result.stdout)})
    return result

