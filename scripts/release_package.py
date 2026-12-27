"""Build the Windows operational ZIP and checksum from a selected Git commit."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from git_runtime import GitRepositoryContext, GitRuntime, GitRuntimeError
# Every module that the packaged product imports. Name them; never copy "*.py".
RUNTIME_MODULES = (
    "app.py", "bridge.py", "git_runtime.py", "filesystem.py", "journal_store.py",
    "candidate_registry.py", "linux_runtime.py", "windows_runtime.py", "git_metadata.py",
    "source_snapshot.py", "verification.py", "mission_candidate.py", "patch_candidate.py",
    "stage_package.py", "stage_lifecycle.py", "exchange.py", "github_cli.py", "ci_result.py",
)
CONTENTS = ("Launch.cmd", *RUNTIME_MODULES, "pyproject.toml", "uv.lock",
            ".python-version", "README.md", "SPECIALIST.md", "LICENSE", "SOURCE.txt", "QUICK_GUIDE.html")
VERSION_DOCUMENTS = ("CHANGELOG.md", "RELEASE_NOTES.md")


def repository_context(root):
    """Resolve a regular checkout or linked-worktree .git marker without shell Git discovery."""
    root = Path(root).resolve()
    marker = root / ".git"
    try:
        marker_info = marker.lstat()
    except OSError as error:
        raise ValueError("The selected checkout has no accessible .git marker.") from error
    if stat.S_ISDIR(marker_info.st_mode):
        git_dir = marker
    elif stat.S_ISREG(marker_info.st_mode):
        try:
            lines = marker.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as error:
            raise ValueError("The selected worktree .git pointer is unreadable.") from error
        if len(lines) != 1 or not lines[0].startswith("gitdir: "):
            raise ValueError("The selected worktree .git pointer is malformed.")
        value = lines[0][8:]
        if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("The selected worktree .git pointer contains an invalid path.")
        pointer = Path(value)
        git_dir = pointer if pointer.is_absolute() else root / pointer
    else:
        raise ValueError("The selected checkout .git marker must be a directory or regular pointer file.")
    return GitRepositoryContext(git_dir.resolve(), root)


def runtime_git(runtime, context, *args):
    return runtime.execute(
        args,
        cwd=ROOT,
        profile="release-read",
        repository_context=context,
    ).stdout


def checkout_commit(runtime, context):
    return runtime_git(runtime, context, "rev-parse", "--verify", "HEAD").decode("ascii").strip()


def version(contents):
    return tomllib.loads(contents["pyproject.toml"].decode("utf-8"))["project"]["version"]


def check_version(value, contents):
    if not re.fullmatch(r"0[.][0-9]+[.][0-9]+", value):
        raise ValueError("Unexpected release version")
    project = tomllib.loads(contents["pyproject.toml"].decode("utf-8"))["project"]
    if project["version"] != value:
        raise ValueError("Committed pyproject.toml version mismatch")
    bridge_source = contents["bridge.py"].decode("utf-8")
    match = re.search(r'^VERSION = "([^"]+)"$', bridge_source, re.MULTILINE)
    if not match or match[1] != value:
        raise ValueError("bridge.py version mismatch")
    if not contents["README.md"].decode("utf-8").startswith(f"# LLM Bridge v{value}" + chr(10)):
        raise ValueError("README.md version mismatch")
    lock = tomllib.loads(contents["uv.lock"].decode("utf-8"))
    project_packages = [p for p in lock["package"]
                        if p.get("name") == project["name"] and p.get("source") == {"virtual": "."}]
    if len(project_packages) != 1 or project_packages[0].get("version") != value:
        raise ValueError("uv.lock project version mismatch")
    changelog = contents["CHANGELOG.md"].decode("utf-8")
    changelog_match = re.search(r"(?m)^## \[(\d+\.\d+\.\d+)\](?:\s|$)", changelog)
    if not changelog_match or changelog_match[1] != value:
        raise ValueError("CHANGELOG.md version mismatch")
    release_notes = contents["RELEASE_NOTES.md"].decode("utf-8")
    notes_match = re.search(r"(?m)^# LLM Bridge v(\d+\.\d+\.\d+)\s*$", release_notes)
    if not notes_match or notes_match[1] != value:
        raise ValueError("RELEASE_NOTES.md version mismatch")


def release_contents(commit, runtime, context, *, members=CONTENTS):
    raw = runtime_git(runtime, context, "ls-tree", "-z", commit, "--", *members)
    entries = {}
    for entry in raw.split(bytes((0,)))[:-1]:
        fields, path = entry.split(bytes((9,)), 1)
        mode, kind, oid = fields.split()
        if kind == b"blob" and mode in (b"100644", b"100755"):
            entries[path.decode("ascii")] = oid.decode("ascii")
    for path in members:
        if path not in entries:
            raise ValueError(f"Missing regular committed release member: {path}")
    return {path: runtime_git(runtime, context, "cat-file", "blob", entries[path]) for path in members}


def build(tag, commit, output, *, runtime=None):
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("Require exact 40-character commit")
    if runtime is None:
        with GitRuntime() as owned_runtime:
            return build(tag, commit, output, runtime=owned_runtime)

    context = repository_context(ROOT)
    if checkout_commit(runtime, context) != commit:
        raise ValueError("Checkout commit mismatch")
    contents = release_contents(commit, runtime, context)
    version_documents = release_contents(
        commit, runtime, context, members=VERSION_DOCUMENTS
    )
    value = version(contents)
    if tag != f"v{value}":
        raise ValueError("Tag does not match committed version")
    check_version(value, {**contents, **version_documents})
    if contents["SOURCE.txt"] != b"$Format:%H$" + bytes((10,)):
        raise ValueError("Unexpected SOURCE.txt source template")
    contents["SOURCE.txt"] = (commit + chr(10)).encode("ascii")

    output.mkdir(parents=True, exist_ok=True)
    name = f"LLM-Bridge-{tag}-Windows.zip"
    checksum = "SHA256SUMS.txt"
    published = []
    with tempfile.TemporaryDirectory(prefix=".bridge-build-", dir=output) as temp:
        staging = Path(temp)
        # The small runtime fits comfortably without compression. Stored
        # records avoid zlib-dependent bytes between Linux and Windows.
        with zipfile.ZipFile(staging / name, "x") as archive:
            for path, data in contents.items():
                record = zipfile.ZipInfo(f"LLM-Bridge-{tag}/{path}", (2024, 1, 1, 0, 0, 0))
                record.create_system = 3
                record.external_attr = 0o100644 << 16
                archive.writestr(record, data)
        with (staging / name).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        (staging / checksum).write_bytes((f"{digest}  {name}" + chr(10)).encode("ascii"))
        try:
            # Expose only completed files, publishing the ZIP last. Each link
            # refuses existing outputs even if another build races this one.
            for filename in (checksum, name):
                target = output / filename
                os.link(staging / filename, target)
                published.append(target)
        except BaseException:
            for target in reversed(published):
                target.unlink()
            raise
    print(f"{name} SHA256={digest}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check-version", "build"])
    parser.add_argument("value")
    parser.add_argument("commit", nargs="?")
    parser.add_argument("output", nargs="?")
    args = parser.parse_args()
    if args.command == "check-version":
        with GitRuntime() as runtime:
            context = repository_context(ROOT)
            commit = checkout_commit(runtime, context)
            contents = release_contents(
                commit, runtime, context, members=(*CONTENTS, *VERSION_DOCUMENTS)
            )
            check_version(args.value, contents)
    else:
        if not args.commit or not args.output:
            parser.error("build needs commit and output")
        build(args.value, args.commit, Path(args.output))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, GitRuntimeError) as error:
        print(f"Release packaging failed: {error}", file=sys.stderr)
        sys.exit(1)
