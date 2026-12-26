"""Real process-tree containment tests for the Linux supervisor."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

import linux_runtime
from linux_runtime import LinuxProcessTreeSupervisor, process_start_ticks

ORDER = ["PROCESS_CREATE_INTENT", "ROOT_CREATED_SUSPENDED", "ROOT_RESUME_INTENT",
         "ROOT_RESUMED", "LAUNCH_GATE_CLOSED", "VERIFY_PROCESS_TREE_DRAINED"]


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return "Z" != Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux child-subreaper backend only.")
class LinuxProcessTreeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def run_script(self, source, *, timeout=20, input_data=None, observer=None):
        script = self.root / "root.py"
        script.write_text(textwrap.dedent(source), encoding="utf-8")
        return LinuxProcessTreeSupervisor().run(
            [sys.executable, "-I", str(script), str(self.root)], cwd=self.root,
            env=dict(os.environ), input_data=input_data, timeout=timeout, observer=observer)

    def test_normal_completion_preserves_streams_exit_code_and_record_order(self):
        observed = []
        result = self.run_script("""
            import sys
            data = sys.stdin.buffer.read()
            sys.stdout.buffer.write(data[::-1]); sys.stderr.write("note"); sys.exit(3)
        """, input_data=b"\x00abc" * 100_000, observer=lambda name, fields: observed.append(name))
        self.assertEqual(result.stdout, (b"\x00abc" * 100_000)[::-1])
        self.assertEqual(result.stderr, b"note")
        self.assertEqual(result.exit_code, 3)
        self.assertIsNone(result.failure_kind)
        self.assertTrue(result.process_tree_drained)
        self.assertEqual(observed, ORDER)
        self.assertEqual([name for name, _ in result.containment_records], ORDER)
        self.assertEqual(dict(result.containment_records[-1][1])["wait_result"], "ECHILD")

    def test_completion_waits_for_a_detached_grandchild_after_root_exit(self):
        # A double fork with setsid leaves the process group and the root's tree.
        result = self.run_script("""
            import os, sys, time
            root = sys.argv[1]
            if os.fork() == 0:
                os.setsid()
                if os.fork():
                    os._exit(0)
                null = os.open(os.devnull, os.O_RDWR)
                for fd in (0, 1, 2):
                    os.dup2(null, fd)
                time.sleep(0.6)
                open(os.path.join(root, "late-write"), "w").write("done")
                os._exit(0)
            os.wait()
            sys.stdout.write("root finished"); sys.stdout.flush()
        """)
        self.assertEqual(result.stdout, b"root finished")
        self.assertTrue(result.process_tree_drained)
        self.assertEqual((self.root / "late-write").read_text(), "done")
        self.assertGreaterEqual(dict(result.containment_records[-1][1])["descendants_reaped"], 1)

    def test_timeout_terminates_and_proves_the_complete_detached_tree(self):
        result = self.run_script("""
            import os, sys, time
            root = sys.argv[1]
            if os.fork() == 0:
                os.setsid()
                if os.fork():
                    os._exit(0)
                open(os.path.join(root, "pid"), "w").write(str(os.getpid()))
                time.sleep(60)
            time.sleep(60)
        """, timeout=1.5)
        self.assertEqual(result.failure_kind, "timeout")
        self.assertTrue(result.process_tree_drained)
        self.assertEqual(result.exit_code, -signal.SIGKILL)
        detached = int((self.root / "pid").read_text())
        self.assertFalse(alive(detached))
        self.assertTrue(dict(result.containment_records[-1][1])["terminated"])

    def test_root_code_cannot_run_before_the_resume_evidence_is_accepted(self):
        for blocked in ORDER[:3]:
            with self.subTest(blocked=blocked):
                launched = []

                def refuse(name, fields):
                    if name == "ROOT_CREATED_SUSPENDED":
                        launched.append((fields["pid"], fields["start"]))
                    if name == blocked:
                        raise OSError("journal unavailable")

                with self.assertRaisesRegex(OSError, "journal unavailable"):
                    self.run_script("""
                        import os, sys
                        open(os.path.join(sys.argv[1], "ran"), "w").close()
                    """, observer=refuse)
                self.assertFalse((self.root / "ran").exists())
                for pid, start in launched:
                    self.assertNotEqual(process_start_ticks(pid), start)

    def test_missing_executable_reports_spawn_failure_without_claiming_a_run(self):
        result = LinuxProcessTreeSupervisor().run(
            [str(self.root / "missing")], cwd=self.root, env={}, input_data=None, timeout=10)
        self.assertEqual((result.failure_kind, result.error_type), ("spawn", "FileNotFoundError"))
        self.assertIsNone(result.exit_code)
        self.assertNotIn("ROOT_RESUMED", [name for name, _ in result.containment_records])

    def recover_beside(self, source):
        """Scan as an ordinary user while a process with this source exists."""
        code = textwrap.dedent("""
            import ctypes, os, subprocess, sys
            sys.path.insert(0, os.getcwd())
            from linux_runtime import contained_processes
            child = subprocess.Popen([sys.executable, "-c", sys.argv[1]], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE)
            child.stdout.read(1)
            assert os.geteuid() != 0
            print(contained_processes("cd" * 16))
            child.communicate(b"x")
        """)
        # Root can read every process, so the check needs another user.
        identity = {"user": 65534, "group": 65534, "extra_groups": []} if os.geteuid() == 0 else {}
        result = subprocess.run([sys.executable, "-B", "-c", code, textwrap.dedent(source)],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
                                timeout=30, **identity)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    HIDDEN = "import ctypes, os, sys, time; ctypes.CDLL(None).prctl(4, 0, 0, 0, 0); os.write(1, b'.'); "

    def test_a_moment_of_unreadable_startup_is_not_an_unknown_process(self):
        self.assertEqual(self.recover_beside(
            self.HIDDEN + "time.sleep(0.3); ctypes.CDLL(None).prctl(4, 1, 0, 0, 0); sys.stdin.read()"), "[]")

    def test_a_process_that_stays_unreadable_is_unknown(self):
        # Refused only inside this process: a really hidden one would also make
        # every recovery test unknown that runs at the same time.
        child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        refused = f"/proc/{child.pid}/environ"

        def guarded(path, *args, **kwargs):
            if path == refused:
                raise PermissionError(13, "test: unreadable", path)
            return open(path, *args, **kwargs)
        try:
            with patch.object(linux_runtime, "open", guarded, create=True):
                self.assertIsNone(linux_runtime.contained_processes("cd" * 16))
        finally:
            child.communicate(b"\n")

    def test_an_ended_but_unreaped_process_is_not_unknown(self):
        self.assertEqual(self.recover_beside(self.HIDDEN + "os._exit(0)"), "[]")

    def test_bridge_death_ends_the_contained_tree(self):
        launcher = self.root / "launcher.py"
        launcher.write_text(textwrap.dedent(f"""
            import os, sys
            sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})
            from linux_runtime import LinuxProcessTreeSupervisor
            code = "import os,time; open('pid','w').write(str(os.getpid())); time.sleep(60)"
            LinuxProcessTreeSupervisor().run([sys.executable, "-c", code], cwd={str(self.root)!r},
                env=dict(os.environ), input_data=None, timeout=60)
        """), encoding="utf-8")
        parent = subprocess.Popen([sys.executable, str(launcher)])
        try:
            deadline = time.monotonic() + 15
            pid_file = self.root / "pid"
            while not (pid_file.exists() and pid_file.read_text()) and time.monotonic() < deadline:
                time.sleep(0.02)
            pid = int(pid_file.read_text())
            self.assertTrue(alive(pid))
        finally:
            parent.kill()
            parent.wait(timeout=10)
        while alive(pid) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(alive(pid))


if __name__ == "__main__":
    unittest.main()
