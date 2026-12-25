"""Mission Candidate: an automatically registered linked worktree for main/master.

The Owner's checkout, index and protected branch stay untouched. The durable
REGISTERING record precedes the first Git effect; from then on Bridge never
removes, prunes, resets or reuses anything automatically. This lifecycle uses
candidate_registry only and shares no state with Patch Candidates.
"""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, replace
import os
from pathlib import Path
import re
import secrets

import bridge
from bridge import Rejected
from candidate_registry import (
    CandidateRegistry, CandidateRegistryError, CandidateRemoved, CandidateSnapshot, CandidateState,
    LeaseEffect, LeaseReconciliation, ProcessCompletion, RegistryRecoveryRequired,
)
from filesystem import FilesystemError, SafeDirectory, atomic_write_no_replace, sha256_bytes
from git_metadata import GitEffectUnproven, last_operation_completion, last_operation_id, run_recorded
from git_runtime import MISSION_BRANCH_PREFIX, GitRuntime, GitRuntimeError, resolve_git_directory
from journal_store import CandidateStorage, JournalError, JournalStore, stable_identity
from source_snapshot import HeldRepository, SourceFacts, hold_repository, qualify_source

OPERATION_JOURNAL = "MISSION_OPERATION"
REGISTRATION_SECONDS = 600.0
APPLY_SECONDS = 3600.0
_CANDIDATE_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\Z")
S = CandidateState


class MissionCandidateStopped(Rejected):
    """The Candidate needs review. The source and all Candidate data are preserved."""

    def __init__(self, message: str, *, candidate_id: str, state: CandidateState, path: Path):
        super().__init__(message)
        self.candidate_id = candidate_id
        self.state = state
        self.path = path


@dataclass(frozen=True)
class MissionReport:
    candidate_id: str
    state: CandidateState
    path: Path
    branch: str
    commit_message: str
    review_required: tuple[str, ...] = ()
    reconstructed: bool = False
    operation_id: str = ""
    removed: bool = False  # The folder is gone, so nothing is left to recover.
    cleaned: bool = False  # CLEANUP_PENDING was recorded, and the cleanup has finished since.

    @property
    def consumable(self) -> bool:
        """Only a finished and verified Candidate may be offered for a commit."""
        return (self.state in {S.READY_FOR_OWNER_REVIEW, S.OWNER_OWNED} and not self.review_required
                and not self.removed)

    @property
    def unfinished(self) -> bool:
        """Another recovery attempt may still change something."""
        return (self.state in {S.REGISTERING, S.REGISTERED, S.APPLYING, S.CLEANUP_PENDING}
                and not self.removed and not self.cleaned)

    def summary(self) -> str:
        text = "Mission Candidate folder was removed or moved. Bridge changes nothing." if self.removed else (
            "Mission Candidate was applied and verified, and its cleanup has finished. Review its changes "
            "in GitHub Desktop, then commit them there.") if self.cleaned else {
            S.READY_FOR_OWNER_REVIEW: "Mission Candidate ready for your review. Your main checkout is unchanged.",
            S.OWNER_OWNED: "You own this Mission Candidate. Bridge will not change it.",
            S.REVIEW_REQUIRED: "Mission Candidate requires review. Everything is preserved.",
            S.CLEANUP_PENDING: "Mission Candidate has recovery or cleanup pending. Everything is preserved. "
                               "Close other programs that use its folder, then choose Recover Candidates.",
            S.CREATION_FAILED: "Mission Candidate was not created. No Git change was made.",
        }.get(self.state, "Mission Candidate is incomplete. Everything is preserved.")
        lines = [text, f"Candidate {self.candidate_id} · {self.state.value}", f"Folder {self.path}",
                 f"Branch {self.branch}"]
        if self.operation_id:
            lines.append(f"Last operation {self.operation_id}")
        if self.cleaned:
            lines.append(f"Suggested commit message: {self.commit_message}")
        return "\n".join(lines + [f"Review required: {reason}" for reason in self.review_required])


def _branch_ref(candidate_id: str) -> str:
    return "refs/heads/" + MISSION_BRANCH_PREFIX + candidate_id


class _Mission:
    """The paths, registry and operation journal of one Mission Candidate."""

    def __init__(self, storage: CandidateStorage, runtime: GitRuntime, candidate_id: str,
                 checkpoint=lambda stage: None):
        self.storage = storage
        self.runtime = runtime
        self.candidate_id = candidate_id
        self.checkpoint = checkpoint
        self.root = storage.root.resolve()
        self.path = self.root / "mission" / "worktrees" / candidate_id
        self.registry: CandidateRegistry | None = None
        self.journal: JournalStore | None = None
        self.lock: bridge.MutationLock | None = None  # Held for every repository change.
        self.source: HeldRepository | None = None  # The recorded repository, held from the identity check on.

    def create(self, request: dict[str, object], mission: bytes) -> None:
        with self.storage.directory("mission", "missions") as directory:
            atomic_write_no_replace(directory, self.candidate_id + ".zip", mission)
        with self.storage.directory("mission", "registry"):
            pass
        self.registry = CandidateRegistry.create(
            self.root / "mission" / "registry", self.candidate_id, request=request,
            durability=self.storage.durability)
        with self.storage.directory("mission", "operations") as parent:
            self.journal = JournalStore.create(
                parent, OPERATION_JOURNAL, self.candidate_id, "OPENED",
                {"registry_generation": self.registry.generation_id},
                durability=self.storage.durability)

    def open(self) -> None:
        self.registry = CandidateRegistry.open(
            self.root / "mission" / "registry", self.candidate_id, durability=self.storage.durability)
        self.open_journal()

    def open_journal(self) -> None:
        try:
            with self.storage.directory("mission", "operations") as parent:
                self.journal = JournalStore.open(parent, OPERATION_JOURNAL, self.candidate_id,
                                                 durability=self.storage.durability)
        except (JournalError, FilesystemError, OSError):
            if self.registry.current().cleanup_prohibited:
                raise
            return  # Creation ended before the journal existed, so no Git step can have begun.
        if self.journal.records()[0].data != {"registry_generation": self.registry.generation_id}:
            raise RegistryRecoveryRequired("The operation journal belongs to another Candidate generation.")

    def close(self) -> None:
        for item in (self.journal, self.registry):
            if item is not None:
                item.close()

    # ------------------------------------------------------------------ inspection

    def references(self) -> dict[str, str]:
        raw = bridge.git(self.source.git, "for-each-ref", "--format=%(refname) %(objectname)", runtime=self.runtime)
        return dict(line.split(" ", 1) for line in raw.decode("utf-8").splitlines())

    def registrations(self) -> dict[str, dict[str, str]]:
        """Read every worktree registration, including foreign and locked ones."""
        found: dict[str, dict[str, str]] = {}
        if not os.path.lexists(self.source.git.entry / "worktrees"):
            return found
        with self.source.directory.open_directory("worktrees") as directory:
            for name in directory.list_names():
                with directory.open_directory(name) as entry:
                    record = {"identity": stable_identity(entry.identity)["file_id"]}
                    names = entry.list_names()
                    for item in ("gitdir", "commondir", "HEAD", "locked"):
                        if item in names:
                            with entry.open_file(item) as file:
                                record[item] = file.read_all(65536).decode("utf-8", "replace").strip()
                    found[name] = record
        return found

    def owner_fingerprint(self, facts: SourceFacts) -> dict[str, object]:
        return {"branch": facts.identity["branch"], "head": facts.commit, "tree": facts.tree,
                "index_sha256": facts.index_sha256}

    def inspect_effect(self, common: Path, commit: str, before: dict[str, dict[str, str]]
                       ) -> tuple[LeaseEffect, dict[str, object]]:
        """Read-only comparison of the held repository with the recorded intent."""
        ref = _branch_ref(self.candidate_id)
        references, registrations = self.references(), self.registrations()
        with SafeDirectory.open(self.path) as directory:
            names = directory.list_names()
        lock = self.source.git.entry / (ref + ".lock")
        others = {n: r for n, r in registrations.items() if n != self.candidate_id}
        evidence = {
            "branch_oid": references.get(ref), "registration": self.candidate_id in registrations,
            "path_empty": not names, "reference_lock": os.path.lexists(lock),
            "foreign_registrations_unchanged": others == before}
        if (evidence["branch_oid"] is None and not evidence["registration"] and not names
                and not evidence["reference_lock"]):
            return LeaseEffect.NO_EFFECT, evidence
        try:
            self.verify_registration(common, commit, before)
        except (Rejected, FilesystemError, OSError, ValueError) as error:
            evidence["reason"] = bridge.failure_detail(error)
            return LeaseEffect.PARTIAL, evidence
        completed = any(r.kind == "GIT_OPERATION_COMPLETED"
                        and r.data["operation"] == "WORKTREE_REGISTRATION"
                        for r in self.journal.records())
        evidence["durable_success"] = completed
        return (LeaseEffect.COMPLETE if completed else LeaseEffect.AMBIGUOUS), evidence

    def verify_registration(self, common: Path, commit: str,
                            before: dict[str, dict[str, str]]) -> dict[str, object]:
        """Prove every recorded postcondition of the linked worktree."""
        ref = _branch_ref(self.candidate_id)
        registrations = self.registrations()
        mine = registrations.pop(self.candidate_id, None)
        git_dir = resolve_git_directory(self.path)
        marker = self.path / ".git"
        checks = {
            "branch": self.references().get(ref) == commit,
            "registration": mine is not None and Path(mine.get("gitdir", "")).resolve() == marker,
            "head": mine is not None and mine.get("HEAD") == "ref: " + ref,
            "git_directory": git_dir == (common / "worktrees" / self.candidate_id).resolve(),
            "foreign_registrations": registrations == before,
            "not_locked": mine is not None and "locked" not in mine,
        }
        meta, index, paths = bridge.git_state(self.path, clean=True, runtime=self.runtime)
        bridge.verify_index_bytes(self.path, index, runtime=self.runtime)
        checks["commit"] = meta["head"] == commit
        checks["worktree_branch"] = "refs/heads/" + meta["branch"] == ref
        failed = sorted(name for name, valid in checks.items() if not valid)
        if failed:
            raise Rejected("Worktree registration postconditions failed: " + ", ".join(failed))
        with SafeDirectory.open(git_dir) as directory:
            identity = stable_identity(directory.identity)
        return {"git_directory_identity": identity, "index_sha256": bridge.digest(
            "\0".join(index).encode("utf-8")), "file_count": len(paths)}

    # ------------------------------------------------------------------ lifecycle

    def begin_registration(self, facts: SourceFacts) -> None:
        """Persist the complete REGISTERING intent. No Git effect exists yet."""
        repo, common = facts.repository, facts.git_common_dir
        self.registry.transition(S.CREATING, event="PREPARATION_STARTED")
        self.checkpoint("creating")
        try:
            registrations = self.registrations()
            references = self.references()
            collision = _branch_ref(self.candidate_id).casefold()
            if any(name.casefold() == collision for name in references):
                raise Rejected("The Mission Candidate branch already exists.")
            if any(name.casefold() == self.candidate_id for name in registrations):
                raise Rejected("The Mission Candidate worktree registration already exists.")
            with self.storage.directory("mission", "worktrees") as parent:
                with parent.create_directory_exclusive(self.candidate_id) as candidate:
                    candidate_identity = candidate.identity.to_dict()
                parent_identity = parent.identity.to_dict()
            data = {
                "source_repository_identity": {
                    "repository_id": facts.repository_id, "repository": str(repo), "git_common_dir": str(common),
                    "git_common_dir_identity": facts.git_common_dir_identity,
                    "object_format": facts.object_format},
                "source_commit_oid": facts.commit, "source_tree_oid": facts.tree,
                "candidate_branch": MISSION_BRANCH_PREFIX + self.candidate_id,
                "candidate_path": str(self.path), "candidate_path_identity": candidate_identity,
                "parent_directory_identity": parent_identity,
                "expected_worktree_identity": candidate_identity,
                # ``owner`` and the registrations below are compared before each step.
                # The digest of all references is evidence for a review only: the
                # Owner may fetch, tag or branch elsewhere without any conflict.
                "git_metadata_snapshot": {
                    "references_sha256": bridge.digest(repr(sorted(references.items())).encode("utf-8")),
                    "owner": self.owner_fingerprint(facts),
                    "ignored_files": list(facts.ignored_files + facts.ignored_caches)},
                "worktree_registration_snapshot": {"registrations": registrations},
                "expected_postconditions": {
                    "head": facts.commit, "branch": _branch_ref(self.candidate_id),
                    "worktree": str(self.path), "clean": True},
                "branch_reference_absent": True, "worktree_registration_absent": True,
                "candidate_path_available": True,
            }
        except (Rejected, FilesystemError, OSError) as error:
            self.registry.transition(S.CREATION_FAILED, event="PREPARATION_FAILED", data={
                "git_mutation_possible": False, "reason": bridge.failure_detail(error)})
            raise
        self.registry.transition(S.REGISTERING, event="REGISTERING_INTENT_DURABLE", data=data)
        self.checkpoint("registering")

    def register(self, snapshot: CandidateSnapshot) -> None:
        """Create the branch and linked worktree in one bounded, recorded lease."""
        data = snapshot.data
        common = Path(data["source_repository_identity"]["git_common_dir"])
        commit = data["source_commit_oid"]
        before = data["worktree_registration_snapshot"]["registrations"]
        with self.registry.assert_git_mutation_allowed(
                purpose="WORKTREE_REGISTRATION", timeout_seconds=REGISTRATION_SECONDS) as lease:
            if not self.owner_unchanged(data):
                raise Rejected("The source repository changed before Candidate registration.")
            effect, _ = self.inspect_effect(common, commit, before)
            if effect is not LeaseEffect.NO_EFFECT or self.registrations() != before:
                raise Rejected("Worktree registrations changed before Candidate registration.")
            run_recorded(
                self.journal, self.runtime, "WORKTREE_REGISTRATION",
                ("worktree", "add", "--quiet", "-b", data["candidate_branch"], str(self.path), commit),
                cwd=self.source.git, profile="worktree-registration", lock=self.lock,
                runner=lambda args, **options: lease.execute(self.runtime, args, **options))
            self.checkpoint("worktree-added")
            evidence = self.verify_registration(common, commit, before)
            self.require_owner_unchanged(data)
            self.registry.transition(S.REGISTERED, event="WORKTREE_REGISTERED", data=evidence)
            self.checkpoint("registered")

    def owner_unchanged(self, data: dict[str, object]) -> bool:
        """Compare the checkout, and prove that it still belongs to the recorded repository."""
        source = data["source_repository_identity"]
        facts = qualify_source(source["repository"], self.runtime, reject_ignored=False)
        return (facts.git_common_dir_identity == source["git_common_dir_identity"]
                and self.owner_fingerprint(facts) == data["git_metadata_snapshot"]["owner"])

    def require_owner_unchanged(self, data: dict[str, object]) -> None:
        if not self.owner_unchanged(data):
            raise Rejected("The Owner checkout changed during Candidate preparation.")

    def apply(self, notify) -> bridge.ApplyResult:
        """Apply the stored mission inside the registered worktree only."""
        snapshot = self.registry.current()
        with self.registry.assert_git_mutation_allowed(
                purpose="MISSION_APPLY", timeout_seconds=APPLY_SECONDS) as lease:
            self.registry.transition(S.APPLYING, event="MISSION_APPLY_STARTED")
            self.checkpoint("applying")
            manifest, payload = self.load_mission(snapshot.data)
            state = bridge.git_state(self.path, clean=True, runtime=self.runtime)
            meta = state[0]
            if ("refs/heads/" + meta["branch"] != _branch_ref(self.candidate_id)
                    or meta["head"] != snapshot.data["source_commit_oid"]):
                raise Rejected("The Candidate worktree is not on its own branch and commit.")
            if self.restore_line_endings(manifest, state[2]):
                run_recorded(self.journal, self.runtime, "INDEX_REFRESH",
                             ("read-tree", snapshot.data["source_tree_oid"]), cwd=self.path,
                             profile="worktree-registration", lock=self.lock,
                             runner=lambda args, **options: lease.execute(self.runtime, args, **options))
            state = bridge.git_state(self.path, clean=True, runtime=self.runtime)
            result = bridge.apply_changes(
                self.path, manifest, payload, state, notify=notify, runtime=self.runtime)
            self.checkpoint("applied")
            if result.readiness is bridge.Readiness.READY:
                self.require_owner_unchanged(snapshot.data)
                changes = [["A" if c.old is None else "D" if c.new is None else "M", c.path,
                            bridge.digest(c.new) if c.new is not None else None] for c in result.changes]
                self.registry.transition(S.READY_FOR_OWNER_REVIEW, event="MISSION_APPLIED_AND_VERIFIED",
                                         data={"changes": changes, "commit_message": manifest["commit"]})
            else:
                self.registry.transition(S.CLEANUP_PENDING, event="RECOVERY_SLOT_PENDING", data={
                    "commit_message": manifest["commit"], "readiness": result.readiness.name})
            return result

    def load_mission(self, data: dict[str, object]):
        with self.storage.directory("mission", "missions") as directory, \
                directory.open_file(self.candidate_id + ".zip") as file:
            stored = file.read_all(bridge.PACKAGE_LIMIT)
        if sha256_bytes(stored) != data["mission_sha256"]:
            raise Rejected("The stored mission differs from its durable record.")
        return bridge.package(stored, "manifest.json")

    def restore_line_endings(self, manifest, paths) -> int:
        """Reproduce the source checkout's CRLF form where only that differs."""
        hashes, restored = manifest.get("base"), 0
        if not isinstance(hashes, dict):
            raise Rejected("The complete tracked file inventory differs from the mission base.")
        for name, data in bridge.read_tree(self.path, paths).items():
            if bridge.digest(data) == hashes.get(name):
                continue
            converted = re.sub(rb"(?<!\r)\n", b"\r\n", data)
            if bridge.digest(converted) != hashes.get(name):
                raise Rejected("The complete tracked file inventory differs from the mission base.")
            full, current, mode = bridge.read_current(self.path, name)
            bridge.save_file(
                full, converted, mode, root=self.path, replace=True,
                before_publish=lambda: bridge.confirm_target(self.path, name, current, mode),
                on_publish=lambda published: None)
            restored += 1
        return restored

    def require_review(self, event: str, reason: str) -> None:
        current = self.registry.current().state
        if current in {S.REGISTERING, S.REGISTERED, S.APPLYING, S.READY_FOR_OWNER_REVIEW}:
            self.registry.transition(S.REVIEW_REQUIRED, event=event, data={"reason": reason})

    def stopped(self, error: BaseException) -> MissionCandidateStopped:
        state = self.registry.current().state
        return MissionCandidateStopped(
            f"Mission Candidate {self.candidate_id} stopped as {state.value}: "
            f"{bridge.failure_detail(error)} Your main checkout was not changed by Bridge. "
            f"Candidate folder: {self.path}", candidate_id=self.candidate_id, state=state, path=self.path)

    def report(self, *, reconstructed: bool = False, removed: CandidateSnapshot | None = None
               ) -> MissionReport:
        snapshot = removed or self.registry.current()
        reason = snapshot.data.get("reason")
        return MissionReport(
            self.candidate_id, snapshot.state, self.path, MISSION_BRANCH_PREFIX + self.candidate_id,
            str(snapshot.data.get("commit_message", "")),
            (str(reason),) if reason and snapshot.state in {S.REVIEW_REQUIRED, S.CREATION_FAILED} else (),
            reconstructed, last_operation_id(self.journal) if self.journal is not None else "",
            removed=removed is not None)


def _continue(mission: _Mission, notify) -> bridge.ApplyResult:
    """Run the remaining steps; an uncertain effect always ends in review."""
    try:
        snapshot = mission.registry.current()
        if snapshot.state is S.REGISTERING:
            mission.register(snapshot)
        return mission.apply(notify)
    except GitEffectUnproven as error:
        raise mission.stopped(error) from error  # Only recovery may conclude the effect.
    except bridge.ApplyFailed as error:
        mission.require_review("MISSION_APPLY_FAILED", str(error))
        raise mission.stopped(error) from error
    except (Rejected, GitRuntimeError, CandidateRegistryError, JournalError, FilesystemError,
            OSError, ValueError) as error:
        if not _reconcile(mission):
            raise mission.stopped(error) from error
        mission.require_review("MISSION_CANDIDATE_FAILED", bridge.failure_detail(error))
        raise mission.stopped(error) from error


def _reconcile(mission: _Mission) -> bool:
    """Record the actual effect of an unproven lease. False: it is not final."""
    def inspect(snapshot: CandidateSnapshot, lease) -> LeaseReconciliation:
        completion = {"ENDED": ProcessCompletion.PROVEN_ENDED, "ACTIVE": ProcessCompletion.ACTIVE,
                      "UNKNOWN": ProcessCompletion.UNKNOWN}[last_operation_completion(mission.journal)]
        if completion is not ProcessCompletion.PROVEN_ENDED:
            return LeaseReconciliation(LeaseEffect.AMBIGUOUS, completion, {})
        data = snapshot.data
        source = data["source_repository_identity"]
        if lease.intent["purpose"] != "WORKTREE_REGISTRATION":
            # A file transaction has its own recovery slot in the worktree.
            return LeaseReconciliation(LeaseEffect.PARTIAL, completion, {"purpose": lease.intent["purpose"]})
        effect, evidence = mission.inspect_effect(
            Path(source["git_common_dir"]), data["source_commit_oid"],
            data["worktree_registration_snapshot"]["registrations"])
        return LeaseReconciliation(effect, completion, evidence)

    try:
        mission.registry.reconcile_lease(inspect)
    except (CandidateRegistryError, Rejected, GitRuntimeError, FilesystemError, OSError):
        return False
    return True


def prepare(repo, mission_path, *, runtime: GitRuntime, storage: CandidateStorage | None = None,
            notify=None, operational=None, candidate_id: str | None = None,
            lock: bridge.MutationLock | None = None, checkpoint=lambda stage: None) -> bridge.ApplyResult:
    """Apply a mission for main or master in its own linked worktree.

    ``mission_path`` may also be the bytes of a mission that was already read.
    """
    storage = storage or CandidateStorage.default()
    repo = bridge.directory(repo)
    with bridge.mutation_lock(repo, lock) as lock:
        return _prepare(repo, mission_path, runtime, storage, notify, operational,
                        candidate_id, lock, checkpoint)


def _prepare(repo, mission_path, runtime, storage, notify, operational, candidate_id, lock,
             checkpoint) -> bridge.ApplyResult:
    raw = bridge.package_bytes(mission_path)
    manifest, payload = bridge.package(raw, "manifest.json")
    facts = qualify_source(repo, runtime, reject_ignored=False)
    storage.require_separate(repo, facts.git_common_dir,
                             Path(operational or Path(__file__).parent).resolve())
    bridge.require_mission_identity(repo, facts.identity, manifest, runtime=runtime)
    if not bridge.protected_branch(str(facts.identity["branch"])):
        raise Rejected("Mission Candidates are only for main and master. Apply directly to this branch.")
    bridge.plan_changes(manifest, payload, bridge.read_tree(repo, facts.paths))
    candidate_id = candidate_id or secrets.token_hex(8)
    if not _CANDIDATE_ID.match(candidate_id):
        raise Rejected("Invalid Mission Candidate identifier.")
    mission = _Mission(storage, runtime, candidate_id, checkpoint)
    mission.lock = lock
    try:
        with hold_repository(facts.git_common_dir, facts.git_common_dir_identity, lock) as mission.source:
            mission.create({"mission_sha256": sha256_bytes(raw), "source_branch": facts.identity["branch"],
                            "source_repository": str(repo), "commit_message": manifest["commit"]}, raw)
            checkpoint("requested")
            mission.begin_registration(facts)
            result = _continue(mission, notify)
        return bridge.ApplyResult(result.changes, result.commit_message, result.readiness,
                                  candidate=mission.report())
    finally:
        mission.close()


def _retry(mission: _Mission, notify) -> MissionReport:
    try:
        _continue(mission, notify)
    except MissionCandidateStopped:
        pass  # The durable state and its reason are the report.
    return mission.report(reconstructed=True)


def recover(candidate_id: str, *, runtime: GitRuntime, storage: CandidateStorage | None = None,
            notify=None, retry: bool = False, checkpoint=lambda stage: None) -> MissionReport:
    """Reconcile an interrupted Candidate from durable and actual evidence.

    With ``retry``, a registration proven to have had no effect is run again
    under a new lease after every precondition has been checked afresh.
    """
    storage = storage or CandidateStorage.default()
    if not _CANDIDATE_ID.match(candidate_id):
        raise Rejected("Invalid Mission Candidate identifier.")
    mission = _Mission(storage, runtime, candidate_id, checkpoint)
    try:
        mission.open()
        snapshot = mission.registry.current()
        if snapshot.state not in {S.REQUESTED, S.CREATING, S.REGISTERING, S.REGISTERED, S.APPLYING,
                                  S.CLEANUP_PENDING}:
            return mission.report()
        with ExitStack() as held:
            try:
                mission.lock = held.enter_context(bridge.mutation_lock(
                    bridge.directory(snapshot.data["source_repository"])))
                snapshot = mission.registry.current()  # Read again: the lock is held only now.
                source = snapshot.data.get("source_repository_identity")
                if source is not None:  # Recorded before the first possible Git effect.
                    mission.source = held.enter_context(hold_repository(
                        source["git_common_dir"], source["git_common_dir_identity"], mission.lock))
            except bridge.Busy:
                raise  # The operation that owns this Candidate may still be running.
            except (Rejected, FilesystemError, OSError):
                if snapshot.state not in {S.REQUESTED, S.CREATING}:
                    return replace(mission.report(), review_required=(
                        "The recorded source repository is not available at its place, or another repository "
                        "replaced it. Bridge changed nothing. Make it available, then recover again.",))
            if mission.journal is None:
                mission.open_journal()  # Another process may just have finished creating it.
            return _recover(mission, notify, retry)
    except CandidateRemoved as error:
        return mission.report(removed=error.snapshot)
    finally:
        mission.close()


def _recover(mission: _Mission, notify, retry: bool) -> MissionReport:
    """Continue one unfinished Candidate while its repository is locked."""
    state = mission.registry.current().state
    if state in {S.REQUESTED, S.CREATING}:
        if state is S.REQUESTED:
            mission.registry.transition(S.CREATING, event="PREPARATION_RECOVERED")
        mission.registry.transition(S.CREATION_FAILED, event="PREPARATION_INTERRUPTED", data={
            "git_mutation_possible": False, "reason": "Preparation ended before any Git change."})
        return mission.report(reconstructed=True)
    if state is S.CLEANUP_PENDING:
        try:
            with bridge.mutation_lock(mission.path, mission.lock):  # Still the same repository.
                bridge.require_ready(mission.path, notify or (lambda message: None))
        except (Rejected, OSError) as error:
            return replace(mission.report(), review_required=(bridge.failure_detail(error),))
        return replace(mission.report(), cleaned=True)
    if state not in {S.REGISTERING, S.REGISTERED, S.APPLYING}:
        return mission.report()
    if not _reconcile(mission):
        return mission.report()  # Still active or not provable: observe only.
    leases = mission.registry.leases()
    last = leases[-1] if leases else None
    if state is S.REGISTERING:
        data = mission.registry.current().data
        source = data["source_repository_identity"]
        # Repository evidence counts even when Bridge itself started nothing.
        effect, evidence = mission.inspect_effect(
            Path(source["git_common_dir"]), data["source_commit_oid"],
            data["worktree_registration_snapshot"]["registrations"])
        if last is None and effect is not LeaseEffect.NO_EFFECT:
            mission.require_review("REGISTRATION_UNPROVEN", str(evidence.get(
                "reason", "Another program created this Candidate's branch or registration.")))
            return mission.report(reconstructed=True)
        if last is None or (last.reconciliation or {}).get("effect") == LeaseEffect.NO_EFFECT.value:
            if retry:
                return _retry(mission, notify)
            return mission.report(reconstructed=True)
        if (last.reconciliation or {}).get("effect") == LeaseEffect.COMPLETE.value:
            evidence = mission.verify_registration(
                Path(source["git_common_dir"]), data["source_commit_oid"],
                data["worktree_registration_snapshot"]["registrations"])
            mission.registry.transition(S.REGISTERED, event="REGISTRATION_RECONSTRUCTED", data=evidence)
            if retry:
                return _retry(mission, notify)
            return mission.report(reconstructed=True)
        mission.require_review("REGISTRATION_UNPROVEN",
                               "The worktree registration has no proven complete result.")
    elif state is S.APPLYING:
        mission.require_review("APPLY_INTERRUPTED", "The mission application was interrupted.")
    elif retry:
        return _retry(mission, notify)
    return mission.report(reconstructed=True)


def open_candidate(candidate_id: str, *, runtime: GitRuntime, opener,
                   storage: CandidateStorage | None = None) -> tuple[MissionReport, str]:
    """Record Owner ownership first, then open the folder.

    A failed launch keeps the ownership record. The second value explains it.
    """
    storage = storage or CandidateStorage.default()
    if not _CANDIDATE_ID.match(candidate_id):
        raise Rejected("Invalid Mission Candidate identifier.")
    mission = _Mission(storage, runtime, candidate_id)
    try:
        mission.open()
        state = mission.registry.current().state
        if state is S.READY_FOR_OWNER_REVIEW:
            mission.registry.transition(S.OWNER_OWNED, event="OWNER_OPENED_CANDIDATE")
        elif state is not S.OWNER_OWNED:
            raise Rejected(f"Mission Candidate {candidate_id} is {state.value}, not ready to open. "
                           f"Folder: {mission.path}")
        report = mission.report()
    except CandidateRemoved as error:
        raise Rejected(f"The folder of Mission Candidate {candidate_id} was removed or moved. "
                       f"There is nothing to open at {mission.path}") from error
    finally:
        mission.close()
    try:
        opener(report.path)
    except Exception as error:
        return report, f"The folder could not be opened. Open it yourself: {report.path} ({type(error).__name__})"
    return report, ""


def list_candidates(storage: CandidateStorage | None = None) -> tuple[str, ...]:
    storage = storage or CandidateStorage.default()
    if not storage.path("mission", "registry").is_dir():
        return ()
    with storage.directory("mission", "registry") as directory:
        return tuple(name for name in directory.list_names() if _CANDIDATE_ID.match(name))
