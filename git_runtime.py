"""Controlled Git execution foundation; Bridge integration is a separate A-2 unit."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from types import MappingProxyType
from typing import Callable, Mapping, Protocol, Sequence
from uuid import uuid4


class GitRuntimeError(RuntimeError):
    def __init__(
        self, message: str, *, record: OperationRecord | None = None,
        failure_code: str | None = None,
    ):
        super().__init__(message)
        self.record = record
        self.failure_code = failure_code


def _classify_git_failure(command: str, stderr: bytes) -> str | None:
    """Return a small allowlisted UX code; never retain or expose raw stderr."""
    detail = stderr.lower()
    if b"filter" in detail:
        return "content-filter"
    if b"would be replaced by" in detail or b"safecrlf" in detail:
        return "line-ending-policy"
    if command == "symbolic-ref" or b"not currently on a branch" in detail:
        return "detached-head"
    if command == "remote" and (b"no such remote" in detail or b"unknown remote" in detail):
        return "missing-origin"
    if command == "fetch" and (
        b"no such remote" in detail or b"does not appear to be a git repository" in detail
    ):
        return "missing-origin"
    return None


@dataclass(frozen=True)
class ConfigOverride:
    key: str
    value: str
    source: str

    def __post_init__(self):
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9.-]*", self.key):
            raise ValueError("Invalid Git config key.")
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("Config override provenance is required.")
        if not isinstance(self.value, str) or any(c in self.value for c in "\x00\r\n"):
            raise ValueError("Config override value must be a single-line string.")


@dataclass(frozen=True)
class ExpectedPostcondition:
    kind: str
    target: str
    expected: str | int | bool
    required: bool = True

    def __post_init__(self):
        if self.kind not in {"exit_code", "path_exists", "file_sha256", "stdout_sha256"} or not self.target:
            raise ValueError("Invalid expected postcondition.")
        if self.kind == "exit_code" and type(self.expected) is not int:
            raise ValueError("exit_code expects an integer.")
        if self.kind == "path_exists" and type(self.expected) is not bool:
            raise ValueError("path_exists expects a boolean.")
        if self.kind in {"file_sha256", "stdout_sha256"} and not re.fullmatch(r"[0-9a-f]{64}", str(self.expected)):
            raise ValueError("SHA-256 postconditions require a lowercase digest.")


@dataclass(frozen=True)
class PostconditionResult:
    condition: ExpectedPostcondition
    observed: str | int | bool | None
    satisfied: bool


@dataclass(frozen=True)
class EffectiveConfigEntry:
    scope: str
    origin: str
    key: str
    value: str
    value_sha256: str
    redacted: bool = False


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    platform: str
    started_at_utc: str
    native_creation_identity: str | None
    native_identity_source: str


@dataclass(frozen=True)
class OperationProfile:
    name: str
    allowed_commands: frozenset[str]
    timeout_seconds: float = 120.0
    metadata_effects: tuple[str, ...] = ()
    base_overrides: tuple[ConfigOverride, ...] = ()
    preserve_ssh_environment: bool = False
    # Mutating Candidate operations require a proven-empty process tree.
    process_tree_containment: bool = False

    @property
    def policy_id(self) -> str:
        return f"git-operation-{self.name}-v1"


@dataclass(frozen=True)
class EnvironmentPolicy:
    name: str = "bridge-git-environment-v1"
    base_allowlist: tuple[str, ...] = (
        "PATH", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "SYSTEMROOT",
        "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR",
        "LANG", "LC_ALL", "LC_CTYPE", "TZ",
    )
    ssh_allowlist: tuple[str, ...] = (
        "SSH_AUTH_SOCK", "SSH_AGENT_PID", "GIT_SSH", "GIT_SSH_COMMAND",
        "GIT_SSH_VARIANT", "PLINK_PROTOCOL",
    )

    def __post_init__(self):
        allowed_ssh = {"SSH_AUTH_SOCK", "SSH_AGENT_PID", "GIT_SSH", "GIT_SSH_COMMAND",
                       "GIT_SSH_VARIANT", "PLINK_PROTOCOL"}
        if any(k.upper().startswith("GIT_") for k in self.base_allowlist):
            raise ValueError("Base environment policy cannot admit Git variables.")
        if any(k not in allowed_ssh for k in self.ssh_allowlist):
            raise ValueError("SSH environment policy contains an unapproved variable.")

    @property
    def policy_id(self) -> str:
        raw = json.dumps((self.name, self.base_allowlist, self.ssh_allowlist), separators=(",", ":")).encode()
        return "env-v1-" + hashlib.sha256(raw).hexdigest()[:20]


@dataclass(frozen=True)
class RepositoryEnvironment:
    index_file: str | Path | None = None
    object_directory: str | Path | None = None
    # One read-only object directory; Git never writes into an alternate.
    alternate_object_directory: str | Path | None = None

    def variables(self) -> dict[str, str]:
        out = {}
        if self.index_file is not None:
            p = Path(self.index_file)
            if not p.is_absolute() or not p.parent.is_dir():
                raise ValueError("Controlled index path must be absolute and its parent must exist.")
            out["GIT_INDEX_FILE"] = str(p)
        if self.object_directory is not None:
            p = Path(self.object_directory)
            if not p.is_absolute() or not p.is_dir():
                raise ValueError("Controlled object directory must be an existing absolute directory.")
            out["GIT_OBJECT_DIRECTORY"] = str(p)
        if self.alternate_object_directory is not None:
            p = Path(self.alternate_object_directory)
            if (self.object_directory is None or not p.is_absolute() or not p.is_dir()
                    or os.pathsep in str(p) or str(p).startswith('"')):
                raise ValueError("A controlled alternate requires a primary object directory and one plain path.")
            out["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(p)
        return out


def resolve_git_directory(work_tree: str | Path) -> Path:
    """Return the per-worktree Git directory, validating linked-worktree pointers."""
    root = Path(work_tree).resolve()
    marker = root / ".git"
    try:
        if marker.is_symlink():
            raise ValueError("The .git marker must not be a symlink.")
        if marker.is_dir():
            return marker.resolve()
        if not marker.is_file():
            raise ValueError("The worktree has no regular .git directory or pointer file.")
        lines = marker.read_text(encoding="utf-8").splitlines()
        if len(lines) != 1 or not lines[0].startswith("gitdir: "):
            raise ValueError("The linked-worktree .git pointer is malformed.")
        value = lines[0][8:]
        if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("The linked-worktree .git pointer contains an invalid path.")
        pointer = Path(value)
        git_dir = (pointer if pointer.is_absolute() else root / pointer).resolve()
        if git_dir.is_symlink() or not git_dir.is_dir():
            raise ValueError("The linked-worktree Git directory is missing or redirected.")
        backlink = git_dir / "gitdir"
        if backlink.is_symlink() or not backlink.is_file():
            raise ValueError("The linked-worktree Git directory has no regular backlink.")
        target = backlink.read_text(encoding="utf-8").strip()
        backlink_target = Path(target) if target else Path()
        if (not target
                or (backlink_target if backlink_target.is_absolute()
                    else git_dir / backlink_target).resolve() != marker.resolve()):
            raise ValueError("The linked-worktree Git pointer and backlink do not agree.")
        return git_dir
    except (OSError, UnicodeError) as error:
        raise ValueError("The repository Git-directory identity could not be verified.") from error


@dataclass(frozen=True)
class GitRepositoryContext:
    git_dir: str | Path
    work_tree: str | Path

    @classmethod
    def from_worktree(cls, work_tree: str | Path):
        root = Path(work_tree).resolve()
        return cls(resolve_git_directory(root), root).validated()

    def validated(self):
        git_dir = Path(self.git_dir)
        work_tree = Path(self.work_tree)
        if not git_dir.is_absolute() or not work_tree.is_absolute():
            raise ValueError("Git-dir and work-tree context paths must be absolute.")
        git_dir, work_tree = git_dir.resolve(), work_tree.resolve()
        if not git_dir.is_dir() or not work_tree.is_dir():
            raise ValueError("Git-dir and work-tree context paths must be existing directories.")
        return GitRepositoryContext(git_dir, work_tree)


@dataclass(frozen=True)
class PinnedGitDirectory:
    """One Git directory that the caller has identified and keeps open.

    ``entry`` names the open directory itself, so another directory that takes
    its ``path`` is never read or changed. Git gets it as the explicit Git
    directory: it neither searches parent directories nor uses ``path``.
    """

    path: Path
    entry: Path

    def __str__(self) -> str:
        return str(self.path)


# The only commands that may run in a pinned Git directory.
_PINNED_COMMANDS = {"read-only": "for-each-ref", "source-pin": "update-ref",
                    "source-bundle": "bundle", "worktree-registration": "worktree"}

_FS = ConfigOverride("core.fsmonitor", "false", "Bridge runtime invariant")
_EDITOR = ConfigOverride("core.editor", ":", "Bridge noninteractive policy")
_SEQ_EDITOR = ConfigOverride("sequence.editor", ":", "Bridge noninteractive policy")
_OBJECT_WRITE_SAFECRLF = ConfigOverride(
    "core.safecrlf", "false", "Bridge isolated object-write canonicalization")
_NON_SYNC_OVERRIDES = (
    ConfigOverride("core.attributesFile", os.devnull, "Bridge attributes isolation"),
    ConfigOverride("core.autocrlf", "false", "Bridge byte-preservation policy"),
    ConfigOverride("core.eol", "lf", "Bridge byte-preservation policy"),
    ConfigOverride("core.safecrlf", "true", "Bridge byte-preservation policy"),
    ConfigOverride("core.untrackedCache", "false", "Bridge deterministic status policy"),
)
_FORBIDDEN_NON_SYNC_CONFIG = (
    # A repository fsmonitor value can name a program that Git executes.
    re.compile(r"^core\.fsmonitor$", re.I),
    re.compile(r"^include(?:if\..*)?\.path$", re.I),
    re.compile(r"^filter\.", re.I),
    re.compile(r"^diff\.external$", re.I),
    re.compile(r"^diff\..*\.(?:textconv|command)$", re.I),
    re.compile(r"^merge\..*\.driver$", re.I),
    re.compile(r"^(?:core\.(?:attributesfile|worktree|hookspath|sshcommand|askpass|pager)|credential\.|url\..*\.insteadof$|extensions\.worktreeconfig$|protocol\..*\.allow$|remote\..*\.(?:uploadpack|receivepack|vcs)$)", re.I),
)
# A caller may request these values, but the runtime invariant appended after
# every request always replaces them; repository scopes remain forbidden.
_NEUTRALIZED_REQUEST_KEYS = frozenset({"core.fsmonitor"})
_CONFIG_QUERIES = {"--get": 1, "--get-all": 1, "--get-regexp": 1, "--list": 0}
_CONFIG_FLAGS = frozenset({"--null", "-z", "--show-origin", "--show-scope",
                           "--local", "--no-includes", "--name-only"})
_CONFIG_KEY = re.compile(r"[A-Za-z][A-Za-z0-9-]*(?:\.[^\x00-\x1f\x7f]+)?\.[A-Za-z][A-Za-z0-9-]*")


def _validate_config_query(args: Sequence[str]) -> None:
    """Accept one read action, known output flags and exactly its operands.

    Git permutes options, so a write action, another file source or a second
    action could otherwise follow an accepted first argument.
    """
    if len(args) < 2 or args[1] not in _CONFIG_QUERIES:
        raise GitRuntimeError("Only read-only git config queries are allowed.")
    trailing = args[2:]
    operands = [value for value in trailing if value not in _CONFIG_FLAGS]
    flags = [value for value in trailing if value in _CONFIG_FLAGS]
    if (len(set(flags)) != len(flags) or tuple(trailing) != (*flags, *operands)
            or any(value.startswith("-") for value in operands)
            or len(operands) != _CONFIG_QUERIES[args[1]]):
        raise GitRuntimeError("Unsupported trailing arguments for a read-only git config query.")
    if args[1] in {"--get", "--get-all"} and not _CONFIG_KEY.fullmatch(operands[0]):
        raise GitRuntimeError("A git config query requires one complete configuration key.")
    if args[1] == "--get-regexp" and (not operands[0] or any(ord(c) < 32 for c in operands[0])):
        raise GitRuntimeError("A git config name pattern must be a single non-empty line.")


_NO_MAINTENANCE = (
    ConfigOverride("gc.auto", "0", "Bridge maintenance isolation"),
    ConfigOverride("maintenance.auto", "false", "Bridge maintenance isolation"),
)
_IMPORT_OVERRIDES = (
    *_NO_MAINTENANCE,
    ConfigOverride("transfer.fsckObjects", "true", "Bridge import verification"),
    ConfigOverride("pack.writeReverseIndex", "false", "Bridge metadata inventory v1"),
    ConfigOverride("fetch.writeCommitGraph", "false", "Bridge metadata inventory v1"),
)
_ID = r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?"
_OID = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
_PIN = rf"refs/bridge/pins/{_ID}"
_PATCH = rf"bridge/patch-candidate/{_ID}"
_STAGE_REF = r"refs/bridge/stage/[A-Z0-9]+-STG-[0-9]{3}[A-Z]?"
_ABSOLUTE = object()  # One absolute, NUL- and newline-free path argument.
# Complete argument vectors: strings are full-match patterns. No form can name an
# Owner branch, so none can move or check out main or master.
_CANDIDATE_FORMS = {
    "source-pin": (
        ("update-ref", "--no-deref", _PIN, _OID, r"(?:0{40}|0{64})"),
        ("update-ref", "--no-deref", "-d", _PIN, rf"(?!0+\Z){_OID}"),
    ),
    "source-bundle": (("bundle", "create", "--quiet", _ABSOLUTE, _PIN),),
    "candidate-init": (
        ("init", "--quiet", "--template=", "--object-format=(?:sha1|sha256)",
         rf"--initial-branch={_PATCH}"),
        ("init", "--quiet", "--template=", "--object-format=(?:sha1|sha256)",
         rf"--initial-branch=bridge/bundle-check/{_ID}"),
    ),
    "candidate-import": (
        ("bundle", "verify", "--quiet", _ABSOLUTE),
        ("fetch", "--quiet", "--no-write-fetch-head", "--no-tags", "--no-auto-maintenance",
         "--no-recurse-submodules", "--no-show-forced-updates", _ABSOLUTE, rf"({_PIN}):\1"),
    ),
    "candidate-branch": (
        ("update-ref", "--no-deref", "--stdin", "-z"),
        ("read-tree", _OID),
        ("checkout-index", "--all", "--index", "--quiet"),
        ("config", "--local", r"remote\.origin\.(?:url|pushurl)", r"[A-Za-z0-9][^\x00-\x20]*"),
        ("config", "--local", r"remote\.origin\.fetch",
         r"\+refs/heads/\*:refs/remotes/origin/\*"),
    ),
    "worktree-registration": (
        ("worktree", "add", "--quiet", "-b", rf"bridge/mission-candidate/{_ID}", _ABSOLUTE, _OID),
        ("read-tree", _OID),  # Drop cached stat data after exact CRLF restoration.
    ),
    "verify-tree": (
        ("read-tree", _OID),
        ("hash-object", "-w", r"--path=[^\x00-\x1f]+", "--stdin"),
        ("update-index", "-z", "--index-info"),
        ("write-tree",),
    ),
    "verify-read": (
        ("fsck", "--full", "--strict", "--no-dangling", "--no-progress"),
        ("fsck", "--full", "--strict", "--no-dangling", "--no-progress", _OID),
        ("cat-file", "--batch-check=%\\(objectname\\) %\\(objecttype\\) %\\(objectsize\\)"),
        ("cat-file", "--batch"),
        ("rev-list", "--objects", "--no-object-names", _OID),
        ("ls-tree", "-r", "-z", "--full-tree", _OID),
        ("ls-files", "--stage", "-z"),
        ("for-each-ref", r"--format=%\(refname\) %\(objectname\)"),
        ("rev-parse", "--verify", rf"{_OID}\^\{{(?:commit|tree)\}}"),
    ),
    # Stage lifecycle. Reads name exact objects, never a branch or an option of the caller.
    "stage-read": (
        ("merge-base", "--is-ancestor", _OID, _OID),
        ("merge-base", _OID, _OID),
        ("rev-list", "--count", rf"{_OID}\.\.{_OID}"),
        ("rev-list", "--merges", "--count", rf"{_OID}\.\.{_OID}"),
        ("rev-parse", "--verify", "--quiet", r"refs/(?:remotes/origin|heads|bridge/stage)/[A-Za-z0-9._/-]+"),
        ("rev-parse", "--verify", rf"{_OID}\^\{{(?:commit|tree)\}}"),
        ("rev-parse", rf"{_OID}\^@"),
        ("diff-tree", "--root", "--no-commit-id", "--name-status", "--no-renames", "-r", "-z", _OID),
        ("diff-tree", "--root", "-p", "--binary", "--no-ext-diff", "--no-textconv", "--full-index", _OID),
        ("diff", "--name-status", "--no-renames", "-z", _OID, _OID),
        ("diff", "--no-ext-diff", "--no-textconv", "--ignore-cr-at-eol", _OID, _OID),
        ("ls-tree", "-r", "-z", "--full-tree", _OID),
        ("log", "-z", "--max-count=[0-9]{1,2}", "--no-show-signature", "--format=%H%x1f%P%x1f%cI%x1f%s", _OID),
    ),
    # A merge simulation. Its new objects go to a temporary directory only.
    "stage-merge": (("merge-tree", "--write-tree", _OID, _OID),),
    # The Expected Tree of a stage mission, through a temporary index only.
    "stage-tree": (
        ("read-tree", _OID),
        ("add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul"),
        ("write-tree",),
    ),
    # One commit object and the one private Bridge reference that keeps it.
    "stage-commit": (
        ("commit-tree", _OID, "-p", _OID, "-F", "-"),
        ("update-ref", "--no-deref", _STAGE_REF, _OID),
    ),
    # A bundle of history, and the search for credentials in exactly that history.
    "stage-bundle": (
        *(("log", "--max-count=1", "--format=%h", "--no-show-signature", "--no-ext-diff", "--no-textconv", "--text",
           "--root", "--diff-merges=separate", "--no-patch", "--extended-regexp", search, commits)
          for search in ("-G[^\0\n]+", "--grep=[^\0\n]+") for commits in (_OID, rf"{_OID}\.\.{_OID}")),
        ("bundle", "create", "--quiet", _ABSOLUTE, "HEAD"),
        ("bundle", "create", "--quiet", _ABSOLUTE, "HEAD", rf"\^{_OID}"),
    ),
}
_BRANCH_TRANSACTION = re.compile(
    rf"create refs/heads/{_PATCH}\0{_OID}\0(?:delete {_PIN}\0{_OID}\0)?".encode("ascii"))


def _validate_candidate_form(args: Sequence[str], profile_name: str, input_data) -> None:
    def matches(value: str, expected) -> bool:
        if expected is _ABSOLUTE:
            return Path(value).is_absolute() and not any(ord(c) < 32 for c in value)
        return re.fullmatch(expected, value) is not None

    if not any(len(form) == len(args) and all(map(matches, args, form))
               for form in _CANDIDATE_FORMS[profile_name]):
        raise GitRuntimeError(f"Unsupported arguments for the {profile_name!r} profile.")
    if tuple(args[:1]) == ("update-ref",) and "--stdin" in args:
        if not isinstance(input_data, bytes) or not _BRANCH_TRANSACTION.fullmatch(input_data):
            raise GitRuntimeError("The Candidate branch transaction is not in its exact form.")


PROFILES: Mapping[str, OperationProfile] = MappingProxyType({
    "read-only": OperationProfile(
        "read-only", frozenset({"--version", "version", "rev-parse", "remote", "symbolic-ref",
        "ls-files", "status", "for-each-ref", "check-ignore", "ls-tree", "rev-list",
        "cat-file", "hash-object", "check-attr", "config"}),
        metadata_effects=("none-intended",), base_overrides=(_FS, _EDITOR, _SEQ_EDITOR)),
    "sync-fetch": OperationProfile(
        "sync-fetch", frozenset({"fetch", "rev-parse", "for-each-ref", "rev-list", "remote"}),
        metadata_effects=("FETCH_HEAD", "refs/remotes/<selected-upstream>"),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR), preserve_ssh_environment=True),
    "sync-fast-forward": OperationProfile(
        "sync-fast-forward", frozenset({"merge", "rev-parse", "ls-files", "status", "write-tree"}),
        metadata_effects=("HEAD", "index", "working-tree", "refs/heads/<current-branch>"),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR)),
    "temporary-init": OperationProfile(
        "temporary-init", frozenset({"init"}), timeout_seconds=30,
        metadata_effects=("temporary .git directory only",),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR)),
    "object-write": OperationProfile(
        "object-write", frozenset({"hash-object"}), timeout_seconds=60,
        metadata_effects=("explicit GIT_OBJECT_DIRECTORY only",),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR)),
    "version-probe": OperationProfile(
        "version-probe", frozenset({"--version", "version"}), timeout_seconds=10,
        metadata_effects=("none-intended",), base_overrides=(_FS, _EDITOR, _SEQ_EDITOR)),
    "release-read": OperationProfile(
        "release-read", frozenset({"rev-parse", "ls-tree", "cat-file"}), timeout_seconds=30,
        metadata_effects=("none-intended",), base_overrides=(_FS, _EDITOR, _SEQ_EDITOR)),
    # Candidate operations. Each accepts only the exact forms in _CANDIDATE_FORMS,
    # names only Bridge-owned refs, and requires a proven-empty process tree.
    "source-pin": OperationProfile(
        "source-pin", frozenset({"update-ref"}), timeout_seconds=30,
        metadata_effects=("refs/bridge/pins/<snapshot-id>",),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR), process_tree_containment=True),
    "source-bundle": OperationProfile(
        "source-bundle", frozenset({"bundle"}), timeout_seconds=600,
        metadata_effects=("explicit bundle file only",),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR), process_tree_containment=True),
    "candidate-init": OperationProfile(
        "candidate-init", frozenset({"init"}), timeout_seconds=60,
        metadata_effects=("new standalone .git directory",),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR), process_tree_containment=True),
    "candidate-import": OperationProfile(
        "candidate-import", frozenset({"bundle", "fetch"}), timeout_seconds=600,
        metadata_effects=("objects", "refs/bridge/pins/<snapshot-id>"),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR, *_IMPORT_OVERRIDES),
        process_tree_containment=True),
    "candidate-branch": OperationProfile(
        "candidate-branch", frozenset({"update-ref", "read-tree", "checkout-index", "config"}),
        timeout_seconds=300,
        metadata_effects=("refs/heads/bridge/patch-candidate/<id>", "index", "working-tree"),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR), process_tree_containment=True),
    "worktree-registration": OperationProfile(
        "worktree-registration", frozenset({"worktree", "read-tree"}), timeout_seconds=600,
        metadata_effects=("worktrees/<id>", "refs/heads/bridge/mission-candidate/<id>",
                          "Candidate working tree"),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR), process_tree_containment=True),
    "verify-tree": OperationProfile(
        "verify-tree", frozenset({"read-tree", "hash-object", "update-index", "write-tree"}),
        timeout_seconds=300, metadata_effects=("explicit temporary index and object directory only",),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR, *_NO_MAINTENANCE), process_tree_containment=True),
    "verify-read": OperationProfile(
        "verify-read", frozenset({"fsck", "cat-file", "rev-list", "ls-tree", "ls-files",
                                  "for-each-ref", "rev-parse"}),
        timeout_seconds=600, metadata_effects=("none-intended",),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR), process_tree_containment=True),
    "stage-read": OperationProfile(
        "stage-read", frozenset({"merge-base", "rev-list", "rev-parse", "diff-tree", "diff", "ls-tree", "log"}),
        metadata_effects=("none-intended",), base_overrides=(_FS, _EDITOR, _SEQ_EDITOR)),
    "stage-merge": OperationProfile(
        "stage-merge", frozenset({"merge-tree"}),
        metadata_effects=("explicit GIT_OBJECT_DIRECTORY only",),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR)),
    "stage-tree": OperationProfile(
        "stage-tree", frozenset({"read-tree", "add", "write-tree"}), timeout_seconds=300,
        metadata_effects=("objects", "explicit temporary index only"),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR, *_NO_MAINTENANCE), process_tree_containment=True),
    "stage-commit": OperationProfile(
        "stage-commit", frozenset({"commit-tree", "update-ref"}), timeout_seconds=60,
        metadata_effects=("objects", "refs/bridge/stage/<stage-id>"),
        base_overrides=(_FS, _EDITOR, _SEQ_EDITOR, *_NO_MAINTENANCE), process_tree_containment=True),
    "stage-bundle": OperationProfile(
        "stage-bundle", frozenset({"bundle", "log"}), timeout_seconds=300,
        metadata_effects=("explicit bundle file only",), base_overrides=(
            _FS, _EDITOR, _SEQ_EDITOR,
            # A bundle has the original objects, so the search must not see their replacements.
            ConfigOverride("core.useReplaceRefs", "false", "Bridge stage-bundle profile"))),
})
PATCH_BRANCH_PREFIX = "bridge/patch-candidate/"
MISSION_BRANCH_PREFIX = "bridge/mission-candidate/"
PIN_PREFIX = "refs/bridge/pins/"
_SENSITIVE = re.compile(
    r"(?:^|\.)(?:password|token|extraheader|privatekey|signingkey|sshcommand)$|^credential\.|^http\..*\.extraheader$",
    re.I,
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


_now = utc_now


def _lookup(env: Mapping[str, str], key: str) -> str | None:
    if os.name == "nt":
        return next((v for k, v in env.items() if k.casefold() == key.casefold()), None)
    return env.get(key)


def build_environment(source: Mapping[str, str], profile: OperationProfile,
                      policy: EnvironmentPolicy = EnvironmentPolicy(),
                      repository: RepositoryEnvironment = RepositoryEnvironment(), *,
                      runtime_home: str | Path | None = None,
                      runtime_xdg: str | Path | None = None,
                      runtime_tmp: str | Path | None = None,
                      runtime_path: str | None = None):
    allowed = list(policy.base_allowlist)
    if profile.preserve_ssh_environment:
        allowed.extend(policy.ssh_allowlist)
    child, evidence = {}, {}
    for key in allowed:
        value = _lookup(source, key)
        if value is not None:
            child[key] = value
            evidence[key] = _sha(value.encode("utf-8", "surrogatepass"))
    if runtime_home is not None:
        home = str(Path(runtime_home).resolve())
        child["HOME"] = home
        child["USERPROFILE"] = home
        if os.name == "nt":
            drive, tail = os.path.splitdrive(home)
            child["HOMEDRIVE"] = drive
            child["HOMEPATH"] = tail
    if runtime_xdg is not None:
        child["XDG_CONFIG_HOME"] = str(Path(runtime_xdg).resolve())
    if runtime_tmp is not None:
        temp_path = str(Path(runtime_tmp).resolve())
        child.update({"TMP": temp_path, "TEMP": temp_path, "TMPDIR": temp_path})
    if runtime_path is not None:
        child["PATH"] = runtime_path
    child.update({
        "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_EDITOR": ":", "GIT_SEQUENCE_EDITOR": ":",
    })
    controlled = repository.variables()
    child.update(controlled)
    for key, value in child.items():
        evidence[key] = _sha(value.encode("utf-8", "surrogatepass"))
    return child, evidence


def select_git_executable(source: Mapping[str, str] | None = None) -> str:
    source = os.environ if source is None else source
    found = shutil.which("git", path=_lookup(source, "PATH"))
    if found:
        return str(Path(found).resolve())
    if os.name == "nt" and _lookup(source, "LOCALAPPDATA"):
        root = Path(_lookup(source, "LOCALAPPDATA")) / "GitHubDesktop"
        versions = []
        for app in root.glob("app-*"):
            m = re.fullmatch(r"app-(\d+)\.(\d+)\.(\d+)(-.+)?", app.name)
            if m:
                versions.append(((*map(int, m.groups()[:3]), m[4] is None), app))
        for _, app in sorted(versions, reverse=True):
            candidate = app / "resources/app/git/cmd/git.exe"
            if candidate.is_file():
                return str(candidate.resolve())
    raise GitRuntimeError("Git is required. Install Git or GitHub Desktop.")


def native_process_identity(pid: int):
    if sys.platform.startswith("linux"):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
            return stat[stat.rfind(")") + 2:].split()[19], "linux-proc-starttime-ticks"
        except (OSError, IndexError):
            return None, "unavailable"
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k.OpenProcess.restype = wintypes.HANDLE
            k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            k.GetProcessTimes.restype = wintypes.BOOL
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            k.CloseHandle.restype = wintypes.BOOL
            h = k.OpenProcess(0x1000, False, pid)
            if not h:
                return None, "windows-openprocess-unavailable"
            try:
                c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
                if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in (c, e, kt, ut))):
                    return None, "windows-getprocesstimes-unavailable"
                return str((c.dwHighDateTime << 32) | c.dwLowDateTime), "windows-process-creation-filetime"
            finally:
                k.CloseHandle(h)
        except (AttributeError, OSError):
            return None, "windows-native-identity-unavailable"
    return None, "platform-native-identity-unavailable"


def _config_entries(raw: bytes):
    out, parts = [], raw.split(b"\0")
    # With --null and --list, Git emits three fields per entry:
    # scope, origin, then key + newline + value.
    for i in range(0, len(parts) - 2, 3):
        scope, origin, pair = parts[i:i + 3]
        if not pair:
            continue
        key_b, sep, value_b = pair.partition(b"\n")
        if not sep:
            value_b = b""
        key, value = key_b.decode("utf-8", "replace"), value_b.decode("utf-8", "replace")
        digest = _sha(value_b)
        safe_value = re.sub(r"(://[^/:@]+:)[^@/]+@", r"\1<redacted>@", value)
        safe_value = re.sub(r"(?i)(password|token|secret)=([^&]+)", r"\1=<redacted>", safe_value)
        redacted = bool(_SENSITIVE.search(key)) or safe_value != value
        out.append(EffectiveConfigEntry(
            scope.decode("ascii", "replace"), origin.decode("utf-8", "replace"), key,
            f"<redacted sha256:{digest}>" if redacted else value, digest, redacted))
    return tuple(out)

# (record name, sorted evidence fields)
ContainmentRecord = tuple[str, tuple[tuple[str, object], ...]]
# Called with each lifecycle record before the next sensitive process step.
LifecycleObserver = Callable[[str, dict[str, object]], None]


@dataclass(frozen=True)
class ConfigOverrideEvidence:
    key: str
    value: str
    source: str
    value_sha256: str
    redacted: bool = False


@dataclass(frozen=True)
class OperationRecord:
    operation_id: str
    profile_id: str
    environment_policy_id: str
    git_version: str
    executable: str
    arguments: tuple[str, ...]
    argument_sha256: str
    working_directory: str | None
    started_at_utc: str
    finished_at_utc: str
    process_identity: ProcessIdentity | None
    environment_keys: tuple[str, ...]
    environment_value_digests: tuple[tuple[str, str], ...]
    repository_environment: RepositoryEnvironment
    repository_context: GitRepositoryContext | None
    command_scope_overrides: tuple[ConfigOverrideEvidence, ...]
    effective_configuration: tuple[EffectiveConfigEntry, ...]
    permitted_metadata_effects: tuple[str, ...]
    expected_postconditions: tuple[ExpectedPostcondition, ...]
    postcondition_results: tuple[PostconditionResult, ...]
    exit_code: int | None
    failure_kind: str | None = None
    spawn_error_type: str | None = None
    stderr_sha256: str = ""
    root_process_reaped: bool | None = None
    pipe_drain_complete: bool | None = None
    supervisor: str = ""
    # True only with positive evidence; None means that nothing was claimed.
    process_tree_drained: bool | None = None
    # Ordered lifecycle evidence, including the Windows Job Object records.
    containment_records: tuple[ContainmentRecord, ...] = ()


@dataclass(frozen=True)
class SpawnResult:
    stdout: bytes
    stderr: bytes
    exit_code: int | None
    process_identity: ProcessIdentity | None
    started_at_utc: str
    finished_at_utc: str
    failure_kind: str | None = None
    error_type: str | None = None
    root_process_reaped: bool | None = None
    pipe_drain_complete: bool | None = None
    supervisor: str = ""
    process_tree_drained: bool | None = None
    containment_records: tuple[ContainmentRecord, ...] = ()


@dataclass(frozen=True)
class ExecutionResult:
    stdout: bytes
    stderr: bytes
    record: OperationRecord


class ProcessSupervisor(Protocol):
    """Launch one process and report only what was actually observed about it.

    A supervisor that contains descendants calls ``observer`` with every lifecycle
    record before it performs the next sensitive step; an observer that raises
    therefore prevents that step.
    """

    name: str

    def run(self, argv: Sequence[str], *, cwd, env: Mapping[str, str],
            input_data: bytes | None, timeout: float,
            observer: LifecycleObserver | None = None) -> SpawnResult: ...


def require_git_version(output: bytes) -> str:
    """Return the version of a supported Git from the output of ``git --version``."""
    match = re.search(rb"git version (\d+)\.(\d+)\.(\d+)", output)
    if not match:
        raise GitRuntimeError("Git returned an unrecognized version.")
    version = tuple(map(int, match.groups()))
    if version < (2, 40, 0):
        raise GitRuntimeError("Git 2.40.0+ is required by the Bridge Git Runtime contract.")
    return ".".join(map(str, version))


class DirectProcessSupervisor:
    """Existing root-process execution; it makes no claim about descendants."""

    name = "direct-root-process-v1"

    def run(self, argv, *, cwd, env, input_data, timeout, observer=None):
        started = _now()
        try:
            proc = subprocess.Popen(argv, cwd=str(cwd) if cwd is not None else None, env=dict(env),
                stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
        except OSError as error:
            return SpawnResult(b"", b"", None, None, started, _now(), "spawn", type(error).__name__,
                               supervisor=self.name)
        identity = ProcessIdentity(proc.pid, sys.platform, started, *native_process_identity(proc.pid))
        try:
            stdout, stderr = proc.communicate(input=input_data, timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                stdout, stderr = proc.communicate(timeout=1)
                drain_complete = True
            except subprocess.TimeoutExpired as drain_error:
                stdout = drain_error.output or b""
                stderr = drain_error.stderr or b""
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        stream.close()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
                drain_complete = False
            return SpawnResult(stdout, stderr, proc.returncode, identity, started, _now(),
                               "timeout", None, proc.poll() is not None, drain_complete,
                               supervisor=self.name)
        return SpawnResult(stdout, stderr, proc.returncode, identity, started, _now(),
                           None, None, proc.poll() is not None, True, supervisor=self.name)


_DIRECT_SUPERVISOR = DirectProcessSupervisor()


def process_tree_supervisor() -> ProcessSupervisor:
    """Return the native containment backend, or fail closed without one."""
    if sys.platform.startswith("linux"):
        from linux_runtime import LinuxProcessTreeSupervisor
        return LinuxProcessTreeSupervisor()
    if os.name == "nt":
        from windows_runtime import WindowsJobSupervisor
        return WindowsJobSupervisor()
    raise GitRuntimeError("Process-tree containment is supported on Linux and Windows only.")


class GitRuntime:
    def __init__(self, *, executable: str | None = None,
                 environment_source: Mapping[str, str] | None = None,
                 environment_policy: EnvironmentPolicy = EnvironmentPolicy(),
                 process_supervisor: ProcessSupervisor | None = None,
                 containment_supervisor: ProcessSupervisor | None = None):
        self._process_supervisor = process_supervisor
        self._containment_supervisor = containment_supervisor
        self.source = dict(os.environ if environment_source is None else environment_source)
        self.policy = environment_policy
        self.operation_records = []
        selected = executable or select_git_executable(self.source)
        if not Path(selected).is_file():
            raise GitRuntimeError("Selected Git executable does not exist.")
        self.executable = str(Path(selected).resolve())
        self._runtime_temp = tempfile.TemporaryDirectory(prefix="llm-bridge-git-")
        self._runtime_root = Path(self._runtime_temp.name).resolve()
        self._runtime_home = self._runtime_root / "home"
        self._runtime_xdg = self._runtime_root / "xdg"
        self._runtime_tmp = self._runtime_root / "tmp"
        self._runtime_hooks = self._runtime_root / "empty-hooks"
        for directory in (self._runtime_home, self._runtime_xdg, self._runtime_tmp, self._runtime_hooks):
            directory.mkdir()
        self._runtime_path = self._controlled_path()
        try:
            env, _ = self._build_environment(PROFILES["version-probe"], RepositoryEnvironment())
            probe = subprocess.run([self.executable, "--version"], env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False)
            self.git_version = require_git_version(b"" if probe.returncode else probe.stdout)
        except (OSError, subprocess.TimeoutExpired, GitRuntimeError):
            self._runtime_temp.cleanup()
            raise

    def _controlled_path(self) -> str:
        executable_dir = Path(self.executable).parent
        entries = [str(executable_dir)]
        if os.name == "nt":
            # Git for Windows keeps required runtime DLLs alongside mingw64/bin.
            adjacent_bin = executable_dir.parent / "mingw64" / "bin"
            if adjacent_bin.is_dir():
                entries.append(str(adjacent_bin))
            system_root = _lookup(self.source, "SYSTEMROOT") or _lookup(self.source, "WINDIR")
            if system_root:
                entries.append(str(Path(system_root) / "System32"))
        return os.pathsep.join(entries)

    def _build_environment(self, profile, repository):
        # Keep the existing Fetch trust inputs intact; this does not migrate Sync.
        if profile.preserve_ssh_environment:
            return build_environment(self.source, profile, self.policy, repository)
        return build_environment(
            self.source, profile, self.policy, repository,
            runtime_home=self._runtime_home, runtime_xdg=self._runtime_xdg,
            runtime_tmp=self._runtime_tmp, runtime_path=self._runtime_path)

    def _effective_overrides(self, profile, requested):
        requested = tuple(requested)
        if profile.name.startswith("sync-"):
            return (*profile.base_overrides, *requested)
        if any(pattern.search(item.key) for pattern in _FORBIDDEN_NON_SYNC_CONFIG for item in requested
               if item.key.lower() not in _NEUTRALIZED_REQUEST_KEYS):
            raise GitRuntimeError("A requested command-scope override violates the non-Sync config policy.")
        non_sync_overrides = _NON_SYNC_OVERRIDES
        if profile.name in {"object-write", "verify-tree", "stage-tree"}:
            # hash-object writes only to the explicit, empty temporary ODB.
            # safecrlf round-trip rejection does not apply to this prediction-only
            # canonicalization; Attributes and the resulting OID are validated
            # independently before repository files can be accepted.
            non_sync_overrides = (
                *tuple(item for item in _NON_SYNC_OVERRIDES if item.key.lower() != "core.safecrlf"),
                _OBJECT_WRITE_SAFECRLF,
            )
        runtime_overrides = (
            ConfigOverride("core.hooksPath", str(self._runtime_hooks), "Bridge empty hooks directory"),
            *non_sync_overrides,
        )
        # Runtime invariants are last so caller-provided values cannot weaken them.
        return (*tuple(requested), *profile.base_overrides, *runtime_overrides)

    @staticmethod
    def _validate_effective_configuration(entries, profile):
        if profile.name.startswith("sync-"):
            return
        violations = [
            entry for entry in entries
            if entry.scope != "command"
            and any(pattern.search(entry.key) for pattern in _FORBIDDEN_NON_SYNC_CONFIG)
        ]
        if violations:
            keys = sorted({entry.key for entry in violations}, key=str.casefold)
            sources = sorted({
                f"{entry.scope}:{entry.origin}:{entry.key}"
                for entry in violations
            }, key=str.casefold)
            raise GitRuntimeError(
                "Forbidden repository Git configuration detected: "
                + "; ".join(keys)
                + " (sources: " + "; ".join(sources) + ")"
            )

    def preflight_attributes(self, paths, *, cwd, repository_context=None):
        encoded = []
        for path in paths:
            value = path if isinstance(path, bytes) else str(path).encode("utf-8")
            if not value or bytes((0,)) in value or bytes((10,)) in value or bytes((13,)) in value:
                raise GitRuntimeError("Attribute preflight paths must be non-empty and newline-free.")
            encoded.append(value)
        if encoded:
            self._preflight_attributes(
                bytes((10,)).join(encoded) + bytes((10,)), cwd=cwd,
                repository_environment=RepositoryEnvironment(),
                repository_context=repository_context,
            )

    def _preflight_attributes(self, paths_data, *, cwd, repository_environment,
                              repository_context=None):
        if not isinstance(paths_data, bytes) or not paths_data.endswith(b"\n") or b"\0" in paths_data:
            raise GitRuntimeError("hash-object --stdin-paths requires newline-delimited NUL-free paths.")
        paths = paths_data[:-1].split(b"\n")
        if not paths or any(not path or b"\r" in path for path in paths):
            raise GitRuntimeError("Attribute preflight requires non-empty paths without newline characters.")
        for path in paths:
            components = path.split(b"/")
            if (path.startswith(b"/") or re.match(rb"^[A-Za-z]:", path) or bytes((92,)) in path
                    or any(part in {b"", b".", b".."} for part in components)):
                raise GitRuntimeError("Attribute preflight paths must be normalized repository-relative paths.")
        attributes = ("filter", "working-tree-encoding", "ident", "crlf",
                      "diff", "merge", "text", "eol", "export-subst")
        checked = self.execute(
            ("check-attr", "-z", "--stdin", *attributes),
            cwd=cwd, profile="read-only",
            input_data=b"\0".join(paths) + b"\0",
            repository_environment=repository_environment,
            repository_context=repository_context,
        )
        fields = checked.stdout.split(b"\0")
        if (fields[-1] != b"" or (len(fields) - 1) % 3
                or len(fields) - 1 != len(paths) * len(attributes) * 3):
            raise GitRuntimeError("Git returned incomplete or malformed attribute preflight output.")
        allowed = {b"text", b"eol", b"export-subst"}
        accepted_values = {
            b"text": {b"set", b"unset", b"auto", b"unspecified"},
            b"eol": {b"lf", b"crlf", b"unset", b"unspecified"},
            b"export-subst": {b"set", b"unset", b"unspecified"},
        }
        unsupported = []
        values = fields[:-1]
        for index in range(0, len(values), 3):
            path, attribute, value = values[index:index + 3]
            if attribute not in allowed and value not in {b"unset", b"unspecified"}:
                unsupported.append((path.decode("utf-8", "replace"),
                                    attribute.decode("ascii", "replace")))
            elif attribute in accepted_values and value not in accepted_values[attribute]:
                unsupported.append((path.decode("utf-8", "replace"),
                                    attribute.decode("ascii", "replace")))
        if unsupported:
            details = ", ".join(f"{path}:{attribute}" for path, attribute in sorted(set(unsupported)))
            failure_code = (
                "content-filter" if any(attribute == "filter" for _, attribute in unsupported)
                else "unsupported-attributes"
            )
            raise GitRuntimeError(
                f"Unsupported Git Attributes require review before object hashing: {details}",
                record=checked.record, failure_code=failure_code,
            )

    def close(self):
        """Remove the private Runtime environment after all operations have finished."""
        self._runtime_temp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    @staticmethod
    def _profile(value):
        profile = PROFILES.get(value) if isinstance(value, str) else PROFILES.get(value.name) if isinstance(value, OperationProfile) else None
        if profile is None or (isinstance(value, OperationProfile) and profile is not value):
            raise GitRuntimeError("Unregistered or invalid Git operation profile.")
        return profile

    @staticmethod
    def _validate_command(args: Sequence[str], profile: OperationProfile, input_data=None):
        if not args or any(not isinstance(a, str) or "\x00" in a for a in args):
            raise GitRuntimeError("Git arguments must be non-empty NUL-free strings.")
        if args[0] not in profile.allowed_commands:
            raise GitRuntimeError(f"Command {args[0]!r} is not permitted by {profile.name!r}.")
        if any(a in {"-c", "--config-env", "-C"} or
               a.startswith(("--config-env=", "--git-dir", "--work-tree", "--separate-git-dir"))
               for a in args):
            raise GitRuntimeError("Git global options and repository routing must use typed Runtime arguments.")
        if profile.name in _CANDIDATE_FORMS:
            _validate_candidate_form(args, profile.name, input_data)
            return
        if args[0] == "config":
            _validate_config_query(args)
        if args[0] == "remote" and (len(args) < 2 or args[1] != "get-url"):
            raise GitRuntimeError("Only read-only git remote get-url is allowed by this profile.")
        if args[0] == "symbolic-ref" and tuple(args[1:]) != ("--short", "HEAD"):
            raise GitRuntimeError("Only symbolic-ref --short HEAD is allowed by this profile.")
        if profile.name == "release-read":
            valid = False
            if args[0] == "rev-parse":
                valid = tuple(args) == ("rev-parse", "--verify", "HEAD")
            elif args[0] == "ls-tree":
                valid = (len(args) >= 5 and args[1] == "-z"
                         and bool(re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", args[2]))
                         and args[3] == "--")
                if valid:
                    for path in args[4:]:
                        parts = path.split("/")
                        if (not path or path.startswith(("/", chr(92), "-")) or chr(92) in path
                                or ":" in path or any(part in {"", ".", ".."} for part in parts)):
                            valid = False
                            break
            elif args[0] == "cat-file":
                valid = (len(args) == 3 and args[1] == "blob"
                         and bool(re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", args[2])))
            if not valid:
                raise GitRuntimeError("release-read permits only exact HEAD, selected-tree and raw-blob reads.")
        if args[0] == "hash-object":
            if profile.name == "object-write":
                if tuple(args) != ("hash-object", "-w", "--stdin-paths"):
                    raise GitRuntimeError("object-write permits only hash-object -w --stdin-paths.")
            elif tuple(args) != ("hash-object", "--stdin-paths"):
                raise GitRuntimeError("read-only hash-object permits only hash-object --stdin-paths.")
        if profile.name == "temporary-init" and tuple(args) != ("init", "--quiet", "--template="):
            raise GitRuntimeError("temporary-init permits only git init --quiet --template=.")
        if args[0] == "merge" and "--ff-only" not in args:
            raise GitRuntimeError("The Sync merge profile requires --ff-only.")

    def _argv_prefix(self, cwd, overrides, profile, repository_context=None):
        argv = [self.executable]
        if not profile.name.startswith("sync-"):
            argv.append("--no-pager")
        for item in overrides:
            argv.extend(("-c", f"{item.key}={item.value}"))
        if isinstance(cwd, PinnedGitDirectory):
            argv.extend((f"--git-dir={cwd.entry}", f"--work-tree={cwd.entry}"))
        elif cwd is not None:
            argv.extend(("-C", str(cwd)))
        if repository_context is not None:
            argv.extend((f"--git-dir={repository_context.git_dir}",
                         f"--work-tree={repository_context.work_tree}"))
        return argv

    @staticmethod
    def _spawn(argv, *, cwd, env, input_data, timeout):
        """Run one process with the direct supervisor (root process only)."""
        return _DIRECT_SUPERVISOR.run(
            argv, cwd=cwd, env=env, input_data=input_data, timeout=timeout)

    def _supervise(self, argv, *, cwd, env, input_data, timeout):
        if self._process_supervisor is None:
            return self._spawn(argv, cwd=cwd, env=env, input_data=input_data, timeout=timeout)
        return self._process_supervisor.run(
            argv, cwd=cwd, env=env, input_data=input_data, timeout=timeout)

    def inspect_effective_configuration(self, *, cwd=None, profile="read-only",
                                        overrides=(), repository_environment=RepositoryEnvironment()):
        p = self._profile(profile)
        if any(not isinstance(x, ConfigOverride) for x in overrides):
            raise GitRuntimeError("Overrides must use ConfigOverride records.")
        if not isinstance(repository_environment, RepositoryEnvironment):
            raise GitRuntimeError("Use RepositoryEnvironment for explicit Git routing.")
        cwd = Path(cwd).resolve() if cwd is not None else None
        env, _ = self._build_environment(p, repository_environment)
        all_overrides = self._effective_overrides(p, overrides)
        argv = self._argv_prefix(cwd, all_overrides, p)
        audit = self._supervise([*argv, "config", "--null", "--no-includes", "--show-origin", "--show-scope", "--list"],
                             cwd=cwd, env=env, input_data=None, timeout=p.timeout_seconds)
        if audit.failure_kind or audit.exit_code != 0:
            raise GitRuntimeError(f"Effective configuration audit failed ({audit.failure_kind or audit.exit_code}).")
        entries = _config_entries(audit.stdout)
        self._validate_effective_configuration(entries, p)
        return entries

    def execute(self, args: Sequence[str], *, cwd=None, profile="read-only", input_data=None,
                allowed_exit_codes=(0,), overrides=(), expected_postconditions=(),
                repository_environment=RepositoryEnvironment(), repository_context=None,
                timeout_seconds=None, lifecycle_observer=None):
        p = self._profile(profile)
        self._validate_command(args, p, input_data)
        if timeout_seconds is None:
            timeout = p.timeout_seconds
        elif (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or timeout_seconds <= 0):
            raise GitRuntimeError("An explicit Git timeout must be a positive finite number.")
        else:
            timeout = min(timeout_seconds, p.timeout_seconds)
        if lifecycle_observer is not None and not p.process_tree_containment:
            raise GitRuntimeError("Lifecycle evidence requires a process-tree containment profile.")
        operation_id = str(uuid4())
        if any(type(code) is not int for code in allowed_exit_codes):
            raise GitRuntimeError("Allowed exit codes must be integers.")
        if any(not isinstance(x, ConfigOverride) for x in overrides):
            raise GitRuntimeError("Overrides must use ConfigOverride records.")
        if any(not isinstance(x, ExpectedPostcondition) for x in expected_postconditions):
            raise GitRuntimeError("Postconditions must use ExpectedPostcondition records.")
        if not isinstance(repository_environment, RepositoryEnvironment):
            raise GitRuntimeError("Use RepositoryEnvironment for explicit Git routing.")
        if repository_context is not None:
            if not isinstance(repository_context, GitRepositoryContext):
                raise GitRuntimeError("Use GitRepositoryContext for explicit Git-dir/Worktree routing.")
            try:
                repository_context = repository_context.validated()
            except (OSError, ValueError) as error:
                raise GitRuntimeError("Invalid Git-dir/Worktree context.") from error
        if isinstance(cwd, PinnedGitDirectory):
            if (_PINNED_COMMANDS.get(p.name) != args[0] or repository_context is not None
                    or repository_environment != RepositoryEnvironment()):
                raise GitRuntimeError("This operation does not accept a pinned Git directory.")
            # ``entry`` is never resolved: that would return to the path. Git runs in an
            # empty folder, because inside a Git directory references are also file names.
            process_cwd = self._runtime_home
        else:
            cwd = process_cwd = Path(cwd).resolve() if cwd is not None else None
        if p.name == "release-read":
            if (cwd is None or repository_context is None
                    or repository_environment != RepositoryEnvironment()
                    or Path(repository_context.work_tree) != cwd):
                raise GitRuntimeError("release-read requires an explicit matching Git-dir/work-tree context.")
        elif p.name == "temporary-init":
            if cwd is None or not cwd.is_dir() or any(cwd.iterdir()):
                raise GitRuntimeError("temporary-init requires an existing empty directory.")
            if repository_context is not None or repository_environment != RepositoryEnvironment():
                raise GitRuntimeError("temporary-init does not accept repository routing.")
        elif p.name == "object-write":
            object_directory = repository_environment.object_directory
            if object_directory is None or repository_environment.index_file is not None:
                raise GitRuntimeError("object-write requires only an explicit temporary object directory.")
            if cwd is None:
                raise GitRuntimeError("object-write requires an existing repository working directory.")
            try:
                resolve_git_directory(cwd)
            except ValueError as error:
                raise GitRuntimeError("object-write requires a verified repository working directory.") from error
            raw_object_path = Path(object_directory)
            if not raw_object_path.is_absolute() or not raw_object_path.is_dir():
                raise GitRuntimeError("The object-write directory must be an existing absolute directory.")
            object_path = raw_object_path.resolve()
            if object_path.is_relative_to(cwd) or cwd.is_relative_to(object_path):
                raise GitRuntimeError("The object-write directory must be separate from the repository.")
            if any(object_path.iterdir()):
                raise GitRuntimeError("The object-write directory must be empty before use.")
            if repository_context is not None:
                raise GitRuntimeError("object-write does not accept alternate repository context.")
        elif p.name == "candidate-init":
            if cwd is None or not cwd.is_dir() or any(cwd.iterdir()):
                raise GitRuntimeError("candidate-init requires an existing empty directory.")
            if repository_context is not None or repository_environment != RepositoryEnvironment():
                raise GitRuntimeError("candidate-init does not accept repository routing.")
        elif p.name == "verify-tree":
            if (repository_context is None or repository_environment.index_file is None
                    or repository_environment.object_directory is None
                    or repository_environment.alternate_object_directory is None):
                raise GitRuntimeError(
                    "verify-tree requires a typed context, temporary index and temporary object directory.")
            git_dir = Path(repository_context.git_dir)
            for value in (repository_environment.index_file, repository_environment.object_directory):
                if Path(value).resolve().is_relative_to(git_dir):
                    raise GitRuntimeError("verify-tree must not write into the Candidate Git directory.")
        elif p.name == "verify-read" and repository_context is not None:
            pass
        elif p.name == "stage-tree":
            if (repository_context is None or repository_environment.index_file is None
                    or repository_environment.object_directory is not None):
                raise GitRuntimeError("stage-tree requires a typed context and only a temporary index.")
            if Path(repository_environment.index_file).resolve().is_relative_to(Path(repository_context.git_dir)):
                raise GitRuntimeError("stage-tree must not use an index inside the Git directory.")
        elif p.name == "stage-merge":
            if (cwd is None or repository_context is not None or repository_environment.index_file is not None
                    or repository_environment.object_directory is None
                    or repository_environment.alternate_object_directory is None):
                raise GitRuntimeError("stage-merge requires a temporary object directory and one alternate.")
        elif p.process_tree_containment and (
                cwd is None or repository_context is not None
                or repository_environment != RepositoryEnvironment()):
            raise GitRuntimeError(f"{p.name} requires only an explicit working directory.")
        elif (repository_context is not None and args[0] not in {"check-ignore", "check-attr"}
              and p.name != "release-read"):
            raise GitRuntimeError("Typed Git-dir/Worktree context is reserved for check-ignore/check-attr and the constrained release-read profile.")
        all_overrides = self._effective_overrides(p, overrides)
        try:
            env, env_evidence = self._build_environment(p, repository_environment)
        except (OSError, ValueError) as error:
            raise GitRuntimeError("Invalid controlled Git process environment.") from error
        prefix = self._argv_prefix(cwd, all_overrides, p, repository_context)
        conditions = tuple(expected_postconditions)
        argv = [*prefix, *args]
        override_evidence = tuple(ConfigOverrideEvidence(
            x.key, f"<redacted sha256:{_sha(x.value.encode())}>" if _SENSITIVE.search(x.key) else x.value,
            x.source, _sha(x.value.encode()), bool(_SENSITIVE.search(x.key))) for x in all_overrides)

        def make_record(spawn, effective, results, failure_kind=None):
            safe_argv = []
            i = 0
            while i < len(argv):
                a = argv[i]
                safe_argv.append(re.sub(r"(?i)(password|token|secret)=([^&]+)", r"\1=<redacted>", re.sub(r"(://[^/:@]+:)[^@/]+@", r"\1<redacted>@", a)))
                if a == "-c" and i + 1 < len(argv):
                    spec = argv[i + 1]
                    key, sep, val = spec.partition("=")
                    safe_argv.append(f"{key}=<redacted sha256:{_sha(val.encode())}>" if sep and _SENSITIVE.search(key) else spec)
                    i += 2
                else:
                    i += 1
            return OperationRecord(
                operation_id, p.policy_id, self.policy.policy_id, self.git_version, self.executable,
                tuple(safe_argv), _sha(json.dumps(argv, ensure_ascii=False, separators=(",", ":")).encode()),
                str(cwd) if cwd else None, spawn.started_at_utc, spawn.finished_at_utc,
                spawn.process_identity, tuple(sorted(env)), tuple(sorted(env_evidence.items())),
                repository_environment, repository_context, override_evidence, effective, p.metadata_effects,
                conditions, tuple(results), spawn.exit_code,
                failure_kind or spawn.failure_kind,
                spawn.error_type, _sha(spawn.stderr),
                spawn.root_process_reaped, spawn.pipe_drain_complete,
                spawn.supervisor, spawn.process_tree_drained, spawn.containment_records)

        audit = self._supervise([*prefix, "config", "--null", "--no-includes", "--show-origin", "--show-scope", "--list"],
                            cwd=process_cwd, env=env, input_data=None, timeout=timeout)
        if audit.failure_kind or audit.exit_code != 0:
            audit_results = tuple(PostconditionResult(c, None, False) for c in conditions)
            record = make_record(audit, (), audit_results, audit.failure_kind or "config-audit")
            self.operation_records.append(record)
            raise GitRuntimeError(
                f"Effective configuration audit failed ({audit.failure_kind or audit.exit_code}, operation_id={record.operation_id}).",
                record=record)
        effective = _config_entries(audit.stdout)
        try:
            self._validate_effective_configuration(effective, p)
        except GitRuntimeError as error:
            audit_results = tuple(PostconditionResult(c, None, False) for c in conditions)
            record = make_record(audit, effective, audit_results, "config-policy")
            self.operation_records.append(record)
            # The validator reports only rejected key names, never configured values.
            # Preserve that safe diagnostic while attaching the complete OperationRecord.
            raise GitRuntimeError(
                f"{error} (operation_id={record.operation_id}).",
                record=record)

        if args[0] == "hash-object" and "--stdin-paths" in args:
            self._preflight_attributes(input_data, cwd=cwd, repository_environment=repository_environment,
                                       repository_context=repository_context)

        if p.process_tree_containment:
            if self._containment_supervisor is None:
                self._containment_supervisor = process_tree_supervisor()
            observer = None
            if lifecycle_observer is not None:
                def observer(name, fields):
                    lifecycle_observer(name, {**fields, "operation_id": operation_id})
            spawn = self._containment_supervisor.run(
                argv, cwd=process_cwd, env=env, input_data=input_data, timeout=timeout, observer=observer)
        else:
            spawn = self._supervise(argv, cwd=process_cwd, env=env, input_data=input_data, timeout=timeout)
        results = []
        for c in conditions:
            if c.kind == "exit_code":
                observed = spawn.exit_code
            elif c.kind == "path_exists":
                observed = Path(c.target).exists()
            elif c.kind == "file_sha256":
                try: observed = _sha(Path(c.target).read_bytes())
                except OSError: observed = None
            else:
                observed = _sha(spawn.stdout)
            results.append(PostconditionResult(c, observed, observed == c.expected))
        failed = [x for x in results if x.condition.required and not x.satisfied]
        failure_kind = spawn.failure_kind
        if failure_kind is None and spawn.exit_code not in allowed_exit_codes:
            failure_kind = "nonzero-exit"
        if failure_kind is None and failed:
            failure_kind = "postcondition"
        record = make_record(spawn, effective, results, failure_kind)
        self.operation_records.append(record)
        if failure_kind is not None:
            failure_code = _classify_git_failure(args[0], spawn.stderr)
            raise GitRuntimeError(
                f"Git command {args[0]!r} failed ({failure_kind}, operation_id={record.operation_id}).",
                record=record, failure_code=failure_code)
        return ExecutionResult(spawn.stdout, spawn.stderr, record)
