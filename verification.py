"""Independent Expected Tree and working-tree verification for Candidates.

The Expected Tree is computed only from the verified baseline tree and the
expected output bytes, never from the Candidate's files. Git writes into a
private index and object directory; the Candidate object database is a read-only
alternate. Tree identity and working-tree bytes are separate proofs.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
from typing import Mapping

from filesystem import FilesystemError, SafeDirectory, atomic_write_no_replace, sha256_bytes
from git_metadata import GitEffectUnproven, run_recorded
from git_runtime import GitRepositoryContext, GitRuntime, GitRuntimeError, RepositoryEnvironment
from journal_store import (
    CandidateStorage, JournalStore, canonical_json, identity_matches, stable_identity,
)

EOL_POLICY_ID = "bytes-or-crlf-to-lf-v1"


class VerificationFailed(RuntimeError):
    """The Candidate or its verification evidence differs from the expectation."""

    owner_message = True  # Written for the Owner; holds no private data.


@dataclass(frozen=True)
class ExpectedFile:
    """Exact expected output; ``mode`` is the Git mode, never an ACL guess."""

    data: bytes
    mode: str = "100644"


@dataclass(frozen=True)
class ExpectedTreeResult:
    verification_id: str
    tree_oid: str
    objects: dict[str, str]  # New object ID -> type; everything else is baseline.
    normalized: tuple[str, ...]


def worktree_manifest(files: Mapping[str, ExpectedFile]) -> list[dict[str, object]]:
    """Return the canonical complete list of expected working-tree files."""
    return [{"path": path, "type": "file", "mode": item.mode, "size": len(item.data),
             "sha256": sha256_bytes(item.data)} for path, item in sorted(files.items())]


def manifest_sha256(files: Mapping[str, ExpectedFile]) -> str:
    return sha256_bytes(canonical_json(worktree_manifest(files)))


def object_id(kind: str, data: bytes, object_format: str) -> str:
    return hashlib.new(object_format, f"{kind} {len(data)}\0".encode("ascii") + data).hexdigest()


def read_worktree(root: Path, *, git_entry: str = "directory") -> dict[str, tuple[bytes, bool]]:
    """Read every working-tree file through no-follow handles.

    The result includes ignored, generated and empty-directory surprises: an
    empty directory is reported as an error because Git cannot represent it.
    """
    files: dict[str, tuple[bytes, bool]] = {}

    def walk(directory: SafeDirectory, prefix: str) -> None:
        names = directory.list_names()
        if prefix and not names:
            raise VerificationFailed(f"Unexpected empty directory: {prefix[:-1]!r}.")
        for name in names:
            path = prefix + name
            if path == ".git":
                continue  # Its type and identity are checked by the caller.
            info = os.lstat(os.path.join(directory.path_hint, name))
            try:
                if stat.S_ISDIR(info.st_mode):
                    with directory.open_directory(name) as child:
                        walk(child, path + "/")
                else:
                    with directory.open_file(name) as file:
                        data = file.read_all(max(file.identity.size, 1))
                        files[path] = (data, os.name != "nt" and bool(info.st_mode & 0o111))
            except (FilesystemError, OSError) as error:
                raise VerificationFailed(
                    f"Working-tree entry {path!r} cannot be verified ({type(error).__name__}).") from error

    with SafeDirectory.open(root) as directory:
        info = os.lstat(os.path.join(directory.path_hint, ".git"))
        if git_entry == "directory" and not stat.S_ISDIR(info.st_mode):
            raise VerificationFailed("The Candidate .git entry is not a real directory.")
        if git_entry == "file" and not stat.S_ISREG(info.st_mode):
            raise VerificationFailed("The Candidate .git entry is not a worktree pointer.")
        walk(directory, "")
    return files


def verify_worktree(root: Path, expected: Mapping[str, ExpectedFile], *,
                    git_entry: str = "directory") -> None:
    """Require exactly the expected paths, bytes and (where native) modes."""
    actual = read_worktree(root, git_entry=git_entry)
    missing, extra = sorted(expected.keys() - actual.keys()), sorted(actual.keys() - expected.keys())
    if missing or extra:
        raise VerificationFailed(f"Working-tree inventory differs. Missing: {missing}; extra: {extra}.")
    for path, item in expected.items():
        data, executable = actual[path]
        if data != item.data:
            raise VerificationFailed(f"Working-tree bytes differ: {path!r}.")
        if os.name != "nt" and executable != (item.mode == "100755"):
            raise VerificationFailed(f"Working-tree mode differs: {path!r}.")


def _tree_entries(runtime: GitRuntime, root: Path, tree: str, environment, context
                  ) -> dict[str, tuple[str, str]]:
    raw = _read(runtime, root, ("ls-tree", "-r", "-z", "--full-tree", tree), environment, context)
    result = {}
    for entry in raw.decode("utf-8").split("\0")[:-1]:
        fields, path = entry.split("\t", 1)
        mode, kind, oid = fields.split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise VerificationFailed(f"Unsupported tree entry {path!r}.")
        result[path] = (mode, oid)
    return result


def _read(runtime, root, args, environment, context, input_data=None) -> bytes:
    result = runtime.execute(args, cwd=root, profile="verify-read", input_data=input_data,
                             repository_environment=environment, repository_context=context)
    if result.record.process_tree_drained is not True:
        raise GitEffectUnproven("A verification read has no proven completion.")
    return result.stdout


def compute_expected_tree(
    runtime: GitRuntime, journal: JournalStore, storage: CandidateStorage, *,
    candidate_id: str, candidate_root: Path, git_dir: Path, baseline_tree: str,
    object_format: str, expected: Mapping[str, ExpectedFile], changed: set[str],
    checkpoint=lambda stage: None,
) -> ExpectedTreeResult:
    """Compute the output tree in a fresh workspace and record it durably.

    ``expected`` is the complete output; ``changed`` names exactly the added,
    modified and deleted paths. A missing or an extra name fails. Each attempt uses a new workspace; failed ones are preserved.
    """
    verification_id = secrets.token_hex(8)
    manifest = worktree_manifest(expected)
    journal.append("VERIFY_TREE_INTENT", {
        "verification_id": verification_id, "baseline_tree": baseline_tree,
        "manifest_sha256": sha256_bytes(canonical_json(manifest)),
        "changed": sorted(changed), "eol_policy_id": EOL_POLICY_ID,
        "git_version": runtime.git_version})
    checkpoint("intent")
    with storage.directory("verification", candidate_id) as parent, \
            parent.create_directory_exclusive(verification_id) as workspace:
        path = Path(parent.path_hint) / verification_id
        with workspace.create_directory_exclusive("objects") as objects:
            objects_identity = stable_identity(objects.identity)
        atomic_write_no_replace(workspace, "expected-manifest.json", canonical_json(manifest))
        atomic_write_no_replace(workspace, "operation.json", canonical_json({
            "candidate_id": candidate_id, "verification_id": verification_id,
            "baseline_tree": baseline_tree, "object_format": object_format}))
        journal.append("VERIFY_WORKSPACE_READY", {
            "verification_id": verification_id, "workspace": str(path),
            "workspace_identity": stable_identity(workspace.identity),
            "objects_identity": objects_identity})
        checkpoint("workspace")
        environment = RepositoryEnvironment(path / "index", path / "objects", git_dir / "objects")
        context = GitRepositoryContext(git_dir, candidate_root)

        def run(name: str, *args: str, input_data: bytes | None = None) -> str:
            return run_recorded(
                journal, runtime, "VERIFY_TREE_" + name, args, cwd=candidate_root,
                profile="verify-tree", input_data=input_data,
                repository_environment=environment, repository_context=context,
            ).stdout.decode("ascii").strip()

        journal.append("VERIFY_PROCESS_RUNNING", {"verification_id": verification_id})
        run("READ_BASELINE", "read-tree", baseline_tree)
        checkpoint("read-tree")
        baseline = _tree_entries(runtime, candidate_root, baseline_tree, environment, context)
        undeclared = sorted(
            name for name in (baseline.keys() | expected.keys()) - changed
            if name not in baseline or name not in expected
            or baseline[name][0] != expected[name].mode
            or baseline[name][1] not in {object_id("blob", data, object_format) for data in (
                expected[name].data, expected[name].data.replace(b"\r\n", b"\n"))})
        if undeclared:
            raise VerificationFailed(f"The output changes undeclared paths: {undeclared}.")
        written: dict[str, str] = {}
        normalized, records = [], []
        width = len(baseline_tree)
        for name in sorted(changed):
            item = expected.get(name)
            if item is None:
                if name not in baseline:
                    raise VerificationFailed(f"Deleted path is not in the baseline: {name!r}.")
                records.append(f"0 {'0' * width}\t{name}\0")
                continue
            oid = run("WRITE_BLOB", "hash-object", "-w", f"--path={name}", "--stdin",
                      input_data=item.data)
            if oid != object_id("blob", item.data, object_format):
                if oid != object_id("blob", item.data.replace(b"\r\n", b"\n"), object_format):
                    raise VerificationFailed(f"Git would transform the content of {name!r}.")
                normalized.append(name)
            if baseline.get(name) == (item.mode, oid):
                raise VerificationFailed(f"Git would record no change for {name!r}.")
            written[oid] = "blob"
            records.append(f"{item.mode} {oid}\t{name}\0")
        checkpoint("blobs")
        run("UPDATE_INDEX", "update-index", "-z", "--index-info",
            input_data="".join(records).encode("utf-8"))
        tree = run("WRITE_TREE", "write-tree")
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tree):
            raise VerificationFailed("Git returned no Expected Tree.")
        journal.append("VERIFY_PROCESS_TREE_DRAINED", {"verification_id": verification_id})
        checkpoint("write-tree")

        # Prove the tree from its objects, not from the command that made it.
        actual = _tree_entries(runtime, candidate_root, tree, environment, context)
        if actual.keys() != expected.keys():
            raise VerificationFailed("The Expected Tree path set differs from the expected output.")
        for name, (mode, oid) in actual.items():
            if name in changed:
                data = expected[name].data
                valid = {object_id("blob", data, object_format)}
                if name in normalized:
                    valid = {object_id("blob", data.replace(b"\r\n", b"\n"), object_format)}
                if mode != expected[name].mode or oid not in valid:
                    raise VerificationFailed(f"The Expected Tree entry differs: {name!r}.")
            elif baseline.get(name) != (mode, oid):
                raise VerificationFailed(f"The Expected Tree changes an unrelated path: {name!r}.")
        try:
            _read(runtime, candidate_root,
                  ("fsck", "--full", "--strict", "--no-dangling", "--no-progress", tree),
                  environment, context)
            closure = _read(runtime, candidate_root,
                            ("rev-list", "--objects", "--no-object-names", tree),
                            environment, context).decode("ascii").split()
        except GitRuntimeError as error:
            raise VerificationFailed("The Expected Tree is not a closed object set.") from error
        found = _loose_objects(workspace, object_format)
        for oid, kind in found.items():
            if kind == "blob" and oid not in written:
                raise VerificationFailed("The verification object directory has an unexpected blob.")
        if not (written.keys() <= found.keys() and found.keys() <= set(closure)):
            raise VerificationFailed("The verification object inventory differs from the expected objects.")
        names = set(workspace.list_names())
        if names != {"objects", "index", "expected-manifest.json", "operation.json"}:
            raise VerificationFailed("The verification workspace has unexpected entries.")
        result = ExpectedTreeResult(verification_id, tree, found, tuple(normalized))
        journal.append("VERIFY_TREE_RESULT_DURABLE", {
            "verification_id": verification_id, "tree": tree, "objects": found,
            "normalized": normalized, "manifest_sha256": sha256_bytes(canonical_json(manifest))})
        return result


def _loose_objects(workspace: SafeDirectory, object_format: str) -> dict[str, str]:
    """Re-hash every new object and reject packs, alternates and other files."""
    import zlib
    found: dict[str, str] = {}
    with workspace.open_directory("objects") as objects:
        for name in objects.list_names():
            with objects.open_directory(name) as folder:
                entries = folder.list_names()
                if not re.fullmatch(r"[0-9a-f]{2}", name):
                    if entries or name not in {"info", "pack"}:
                        raise VerificationFailed("The verification object directory has unexpected content.")
                    continue
                for entry in entries:
                    with folder.open_file(entry) as file:
                        raw = zlib.decompress(file.read_all(max(file.identity.size, 1)))
                    kind, _, _ = raw.partition(b" ")
                    oid = hashlib.new(object_format, raw).hexdigest()
                    if oid != name + entry or kind not in {b"blob", b"tree"}:
                        raise VerificationFailed("A verification object does not match its ID.")
                    found[oid] = kind.decode("ascii")
    return found


def recover_expected_tree(journal: JournalStore) -> str | None:
    """Return the last durable tree, or None when it must be computed afresh.

    An unfinished workspace is never reused, even if it looks complete.
    """
    records = [r for r in journal.records() if r.kind.startswith("VERIFY_")]
    if not records or records[-1].kind != "VERIFY_TREE_RESULT_DURABLE":
        return None
    return str(records[-1].data["tree"])


def workspace_unchanged(journal: JournalStore, verification_id: str) -> bool:
    """Confirm a recorded workspace is still the exact directory Bridge created."""
    for record in journal.records():
        if (record.kind == "VERIFY_WORKSPACE_READY"
                and record.data["verification_id"] == verification_id):
            try:
                with SafeDirectory.open(record.data["workspace"]) as workspace:
                    return identity_matches(record.data["workspace_identity"], workspace.identity)
            except (FilesystemError, OSError):
                return False
    return False
