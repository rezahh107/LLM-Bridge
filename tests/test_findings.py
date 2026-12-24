"""Adversarial evidence for FND-10 to FND-14 with real files, processes and Git."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import textwrap
import time
import unittest
from unittest.mock import patch

import bridge
from candidate_fixtures import CandidateCase, GIT, _ENV, git, tree
from candidate_registry import CandidateState
from mission_candidate import prepare as prepare_mission
from patch_candidate import PatchState, prepare as prepare_patch


def link_directory(link: Path, destination: Path) -> None:
    """A symlink, or the unprivileged NTFS junction on Windows."""
    if os.name == "nt":
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(destination)],
                       check=True, stdout=subprocess.DEVNULL)
    else:
        os.symlink(destination, link, target_is_directory=True)


class ParentSwap(CandidateCase):
    """FND-12: a swapped parent after the last check never redirects a mutation."""

    NAMES = {"delete": "folder/gone.txt", "modify": "folder/data.bin", "add": "folder/new.txt"}

    def swapped(self, name, number):
        """Swap folder/ for a link after the numbered confirmation of one path."""
        real, seen = bridge.confirm_target, []
        self.outcome = None

        def confirm(repo, path, *args):
            result = real(repo, path, *args)
            if path == name:
                seen.append(path)
                if len(seen) == number:
                    try:
                        (Path(repo) / "folder").rename(self.root / "moved")
                    except PermissionError:
                        self.outcome = "refused"  # Windows: Bridge holds the directory.
                    else:
                        link_directory(Path(repo) / "folder", self.outside)
                        self.outcome = "swapped"
            return result
        return patch.object(bridge, "confirm_target", confirm)

    def attack(self, kind, *, number=2, fail_later=False):
        name = self.NAMES[kind]
        output = dict(self.BASE)
        if kind == "delete":
            del output[name]
        else:
            output[name] = b"\x00changed"
        mission = self.make_mission(f"mission-{kind}-{fail_later}", output)
        self.outside = self.root / "outside"
        self.outside.mkdir()
        # Identical names and bytes, so only the location can protect these files.
        for path, data in {**self.BASE, **output}.items():
            if path.startswith("folder/"):
                (self.outside / path.split("/", 1)[1]).write_bytes(data)
        before = tree(self.outside)
        commit_effect = bridge.verify_commit_effect
        if fail_later:
            commit_effect = unittest.mock.Mock(side_effect=OSError("test: force the rollback"))
        with self.swapped(name, number), patch.object(bridge, "verify_commit_effect", commit_effect):
            try:
                bridge.apply(self.repo, mission, runtime=self.runtime, storage=self.storage)
                succeeded = True
            except bridge.Rejected:
                succeeded = False
            except bridge.ApplyFailed as error:
                succeeded = False
                if self.outcome == "swapped":
                    self.assertFalse(error.restored)
        self.assertIsNotNone(self.outcome, "The swap point was never reached.")
        self.assertEqual(tree(self.outside), before, "A mutation escaped the repository.")
        if self.outcome == "swapped":
            self.assertFalse(succeeded)

    def test_no_mutation_escapes_in_direct_apply(self):
        for kind in self.NAMES:
            with self.subTest(kind):
                self.reinitialize(branch="work")
                self.attack(kind)
                self.reset_paths()

    def test_removal_during_rollback_does_not_escape(self):
        self.reinitialize(branch="work")
        # Confirmations of an addition: plan, before publishing, then the rollback.
        self.attack("add", number=3, fail_later=True)

    def reset_paths(self):
        from candidate_fixtures import remove_tree
        folder = self.repo / "folder"
        if self.outcome == "swapped":
            os.rmdir(folder) if os.name == "nt" else os.unlink(folder)
            remove_tree(self.root / "moved")
        remove_tree(self.outside)


# Both helpers log each finished step before the next one starts.
WRITER = """
import os, sys
from pathlib import Path
repo, log, stop = map(Path, sys.argv[1:])
number = 0
with log.open("a", encoding="ascii") as record:
    while not stop.exists():
        number += 1
        for name in ("a.txt", "personal.txt"):
            data = f"{name} edit {number}\\n"
            try:
                staged = repo.parent / "writer.tmp"
                staged.write_text(data, encoding="ascii", newline="")
                os.replace(staged, repo / name)
            except PermissionError:
                continue  # Windows: another reader has the file open right now.
            record.write(f"{name}:{number}\\n")
            record.flush()
"""
GIT_ACTOR = """
import subprocess, sys
from pathlib import Path
git, repo, log, stop = sys.argv[1:]
number = 0
with open(log, "a", encoding="ascii") as record:
    while not Path(stop).exists():
        number += 1
        for args in (["commit", "-q", "--allow-empty", "-m", f"external {number}"],
                     ["branch", f"external-{number}"]):
            if subprocess.run([git, "-C", repo, *args], capture_output=True).returncode == 0:
                name = "HEAD" if args[0] == "commit" else f"refs/heads/external-{number}"
                oid = subprocess.run([git, "-C", repo, "rev-parse", name], capture_output=True,
                                     text=True, check=True).stdout.strip()
                record.write(f"{name} {oid}\\n")
                record.flush()
"""


class ConcurrentActors(CandidateCase):
    """FND-11 and FND-14: real other processes work in the Owner's repository."""

    def actor(self, script, *args):
        log, stop = self.root / "actor.log", self.root / "actor.stop"
        for path in (log, stop):
            path.unlink(missing_ok=True)
        log.touch()
        processes = []

        def start():
            process = subprocess.Popen(
                [sys.executable, "-c", textwrap.dedent(script), *args, str(log), str(stop)],
                env={**os.environ, **_ENV}, stdin=subprocess.DEVNULL)
            processes.append(process)
            self.addCleanup(process.wait, 30)
            self.addCleanup(stop.touch)
            deadline = time.monotonic() + 30
            while not log.stat().st_size:
                self.assertLess(time.monotonic(), deadline, "The concurrent process did not start.")
                time.sleep(0.01)

        def finish():
            stop.touch()
            self.assertEqual([process.wait(30) for process in processes], [0])
            return log.read_text(encoding="ascii").split("\n")[:-1]
        return start, finish

    LIFECYCLES = {
        "mission": (prepare_mission, ("creating", "registering", "worktree-added", "applying"),
                    {CandidateState.READY_FOR_OWNER_REVIEW}),
        "patch": (prepare_patch, ("qualified", "pinned", "bundled", "TRANSFORMING"), {PatchState.OWNER_OWNED}),
    }

    def rounds(self):
        for kind, (prepare, stages, finished) in self.LIFECYCLES.items():
            for stage in stages:
                with self.subTest(kind=kind, stage=stage):
                    if (self.root / "state").exists():
                        from candidate_fixtures import remove_tree
                        remove_tree(self.root / "state")
                    self.reinitialize()
                    yield kind, prepare, stage, finished

    def run_against(self, script, args, prepare, stage, finished, name):
        mission = self.make_mission(name)
        start, finish = self.actor(script, *args)
        released = []  # The other process starts at the chosen boundary; then both run freely.

        def checkpoint(current):
            if current == stage and not released:
                released.append(current)
                start()
        options = {"launch": False} if prepare is prepare_patch else {}
        report = None
        try:
            report = prepare(self.repo, mission, runtime=self.runtime, storage=self.storage,
                             candidate_id=name, checkpoint=checkpoint, **options)
        except (bridge.Rejected, OSError):
            pass  # Stopping is allowed. Losing or hiding work is not.
        self.assertTrue(released, f"The boundary {stage} was never reached.")
        steps = finish()
        if report is not None and report.state in finished and not report.review_required:
            self.assertEqual({p: d for p, d in tree(report.path).items() if p.split("/")[0] != ".git"},
                             self.OUTPUT)
        self.assertTrue(steps, "The concurrent process did nothing.")
        return report, steps

    def test_concurrent_file_writer_never_loses_an_edit(self):
        for number, (kind, prepare, stage, finished) in enumerate(self.rounds()):
            _, steps = self.run_against(WRITER, (str(self.repo),), prepare, stage, finished, f"w{number}")
            last = dict(step.split(":") for step in steps)
            for name, count in last.items():
                self.assertEqual((self.repo / name).read_text(encoding="ascii"), f"{name} edit {count}\n")
            for name in ("keep.txt", "folder/data.bin", "folder/gone.txt"):
                self.assertEqual((self.repo / name).read_bytes(), self.BASE[name])

    def test_concurrent_git_never_loses_a_commit_or_branch(self):
        for number, (kind, prepare, stage, finished) in enumerate(self.rounds()):
            _, steps = self.run_against(GIT_ACTOR, (GIT, str(self.repo)), prepare, stage, finished, f"g{number}")
            commits = [oid for name, oid in (step.split() for step in steps) if name == "HEAD"]
            history = git(self.repo, "rev-list", "main").split()
            self.assertEqual(history[0], commits[-1])
            self.assertEqual(set(commits) - set(history), set())
            for step in steps:
                name, oid = step.split()
                if name != "HEAD":
                    self.assertEqual(git(self.repo, "rev-parse", name).strip(), oid)
            self.assertEqual(git(self.repo, "symbolic-ref", "HEAD").strip(), "refs/heads/main")
            git(self.repo, "fsck", "--strict", "--no-dangling")


if __name__ == "__main__":
    unittest.main()
