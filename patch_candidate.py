"""Standalone Patch Candidate: canonical states, handoff marker and ownership.

A Patch Candidate is a complete repository that shares nothing with its source.
It is built in a staging directory and activated by one no-replace rename. That
successful rename is the ownership boundary: afterwards Bridge only observes and
reports. Nothing here removes, repairs or recreates a Candidate.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from enum import Enum
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from typing import Mapping

import bridge
from bridge import Rejected
from filesystem import (
    FilesystemConflict, FilesystemError, SafeDirectory, atomic_write_no_replace, sha256_bytes,
)
from git_metadata import (
    CLONE, CONFIG_POLICY_ID, CREATE_BRANCH, INSTALL_MARKER, MARKER_PATH, METADATA_POLICY_ID,
    POPULATE_INDEX, WRITE_CONFIG, GitEffectUnproven, Inventory, MetadataDrift,
    MetadataExpectation, effective_references, inventory_digest, last_operation_completion,
    last_operation_id, require_reconciled,
    run_recorded, take_inventory, validate_config, validate_stable,
)
from git_runtime import PATCH_BRANCH_PREFIX, PIN_PREFIX, GitRuntime, GitRuntimeError
from journal_store import (
    CandidateStorage, JournalBusy, JournalError, JournalRecord, JournalStore, canonical_json,
    identity_matches, stable_identity, strict_json,
)
from source_snapshot import (
    SnapshotReviewRequired, SourceSnapshot, create_snapshot, import_command, qualify_source,
    revalidate_bundle,
)
from verification import (
    ExpectedFile, VerificationFailed, compute_expected_tree, manifest_sha256, object_id,
    verify_worktree,
)

JOURNAL_TYPE = "PATCH_CANDIDATE"
MARKER_SCHEMA = 1
RECEIPT_SCHEMA = 2
_MARKER_DIR = ("bridge-meta", "patch-candidate")
_MARKER_NAME = "handoff-marker.v1.json"
_CANDIDATE_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\Z")
_RENAME_ATTEMPTS = 5


class PatchState(str, Enum):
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


S = PatchState
_LINEAR = (S.BUNDLE_PERSISTED, S.ALLOCATING, S.CLONING, S.CLONED_UNVERIFIED, S.BASELINE_VERIFIED,
           S.BRANCH_READY, S.TRANSFORMING, S.TRANSFORMED, S.VERIFYING, S.READY_STAGED,
           S.HANDOFF_PENDING)
TRANSITIONS: Mapping[PatchState, frozenset[PatchState]] = {
    **{state: frozenset({following, S.QUARANTINED})
       for state, following in zip(_LINEAR, _LINEAR[1:])},
    S.HANDOFF_PENDING: frozenset({S.OWNER_OWNED, S.HANDOFF_UNKNOWN, S.QUARANTINED}),
    S.OWNER_OWNED: frozenset({S.OWNER_ACTIVE, S.OWNER_REMOVED}),
    S.OWNER_ACTIVE: frozenset({S.OWNER_REMOVED}),
    S.OWNER_REMOVED: frozenset(), S.HANDOFF_UNKNOWN: frozenset(), S.QUARANTINED: frozenset(),
}
OWNER_STATES = frozenset({S.OWNER_OWNED, S.OWNER_ACTIVE, S.OWNER_REMOVED})
# Only a completed handoff makes the repository usable. Every other state, also a
# future one, keeps the folder for review.
CONSUMABLE = frozenset({S.OWNER_OWNED, S.OWNER_ACTIVE})
STOPPED = frozenset({*OWNER_STATES, S.HANDOFF_UNKNOWN, S.QUARANTINED})


class PatchTransitionError(RuntimeError):
    """The canonical registry does not permit this state change."""


class PatchCandidateStopped(Rejected):
    """Automation stopped; the Candidate and all evidence are preserved."""

    def __init__(self, message: str, *, candidate_id: str, state: PatchState, path: Path | None,
                 recorded: bool = True):
        super().__init__(message)
        self.settled = recorded and state in STOPPED  # A durable end, not an open question.
        self.candidate_id = candidate_id
        self.state = state
        self.path = path


class LaunchStatus(str, Enum):
    NOT_ATTEMPTED = "NOT_ATTEMPTED"
    REQUESTED = "REQUESTED"  # The CLI accepted the path; this proves no activation.
    UNAVAILABLE = "UNAVAILABLE"
    FAILED = "FAILED"
    CANDIDATE_REMOVED = "CANDIDATE_REMOVED"


@dataclass(frozen=True)
class PatchReport:
    """Current facts for the Owner, including what was reconstructed."""

    candidate_id: str
    state: PatchState
    path: Path
    commit_message: str = ""
    changes: tuple[tuple[str, str], ...] = ()
    review_required: tuple[str, ...] = ()
    receipt: str = "ABSENT"
    launch: LaunchStatus = LaunchStatus.NOT_ATTEMPTED
    remote_note: str = ""
    checks: Mapping[str, bool] = field(default_factory=dict)
    reconstructed: bool = False
    handoff_token: str = ""
    recorded_state: str = ""
    operation_id: str = ""

    @property
    def consumable(self) -> bool:
        """Only a handed-off Candidate without open questions may be offered for a commit."""
        return self.state in CONSUMABLE and not self.review_required

    def summary(self) -> str:
        if self.state is S.OWNER_REMOVED:
            text = "Patch Candidate was handed off and is no longer at its managed path."
        elif self.state in OWNER_STATES:
            text = f"Patch Candidate handed off. You own this repository: {self.path}"
        else:
            text = f"Patch Candidate stopped as {self.state.value}. Everything is preserved."
        lines = [text, f"Candidate {self.candidate_id} · {self.state.value} · receipt {self.receipt}"]
        if self.operation_id:
            lines.append(f"Last operation {self.operation_id}")
        if self.state not in OWNER_STATES:
            lines.append(f"Folder for review only, not for a commit: {self.path}")
        lines += [f"Review required: {reason}" for reason in self.review_required]
        if self.state in {S.OWNER_OWNED, S.OWNER_ACTIVE}:
            lines.append({
                LaunchStatus.REQUESTED: "GitHub Desktop was asked to open it.",
                LaunchStatus.UNAVAILABLE: "GitHub Desktop was not found. Use Add Local Repository with the path above.",
                LaunchStatus.FAILED: "GitHub Desktop could not be started. Use Add Local Repository with the path above.",
            }.get(self.launch, "Open it with Add Local Repository in GitHub Desktop."))
            lines.append(self.remote_note or "Its origin matches the source. Nothing was pushed.")
        return "\n".join(line for line in lines if line)


# --------------------------------------------------------------------- GitHub Desktop


@dataclass(frozen=True)
class DesktopCli:
    """The installed application's own command-line entry point."""

    executable: Path
    script: Path


def find_desktop(environment: Mapping[str, str] = os.environ, *, windows: bool = os.name == "nt"
                 ) -> DesktopCli | None:
    """Find the CLI exactly as the installed ``github.bat`` invokes it.

    ``resources/app/static/github.bat`` runs GitHubDesktop.exe as Node with
    ``resources/app/cli.js``. All three files must be present in one version.
    """
    base = environment.get("LOCALAPPDATA")
    if not windows or not base:
        return None
    versions = []
    for app in (Path(base) / "GitHubDesktop").glob("app-*"):
        match = re.fullmatch(r"app-(\d+)\.(\d+)\.(\d+)", app.name)
        if match:
            versions.append((tuple(map(int, match.groups())), app))
    for _, app in sorted(versions, reverse=True):
        executable, script = app / "GitHubDesktop.exe", app / "resources/app/cli.js"
        if all(path.is_file() for path in (executable, script, app / "resources/app/static/github.bat")):
            return DesktopCli(executable, script)
    return None


def launch_desktop(cli: DesktopCli | None, repository: Path) -> LaunchStatus:
    """Ask GitHub Desktop to open one repository; never infer Owner activity."""
    if cli is None:
        return LaunchStatus.UNAVAILABLE
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    environment["ELECTRON_RUN_AS_NODE"] = "1"
    try:
        result = subprocess.run(
            [str(cli.executable), str(cli.script), "open", str(repository)],
            env=environment, cwd=repository.parent, timeout=60, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
    except (OSError, subprocess.SubprocessError):
        return LaunchStatus.FAILED
    return LaunchStatus.REQUESTED if result.returncode == 0 else LaunchStatus.FAILED


# ------------------------------------------------------------------------- lifecycle


def baseline_bytes(blob: bytes, recorded_sha256: str) -> bytes:
    """Return the snapshot's exact file form of a committed blob.

    A Windows checkout may hold CRLF for the committed LF text. Only the form
    whose digest the mission recorded is accepted.
    """
    for data in (blob, re.sub(rb"(?<!\r)\n", b"\r\n", blob)):
        if bridge.digest(data) == recorded_sha256:
            return data
    raise VerificationFailed("A baseline file has neither its committed nor its CRLF form.")


class PatchCandidate:
    """One journaled Candidate. Every step revalidates before it acts."""

    def __init__(self, storage: CandidateStorage, journal: JournalStore, runtime: GitRuntime,
                 *, checkpoint=lambda stage: None):
        self.storage = storage
        self.journal = journal
        self.runtime = runtime
        self.checkpoint = checkpoint
        first = journal.records()[0]
        self.initial = first.data
        self.candidate_id = journal.journal_id
        self.snapshot = SourceSnapshot.from_dict(self.initial["snapshot"])
        root = storage.root.resolve()
        self.staging = root / "patch" / ".staging" / self.candidate_id
        self.ready = root / "patch" / ".ready" / self.candidate_id
        self.branch = "refs/heads/" + PATCH_BRANCH_PREFIX + self.candidate_id
        self.pin = PIN_PREFIX + self.snapshot.snapshot_id
        self._expected: dict[str, ExpectedFile] | None = None
        self._base: dict[str, ExpectedFile] | None = None

    # ------------------------------------------------------------------ evidence

    @property
    def state(self) -> PatchState:
        states = [r for r in self.journal.records() if r.kind == "STATE"]
        previous = None
        for record in states:
            try:
                current = PatchState(record.data["state"])
            except (KeyError, ValueError) as error:
                raise JournalError("The Patch Candidate journal has an unknown state.") from error
            if previous is None:
                if current is not S.BUNDLE_PERSISTED:
                    raise JournalError("A Patch Candidate must begin with BUNDLE_PERSISTED.")
            elif current not in TRANSITIONS[previous]:
                raise JournalError(f"Recorded transition {previous.value} -> {current.value} is not canonical.")
            previous = current
        if previous is None:
            raise JournalError("The Patch Candidate journal has no state.")
        return previous

    def transition(self, target: PatchState, **data: object) -> None:
        current = self.state
        if target not in TRANSITIONS[current]:
            raise PatchTransitionError(f"{current.value} -> {target.value} is not permitted.")
        self.journal.append("STATE", {"state": target.value, "previous": current.value, **data})
        self.checkpoint(target.value)

    def last(self, kind: str) -> JournalRecord | None:
        return next((r for r in reversed(self.journal.records()) if r.kind == kind), None)

    def state_data(self, state: PatchState) -> dict[str, object]:
        for record in reversed(self.journal.records()):
            if record.kind == "STATE" and record.data["state"] == state.value:
                return record.data
        raise JournalError(f"No durable {state.value} evidence exists.")

    # ------------------------------------------------------------------ directories

    def _open_child(self, path: Path) -> SafeDirectory:
        with self.storage.directory(*path.parent.relative_to(self.storage.root.resolve()).parts) as parent:
            return parent.open_directory(path.name)

    def _require_directory(self, path: Path) -> None:
        """The Candidate root and .git must still be the recorded objects."""
        created = self.last("STAGING_CREATED")
        if created is None:
            raise MetadataDrift("The staging directory has no recorded identity.")
        git_record = self.last("GIT_DIRECTORY_CREATED")
        with self._open_child(path) as root:
            if not identity_matches(created.data["identity"], root.identity):
                raise MetadataDrift("The Candidate directory was replaced.")
            if git_record is not None:
                with root.open_directory(".git") as git_dir:
                    if not identity_matches(git_record.data["identity"], git_dir.identity):
                        raise MetadataDrift("The Candidate Git directory was replaced.")

    def _inventory(self, path: Path) -> dict:
        with self._open_child(path) as root, root.open_directory(".git") as git_dir:
            return take_inventory(git_dir, state=self.state.value)

    @staticmethod
    def _git_only(entries: Inventory) -> dict:
        return {p: e for p, e in entries.items() if not p.startswith("bridge-meta")}

    def _expectation(self, *, branch: bool, marker: bool) -> MetadataExpectation:
        commit = self.snapshot.source_commit
        zero = "0" * len(commit)
        if not branch:
            return MetadataExpectation(head=self.branch, refs={self.pin: commit})
        log = ((zero, commit),)
        return MetadataExpectation(
            head=self.branch, refs={self.branch: commit},
            reflogs={"HEAD": log, self.branch: log}, index_present=True,
            marker=dict(self.last("MARKER_DURABLE").data) if marker else None)

    def _validate_metadata(self, path: Path, *, branch: bool, marker: bool = False) -> dict:
        self._require_directory(path)
        with self._open_child(path) as root, root.open_directory(".git") as git_dir:
            entries = take_inventory(git_dir, state=self.state.value)
            validate_stable(git_dir, entries, self._expectation(branch=branch, marker=marker))
        validate_config(self.runtime, path, self.snapshot.source_remote if branch else {})
        return entries

    def _git(self, operation: str, *args: str, profile: str, scope, input_data=None,
             before: Inventory | None = None) -> Inventory:
        """Run one mutating operation and reconcile the complete metadata after it."""
        before = self._inventory(self.staging) if before is None else before
        run_recorded(self.journal, self.runtime, operation, args, cwd=self.staging,
                     profile=profile, input_data=input_data, inventory_before=before)
        self.checkpoint(operation)
        after = self._inventory(self.staging)
        require_reconciled(before, after, scope)
        self.journal.append("OPERATION_RECONCILED", {
            "operation": operation, "inventory_after_sha256": inventory_digest(after)})
        return after

    def _verify_read(self, path: Path, *args: str, input_data=None) -> bytes:
        result = self.runtime.execute(args, cwd=path, profile="verify-read", input_data=input_data)
        if result.record.process_tree_drained is not True:
            raise GitEffectUnproven("A verification read has no proven completion.")
        return result.stdout

    # ------------------------------------------------------------------ expected output

    def _load_expected(self, path: Path) -> None:
        """Derive baseline and output bytes from durable evidence, not Candidate files."""
        if self._expected is not None:
            return
        mission = Path(self.initial["mission_path"])
        with SafeDirectory.open(mission.parent) as directory, directory.open_file(mission.name) as file:
            stored = file.read_all(bridge.PACKAGE_LIMIT)
        if sha256_bytes(stored) != self.initial["mission_sha256"]:
            raise VerificationFailed("The stored mission differs from its durable record.")
        manifest, payload = bridge.package(stored, "manifest.json")
        tree = self._verify_read(path, "ls-tree", "-r", "-z", "--full-tree", self.snapshot.source_tree)
        entries = {}
        for entry in tree.decode("utf-8").split("\0")[:-1]:
            fields, name = entry.split("\t", 1)
            mode, kind, oid = fields.split()
            if kind != "blob" or mode not in {"100644", "100755"}:
                raise VerificationFailed(f"Unsupported baseline entry {name!r}.")
            entries[name] = (mode, oid)
        hashes = manifest.get("base")
        if not isinstance(hashes, dict) or hashes.keys() != entries.keys():
            raise VerificationFailed("The mission base inventory differs from the source tree.")
        blobs = self._blobs(path, sorted({oid for _, oid in entries.values()}))
        base = {name: ExpectedFile(baseline_bytes(blobs[oid], hashes[name]), mode)
                for name, (mode, oid) in entries.items()}
        plan = bridge.plan_changes(manifest, payload, {name: item.data for name, item in base.items()})
        output = dict(base)
        for change in plan:
            if change.new is None:
                output.pop(change.path)
            else:
                mode = base[change.path].mode if change.path in base else "100644"
                output[change.path] = ExpectedFile(change.new, mode)
        self._base, self._expected, self._plan = base, output, plan

    def _blobs(self, path: Path, oids: list[str]) -> dict[str, bytes]:
        if not oids:
            return {}
        raw = self._verify_read(path, "cat-file", "--batch",
                                input_data=("\n".join(oids) + "\n").encode("ascii"))
        blobs, position = {}, 0
        for oid in oids:
            end = raw.index(b"\n", position)
            found, kind, size = raw[position:end].decode("ascii").split(" ")
            data = raw[end + 1:end + 1 + int(size)]
            if (found, kind) != (oid, "blob") or object_id("blob", data, self.snapshot.object_format) != oid:
                raise VerificationFailed("A baseline object does not match its ID.")
            blobs[oid] = data
            position = end + 2 + int(size)
        if position != len(raw):
            raise VerificationFailed("Git returned unexpected baseline data.")
        return blobs

    # ------------------------------------------------------------------ steps

    def advance(self) -> PatchState:
        """Continue from the recorded state until ownership transfers or work stops."""
        steps = {
            S.BUNDLE_PERSISTED: self._begin_allocation, S.ALLOCATING: self._allocate,
            S.CLONING: self._clone, S.CLONED_UNVERIFIED: self._verify_baseline,
            S.BASELINE_VERIFIED: self._create_branch, S.BRANCH_READY: self._begin_transform,
            S.TRANSFORMING: self._transform, S.TRANSFORMED: self._install_marker,
            S.VERIFYING: self._verify, S.READY_STAGED: self._begin_handoff,
        }
        while (state := self.state) in steps:
            try:
                steps[state]()
            except GitEffectUnproven as error:
                raise self._stopped(error) from error  # No state may be concluded.
            except (Rejected, GitRuntimeError, MetadataDrift, VerificationFailed,
                    FilesystemError, OSError, ValueError) as error:
                self.quarantine(error)
                raise self._stopped(error) from error
        if state is S.HANDOFF_PENDING:
            self._activate()
        return self.state

    def quarantine(self, reason: BaseException | str) -> None:
        """Stop automation and preserve everything. Allowed only before the handoff."""
        text = reason if isinstance(reason, str) else bridge.failure_detail(reason)
        self.transition(S.QUARANTINED, reason=text)

    def _stopped(self, error: BaseException | str) -> PatchCandidateStopped:
        detail = error if isinstance(error, str) else bridge.failure_detail(error)
        state = self.state
        path = self.staging if self.staging.exists() else None
        return PatchCandidateStopped(
            f"Patch Candidate {self.candidate_id} stopped as {state.value}: {detail} "
            "All evidence is preserved; prepare a new Candidate after review."
            + (f" Folder for review only: {path}" if path else ""),
            candidate_id=self.candidate_id, state=state, path=path)

    def _begin_allocation(self) -> None:
        revalidate_bundle(self.snapshot)
        self.transition(S.ALLOCATING, staging=str(self.staging))

    def _allocate(self) -> None:
        with self.storage.directory("patch", ".staging") as parent:
            created = self.last("STAGING_CREATED")
            if created is None:
                if self.candidate_id in parent.list_names():
                    raise MetadataDrift("A staging directory without recorded identity exists.")
                with parent.create_directory_exclusive(self.candidate_id) as staging:
                    self.checkpoint("staging-created")
                    self.journal.append("STAGING_CREATED", {"identity": stable_identity(staging.identity)})
            else:
                with parent.open_directory(self.candidate_id) as staging:
                    if (not identity_matches(created.data["identity"], staging.identity)
                            or staging.list_names()):
                        raise MetadataDrift("The staging directory differs from its record.")
        self.transition(S.CLONING)

    def _clone(self) -> None:
        if self.last("IMPORT_RECONCILED") is None:
            if self.last("GIT_OPERATION_INTENT") is not None:
                raise MetadataDrift("An earlier import was interrupted; its result is not trusted.")
            revalidate_bundle(self.snapshot)
            self._require_directory(self.staging)
            branch = PATCH_BRANCH_PREFIX + self.candidate_id
            run_recorded(
                self.journal, self.runtime, "CANDIDATE_INIT",
                ("init", "--quiet", "--template=", f"--object-format={self.snapshot.object_format}",
                 f"--initial-branch={branch}"),
                cwd=self.staging, profile="candidate-init", inventory_before={})
            self.checkpoint("CANDIDATE_INIT")
            with self._open_child(self.staging) as root, root.open_directory(".git") as git_dir:
                self.journal.append("GIT_DIRECTORY_CREATED", {"identity": stable_identity(git_dir.identity)})
            initial = self._inventory(self.staging)
            require_reconciled({}, initial, CLONE)
            self._git("BUNDLE_IMPORT", *import_command(Path(self.snapshot.bundle_path), self.pin),
                      profile="candidate-import", scope=CLONE, before=initial)
            revalidate_bundle(self.snapshot)
            self.journal.append("IMPORT_RECONCILED", {})
        self.transition(S.CLONED_UNVERIFIED)

    def _verify_baseline(self) -> None:
        entries = self._validate_metadata(self.staging, branch=False)
        snapshot = self.snapshot

        def read(*args: str) -> str:
            return self._verify_read(self.staging, *args).decode("utf-8").strip()

        self._verify_read(self.staging, "fsck", "--full", "--strict", "--no-dangling", "--no-progress")
        checks = {
            "commit": read("rev-parse", "--verify", snapshot.source_commit + "^{commit}") == snapshot.source_commit,
            "tree": read("rev-parse", "--verify", snapshot.source_commit + "^{tree}") == snapshot.source_tree,
            "object_format": bridge.git(self.staging, "rev-parse", "--show-object-format",
                                        runtime=self.runtime).decode().strip() == snapshot.object_format,
            "standalone": Path(os.fsdecode(bridge.git(
                self.staging, "rev-parse", "--path-format=absolute", "--git-common-dir",
                runtime=self.runtime)).strip()).resolve() == self.staging / ".git",
        }
        if not all(checks.values()):
            raise VerificationFailed(f"The imported baseline is not the exact source: {checks}.")
        if self._inventory(self.staging) != entries:
            raise MetadataDrift("Git metadata changed during baseline verification.")
        self.transition(S.BASELINE_VERIFIED, checks=checks, inventory_sha256=inventory_digest(entries))

    def _create_branch(self) -> None:
        if self.last("BRANCH_RECONCILED") is None:
            operations = [r.data["operation"] for r in self.journal.records()
                          if r.kind == "GIT_OPERATION_INTENT"]
            if operations[-1] != "BUNDLE_IMPORT":
                raise MetadataDrift("Branch creation was interrupted; its result is not trusted.")
            entries = self._validate_metadata(self.staging, branch=False)
            if inventory_digest(entries) != self.state_data(S.BASELINE_VERIFIED)["inventory_sha256"]:
                raise MetadataDrift("Git metadata changed after baseline verification.")
            commit = self.snapshot.source_commit
            entries = self._git(
                "CREATE_BRANCH", "update-ref", "--no-deref", "--stdin", "-z",
                profile="candidate-branch", scope=CREATE_BRANCH, before=entries,
                input_data=(f"create {self.branch}\0{commit}\0delete {self.pin}\0{commit}\0").encode("ascii"))
            entries = self._git("READ_INDEX", "read-tree", commit, profile="candidate-branch",
                                scope=POPULATE_INDEX, before=entries)
            self.runtime.preflight_attributes(
                [e.split("\t", 1)[1] for e in bridge.nul(self._verify_read(
                    self.staging, "ls-files", "--stage", "-z"))], cwd=self.staging)
            entries = self._git("CHECKOUT_BASELINE", "checkout-index", "--all", "--index", "--quiet",
                                profile="candidate-branch", scope=POPULATE_INDEX, before=entries)
            remote = self.snapshot.source_remote
            if remote.get("fetch_url"):
                settings = [("remote.origin.url", remote["fetch_url"]),
                            ("remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")]
                if remote.get("push_url"):
                    settings.append(("remote.origin.pushurl", remote["push_url"]))
                for key, value in settings:
                    entries = self._git("WRITE_ORIGIN", "config", "--local", key, value,
                                        profile="candidate-branch", scope=WRITE_CONFIG, before=entries)
            self.journal.append("BRANCH_RECONCILED", {})
        entries = self._validate_metadata(self.staging, branch=True)
        self._verify_index()
        self.transition(S.BRANCH_READY, inventory_sha256=inventory_digest(entries))

    def _verify_index(self, path: Path | None = None) -> None:
        """The real index must equal the baseline tree entry for entry."""
        path = path or self.staging
        staged = {}
        for entry in bridge.nul(self._verify_read(path, "ls-files", "--stage", "-z")):
            fields, name = entry.split("\t", 1)
            mode, oid, stage = fields.split()
            staged[name] = (mode, oid, stage)
        tree = {}
        for entry in bridge.nul(self._verify_read(
                path, "ls-tree", "-r", "-z", "--full-tree", self.snapshot.source_tree)):
            fields, name = entry.split("\t", 1)
            mode, _, oid = fields.split()
            tree[name] = (mode, oid, "0")
        if staged != tree:
            raise VerificationFailed("The Candidate index differs from the source tree.")

    def _require_stable_git(self, path: Path, *, marker: bool) -> dict:
        entries = self._validate_metadata(path, branch=True, marker=marker)
        recorded = self.state_data(S.BRANCH_READY)["inventory_sha256"]
        if inventory_digest(self._git_only(entries)) != recorded:
            raise MetadataDrift("Git metadata changed after the Candidate branch was ready.")
        return entries

    def _begin_transform(self) -> None:
        self._require_stable_git(self.staging, marker=False)
        self._load_expected(self.staging)
        excluded = bridge.ignored(self.staging, [c.path for c in self._plan if c.old is None],
                                  runtime=self.runtime)
        if excluded:
            raise Rejected("The source ignore rules exclude: " + ", ".join(sorted(excluded)))
        bridge.preflight_expected_attributes(
            self.staging, {p: i.data for p, i in self._expected.items()}, self.runtime)
        self.transition(S.TRANSFORMING, changes=[[self._operation(c), c.path] for c in self._plan],
                        expected_manifest_sha256=manifest_sha256(self._expected))
        self._write_changes()
        self.journal.append("TRANSFORM_WRITTEN", {})

    @staticmethod
    def _operation(change) -> str:
        return "A" if change.old is None else "D" if change.new is None else "M"

    def _write_changes(self) -> None:
        root = self.staging
        self.checkpoint("transform-file")  # Before the first byte, line endings included.
        for name, item in self._base.items():  # Restore the snapshot's own line endings.
            full, current, mode = bridge.read_current(root, name)
            if current != item.data:
                if current is None or current != item.data.replace(b"\r\n", b"\n"):
                    raise VerificationFailed(f"The checked-out baseline differs: {name!r}.")
                self._save(full, name, current, item.data, mode)
                self.checkpoint("transform-line-ending")
        for change in sorted(self._plan, key=lambda row: row.new is not None):
            full, current, mode = bridge.read_current(root, change.path)
            if current != change.old:
                raise VerificationFailed(f"A target changed during transformation: {change.path!r}.")
            self.checkpoint("transform-change")
            if change.new is None:
                bridge.remove_entry(root, change.path, confirm=lambda: bridge.confirm_target(
                    root, change.path, current, mode))
                parent = full.parent
                while parent != root and not any(parent.iterdir()):
                    # Git does not represent an empty directory.
                    bridge.remove_entry(root, parent.relative_to(root).as_posix())
                    parent = parent.parent
            else:
                full.parent.mkdir(parents=True, exist_ok=True)
                self._save(full, change.path, current, change.new, mode if mode is not None else 0o644)

    def _save(self, full: Path, name: str, current: bytes | None, data: bytes, mode) -> None:
        bridge.save_file(
            full, data, mode, root=self.staging, replace=current is not None,
            before_publish=lambda: bridge.confirm_target(
                self.staging, name, current, mode if current is not None else None),
            on_publish=lambda published: None)

    def _transform(self) -> None:
        # Reached with a complete record in the same run or after a restart. The
        # working tree must equal the independent expectation; nothing is redone.
        self._require_stable_git(self.staging, marker=False)
        self._load_expected(self.staging)
        if manifest_sha256(self._expected) != self.state_data(S.TRANSFORMING)["expected_manifest_sha256"]:
            raise VerificationFailed("The expected output differs from its durable record.")
        verify_worktree(self.staging, self._expected)
        self.transition(S.TRANSFORMED, expected_manifest_sha256=manifest_sha256(self._expected))

    def _compute_tree(self, path: Path) -> str:
        before = self._inventory(path)
        result = compute_expected_tree(
            self.runtime, self.journal, self.storage, candidate_id=self.candidate_id,
            candidate_root=path, git_dir=path / ".git", baseline_tree=self.snapshot.source_tree,
            object_format=self.snapshot.object_format, expected=self._expected,
            changed={c.path for c in self._plan}, checkpoint=self.checkpoint)
        if self._inventory(path) != before:
            raise MetadataDrift("Candidate Git metadata changed during tree verification.")
        return result.tree_oid

    # ------------------------------------------------------------------ marker

    def _install_marker(self) -> None:
        self._load_expected(self.staging)
        if self.last("MARKER_DURABLE") is None:
            self._recover_or_write_marker()
        self._require_stable_git(self.staging, marker=True)
        self._read_marker(self.staging)
        self.transition(S.VERIFYING)

    def _marker_document(self, token: str, tree: str) -> dict[str, object]:
        commit = self.snapshot.source_commit
        return {
            "schema_version": MARKER_SCHEMA, "candidate_id": self.candidate_id,
            "generation_id": self.journal.generation_id, "handoff_token": token,
            "source_bundle_sha256": self.snapshot.source_bundle_sha256,
            "source_commit_oid": commit, "source_tree_oid": self.snapshot.source_tree,
            "object_format": self.snapshot.object_format,
            "candidate_directory_identity": self.last("STAGING_CREATED").data["identity"],
            "git_directory_identity": self.last("GIT_DIRECTORY_CREATED").data["identity"],
            "expected_head": {"branch": self.branch, "commit": commit},
            "expected_index_tree_oid": self.snapshot.source_tree,
            "expected_output_tree_oid": tree,
            "expected_worktree_manifest_sha256": manifest_sha256(self._expected),
            "expected_config_policy_id": CONFIG_POLICY_ID,
            "expected_metadata_policy_id": METADATA_POLICY_ID,
        }

    def _recover_or_write_marker(self) -> None:
        intent, temporary = self.last("MARKER_INSTALL_INTENT"), self.last("MARKER_TEMP_CREATED")
        with self._open_child(self.staging) as root, root.open_directory(".git") as git_dir:
            entries = take_inventory(git_dir)
            if inventory_digest(self._git_only(entries)) != self.state_data(S.BRANCH_READY)["inventory_sha256"]:
                raise MetadataDrift("Git metadata changed before marker installation.")
            present = {p for p, e in entries.items()
                       if p.startswith("bridge-meta/") and e.filesystem_object_type == "file"}
            if intent is None and any(p.startswith("bridge-meta") for p in entries):
                raise MetadataDrift("Bridge metadata exists without a recorded intent.")
            if present:
                # Continue only the exact recorded file; anything else is ambiguous.
                same_attempt = (temporary is not None and intent is not None
                                and temporary.data["name"] == intent.data["temporary_name"])
                names = {MARKER_PATH, "/".join((*_MARKER_DIR, intent.data["temporary_name"]))}
                if not same_attempt or len(present) != 1 or not present <= names:
                    raise MetadataDrift("An interrupted marker file has no proven identity.")
                self._finish_marker(git_dir, intent.data, temporary.data, published=present == {MARKER_PATH})
                return
            tree = self._compute_tree(self.staging)
            document = canonical_json(self._marker_document(secrets.token_hex(32), tree))
            data = {"path": MARKER_PATH, "temporary_name": f".marker-{secrets.token_hex(16)}.tmp",
                    "sha256": sha256_bytes(document), "document": document.decode("utf-8")}
            self.journal.append("MARKER_INSTALL_INTENT", data)
            self.checkpoint("marker-intent")
            directory = git_dir
            opened = []
            try:
                for part in _MARKER_DIR:
                    try:
                        directory = directory.create_directory_exclusive(part)
                    except FilesystemConflict:
                        directory = directory.open_directory(part)
                    opened.append(directory)
                with directory.create_file_exclusive(data["temporary_name"]) as file:
                    record = {"name": data["temporary_name"], "identity": stable_identity(file.identity)}
                    self.checkpoint("marker-temp-unrecorded")
                    self.journal.append("MARKER_TEMP_CREATED", record)
                    self.checkpoint("marker-temp")
                    file.write_all(document)
                    file.flush()
                    self.checkpoint("marker-written")
            finally:
                for item in reversed(opened):
                    item.close()
            self._finish_marker(git_dir, data, record, published=False)

    def _finish_marker(self, git_dir: SafeDirectory, intent, temporary, *, published: bool) -> None:
        with git_dir.open_directory(_MARKER_DIR[0]) as outer, outer.open_directory(_MARKER_DIR[1]) as directory:
            name = _MARKER_NAME if published else temporary["name"]
            with directory.open_file(name, for_rename=not published) as file:
                if (not identity_matches(temporary["identity"], file.identity)
                        or file.sha256() != intent["sha256"]):
                    raise MetadataDrift("The marker file differs from its recorded intent.")
                if not published:
                    directory.rename_no_replace(file, _MARKER_NAME)
            directory.flush()
            outer.flush()
            git_dir.flush()
            self.checkpoint("marker-renamed")
            with directory.open_file(_MARKER_NAME) as final:
                if (not identity_matches(temporary["identity"], final.identity)
                        or final.sha256() != intent["sha256"]):
                    raise MetadataDrift("The published marker differs from its recorded intent.")
                document = strict_json(intent["document"].encode("utf-8"))
                self.journal.append("MARKER_DURABLE", {
                    "candidate_id": self.candidate_id, "generation_id": self.journal.generation_id,
                    "handoff_token": document["handoff_token"], "path": MARKER_PATH,
                    "sha256": intent["sha256"], "identity": stable_identity(final.identity),
                    "git_directory_identity": document["git_directory_identity"],
                    "candidate_directory_identity": document["candidate_directory_identity"],
                    "expected_output_tree_oid": document["expected_output_tree_oid"]})
        self.checkpoint("marker-durable")

    def _read_marker(self, path: Path) -> dict[str, object]:
        """Cross-check marker, journal and recomputed expectations field by field."""
        durable = self.last("MARKER_DURABLE").data
        with self._open_child(path) as root, root.open_directory(".git") as git_dir, \
                git_dir.open_directory(_MARKER_DIR[0]) as outer, \
                outer.open_directory(_MARKER_DIR[1]) as directory, \
                directory.open_file(_MARKER_NAME) as file:
            raw = file.read_all(1024 * 1024)
            if (sha256_bytes(raw) != durable["sha256"]
                    or not identity_matches(durable["identity"], file.identity)):
                raise MetadataDrift("The handoff marker differs from its durable record.")
        document = strict_json(raw)
        expected = self._marker_document(durable["handoff_token"], durable["expected_output_tree_oid"])
        if document != expected:
            raise MetadataDrift("The handoff marker does not describe this Candidate.")
        return document

    # ------------------------------------------------------------------ verification

    def _check_all(self, path: Path) -> dict[str, bool]:
        """Verify each independent level of the complete Candidate once."""
        self._load_expected(path)
        self._require_stable_git(path, marker=True)
        marker = self._read_marker(path)
        self._verify_index(path)
        verify_worktree(path, self._expected)
        if manifest_sha256(self._expected) != marker["expected_worktree_manifest_sha256"]:
            raise VerificationFailed("The working-tree manifest differs from the marker.")
        return {"metadata": True, "marker": True, "index": True, "working_tree": True}

    def _verify(self) -> None:
        checks = self._check_all(self.staging)
        tree = self._compute_tree(self.staging)
        if tree != self.last("MARKER_DURABLE").data["expected_output_tree_oid"]:
            raise VerificationFailed("The recomputed Expected Tree differs from the marker.")
        self._verify_read(self.staging, "fsck", "--full", "--strict", "--no-dangling", "--no-progress")
        self._check_all(self.staging)
        self.journal.append("ATTESTATION", {**checks, "expected_tree": tree, "object_closure": True})
        self.checkpoint("attested")
        self.transition(S.READY_STAGED, expected_tree=tree)

    # ------------------------------------------------------------------ handoff

    def _begin_handoff(self) -> None:
        self._check_all(self.staging)
        metadata = inventory_digest(self._require_stable_git(self.staging, marker=True))
        self.transition(
            S.HANDOFF_PENDING, staging=str(self.staging), ready=str(self.ready),
            candidate_directory_identity=self.last("STAGING_CREATED").data["identity"],
            handoff_token=self.last("MARKER_DURABLE").data["handoff_token"],
            metadata_sha256=metadata)

    def _presence(self, path: Path) -> bool | None:
        """True: the recorded directory. False: absent. None: something else."""
        try:
            os.lstat(path)
        except FileNotFoundError:
            return False
        except OSError:
            return None
        try:
            with self._open_child(path) as directory:
                recorded = self.last("STAGING_CREATED").data["identity"]
                return True if identity_matches(recorded, directory.identity) else None
        except (FilesystemError, OSError):
            return None

    def _activate(self) -> None:
        """Perform or reconcile the one rename that transfers ownership."""
        for attempt in range(_RENAME_ATTEMPTS):
            staging, ready = self._presence(self.staging), self._presence(self.ready)
            if ready is True and staging is False:
                self._take_ownership(reconstructed=True)
                return
            if staging is False and ready is False:
                if self._receipt() == "VALID":
                    self._take_ownership(reconstructed=True, finish=False)
                    self.transition(S.OWNER_REMOVED, reason="Receipt exists; both managed paths are absent.")
                    return
                self.transition(S.HANDOFF_UNKNOWN, reason="Both managed paths are absent and no receipt exists.")
                raise self._stopped("Both managed paths are absent and no receipt exists.")
            if staging is not True or ready is not False:
                self.quarantine("Staging and ready paths do not match one recorded Candidate.")
                raise self._stopped("Staging and ready paths do not match one recorded Candidate.")
            try:
                self._check_all(self.staging)
            except GitEffectUnproven as error:
                raise self._stopped(error) from error
            except (Rejected, GitRuntimeError, MetadataDrift, VerificationFailed, FilesystemError,
                    OSError, ValueError) as error:
                self.quarantine(error)
                raise self._stopped(error) from error
            self.checkpoint("before-activation")
            failure: BaseException | None = None
            try:
                with self.storage.directory("patch", ".ready") as target, \
                        self.storage.directory("patch", ".staging") as source, \
                        source.open_directory(self.candidate_id, for_rename=True) as directory:
                    source.rename_directory_no_replace(directory, target, self.candidate_id)
            except (FilesystemError, OSError) as error:
                failure = error
            self.checkpoint("activated")
            if failure is None:
                self._take_ownership(reconstructed=False)
                return
            # Decide only from what exists now, not from the reported error.
            self.journal.append("ACTIVATION_ATTEMPT_FAILED", {"reason": bridge.failure_detail(failure)})
            time.sleep(0.2 * (attempt + 1))
        if self._presence(self.ready) is True and self._presence(self.staging) is False:
            self._take_ownership(reconstructed=True)
            return
        # The unchanged staging directory proves that ownership did not move.
        raise PatchCandidateStopped(
            f"Patch Candidate {self.candidate_id} is verified but could not be activated. Close "
            "programs that use its folder, then resume it.", candidate_id=self.candidate_id,
            state=self.state, path=self.staging)

    def _take_ownership(self, *, reconstructed: bool, finish: bool = True) -> None:
        self.transition(S.OWNER_OWNED, ready=str(self.ready), reconstructed=reconstructed,
                        candidate_directory_identity=self.last("STAGING_CREATED").data["identity"])
        if finish:
            self._finish_handoff()

    def _handoff_finished(self) -> bool:
        checked = self.last("POST_ACTIVATION_CHECKED")
        return self.last("REVIEW_REQUIRED") is not None or (
            self.last("HANDOFF_RECEIPT") is not None and checked is not None
            and not checked.data["problems"])

    def _finish_handoff(self) -> None:
        """Register the receipt, then verify after the activation. Failures only request a review.

        The receipt states what was verified before the rename. The later check
        has its own record, so a receipt can never stand for a check that failed.
        """
        problems = []
        if self.last("HANDOFF_RECEIPT") is None:
            try:
                self._write_receipt()
            except Exception as error:
                problems.append("The handoff receipt could not be recorded. " + bridge.failure_detail(error))
        self.checkpoint("receipt")
        checked = self.last("POST_ACTIVATION_CHECKED")
        if checked is None:
            found = []
            try:
                checks = self._check_all(self.ready)
            except Exception as error:
                checks = {"post_activation": False}
                found.append("Post-activation verification failed. " + bridge.failure_detail(error))
            checked = self.journal.append("POST_ACTIVATION_CHECKED", {"checks": checks, "problems": found})
        problems += checked.data["problems"]
        self.checkpoint("post-activation")
        if problems:
            self.journal.append("REVIEW_REQUIRED", {"reasons": problems})

    def _receipt_body(self) -> dict[str, object]:
        """The accepted Candidate, its three output digests and the verification outcome."""
        marker = self.last("MARKER_DURABLE").data
        attested = dict(self.last("ATTESTATION").data)
        tree = attested.pop("expected_tree")
        return {
            "schema_version": RECEIPT_SCHEMA, "candidate_id": self.candidate_id,
            "generation_id": self.journal.generation_id, "handoff_token": marker["handoff_token"],
            "marker_sha256": marker["sha256"], "ready": str(self.ready),
            "candidate_directory_identity": self.last("STAGING_CREATED").data["identity"],
            "expected_tree_oid": tree,
            "worktree_manifest_sha256": self.state_data(S.TRANSFORMED)["expected_manifest_sha256"],
            "metadata_sha256": self.state_data(S.HANDOFF_PENDING)["metadata_sha256"],
            "verification": {"stage": "BEFORE_ACTIVATION", "checks": attested,
                             "result": "PASSED" if all(v is True for v in attested.values()) else "FAILED"},
        }

    def _write_receipt(self) -> None:
        body = self._receipt_body()
        if body["verification"]["result"] != "PASSED":
            raise VerificationFailed("The Candidate has no complete verification to record.")
        document = canonical_json(body)
        if self._receipt() != "VALID":  # Else a crash came between file and journal.
            with self.storage.directory("patch", "receipts") as directory:
                atomic_write_no_replace(directory, self._receipt_name, document)
            self.checkpoint("receipt-written")
        self.journal.append("HANDOFF_RECEIPT", {"sha256": sha256_bytes(document)})

    @property
    def _receipt_name(self) -> str:
        return f"{self.candidate_id}.receipt.v{RECEIPT_SCHEMA}.json"

    def _receipt(self) -> str:
        """VALID, ABSENT or INVALID, from the file and the journal and in every state."""
        recorded = self.last("HANDOFF_RECEIPT")
        try:
            raw = None
            if self.storage.path("patch", "receipts").is_dir():
                with self.storage.directory("patch", "receipts") as directory:
                    if self._receipt_name in directory.list_names():
                        with directory.open_file(self._receipt_name) as file:
                            raw = file.read_all(1024 * 1024)
            if raw is None:
                return "ABSENT" if recorded is None else "INVALID"
            valid = raw == canonical_json(self._receipt_body()) and (
                recorded is None or recorded.data["sha256"] == sha256_bytes(raw))
            return "VALID" if valid else "INVALID"
        except (FilesystemError, JournalError, OSError, AttributeError, KeyError):
            return "INVALID"  # Including a receipt without the evidence that it needs.

    # ------------------------------------------------------------------ owner phase

    def audit(self) -> PatchReport:
        """Observe a Candidate. After the handoff, ordinary Git activity is not judged."""
        state, recorded = self.state, self.state
        review = [reason for r in self.journal.records() if r.kind == "REVIEW_REQUIRED"
                  for reason in r.data["reasons"]]
        checks: dict[str, bool] = {}
        if state in {S.OWNER_OWNED, S.OWNER_ACTIVE}:
            presence = self._presence(self.ready)
            if presence is False:
                self.transition(S.OWNER_REMOVED, reason="The Candidate is absent from its managed path.")
                state = S.OWNER_REMOVED
            elif presence is None:
                review.append("Another object is at the Candidate path. Bridge changes nothing.")
            else:
                try:
                    self._read_marker_quietly()
                    checks["marker"] = True
                except Exception:
                    checks["marker"] = False
                    review.append("The handoff marker is missing or changed. Ownership is unaffected.")
                if state is S.OWNER_OWNED and self._owner_activity():
                    self.transition(S.OWNER_ACTIVE, evidence="The Candidate branch or reference set moved.")
                    state = S.OWNER_ACTIVE
        elif state in {S.QUARANTINED, S.HANDOFF_UNKNOWN}:
            review += self._preserved_defects()
        receipt = self._receipt()
        if receipt == "INVALID":
            review.append("The handoff receipt is missing or does not match its record.")
        owned = [r for r in self.journal.records() if r.kind == "STATE"
                 and r.data["state"] == S.OWNER_OWNED.value]
        marker = self.last("MARKER_DURABLE")
        transforming = [r for r in self.journal.records() if r.kind == "STATE"
                        and r.data["state"] == S.TRANSFORMING.value]
        remote = self.snapshot.source_remote
        note = "" if remote.get("fetch_url") else (
            remote.get("omitted_reason", "") + " The Candidate has no remote; choose one before publishing.")
        reasons = [r.data["reason"] for r in self.journal.records()
                   if r.kind == "STATE" and r.data.get("reason") and state in {S.QUARANTINED, S.HANDOFF_UNKNOWN}]
        return PatchReport(
            candidate_id=self.candidate_id, state=state,
            path=self.ready if state in OWNER_STATES else self.staging,
            commit_message=str(self.initial["commit_message"]),
            changes=tuple((op, path) for op, path in (transforming[-1].data["changes"] if transforming else [])),
            review_required=tuple(reasons + review), receipt=receipt,
            remote_note=note, checks=checks,
            reconstructed=bool(owned and owned[-1].data.get("reconstructed")),
            handoff_token=marker.data["handoff_token"] if marker else "", recorded_state=recorded.value,
            operation_id=last_operation_id(self.journal))

    def _preserved_defects(self) -> list[str]:
        """Name what is wrong with the preserved folders themselves; change nothing."""
        if self.last("STAGING_CREATED") is None:
            return []
        staging, ready = self._presence(self.staging), self._presence(self.ready)
        defects = [f"Another object is at {path}. Bridge did not create it."
                   for path, presence in ((self.staging, staging), (self.ready, ready)) if presence is None]
        if staging is not True and ready is not True:
            defects.append(f"The Candidate folder is not at {self.staging} or {self.ready} any more.")
        elif staging is True:
            try:
                self._require_directory(self.staging)
            except (MetadataDrift, FilesystemError, OSError):
                defects.append("The Git directory of the Candidate is missing or was replaced.")
        return defects

    def _read_marker_quietly(self) -> None:
        durable = self.last("MARKER_DURABLE").data
        with self._open_child(self.ready) as root, root.open_directory(".git") as git_dir, \
                git_dir.open_directory(_MARKER_DIR[0]) as outer, \
                outer.open_directory(_MARKER_DIR[1]) as directory, \
                directory.open_file(_MARKER_NAME) as file:
            if (file.sha256() != durable["sha256"]
                    or not identity_matches(durable["identity"], file.identity)):
                raise MetadataDrift("The handoff marker changed.")

    def _owner_activity(self) -> bool:
        """Positive evidence only: branches or a stash that Bridge did not create or move.

        GitHub Desktop fetches remote branches and tags on its own, so those say
        nothing about the Owner. The one exception is this Candidate's own branch
        on a remote: it exists there only after somebody published it.
        """
        try:
            with self._open_child(self.ready) as root, root.open_directory(".git") as git_dir:
                refs = effective_references(git_dir, take_inventory(git_dir))
            published = re.compile("refs/remotes/[^/]+/" + re.escape(self.branch.removeprefix("refs/heads/")))
            return {name: oid for name, oid in refs.items()
                    if not name.startswith(("refs/remotes/", "refs/tags/")) or published.fullmatch(name)
                    } != {self.branch: self.snapshot.source_commit}
        except Exception:
            return False


# ------------------------------------------------------------------------- operations


def prepare(repo, mission_path, *, runtime: GitRuntime, storage: CandidateStorage | None = None,
            describe=None, operational=None, candidate_id: str | None = None, launch: bool = True,
            desktop: DesktopCli | None = None, checkpoint=lambda stage: None) -> PatchReport:
    """Build, verify and hand off one Patch Candidate from a matching mission."""
    storage = storage or CandidateStorage.default()
    repo = bridge.directory(repo)
    require_consumable(repo, storage)
    operational = Path(operational or Path(__file__).parent).resolve()
    storage.require_separate(repo, operational)
    # The bundle is independent, so the source stays locked only until it exists.
    with bridge.mutation_lock(repo) as lock:
        mission = bridge.package_bytes(mission_path)
        manifest, payload = bridge.package(mission, "manifest.json")
        facts = qualify_source(repo, runtime)
        if describe is not None:
            describe({key: facts.identity[key] for key in ("repo", "branch", "head")})
        bridge.require_mission_identity(repo, facts.identity, manifest, runtime=runtime)
        # Reject an unusable mission before any durable or Git effect exists.
        bridge.plan_changes(manifest, payload, bridge.read_tree(repo, facts.paths))
        candidate_id = candidate_id or secrets.token_hex(8)
        if not _CANDIDATE_ID.match(candidate_id):
            raise Rejected("Invalid Patch Candidate identifier.")
        snapshot = create_snapshot(repo, storage, runtime, facts=facts, lock=lock,
                                   checkpoint=checkpoint)
    with storage.directory("patch", "missions") as directory:
        atomic_write_no_replace(directory, candidate_id + ".zip", mission)
        stored = Path(directory.path_hint) / (candidate_id + ".zip")
    with storage.directory("patch", "journals") as parent, JournalStore.create(
            parent, JOURNAL_TYPE, candidate_id, "STATE", {
                "state": S.BUNDLE_PERSISTED.value, "previous": None, "snapshot": asdict(snapshot),
                "mission_path": str(stored), "mission_sha256": sha256_bytes(mission),
                "commit_message": manifest["commit"], "platform": sys.platform,
            }, durability=storage.durability) as journal, journal.exclusive():
        candidate = PatchCandidate(storage, journal, runtime, checkpoint=checkpoint)
        candidate.advance()
        return _present(candidate, launch=launch, desktop=desktop)


def resume(candidate_id: str, *, runtime: GitRuntime, storage: CandidateStorage | None = None,
           launch: bool = False, desktop: DesktopCli | None = None,
           checkpoint=lambda stage: None) -> PatchReport:
    """Continue or audit a recorded Candidate strictly from durable evidence."""
    storage = storage or CandidateStorage.default()
    if not _CANDIDATE_ID.match(candidate_id):
        raise Rejected("Invalid Patch Candidate identifier.")
    if candidate_id not in list_candidates(storage):
        raise Rejected(f"No Patch Candidate {candidate_id} is recorded.")
    try:
        with storage.directory("patch", "journals") as parent, JournalStore.open(
                parent, JOURNAL_TYPE, candidate_id, durability=storage.durability) as journal, \
                journal.exclusive():
            candidate = PatchCandidate(storage, journal, runtime, checkpoint=checkpoint)
            if candidate.state not in STOPPED:
                completion = last_operation_completion(journal)
                if completion != "ENDED":
                    raise PatchCandidateStopped(
                        f"A Git process of Patch Candidate {candidate_id} is {completion}. Bridge "
                        "only observes until it has ended.", candidate_id=candidate_id,
                        state=candidate.state, path=candidate.staging)
                candidate.advance()
            elif (candidate.state is S.OWNER_OWNED and not candidate._handoff_finished()
                    and candidate._presence(candidate.ready) is True):
                candidate._finish_handoff()
            return _present(candidate, launch=launch, desktop=desktop)
    except (JournalError, FilesystemError, SnapshotReviewRequired) as error:
        # Contradictory evidence cannot be appended to a journal that failed.
        raise PatchCandidateStopped(
            f"Patch Candidate {candidate_id} evidence is inconsistent. {bridge.failure_detail(error)} "
            "All files are preserved for review.", candidate_id=candidate_id,
            state=S.QUARANTINED, path=None, recorded=False) from error


def _present(candidate: PatchCandidate, *, launch: bool, desktop: DesktopCli | None) -> PatchReport:
    report = candidate.audit()
    status = LaunchStatus.NOT_ATTEMPTED
    if launch and report.state in {S.OWNER_OWNED, S.OWNER_ACTIVE} and not report.review_required:
        if candidate._presence(candidate.ready) is not True:
            report = candidate.audit()
            status = LaunchStatus.CANDIDATE_REMOVED
        else:
            status = launch_desktop(desktop or find_desktop(), candidate.ready)
        candidate.journal.append("DESKTOP_LAUNCH", {"status": status.value})
    return replace(report, launch=status)


def list_candidates(storage: CandidateStorage | None = None) -> tuple[str, ...]:
    storage = storage or CandidateStorage.default()
    path = storage.path("patch", "journals")
    if not path.is_dir():
        return ()
    with storage.directory("patch", "journals") as directory:
        return tuple(name for name in directory.list_names() if _CANDIDATE_ID.match(name))


# ------------------------------------------------------------------ repository consumption


def _managed_candidate(paths, storage: CandidateStorage) -> str | None:
    """Return the ID when a path lies inside a managed Patch Candidate folder."""
    root = storage.root.resolve() / "patch"
    for path in paths:
        for area in (root / ".staging", root / ".ready"):
            if path != area and path.is_relative_to(area):
                return path.relative_to(area).parts[0]
    return None


def _named_candidates(git_dir: Path, common: Path) -> set[str]:
    """Collect Candidate IDs that a repository names itself. They are hints, not proof."""
    found = set()
    try:
        for directory in {git_dir, common}:
            head = (directory / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
            found.add(head.removeprefix("ref: refs/heads/" + PATCH_BRANCH_PREFIX))
        branches = common / "refs/heads" / PATCH_BRANCH_PREFIX
        if branches.is_dir():
            found.update(entry.name for entry in branches.iterdir())
        marker = common / MARKER_PATH
        if marker.is_file():
            found.add(str(strict_json(marker.read_bytes())["candidate_id"]))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {name for name in found if _CANDIDATE_ID.match(name)}


def require_consumable(repo, storage: CandidateStorage | None = None) -> None:
    """Allow a Patch Candidate repository only after its recorded handoff.

    The decision comes from the managed path, the journal and the recorded
    directory identity. A branch name alone decides nothing: an ordinary clone
    that contains a Candidate branch stays usable.
    """
    try:
        storage = storage or CandidateStorage.default()
    except JournalError as error:
        raise Rejected(str(error)) from error
    repo = Path(repo).resolve()
    git_dir = bridge.git_directory(repo)
    common = bridge.common_directory(git_dir)
    managed = _managed_candidate((repo, common), storage)
    names = {managed} if managed is not None else _named_candidates(git_dir, common)
    if not names:
        return
    recorded = set(list_candidates(storage))
    for name in names:
        if name in recorded:
            state, same = _recorded_repository(storage, name, common)
            if managed is None and not same:
                continue  # A clone or a fetched branch, not the Candidate itself.
            # The Owner may move the folder; Bridge then records it as removed.
            allowed = CONSUMABLE if managed is not None else OWNER_STATES
            if same and state in allowed:
                continue
            reason = f"is {state.value}" if same else "was replaced by another folder"
        elif managed is None:
            continue
        else:
            reason = "has no record"
        raise Rejected(
            f"This folder belongs to Patch Candidate {name}, which {reason}. It was not handed to you, so "
            "Bridge uses it for review only. Choose Recover Candidates, or prepare a new Candidate.")


def _recorded_repository(storage: CandidateStorage, candidate_id: str, common: Path
                         ) -> tuple[PatchState | None, bool]:
    """Read the recorded state, and whether this Git directory is the recorded one."""
    try:
        with storage.directory("patch", "journals") as parent, JournalStore.open(
                parent, JOURNAL_TYPE, candidate_id, durability=storage.durability) as journal, \
                journal.exclusive():
            candidate = PatchCandidate(storage, journal, None)
            record = candidate.last("GIT_DIRECTORY_CREATED")
            with SafeDirectory.open(common) as directory:
                same = record is not None and identity_matches(record.data["identity"], directory.identity)
            return candidate.state, same
    except JournalBusy as error:
        raise bridge.Busy(f"Another Bridge operation is using Patch Candidate {candidate_id}. "
                          "Wait until it has finished, then try again.") from error
    except (JournalError, FilesystemError, OSError) as error:
        raise Rejected(f"The records of Patch Candidate {candidate_id} cannot be read, so Bridge does not "
                       "use its folder. Choose Recover Candidates.") from error
