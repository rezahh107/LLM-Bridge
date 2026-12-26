"""Recovery works on the one recorded repository, although another one takes its path.

A is the repository that Bridge captured. B is an exact copy of it, so every
reference, object and lock file of A also exists in B. Only the directory
identity differs. On Linux the replacement succeeds and Bridge must keep to A.
On Windows the held directories must refuse it; ``swap`` observes which of the
two really happened, and the tests never skip.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import unittest
from unittest.mock import patch

import bridge
import mission_candidate
import source_snapshot
from candidate_fixtures import Crash, git, tree
from candidate_registry import CandidateState
from filesystem import SafeDirectory
from git_runtime import PIN_PREFIX, GitRuntime, GitRuntimeError, PinnedGitDirectory, RepositoryEnvironment
from journal_store import stable_identity
from source_snapshot import PinStatus
from test_coordination import CoordinationCase

WINDOWS = os.name == "nt"
# Where the replacement happens during one settlement, in the order of the steps.
WINDOWS_OF_ATTACK = ("before the lock", "after the lock", "after the inspection",
                     "before Git", "Git process created")


class IdentityCase(CoordinationCase):
    ID = "orphan"

    def setUp(self):
        super().setUp()
        self.git_dir, self.aside, self.other = self.repo / ".git", self.root / "A.git", self.root / "B.git"
        self.pin = PIN_PREFIX + self.ID
        # Unrelated references of every kind, loose and packed.
        for ref in ("refs/tags/v1", "refs/heads/topic", "refs/bridge/pins/unrelated", "refs/remotes/origin/x"):
            git(self.repo, "update-ref", ref, self.head)
        git(self.repo, "pack-refs", "--all")
        git(self.repo, "update-ref", "refs/heads/loose", self.head)

    # ---------------------------------------------------------------- evidence

    @staticmethod
    def identity(directory):
        with SafeDirectory.open(directory) as opened:
            return stable_identity(opened.identity)

    @staticmethod
    def references(git_dir):
        raw = git(git_dir.parent, f"--git-dir={git_dir}", "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split(" ") for line in raw.splitlines())

    def evidence(self, git_dir):
        """Every byte that names a reference, and the lock file that Bridge uses."""
        files = {name: data for name, data in tree(git_dir).items()
                 if name.startswith(("refs/", "logs/", "worktrees/")) or name.endswith(".lock")
                 or name in ("packed-refs", "HEAD", "config")}
        return self.identity(git_dir), self.references(git_dir), files

    def records(self):
        folder = self.root / "state/snapshots" / self.ID
        return [json.loads(path.read_bytes()) for path in sorted(folder.glob("record-*.json"))]

    def settlements(self):
        return [r["kind"] for r in self.records() if r["kind"] in {"PIN_DELETED", "PIN_ABSENT", "PIN_CONFLICT"}]

    def status(self):
        return source_snapshot.pin_status(self.storage, self.ID)[0]

    def recover(self):
        return bridge.recover_candidates(runtime=self.runtime, storage=self.storage)

    # ------------------------------------------------------------------ actors

    def orphan(self, name=None):
        """A capture that ended after its pin was created."""
        with self.assertRaises(Crash):
            source_snapshot.create_snapshot(self.repo, self.storage, self.runtime,
                                            snapshot_id=name or self.ID, checkpoint=self.crash_at("pinned"))

    def copy(self, *, pin=True):
        shutil.copytree(self.git_dir, self.other)
        if not pin:
            git(self.root, f"--git-dir={self.other}", "update-ref", "-d", self.pin)
        self.a, self.b = self.evidence(self.git_dir), self.evidence(self.other)
        self.assertNotEqual(self.a[0], self.b[0])
        self.assertEqual(self.pin in self.b[1], pin)

    def swap(self):
        """Put B at the path of A. False: the system refused, because A is held."""
        try:
            self.git_dir.rename(self.aside)
        except PermissionError:
            self.assertTrue(WINDOWS, "Only Windows can refuse this replacement.")
            return False
        self.other.rename(self.git_dir)
        return True

    def restore(self):
        self.git_dir.rename(self.other)
        self.aside.rename(self.git_dir)

    def places(self, swapped):
        """Where A and B are now, proven by their identities and not by their names."""
        a, b = (self.aside, self.git_dir) if swapped else (self.git_dir, self.other)
        self.assertEqual((self.identity(a), self.identity(b)), (self.a[0], self.b[0]))
        return a, b

    @contextmanager
    def attack(self, window, action):
        """Run ``action`` once, at exactly one step of the settlement."""
        done = []

        def reached(current):
            if current == window and not done:
                done.append(None)
                done[0] = action()
        lock, target = bridge.common_lock, source_snapshot.pin_target
        execute, observe = GitRuntime.execute, bridge.MutationLock.observe

        @contextmanager
        def locking(*args, **options):
            reached("before the lock")
            with lock(*args, **options) as held:
                reached("after the lock")
                yield held

        def inspecting(*args, **options):
            found = target(*args, **options)
            reached("after the inspection")
            return found

        def executing(runtime, args, **options):
            if args[0] in {"update-ref", "worktree"}:
                reached("before Git")
            return execute(runtime, args, **options)

        def observing(held, name, fields):
            observe(held, name, fields)
            if name == "ROOT_RESUME_INTENT":
                reached("Git process created")
        with patch.object(bridge, "common_lock", locking), \
                patch.object(source_snapshot, "pin_target", inspecting), \
                patch.object(GitRuntime, "execute", executing), \
                patch.object(bridge.MutationLock, "observe", observing):
            yield done
        self.assertTrue(done, f"The step {window!r} was not reached.")

    def assert_only_the_pin_is_gone(self, directory):
        identity, references, _ = self.evidence(directory)
        self.assertEqual(identity, self.a[0])
        self.assertEqual(references, {k: v for k, v in self.a[1].items() if k != self.pin})


class PinSettlement(IdentityCase):
    def test_control_recovery_without_a_replacement(self):
        self.orphan()
        self.copy()
        report = self.recover()
        self.assertEqual((report.complete, report.entries), (True, []))
        self.assertEqual((self.status(), self.settlements()), (PinStatus.SETTLED, ["PIN_DELETED"]))
        self.assert_only_the_pin_is_gone(self.git_dir)
        self.assertEqual(self.evidence(self.other), self.b)
        records = self.records()
        self.assertTrue(self.recover().complete)
        self.assertEqual(self.records(), records)

    def test_a_replacement_at_any_step_never_receives_the_operation(self):
        for window in WINDOWS_OF_ATTACK:
            for pin in (False, True):
                with self.subTest(window, same_pin_in_b=pin):
                    self.doCleanups()
                    self.setUp()
                    self.orphan()
                    self.copy(pin=pin)
                    with self.attack(window, self.swap) as swapped:
                        report = self.recover()
                    self.assertEqual(swapped, [not WINDOWS])
                    a, b = self.places(swapped[0])
                    self.assertEqual(self.evidence(b), self.b)
                    # A was held, so its real recovery is what the journal records.
                    self.assert_only_the_pin_is_gone(a)
                    self.assertEqual((self.status(), self.settlements()), (PinStatus.SETTLED, ["PIN_DELETED"]))
                    self.assertEqual((report.complete, report.entries), (True, []))
                    records = self.records()
                    self.assertTrue(self.recover().complete)
                    self.assertEqual((self.records(), self.evidence(b)), (records, self.b))

    def test_a_replacement_before_recovery_is_left_alone_and_the_original_can_still_be_recovered(self):
        for pin in (False, True):
            with self.subTest(same_pin_in_b=pin):
                self.doCleanups()
                self.setUp()
                self.orphan()
                self.copy(pin=pin)
                self.assertTrue(self.swap())
                records = self.records()
                for _ in range(2):
                    report = self.recover()
                    self.assertFalse(report.complete)
                    self.assertIn("could not be removed safely", report.summary())
                a, b = self.places(True)
                self.assertEqual((self.evidence(a), self.evidence(b)), (self.a, self.b))
                self.assertEqual((self.records(), self.status()), (records, PinStatus.UNSETTLED))
                self.restore()
                self.assertTrue(self.recover().complete)
                self.assert_only_the_pin_is_gone(self.git_dir)
                self.assertEqual(self.evidence(self.other), self.b)

    def test_a_changed_pin_and_unrelated_references_stay_during_a_replacement(self):
        self.orphan()
        moved = git(self.repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "moved").strip()
        self.copy()  # B still has the recorded commit; A does not.
        git(self.repo, "update-ref", self.pin, moved)
        git(self.repo, "pack-refs", "--all")
        self.a = self.evidence(self.git_dir)
        with self.attack("after the lock", self.swap) as swapped:
            report = self.recover()
        a, b = self.places(swapped[0])
        self.assertEqual((self.evidence(a), self.evidence(b)), (self.a, self.b))
        self.assertEqual((self.status(), self.settlements()), (PinStatus.CONFLICT, ["PIN_CONFLICT"]))
        self.assertEqual(self.records()[-1]["data"], {"expected": self.head, "actual": moved})
        self.assertIn("changed by another program", report.summary())

    def test_a_packed_pin_is_removed_without_any_other_change(self):
        self.orphan()
        git(self.repo, "pack-refs", "--all")
        self.copy()
        with self.attack("Git process created", self.swap) as swapped:
            self.assertTrue(self.recover().complete)
        a, b = self.places(swapped[0])
        self.assert_only_the_pin_is_gone(a)
        self.assertEqual(self.evidence(b), self.b)

    def test_death_during_recovery_can_be_retried_with_and_without_the_original(self):
        # The process ends before Git starts, while Git exists, and after the deletion but before its record.
        for name, code in (("before Git", "bridge.MutationLock.observe = lambda *a: os._exit(9)"),
                           ("Git started", """
real = bridge.MutationLock.observe
bridge.MutationLock.observe = lambda s, n, f: os._exit(9) if n == "ROOT_RESUMED" else real(s, n, f)"""),
                           ("deleted", """
real, seen = source_snapshot.pin_target, []
def target(*a):
    seen.append(real(*a))
    return os._exit(9) if len(seen) == 3 else seen[-1]
source_snapshot.pin_target = target""")):
            with self.subTest(name):
                self.doCleanups()
                self.setUp()
                self.orphan()
                self.copy()
                self.run_child("import bridge, source_snapshot\nfrom pathlib import Path\n"
                               "from git_runtime import GitRuntime\nfrom journal_store import CandidateStorage\n"
                               f"{code}\nbridge.recover_candidates(runtime=GitRuntime(), "
                               f"storage=CandidateStorage(Path({str(self.storage.root)!r})))", returncode=9)
                self.assertEqual((self.status(), self.settlements()), (PinStatus.UNSETTLED, []))
                self.assertEqual(self.identity(self.git_dir), self.a[0])
                deadline = time.monotonic() + 30
                while not self.swap():  # Windows: a process that is ending may still hold A.
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.1)
                between = self.evidence(self.aside)
                present = self.pin in between[1]
                if name != "Git started":  # There, Git may or may not have finished.
                    self.assertEqual(present, name != "deleted")
                self.assertFalse(self.recover().complete)
                self.assertEqual((self.evidence(self.aside), self.evidence(self.git_dir)), (between, self.b))
                self.assertEqual((self.status(), self.settlements()), (PinStatus.UNSETTLED, []))
                self.restore()
                stale = self.git_dir / (self.pin + ".lock")
                if stale.exists():  # Git ended while it held its own lock file.
                    self.assertFalse(self.recover().complete)
                    self.assertEqual(self.settlements(), [])
                    stale.unlink()
                report = self.recover()
                self.assertTrue(report.complete, report.summary())
                self.assertEqual(self.settlements(), ["PIN_DELETED" if present else "PIN_ABSENT"])
                self.assert_only_the_pin_is_gone(self.git_dir)
                self.assertEqual(self.evidence(self.other), self.b)

    def test_a_process_that_keeps_replacing_the_repository_never_redirects_recovery(self):
        """A real race, also while Git itself runs. Any interleaving must keep the guarantees."""
        names = [f"race-{number}" for number in range(8)]
        for name in names:
            self.orphan(name)
        self.pin = PIN_PREFIX + names[0]
        self.copy()
        actor = subprocess.Popen(self.script(f"""
            import random, time
            from pathlib import Path
            path, aside, other = map(Path, {[str(p) for p in (self.git_dir, self.aside, self.other)]!r})
            def move(source, target):
                try:
                    source.rename(target)
                    return True
                except OSError:
                    return False
            def until(source, target):
                while not move(source, target):
                    pass
            count = refused = 0
            print("ready", flush=True)
            while not (path.parent.parent / "stop").exists():
                if not move(path, aside):
                    refused += 1
                    continue
                until(other, path)
                time.sleep(random.random() * 0.03)  # Long enough for some, but not all, steps.
                until(path, other)
                until(aside, path)
                time.sleep(random.random() * 0.03)
                count += 1
            print(json.dumps([count, refused]), flush=True)
        """), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        self.addCleanup(actor.stdout.close)
        self.addCleanup(actor.wait, 30)
        self.addCleanup((self.root / "stop").touch)
        self.assertEqual(actor.stdout.readline().strip(), "ready")
        statuses, deadline = {}, time.monotonic() + 60
        while time.monotonic() < deadline and set(statuses.values()) != {PinStatus.SETTLED}:
            self.recover()
            statuses = {name: source_snapshot.pin_status(self.storage, name)[0] for name in names}
        (self.root / "stop").touch()
        replaced, refused = json.loads(actor.stdout.readline())
        print(f"REPOSITORY_REPLACEMENT_RACE replaced={replaced} refused={refused} "
              f"settled={sum(s is PinStatus.SETTLED for s in statuses.values())}/{len(names)}", flush=True)
        self.assertGreater(replaced + refused, 0)
        self.assertEqual(self.evidence(self.other), self.b)
        _, references, _ = self.evidence(self.git_dir)
        for name, status in statuses.items():
            self.ID = name
            self.assertNotEqual(status, PinStatus.CONFLICT)
            if status is PinStatus.SETTLED:
                self.assertEqual(self.settlements(), ["PIN_DELETED"])
                self.assertNotIn(PIN_PREFIX + name, references)
        self.assertTrue(self.recover().complete)
        self.assertEqual(self.references(self.git_dir),
                         {k: v for k, v in self.a[1].items() if not k.startswith(PIN_PREFIX + "race-")})
        self.assertEqual(self.evidence(self.other), self.b)


class AmbiguousAbsence(IdentityCase):
    """An answer that is not about the recorded pin must never count as its absence."""

    def test_git_never_searches_an_enclosing_repository(self):
        git(self.root, "init", "-q", str(self.root))
        self.orphan()
        (self.git_dir / "HEAD").rename(self.root / "HEAD")
        self.assertFalse(self.recover().complete)
        self.assertEqual((self.status(), self.settlements()), (PinStatus.UNSETTLED, []))
        self.assertTrue((self.git_dir / self.pin).exists())
        (self.root / "HEAD").rename(self.git_dir / "HEAD")
        self.assertTrue(self.recover().complete)
        self.assertNotIn(self.pin, self.references(self.git_dir))

    def test_a_pin_that_git_cannot_read_is_not_absent(self):
        self.orphan()
        path = self.git_dir / self.pin
        original = path.read_bytes()
        for data in (b"", b"damaged\n", b"ref: refs/heads/none\n"):
            with self.subTest(data):
                path.write_bytes(data)
                self.assertFalse(self.recover().complete)
                self.assertEqual((path.read_bytes(), self.settlements()), (data, []))
        path.write_bytes(original)
        self.assertTrue(self.recover().complete)
        self.assertEqual(self.settlements(), ["PIN_DELETED"])

    def test_a_pin_that_became_a_symbolic_reference_belongs_to_another_program(self):
        self.orphan()
        (self.git_dir / self.pin).write_bytes(b"ref: refs/heads/main\n")
        self.recover()
        self.assertEqual((self.status(), self.settlements()), (PinStatus.CONFLICT, ["PIN_CONFLICT"]))
        self.assertEqual((self.git_dir / self.pin).read_bytes(), b"ref: refs/heads/main\n")

    def test_a_directory_that_refers_to_another_repository_is_not_used(self):
        self.orphan()
        self.copy()
        (self.git_dir / "commondir").write_text(str(self.other))
        self.assertFalse(self.recover().complete)
        self.assertEqual(self.evidence(self.other), self.b)
        self.assertEqual(self.settlements(), [])


class Capture(IdentityCase):
    def test_a_replacement_during_capture_releases_the_pin_of_the_original_only(self):
        for pin in (False, True):
            with self.subTest(same_pin_in_b=pin):
                self.doCleanups()
                self.setUp()
                swapped, original = [], source_snapshot.qualify_source

                def pinned(stage):
                    if stage == "pinned":
                        self.copy(pin=pin)

                def qualify(*args, **options):
                    if hasattr(self, "a") and not swapped:  # The second check, after the pin was made.
                        swapped.append(self.swap())
                        if not swapped[0]:
                            raise bridge.Rejected("changed during capture")  # The same path without a swap.
                    return original(*args, **options)
                self.__dict__.pop("a", None)
                with patch.object(source_snapshot, "qualify_source", qualify), \
                        self.assertRaisesRegex(bridge.Rejected, "changed during capture"):
                    source_snapshot.create_snapshot(self.repo, self.storage, self.runtime,
                                                    snapshot_id=self.ID, checkpoint=pinned)
                self.assertEqual(swapped, [not WINDOWS])
                a, b = self.places(swapped[0])
                self.assert_only_the_pin_is_gone(a)
                self.assertEqual(self.evidence(b), self.b)
                self.assertEqual(self.settlements(), ["PIN_DELETED"])

    def test_a_replacement_at_the_bundle_step_still_captures_the_original(self):
        execute, swapped = GitRuntime.execute, []

        def pinned(stage):
            if stage == "pinned":
                self.copy(pin=False)

        def executing(runtime, args, **options):
            if args[:2] == ("bundle", "create"):
                swapped.append(self.swap())
            return execute(runtime, args, **options)
        with patch.object(GitRuntime, "execute", executing):
            snapshot = source_snapshot.create_snapshot(self.repo, self.storage, self.runtime,
                                                       snapshot_id=self.ID, checkpoint=pinned)
        self.assertEqual(swapped, [not WINDOWS])
        a, b = self.places(swapped[0])
        self.assert_only_the_pin_is_gone(a)
        self.assertEqual((self.evidence(b), self.settlements()), (self.b, ["PIN_DELETED"]))
        self.assertEqual(snapshot.source_commit, self.head)
        source_snapshot.revalidate_bundle(snapshot)

    def test_the_lock_of_another_repository_is_not_accepted(self):
        for used in (False, True):
            with self.subTest(b_has_its_own_lock_file=used):
                self.doCleanups()
                self.setUp()
                if used:
                    with bridge.mutation_lock(self.repo):
                        pass
                self.copy(pin=False)
                with bridge.mutation_lock(self.repo) as lock:
                    if not self.swap():
                        continue  # Observed on Windows: the open lock file alone keeps A in its place.
                    with self.assertRaisesRegex(bridge.Rejected, "replaced after Bridge locked it"):
                        source_snapshot.create_snapshot(self.repo, self.storage, self.runtime,
                                                        snapshot_id=self.ID, lock=lock)
                    self.assertEqual(self.evidence(self.git_dir), self.b)
                self.assertFalse((self.root / "state/snapshots").exists())


class HeldDirectory(IdentityCase):
    def hold(self):
        return source_snapshot.hold_repository(self.git_dir, self.identity(self.git_dir))

    def test_the_held_directory_cannot_be_exchanged(self):
        """Every directory on the way counts, not only the last one."""
        folder = self.root / "folder"
        folder.mkdir()
        self.repo.rename(folder / "repo")
        self.repo = folder / "repo"
        self.git_dir = self.repo / ".git"
        identity = self.identity(self.git_dir)
        for moved in (self.git_dir, self.repo, folder):
            with self.subTest(moved.name), self.hold() as held:
                target = moved.with_name("elsewhere")
                if WINDOWS:
                    with self.assertRaises(PermissionError):
                        moved.rename(target)
                else:
                    moved.rename(target)
                    self.git_dir.mkdir(parents=True)  # An empty directory takes the path.
                with held.directory.open_directory("refs"):
                    pass
                self.assertEqual(stable_identity(held.directory.assert_identity()), identity)
                raw = bridge.git(held.git, "for-each-ref", "--format=%(refname)", runtime=self.runtime)
                self.assertIn("refs/heads/main", raw.decode())
                if not WINDOWS:
                    shutil.rmtree(moved)
                    target.rename(moved)
            self.assertEqual(self.identity(self.git_dir), identity)
        self.repo.rename(self.root / "free")  # Nothing stays held.

    def test_a_pinned_directory_accepts_only_its_own_operations(self):
        with self.hold() as held:
            for args, options in (
                    (("rev-parse", "HEAD"), {}), (("status",), {}), (("config", "--list"), {}),
                    (("for-each-ref",), {"repository_environment": RepositoryEnvironment(self.root / "index")}),
                    (("fsck",), {"profile": "verify-read"}),
                    (("read-tree", "HEAD"), {"profile": "worktree-registration"}),
                    (("update-ref", "--no-deref", "-d", "refs/heads/main", self.head), {"profile": "source-pin"})):
                with self.subTest(args), self.assertRaises(GitRuntimeError):
                    self.runtime.execute(args, cwd=held.git, **options)
            self.assertIsInstance(held.git, PinnedGitDirectory)
            self.assertEqual(str(held.git), str(self.git_dir))
        self.assertEqual(self.references(self.git_dir)["refs/heads/main"], self.head)


class MissionRegistration(IdentityCase):
    ID = "m1"

    def die_before_registration(self):
        mission = self.make_mission()
        with self.assertRaises(Crash):
            mission_candidate.prepare(self.repo, mission, runtime=self.runtime, storage=self.storage,
                                      candidate_id=self.ID, checkpoint=self.crash_at("registering"))
        self.copy(pin=False) if self.pin in self.references(self.git_dir) else self.copy_plain()

    def copy_plain(self):
        shutil.copytree(self.git_dir, self.other)
        self.a, self.b = self.evidence(self.git_dir), self.evidence(self.other)

    def state(self):
        return mission_candidate.recover(self.ID, runtime=self.runtime, storage=self.storage).state

    def test_a_copy_at_the_same_path_never_gets_the_candidate(self):
        self.die_before_registration()
        self.assertTrue(self.swap())
        for _ in range(2):
            report = self.recover()
            self.assertFalse(report.complete)
            self.assertIn("another repository replaced it", report.summary())
        a, b = self.places(True)
        self.assertEqual((self.evidence(a), self.evidence(b)), (self.a, self.b))
        self.restore()
        report = self.recover()
        self.assertTrue(report.complete, report.summary())
        self.assertEqual(self.state(), CandidateState.READY_FOR_OWNER_REVIEW)
        self.assertIn(f"refs/heads/bridge/mission-candidate/{self.ID}", self.references(self.git_dir))
        self.assertEqual(self.evidence(self.other), self.b)

    def test_a_replacement_during_the_registration_ends_in_review(self):
        for window in ("before Git", "Git process created"):
            with self.subTest(window):
                self.doCleanups()
                self.setUp()
                self.die_before_registration()
                with self.attack(window, self.swap) as swapped:
                    report = self.recover()
                self.assertEqual(swapped, [not WINDOWS])
                _, b = self.places(swapped[0])
                self.assertEqual(self.evidence(b), self.b)
                if swapped[0]:
                    self.assertNotIn("ready for your review", report.summary())
                    self.restore()
                    self.assertNotEqual(self.state(), CandidateState.READY_FOR_OWNER_REVIEW)
                else:
                    self.assertEqual(self.state(), CandidateState.READY_FOR_OWNER_REVIEW)


if __name__ == "__main__":
    unittest.main()
