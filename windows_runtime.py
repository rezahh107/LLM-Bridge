"""Windows process-tree containment with one private Job Object per operation.

The root is created suspended inside the Job, checked, and only then resumed.
Every lifecycle record is delivered to the observer before the next sensitive
call. There is no fallback that starts a process without containment.

The Job's DACL separates logon sessions, not processes of one session. A
malicious process with the same user identity is outside the threat model.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from enum import Enum
import hashlib
import json
import os
import secrets
import subprocess
import threading
import time

JOB_PREFIX = "Local\\LLMBridge.Job."
SECURITY_POLICY_ID = "llm-bridge-job-security-v1"
_KILL_ON_JOB_CLOSE = 0x2000
_BREAKAWAY = 0x800 | 0x1000
_JOB_QUERY, _SYNCHRONIZE, _READ_CONTROL = 0x4, 0x100000, 0x20000
_SESSION_ACCESS = _JOB_QUERY | _SYNCHRONIZE | _READ_CONTROL
_JOB_ALL_ACCESS = 0x1F003F
_DRAIN_GRACE_SECONDS = 15.0
_VANISHED_JOB_SECONDS = 2.0
_NAME_ATTEMPTS = 8
_ERROR_FILE_NOT_FOUND, _ERROR_ACCESS_DENIED, _ERROR_ALREADY_EXISTS = 2, 5, 183


class JobStatus(str, Enum):
    NO_PROCESS_LAUNCHED = "NO_PROCESS_LAUNCHED"
    JOB_DRAINED_AFTER_LAUNCH = "JOB_DRAINED_AFTER_LAUNCH"
    LAUNCH_OUTCOME_UNKNOWN = "LAUNCH_OUTCOME_UNKNOWN"
    JOB_ACTIVE = "JOB_ACTIVE"
    JOB_DRAINED = "JOB_DRAINED"
    JOB_ACCESS_UNKNOWN = "JOB_ACCESS_UNKNOWN"
    JOB_OWNERSHIP_UNKNOWN = "JOB_OWNERSHIP_UNKNOWN"
    JOB_DRAIN_UNPROVEN = "JOB_DRAIN_UNPROVEN"  # The Job has no name left, but a process may.


class ContainmentUnavailable(OSError):
    """The Job Object could not be created or verified exactly as required."""


# ----------------------------------------------------------------- native interface


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL)]


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", wintypes.DWORD),
        ("min_working_set", ctypes.c_size_t), ("max_working_set", ctypes.c_size_t),
        ("active_limit", wintypes.DWORD), ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicLimits), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]


class _Accounting(ctypes.Structure):
    _fields_ = [
        ("user_time", ctypes.c_int64), ("kernel_time", ctypes.c_int64),
        ("period_user", ctypes.c_int64), ("period_kernel", ctypes.c_int64),
        ("page_faults", wintypes.DWORD), ("total", wintypes.DWORD),
        ("active", wintypes.DWORD), ("terminated", wintypes.DWORD)]


class _StartupInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("reserved", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR),
        ("title", wintypes.LPWSTR), ("x", wintypes.DWORD), ("y", wintypes.DWORD),
        ("width", wintypes.DWORD), ("height", wintypes.DWORD), ("columns", wintypes.DWORD),
        ("rows", wintypes.DWORD), ("fill", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("show", wintypes.WORD), ("reserved_size", wintypes.WORD), ("reserved_data", ctypes.c_void_p),
        ("stdin", wintypes.HANDLE), ("stdout", wintypes.HANDLE), ("stderr", wintypes.HANDLE)]


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [("info", _StartupInfo), ("attributes", ctypes.c_void_p)]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE),
                ("pid", wintypes.DWORD), ("tid", wintypes.DWORD)]


class _ObjectInformation(ctypes.Structure):
    _fields_ = [("attributes", ctypes.c_uint32), ("access", ctypes.c_uint32),
                ("handles", ctypes.c_uint32), ("pointers", ctypes.c_uint32),
                ("reserved", ctypes.c_uint32 * 10)]


class _AceHeader(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint8), ("flags", ctypes.c_uint8), ("size", ctypes.c_uint16),
                ("mask", ctypes.c_uint32)]  # The SID of an allow ACE follows directly.


class _ProcessEntry(ctypes.Structure):
    """The head of SYSTEM_PROCESS_INFORMATION, up to the parent's process ID."""

    _fields_ = [("next", ctypes.c_uint32), ("threads", ctypes.c_uint32), ("reserved", ctypes.c_uint64 * 3),
                ("created", ctypes.c_int64), ("times", ctypes.c_int64 * 2),
                ("name_length", ctypes.c_uint16 * 2), ("name", ctypes.c_void_p), ("priority", ctypes.c_long),
                ("pid", ctypes.c_size_t), ("parent", ctypes.c_size_t)]


class _Api:
    """Typed Win32 entry points; created on first use on Windows only."""

    def __init__(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        security = ctypes.WinDLL("advapi32", use_last_error=True)
        native = ctypes.WinDLL("ntdll")
        handle, dword, boolean, pointer = (
            wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.c_void_p)

        def bind(library, name, result, *arguments):
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments
            setattr(self, name, function)

        bind(kernel, "CreateJobObjectW", handle, pointer, wintypes.LPCWSTR)
        bind(kernel, "OpenJobObjectW", handle, dword, boolean, wintypes.LPCWSTR)
        bind(kernel, "SetInformationJobObject", boolean, handle, ctypes.c_int, pointer, dword)
        bind(kernel, "QueryInformationJobObject", boolean, handle, ctypes.c_int, pointer, dword, pointer)
        bind(kernel, "TerminateJobObject", boolean, handle, wintypes.UINT)
        bind(kernel, "IsProcessInJob", boolean, handle, handle, ctypes.POINTER(wintypes.BOOL))
        bind(kernel, "CloseHandle", boolean, handle)
        bind(kernel, "GetHandleInformation", boolean, handle, ctypes.POINTER(dword))
        bind(kernel, "SetHandleInformation", boolean, handle, dword, dword)
        bind(kernel, "InitializeProcThreadAttributeList", boolean, pointer, dword, dword,
             ctypes.POINTER(ctypes.c_size_t))
        bind(kernel, "UpdateProcThreadAttribute", boolean, pointer, dword, ctypes.c_size_t, pointer,
             ctypes.c_size_t, pointer, pointer)
        bind(kernel, "DeleteProcThreadAttributeList", None, pointer)
        bind(kernel, "CreateProcessW", boolean, wintypes.LPCWSTR, wintypes.LPWSTR, pointer, pointer,
             boolean, dword, pointer, wintypes.LPCWSTR, pointer, ctypes.POINTER(_ProcessInformation))
        bind(kernel, "ResumeThread", dword, handle)
        bind(kernel, "WaitForSingleObject", dword, handle, dword)
        bind(kernel, "GetExitCodeProcess", boolean, handle, ctypes.POINTER(dword))
        bind(kernel, "TerminateProcess", boolean, handle, wintypes.UINT)
        bind(kernel, "GetProcessTimes", boolean, handle, *[ctypes.POINTER(wintypes.FILETIME)] * 4)
        bind(kernel, "GetCurrentProcess", handle)
        bind(kernel, "OpenProcess", handle, dword, boolean, dword)
        bind(kernel, "LocalFree", pointer, pointer)
        bind(security, "OpenProcessToken", boolean, handle, dword, ctypes.POINTER(handle))
        bind(security, "GetTokenInformation", boolean, handle, ctypes.c_int, pointer, dword,
             ctypes.POINTER(dword))
        bind(security, "ConvertSidToStringSidW", boolean, pointer, ctypes.POINTER(pointer))
        bind(security, "ConvertStringSecurityDescriptorToSecurityDescriptorW", boolean,
             wintypes.LPCWSTR, dword, ctypes.POINTER(pointer), pointer)
        bind(security, "GetSecurityInfo", dword, handle, ctypes.c_int, dword, ctypes.POINTER(pointer),
             pointer, ctypes.POINTER(pointer), pointer, ctypes.POINTER(pointer))
        bind(security, "GetAce", boolean, pointer, dword, ctypes.POINTER(pointer))
        bind(kernel, "GetTickCount64", ctypes.c_uint64)
        bind(native, "NtQuerySystemInformation", ctypes.c_long, ctypes.c_int, pointer, ctypes.c_ulong,
             ctypes.POINTER(ctypes.c_ulong))
        bind(native, "NtQueryObject", ctypes.c_long, handle, ctypes.c_int, pointer, ctypes.c_ulong, pointer)


_api_instance: _Api | None = None


def _api() -> _Api:
    global _api_instance
    if _api_instance is None:
        if os.name != "nt":
            raise ContainmentUnavailable("Job Objects require Windows.")
        _api_instance = _Api()
    return _api_instance


def _fail(step: str, code: int | None = None) -> None:
    code = ctypes.get_last_error() if code is None else code
    raise ContainmentUnavailable(None, f"{step} failed.", None, code)


# ---------------------------------------------------------------------- Job security


def _sid_text(sid) -> str:
    text = ctypes.c_void_p()
    if not _api().ConvertSidToStringSidW(sid, ctypes.byref(text)):
        _fail("ConvertSidToStringSidW")
    try:
        return ctypes.wstring_at(text.value)
    finally:
        _api().LocalFree(text)


def _token_sids() -> tuple[str, str]:
    """Return the current user SID and the SID of this logon session."""
    api, token = _api(), wintypes.HANDLE()
    if not api.OpenProcessToken(api.GetCurrentProcess(), 0x8, ctypes.byref(token)):
        _fail("OpenProcessToken")

    def query(kind: int):
        needed = wintypes.DWORD()
        api.GetTokenInformation(token, kind, None, 0, ctypes.byref(needed))
        buffer = ctypes.create_string_buffer(max(needed.value, 1))
        if not api.GetTokenInformation(token, kind, buffer, needed, ctypes.byref(needed)):
            _fail("GetTokenInformation")
        return buffer

    try:
        user = query(1)  # TOKEN_USER begins with the SID pointer.
        logon = query(28)  # TOKEN_GROUPS: count, then aligned SID pointers.
        if ctypes.cast(logon, ctypes.POINTER(wintypes.DWORD))[0] != 1:
            raise ContainmentUnavailable("The process token has no single logon session.")
        return (_sid_text(ctypes.cast(user, ctypes.POINTER(ctypes.c_void_p))[0]),
                _sid_text(ctypes.cast(logon, ctypes.POINTER(ctypes.c_void_p))[1]))
    finally:
        api.CloseHandle(token)


def expected_security(user: str, logon: str) -> dict[str, object]:
    return {"owner": user, "aces": sorted([
        [0, 0, _SESSION_ACCESS, logon], [0, 0, _JOB_ALL_ACCESS, "S-1-5-18"]])}


def security_fingerprint(security: dict[str, object]) -> str:
    return hashlib.sha256(json.dumps(
        [SECURITY_POLICY_ID, security], sort_keys=True).encode("utf-8")).hexdigest()


def _read_security(job) -> dict[str, object]:
    """Read the owner and every ACE from the actual object."""
    api = _api()
    owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    code = api.GetSecurityInfo(job, 6, 0x1 | 0x4, ctypes.byref(owner), None, ctypes.byref(dacl), None,
                               ctypes.byref(descriptor))
    if code:
        _fail("GetSecurityInfo", code)
    try:
        if not owner.value or not dacl.value:
            return {"owner": _sid_text(owner) if owner.value else "", "aces": None}
        # ACL header: revision, padding, size (WORD), ACE count (WORD).
        count = ctypes.cast(dacl, ctypes.POINTER(ctypes.c_uint16))[2]
        aces = []
        for index in range(count):
            entry = ctypes.c_void_p()
            if not api.GetAce(dacl, index, ctypes.byref(entry)):
                _fail("GetAce")
            header = ctypes.cast(entry, ctypes.POINTER(_AceHeader))[0]
            aces.append([header.type, header.flags, header.mask,
                         _sid_text(entry.value + ctypes.sizeof(_AceHeader))])
        return {"owner": _sid_text(owner), "aces": sorted(aces)}
    finally:
        api.LocalFree(descriptor)


def _limits(job) -> int:
    limits = _ExtendedLimits()
    if not _api().QueryInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits), None):
        _fail("QueryInformationJobObject")
    return limits.basic.flags


def _limits_valid(flags: int) -> bool:
    return bool(flags & _KILL_ON_JOB_CLOSE) and not flags & _BREAKAWAY


def _active_processes(job) -> int:
    accounting = _Accounting()
    if not _api().QueryInformationJobObject(
            job, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None):
        _fail("QueryInformationJobObject")
    return accounting.active


def _handle_count(job) -> int:
    information = _ObjectInformation()
    status = _api().NtQueryObject(job, 0, ctypes.byref(information), ctypes.sizeof(information), None)
    if status != 0:
        raise ContainmentUnavailable(f"NtQueryObject failed with 0x{status & 0xFFFFFFFF:08x}.")
    return information.handles


def _inheritable(handle) -> bool:
    flags = wintypes.DWORD()
    if not _api().GetHandleInformation(handle, ctypes.byref(flags)):
        _fail("GetHandleInformation")
    return bool(flags.value & 1)


def new_job_name() -> str:
    return JOB_PREFIX + secrets.token_hex(32)


class _Job:
    """The single operational handle to one freshly created Job."""

    def __init__(self, name: str, handle, security: dict[str, object]):
        self.name = name
        self.handle = handle
        self.security = security

    @classmethod
    def create(cls, name: str) -> "_Job | None":
        """Create the named Job. None means that the name already exists."""
        api = _api()
        user, logon = _token_sids()
        descriptor = ctypes.c_void_p()
        text = f"O:{user}D:P(A;;0x{_SESSION_ACCESS:x};;;{logon})(A;;0x{_JOB_ALL_ACCESS:x};;;SY)"
        if not api.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                text, 1, ctypes.byref(descriptor), None):
            _fail("ConvertStringSecurityDescriptorToSecurityDescriptorW")
        try:
            attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
            ctypes.set_last_error(0)
            handle = api.CreateJobObjectW(ctypes.byref(attributes), name)
            code = ctypes.get_last_error()
        finally:
            api.LocalFree(descriptor)
        if code == _ERROR_ALREADY_EXISTS or not handle and code == _ERROR_ACCESS_DENIED:
            if handle:
                api.CloseHandle(handle)
            return None
        if not handle:
            _fail("CreateJobObjectW", code)
        job = cls(name, handle, expected_security(user, logon))
        try:
            if not api.SetHandleInformation(handle, 1, 0):
                _fail("SetHandleInformation")
            limits = _ExtendedLimits()
            limits.basic.flags = _KILL_ON_JOB_CLOSE
            if not api.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                _fail("SetInformationJobObject")
            job.verify()
        except BaseException:
            job.close()
            raise
        return job

    def verify(self) -> None:
        """Confirm security, limits and handle policy on this exact handle."""
        if _inheritable(self.handle):
            raise ContainmentUnavailable("The Job handle is inheritable.")
        if _read_security(self.handle) != self.security:
            raise ContainmentUnavailable("The Job security descriptor differs from the policy.")
        if not _limits_valid(_limits(self.handle)):
            raise ContainmentUnavailable("The Job limits differ from the policy.")
        # Diagnostic tools may hold a handle for a moment; a lasting one is a violation.
        deadline = time.monotonic() + 2
        while _handle_count(self.handle) != 1:
            if time.monotonic() > deadline:
                raise ContainmentUnavailable("Another handle to the Job exists.")
            time.sleep(0.02)

    def close(self) -> None:
        if self.handle:
            _api().CloseHandle(self.handle)
            self.handle = None


# ----------------------------------------------------------------------- supervision


def _environment_block(env) -> ctypes.Array:
    for key, value in env.items():
        if not key or "=" in key[1:] or "\0" in key or "\0" in value:
            raise ValueError("Invalid process environment.")
    text = "\0".join(f"{k}={v}" for k, v in sorted(env.items(), key=lambda i: i[0].upper())) + "\0\0"
    return ctypes.create_unicode_buffer(text, len(text))


def _creation_time(process) -> str:
    times = [wintypes.FILETIME() for _ in range(4)]
    if not _api().GetProcessTimes(process, *map(ctypes.byref, times)):
        _fail("GetProcessTimes")
    return str(times[0].dwHighDateTime << 32 | times[0].dwLowDateTime)


class WindowsJobSupervisor:
    """Run one process whose complete tree is contained in one private Job."""

    name = "windows-job-object-v1"

    def run(self, argv, *, cwd, env, input_data, timeout, observer=None):
        from git_runtime import ProcessIdentity, SpawnResult, utc_now

        started = utc_now()
        evidence: list[tuple[str, tuple[tuple[str, object], ...]]] = []

        def record(name: str, **fields: object) -> None:
            if observer is not None:
                observer(name, dict(fields))  # Durable before the next sensitive step.
            # The Job name belongs only in the private journal, not in reports.
            public = {k: v for k, v in fields.items() if k != "job_name"}
            evidence.append((name, tuple(sorted(public.items()))))

        def failed(kind: str, error_type: str, *, drained: bool | None = None, identity=None):
            return SpawnResult(
                b"", b"", None, identity, started, utc_now(), kind, error_type,
                supervisor=self.name, process_tree_drained=drained, containment_records=tuple(evidence))

        job = process = None
        streams = None
        try:
            for _ in range(_NAME_ATTEMPTS):
                name = new_job_name()
                record("JOB_CREATE_INTENT", supervisor=self.name, job_name=name,
                       security_policy_id=SECURITY_POLICY_ID)
                try:
                    job = _Job.create(name)
                except OSError as error:
                    record("NO_PROCESS_LAUNCHED", reason="job-create-failed")
                    return failed("supervision", type(error).__name__)
                if job is not None:
                    break
            else:
                record("NO_PROCESS_LAUNCHED", reason="job-name-collision")
                return failed("supervision", "ContainmentUnavailable")
            job_id = hashlib.sha256(name.encode("ascii")).hexdigest()
            record("JOB_CREATED", job_name=name, job_id=job_id, limits=_KILL_ON_JOB_CLOSE,
                   security_sha256=security_fingerprint(job.security), created_at=utc_now())

            streams = _Streams(input_data)
            command = subprocess.list2cmdline(argv)
            record("PROCESS_CREATE_INTENT", executable=str(argv[0]), job_id=job_id,
                   command_sha256=hashlib.sha256(command.encode("utf-8", "surrogatepass")).hexdigest())
            try:
                process = self._create(job, streams, str(argv[0]), command, cwd, env)
            except (OSError, ValueError) as error:
                record("NO_PROCESS_LAUNCHED", reason="create-process-failed",
                       winerror=getattr(error, "winerror", None))
                return failed("spawn", type(error).__name__)
            streams.started()
            deadline = time.monotonic() + timeout

            member = wintypes.BOOL()
            if not _api().IsProcessInJob(process.process, job.handle, ctypes.byref(member)) or not member:
                # Still suspended, so ending the root ends everything that exists.
                _api().TerminateProcess(process.process, 1)
                _api().WaitForSingleObject(process.process, 10_000)
                return failed("supervision", "JobMembershipMissing")
            created = _creation_time(process.process)
            identity = ProcessIdentity(process.pid, "win32", started, created,
                                       "windows-process-creation-filetime")
            record("ROOT_CREATED_SUSPENDED", pid=process.pid, creation_time=created,
                   thread_id=process.tid, job_id=job_id, job_member=True)
            record("ROOT_RESUME_INTENT", pid=process.pid, creation_time=created)
            if _api().ResumeThread(process.thread) != 1:
                _api().TerminateJobObject(job.handle, 1)
                self._wait_drained(job, time.monotonic() + _DRAIN_GRACE_SECONDS)
                return failed("supervision", "ResumeFailed", identity=identity)
            record("ROOT_RESUMED", pid=process.pid)
            _api().CloseHandle(process.thread)
            process.thread = None
            record("LAUNCH_GATE_CLOSED", job_id=job_id)

            kind = None
            drained = self._wait_drained(job, deadline, process.process)
            if not drained:
                kind = "timeout"
                _api().TerminateJobObject(job.handle, 1)  # A request, not proof of an end.
                drained = self._wait_drained(job, time.monotonic() + _DRAIN_GRACE_SECONDS, process.process)
            exit_code = None
            if drained:
                code = wintypes.DWORD()
                if (not _api().GetExitCodeProcess(process.process, ctypes.byref(code))
                        or _creation_time(process.process) != created):
                    drained = False
                else:
                    exit_code = code.value
                    try:
                        job.verify()
                        active = _active_processes(job.handle)
                    except OSError:
                        drained = False
                    else:
                        drained = active == 0
            if drained:
                record("VERIFY_PROCESS_TREE_DRAINED", job_id=job_id, active_processes=0,
                       root_exit_code=exit_code, terminated=kind is not None,
                       security_sha256=security_fingerprint(job.security))
            stdout, stderr, complete = streams.finish()
            return SpawnResult(
                stdout, stderr, exit_code if drained else None, identity, started, utc_now(),
                kind or (None if drained else "supervision"), None if drained else "DrainNotProven",
                drained, complete, supervisor=self.name, process_tree_drained=drained,
                containment_records=tuple(evidence))
        finally:
            if process is not None:
                for handle in (process.thread, process.process):
                    if handle:
                        _api().CloseHandle(handle)
            if job is not None:
                try:
                    if _active_processes(job.handle):
                        _api().TerminateJobObject(job.handle, 1)
                        self._wait_drained(job, time.monotonic() + _DRAIN_GRACE_SECONDS)
                finally:
                    job.close()
            if streams is not None:
                streams.close()

    @staticmethod
    def _create(job: _Job, streams: "_Streams", executable: str, command: str, cwd, env
                ) -> _ProcessInformation:
        api = _api()
        size = ctypes.c_size_t()
        api.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        if not api.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size)):
            _fail("InitializeProcThreadAttributeList")
        try:
            jobs = (wintypes.HANDLE * 1)(job.handle)
            handles = (wintypes.HANDLE * 3)(*streams.child_handles)
            for kind, value in ((0x0002000D, jobs), (0x00020002, handles)):  # JOB_LIST, HANDLE_LIST
                if not api.UpdateProcThreadAttribute(
                        attributes, 0, kind, value, ctypes.sizeof(value), None, None):
                    _fail("UpdateProcThreadAttribute")
            startup = _StartupInfoEx()
            startup.info.size = ctypes.sizeof(startup)
            startup.info.flags = 0x100  # STARTF_USESTDHANDLES
            startup.info.stdin, startup.info.stdout, startup.info.stderr = streams.child_handles
            startup.attributes = ctypes.cast(attributes, ctypes.c_void_p)
            result = _ProcessInformation()
            # CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW
            if not api.CreateProcessW(
                    executable, ctypes.create_unicode_buffer(command), None, None, True,
                    0x4 | 0x400 | 0x80000 | 0x8000000, _environment_block(env),
                    str(cwd) if cwd is not None else None, ctypes.byref(startup), ctypes.byref(result)):
                _fail("CreateProcessW")
            return result
        finally:
            api.DeleteProcThreadAttributeList(attributes)

    @staticmethod
    def _wait_drained(job: _Job, deadline: float, root=None) -> bool:
        """Wait for the root's end and for zero active processes in this Job."""
        delay = 1
        while True:
            root_ended = root is None or _api().WaitForSingleObject(root, 0) == 0
            if root_ended and _active_processes(job.handle) == 0:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            if not root_ended:
                _api().WaitForSingleObject(root, max(1, min(100, int(remaining * 1000))))
            else:
                time.sleep(min(delay, max(remaining * 1000, 1)) / 1000)
                delay = min(delay * 2, 50)


class _Streams:
    """Pipes whose child ends are inherited only through the explicit handle list."""

    def __init__(self, input_data: bytes | None):
        import msvcrt
        self.input_data = input_data
        self.child: list[int] = []
        self.parent: list[int] = []
        self.output: list[list[bytes]] = [[], []]
        self.threads: list[threading.Thread] = []
        try:
            if input_data is None:
                self.child.append(os.open(os.devnull, os.O_RDONLY | os.O_BINARY))
            else:
                reader, writer = os.pipe()
                self.child.append(reader)
                self.parent.append(writer)
            for _ in range(2):
                reader, writer = os.pipe()
                self.child.append(writer)
                self.parent.append(reader)
            self.child_handles = [msvcrt.get_osfhandle(fd) for fd in self.child]
            for handle in self.child_handles:
                os.set_handle_inheritable(handle, True)
        except BaseException:
            self.close()
            raise

    def started(self) -> None:
        for fd in self.child:
            os.close(fd)
        self.child = []
        if self.input_data is not None:
            self._start(self._write, self.parent[0])
        for index, fd in enumerate(self.parent[-2:]):
            self._start(self._read, fd, self.output[index])

    def _start(self, target, *args) -> None:
        thread = threading.Thread(target=target, args=args, daemon=True)
        self.threads.append(thread)
        thread.start()

    def _write(self, fd: int) -> None:
        view = memoryview(self.input_data)
        try:
            while view:
                view = view[os.write(fd, view[:65536]):]
        except OSError:
            pass  # The process ended without reading everything.
        finally:
            self.parent.remove(fd)
            os.close(fd)

    @staticmethod
    def _read(fd: int, output: list[bytes]) -> None:
        try:
            while data := os.read(fd, 65536):
                output.append(data)
        except OSError:
            pass

    def finish(self) -> tuple[bytes, bytes, bool]:
        deadline = time.monotonic() + 10
        for thread in self.threads:
            thread.join(max(deadline - time.monotonic(), 0))
        complete = not any(thread.is_alive() for thread in self.threads)
        return b"".join(self.output[0]), b"".join(self.output[1]), complete

    def close(self) -> None:
        if any(thread.is_alive() for thread in self.threads):
            return  # Closing a descriptor under a blocked thread could reuse its number.
        for fd in self.child + self.parent:
            try:
                os.close(fd)
            except OSError:
                pass
        self.child, self.parent = [], []


# -------------------------------------------------------------------------- recovery


def _open_recorded_job(name: str) -> tuple[object | None, int]:
    """Open for inspection only. Returns the handle, or None with the error code."""
    ctypes.set_last_error(0)
    handle = _api().OpenJobObjectW(_SESSION_ACCESS, False, name)
    return (handle, 0) if handle else (None, ctypes.get_last_error())


def _root_running(pid: int, creation_time: str) -> bool:
    """Check whether exactly the recorded root still runs, not a reused PID."""
    # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, always granted for the own user.
    handle = _api().OpenProcess(_SYNCHRONIZE | 0x1000, False, pid)
    if not handle:
        return False
    try:
        return (_api().WaitForSingleObject(handle, 0) != 0
                and _creation_time(handle) == creation_time)
    finally:
        _api().CloseHandle(handle)


def _process_table() -> dict[int, tuple[int, int]]:
    """Return every running process as PID -> (parent PID, creation time)."""
    size = 1 << 20
    while True:
        buffer, needed = ctypes.create_string_buffer(size), ctypes.c_ulong()
        status = _api().NtQuerySystemInformation(5, buffer, size, ctypes.byref(needed)) & 0xFFFFFFFF
        if status == 0:
            break
        if status != 0xC0000004 or size >= 1 << 28:  # STATUS_INFO_LENGTH_MISMATCH
            raise ContainmentUnavailable("The process table cannot be read.")
        size *= 2
    table, offset = {}, 0
    while True:
        entry = _ProcessEntry.from_buffer(buffer, offset)
        table[entry.pid] = (entry.parent, entry.created)
        if not entry.next:
            break
        offset += entry.next
    # The layout is not a documented promise, so prove it with a known process.
    if table.get(os.getpid(), (0, 0))[1] != int(_creation_time(_api().GetCurrentProcess())):
        raise ContainmentUnavailable("The process table has an unexpected layout.")
    return table


def _in_job(pid: int, creation_time: int) -> bool:
    """Check whether this process of the own user runs in any Job. The recorded Job has no name."""
    handle = _api().OpenProcess(_SYNCHRONIZE | 0x1000, False, pid)
    if not handle:
        return False  # Ended, or another user's: Bridge's tree runs as the own user.
    try:
        inside = wintypes.BOOL()
        if _api().WaitForSingleObject(handle, 0) == 0 or int(_creation_time(handle)) != creation_time:
            return False
        return not _api().IsProcessInJob(handle, None, ctypes.byref(inside)) or bool(inside.value)
    finally:
        _api().CloseHandle(handle)


def possible_members(table: dict[int, tuple[int, int]], root_created: int) -> set[int]:
    """Return the processes that ancestry cannot exclude from a vanished Job.

    A Job without breakaway holds only its root's descendants, all younger than
    the root. A process whose living parent is outside the Job is outside too. An
    orphan stays possible, because its parent may have been a member.
    """
    possible = {pid for pid, (_, created) in table.items() if created >= root_created}
    while True:
        outside = {pid for pid in possible for parent, created in (table[pid],)
                   if parent in table and parent not in possible and table[parent][1] <= created}
        if not outside:
            return possible
        possible -= outside


def _boot_time() -> int:
    """The boot time in FILETIME units, from the current clock."""
    return time.time_ns() // 100 + 116444736000000000 - _api().GetTickCount64() * 10_000


def _vanished_job(root: dict[str, object]) -> JobStatus:
    """Decide whether the tree of a Job without a name has really ended.

    The name disappears with the last handle, a moment before the kill has ended
    every process. The Job's own counter cannot be asked any more, and the end of
    the root says nothing about its descendants.
    """
    created = int(root["creation_time"])
    deadline = time.monotonic() + _VANISHED_JOB_SECONDS
    while True:
        try:
            if _root_running(int(root["pid"]), str(created)):
                status = JobStatus.JOB_ACTIVE
            else:
                table = _process_table()
                # PID 4 is the kernel. Both clocks must agree that Windows restarted.
                if created < table.get(4, (0, 0))[1] and created < _boot_time():
                    return JobStatus.JOB_DRAINED_AFTER_LAUNCH
                if not any(_in_job(pid, table[pid][1]) for pid in possible_members(table, created)):
                    return JobStatus.JOB_DRAINED_AFTER_LAUNCH
                status = JobStatus.JOB_DRAIN_UNPROVEN
        except OSError:
            status = JobStatus.JOB_DRAIN_UNPROVEN
        if time.monotonic() >= deadline:
            return status
        time.sleep(0.05)


def _inspect_job(handle) -> tuple[str, int, int]:
    return security_fingerprint(_read_security(handle)), _limits(handle), _active_processes(handle)


def classify_job(records: dict[str, dict[str, object]]) -> JobStatus:
    """Apply the recovery decision table to durable records and the actual Job."""
    name = str(records["JOB_CREATE_INTENT"]["job_name"])
    handle, code = _open_recorded_job(name)
    if handle is None:
        if code == _ERROR_ACCESS_DENIED:
            return JobStatus.JOB_ACCESS_UNKNOWN  # Never the same as "not found".
        if code != _ERROR_FILE_NOT_FOUND:
            return JobStatus.JOB_OWNERSHIP_UNKNOWN
        if "PROCESS_CREATE_INTENT" not in records:
            return JobStatus.NO_PROCESS_LAUNCHED
        root = records.get("ROOT_CREATED_SUSPENDED")
        if root is None:
            return JobStatus.LAUNCH_OUTCOME_UNKNOWN
        return _vanished_job(root)
    try:
        created = records.get("JOB_CREATED")
        security, limits, active = _inspect_job(handle)
        if (created is None or created["job_name"] != name or security != created["security_sha256"]
                or limits != created["limits"] or not _limits_valid(limits)):
            return JobStatus.JOB_OWNERSHIP_UNKNOWN
        return JobStatus.JOB_ACTIVE if active else JobStatus.JOB_DRAINED
    except OSError:
        return JobStatus.JOB_OWNERSHIP_UNKNOWN
    finally:
        _api().CloseHandle(handle)


def recorded_completion(records: dict[str, dict[str, object]]) -> str:
    """Classify a recorded operation after a restart: ENDED, ACTIVE or UNKNOWN.

    ENDED speaks only about processes. Without a durable outcome the operation's
    result stays untrusted, whatever this function returns.
    """
    if ("JOB_CREATE_INTENT" not in records or "NO_PROCESS_LAUNCHED" in records
            or "VERIFY_PROCESS_TREE_DRAINED" in records):
        return "ENDED"
    status = classify_job(records)
    if status is JobStatus.JOB_ACTIVE:
        return "ACTIVE"
    if status in {JobStatus.JOB_ACCESS_UNKNOWN, JobStatus.JOB_OWNERSHIP_UNKNOWN,
                  JobStatus.JOB_DRAIN_UNPROVEN}:
        return "UNKNOWN"
    return "ENDED"
