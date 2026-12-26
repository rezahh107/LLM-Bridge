"""Shared real-Git fixtures for the Candidate suites. Test-only; never packaged."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import bridge
from git_runtime import GitRuntime
from journal_store import CandidateStorage

GIT = bridge.git_executable()
_ENV = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
_ENV.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
            GIT_AUTHOR_NAME="Owner", GIT_AUTHOR_EMAIL="owner@example.invalid",
            GIT_COMMITTER_NAME="Owner", GIT_COMMITTER_EMAIL="owner@example.invalid")


# Git starts maintenance after a commit and may finish it later. Its lock would then appear in, or
# vanish from, a comparison of complete directories.
QUIET = ("-c", "maintenance.auto=false", "-c", "gc.auto=0")


class Crash(BaseException):
    """A simulated process death; production code must not handle it."""


def git(repo, *args, check=True, input=None):
    """The independent oracle: plain Git without any Bridge code."""
    result = subprocess.run([GIT, "-C", str(repo), "-c", "core.autocrlf=false", *QUIET, *args],
                            env=_ENV, capture_output=True, input=input)
    if check and result.returncode:
        raise AssertionError((args, result.stderr))
    return result.stdout.decode("utf-8", "surrogateescape")


def tree(root):
    """Exact bytes of every file under a directory, without following links."""
    found = {}
    for folder, directories, names in os.walk(root):
        for name in names + [d for d in directories if os.path.islink(os.path.join(folder, d))]:
            path = Path(folder) / name
            relative = path.relative_to(root).as_posix()
            found[relative] = os.readlink(path) if path.is_symlink() else path.read_bytes()
    return found


def remove_tree(path):
    """Delete a fixture directory, including read-only Git objects on Windows."""
    def retry(function, name, _error):
        os.chmod(name, stat.S_IWRITE)
        function(name)
    import shutil
    shutil.rmtree(path, onexc=retry)


def link_directory(link: Path, destination: Path) -> None:
    """A symlink, or the unprivileged NTFS junction on Windows."""
    if os.name == "nt":
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(destination)],
                       check=True, stdout=subprocess.DEVNULL)
    else:
        os.symlink(destination, link, target_is_directory=True)


class CandidateCase(unittest.TestCase):
    """A clean Owner repository on main, and one matching Protocol 3 mission."""

    BASE = {
        ".gitattributes": b"* text=auto\n", "a.txt": b"alpha\n", "keep.txt": b"keep\n",
        "folder/data.bin": bytes(range(256)), "folder/gone.txt": b"remove me\n",
    }
    # Written by hand, independent of any Bridge output.
    OUTPUT = {
        ".gitattributes": b"* text=auto\n", "a.txt": b"alpha changed\n", "keep.txt": b"keep\n",
        "folder/data.bin": bytes(range(256)), "new/added.txt": b"added\n",
    }
    ORIGIN = "https://example.invalid/owner/repo.git"
    MESSAGE = "Change alpha"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "repo"
        self.storage = CandidateStorage(self.root / "state")
        self.runtime = GitRuntime()
        self.addCleanup(self.runtime.close)
        self.initialize()

    def initialize(self, *, branch="main", object_format="sha1", base=None):
        self.repo.mkdir()
        git(self.root, "init", "-q", f"--object-format={object_format}", "-b", branch, str(self.repo))
        for path, data in (base or self.BASE).items():
            full = self.repo / path
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(data)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        if self.ORIGIN:
            git(self.repo, "remote", "add", "origin", self.ORIGIN)
        self.head = git(self.repo, "rev-parse", "HEAD").strip()

    def reinitialize(self, **options):
        remove_tree(self.repo)
        self.initialize(**options)

    def make_mission(self, name="mission", output=None):
        output = output or self.OUTPUT
        folder = self.root / name
        folder.mkdir()
        bridge.snapshot(self.repo, folder / "snapshot.zip", runtime=self.runtime)
        work = folder / "work"
        bridge.unpack(folder / "snapshot.zip", work)
        base = tree(work)
        for path in base.keys() - output.keys():
            (work / path).unlink()
        for path, data in output.items():
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            (work / path).write_bytes(data)
        out = folder / "out"
        out.mkdir()
        bridge.mission(folder / "snapshot.zip", work, self.MESSAGE, out / "mission.zip",
                       delete=sorted(base.keys() - output.keys()), runtime=self.runtime)
        return out / "mission.zip"

    def owner_state(self):
        """Everything of the Owner's that must survive byte for byte."""
        worktree = {p: d for p, d in tree(self.repo).items() if not p.startswith(".git/")}
        return (worktree, (self.repo / ".git/HEAD").read_bytes(), (self.repo / ".git/index").read_bytes(),
                (self.repo / ".git/config").read_bytes(),
                git(self.repo, "for-each-ref", "refs/heads", "refs/remotes", "refs/tags"),
                git(self.repo, "stash", "list"))

    def crash_at(self, stage):
        def checkpoint(current):
            if current == stage:
                raise Crash(stage)
        return checkpoint

    def swap_after_first_read(self, mission):
        """Another matching mission takes the place of ``mission`` as soon as it was read once.

        Every way to read the original path counts, so a second read cannot go unnoticed.
        """
        message, self.MESSAGE = self.MESSAGE, "Swapped message"
        other = self.make_mission("swapped", {**self.OUTPUT, "a.txt": b"swapped\n"})
        self.MESSAGE = message
        original, swapped, reads = mission.read_bytes(), other.read_bytes(), []
        real = bridge.package

        def package(source, metadata):
            result = real(source, metadata)
            if not isinstance(source, bytes) and Path(source) == mission or source == original:
                reads.append(1)
                mission.write_bytes(swapped)
            return result
        self.addCleanup(lambda: self.assertTrue(reads))
        return original, patch.object(bridge, "package", package)
