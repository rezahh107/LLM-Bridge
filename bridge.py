"""LLM Bridge Protocol 3. Python 3.12+ and Git."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
from enum import Enum
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import traceback
import zipfile
from uuid import uuid4

from git_runtime import (
    ConfigOverride, ExpectedPostcondition, GitRepositoryContext, GitRuntime,
    GitRuntimeError, RepositoryEnvironment, resolve_git_directory,
)

VERSION = "0.4.5"
LIMIT = 256 * 1024 * 1024
MAX_FILES = 50_000
MAX_METADATA = 16 * 1024 * 1024
JUNK_DIRS = {".venv", "venv", "__pycache__", "node_modules", ".pytest_cache",
             ".mypy_cache", ".ruff_cache", ".tox", ".nox", ".hypothesis", "htmlcov"}
JUNK_FILES = {".DS_Store", "Thumbs.db", ".coverage"}
RESERVED = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³])",
                      re.IGNORECASE)
SHA = re.compile(r"[0-9a-f]{64}")
HEAD = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge",
               "rebase-apply", "sequencer", "index.lock")


class Rejected(ValueError):
    """Validation failed before applying any changes."""


class Readiness(Enum):
    READY = "READY"
    CLEANUP_PENDING = "CLEANUP_PENDING"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"

    def guidance(self, *, applied=False):
        if self is Readiness.CLEANUP_PENDING:
            step = ("Close other tools using the repository, then retry Capture in Bridge "
                    "to finish cleanup before committing.")
            if applied:
                step += (" If Capture then reports uncommitted changes, review and commit the applied "
                         "changes in GitHub Desktop before capturing again.")
        elif self is Readiness.REVIEW_REQUIRED:
            step = "Keep the checkout and its private backup. Share this result before committing or retrying."
        elif applied:
            step = "Review in GitHub Desktop, commit, then capture a fresh snapshot."
        else:
            step = "Resolve the reported cause before retrying."
        return f"Continuation {self.value}. {step}"


class ApplyFailed(RuntimeError):
    def __init__(self, message, *, restored, readiness, recovery=None):
        self.restored = restored
        self.readiness = readiness
        self.recovery = recovery
        status = "ROLLED_BACK" if restored else "PARTIAL"
        super().__init__(f"{status}: {message}\n{readiness.guidance()}")


def diagnostic(error):
    """Report source and OS codes without exception text, paths, locals or subprocess output."""
    details = []
    while error is not None and len(details) < 4:
        kind = type(error).__name__
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", kind):
            kind = "Exception"
        fields = [kind]
        if isinstance(error, GitRuntimeError):
            if error.record is not None:
                fields.extend((
                    f"operation_id={error.record.operation_id}",
                    f"failure_kind={error.failure_code or error.record.failure_kind or 'unknown'}",
                ))
            elif error.failure_code:
                fields.append(f"failure_kind={error.failure_code}")
        if isinstance(error, OSError):
            for name in ("errno", "winerror"):
                code = getattr(error, name, None)
                if type(code) is int:
                    fields.append(f"{name}={code}")
        frames = [f"{Path(frame.filename).name}:{frame.name}:{frame.lineno}"
                  for frame in traceback.extract_tb(error.__traceback__)
                  if Path(frame.filename).parent == Path(__file__).parent]
        if frames:
            fields.append("at " + " → ".join(frames[-4:]))
        details.append(" ".join(fields))
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return "Diagnostic: " + "; caused by ".join(details)


def failure_detail(error):
    if isinstance(error, Rejected) or getattr(error, "owner_message", False):
        if isinstance(error.__cause__, GitRuntimeError):
            return f"{error} {diagnostic(error.__cause__)}"
        return str(error)
    return diagnostic(error)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hashes(files):
    return {path: digest(data) for path, data in files.items()}


def path_parts(path):
    if not isinstance(path, str):
        raise Rejected("File paths must be strings.")
    parts = path.split("/")
    for part in parts:
        if (not part or part.endswith((" ", "."))
                or part.casefold() == ".git"
                or re.search(r"~[0-9]+(?:\.|$)", part)
                or re.search(r'[<>:"|?*\\\x00-\x1f\ud800-\udfff]', part)
                or RESERVED.fullmatch(part.split(".")[0].rstrip(" "))
                or len(part.encode("utf-16-le")) > 510):
            raise Rejected(f"Unsupported path {path!r}.")
    return parts


def windows_key(name):
    return name.upper().casefold()


def check_paths(paths):
    paths = set(paths)
    prefixes = {}
    for path in sorted(paths):
        parts = path_parts(path)
        for end in range(1, len(parts) + 1):
            prefix = "/".join(parts[:end])
            if end < len(parts) and prefix in paths:
                raise Rejected(f"File/folder conflict at {prefix!r}.")
            if prefixes.setdefault(windows_key(prefix), prefix) != prefix:
                raise Rejected(f"Case conflict at {prefix!r}.")


def file_info(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
            or stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
        raise Rejected(f"Linked or special filesystem entry: {path}")
    return info


def directory(path):
    path = Path(os.path.abspath(path))
    for component in (*reversed(path.parents), path):
        info = file_info(component)
        if info is None or not stat.S_ISDIR(info.st_mode):
            raise Rejected(f"Expected a directory: {component}")
    return path


def target(root, relative):
    parts = path_parts(relative)
    current = root
    for index, part in enumerate(parts):
        # Also catches collisions with ignored files on case-sensitive hosts.
        names = {child.name for child in current.iterdir()}
        if part not in names and any(windows_key(n) == windows_key(part) for n in names):
            raise Rejected(f"Existing entry differs in case: {relative!r}")
        current /= part
        info = file_info(current)
        if info is None:
            return current.joinpath(*parts[index + 1:])
        if stat.S_ISDIR(info.st_mode) != (index < len(parts) - 1):
            raise Rejected(f"File/folder conflict at {relative!r}.")
    return current


def git_executable():
    command = shutil.which("git")
    if command:
        return command
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        desktop = Path(os.environ["LOCALAPPDATA"]) / "GitHubDesktop"
        versions = []
        for app in desktop.glob("app-*"):
            version = re.fullmatch(r"app-(\d+)\.(\d+)\.(\d+)(-.+)?", app.name)
            if version:
                key = (*map(int, version.groups()[:3]), version[4] is None)
                versions.append((key, app))
        for _, app in sorted(versions, reverse=True):
            git_path = app / "resources/app/git/cmd/git.exe"
            if git_path.is_file():
                return str(git_path)
    raise Rejected("Git is required. Install Git for Windows or GitHub Desktop.")


def _runtime_git_failure(command, error):
    record = error.record
    if record is not None and record.failure_kind == "config-policy":
        # _validate_effective_configuration reports only rejected key names and
        # source scopes, never configured values or raw stderr. Preserve this
        # precise safe Owner diagnosis rather than replacing it with a generic
        # content-filter message.
        reason = str(error).split(" (operation_id=", 1)[0]
    else:
        reason = {
            "detached-head": "Switch to a named mission branch in GitHub Desktop.",
            "missing-origin": "The checkout needs an origin remote. Configure origin in GitHub Desktop.",
            "content-filter": "A configured Git content filter failed. Ask the specialist to review the repository attributes.",
            "line-ending-policy": "Git's line-ending policy rejects these bytes. Ask the specialist to check .gitattributes.",
        }.get(error.failure_code)
    if reason is None and "filter" in str(error).lower():
        reason = "The repository uses a Git content filter that Bridge cannot safely apply."
    if reason is None:
        reason = f"Git {command} failed under the controlled Runtime. Check the selected checkout in GitHub Desktop."
    record = error.record
    if record is not None:
        reason += (
            f" (operation_id={record.operation_id}, "
            f"failure_kind={error.failure_code or record.failure_kind or 'unknown'})."
        )
    return reason


def git(repo, *args, input_data=None, allowed=(0,), object_directory=None, noninteractive=False,
        runtime=None, profile="read-only", repository_context=None, config_overrides=(),
        expected_postconditions=()):
    if runtime is not None:
        try:
            result = runtime.execute(
                args, cwd=repo, profile=profile, input_data=input_data,
                allowed_exit_codes=allowed, overrides=config_overrides,
                expected_postconditions=expected_postconditions,
                repository_environment=RepositoryEnvironment(object_directory=object_directory),
                repository_context=repository_context,
            )
        except GitRuntimeError as error:
            raise Rejected(_runtime_git_failure(args[0], error)) from error
        return result.stdout

    if not str(profile).startswith("sync-"):
        raise Rejected(
            f"Non-Sync Git operation {args[0]!r} requires an explicitly injected GitRuntime."
        )

    # Legacy route is reserved for the explicitly deferred Sync trust boundary.
    # Git must use the selected checkout even when launched from another Git process.
    blocked_environment = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                 "GIT_NAMESPACE", "GIT_CONFIG", "GIT_PREFIX", "GIT_CONFIG_COUNT",
                 "GIT_CONFIG_PARAMETERS", "GIT_QUARANTINE_PATH", "GIT_GRAFT_FILE",
                 "GIT_IMPLICIT_WORK_TREE", "GIT_SHALLOW_FILE"}
    env = {key: value for key, value in os.environ.items() if key not in blocked_environment}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    if noninteractive:
        env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    if object_directory is not None:
        env["GIT_OBJECT_DIRECTORY"] = str(object_directory)
    result = subprocess.run(
        [git_executable(), "-C", str(repo), "-c", "core.fsmonitor=false", *args],
        input=input_data, capture_output=True, env=env, timeout=120,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode not in allowed:
        detail = result.stderr.lower()
        if b"filter" in detail:
            reason = "A configured Git content filter failed. Share this result with the specialist."
        elif b"would be replaced by" in detail:
            reason = "Git's line-ending policy rejects these bytes. Ask the specialist to check .gitattributes."
        elif args[0] == "fetch":
            reason = "Fetch was rejected. Check network access, credentials, remote and tracking-ref policy (including remote rewind)."
        elif args[0] == "symbolic-ref":
            reason = "Switch to a named mission branch in GitHub Desktop."
        elif args[0] == "remote":
            reason = "The checkout needs an origin remote."
        else:
            reason = "Check the selected checkout in GitHub Desktop."
        raise Rejected(f"Git {args[0]} failed. {reason}")
    return result.stdout


def nul(data):
    return data.decode("utf-8").split("\0")[:-1]


def ignored(repo, paths, *, work=None, runtime=None):
    if not paths:
        return set()
    if runtime is None:
        with GitRuntime() as owned_runtime:
            return ignored(repo, paths, work=work, runtime=owned_runtime)
    payload = "\0".join([*paths, ""]).encode()
    context = None
    overrides = ()
    if work is not None:
        context = GitRepositoryContext(resolve_git_directory(repo), work)
        overrides = (
            ConfigOverride("core.excludesFile", os.devnull, "Bridge temporary ignore isolation"),
            ConfigOverride("core.ignoreCase", "false", "Bridge temporary ignore semantics"),
        )
    return set(nul(git(
        repo, "check-ignore", "--no-index", "-z", "--stdin",
        input_data=payload, allowed=(0, 1), runtime=runtime,
        repository_context=context, config_overrides=overrides,
    )))


def network_url(url):
    """Accept only an unambiguous, credential-free HTTPS or SSH URL."""
    if not url or any(ord(c) <= 32 or ord(c) == 127 for c in url) or any(c in url for c in "\\?#"):
        return False
    host = r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?"
    # scp-like syntax needs a user, so "C:/path" and "host:path" stay ambiguous.
    return any(re.fullmatch(pattern, url, re.IGNORECASE) for pattern in (
        rf"https://{host}(?::\d+)?/\S+", rf"ssh://(?:[a-z0-9._-]+@)?{host}(?::\d+)?/\S+",
        rf"[a-z0-9._][a-z0-9._-]*@{host}:(?!//)[^\s:]+"))


def protected_branch(name):
    """main and master, in any letter case, are never changed by a mission."""
    return name.casefold() in {"main", "master"}


def configured_origins(repo, *, runtime):
    return nul(git(repo, "config", "--get-all", "--null", "remote.origin.url",
                   allowed=(0, 1), runtime=runtime))


def snapshot_origin(repo, *, runtime):
    """Return the one usable network origin, or an empty string without guessing."""
    urls = configured_origins(repo, runtime=runtime)
    if len(urls) != 1:
        return ""
    if network_url(urls[0]):
        # Protocol 3 refuses every "://user@" form, even without a password. The
        # Candidate still receives such an SSH remote directly from the source.
        return "" if re.search(r"://[^/]*@", urls[0]) else urls[0]
    # identity() rejects embedded credentials instead of silently dropping them.
    return urls[0] if may_hold_credentials(urls[0]) else ""


def may_hold_credentials(origin):
    return bool(re.search(r"://[^/]*@", origin) and not network_url(origin)
                or re.match(r"[^/@:\s]+:[^/@\s]+@", origin))


def require_mission_identity(repo, meta, manifest, *, runtime):
    expected = identity(manifest)
    if meta == expected:
        return
    # An older snapshot recorded any configured origin, including a local one.
    if (meta["origin"] == "" and dict(expected, origin="") == meta
            and configured_origins(repo, runtime=runtime)[:1] == [expected["origin"]]):
        return
    raise Rejected("Repository, origin, branch or HEAD differs. Use the matching fresh snapshot.")


def identity(document):
    keys = ("repo", "origin", "head", "branch")
    if (not isinstance(document, dict) or type(document.get("version")) is not int
            or document["version"] != 3
            or any(not isinstance(document.get(k), str)
                   or not document[k].strip() and (k != "origin" or document[k])
                   or any(ord(ch) < 32 or ord(ch) == 127 for ch in document[k])
                   for k in keys)):
        raise Rejected("A valid Protocol 3 identity is required.")
    if (len(path_parts(document["repo"])) != 1
            or not HEAD.fullmatch(document["head"])):
        raise Rejected("Invalid repository name or HEAD.")
    origin = document["origin"]
    if (re.search(r"://[^/]*@", origin) or any(c in origin for c in "?#")
            or re.match(r"[^/@:\s]+:[^/@\s]+@", origin)):
        raise Rejected("Origin may contain credentials. Use a credential-free remote URL.")
    return {key: document[key] for key in keys}


def git_state(repo, *, clean, runtime=None, profile="read-only"):
    def run(*args, **kwargs):
        return git(repo, *args, runtime=runtime, profile=profile, **kwargs)

    try:
        git_dir = resolve_git_directory(repo)
    except ValueError as error:
        raise Rejected(f"Select a regular Git checkout or linked worktree: {error}") from error
    top = Path(os.fsdecode(run("rev-parse", "--show-toplevel").rstrip(b"\r\n")))
    if top != repo:
        raise Rejected("Select the Git repository root.")
    if any((git_dir / name).exists() for name in IN_PROGRESS):
        raise Rejected("Finish the Git operation in progress first.")
    if str(profile).startswith("sync-"):
        origin = run("remote", "get-url", "origin").decode().rstrip("\r\n")
    else:
        origin = snapshot_origin(repo, runtime=runtime)
    meta = identity(dict(version=3, repo=repo.name, origin=origin,
                         head=run("rev-parse", "HEAD").decode().strip(),
                         branch=run("symbolic-ref", "--short", "HEAD").decode().strip()))
    if any(not entry.startswith("H ") for entry in nul(run("ls-files", "-v", "-z"))):
        raise Rejected("Unsupported index flags. Use an ordinary full checkout.")
    index = tuple(nul(run("ls-files", "--stage", "-z")))
    for entry in index:
        if not re.fullmatch(r"(100644|100755) [0-9a-f]+ 0\t.+", entry, re.DOTALL):
            raise Rejected("The repository contains a link, submodule, or unresolved entry.")
    paths = [entry.split("\t", 1)[1] for entry in index]
    check_paths(paths)
    if clean:
        for path in paths:
            target(repo, path)
        if runtime is not None:
            try:
                runtime.preflight_attributes(paths, cwd=repo)
            except GitRuntimeError as error:
                raise Rejected(_runtime_git_failure("attributes", error)) from error
        if run("status", "--porcelain=v1", "-z", "--untracked-files=all",
               "--ignore-submodules=none"):
            raise Rejected("Repository has uncommitted changes. Preserve them in GitHub Desktop first.")
    return meta, index, paths


def read_tree(repo, paths):
    files = {}
    total = 0
    for path in paths:
        full = target(repo, path)
        info = file_info(full)
        if info is None or total + info.st_size > LIMIT:
            raise Rejected("A tracked file is missing or the repository exceeds 256 MiB.")
        with full.open("rb") as stream:
            data = stream.read(LIMIT - total + 1)
        total += len(data)
        if total > LIMIT:
            raise Rejected("The repository exceeds 256 MiB.")
        files[path] = data
    return files


def verify_index_bytes(repo, index, *, runtime=None, profile="read-only"):
    def run(*args, **kwargs):
        return git(repo, *args, runtime=runtime, profile=profile, **kwargs)

    # hash-object applies the same clean filters as Git, for CRLF checkouts and
    # tracked .gitattributes. Status alone can miss edits with the same stat data.
    paths = []
    expected = []
    for entry in index:
        fields, path = entry.split("\t", 1)
        if "\n" in path or "\r" in path:
            raise Rejected("Unsupported newline in a tracked file name.")
        paths.append(path)
        expected.append(fields.split()[1])
    if paths:
        actual = run("hash-object", "--stdin-paths",
                     input_data="".join(f"{p}\n" for p in paths).encode()).decode().splitlines()
        if actual != expected:
            raise Rejected("Tracked files differ from the index. Preserve your changes first.")


def json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Rejected("Duplicate JSON key.")
        result[key] = value
    return result


def package(path, metadata):
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > MAX_FILES + 1 or sum(i.file_size for i in members) > LIMIT:
                raise Rejected("The archive exceeds the file count or 256 MiB limit.")
            names = set()
            paths = []
            for item in members:
                name = item.orig_filename
                mode = stat.S_IFMT(item.external_attr >> 16)
                if (name != item.filename or name in names or item.is_dir()
                        or mode not in (0, stat.S_IFREG)
                        or item.external_attr & 0x410 or item.flag_bits & 1):
                    raise Rejected(f"Unsupported or duplicate archive entry {name!r}.")
                names.add(name)
                if name == metadata:
                    if item.file_size > MAX_METADATA:
                        raise Rejected("Archive metadata exceeds 16 MiB.")
                elif name.startswith("files/"):
                    paths.append(name[6:])
                else:
                    raise Rejected(f"Unexpected archive entry {name!r}.")
            check_paths(paths)
            doc = json.loads(archive.read(metadata).decode("utf-8-sig"),
                             object_pairs_hook=json_object)
            identity(doc)
            return doc, {p: archive.read("files/" + p) for p in paths}
    except (OSError, KeyError, zipfile.BadZipFile, UnicodeError, json.JSONDecodeError,
            RuntimeError, NotImplementedError, RecursionError) as error:
        raise Rejected(f"Cannot read {metadata} package. {diagnostic(error)}") from error


def encode(document):
    return json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")


@contextmanager
def new_archive(output, compression):
    output = Path(output)
    directory(output.parent)
    # Exclusive creation preserves any existing Owner file, even if it is ignored.
    with output.open("xb") as stream:
        try:
            with zipfile.ZipFile(stream, "w", compression) as archive:
                yield archive
        except BaseException:
            stream.close()
            output.unlink()
            raise


def write_archive(output, metadata, document, files, *, exchange=True):
    document_data = encode(document)
    if exchange and (len(files) > MAX_FILES or len(document_data) > MAX_METADATA
                     or sum(map(len, files.values())) + len(document_data) > LIMIT):
        raise Rejected("Output exceeds the Protocol 3 package limits used by Bridge.")
    with new_archive(output, zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(metadata, document_data)
        for path, data in sorted(files.items()):
            archive.writestr("files/" + path, data)


def outside(path, root):
    path = Path(path)
    if path.resolve().is_relative_to(root):
        raise Rejected(f"Choose an output outside {root}.")
    return path


def snapshot(repo, output, *, notify=None, describe=None, runtime=None):
    if runtime is None:
        with GitRuntime() as owned_runtime:
            return snapshot(repo, output, notify=notify, describe=describe, runtime=owned_runtime)
    repo = directory(repo)
    require_ready(repo, notify)
    output = outside(output, repo)
    meta, index, paths = git_state(repo, clean=True, runtime=runtime)
    if describe is not None:
        describe({key: meta[key] for key in ("repo", "branch", "head")})
    verify_index_bytes(repo, index, runtime=runtime)
    files = read_tree(repo, paths)
    if git_state(repo, clean=True, runtime=runtime) != (meta, index, paths) or read_tree(repo, paths) != files:
        raise Rejected("The repository changed during capture. Capture a fresh snapshot.")
    verify_index_bytes(repo, index, runtime=runtime)
    require_ready(repo, notify)
    write_archive(output, "snapshot.json", dict(version=3, hashes=hashes(files), **meta), files)
    return meta


def sync_hooks(repo):
    # Do not silently bypass Owner hook policy or execute checkout-mutating hooks.
    for name in ("reference-transaction", "post-merge", "post-index-change", "pre-auto-gc"):
        hook = Path(os.fsdecode(git(repo, "rev-parse", "--git-path", "hooks/" + name,
                                   profile="sync-legacy-hooks").rstrip(b"\r\n")))
        if not hook.is_absolute():
            hook = repo / hook
        if hook.exists() and (os.name == "nt" or os.access(hook, os.X_OK)):
            raise Rejected(f"Sync blocked by configured {name} hook. Use your normal Git workflow.")


def sync_attributes(repo, paths, source=None):
    if not paths:
        return {}
    args = ["check-attr", "-z", "--stdin"]
    if source:
        args.append("--source=" + source)
    args.extend(("filter", "text", "eol", "crlf", "ident", "working-tree-encoding"))
    values = nul(git(repo, *args, input_data="\0".join([*paths, ""]).encode(),
                     profile="sync-legacy-attributes"))
    return {(path, attr): value for path, attr, value in zip(values[::3], values[1::3], values[2::3], strict=True)}


def sync_policy(repo, paths, incoming, fetched):
    before = sync_attributes(repo, paths)
    after = sync_attributes(repo, incoming, fetched)
    for policy in (before, after):
        if any(attr == "filter" and value not in ("unset", "unspecified")
               for (_, attr), value in policy.items()):
            raise Rejected("External content filter affects the checkout; use your normal Git workflow.")
    # A policy change can invalidate bytes Git leaves untouched. Conservatively
    # reject changes to effective conversion policy on existing retained paths.
    for key in before.keys() & after.keys():
        if before[key] != after[key]:
            raise Rejected(f"Content conversion policy changes for existing file {key[0]!r}; use your normal Git workflow.")


def sync_repository(repo, *, notify=None):
    """Fetch the active branch's configured upstream and advance only safely."""
    repo = directory(repo)
    def sync_git(*args, **kwargs):
        return git(repo, *args, profile="sync-legacy", **kwargs)

    require_ready(repo, notify)
    meta, index, paths = git_state(repo, clean=False, profile="sync-legacy-state")
    sync_hooks(repo)
    branch, head = meta["branch"], meta["head"]
    ref = "refs/heads/" + branch
    upstream = sync_git("for-each-ref", "--format=%(upstream:remotename)%00%(upstream:remoteref)%00%(upstream)", ref).decode().rstrip("\r\n").split("\0")
    if (len(upstream) != 3 or not all(upstream) or upstream[0] == "."
            or upstream[0].startswith("-") or not upstream[1].startswith("refs/heads/")
            or not upstream[2].startswith("refs/remotes/")):
        raise Rejected("No supported remote upstream. Configure tracking for the active branch first.")
    remote, source, tracking = upstream
    # Explicit refspec: do not run configured wildcard fetches, prune or update local branches.
    try:
        sync_git("fetch", "--no-tags", "--no-prune", "--no-recurse-submodules",
            "--no-auto-maintenance", "--refmap=", "--", remote, source + ":" + tracking, noninteractive=True)
    except subprocess.TimeoutExpired as error:
        raise Rejected("Fetch timed out. Check network access and credentials before retrying.") from error
    fetched = sync_git("rev-parse", "--verify", tracking + "^{commit}").decode().strip()
    if git_state(repo, clean=False, profile="sync-legacy-state") != (meta, index, paths):
        raise Rejected("The checkout changed during Fetch. No update attempted.")
    counts = sync_git("rev-list", "--left-right", "--count", head + "..." + fetched).split()
    ahead, behind = map(int, counts)
    context = f"Branch {branch}\nHEAD {head}\nUpstream {remote}:{source}\nFetched upstream {fetched}\nAhead {ahead}; behind {behind}."
    if not behind:
        return ("Fetched. Local branch is ahead; nothing to update." if ahead else
                "Fetched. Repository is up to date.") + "\n" + context
    if ahead:
        return "Fetched. Branches have diverged; no local update performed.\n" + context
    # Git's ordinary status omits ignored files; explicitly protect incoming paths too.
    try:
        incoming = []
        for entry in nul(sync_git("ls-tree", "-r", "-z", fetched)):
            fields, path = entry.split("\t", 1)
            if not re.fullmatch(r"100(?:644|755) blob [0-9a-f]+", fields):
                raise Rejected("Upstream contains an unsupported link or submodule.")
            incoming.append(path)
        check_paths(incoming)
        sync_policy(repo, paths, incoming, fetched)
        git_state(repo, clean=True, profile="sync-legacy-state")
        verify_index_bytes(repo, index, profile="sync-legacy-index")
        for path in incoming:
            full = target(repo, path)
            if path not in paths and file_info(full) is not None:
                raise Rejected("An incoming file would collide with a local file.")
        require_ready(repo, notify)
        if git_state(repo, clean=True, profile="sync-legacy-state") != (meta, index, paths):
            raise Rejected("The checkout changed during Sync.")
        verify_index_bytes(repo, index, profile="sync-legacy-index")
        original = read_tree(repo, paths)
        sync_hooks(repo)
    except Rejected as error:
        return f"Fetched. Local update blocked: {error}\n{context}"
    # Merge the exact fetched commit, never pull/rebase/stash or overwrite ignored files.
    try:
        sync_git("merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", fetched)
        after, after_index, after_paths = git_state(repo, clean=True, profile="sync-legacy-state")
        verify_index_bytes(repo, after_index, profile="sync-legacy-index")
        if (after != dict(meta, head=fetched) or set(after_paths) != set(incoming)
                or sync_git("write-tree").strip() != sync_git("rev-parse", fetched + "^{tree}").strip()):
            raise Rejected("Unexpected checkout identity after update.")
    except Exception as error:
        try:
            unchanged = (git_state(repo, clean=True, profile="sync-legacy-state") == (meta, index, paths)
                         and read_tree(repo, paths) == original)
        except Exception:
            unchanged = False
        if unchanged:
            return f"Fetched. Local update blocked; original checkout verified unchanged. {failure_detail(error)}\n{context}"
        raise RuntimeError("Sync update could not be confirmed. Inspect the checkout before retrying.") from error
    return f"Synced by fast-forward.\n{context}\nNew HEAD {fetched}"


def candidate_module(name):
    """Load a Candidate module. The specialist's copy of Bridge has none."""
    own = Path(__file__).resolve().with_name(name + ".py")
    if not own.is_file():
        raise Rejected("Candidates need the Owner's complete Bridge installation.")
    module = importlib.import_module(name)
    if Path(module.__file__).resolve() != own:
        raise Rejected(f"Another program provides {name}. Start Bridge with Launch.cmd.")
    return module


def open_folder(path):
    """Ask the desktop to show one folder. The request is not proof of a window."""
    if os.name == "nt":
        os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def recover_candidates(*, runtime, storage=None):
    """Reconcile every unfinished Candidate and report all that are still present.

    Interrupted work continues only where durable evidence proves that it is
    safe. Anything else is reported for review and stays unchanged.
    """
    missions, patches = candidate_module("mission_candidate"), candidate_module("patch_candidate")
    results = []
    for name in missions.list_candidates(storage):
        try:
            report = missions.recover(name, runtime=runtime, storage=storage, retry=True)
            if report.state.value != "CREATION_FAILED":
                results.append((name, report.summary()))
        except Exception as error:
            results.append((name, f"Mission Candidate {name} could not be read. {failure_detail(error)}"))
    for name in patches.list_candidates(storage):
        try:
            report = patches.resume(name, runtime=runtime, storage=storage)
            if report.state.value != "OWNER_REMOVED":
                results.append((name, report.summary()))
        except Exception as error:
            text = failure_detail(error)
            results.append((name, text if name in text else f"Patch Candidate {name}: {text}"))
    return results


def capture_handoff(repo, output, *, notify=None, describe=None, runtime=None):
    """Bundle the unchanged Protocol 3 snapshot with the stable specialist tools."""
    if runtime is None:
        with GitRuntime() as owned_runtime:
            return capture_handoff(repo, output, notify=notify, describe=describe, runtime=owned_runtime)
    output = outside(output, directory(repo))
    operational = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as stage:
        captured = Path(stage) / "snapshot.zip"
        meta = snapshot(repo, captured, notify=notify, describe=describe, runtime=runtime)
        with new_archive(output, zipfile.ZIP_STORED) as archive:
            archive.write(captured, "snapshot.zip")
            for name in ("bridge.py", "git_runtime.py", "SPECIALIST.md"):
                archive.write(operational / name, name)
    return meta


def load_snapshot(path):
    meta, files = package(path, "snapshot.json")
    if meta.get("hashes") != hashes(files):
        raise Rejected("Snapshot integrity mismatch.")
    return meta, files


def work_receipt(work):
    return work.with_name(work.name + ".bridge-base")


def work_identity(meta):
    return digest(json.dumps(meta, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def unpack(snapshot_path, work):
    meta, files = load_snapshot(snapshot_path)
    work = Path(work)
    work = directory(work.parent) / work.name
    receipt = work_receipt(work)
    if file_info(receipt) is not None:
        raise Rejected("Choose a fresh Work directory and keep its .bridge-base file beside it.")
    work.mkdir()  # A failed or partial extraction has no receipt.
    for path, data in sorted(files.items()):
        full = target(work, path)
        full.parent.mkdir(parents=True, exist_ok=True)
        with full.open("xb") as stream:
            stream.write(data)
    if read_tree(work, files) != files:
        raise Rejected("The unpacked Work does not match the snapshot.")
    with receipt.open("x", encoding="ascii") as stream:
        stream.write(work_identity(meta))
    return meta


def walk_work(work):
    files, unsafe = set(), {}
    for folder, dirs, names in os.walk(work, onerror=fail_walk):
        if Path(folder) == work and ".git" in dirs:
            dirs.remove(".git")
        for name in dirs + names:
            full = Path(folder) / name
            relative = full.relative_to(work).as_posix()
            try:
                file_info(full)
            except Rejected as error:
                # The path itself can be compared with ignore rules. Its
                # contents must never be enumerated or used as mission input.
                unsafe[relative] = error
                if name in dirs:
                    dirs.remove(name)
            else:
                if name in names:
                    files.add(relative)
    return files, unsafe


def fail_walk(error):
    raise error


def new_junk(path, base_dirs):
    parts = path.split("/")
    return (any((p in JUNK_DIRS or p.endswith(".egg-info"))
                and "/".join(parts[:i + 1]).casefold() not in base_dirs
                for i, p in enumerate(parts[:-1]))
            or parts[-1] in JUNK_FILES or parts[-1].endswith((".pyc", ".pyo")))


def mission(snapshot_path, work, commit, output, *, delete=(), include=(), skip=(), runtime=None):
    if runtime is None:
        with GitRuntime() as owned_runtime:
            return mission(snapshot_path, work, commit, output, delete=delete,
                           include=include, skip=skip, runtime=owned_runtime)
    meta, base = load_snapshot(snapshot_path)
    if not isinstance(commit, str) or not commit.strip() or "\0" in commit:
        raise Rejected("Provide a commit message.")
    work = directory(work)
    receipt = work_receipt(work)
    info = file_info(receipt)
    if (info is None or not stat.S_ISREG(info.st_mode) or info.st_size != 64
            or receipt.read_bytes() != work_identity(meta).encode("ascii")):
        raise Rejected("Use Work created by unpacking this exact snapshot with Bridge.")
    output = outside(output, work)
    prediction = outside(output.with_name("next-base.zip"), work)
    if output.resolve() == prediction.resolve() or prediction.exists():
        raise Rejected("Choose a fresh output directory for the mission and next-base.zip.")
    paths, unsafe = walk_work(work)
    base_dirs = {part.casefold() for p in base for part in
                 (parent.as_posix() for parent in Path(p).parents)}
    base_names = {p.casefold() for p in base} | base_dirs
    for path, error in unsafe.items():
        if path.casefold() in base_names:
            raise error
    missing = base.keys() - paths
    if missing != set(delete):
        raise Rejected("Confirm every intentionally removed tracked path with --delete. "
                       f"Missing: {', '.join(sorted(missing)) or 'none'}.")
    new = paths - base.keys()
    required = set(include)
    if not required <= new:
        raise Rejected("--include must name new files present in Work.")
    cache = {p for p in new if new_junk(p, base_dirs)}
    discarded = set(skip)
    if not discarded <= cache or discarded & required:
        raise Rejected("--skip must name new cache-like files and cannot overlap --include.")
    for path in new | unsafe.keys():
        path_parts(path)
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        git(temp, "init", "--quiet", "--template=", runtime=runtime, profile="temporary-init",
            expected_postconditions=(ExpectedPostcondition("path_exists", str(temp / ".git"), True),))
        exclusions = ignored(temp, sorted(new | unsafe.keys()), work=work, runtime=runtime)
        for path, error in unsafe.items():
            if path not in exclusions:
                raise error
        if required & exclusions:
            raise Rejected("Required additions match the edited repository's .gitignore: "
                           + ", ".join(sorted(required & exclusions)))
        unresolved = cache - exclusions - required - discarded
        if unresolved:
            raise Rejected("Review new cache-like files. Use --include PATH for intended files, "
                           "--skip PATH for disposable files, or clean them from Work:\n"
                           + "\n".join(sorted(unresolved)))
        candidates = sorted(new - discarded - exclusions)
        original_rules = temp / "base-rules"
        original_rules.mkdir()
        for path, data in base.items():
            if path.rsplit("/", 1)[-1] == ".gitignore":
                rule = original_rules / path
                rule.parent.mkdir(parents=True, exist_ok=True)
                rule.write_bytes(data)
        transition = ignored(temp, candidates, work=original_rules, runtime=runtime)
        if transition:
            raise Rejected("The snapshot's ignore rules still exclude these additions. "
                           "Send the ignore-rule change in its own mission first: "
                           + ", ".join(sorted(transition)))
    skipped = (new | unsafe.keys()) - set(candidates)
    paths -= skipped
    check_paths(paths | base.keys())
    files = read_tree(work, sorted(paths))
    changes = []
    payload = {}
    for path in sorted(base.keys() | paths):
        old, new_data = base.get(path), files.get(path)
        if old == new_data:
            continue
        change = {"op": "A" if old is None else "D" if new_data is None else "M",
                  "path": path}
        if old is not None:
            change["sha256"] = digest(old)
        if new_data is not None:
            change["new_sha256"] = digest(new_data)
            payload[path] = new_data
        changes.append(change)
    if not changes:
        raise Rejected("No transferable changes. Skipped: " + (", ".join(sorted(skipped)) or "none"))
    manifest = dict(version=3, commit=commit, base=hashes(base), changes=changes,
                    **identity(meta))
    write_archive(output, "manifest.json", manifest, payload)
    try:
        expected = dict(version=3, parent=meta["head"], repo=meta["repo"],
                        origin=meta["origin"], branch=meta["branch"])
        write_archive(prediction, "expected.json", expected, files)
    except BaseException:
        output.unlink()
        raise
    return changes, sorted(skipped)


@dataclass(frozen=True)
class Change:
    path: str
    old: bytes | None
    new: bytes | None


@dataclass(frozen=True)
class ApplyResult:
    changes: list[Change]
    commit_message: str
    readiness: Readiness
    candidate: object | None = None  # MissionReport when main or master was selected.

    def summary(self):
        if self.candidate is not None:
            return self.candidate.summary()
        return (f"Applied and verified {len(self.changes)} changes. "
                + self.readiness.guidance(applied=True))


def plan_changes(manifest, payload, base):
    if manifest.get("base") != hashes(base):
        raise Rejected("The complete tracked file inventory differs from the mission base.")
    changes, commit = manifest.get("changes"), manifest.get("commit")
    if (not isinstance(changes, list) or not changes
            or not isinstance(commit, str) or not commit.strip() or "\0" in commit):
        raise Rejected("Mission needs a commit message and at least one change.")
    plan = []
    seen = set()
    needed = set()
    for change in changes:
        if not isinstance(change, dict):
            raise Rejected("Each change must be an object.")
        path, op = change.get("path"), change.get("op")
        path_parts(path)
        if (path in seen or op not in ("A", "M", "D")
                or (op == "A") != (path not in base)):
            raise Rejected(f"Duplicate or invalid change for {path!r}.")
        seen.add(path)
        old = base.get(path)
        new = None if op == "D" else payload.get(path)
        if old is not None and digest(old) != change.get("sha256"):
            raise Rejected(f"Old hash mismatch for {path!r}.")
        if op != "D":
            needed.add(path)
            if new is None or digest(new) != change.get("new_sha256"):
                raise Rejected(f"Missing or corrupt payload for {path!r}.")
        if old == new:
            raise Rejected(f"Change has no effect: {path!r}.")
        plan.append(Change(path, old, new))
    if needed != payload.keys():
        raise Rejected("Unexpected payload entries.")
    check_paths(base.keys() | seen)
    return plan


def read_current(repo, path):
    full = target(repo, path)
    info = file_info(full)
    if info is None:
        return full, None, None
    with full.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    return full, data, stat.S_IMODE(info.st_mode)


def confirm_target(repo, path, expected, mode):
    full, current, current_mode = read_current(repo, path)
    if current != expected or current_mode != mode:
        raise Rejected(f"Target changed during application: {path!r}.")
    return full


@contextmanager
def pinned_parent(repo, relative):
    """Hold every parent directory of one entry while that entry is removed.

    POSIX yields a descriptor for a removal relative to the pinned directory.
    Windows yields None: its handles do not share delete access, so nobody can
    rename a parent and put a junction in its place while they are open.
    """
    parents = path_parts(relative)[:-1]
    held = []
    try:
        if os.name == "nt":
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateFileW.restype = ctypes.c_void_p
            kernel.CreateFileW.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                           ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p)
            kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
            for depth in range(len(parents) + 1):
                # FILE_LIST_DIRECTORY, shared for read and write, OPEN_EXISTING,
                # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT.
                handle = kernel.CreateFileW(str(repo.joinpath(*parents[:depth])), 1, 3, None, 3, 0x02200000, None)
                if handle == ctypes.c_void_p(-1).value:
                    raise ctypes.WinError(ctypes.get_last_error())
                held.append(handle)
            yield None
        else:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            held.append(os.open(repo, flags))
            for part in parents:
                held.append(os.open(part, flags, dir_fd=held[-1]))
            yield held[-1]
    finally:
        for handle in reversed(held):
            kernel.CloseHandle(handle) if os.name == "nt" else os.close(handle)


def remove_entry(repo, relative, *, confirm=None):
    """Remove one checked entry without following a parent that was swapped after the check."""
    with pinned_parent(repo, relative) as parent:
        # Without a confirmation the entry is a folder; only an empty one can disappear.
        full = confirm() if confirm else repo / relative
        if parent is None:
            full.unlink() if confirm else full.rmdir()
        else:
            (os.unlink if confirm else os.rmdir)(full.name, dir_fd=parent)


def save_file(path, data, mode, *, replace, before_publish, on_publish):
    # A complete staging file makes a failed write safe for the existing target.
    fd, name = tempfile.mkstemp(prefix=".llm-bridge-", dir=path.parent)
    staged = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if mode is not None:
            staged.chmod(mode)
        published_mode = stat.S_IMODE(staged.stat().st_mode)
        before_publish()
        if replace:
            os.replace(staged, path)
        else:
            os.link(staged, path)  # Atomic create without overwriting an existing file.
        on_publish(published_mode)
    finally:
        staged.unlink(missing_ok=True)


def report_notice(notify, message):
    if notify is None:
        print(message, file=sys.stderr)
    else:
        notify(message)


def recovery_path(repo):
    try:
        git_dir = resolve_git_directory(repo)
    except ValueError as error:
        raise Rejected(f"Cannot resolve the repository's per-worktree Git directory: {error}") from error
    return git_dir / "llm-bridge-recovery"


def retire_recovery(recovery, notify):
    """Only a verified terminal operation may leave the active recovery slot."""
    retired = recovery.with_name(f"llm-bridge-finished-{uuid4().hex}")
    try:
        recovery.rename(retired)
    except OSError as error:
        report_notice(notify, "Recovery cleanup is pending. " + diagnostic(error))
        return False
    try:
        shutil.rmtree(retired)
    except OSError as error:
        report_notice(notify, "The repository can continue. A private backup from a completed "
                      f"operation remains in {retired.name}. Share the report, not the backup. "
                      + diagnostic(error))
    return True


def finish_recovery(recovery, notify):
    temporary = recovery / "verified.tmp"
    try:
        # Publish the marker only after the write and close both succeed.
        with temporary.open("xb") as marker:
            marker.write(b"1")
        temporary.replace(recovery / "verified")
    except OSError as error:
        report_notice(notify, "Bridge could not record recovery completion. " + diagnostic(error))
        return Readiness.REVIEW_REQUIRED
    if retire_recovery(recovery, notify):
        return Readiness.READY
    return Readiness.CLEANUP_PENDING


def require_ready(repo, notify):
    recovery = recovery_path(repo)
    info = file_info(recovery)
    if info is None:
        return
    readiness = Readiness.REVIEW_REQUIRED
    if stat.S_ISDIR(info.st_mode):
        marker = recovery / "verified"
        result = file_info(marker)
        if (result is not None and stat.S_ISREG(result.st_mode)
                and result.st_size == 1 and marker.read_bytes() == b"1"):
            if retire_recovery(recovery, notify):
                return
            readiness = Readiness.CLEANUP_PENDING
    raise Rejected(f"Bridge recovery is pending in {repo.name}. {readiness.guidance()}")


def git_attributes(repo, paths, name, *, runtime=None):
    if not paths:
        return {}
    values = nul(git(repo, "check-attr", "-z", "--stdin", name,
                     input_data="\0".join([*paths, ""]).encode(), runtime=runtime))
    return dict(zip(values[::3], values[2::3], strict=True))


def preflight_expected_attributes(repo, expected, runtime):
    if runtime is None or not expected:
        return
    with tempfile.TemporaryDirectory() as temporary_worktree:
        worktree = Path(temporary_worktree)
        for path, data in expected.items():
            if path.rsplit("/", 1)[-1] != ".gitattributes":
                continue
            target_path = worktree / Path(path)
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(data)
        try:
            runtime.preflight_attributes(
                expected.keys(), cwd=repo,
                repository_context=GitRepositoryContext(resolve_git_directory(repo), worktree),
            )
        except GitRuntimeError as error:
            raise Rejected(_runtime_git_failure("attributes", error)) from error


def git_blob(data, algorithm):
    return hashlib.new(algorithm, f"blob {len(data)}\0".encode() + data).hexdigest()


def verify_commit_effect(repo, index, expected, updated, before_filters, *, runtime=None):
    # Inspect the effective post-mission policy on the real checkout. Do not
    # run external content filters on a changed payload or a new assignment.
    filters = git_attributes(repo, expected, "filter", runtime=runtime)
    previous = {entry.split("\t", 1)[1]: entry.split()[1] for entry in index}
    policy_changed = any(p.rsplit("/", 1)[-1] == ".gitattributes" for p in updated)
    to_check = []
    for path, value in filters.items():
        if value not in ("unset", "unspecified"):
            if path in updated or value != before_filters.get(path):
                raise Rejected(f"An external Git content filter affects {path!r}. "
                               "Ask the specialist for a mission that preserves Git's tracked content.")
        elif path in updated or before_filters.get(path) != value or policy_changed:
            to_check.append(path)
    if not to_check:
        return []
    # Git applies safecrlf only when it writes a blob. Keep those objects out
    # of the Owner's object database and leave the real index untouched.
    with tempfile.TemporaryDirectory() as objects:
        actual = git(repo, "hash-object", "-w", "--stdin-paths", object_directory=objects,
                     input_data="".join(f"{p}\n" for p in to_check).encode(), runtime=runtime, profile="object-write").decode().splitlines()
    algorithm = git(repo, "rev-parse", "--show-object-format", runtime=runtime).decode().strip()
    normalized = []
    for path, oid in zip(to_check, actual, strict=True):
        data = expected[path]
        raw = git_blob(data, algorithm)
        if path not in updated:
            if oid != previous[path]:
                raise Rejected(f"Git would also change unchanged file {path!r}. Split the policy change.")
        elif oid == previous.get(path):
            raise Rejected(f"Git would record no change for {path!r} under the current attributes.")
        elif oid != raw:
            if oid != git_blob(data.replace(b"\r\n", b"\n"), algorithm):
                raise Rejected(f"Git would transform the content of {path!r} before commit.")
            normalized.append(path)
    return normalized


def apply(repo, mission_path, *, operational=None, notify=None, describe=None, runtime=None,
          storage=None):
    """Apply directly to a mission branch, or prepare a Candidate for main/master."""
    if runtime is None:
        with GitRuntime() as owned_runtime:
            return apply(repo, mission_path, operational=operational, notify=notify,
                         describe=describe, runtime=owned_runtime, storage=storage)
    repo = directory(repo)
    operational = Path(operational or Path(__file__).parent).resolve()
    if operational.is_relative_to(repo) or repo.is_relative_to(operational):
        raise Rejected("Use a separate Bridge folder outside the development checkout.")
    require_ready(repo, notify)
    manifest, payload = package(mission_path, "manifest.json")
    meta, index, paths = git_state(repo, clean=True, runtime=runtime)
    if describe is not None:
        describe({key: meta[key] for key in ("repo", "branch", "head")})
    require_mission_identity(repo, meta, manifest, runtime=runtime)
    if protected_branch(meta["branch"]):
        return candidate_module("mission_candidate").prepare(
            repo, mission_path, runtime=runtime, storage=storage, notify=notify,
            operational=operational)
    return apply_changes(repo, manifest, payload, (meta, index, paths), notify=notify, runtime=runtime)


def require_mutable_checkout(state):
    """Refuse every tracked-file mutation of a checkout on main or master.

    This guards the mutation itself, so no caller can bypass it by choosing
    another entry point.
    """
    if protected_branch(state[0]["branch"]):
        raise Rejected("Bridge never changes files on main or master directly.")


def apply_changes(repo, manifest, payload, state, *, notify=None, runtime):
    """Run the one tracked-file transaction used by Direct Apply and Mission Candidates."""
    meta, index, paths = state
    require_mutable_checkout(state)
    verify_index_bytes(repo, index, runtime=runtime)
    base = read_tree(repo, paths)
    plan = plan_changes(manifest, payload, base)
    additions = [c.path for c in plan if c.old is None]
    excluded = ignored(repo, additions, runtime=runtime)
    if excluded:
        raise Rejected("The selected checkout's current ignore rules exclude: "
                       + ", ".join(sorted(excluded))
                       + ". Share this result. A rule change may need a separate mission.")
    modes = {}
    for change in plan:
        _, current, mode = read_current(repo, change.path)
        if current != change.old:
            raise Rejected(f"Target already exists or changed: {change.path!r}.")
        modes[change.path] = mode

    expected = dict(base)
    for change in plan:
        if change.new is None:
            expected.pop(change.path, None)
        else:
            expected[change.path] = change.new
    preflight_expected_attributes(repo, expected, runtime)
    before_filters = git_attributes(repo, paths, "filter", runtime=runtime)
    recovery = recovery_path(repo)
    try:
        recovery.mkdir()
    except FileExistsError as error:
        raise Rejected(f"A Bridge operation or recovery is pending at {recovery}.") from error
    verified = False
    rollback = None
    started_mutation = False
    done = []
    published_modes = {}
    created = []
    try:
        original = {c.path: c.old for c in plan if c.old is not None}
        # The base and mission were bounded before planning. Local backup
        # metadata need not fit in the transfer package's size budget.
        write_archive(recovery / "original.zip", "recovery.json",
                      dict(version=3, modes=modes, changes=manifest["changes"], **meta),
                      original, exchange=False)
        if (git_state(repo, clean=True, runtime=runtime) != (meta, index, paths)
                or read_tree(repo, paths) != base or ignored(repo, additions, runtime=runtime)):
            raise Rejected("Repository changed during validation.")
        for change in sorted(plan, key=lambda row: row.new is not None):
            current_state = git_state(repo, clean=False, runtime=runtime)
            require_mutable_checkout(current_state)
            if current_state != (meta, index, paths):
                raise Rejected("Git state changed during application.")
            mode = modes[change.path]
            full = confirm_target(repo, change.path, change.old, mode)
            started_mutation = True
            if change.new is None:
                remove_entry(repo, change.path,
                             confirm=lambda: confirm_target(repo, change.path, change.old, mode))
                done.append(change)
            else:
                for parent in reversed(full.parents):
                    if parent != repo and parent.is_relative_to(repo) and file_info(parent) is None:
                        parent.mkdir()
                        created.append(parent)
                def record_publication(published_mode):
                    done.append(change)
                    published_modes[change.path] = published_mode

                save_file(full, change.new, mode, replace=change.old is not None,
                          before_publish=lambda: confirm_target(repo, change.path, change.old, mode),
                          on_publish=record_publication)

        for change in plan:
            if change.new is None and file_info(target(repo, change.path)) is not None:
                raise Rejected(f"Deletion verification failed: {change.path!r}.")
        normalized = verify_commit_effect(repo, index, expected, {c.path for c in plan}, before_filters, runtime=runtime)
        if (git_state(repo, clean=False, runtime=runtime) != (meta, index, paths)
                or read_tree(repo, expected) != expected
                or set(nul(git(repo, "ls-files", "--others", "--exclude-standard", "-z", runtime=runtime))) != set(additions)):
            raise Rejected("Final repository state differs from the mission.")
        if normalized:
            report_notice(notify, "Git will normalize line endings when committing: " + ", ".join(normalized))
        verified = True
    except (Exception, KeyboardInterrupt) as error:
        if not started_mutation:
            verified = True
            raise
        problems = []
        for change in reversed(done):
            try:
                full, current, mode = read_current(repo, change.path)
                if current != change.new or mode != published_modes.get(change.path):
                    raise Rejected(f"Target changed after Bridge wrote it: {change.path!r}.")
                if change.old is None:
                    remove_entry(repo, change.path,
                                 confirm=lambda: confirm_target(repo, change.path, change.new, mode))
                else:
                    save_file(full, change.old, modes[change.path], replace=current is not None,
                              before_publish=lambda: confirm_target(repo, change.path, change.new, mode),
                              on_publish=lambda mode: None)
            except Exception as undo_error:
                problems.append(failure_detail(undo_error))
        for parent in reversed(created):
            try:
                remove_entry(repo, parent.relative_to(repo).as_posix())
            except OSError as undo_error:
                problems.append(failure_detail(undo_error))
        try:
            if (git_state(repo, clean=True, runtime=runtime) != (meta, index, paths)
                    or read_tree(repo, paths) != base
                    or any(file_info(target(repo, path)) is not None for path in additions)
                    or any(read_current(repo, path)[2] != mode for path, mode in modes.items())):
                raise Rejected("Original state could not be verified.")
        except Exception as verification_error:
            problems.append(failure_detail(verification_error))
        if problems:
            message = f"{failure_detail(error)}. Recovery could not be verified. "
            raise ApplyFailed(message + " ".join(problems), restored=False,
                              readiness=Readiness.REVIEW_REQUIRED, recovery=recovery) from error
        verified = True
        rollback = error
    finally:
        if verified:
            readiness = finish_recovery(recovery, notify)
    if rollback is not None:
        raise ApplyFailed(
            f"{failure_detail(rollback)}. Original tracked bytes and clean state verified.",
            restored=True, readiness=readiness,
            recovery=None if readiness is Readiness.READY else recovery,
        ) from rollback
    return ApplyResult(plan, manifest["commit"], readiness)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, arguments in (
        ("handoff", ("repo", "output")), ("snapshot", ("repo", "output")), ("unpack", ("snapshot_path", "work")),
        ("mission", ("snapshot_path", "work", "commit", "output")),
        ("apply", ("repo", "mission_path")), ("patch-candidate", ("repo", "mission_path")),
        ("open-candidate", ("candidate_id",)), ("recover-candidates", ()),
    ):
        command = commands.add_parser(name)
        for argument in arguments:
            command.add_argument(argument)
        if name == "mission":
            command.add_argument("--delete", action="append", default=[], metavar="PATH")
            command.add_argument("--include", action="append", default=[], metavar="PATH")
            command.add_argument("--skip", action="append", default=[], metavar="PATH")
    options = vars(parser.parse_args())
    command = options.pop("command")
    try:
        if command == "unpack":
            meta = unpack(**options)
            print(json.dumps({key: meta[key] for key in ("repo", "branch", "head")},
                             ensure_ascii=False))
        elif command in {"handoff", "snapshot"}:
            with GitRuntime() as runtime:
                operation = capture_handoff if command == "handoff" else snapshot
                meta = operation(**options, runtime=runtime)
            print(json.dumps({key: meta[key] for key in ("repo", "branch", "head")},
                             ensure_ascii=False))
        elif command == "mission":
            with GitRuntime() as runtime:
                changes, skipped = mission(**options, runtime=runtime)
            for change in changes:
                print(change["op"], change["path"])
            for path in skipped:
                print("Skipped new ignored/cache file:", path)
            print(f"Wrote {options['output']} and next-base.zip (prediction only).")
        elif command == "patch-candidate":
            with GitRuntime() as runtime:
                report = candidate_module("patch_candidate").prepare(**options, runtime=runtime)
            print(report.summary())
            if report.review_required:
                return 6
            print("Suggested commit message:", report.commit_message)
        elif command == "open-candidate":
            with GitRuntime() as runtime:
                report, problem = candidate_module("mission_candidate").open_candidate(
                    **options, runtime=runtime, opener=open_folder)
            print(report.summary())
            if problem:
                print(problem)
        elif command == "recover-candidates":
            with GitRuntime() as runtime:
                results = recover_candidates(runtime=runtime)
            print("\n\n".join(text for _, text in results) or "No Candidate is recorded.")
        else:
            base_identity = {}
            with GitRuntime() as runtime:
                result = apply(**options, describe=base_identity.update, runtime=runtime)
            print("APPLIED: " + result.summary())
            print(json.dumps(base_identity, ensure_ascii=False))
            for change in result.changes:
                print("A" if change.old is None else "D" if change.new is None else "M", change.path)
            if result.readiness is not Readiness.READY:
                return 6
            print("Suggested commit message:", result.commit_message)
    except ApplyFailed as error:
        print(error, file=sys.stderr)
        return 5 if error.restored else 4
    except (Rejected, GitRuntimeError, OSError, UnicodeError, subprocess.SubprocessError) as error:
        print(f"REJECTED: {failure_detail(error)}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    # Candidate modules import "bridge"; run that same module, not a second copy.
    from bridge import main as run
    sys.exit(run())
