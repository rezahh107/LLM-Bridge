"""Windows Job Object containment, handle policy and recovery classification."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

import windows_runtime as w
from windows_runtime import JobStatus as J, classify_job, recorded_completion

WINDOWS = os.name == "nt"
ORDER = ["JOB_CREATE_INTENT", "JOB_CREATED", "PROCESS_CREATE_INTENT", "ROOT_CREATED_SUSPENDED",
         "ROOT_RESUME_INTENT", "ROOT_RESUMED", "LAUNCH_GATE_CLOSED", "VERIFY_PROCESS_TREE_DRAINED"]


def records(last, **changes):
    """Durable records up to and including ``last``, as a crash would leave them."""
    fields = {name: {} for name in ORDER[:ORDER.index(last) + 1]}
    fields["JOB_CREATE_INTENT"] = {"job_name": "Local\\LLMBridge.Job.test"}
    if "JOB_CREATED" in fields:
        fields["JOB_CREATED"] = {"job_name": "Local\\LLMBridge.Job.test", "security_sha256": "s",
                                 "limits": w._KILL_ON_JOB_CLOSE} | changes
    if "ROOT_CREATED_SUSPENDED" in fields:
        fields["ROOT_CREATED_SUSPENDED"] = {"pid": 4242, "creation_time": "1"}
    return fields


class RecoveryTable(unittest.TestCase):
    """The accepted decision table, with scripted native answers on any host."""

    def classify(self, evidence, *, error=0, job=("s", w._KILL_ON_JOB_CLOSE, 0),
                 root_running=False, table=None, jobs=(), boot=0):
        closed = []

        class Api:
            CloseHandle = staticmethod(closed.append)

        opened = (None, error) if error else (object(), 0)
        with patch.object(w, "_open_recorded_job", return_value=opened), \
                patch.object(w, "_root_running", return_value=root_running), \
                patch.object(w, "_VANISHED_JOB_SECONDS", 0), \
                patch.object(w, "_process_table", side_effect=lambda: self.table(table)), \
                patch.object(w, "_boot_time", return_value=boot), \
                patch.object(w, "_in_job", side_effect=lambda pid, created: pid in jobs), \
                patch.object(w, "_inspect_job", return_value=job), patch.object(w, "_api", return_value=Api):
            status, completion = classify_job(evidence), recorded_completion(evidence)
        self.assertEqual(len(closed), 0 if error else 2)
        return status, completion

    @staticmethod
    def table(table):
        if isinstance(table, Exception):
            raise table
        return {4: (0, 0)} | (table or {})

    def test_absent_job(self):
        for last, status in (
            ("JOB_CREATE_INTENT", J.NO_PROCESS_LAUNCHED), ("JOB_CREATED", J.NO_PROCESS_LAUNCHED),
            ("PROCESS_CREATE_INTENT", J.LAUNCH_OUTCOME_UNKNOWN),
            ("ROOT_CREATED_SUSPENDED", J.JOB_DRAINED_AFTER_LAUNCH),
            ("ROOT_RESUMED", J.JOB_DRAINED_AFTER_LAUNCH), ("LAUNCH_GATE_CLOSED", J.JOB_DRAINED_AFTER_LAUNCH)):
            self.assertEqual(self.classify(records(last), error=2), (status, "ENDED"), last)

    def test_absent_job_with_its_recorded_root_still_running_is_active(self):
        self.assertEqual(self.classify(records("ROOT_RESUMED"), error=2, root_running=True),
                         (J.JOB_ACTIVE, "ACTIVE"))

    def test_an_ended_root_does_not_prove_that_its_descendants_ended(self):
        evidence = records("ROOT_RESUMED")
        orphan = {70: (4242, 5)}
        unproven, ended = (J.JOB_DRAIN_UNPROVEN, "UNKNOWN"), (J.JOB_DRAINED_AFTER_LAUNCH, "ENDED")
        self.assertEqual(self.classify(evidence, error=2, table=orphan, jobs={70}), unproven)
        self.assertEqual(self.classify(evidence, error=2, table=orphan), ended)
        self.assertEqual(self.classify(evidence, error=2, table=OSError("denied")), unproven)

    def test_only_two_agreeing_clocks_prove_a_restart(self):
        evidence, orphan = records("ROOT_RESUMED"), {70: (4242, 9)}
        for kernel, boot, status in ((5, 5, J.JOB_DRAINED_AFTER_LAUNCH), (5, 0, J.JOB_DRAIN_UNPROVEN),
                                     (0, 5, J.JOB_DRAIN_UNPROVEN)):
            self.assertEqual(self.classify(evidence, error=2, table=orphan | {4: (0, kernel)}, jobs={70},
                                           boot=boot)[0], status, (kernel, boot))

    def test_ancestry_excludes_only_what_cannot_be_a_member(self):
        table = {4: (0, 0), 10: (4, 1),     # Older than the root.
                 20: (10, 60), 21: (20, 61),  # A living outside parent, and its child.
                 30: (999, 70), 31: (30, 71),  # An orphan, and its child.
                 40: (41, 50), 41: (4, 80)}  # The parent's PID was reused later.
        self.assertEqual(w.possible_members(table, 50), {30, 31, 40})

    def test_a_vanished_job_is_observed_until_its_kill_has_ended(self):
        answers = [{4: (0, 0), 70: (4242, 5)}] * 3 + [{4: (0, 0)}]
        with patch.object(w, "_open_recorded_job", return_value=(None, 2)), \
                patch.object(w, "_root_running", side_effect=[True, False, False, False, False]), \
                patch.object(w, "_process_table", side_effect=answers), \
                patch.object(w, "_boot_time", return_value=0), patch.object(w, "_in_job", return_value=True):
            self.assertEqual(classify_job(records("ROOT_RESUMED")), J.JOB_DRAINED_AFTER_LAUNCH)

    def test_existing_job(self):
        evidence = records("ROOT_RESUMED")
        self.assertEqual(self.classify(evidence, job=("s", 0x2000, 3)), (J.JOB_ACTIVE, "ACTIVE"))
        self.assertEqual(self.classify(evidence), (J.JOB_DRAINED, "ENDED"))

    def test_access_denied_is_never_absence(self):
        for last in ORDER[:-1]:
            self.assertEqual(self.classify(records(last), error=5), (J.JOB_ACCESS_UNKNOWN, "UNKNOWN"))

    def test_other_errors_and_mismatches_fail_closed(self):
        evidence = records("ROOT_RESUMED")
        unknown = (J.JOB_OWNERSHIP_UNKNOWN, "UNKNOWN")
        for code in (6, 87, 123, 1450):
            self.assertEqual(self.classify(evidence, error=code), unknown)
        for job in (("other", 0x2000, 0), ("s", 0, 0), ("s", 0x2800, 0), ("s", 0x3000, 0)):
            self.assertEqual(self.classify(evidence, job=job), unknown, job)
        self.assertEqual(self.classify(records("ROOT_RESUMED", job_name="Local\\Other")), unknown)
        self.assertEqual(self.classify(records("JOB_CREATE_INTENT")), unknown)

    def test_durable_end_records_need_no_native_query(self):
        with patch.object(w, "_open_recorded_job", side_effect=AssertionError):
            self.assertEqual(recorded_completion({}), "ENDED")
            self.assertEqual(recorded_completion(records("VERIFY_PROCESS_TREE_DRAINED")), "ENDED")
            self.assertEqual(recorded_completion(records("PROCESS_CREATE_INTENT") | {"NO_PROCESS_LAUNCHED": {}}),
                             "ENDED")

    def test_names_are_unpredictable_and_session_local(self):
        names = {w.new_job_name() for _ in range(100)}
        self.assertEqual(len(names), 100)
        for name in names:
            self.assertRegex(name, r"\ALocal\\LLMBridge\.Job\.[0-9a-f]{64}\Z")


@unittest.skipUnless(WINDOWS, "Job Objects exist only on Windows; the Windows CI job runs these.")
class NativeJob(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.supervisor = w.WindowsJobSupervisor()
        self.events = []

    def run_code(self, code, *, timeout=60, observer=None, input_data=None, env=None):
        def record(name, fields):
            self.events.append((name, fields))
            if observer is not None:
                observer(name, fields)
        return self.supervisor.run(
            [sys.executable, "-I", "-c", textwrap.dedent(code)], cwd=str(self.root),
            env=dict(os.environ if env is None else env), input_data=input_data, timeout=timeout,
            observer=record)

    def fields(self):
        return dict(self.events)

    def assert_job_disappears(self, name):
        deadline = time.monotonic() + 10
        while (opened := w._open_recorded_job(name))[0] is not None:
            w._api().CloseHandle(opened[0])
            self.assertLess(time.monotonic(), deadline, "The Job outlived its operation.")
            time.sleep(0.05)
        self.assertEqual(opened, (None, 2))

    def test_root_check_uses_the_creation_time_and_not_only_the_pid(self):
        created = w._creation_time(w._api().GetCurrentProcess())
        self.assertTrue(w._root_running(os.getpid(), created))
        self.assertFalse(w._root_running(os.getpid(), "1"))

    def create(self):
        job = w._Job.create(w.new_job_name())
        self.addCleanup(job.close)
        return job

    # ------------------------------------------------------------ ordinary operation

    def test_records_are_ordered_and_output_is_exact(self):
        result = self.run_code("import sys; d=sys.stdin.buffer.read(); sys.stdout.buffer.write(d[::-1]);"
                               "sys.stderr.write('e'); sys.exit(7)", input_data=bytes(range(256)) * 4096)
        self.assertEqual([n for n, _ in self.events], ORDER)
        self.assertEqual((result.exit_code, result.failure_kind, result.process_tree_drained), (7, None, True))
        self.assertEqual((result.stdout, result.stderr), ((bytes(range(256)) * 4096)[::-1], b"e"))
        fields = self.fields()
        self.assertEqual(fields["VERIFY_PROCESS_TREE_DRAINED"]["active_processes"], 0)
        self.assertTrue(fields["ROOT_CREATED_SUSPENDED"]["job_member"])
        name = fields["JOB_CREATED"]["job_name"]
        self.assertNotIn(name, repr(result.containment_records))
        self.assert_job_disappears(name)

    def test_empty_input_and_unicode_arguments(self):
        result = self.supervisor.run(
            [sys.executable, "-I", "-X", "utf8", "-c", "import sys; print(sys.argv[1:], sys.stdin.read())",
             "a b", 'q"x\\', "\u067e\u0631\u0648\u0646\u062f\u0647", ""],
            cwd=str(self.root), env=dict(os.environ), input_data=None, timeout=60)
        self.assertEqual(result.stdout.decode("utf-8").split(),
                         repr(["a b", 'q"x\\', "\u067e\u0631\u0648\u0646\u062f\u0647", ""]).split())

    def test_git_runtime_uses_the_job_for_candidate_profiles(self):
        from git_runtime import GitRuntime
        with GitRuntime() as runtime:
            result = runtime.execute(
                ("init", "--quiet", "--template=", "--object-format=sha1",
                 "--initial-branch=bridge/patch-candidate/x"), cwd=self.root, profile="candidate-init")
        self.assertEqual(result.record.supervisor, "windows-job-object-v1")
        self.assertTrue(result.record.process_tree_drained)

    # ----------------------------------------------------- creation, security, handles

    def test_job_has_the_exact_security_limits_and_one_private_handle(self):
        job = self.create()
        user, logon = w._token_sids()
        security = w._read_security(job.handle)
        self.assertEqual(security, w.expected_security(user, logon))
        self.assertEqual({ace[3] for ace in security["aces"]}, {logon, "S-1-5-18"})
        self.assertTrue(logon.startswith("S-1-5-5-"))
        self.assertEqual(w._limits(job.handle), w._KILL_ON_JOB_CLOSE)
        self.assertFalse(w._inheritable(job.handle))
        self.assertEqual(w._handle_count(job.handle), 1)

    def test_existing_name_is_never_adopted_and_a_new_name_is_used(self):
        existing = self.create()
        self.assertIsNone(w._Job.create(existing.name))
        self.assertEqual(w._active_processes(existing.handle), 0)
        fresh = w.new_job_name()
        with patch.object(w, "new_job_name", side_effect=[existing.name, fresh]):
            result = self.run_code("pass")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.fields()["JOB_CREATED"]["job_name"], fresh)

    def test_inheritable_or_duplicated_handles_fail_verification(self):
        job = self.create()
        w._api().SetHandleInformation(job.handle, 1, 1)
        with self.assertRaisesRegex(OSError, "inheritable"):
            job.verify()
        w._api().SetHandleInformation(job.handle, 1, 0)
        job.verify()
        second, code = w._open_recorded_job(job.name)
        self.assertEqual(code, 0)
        try:
            with self.assertRaisesRegex(OSError, "Another handle"):
                job.verify()
        finally:
            w._api().CloseHandle(second)
        job.verify()

    def test_changed_limits_fail_verification(self):
        job = self.create()
        limits = w._ExtendedLimits()
        limits.basic.flags = w._KILL_ON_JOB_CLOSE | 0x800
        self.assertTrue(w._api().SetInformationJobObject(job.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        with self.assertRaisesRegex(OSError, "limits"):
            job.verify()

    def test_same_session_can_query_but_not_manage_and_other_sessions_get_nothing(self):
        # The documented limit: the DACL does not separate processes of one session.
        job = self.create()
        handle, code = w._open_recorded_job(job.name)
        self.assertEqual(code, 0)
        w._api().CloseHandle(handle)
        ctypes.set_last_error(0)
        self.assertFalse(w._api().OpenJobObjectW(0x1F003F, False, job.name))
        self.assertEqual(ctypes.get_last_error(), 5)
        with without_logon_session() as reachable:
            self.assertTrue(reachable, "The fixture cannot reach the session namespace at all.")
            result = w._open_recorded_job(job.name)
        self.assertEqual(result, (None, 5))

    def test_child_gets_neither_the_name_nor_a_job_handle(self):
        result = self.run_code("""
            import ctypes, os, sys
            print("LLMBridge.Job" in repr(sys.argv) + repr(dict(os.environ)))
            k = ctypes.WinDLL("kernel32"); n = ctypes.WinDLL("ntdll")
            buffer = ctypes.create_string_buffer(4096); size = ctypes.c_ulong(); jobs = 0
            for value in range(4, 4096, 4):
                if n.NtQueryObject(ctypes.c_void_p(value), 2, buffer, 4096, ctypes.byref(size)) == 0:
                    length = int.from_bytes(buffer.raw[:2], "little")
                    pointer = int.from_bytes(buffer.raw[8:16], "little")
                    jobs += ctypes.wstring_at(pointer, length // 2) == "Job"
            member = ctypes.c_int()
            k.IsProcessInJob(ctypes.c_void_p(-1), None, ctypes.byref(member))
            print(jobs, member.value)
        """)
        self.assertEqual(result.stdout.decode().split(), ["False", "0", "1"], result.stderr)

    # ------------------------------------------------------------- the complete tree

    def test_drain_waits_for_a_grandchild_after_the_root_ended(self):
        result = self.run_code("""
            import subprocess, sys
            inner = "import time; time.sleep(2); open('late', 'w').write('x')"
            middle = f"import subprocess, sys; subprocess.Popen([sys.executable, '-I', '-c', {inner!r}])"
            subprocess.Popen([sys.executable, "-I", "-c", middle], stdin=-3, stdout=-3, stderr=-3)
        """)
        self.assertEqual((result.exit_code, result.process_tree_drained), (0, True))
        self.assertEqual((self.root / "late").read_text(), "x")

    def test_breakaway_is_refused(self):
        # JO-R08: the attempt fails, or no process exists outside the Job. Windows
        # does the latter when an outer job of the caller permits breakaway.
        # A child outside would neither delay the drain nor end with the Job.
        escape = """
            import subprocess, sys
            try:
                subprocess.Popen([sys.executable, "-I", "-c", "import sys, time; time.sleep(2); "
                                  "open(sys.argv[1], 'x').close()", {target!r}],
                                 creationflags=0x01000000, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                print("created")
            except PermissionError:
                print("refused")
            sys.stdout.flush()
            {after}
        """
        waited, ended = self.root / "waited", self.root / "ended"
        result = self.run_code(escape.format(target=str(waited), after="sys.exit(0)"))
        self.assertTrue(result.process_tree_drained)
        self.assertIn(result.stdout.split(), ([b"created"], [b"refused"]))
        self.assertEqual(waited.exists(), result.stdout.split() == [b"created"],
                         "The drain did not wait for the breakaway child.")
        result = self.run_code(escape.format(target=str(ended), after="import time; time.sleep(60)"), timeout=1.5)
        self.assertEqual((result.failure_kind, result.process_tree_drained), ("timeout", True))
        time.sleep(3)
        self.assertFalse(ended.exists(), "A breakaway child survived the end of the Job.")

    def test_timeout_ends_every_process_and_records_the_proof(self):
        started = time.monotonic()
        result = self.run_code("""
            import subprocess, sys, time
            subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"])
            time.sleep(60)
        """, timeout=3)
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual((result.failure_kind, result.process_tree_drained), ("timeout", True))
        self.assertTrue(self.fields()["VERIFY_PROCESS_TREE_DRAINED"]["terminated"])

    def test_termination_request_alone_is_not_a_drain(self):
        with patch.object(w, "_active_processes", return_value=1), patch.object(w, "_DRAIN_GRACE_SECONDS", 0.2):
            result = self.run_code("pass", timeout=0.2)
        self.assertEqual((result.failure_kind, result.process_tree_drained, result.exit_code),
                         ("timeout", False, None))
        self.assertNotIn("VERIFY_PROCESS_TREE_DRAINED", self.fields())

    # --------------------------------------------------- failures and interruptions

    def test_unassignable_job_never_starts_git(self):
        marker = self.root / "ran"

        def close_job(self_, *_args):
            raise OSError(None, "injected", None, 87)
        with patch.object(w.WindowsJobSupervisor, "_create", close_job):
            result = self.run_code(f"open({str(marker)!r}, 'w')")
        self.assertEqual(result.failure_kind, "spawn")
        self.assertIn("NO_PROCESS_LAUNCHED", self.fields())
        self.assertFalse(marker.exists())

    def test_observer_failure_before_any_record_prevents_the_next_step(self):
        for stop in ORDER[:6]:
            with self.subTest(stop):
                self.events = []
                marker = self.root / stop

                def fail(name, _fields, stop=stop):
                    if name == stop:
                        raise RuntimeError("journal unavailable")
                with self.assertRaisesRegex(RuntimeError, "journal unavailable"):
                    self.run_code(f"open({str(marker)!r}, 'w'); import time; time.sleep(60)", observer=fail)
                if stop != "ROOT_RESUMED":
                    self.assertFalse(marker.exists())
                self.assert_job_disappears(self.fields()["JOB_CREATE_INTENT"]["job_name"])

    def crash_bridge(self, stop):
        """Kill a real Bridge process at one record and return its evidence."""
        import json
        journal = self.root / f"{stop}.jsonl"
        launcher = textwrap.dedent(f"""
            import json, os, sys
            sys.path.insert(0, {str(Path(w.__file__).parent)!r})
            import windows_runtime as w
            stream = open({str(journal)!r}, "a", encoding="utf-8")
            def observe(name, fields):
                stream.write(json.dumps([name, fields]) + "\\n"); stream.flush(); os.fsync(stream.fileno())
                if name == {stop!r}:
                    os._exit(9)
            code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
            w.WindowsJobSupervisor().run([sys.executable, "-c", code], cwd=None, env=dict(os.environ),
                                         input_data=None, timeout=60, observer=observe)
        """)
        child = subprocess.run([sys.executable, "-c", launcher], capture_output=True, timeout=60)
        self.assertEqual(child.returncode, 9, child.stderr)
        return dict(json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines())

    def test_bridge_death_ends_the_tree_and_recovery_classifies_it(self):
        for stop, final in (("JOB_CREATED", J.NO_PROCESS_LAUNCHED),
                            ("PROCESS_CREATE_INTENT", J.LAUNCH_OUTCOME_UNKNOWN),
                            ("ROOT_CREATED_SUSPENDED", J.JOB_DRAINED_AFTER_LAUNCH),
                            ("LAUNCH_GATE_CLOSED", J.JOB_DRAINED_AFTER_LAUNCH)):
            with self.subTest(stop):
                evidence = self.crash_bridge(stop)
                deadline = time.monotonic() + 20
                while (status := classify_job(evidence)) in {
                        J.JOB_ACTIVE, J.JOB_DRAINED, J.JOB_DRAIN_UNPROVEN}:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                self.assertEqual(status, final)

    def test_a_living_descendant_is_never_reported_as_ended(self):
        """A real orphan in a real Job whose recorded name is gone."""
        ready = self.root / "ready"
        seen = []

        def inspect(name, fields):
            if name != "LAUNCH_GATE_CLOSED":
                return
            deadline = time.monotonic() + 30
            while not ready.exists():
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
            with patch.object(w, "_open_recorded_job", return_value=(None, 2)):
                evidence = dict(self.events)
                root = evidence["ROOT_CREATED_SUSPENDED"]
                while w._root_running(int(root["pid"]), str(root["creation_time"])):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                seen.append(recorded_completion(evidence))
        child = f"import time; open({str(ready)!r}, 'w').close(); time.sleep(8)"
        self.run_code("import subprocess, sys; subprocess.Popen([sys.executable, '-c', "
                      f"{child!r}], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
                      "stderr=subprocess.DEVNULL)", observer=inspect)
        self.assertEqual(seen, ["UNKNOWN"])

    def test_recovery_sees_a_live_job_as_active_and_a_changed_one_as_unknown(self):
        seen = []

        def inspect(name, _fields):
            if name == "LAUNCH_GATE_CLOSED":
                evidence = dict(self.events)
                seen.append((classify_job(evidence), recorded_completion(evidence)))
                evidence["JOB_CREATED"] = evidence["JOB_CREATED"] | {"security_sha256": "0"}
                seen.append((classify_job(evidence), recorded_completion(evidence)))
        self.run_code("import time; time.sleep(1)", observer=inspect)
        self.assertEqual(seen, [(J.JOB_ACTIVE, "ACTIVE"), (J.JOB_OWNERSHIP_UNKNOWN, "UNKNOWN")])


class without_logon_session:
    """Impersonate this user without the logon-session SID, like another session.

    Yields whether an object that grants the user itself is still reachable, so an
    access failure cannot come from the namespace.
    """

    def __enter__(self):
        from ctypes import wintypes
        self.security = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateEventW.restype = kernel.OpenEventW.restype = wintypes.HANDLE
        kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        user, logon = w._token_sids()

        class SidAndAttributes(ctypes.Structure):
            _fields_ = [("sid", ctypes.c_void_p), ("attributes", wintypes.DWORD)]

        api, token, sid = w._api(), wintypes.HANDLE(), ctypes.c_void_p()
        convert = self.security.ConvertStringSidToSidW
        convert.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
        assert convert(logon, ctypes.byref(sid))
        assert api.OpenProcessToken(api.GetCurrentProcess(), 0xF01FF, ctypes.byref(token))
        restricted = wintypes.HANDLE()
        create = self.security.CreateRestrictedToken
        create.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                           ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.HANDLE)]
        disabled = SidAndAttributes(sid, 0)
        if not create(token, 0, 1, ctypes.byref(disabled), 0, None, 0, None, ctypes.byref(restricted)):
            raise ctypes.WinError(ctypes.get_last_error())
        descriptor = ctypes.c_void_p()
        assert api.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            f"D:P(A;;GA;;;{user})", 1, ctypes.byref(descriptor), None)
        attributes = w._SecurityAttributes(ctypes.sizeof(w._SecurityAttributes), descriptor, False)
        name = "Local\\LLMBridge.Test." + os.urandom(8).hex()
        self.event = kernel.CreateEventW(ctypes.byref(attributes), True, False, name)
        assert self.event
        self.security.ImpersonateLoggedOnUser.argtypes = [wintypes.HANDLE]
        if not self.security.ImpersonateLoggedOnUser(restricted):
            raise ctypes.WinError(ctypes.get_last_error())
        opened = kernel.OpenEventW(0x100000, False, name)
        if opened:
            api.CloseHandle(opened)
        return bool(opened)

    def __exit__(self, *_error):
        self.security.RevertToSelf()
        w._api().CloseHandle(self.event)


if __name__ == "__main__":
    unittest.main()
