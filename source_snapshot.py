"""Immutable Source identity, temporary pin and self-contained Source bundle.

A Candidate source is one exact commit and tree. The branch name is provenance
only and is never resolved again. The bundle carries the complete history of
the pinned commit, so later branch changes or garbage collection in the Owner's
repository cannot affect a Patch Candidate. The Owner's files, index and
branches are never changed; the only temporary effect is one Bridge-owned pin
reference, removed only while it still names the exact recorded commit.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
from enum import Enum
import os
from pathlib import Path
import re
import secrets
import tempfile

import bridge
from bridge import Rejected
from filesystem import FileIdentity, FilesystemError, SafeDirectory, descriptor_identity
from git_metadata import GitEffectUnproven, last_operation_completion, run_recorded
from git_runtime import (
    PIN_PREFIX, GitRuntime, GitRuntimeError, PinnedGitDirectory, resolve_git_directory,
)
from journal_store import (
    CandidateStorage, JournalBusy, JournalError, JournalStore, identity_matches, stable_identity,
)

JOURNAL_TYPE = "SOURCE_SNAPSHOT"
BUNDLE_NAME = "source.bundle"
STAGED_BUNDLE_NAME = "source.bundle.partial"


class SnapshotStatus(str, Enum):
    """Recovered situation of a Source snapshot; not a Candidate state."""

    BUNDLE_READY = "BUNDLE_READY"
    NOT_PERSISTED = "NOT_PERSISTED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class PinStatus(str, Enum):
    """What the journal proves about the temporary pin reference."""

    SETTLED = "SETTLED"      # Never created, or proven to be gone.
    UNSETTLED = "UNSETTLED"  # It may still exist.
    CONFLICT = "CONFLICT"    # The name was used for another commit; Bridge leaves it.


class SnapshotReviewRequired(Rejected):
    """Recorded and actual Source evidence disagree; nothing was changed."""


@dataclass(frozen=True)
class RemotePolicy:
    """Remote metadata that a Candidate may reproduce without guessing."""

    fetch_url: str = ""
    push_url: str = ""
    omitted_reason: str = ""


@dataclass(frozen=True)
class SourceFacts:
    repository: Path
    identity: dict[str, object]
    git_common_dir: Path
    git_common_dir_identity: dict[str, str]
    object_format: str
    commit: str
    tree: str
    index: tuple[str, ...]
    paths: tuple[str, ...]
    remote: RemotePolicy
    ignored_caches: tuple[str, ...]
    ignored_files: tuple[str, ...]

    @property
    def repository_id(self) -> str:
        return bridge.digest(repr(sorted(self.git_common_dir_identity.items())).encode("utf-8"))

    @property
    def index_sha256(self) -> str:
        return bridge.digest("\0".join(self.index).encode("utf-8"))


@dataclass(frozen=True)
class SourceSnapshot:
    snapshot_id: str
    source_repository_id: str
    source_git_common_dir: str
    object_format: str
    source_ref: str
    source_commit: str
    source_tree: str
    source_remote: dict[str, str]
    dirty_state: str
    source_bundle_sha256: str
    bundle_path: str
    bundle_identity: dict[str, str]

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> "SourceSnapshot":
        try:
            return cls(**value)
        except TypeError as error:
            raise SnapshotReviewRequired("The recorded Source snapshot is incomplete.") from error


# ------------------------------------------------------------------ qualification


def remote_policy(repo: Path, runtime: GitRuntime) -> RemotePolicy:
    def values(key: str) -> list[str]:
        return bridge.nul(bridge.git(
            repo, "config", "--get-all", "--null", key, allowed=(0, 1), runtime=runtime))

    fetch, push = values("remote.origin.url"), values("remote.origin.pushurl")
    if not fetch:
        return RemotePolicy(omitted_reason="The source has no origin remote.")
    if len(fetch) != 1 or len(push) > 1:
        return RemotePolicy(omitted_reason="The source origin has more than one URL.")
    if not bridge.network_url(fetch[0]):
        return RemotePolicy(omitted_reason="The source origin is not a credential-free HTTPS or SSH URL.")
    if push and not bridge.network_url(push[0]):
        return RemotePolicy(omitted_reason="The source push URL is not a credential-free HTTPS or SSH URL.")
    return RemotePolicy(fetch[0], push[0] if push and push[0] != fetch[0] else "")


def _require_complete_object_store(repo: Path, common: Path, runtime: GitRuntime) -> None:
    for relative, reason in (
        ("shallow", "a shallow history"), ("objects/info/alternates", "an alternate object store"),
        ("objects/info/http-alternates", "an alternate object store"),
        ("info/grafts", "grafted history"), ("refs/replace", "replacement objects"),
        ("reftable", "an unsupported reference storage format"),
    ):
        path = common / relative
        if path.is_symlink() or path.is_file() or (path.is_dir() and any(path.iterdir())):
            raise Rejected(f"The source repository uses {reason}. Use an ordinary complete clone.")
    if any((common / "objects/pack").glob("*.promisor")):
        raise Rejected("The source repository is a partial clone. Use an ordinary complete clone.")
    for entry in runtime.inspect_effective_configuration(cwd=repo):
        key, value = entry.key.lower(), entry.value
        if (key == "extensions.partialclone" or re.fullmatch(r"remote\..*\.(promisor|partialclonefilter)", key)):
            raise Rejected("The source repository is a partial clone. Use an ordinary complete clone.")
        if key == "extensions.refstorage" and str(value).lower() != "files":
            raise Rejected("The source repository uses an unsupported reference storage format.")


def qualify_source(repo, runtime: GitRuntime, *, reject_ignored: bool = True) -> SourceFacts:
    """Read and qualify the exact clean committed Source without changing it."""
    repo = bridge.directory(repo)
    meta, index, paths = bridge.git_state(repo, clean=True, runtime=runtime)
    bridge.verify_index_bytes(repo, index, runtime=runtime)
    git_dir = resolve_git_directory(repo)
    common = bridge.common_directory(git_dir)
    _require_complete_object_store(repo, common, runtime)

    def read(*args: str) -> str:
        return bridge.git(repo, *args, runtime=runtime).decode("utf-8").strip()

    ignored = bridge.nul(bridge.git(
        repo, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z",
        runtime=runtime))
    base_dirs = {parent.as_posix().casefold() for path in paths for parent in Path(path).parents}
    caches = [path for path in ignored if bridge.new_junk(
        path + "x" if path.endswith("/") else path, base_dirs)]
    others = sorted(set(ignored) - set(caches))
    if others and reject_ignored:
        raise Rejected(
            "The source contains ignored local files that a Patch Candidate would not carry: "
            + ", ".join(others[:20]) + (", …" if len(others) > 20 else "")
            + ". Move them elsewhere or commit what the Candidate needs. Bridge changes nothing here.")
    with SafeDirectory.open(common) as directory:
        common_identity = stable_identity(directory.identity)
    return SourceFacts(
        repository=repo, identity=meta, git_common_dir=common,
        git_common_dir_identity=common_identity,
        object_format=read("rev-parse", "--show-object-format"),
        commit=meta["head"], tree=read("rev-parse", "--verify", "HEAD^{tree}"),
        index=index, paths=tuple(paths), remote=remote_policy(repo, runtime),
        ignored_caches=tuple(sorted(caches)), ignored_files=tuple(others))


# ------------------------------------------------------------------ held repository


@dataclass(frozen=True)
class HeldRepository:
    """The one Git common directory that a durable record identifies, kept open.

    The identity check, the lock, every reference read and every Git change use
    ``directory``. A repository that takes its path meanwhile is never touched.
    """

    directory: SafeDirectory
    git: PinnedGitDirectory

    def require_lock(self, lock: bridge.MutationLock) -> None:
        """Prove that a lock that was taken by path belongs to this repository."""
        try:
            with self.directory.open_file(bridge.LOCK_NAME) as file:
                same = file.identity.same_object(descriptor_identity(lock.descriptor))
        except FileNotFoundError:
            same = False
        if not same:
            raise Rejected("The repository was replaced after Bridge locked it. Nothing was changed.")


@contextmanager
def hold_repository(common: str | os.PathLike[str], identity: dict[str, str],
                    lock: bridge.MutationLock | None = None):
    """Open and identify a recorded Git common directory until the caller has finished.

    Linux works on the open directory, even if it is moved. On Windows no handle
    on the way to it shares delete access, so it cannot be moved or replaced.
    """
    common = Path(common)
    fixed = bridge.pinned(Path(common.anchor), common.parts[1:]) if os.name == "nt" else nullcontext()
    with fixed, SafeDirectory.open(common) as directory:
        if not identity_matches(identity, directory.identity):
            raise Rejected(f"The Git directory {common} is not the recorded one. The repository was replaced.")
        if os.path.lexists(directory.entry / "commondir"):  # Git would follow it.
            raise Rejected(f"The Git directory {common} refers to another repository.")
        held = HeldRepository(directory, PinnedGitDirectory(common, directory.entry))
        if lock is not None:
            held.require_lock(lock)
        yield held


# ------------------------------------------------------------------ pin and bundle


def pin_target(source: HeldRepository, snapshot_id: str, runtime: GitRuntime) -> str | None:
    """Return what the exact pin reference names now. None means proven absence."""
    ref = PIN_PREFIX + snapshot_id
    raw = bridge.git(source.git, "for-each-ref", "--format=%(refname) %(objectname) %(symref)", ref,
                     runtime=runtime)
    for line in raw.decode("utf-8").splitlines():
        name, oid, symref = line.split(" ", 2)
        if name == ref:
            return f"ref: {symref}" if symref else oid
    # Git skips a reference that it cannot read, but that reference still exists.
    if os.path.lexists(source.git.entry / ref) and not (source.git.entry / ref).is_dir():
        raise Rejected(f"Git cannot read the reference {ref}. It was left unchanged.")
    return None


def verify_bundle(path: Path, snapshot_id: str, commit: str, tree: str, object_format: str,
                  runtime: GitRuntime) -> None:
    """Prove in an empty repository that the bundle alone holds the complete Source."""
    pin = PIN_PREFIX + snapshot_id
    with tempfile.TemporaryDirectory() as temporary:
        empty = Path(temporary).resolve() / "check"
        empty.mkdir()

        def run(*args, profile):
            result = runtime.execute(args, cwd=empty, profile=profile)
            if result.record.process_tree_drained is not True:
                raise GitEffectUnproven("The bundle check has no proven completion.")
            return result.stdout.decode("utf-8").strip()

        try:
            run("init", "--quiet", "--template=", f"--object-format={object_format}",
                f"--initial-branch=bridge/bundle-check/{snapshot_id}", profile="candidate-init")
            run("bundle", "verify", "--quiet", str(path), profile="candidate-import")
            run(*import_command(path, pin), profile="candidate-import")
            refs = run("for-each-ref", "--format=%(refname) %(objectname)", profile="verify-read")
            found_commit = run("rev-parse", "--verify", commit + "^{commit}", profile="verify-read")
            found_tree = run("rev-parse", "--verify", commit + "^{tree}", profile="verify-read")
            run("fsck", "--full", "--strict", "--no-dangling", "--no-progress", profile="verify-read")
        except GitRuntimeError as error:
            raise Rejected("The Source bundle is not complete and independent: "
                           + bridge._runtime_git_failure("bundle", error)) from error
        if refs != f"{pin} {commit}" or found_commit != commit or found_tree != tree:
            raise Rejected("The Source bundle does not contain the exact pinned commit and tree.")


def import_command(bundle: Path, pin: str) -> tuple[str, ...]:
    return ("fetch", "--quiet", "--no-write-fetch-head", "--no-tags", "--no-auto-maintenance",
            "--no-recurse-submodules", "--no-show-forced-updates", str(bundle), f"{pin}:{pin}")


def _release_pin(journal: JournalStore, source: HeldRepository, snapshot_id: str, commit: str,
                 runtime: GitRuntime, lock: bridge.MutationLock) -> bool:
    """Delete only the exact recorded pin. A changed or missing pin is reported."""
    current = pin_target(source, snapshot_id, runtime)
    if current != commit:
        journal.append("PIN_CONFLICT", {"expected": commit, "actual": current})
        return False
    run_recorded(
        journal, runtime, "SOURCE_PIN_DELETE",
        ("update-ref", "--no-deref", "-d", PIN_PREFIX + snapshot_id, commit),
        cwd=source.git, profile="source-pin", lock=lock)
    if pin_target(source, snapshot_id, runtime) is not None:
        journal.append("PIN_CONFLICT", {"expected": None, "actual": "present"})
        return False
    journal.append("PIN_DELETED", {"commit": commit})
    return True


def create_snapshot(repo, storage: CandidateStorage, runtime: GitRuntime, *,
                    snapshot_id: str | None = None, facts: SourceFacts | None = None,
                    lock: bridge.MutationLock | None = None,
                    checkpoint=lambda stage: None) -> SourceSnapshot:
    """Create one durable, independently verified Source bundle.

    The repository lock covers the complete life of the pin reference.
    """
    repo = facts.repository if facts else bridge.directory(repo)
    with bridge.mutation_lock(repo, lock) as lock:
        return _create_snapshot(repo, storage, runtime, snapshot_id, facts, lock, checkpoint)


def _create_snapshot(repo, storage, runtime, snapshot_id, facts, lock, checkpoint) -> SourceSnapshot:
    first = facts or qualify_source(repo, runtime)
    repo = first.repository
    storage.require_separate(repo, first.git_common_dir)
    snapshot_id = snapshot_id or secrets.token_hex(8)
    pin = PIN_PREFIX + snapshot_id
    zero = "0" * len(first.commit)
    with hold_repository(first.git_common_dir, first.git_common_dir_identity, lock) as source, \
            storage.directory("snapshots") as parent, JournalStore.create(
            parent, JOURNAL_TYPE, snapshot_id, "SOURCE_QUALIFIED", {
                "repository": str(repo), "git_common_dir": str(first.git_common_dir),
                "git_common_dir_identity": first.git_common_dir_identity,
                "object_format": first.object_format, "ref": first.identity["branch"],
                "commit": first.commit, "tree": first.tree,
                "index_sha256": first.index_sha256, "remote": asdict(first.remote),
                "ignored_caches": list(first.ignored_caches),
            }, durability=storage.durability) as journal, journal.exclusive():
        checkpoint("qualified")
        run_recorded(journal, runtime, "SOURCE_PIN_CREATE",
                     ("update-ref", "--no-deref", pin, first.commit, zero),
                     cwd=source.git, profile="source-pin", lock=lock)
        checkpoint("pinned")
        if pin_target(source, snapshot_id, runtime) != first.commit:
            raise SnapshotReviewRequired("The Source pin does not name the captured commit.")
        journal.append("PIN_CREATED", {"commit": first.commit})
        try:
            if qualify_source(repo, runtime, reject_ignored=facts is None) != first:
                raise Rejected("The source repository changed during capture. Try again.")
            with storage.directory("bundles", snapshot_id) as directory:
                staged = Path(storage.root).resolve() / "bundles" / snapshot_id / STAGED_BUNDLE_NAME
                run_recorded(journal, runtime, "SOURCE_BUNDLE_CREATE",
                             ("bundle", "create", "--quiet", str(staged), pin),
                             cwd=source.git, profile="source-bundle")
                checkpoint("bundled")
                with directory.open_file(STAGED_BUNDLE_NAME, read_write=True) as file:
                    file.flush()
                    sha256, identity = file.sha256(), file.identity
                journal.append("BUNDLE_WRITTEN", {
                    "sha256": sha256, "identity": stable_identity(identity)})
                # No handle may stay open here: Git for Windows does not share delete access.
                verify_bundle(staged, snapshot_id, first.commit, first.tree,
                              first.object_format, runtime)
                with directory.open_file(
                        STAGED_BUNDLE_NAME, read_write=True, for_rename=True) as file:
                    if not file.identity.same_object(identity) or file.sha256() != sha256:
                        raise Rejected("The Source bundle changed during verification.")
                    directory.rename_no_replace(file, BUNDLE_NAME)
                directory.flush()
                checkpoint("renamed")
                snapshot = SourceSnapshot(
                    snapshot_id=snapshot_id,
                    source_repository_id=first.repository_id,
                    source_git_common_dir=str(first.git_common_dir),
                    object_format=first.object_format, source_ref=str(first.identity["branch"]),
                    source_commit=first.commit, source_tree=first.tree,
                    source_remote=asdict(first.remote), dirty_state="CLEAN",
                    source_bundle_sha256=sha256, bundle_path=str(staged.with_name(BUNDLE_NAME)),
                    bundle_identity=stable_identity(identity))
                revalidate_bundle(snapshot)
                journal.append("BUNDLE_PERSISTED", asdict(snapshot))
        except GitEffectUnproven:
            raise  # A Git process may still use the pin; leave it for recovery.
        except Exception:
            _release_pin(journal, source, snapshot_id, first.commit, runtime, lock)
            raise
        checkpoint("persisted")
        _release_pin(journal, source, snapshot_id, first.commit, runtime, lock)
        return snapshot


def revalidate_bundle(snapshot: SourceSnapshot) -> None:
    """Confirm the durable bundle's bytes and native identity before each use."""
    path = Path(snapshot.bundle_path)
    try:
        with SafeDirectory.open(path.parent) as directory, directory.open_file(path.name) as file:
            valid = (identity_matches(snapshot.bundle_identity, file.identity)
                     and file.sha256() == snapshot.source_bundle_sha256)
    except (FilesystemError, OSError) as error:
        raise SnapshotReviewRequired("The Source bundle is missing or unreadable.") from error
    if not valid:
        raise SnapshotReviewRequired("The Source bundle differs from its durable record.")


def list_snapshots(storage: CandidateStorage) -> tuple[str, ...]:
    if not storage.path("snapshots").is_dir():
        return ()
    with storage.directory("snapshots") as directory:
        return tuple(directory.list_names())


def _pin_status(records) -> PinStatus:
    kinds = {record.kind for record in records}
    if "PIN_CONFLICT" in kinds:
        return PinStatus.CONFLICT
    if kinds & {"PIN_DELETED", "PIN_ABSENT"} or "GIT_OPERATION_INTENT" not in kinds:
        return PinStatus.SETTLED
    return PinStatus.UNSETTLED


def pin_status(storage: CandidateStorage, snapshot_id: str) -> tuple[PinStatus, str]:
    """Return the recorded end of one pin and the repository that held it."""
    with storage.directory("snapshots") as parent, JournalStore.open(
            parent, JOURNAL_TYPE, snapshot_id, durability=storage.durability) as journal:
        records = journal.records()
        return _pin_status(records), str(records[0].data["repository"])


def _settle_pin(journal: JournalStore, snapshot_id: str, runtime: GitRuntime) -> None:
    """Remove one orphaned pin. Any doubt leaves the pin and its record unchanged.

    The pin is an orphan only when nothing else holds the repository lock, no
    recorded Git process remains, and it still names the exact recorded commit.
    Each of these facts is about the one recorded repository, which stays open
    from the identity check to the last record.
    """
    record = journal.records()[0].data
    common = Path(record["git_common_dir"])
    try:
        # The common directory remains even if the captured worktree was removed.
        with hold_repository(common, record["git_common_dir_identity"]) as source, \
                bridge.common_lock(common, source.git.entry) as lock, journal.exclusive():
            if (_pin_status(journal.records()) is not PinStatus.UNSETTLED
                    or last_operation_completion(journal) != "ENDED"):
                return
            if pin_target(source, snapshot_id, runtime) is None:
                journal.append("PIN_ABSENT", {})
            else:
                _release_pin(journal, source, snapshot_id, record["commit"], runtime, lock)
    except bridge.Busy:
        raise
    except (Rejected, GitRuntimeError, FilesystemError, OSError):
        return


def recover_snapshot(storage: CandidateStorage, snapshot_id: str, runtime: GitRuntime
                     ) -> tuple[SnapshotStatus, SourceSnapshot | None]:
    """Reconcile an interrupted snapshot from durable evidence only.

    A complete bundle is reused after revalidation. Partial files stay in place.
    A running operation is reported as busy, never as damaged evidence.
    """
    with storage.directory("snapshots") as parent:
        try:
            journal = JournalStore.open(parent, JOURNAL_TYPE, snapshot_id,
                                        durability=storage.durability)
        except JournalBusy as error:
            raise bridge.Busy(bridge.BUSY) from error
        except (JournalError, FilesystemError):
            return SnapshotStatus.REVIEW_REQUIRED, None
        with journal:
            try:
                persisted = next((record.data for record in journal.records()
                                  if record.kind == "BUNDLE_PERSISTED"), None)
                snapshot = None
                if persisted is not None:
                    try:
                        snapshot = SourceSnapshot.from_dict(persisted)
                        revalidate_bundle(snapshot)
                    except SnapshotReviewRequired:
                        return SnapshotStatus.REVIEW_REQUIRED, None
                if _pin_status(journal.records()) is PinStatus.UNSETTLED:
                    _settle_pin(journal, snapshot_id, runtime)
                if snapshot is not None:
                    # The bundle never depends on the source; at most the pin is left.
                    return SnapshotStatus.BUNDLE_READY, snapshot
                settled = _pin_status(journal.records()) is PinStatus.SETTLED
                return (SnapshotStatus.NOT_PERSISTED if settled else SnapshotStatus.REVIEW_REQUIRED), None
            except JournalBusy as error:
                raise bridge.Busy(bridge.BUSY) from error
