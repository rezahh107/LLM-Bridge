"""One mutation at a time per repository, with real processes and real crashes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import time
import unittest
from unittest.mock import patch

import bridge
import mission_candidate
import patch_candidate
import source_snapshot
from candidate_fixtures import CandidateCase, Crash, git, remove_tree, tree
from candidate_registry import CandidateState
from git_runtime import PIN_PREFIX, process_tree_supervisor
from source_snapshot import PinStatus

SOURCE = str(Path(bridge.__file__).parent)

# A writer that outlives its parent unless something contains or stops it.
HEARTBEAT = textwrap.dedent("""
    import sys, time
    deadline = time.monotonic() + float(sys.argv[2])
    while time.monotonic() < deadline:
        with open(sys.argv[1], "a") as stream:
            stream.write("x")
        time.sleep(0.02)
""")


class CoordinationCase(CandidateCase):
    def script(self, code):
        prefix = f"import os, sys, json\nsys.path[:0] = [{SOURCE!r}, {str(Path(__file__).parent)!r}]\n"
        return [sys.executable, "-c", prefix + textwrap.dedent(code)]

    def run_child(self, code, returncode=0, **options):
        """Run one separate Bridge process on this test's private repository only."""
        self.assertTrue(self.repo.is_relative_to(self.root))
        result = subprocess.run(self.script(code), capture_output=True, text=True, timeout=120, **options)
        self.assertEqual(result.returncode, returncode, result.stderr)
        return result.stdout

    def hold_lock(self, repo):
        """Another real process that holds the lock until its input closes."""
        holder = subprocess.Popen(self.script(f"""
            import bridge
            from pathlib import Path
            with bridge.mutation_lock(Path({str(repo)!r})):
                print("held", flush=True)
                sys.stdin.read()
        """), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.release, holder)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        return holder

    @staticmethod
    def release(holder):
        if holder.poll() is None:
            holder.stdin.close()
            holder.wait(30)
        holder.stdout.close()

    def operations(self, repo, mission):
        return {
            "snapshot": lambda: bridge.snapshot(repo, self.root / "busy.zip", runtime=self.runtime),
            "apply": lambda: bridge.apply(repo, mission, runtime=self.runtime, storage=self.storage),
            "patch": lambda: patch_candidate.prepare(
                repo, mission, runtime=self.runtime, storage=self.storage, launch=False),
            "pin": lambda: source_snapshot.create_snapshot(repo, self.storage, self.runtime),
            "sync": lambda: bridge.sync_repository(repo),
        }

    def assert_lock_is_free(self):
        with bridge.mutation_lock(self.repo) as lock:
            self.assertEqual(lock.records, {})


class RepositoryLock(CoordinationCase):
    def test_every_operation_reports_busy_and_changes_nothing(self):
        for branch in ("main", "work"):  # Mission Candidate, then Direct Apply.
            git(self.repo, "switch", "-q", "-C", branch)
            mission = self.make_mission(branch)
            before = self.owner_state()
            holder = self.hold_lock(self.repo)
            for name, operation in self.operations(self.repo, mission).items():
                with self.subTest(branch=branch, operation=name):
                    with self.assertRaisesRegex(bridge.Busy, "Another Bridge operation.*Nothing was changed"):
                        operation()
                    self.assertEqual(self.owner_state(), before)
            self.assertFalse((self.root / "busy.zip").exists())
            self.assertEqual(git(self.repo, "for-each-ref", "refs/bridge"), "")
            self.release(holder)
            self.assert_lock_is_free()

    def test_linked_worktrees_share_one_lock_and_other_repositories_do_not(self):
        linked, other = self.root / "linked", self.root / "other"
        git(self.repo, "worktree", "add", "-q", "-b", "topic", str(linked))
        git(self.root, "clone", "-q", str(self.repo), str(other))
        for held, blocked in ((self.repo, linked), (linked, self.repo)):
            holder = self.hold_lock(held)
            with self.assertRaises(bridge.Busy):
                bridge.snapshot(blocked, self.root / "busy.zip", runtime=self.runtime)
            bridge.snapshot(other, self.root / f"{held.name}.zip", runtime=self.runtime)
            self.release(holder)
        with bridge.mutation_lock(linked) as lock:
            self.assertEqual(lock.common, (self.repo / ".git").resolve())
            with bridge.mutation_lock(self.repo, lock) as same:
                self.assertIs(same, lock)
            with self.assertRaisesRegex(bridge.Rejected, "changed its Git directory"):
                with bridge.mutation_lock(other, lock):
                    self.fail("The lock of another repository was accepted.")

    def test_the_lock_is_released_after_success_rejection_and_interruption(self):
        mission = self.make_mission()
        self.assert_lock_is_free()
        original = (self.repo / "a.txt").read_bytes()
        (self.repo / "a.txt").write_bytes(b"dirty\n")
        with self.assertRaises(bridge.Rejected):
            bridge.apply(self.repo, mission, runtime=self.runtime, storage=self.storage)
        self.assert_lock_is_free()
        (self.repo / "a.txt").write_bytes(original)  # Git could restore other line endings.
        with self.assertRaises(Crash):
            mission_candidate.prepare(self.repo, mission, runtime=self.runtime, storage=self.storage,
                                      checkpoint=self.crash_at("registering"))
        self.assert_lock_is_free()
        bridge.apply(self.repo, mission, runtime=self.runtime, storage=self.storage)
        self.assert_lock_is_free()

    def test_the_lock_is_held_during_each_mutation_and_not_during_review(self):
        mission = self.make_mission()
        seen = {}

        def probe(stage):
            try:
                self.assert_lock_is_free()
                seen[stage] = "free"
            except bridge.Busy:
                seen[stage] = "held"

        mission_candidate.prepare(self.repo, mission, runtime=self.runtime, storage=self.storage,
                                  checkpoint=probe)
        self.assertEqual(set(seen.values()), {"held"}, seen)
        seen.clear()
        patch_candidate.prepare(self.repo, mission, runtime=self.runtime, storage=self.storage,
                                launch=False, checkpoint=probe)
        self.assertEqual({seen[s] for s in ("qualified", "pinned", "bundled", "persisted")}, {"held"})
        self.assertEqual({seen[s] for s in ("ALLOCATING", "TRANSFORMED", "OWNER_OWNED")}, {"free"})

    def test_simultaneous_operations_never_overlap(self):
        git(self.repo, "switch", "-q", "-c", "work")
        mission = self.make_mission()
        go = self.root / "go"
        code = f"""
            import time, bridge
            from pathlib import Path
            from git_runtime import GitRuntime
            from journal_store import CandidateStorage
            with GitRuntime() as runtime:
                print("ready", flush=True)
                while not os.path.exists({str(go)!r}):
                    time.sleep(0.001)
                try:
                    bridge.apply({str(self.repo)!r}, {str(mission)!r}, runtime=runtime,
                                 storage=CandidateStorage(Path({str(self.root / 'state')!r})))
                    print("applied")
                except bridge.Rejected as error:
                    print(type(error).__name__)
        """
        children = [subprocess.Popen(self.script(code), stdout=subprocess.PIPE, text=True)
                    for _ in range(4)]
        for child in children:
            self.assertEqual(child.stdout.readline().strip(), "ready")
        go.touch()
        results = sorted(child.communicate(timeout=120)[0].strip() for child in children)
        self.assertEqual(results.count("applied"), 1, results)
        self.assertLessEqual(set(results), {"applied", "Busy", "Rejected"})
        self.assertEqual({p: d for p, d in tree(self.repo).items() if not p.startswith(".git/")}, self.OUTPUT)
        self.assertFalse((self.repo / ".git/llm-bridge-recovery").exists())

    def test_a_damaged_lock_record_stops_with_instructions(self):
        path = self.repo / ".git" / bridge.LOCK_NAME
        path.write_bytes(b"not json\n")
        with self.assertRaisesRegex(bridge.Rejected, "damaged.*Restart the computer, delete this file"):
            self.assert_lock_is_free()
        path.write_bytes(b'["PROCESS_CREATE_INTENT", {"containm')  # Its process was never started.
        self.assert_lock_is_free()

    @unittest.skipIf(os.name == "nt", "Unprivileged symlinks and FIFOs.")
    def test_a_redirected_lock_file_is_refused(self):
        outside = self.root / "outside"
        (self.repo / ".git" / bridge.LOCK_NAME).symlink_to(outside)
        with self.assertRaises(bridge.Rejected):
            self.assert_lock_is_free()
        self.assertFalse(outside.exists())


class ProcessDeath(CoordinationCase):
    """The lock dies with Bridge. The next owner must still meet no old writer."""

    def assert_no_writer_overlaps(self, heartbeat):
        """Poll as a user would, and check at the moment the lock is granted."""
        deadline = time.monotonic() + 60
        while True:
            try:
                with bridge.mutation_lock(self.repo) as lock:
                    size = heartbeat.stat().st_size
                    time.sleep(0.5)
                    self.assertEqual(heartbeat.stat().st_size, size, "An old process still writes.")
                    self.assertEqual(lock.records, {})
                    return
            except bridge.Busy as error:
                self.assertIn("earlier", str(error))
                self.assertLess(time.monotonic(), deadline)

    def test_descendant_of_a_dead_contained_operation(self):
        heartbeat = self.repo / ".git" / "heartbeat"
        code = f"""
            import subprocess, time, bridge
            from pathlib import Path
            from git_runtime import process_tree_supervisor
            nested = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2], '20']); time.sleep(20)"
            with bridge.mutation_lock(Path({str(self.repo)!r})) as lock:
                def observe(name, fields):
                    lock.observe(name, fields)
                    if name == "LAUNCH_GATE_CLOSED":
                        while not os.path.exists({str(heartbeat)!r}):
                            time.sleep(0.01)
                        os._exit(9)
                process_tree_supervisor().run(
                    [sys.executable, "-c", nested, {HEARTBEAT!r}, {str(heartbeat)!r}], cwd=None,
                    env=dict(os.environ), input_data=None, timeout=60, observer=observe)
        """
        self.run_child(code, returncode=9)
        self.assert_no_writer_overlaps(heartbeat)

    def remote_that_writes(self, heartbeat, seconds):
        """Configure a trusted SSH command whose process writes into the repository."""
        writer = self.root / "writer.py"
        writer.write_text(HEARTBEAT)
        git(self.repo, "remote", "set-url", "origin", "ssh://example.invalid/owner/repo")
        git(self.repo, "config", "ssh.variant", "simple")
        git(self.repo, "config", "core.sshCommand", " ".join(
            f"'{Path(part).as_posix()}'" for part in (sys.executable, writer, heartbeat)) + f" {seconds} #")
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.head)
        git(self.repo, "branch", "-q", "--set-upstream-to=origin/main")

    def test_descendant_of_a_dead_sync(self):
        heartbeat = self.repo / ".git" / "heartbeat"
        self.remote_that_writes(heartbeat, 8)
        self.run_child(f"""
            import threading, time, bridge
            def die():
                while not os.path.exists({str(heartbeat)!r}):
                    time.sleep(0.01)
                os._exit(9)
            threading.Thread(target=die).start()
            bridge.sync_repository({str(self.repo)!r})
        """, returncode=9)
        self.assert_no_writer_overlaps(heartbeat)

    def test_descendant_of_a_timed_out_sync(self):
        heartbeat = self.repo / ".git" / "heartbeat"
        self.remote_that_writes(heartbeat, 12)
        with patch.object(bridge, "SYNC_SECONDS", 3), self.assertRaisesRegex(bridge.Rejected, "timed out"):
            bridge.sync_repository(self.repo)
        self.assert_no_writer_overlaps(heartbeat)

    def test_interrupted_direct_apply_blocks_the_next_mutation(self):
        git(self.repo, "switch", "-q", "-c", "work")
        mission = self.make_mission()
        self.run_child(f"""
            import bridge
            from git_runtime import GitRuntime
            save = bridge.save_file
            def die(*args, **options):
                save(*args, **options)
                os._exit(9)
            bridge.save_file = die
            with GitRuntime() as runtime:
                bridge.apply({str(self.repo)!r}, {str(mission)!r}, runtime=runtime)
        """, returncode=9)
        self.assert_lock_is_free()
        partial = self.owner_state()
        self.assertNotEqual(git(self.repo, "status", "--porcelain"), "")
        for operation in ("snapshot", "apply", "sync"):
            with self.assertRaisesRegex(bridge.Rejected, "recovery is pending"):
                self.operations(self.repo, mission)[operation]()
        report = bridge.recover_candidates(runtime=self.runtime, storage=self.storage, repo=self.repo)
        self.assertFalse(report.complete)
        self.assertIn("REVIEW_REQUIRED", report.summary())
        self.assertEqual(self.owner_state(), partial)

    def test_dead_mission_registration_is_recovered_once(self):
        mission = self.make_mission()
        self.run_child(f"""
            import mission_candidate
            from pathlib import Path
            from git_runtime import GitRuntime
            from journal_store import CandidateStorage
            def die(stage):
                if stage == "registered":
                    os._exit(9)
            mission_candidate.prepare({str(self.repo)!r}, {str(mission)!r}, runtime=GitRuntime(),
                storage=CandidateStorage(Path({str(self.root / 'state')!r})), candidate_id="dead",
                checkpoint=die)
        """, returncode=9)
        holder = self.hold_lock(self.repo)
        report = bridge.recover_candidates(runtime=self.runtime, storage=self.storage)
        self.assertFalse(report.complete)
        self.assertIn("Another Bridge operation", report.summary())
        self.release(holder)
        for _ in range(2):
            report = bridge.recover_candidates(runtime=self.runtime, storage=self.storage)
            self.assertTrue(report.complete, report.summary())
            self.assertIn("READY_FOR_OWNER_REVIEW", report.summary())
        self.assertEqual({p: d for p, d in tree(self.root / "state/mission/worktrees/dead").items()
                          if p != ".git"}, self.OUTPUT)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux child-subreaper backend only.")
class LinuxSyncTracking(CoordinationCase):
    def detached(self, *words):
        """One Sync command that ends while its detached child goes on."""
        pid = self.root / "pid"
        code = ("import subprocess, sys; child = subprocess.Popen(['sleep', '30'], start_new_session=True, "
                "stdin=-3, stdout=-3, stderr=-3); open(sys.argv[1], 'w').write(str(child.pid))")
        with bridge.mutation_lock(self.repo) as lock:
            result = bridge.run_recorded_sync([sys.executable, "-c", code, str(pid), *words], lock,
                                              env=dict(os.environ), input_data=None)
            self.assertEqual(result.returncode, 0, result.stderr)
            records = dict(lock.records)
        self.addCleanup(subprocess.run, ["kill", pid.read_text()], check=False, stderr=subprocess.DEVNULL)
        return int(pid.read_text()), records

    def test_detached_maintenance_after_a_merge_keeps_the_repository_busy(self):
        pid, records = self.detached("merge")
        self.assertEqual(set(records), {"PROCESS_CREATE_INTENT"})
        with patch.object(bridge, "SETTLE_SECONDS", 0.3), self.assertRaisesRegex(bridge.Busy, "still works"):
            bridge.snapshot(self.repo, self.root / "busy.zip", runtime=self.runtime)
        os.kill(pid, 9)
        bridge.snapshot(self.repo, self.root / "free.zip", runtime=self.runtime)

    def test_a_helper_that_stays_after_a_completed_fetch_does_not_block(self):
        _, records = self.detached("fetch")
        self.assertEqual(records, {})
        self.assert_lock_is_free()


class SyncGitVersion(CoordinationCase):
    def test_sync_needs_the_supported_git_version_and_changes_nothing_without_it(self):
        original, calls = bridge.git, []

        def old(repo, *args, **options):
            calls.append(args[0])
            return b"git version 2.39.5\n" if args == ("version",) else original(repo, *args, **options)
        before = self.owner_state()
        with patch.object(bridge, "git", old), self.assertRaisesRegex(bridge.Rejected, "2.40.0 or later"):
            bridge.sync_repository(self.repo)
        self.assertEqual((calls, self.owner_state()), (["version"], before))


class PinRecovery(CoordinationCase):
    ID = "orphan"

    def pins(self):
        return git(self.repo, "for-each-ref", "--format=%(refname)", "refs/bridge").split()

    def die_at(self, stage, repo=None):
        self.run_child(f"""
            import source_snapshot
            from pathlib import Path
            from git_runtime import GitRuntime
            from journal_store import CandidateStorage
            def die(current):
                if current == {stage!r}:
                    os._exit(9)
            source_snapshot.create_snapshot({str(repo or self.repo)!r},
                CandidateStorage(Path({str(self.root / 'state')!r})), GitRuntime(),
                snapshot_id={self.ID!r}, checkpoint=die)
        """, returncode=9)
        self.assertEqual(self.pins(), [PIN_PREFIX + self.ID])

    def recover(self):
        return bridge.recover_candidates(runtime=self.runtime, storage=self.storage)

    def journal(self):
        return tree(self.root / "state/snapshots" / self.ID)

    def test_a_dead_capture_leaves_no_pin_after_recovery_and_recovery_is_idempotent(self):
        for number, stage in enumerate(("pinned", "bundled", "renamed", "persisted")):
            with self.subTest(stage):
                self.ID = f"orphan-{number}"
                owner = self.owner_state()
                self.die_at(stage)
                holder = self.hold_lock(self.repo)
                busy = self.recover()
                self.assertFalse(busy.complete)
                self.assertEqual(self.pins(), [PIN_PREFIX + self.ID])
                self.release(holder)
                report = self.recover()
                self.assertTrue(report.complete, report.summary())
                self.assertEqual((self.pins(), report.entries), ([], []))
                journal = self.journal()
                self.assertTrue(self.recover().complete)
                self.assertEqual(self.journal(), journal)
                self.assertEqual(self.owner_state(), owner)

    def test_recovery_uses_the_common_directory_when_the_captured_worktree_is_gone(self):
        linked = self.root / "linked"
        git(self.repo, "worktree", "add", "-q", "-b", "topic", str(linked))
        self.die_at("pinned", linked)
        remove_tree(linked)
        self.assertTrue(self.recover().complete)
        self.assertEqual(self.pins(), [])

    def test_only_proven_orphans_are_removed(self):
        git(self.repo, "update-ref", PIN_PREFIX + "unknown", self.head)
        self.assertTrue(self.recover().complete)
        self.assertEqual(self.pins(), [PIN_PREFIX + "unknown"], "A pin without a record was removed.")
        git(self.repo, "update-ref", "-d", PIN_PREFIX + "unknown")
        self.die_at("pinned")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "moved")
        git(self.repo, "update-ref", PIN_PREFIX + self.ID, "HEAD")
        for _ in range(2):
            report = self.recover()
            self.assertIn("changed by another program", report.summary())
            self.assertEqual(self.pins(), [PIN_PREFIX + self.ID])
        self.assertEqual(source_snapshot.pin_status(self.storage, self.ID)[0], PinStatus.CONFLICT)

    def test_an_unavailable_repository_is_reported_and_can_be_recovered_later(self):
        self.die_at("pinned")
        moved = self.repo.rename(self.root / "moved")
        journal = self.journal()
        report = self.recover()
        self.assertFalse(report.complete)
        self.assertIn("could not be removed safely", report.summary())
        self.assertEqual(self.journal(), journal)
        moved.rename(self.repo)
        self.assertTrue(self.recover().complete)
        self.assertEqual(self.pins(), [])


class RecoveryIsolation(CoordinationCase):
    def test_each_part_is_recovered_although_the_others_fail(self):
        mission = self.make_mission()
        mission_candidate.prepare(self.repo, mission, runtime=self.runtime, storage=self.storage,
                                  candidate_id="m1")
        patch_candidate.prepare(self.repo, mission, runtime=self.runtime, storage=self.storage,
                                candidate_id="p1", launch=False)
        parts = {"Mission Candidate": (mission_candidate, "list_candidates", "Candidate m1"),
                 "Patch Candidate": (patch_candidate, "list_candidates", "Candidate p1"),
                 "Source snapshots": (source_snapshot, "list_snapshots", None)}
        for failing, (module, function, _) in parts.items():
            with self.subTest(failing), patch.object(module, function, side_effect=OSError(5, "injected")):
                report = bridge.recover_candidates(runtime=self.runtime, storage=self.storage)
                text = report.summary()
                self.assertFalse(report.complete)
                self.assertIn("Recovery is not complete", text)
                self.assertRegex(text, f"{failing}s? could not be listed")
                for name, (_, _, expected) in parts.items():
                    if expected:
                        (self.assertNotIn if name == failing else self.assertIn)(expected, text)

    def test_one_unreadable_candidate_does_not_hide_another(self):
        mission = self.make_mission()
        for name in ("p1", "p2"):
            patch_candidate.prepare(self.repo, mission, runtime=self.runtime, storage=self.storage,
                                    candidate_id=name, launch=False)
        record = sorted((self.root / "state/patch/journals/p1").glob("record-*.json"))[-1]
        record.write_bytes(record.read_bytes() + b" ")
        report = bridge.recover_candidates(runtime=self.runtime, storage=self.storage)
        self.assertFalse(report.complete)
        self.assertRegex(report.summary(), r"(?s)p1.*inconsistent.*Candidate p2 · OWNER_OWNED")

    def test_command_line_reports_incomplete_recovery_with_its_own_exit_code(self):
        environment = {**os.environ, "LLM_BRIDGE_STATE_DIR": str(self.root / "state"), "PYTHONUTF8": "1"}

        def recover(*args):
            return subprocess.run([sys.executable, str(Path(SOURCE) / "bridge.py"), "recover-candidates",
                                   *map(str, args)], env=environment, capture_output=True, text=True,
                                  encoding="utf-8", timeout=120)
        result = recover(self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Nothing needs recovery", result.stdout)
        self.assertIn("add the path of its repository", recover().stdout)
        (self.repo / ".git/llm-bridge-recovery").mkdir()
        result = recover(self.repo)
        self.assertEqual(result.returncode, 6)
        self.assertIn("recovery is pending", result.stdout)
        (self.repo / ".git/llm-bridge-recovery/verified").write_bytes(b"1")
        result = recover(self.repo)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("was closed", result.stdout)
        self.assertFalse((self.repo / ".git/llm-bridge-recovery").exists())

    def test_a_running_preparation_is_not_declared_failed(self):
        mission, seen = self.make_mission(), []

        def recover(stage):
            if stage == "creating":
                seen.append(self.run_child(f"""
                    import bridge
                    from pathlib import Path
                    from git_runtime import GitRuntime
                    from journal_store import CandidateStorage
                    with GitRuntime() as runtime:
                        report = bridge.recover_candidates(runtime=runtime,
                            storage=CandidateStorage(Path({str(self.root / 'state')!r})))
                    print(json.dumps([report.complete, report.entries]))
                """))
        result = mission_candidate.prepare(self.repo, mission, runtime=self.runtime, storage=self.storage,
                                           checkpoint=recover)
        self.assertEqual(result.candidate.state, CandidateState.READY_FOR_OWNER_REVIEW)
        complete, entries = json.loads(seen[0])
        self.assertFalse(complete)
        self.assertRegex(entries[0], "Another|busy|lock")


class InterfaceProcess(CoordinationCase):
    """The window's process rules, without a display."""

    def setUp(self):
        super().setUp()
        import app
        self.app = app

    def test_only_one_interface_per_user_and_a_crash_frees_it(self):
        environment = {**os.environ, "LLM_BRIDGE_STATE_DIR": str(self.root / "state")}
        code = """
            import app, bridge
            try:
                app.acquire_instance()
            except bridge.Busy as error:
                print("busy", error)
            else:
                print("first", flush=True)
                if sys.stdin.read() == "crash":
                    os._exit(9)
        """
        first = subprocess.Popen(self.script(code), env=environment, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True)
        self.assertEqual(first.stdout.readline().strip(), "first")
        self.assertIn("busy LLM Bridge is already open", self.run_child(code, env=environment, input=""))
        # The interface never blocks work on a repository from the command line.
        bridge.snapshot(self.repo, self.root / "parallel.zip", runtime=self.runtime)
        first.stdin.write("crash")
        first.stdin.close()
        self.assertEqual(first.wait(30), 9)
        first.stdout.close()
        self.assertIn("first", self.run_child(code, env=environment, input=""))

    def window(self):
        class Control:
            def configure(self, **_options):
                pass

        window = self.app.App.__new__(self.app.App)
        window.busy, window.results, window.buttons = False, self.app.queue.Queue(), []
        window.folder = window.open_candidate = window.copy = window.copy_commit = Control()
        window.show = lambda _text: None
        return window

    def test_a_second_event_does_not_start_a_second_operation(self):
        window, calls = self.window(), []
        started = self.app.threading.Event()

        def operation(name):
            calls.append(name)
            started.wait(30)
            return "done", "", None
        window.launch(operation, "first")
        window.launch(operation, "second")
        started.set()
        self.assertEqual(window.results.get(timeout=30)[0], "done")
        self.assertEqual((calls, window.results.empty()), (["first"], True))

    def test_the_process_outlives_a_destroyed_window_until_the_operation_ends(self):
        done = self.root / "done"
        self.run_child(f"""
            import app, time
            window = app.App.__new__(app.App)
            window.busy, window.results, window.buttons = False, app.queue.Queue(), []
            window.clear_result, window.show = lambda: None, lambda text: None
            def operation():
                time.sleep(1)
                open({str(done)!r}, "w").close()
            window.launch(operation)
        """)
        self.assertTrue(done.exists())

    def test_a_running_operation_refuses_to_close_with_a_reason(self):
        window = self.window()
        with patch.object(self.app.messagebox, "showinfo") as message:
            window.busy = True
            window.window = None  # Destroying it would fail here.
            window.close()
        self.assertIn("cannot stop safely", message.call_args[0][1])


if __name__ == "__main__":
    unittest.main()
