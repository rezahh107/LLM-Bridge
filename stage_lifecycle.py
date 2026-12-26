"""Stage lifecycle: apply, capture, identity check, direct Candidate commit and push.

One durable record per stage lives in the Git common directory, so every linked
worktree sees the same history. It changes only under the repository's
MutationLock. The Owner's index is never used to compute an Expected Tree.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

import bridge
from bridge import Rejected
from git_runtime import (
    ConfigOverride, GitRepositoryContext, GitRuntime, GitRuntimeError, RepositoryEnvironment,
)
import stage_package as package

STATE_FOLDER = "llm-bridge"
RESULTS = ("BASELINE", "MATCH", "SYNC_OK", "RESTORED", "MISMATCH")
STALE_MAIN = " origin/main could not be refreshed, so the local reference may be stale."
RECOVERY_STEPS = (
    "Close editors and other Git tools. Save a copy of any edit of your own. "
    "In GitHub Desktop, discard all changes of this repository. "
    "Then choose Recover Candidates in Bridge, which checks that every file is back at HEAD, "
    "and apply the same ZIP again.")
S = package.STAGE_BRANCH_PREFIX


# ------------------------------------------------------------------ durable stage state


def state_path(common: Path, stage_id: str) -> Path:
    return common / STATE_FOLDER / f"{package.parse_stage_id(stage_id)}.json"


def load_state(common: Path, stage_id: str) -> dict[str, object]:
    path = state_path(common, stage_id)
    try:
        info = bridge.file_info(path)
        if info is None:
            return {"version": 1, "stage_id": stage_id, "pending": None, "confirmed": [],
                    "last_confirmed_head": None, "last_confirmed_mission": None,
                    "last_confirmed_rev": None, "last_applied": None}
        state = json.loads(path.read_bytes().decode("utf-8"), object_pairs_hook=bridge.json_object)
        pending, confirmed = state["pending"], state["confirmed"]
        for record in [*confirmed, *([pending] if pending is not None else [])]:
            if record["mission"] is not None:
                package.mission_order(record["mission"], record["rev"])
        last = confirmed[-1]["head"] if confirmed else None
        ceiling = (state["last_confirmed_mission"], state["last_confirmed_rev"])
        if (state["version"] != 1 or state["stage_id"] != stage_id or state["last_confirmed_head"] != last
                or (ceiling[0] is None) != (ceiling[1] is None)):
            raise ValueError("inconsistent record")
        if ceiling[0] is not None:
            package.mission_order(*ceiling)
        return state
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise Rejected(f"STAGE_STATE_DAMAGED: Bridge cannot read its record {path}. Nothing was changed. "
                       "Keep the file and share this result.") from error


def save_state(common: Path, state: dict[str, object]) -> None:
    path = state_path(common, state["stage_id"])
    path.parent.mkdir(exist_ok=True)
    bridge.directory(path.parent)
    bridge.save_file(path, bridge.encode(state) + b"\n", None, root=common,
                     replace=bridge.file_info(path) is not None,
                     before_publish=lambda: None, on_publish=lambda mode: None)


def applied_record(record: dict[str, object] | None) -> dict[str, object] | None:
    """The public last_applied fields of a pending or confirmed record."""
    if record is None or record["mission"] is None:
        return None
    return {key: record[key] for key in ("mission", "rev", "base_head", "mission_zip_sha256", "review")}


def confirm(state: dict[str, object], record: dict[str, object]) -> None:
    """Append one confirmed Head. The highest confirmed mission and revision never decrease."""
    state["confirmed"].append(record)
    state["last_confirmed_head"] = record["head"]
    state["last_applied"] = applied_record(record)
    if record["mission"] is not None:
        order = package.mission_order(record["mission"], record["rev"])
        if (state["last_confirmed_mission"] is None or order > package.mission_order(
                state["last_confirmed_mission"], state["last_confirmed_rev"])):
            state["last_confirmed_mission"], state["last_confirmed_rev"] = record["mission"], record["rev"]


# ------------------------------------------------------------------ repository reads


class Reader:
    """Exact read-only Git questions about one repository."""

    def __init__(self, repo: Path, runtime: GitRuntime):
        self.repo, self.runtime = repo, runtime

    def run(self, *args: str, allowed=(0,)):
        try:
            return self.runtime.execute(args, cwd=self.repo, profile="stage-read", allowed_exit_codes=allowed)
        except GitRuntimeError as error:
            raise Rejected(bridge._runtime_git_failure(args[0], error)) from error

    def text(self, *args: str) -> str:
        return self.run(*args).stdout.decode("utf-8").strip()

    def reference(self, name: str) -> str | None:
        result = self.run("rev-parse", "--verify", "--quiet", name, allowed=(0, 1))
        return result.stdout.decode("ascii").strip() or None

    def ancestor(self, older: str, newer: str) -> bool:
        return self.run("merge-base", "--is-ancestor", older, newer, allowed=(0, 1)).record.exit_code == 0

    def tree(self, commit: str) -> str:
        return self.text("rev-parse", "--verify", commit + "^{tree}")

    def parents(self, commit: str) -> list[str]:
        return self.text("rev-parse", commit + "^@").split()

    def count(self, older: str, newer: str, *, merges=False) -> int:
        return int(self.text("rev-list", *(["--merges"] if merges else []), "--count", f"{older}..{newer}"))

    def changes(self, older: str, newer: str) -> list[tuple[str, str]]:
        return _name_status(self.run("diff", "--name-status", "--no-renames", "-z", older, newer).stdout)

    def linear(self, older: str, newer: str) -> bool:
        return self.ancestor(older, newer) and self.count(older, newer, merges=True) == 0


def _name_status(raw: bytes) -> list[tuple[str, str]]:
    fields = bridge.nul(raw)
    return sorted(zip(fields[::2], fields[1::2], strict=True), key=lambda change: change[1])


def merged_tree(repo: Path, common: Path, first: str, second: str, runtime: GitRuntime) -> str | None:
    """The tree of an untouched merge, or None for a conflict. No object enters the repository."""
    with tempfile.TemporaryDirectory(prefix="llm-bridge-merge-") as objects:
        try:
            result = runtime.execute(
                ("merge-tree", "--write-tree", first, second), cwd=repo, profile="stage-merge",
                allowed_exit_codes=(0, 1),
                repository_environment=RepositoryEnvironment(None, Path(objects).resolve(), common / "objects"))
        except GitRuntimeError as error:
            raise Rejected(bridge._runtime_git_failure("merge-tree", error)) from error
    # Git also answers 1 when it cannot read a commit, but only a real conflict prints a tree.
    if not (found := result.stdout.decode("utf-8", "replace").split("\n", 1)[0]):
        raise Rejected("Git could not compare the merge, because it cannot read one of its commits.")
    return found if result.record.exit_code == 0 else None


# ------------------------------------------------------------------ network reads


def remote_heads(repo: Path, *names: str) -> dict[str, str] | None:
    """Read branches of origin with the Owner's own Git setup, or None if it cannot answer."""
    try:
        raw = bridge.git(repo, "ls-remote", "origin", *("refs/heads/" + name for name in names),
                         profile="sync-legacy", noninteractive=True)
    except (Rejected, subprocess.SubprocessError, OSError):
        return None
    found = dict(reversed(line.split("\t", 1)) for line in raw.decode("utf-8").splitlines() if "\t" in line)
    return {name: found["refs/heads/" + name] for name in names if "refs/heads/" + name in found}


def refresh_main(repo: Path, lock: bridge.MutationLock) -> bool:
    """Fetch only origin/main. The checkout, local branches and tags stay unchanged."""
    try:
        bridge.sync_hooks(repo)  # Fetch would run a configured reference hook of the Owner.
        bridge.git(repo, "fetch", "--no-tags", "--no-prune", "--no-recurse-submodules", "--no-auto-maintenance",
                   "--no-write-fetch-head", "--refmap=", "--", "origin",
                   "+refs/heads/main:refs/remotes/origin/main",
                   profile="sync-legacy", noninteractive=True, lock=lock)
        return True
    except (Rejected, subprocess.SubprocessError, OSError):
        return False


# ------------------------------------------------------------------ zero-write preconditions


@dataclass(frozen=True)
class Checkout:
    """The clean stage checkout that every precondition was proven for."""

    repo: Path
    common: Path
    git: tuple  # The state that bridge.git_state returned.
    base: dict[str, bytes]
    state: dict[str, object]

    @property
    def head(self) -> str:
        return self.git[0]["head"]


def successor(repo: Path, common: Path, stage_id: str, runtime: GitRuntime) -> str | None:
    """Return a later stage of the same number, such as X-STG-002B after X-STG-002."""
    names = {reference.split("/stage/", 1)[-1] for reference in bridge.git(
        repo, "for-each-ref", "--format=%(refname)", "refs/heads/stage/", "refs/remotes/origin/stage/",
        runtime=runtime).decode("utf-8").splitlines()}
    folder = common / STATE_FOLDER
    if folder.is_dir():
        names.update(path.stem for path in folder.glob("*.json"))
    number = re.match(r"[A-Z0-9]+-STG-[0-9]{3}", stage_id)[0]
    later = sorted(name for name in names if re.fullmatch(re.escape(number) + "[A-Z]?", name) and name > stage_id)
    return later[-1] if later else None


def require_recovered(repo: Path, notify) -> None:
    try:
        bridge.require_ready(repo, notify)
    except Rejected as error:
        raise Rejected(f"RECOVERY_REQUIRED: {error} {RECOVERY_STEPS}") from error


def require_stage_head(state: dict[str, object], mission: package.StageMission, head: str) -> None:
    if not head.startswith(mission.base_head):
        raise Rejected(f"HEAD_MISMATCH: The mission needs {mission.base_head[:7]}, but HEAD is {head[:7]}.")
    # Deliberately no comparison with last_confirmed_head: after a MISMATCH the
    # reviewer may accept the new HEAD as the base of the next mission.
    order = mission.name.order
    if state["last_confirmed_mission"] is not None and order <= package.mission_order(
            state["last_confirmed_mission"], state["last_confirmed_rev"]):
        raise Rejected(f"STALE_MISSION: {state['last_confirmed_mission']}-r{state['last_confirmed_rev']} "
                       "is already confirmed.")
    pending = state["pending"]
    if pending is not None and order < package.mission_order(pending["mission"], pending["rev"]):
        raise Rejected(f"STALE_MISSION: {pending['mission']}-r{pending['rev']} was already applied after it.")


def ignored_additions(repo: Path, mission: package.StageMission, base: dict[str, bytes],
                      runtime: GitRuntime) -> set[str]:
    """Ask real Git about new files only, under the current rules and under the mission's own rules."""
    additions = [path for status, path in mission.changes if status == "A"]
    found = bridge.ignored(repo, additions, runtime=runtime)
    rules = {path: data for path, data in {**base, **mission.payload}.items()
             if path.rsplit("/", 1)[-1] == ".gitignore" and ("D", path) not in mission.changes}
    if additions and any(path.rsplit("/", 1)[-1] == ".gitignore" for _, path in mission.changes):
        with tempfile.TemporaryDirectory(prefix="llm-bridge-ignore-") as temporary:
            empty, work = (Path(temporary).resolve() / name for name in ("repository", "rules"))
            empty.mkdir()
            work.mkdir()
            _write_files(work, rules)
            bridge.git(empty, "init", "--quiet", "--template=", runtime=runtime, profile="temporary-init")
            found |= bridge.ignored(empty, additions, work=work, runtime=runtime)
    return found


def _write_files(root: Path, files: dict[str, bytes]) -> None:
    for path, data in files.items():
        full = root / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(data)


def require_applicable(repo: Path, mission: package.StageMission, *, runtime: GitRuntime, notify,
                       describe=None) -> Checkout:
    """Prove every precondition. Nothing in the repository has changed when this fails."""
    require_recovered(repo, notify)
    meta, *_ = bridge.git_state(repo, clean=False, runtime=runtime)
    if describe is not None:
        describe({key: meta[key] for key in ("repo", "branch", "head")})
    common = bridge.common_directory(bridge.git_directory(repo))
    if meta["branch"] != S + mission.name.stage_id:
        raise Rejected(f"WRONG_BRANCH: The mission belongs to {S + mission.name.stage_id}, "
                       f"but the repository is on {meta['branch']}.")
    if (later := successor(repo, common, mission.name.stage_id, runtime)) is not None:
        raise Rejected(f"STAGE_RETIRED: {later} has replaced {mission.name.stage_id}.")
    state = load_state(common, mission.name.stage_id)
    if not re.fullmatch(r"[0-9a-f]{40}", meta["head"]):
        raise Rejected("Stage missions need a repository with SHA-1 commit identifiers.")
    require_stage_head(state, mission, meta["head"])
    checked = bridge.git_state(repo, clean=True, runtime=runtime)
    bridge.verify_index_bytes(repo, checked[1], runtime=runtime)
    base = bridge.read_tree(repo, checked[2])
    tracked = {path.lower(): path for path in base}
    for status, path in mission.changes:
        if status == "A":
            if path.lower() in tracked:
                raise Rejected(f"ADDED_FILE_ALREADY_EXISTS: {tracked[path.lower()]!r} is already tracked.")
        elif path not in base:
            raise Rejected(f"FILE_NOT_TRACKED: {path!r} is marked {status}, but the base does not have it.")
        elif status == "M" and package.same_text(base[path], mission.payload[path]):
            raise Rejected(f"UNCHANGED_FILE_MARKED_M: {path!r} has no change.")
    if excluded := ignored_additions(repo, mission, base, runtime):
        raise Rejected(f"IGNORED_FILE: The repository's ignore rules exclude {sorted(excluded)[0]!r}. "
                       "Send a rule change in its own mission first.")
    if flagged := package.credential_parts(mission.payload):
        bridge.report_notice(notify, "Review before you commit or push; these files of the mission look like they "
                             "contain a credential: " + ", ".join(flagged[:10]))
    return Checkout(repo, common, checked, base, state)


# ------------------------------------------------------------------ Expected Tree and Apply


def expected_tree(git_dir: Path, worktree: Path, head: str, changes, *, runtime: GitRuntime,
                  lock: bridge.MutationLock) -> str:
    """Compute the tree of a commit of exactly these paths, without the Owner's index.

    The temporary index and any lock of it disappear with their private folder.
    """
    with tempfile.TemporaryDirectory(prefix="llm-bridge-index-") as temporary:
        environment = RepositoryEnvironment(index_file=Path(temporary).resolve() / "index")

        def run(*args: str, input_data: bytes | None = None) -> str:
            try:
                return runtime.execute(
                    args, cwd=worktree, profile="stage-tree", input_data=input_data,
                    repository_environment=environment, lifecycle_observer=lock.observe,
                    repository_context=GitRepositoryContext(git_dir, worktree),
                ).stdout.decode("ascii").strip()
            except GitRuntimeError as error:
                raise Rejected(bridge._runtime_git_failure(args[0], error)) from error

        run("read-tree", head)
        run("add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul",
            input_data="".join(f":(literal){path}\0" for _, path in changes).encode("utf-8"))
        return run("write-tree")


def require_exact_tree(reader: Reader, head: str, tree: str, mission: package.StageMission) -> None:
    if tuple(reader.changes(head, tree)) != mission.changes:
        raise Rejected("Git would record other changes than the mission names. Check .gitattributes.")


def pending_record(mission: package.StageMission, head: str, tree: str,
                   candidate: str | None = None) -> dict[str, object]:
    """``candidate`` is the one commit that Bridge itself built for this mission."""
    return {"candidate": candidate, "mission": mission.name.mission, "rev": mission.name.rev, "base_head": head,
            "expected_tree": tree, "mission_zip_sha256": mission.zip_sha256, "review": mission.review,
            "manifest": mission.manifest}


@contextmanager
def _operation(repo, runtime: GitRuntime | None, storage=None, held=None):
    repo = bridge.directory(repo)
    bridge.require_consumable(repo, storage)
    if runtime is None:
        with GitRuntime() as owned, bridge.mutation_lock(repo, held) as lock:
            yield repo, owned, lock
    else:
        with bridge.mutation_lock(repo, held) as lock:
            yield repo, runtime, lock


def apply_mission(repo, mission_path, key: str, *, operational=None, notify=None, describe=None,
                  runtime: GitRuntime | None = None, storage=None) -> bridge.ApplyResult:
    """Apply one keyed Stage Mission to the working tree, or change nothing."""
    path = Path(mission_path)
    mission = package.read_mission(path.name, bridge.package_bytes(path), key)
    operational = Path(operational or Path(__file__).parent).resolve()
    repo = bridge.directory(repo)
    if operational.is_relative_to(repo) or repo.is_relative_to(operational):
        raise Rejected("Use a separate Bridge folder outside the development checkout.")
    with _operation(repo, runtime, storage) as (repo, runtime, lock):
        checkout = require_applicable(repo, mission, runtime=runtime, notify=notify, describe=describe)

        def record_pending():
            tree = expected_tree(bridge.git_directory(repo), repo, checkout.head, mission.changes,
                                 runtime=runtime, lock=lock)
            require_exact_tree(Reader(repo, runtime), checkout.head, tree, mission)
            checkout.state["pending"] = pending_record(mission, checkout.head, tree)
            save_state(checkout.common, checkout.state)

        # The one tracked-file transaction of Bridge, with its backup and rollback.
        manifest = {"base": bridge.hashes(checkout.base), "commit": mission.commit_message, "changes": [
            {"op": status, "path": name,
             **({"sha256": bridge.digest(checkout.base[name])} if status != "A" else {}),
             **({"new_sha256": bridge.digest(mission.payload[name])} if status != "D" else {})}
            for status, name in mission.changes]}
        try:
            return bridge.apply_changes(repo, manifest, mission.payload, checkout.git, notify=notify,
                                        runtime=runtime, finalize=record_pending)
        except bridge.ApplyFailed as error:
            if error.restored:
                raise
            raise bridge.ApplyFailed(error.detail, restored=False, readiness=error.readiness, recovery=error.recovery,
                                     status="RECOVERY_REQUIRED", guidance=RECOVERY_STEPS) from error


# ------------------------------------------------------------------ identity check


@dataclass(frozen=True)
class Verdict:
    check: dict[str, object]
    sync: dict[str, object] | None
    applied: dict[str, object] | None  # The record of the mission that is effective at HEAD.


def evaluate(reader: Reader, common: Path, state: dict[str, object], branch: str, head: str,
             main: str | None, note: str = "") -> Verdict:
    """Classify HEAD in the fixed order and update ``state`` for every confirmed result."""
    pending = state["pending"]
    last = state["confirmed"][-1] if state["confirmed"] else None

    def check(result: str, reason: str, *, commits=None, restored_to=None, eol_only=False):
        return {"result": result, "reason": reason + note, "commits_since_base": commits,
                "restored_to": restored_to, "eol_only": eol_only}

    def confirmed(value, record, sync=None) -> Verdict:
        entry = {**record, "head": head, "tree": reader.tree(head), "identity_check": value, "sync": sync}
        confirm(state, entry)
        return Verdict(value, sync, entry if entry["mission"] is not None else None)

    blank = dict.fromkeys(("mission", "rev", "base_head", "mission_zip_sha256", "review", "manifest"))
    # 1. BASELINE
    if pending is None and state["last_confirmed_mission"] is None and main and reader.ancestor(head, main):
        value = check("BASELINE", "No mission yet; HEAD is on the history of origin/main.", commits=0)
        if last is not None and last["head"] == head:
            return Verdict(value, None, None)
        return confirmed(value, blank)
    # 2. The verdict of an unchanged HEAD stays the same.
    if last is not None and last["head"] == head:
        return Verdict(last["identity_check"], last["sync"], last if last["mission"] is not None else None)
    # 3. MATCH
    reason = "HEAD is not explained by an applied mission."
    if pending is not None and branch == S + state["stage_id"]:
        base = pending["base_head"]
        if head == base:
            reason = "The applied mission has not been committed."
        elif not reader.linear(base, head):
            reason = "HEAD does not follow the mission base without a merge."
        else:
            wanted = sorted(((item["status"], package.clean_path(item["path"]))
                             for item in pending["manifest"]["changes"]), key=lambda change: change[1])
            commits = reader.count(base, head)
            if reader.changes(base, head) != wanted:
                reason = "The committed files differ from the files that the mission names."
            else:
                exact = reader.tree(head) == pending["expected_tree"]
                if exact or not reader.run("diff", "--no-ext-diff", "--no-textconv", "--ignore-cr-at-eol",
                                           pending["expected_tree"], reader.tree(head)).stdout:
                    state["pending"] = None
                    return confirmed(check(
                        "MATCH", "HEAD has exactly the content of the mission." if exact else
                        "HEAD differs from the mission only in line endings.",
                        commits=commits, eol_only=not exact), pending)
                reason = "The committed content differs from the content of the mission."
    # 4. SYNC_OK
    parents = reader.parents(head)
    if last is not None and len(parents) == 2:
        if parents[0] == last["head"] and main and reader.ancestor(parents[1], main):
            if merged_tree(reader.repo, common, *parents, reader.runtime) == reader.tree(head):
                fork = reader.text("merge-base", *parents)
                sides = [{path for _, path in reader.changes(fork, parent)} for parent in parents]
                return confirmed(check("SYNC_OK", "HEAD is an unmodified merge of origin/main."),
                                 last, {"overlap_paths": sorted(sides[0] & sides[1])})
            reason = "The merge commit has other content than an unmodified merge of origin/main."
        else:
            reason = "The merge does not join the last confirmed HEAD with origin/main."
    # 5. RESTORED
    if last is not None and reader.linear(last["head"], head):
        tree = reader.tree(head)
        origin = next((entry for entry in reversed(state["confirmed"]) if entry["tree"] == tree), None)
        if origin is not None:
            state["pending"] = None
            return confirmed(check("RESTORED", "HEAD has the content of an earlier confirmed HEAD.",
                                   restored_to=origin["head"]), origin)
    # 6. MISMATCH changes nothing in the record.
    applied = last
    if pending is not None and pending["base_head"] != head and reader.ancestor(pending["base_head"], head):
        applied = pending
    return Verdict(check("MISMATCH", reason), None,
                   applied if applied is not None and applied["mission"] is not None else None)


# ------------------------------------------------------------------ canonical Capture


@dataclass(frozen=True)
class CaptureResult:
    path: Path
    meta: dict[str, object]

    def summary(self) -> str:
        check, applied = self.meta["identity_check"], self.meta["last_applied"]
        lines = [f"Stage Snapshot saved to {self.path}", f"Identity check {check['result']}: {check['reason']}",
                 f"Last mission {applied['mission']}-r{applied['rev']} ({applied['review']})" if applied
                 else "Last mission: none"]
        if check["restored_to"]:
            lines.append(f"Restored to {check['restored_to']}")
        if self.meta["sync"] and self.meta["sync"]["overlap_paths"]:
            lines.append("Changed on both sides: " + ", ".join(self.meta["sync"]["overlap_paths"]))
        if self.meta["binary_files"]:
            lines.append(f"{len(self.meta['binary_files'])} binary files are listed without their content.")
        return "\n".join(lines)


def snapshot_name(stage_id: str, head: str) -> str:
    return f"{stage_id}_SNAP_{head[:7]}.zip"


def capture(repo, folder, *, notify=None, describe=None, runtime: GitRuntime | None = None,
            storage=None) -> CaptureResult:
    """Write the canonical Snapshot of a clean and pushed stage branch."""
    with _operation(repo, runtime, storage) as (repo, runtime, lock):
        require_recovered(repo, notify)
        meta, index, paths = bridge.git_state(repo, clean=True, runtime=runtime)
        stage_id, head = package.stage_of_branch(meta["branch"]), meta["head"]
        if stage_id is None:
            raise Rejected(f"WRONG_BRANCH: {meta['branch']} is not a stage branch.")
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            raise Rejected("Stage Snapshots need a repository with SHA-1 commit identifiers.")
        if describe is not None:
            describe({key: meta[key] for key in ("repo", "branch", "head")})
        output = bridge.outside(bridge.directory(folder) / snapshot_name(stage_id, head), repo)
        if os.path.lexists(output):
            raise Rejected(f"{output.name} already exists in this folder. Move it or choose another folder.")
        bridge.verify_index_bytes(repo, index, runtime=runtime)
        files = bridge.read_tree(repo, paths)
        reader = Reader(repo, runtime)
        heads, note = remote_heads(repo, meta["branch"], "main"), ""
        # Offline, only the reference that the last push or fetch left can prove the push.
        pushed = (heads.get(meta["branch"]) if heads is not None
                  else reader.reference("refs/remotes/origin/" + meta["branch"]))
        if pushed != head:
            raise Rejected("NOT_PUSHED: Push this branch first. The Snapshot must show the commit that CI tests."
                           if heads is not None else
                           "NOT_PUSHED: Bridge cannot reach origin, and nothing shows that HEAD was pushed.")
        if heads is None or "main" in heads and not refresh_main(repo, lock):
            note = STALE_MAIN
        if (bridge.git_state(repo, clean=True, runtime=runtime) != (meta, index, paths)
                or bridge.read_tree(repo, paths) != files):
            raise Rejected("The repository changed during capture. Capture a fresh snapshot.")
        common = lock.common
        state = load_state(common, stage_id)
        verdict = evaluate(reader, common, state, meta["branch"], head,
                           reader.reference("refs/remotes/origin/main"), note)
        document = describe_head(reader, meta, files, verdict)
        text = {path: data for path, data in files.items() if not package.is_binary(data)}
        entries = package.snapshot_entries(
            document, text, verdict.applied["manifest"] if verdict.applied is not None else None)
        if flagged := package.credential_parts(entries):
            bridge.report_notice(notify, "Review before sharing; these parts of the Snapshot look like they contain "
                                 "a credential: " + ", ".join(flagged[:10]))
        save_state(common, state)
        package.write_snapshot(output, entries)
        return CaptureResult(output, document)


def describe_head(reader: Reader, meta, files: dict[str, bytes], verdict: Verdict) -> dict[str, object]:
    head = meta["head"]
    parents = reader.parents(head)
    merge = len(parents) > 1
    changed = [] if merge else _name_status(reader.run(
        "diff-tree", "--root", "--no-commit-id", "--name-status", "--no-renames", "-r", "-z", head).stdout)
    patch = None if merge else reader.run(
        "diff-tree", "--root", "-p", "--binary", "--no-ext-diff", "--no-textconv", "--full-index", head).stdout
    return {
        "version": 3, "bridge_version": bridge.VERSION,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        **{key: meta[key] for key in ("repo", "origin", "branch", "head")},
        "parent_heads": parents,
        "last_commit_changed_paths": [{"path": path, "status": status} for status, path in changed],
        "last_commit_diff_hash": None if patch is None else "sha256:" + bridge.digest(patch),
        "last_applied": applied_record(verdict.applied),
        "identity_check": verdict.check, "sync": verdict.sync,
        "hashes": bridge.hashes(files),
        "binary_files": [{"path": path, "size": len(data)} for path, data in sorted(files.items())
                         if package.is_binary(data)],
    }


# ------------------------------------------------------------------ direct Candidate commit and push


@dataclass(frozen=True)
class CandidateCommit:
    stage_id: str
    commit: str
    tree: str
    parent: str
    changes: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class PushResult:
    status: str  # PUSHED, ALREADY_PRESENT, NOT_PUSHED or UNKNOWN; only the first two are proven.
    commit: str
    remote_head: str | None
    detail: str

    @property
    def present(self) -> bool:
        return self.status in {"PUSHED", "ALREADY_PRESENT"}


def candidate_reference(stage_id: str) -> str:
    return "refs/bridge/stage/" + package.parse_stage_id(stage_id)


def _owner_identity(repo: Path) -> tuple[ConfigOverride, ...]:
    """Commits belong to the Owner, so their name comes from the Owner's own Git setup."""
    values = []
    for key in ("user.name", "user.email"):
        value = bridge.git(repo, "config", "--get", key, allowed=(0, 1), profile="sync-legacy").decode("utf-8").strip()
        if not value:
            raise Rejected(f"NO_COMMIT_IDENTITY: Set your Git {key} in GitHub Desktop first.")
        values.append(ConfigOverride(key, value, "Owner commit identity"))
    return tuple(values)


def create_candidate(repo, filename: str, raw: bytes, key: str, *, notify=None,
                     runtime: GitRuntime | None = None, storage=None) -> CandidateCommit:
    """Build one commit of a keyed mission. Working tree, index and branches stay unchanged."""
    mission = package.read_mission(filename, raw, key)
    with _operation(repo, runtime, storage) as (repo, runtime, lock):
        checkout = require_applicable(repo, mission, runtime=runtime, notify=notify)
        identity = _owner_identity(repo)
        reader = Reader(repo, runtime)
        executable = {entry.split("\t", 1)[1] for entry in checkout.git[1] if entry.startswith("100755 ")}
        with tempfile.TemporaryDirectory(prefix="llm-bridge-candidate-") as temporary:
            work = Path(temporary).resolve()
            _write_files(work, mission.payload)
            for path in executable & mission.payload.keys():
                (work / path).chmod(0o755)
            tree = expected_tree(bridge.git_directory(repo), work, checkout.head, mission.changes,
                                 runtime=runtime, lock=lock)
        require_exact_tree(reader, checkout.head, tree, mission)

        def run(*args: str, input_data=None, overrides=()) -> str:
            try:
                return runtime.execute(args, cwd=repo, profile="stage-commit", input_data=input_data,
                                       overrides=overrides, lifecycle_observer=lock.observe,
                                       ).stdout.decode("ascii").strip()
            except GitRuntimeError as error:
                raise Rejected(bridge._runtime_git_failure(args[0], error)) from error

        commit = run("commit-tree", tree, "-p", checkout.head, "-F", "-", overrides=identity,
                     input_data=mission.commit_message.encode("utf-8"))
        if (reader.parents(commit), reader.tree(commit)) != ([checkout.head], tree):
            raise Rejected("The new commit differs from the mission. It was not kept.")
        # The reference only keeps the commit alive. The record makes it a Candidate: push refuses
        # any other commit, so an interruption between these two steps publishes nothing.
        run("update-ref", "--no-deref", candidate_reference(mission.name.stage_id), commit)
        checkout.state["pending"] = pending_record(mission, checkout.head, tree, commit)
        save_state(checkout.common, checkout.state)
        return CandidateCommit(mission.name.stage_id, commit, tree, checkout.head, mission.changes)


def push(repo, stage_id: str, *, source: str = "candidate", notify=None, runtime: GitRuntime | None = None,
         storage=None) -> PushResult:
    """Push once to stage/<Stage-ID> without force, and believe only what origin then reports."""
    package.parse_stage_id(stage_id)
    branch = S + stage_id
    with _operation(repo, runtime, storage) as (repo, runtime, lock):
        require_recovered(repo, notify)
        common, reader = lock.common, Reader(repo, runtime)
        if (later := successor(repo, common, stage_id, runtime)) is not None:
            raise Rejected(f"STAGE_RETIRED: {later} has replaced {stage_id}.")
        reference = {"candidate": candidate_reference(stage_id), "branch": "refs/heads/" + branch}.get(source)
        commit = reader.reference(reference) if reference else None
        if commit is None:
            raise Rejected(f"NOTHING_TO_PUSH: There is no {source} commit for {stage_id}.")
        state = load_state(common, stage_id)
        if source == "candidate":
            confirm_candidate(reader, common, state, branch, commit)
        before = remote_heads(repo, branch)
        if before is None:
            raise Rejected("NO_REMOTE_READBACK: Bridge cannot read origin, so it did not push.")
        status, detail = "ALREADY_PRESENT", "origin already has this commit."
        if before.get(branch) != commit:
            status, detail = _push_once(repo, commit, branch, lock)
        after = before if status == "ALREADY_PRESENT" else remote_heads(repo, branch)
        remote = after.get(branch) if after is not None else None
        if status != "ALREADY_PRESENT":
            if remote == commit:
                status, detail = "PUSHED", "origin reports the pushed commit."
            elif after is None:
                status, detail = "UNKNOWN", "origin cannot be read back. Do not push again before it can."
            elif remote == before.get(branch):
                status = "NOT_PUSHED"
            else:
                status, detail = "UNKNOWN", "origin reports another commit. Inspect the branch before any retry."
        if status in {"PUSHED", "ALREADY_PRESENT"} and source == "candidate":
            save_state(common, state)
        return PushResult(status, commit, remote, detail)


def confirm_candidate(reader: Reader, common: Path, state: dict[str, object], branch: str, commit: str) -> None:
    """Prove the Candidate before it leaves this computer. The caller saves ``state`` after the push."""
    pending = state["pending"]
    if state["last_confirmed_head"] != commit and (pending is None or pending.get("candidate") != commit):
        raise Rejected("CANDIDATE_NOT_RECORDED: The stage record does not know this Candidate commit. "
                       "Nothing was pushed. Build the Candidate again.")
    verdict = evaluate(reader, common, state, branch, commit, reader.reference("refs/remotes/origin/main"))
    if verdict.check["result"] == "MISMATCH":
        raise Rejected("CANDIDATE_MISMATCH: The Candidate commit does not match the stage record. "
                       "Nothing was pushed. " + verdict.check["reason"])
    # Local work after the Candidate would diverge from the branch on origin. A branch that already
    # has the Candidate cannot.
    local = reader.reference("refs/heads/" + branch)
    if local is None or [local] != reader.parents(commit) and not reader.ancestor(commit, local):
        raise Rejected(f"LOCAL_BRANCH_MOVED: Your local {branch} is no longer at the base of the Candidate. "
                       "Nothing was pushed. Undo the later commit, or ask for a mission on the new HEAD.")


def _push_once(repo: Path, commit: str, branch: str, lock: bridge.MutationLock) -> tuple[str, str]:
    try:
        bridge.git(repo, "push", "--no-follow-tags", "--no-recurse-submodules", "origin",
                   f"{commit}:refs/heads/{branch}", profile="sync-legacy", noninteractive=True, lock=lock)
        return "PUSHED", ""
    except subprocess.TimeoutExpired:
        return "UNKNOWN", "The push timed out, and origin still has the previous commit."
    except (Rejected, subprocess.SubprocessError, OSError) as error:
        return "UNKNOWN", "The push was refused. " + bridge.failure_detail(error)
