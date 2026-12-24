"""Linux process-tree containment for Bridge-controlled Git operations.

A Git root process can exit while a descendant still writes to the object
database, index or a lock file, so root exit is never treated as completion.
Every contained operation runs under a short-lived helper that is a Linux child
subreaper: every orphaned descendant is reparented to the helper, and the helper
reports a drained tree only after the kernel answers ECHILD, that is, when no
descendant of any generation is left to wait for.

The helper is this file, executed with ``python -I``. It holds the root process
in a pre-exec gate, so the caller can persist evidence before any Git code runs.
"""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import secrets
import select
import signal
import socket
import subprocess
import sys
import time

_PR_SET_PDEATHSIG = 1
_PR_SET_CHILD_SUBREAPER = 36
_PR_GET_CHILD_SUBREAPER = 37
_HANDSHAKE_SECONDS = 15.0
_DRAIN_GRACE_SECONDS = 10.0
_MAX_MESSAGE = 32 * 1024 * 1024
CONTAINMENT_VARIABLE = "LLM_BRIDGE_CONTAINMENT"


def _send(channel: socket.socket, message: dict[str, object]) -> None:
    channel.sendall(json.dumps(message).encode("utf-8", "surrogatepass") + b"\n")


class _Lines:
    """Newline-delimited JSON messages from one connected socket."""

    def __init__(self, channel: socket.socket):
        self.channel = channel
        self.pending = b""

    def read(self) -> dict[str, object] | None:
        while b"\n" not in self.pending:
            if len(self.pending) > _MAX_MESSAGE:
                raise OSError("Supervision message exceeds its bound.")
            chunk = self.channel.recv(65536)
            if not chunk:
                return None
            self.pending += chunk
        line, self.pending = self.pending.split(b"\n", 1)
        return json.loads(line.decode("utf-8", "surrogatepass"))


def process_start_ticks(pid: int) -> str | None:
    """Return the kernel start time, which distinguishes a reused PID."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
        return text[text.rfind(")") + 2:].split()[19]
    except (OSError, IndexError):
        return None


def boot_identity() -> str | None:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    except OSError:
        return None


def _has_ended(name: str) -> bool:
    """A missing or zombie process runs no code any more."""
    try:
        with open(f"/proc/{name}/stat", encoding="ascii", errors="replace") as stream:
            text = stream.read()
    except (FileNotFoundError, ProcessLookupError):
        return True
    return text[text.rfind(")") + 2:][:1] in {"Z", "X"}


def _environment(name: str, patience: float) -> list[bytes] | None:
    """Read the environment of an own process, or None if it stays unreadable.

    Linux refuses the read for a moment while a program starts. Only a refusal
    that lasts leaves the process unknown.
    """
    deadline = time.monotonic() + patience
    while True:
        try:
            with open(f"/proc/{name}/environ", "rb") as stream:
                return stream.read().split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            return []
        except OSError:
            if _has_ended(name):
                return []
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.01)


def contained_processes(token: str) -> list[int] | None:
    """Find live processes of one contained operation by its inherited token.

    None means that absence is not proven. The contained tree holds only Git and
    the Python helper, whose environments their own user can read; an unreadable
    process of another program (ssh-agent, a browser) is therefore not part of it.
    A process that deliberately hides from its own user is out of scope.
    """
    # The kernel shows the name used at the start, such as the link of a virtual
    # environment. The earlier Bridge may have used another name than this one.
    helpers = {os.path.basename(path)[:15] for path in (sys.executable, os.path.realpath(sys.executable))}
    marker = f"{CONTAINMENT_VARIABLE}={token}".encode("ascii")
    found, uncertain = [], False
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) == os.getpid():
            continue
        try:
            if os.stat(f"/proc/{name}").st_uid != os.geteuid():
                continue
            with open(f"/proc/{name}/comm", encoding="utf-8", errors="replace") as stream:
                program = stream.read().strip()
        except (FileNotFoundError, ProcessLookupError):
            continue
        related = program.startswith(("git", "python")) or program in helpers
        environment = _environment(name, 1 if related else 0)
        if environment is None:
            uncertain = uncertain or related
        elif marker in environment:
            found.append(int(name))
    return found or (None if uncertain else [])


def recorded_completion(records: dict[str, dict[str, object]]) -> str:
    """Classify a recorded operation after a restart: ENDED, ACTIVE or UNKNOWN."""
    if ("PROCESS_CREATE_INTENT" not in records or "NO_PROCESS_LAUNCHED" in records
            or "VERIFY_PROCESS_TREE_DRAINED" in records):
        return "ENDED"
    intent = records["PROCESS_CREATE_INTENT"]
    boot = boot_identity()
    if intent.get("boot") and boot and intent["boot"] != boot:
        return "ENDED"  # No process survives a restart of the system.
    live = contained_processes(str(intent["containment"]))
    return "UNKNOWN" if live is None else "ACTIVE" if live else "ENDED"


# --------------------------------------------------------------------------- helper


def _descendants(root: int) -> list[int]:
    parents: dict[int, list[int]] = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", encoding="ascii", errors="replace") as stream:
                text = stream.read()
            parent = int(text[text.rfind(")") + 2:].split()[1])
        except (OSError, IndexError, ValueError):
            continue
        parents.setdefault(parent, []).append(int(name))
    found, queue = [], [root]
    while queue:
        for child in parents.get(queue.pop(), ()):
            found.append(child)
            queue.append(child)
    return found


def _helper(control_fd: int) -> int:
    libc = ctypes.CDLL(None, use_errno=True)
    control = socket.socket(fileno=control_fd)
    os.set_inheritable(control_fd, False)
    lines = _Lines(control)
    request = lines.read()
    if request is None:
        return 70
    enabled = ctypes.c_int()
    if (libc.prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0
            or libc.prctl(_PR_GET_CHILD_SUBREAPER, ctypes.byref(enabled), 0, 0, 0) != 0
            or enabled.value != 1):
        _send(control, {"event": "unsupported", "errno": ctypes.get_errno()})
        return 71

    gate_read, gate_write = os.pipe()
    fault_read, fault_write = os.pipe()  # CLOEXEC: end-of-file proves exec succeeded.
    helper_pid = os.getpid()
    root = os.fork()
    if root == 0:
        try:
            os.close(gate_write)
            os.close(fault_read)
            os.setpgid(0, 0)
            libc.prctl(_PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
            if os.getppid() != helper_pid or os.read(gate_read, 1) != b"1":
                os._exit(72)
            if request["cwd"] is not None:
                os.chdir(request["cwd"])
            os.execve(request["argv"][0], request["argv"], request["env"])
        except OSError as error:
            os.write(fault_write, f"{type(error).__name__}:{error.errno}".encode("ascii"))
        finally:
            os._exit(73)
    os.close(gate_read)
    os.close(fault_write)
    wake_read, wake_write = os.pipe()
    os.set_blocking(wake_read, False)
    os.set_blocking(wake_write, False)
    signal.signal(signal.SIGCHLD, lambda *_: None)
    signal.set_wakeup_fd(wake_write, warn_on_full_buffer=False)

    state = {"root": None, "reaped": 0, "drained": False}

    def reap() -> None:
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                state["drained"] = True
                return
            if pid == 0:
                return
            if pid == root:
                state["root"] = os.waitstatus_to_exitcode(status)
            else:
                state["reaped"] += 1

    def terminate_tree() -> None:
        while not state["drained"]:
            for pid in _descendants(helper_pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            reap()
            if not state["drained"]:
                time.sleep(0.005)

    _send(control, {"event": "created", "pid": root, "start": process_start_ticks(root)})
    answer = lines.read()
    if answer is None or answer.get("command") != "resume":
        terminate_tree()
        if answer is not None:
            _send(control, {"event": "aborted", "drained": True})
        return 0
    os.write(gate_write, b"1")
    os.close(gate_write)
    fault = os.read(fault_read, 256)
    os.close(fault_read)
    if fault:
        terminate_tree()
        kind, _, code = fault.decode("ascii").partition(":")
        _send(control, {"event": "exec-failed", "type": kind, "errno": code})
        return 0
    # Only the Git tree may hold the captured streams, so end-of-file is meaningful.
    null = os.open(os.devnull, os.O_RDWR)
    for descriptor in (0, 1, 2):
        os.dup2(null, descriptor)
    _send(control, {"event": "resumed"})
    terminated = False
    while True:
        reap()
        if state["drained"]:
            break
        ready, _, _ = select.select([control, wake_read], [], [], 1.0)
        if wake_read in ready:
            try:
                os.read(wake_read, 4096)
            except BlockingIOError:
                pass
        if control in ready:
            # An explicit request or the death of the Bridge process ends the tree.
            lines.read()
            terminated = True
            terminate_tree()
    try:
        _send(control, {
            "event": "drained", "root_status": state["root"], "terminated": terminated,
            "descendants_reaped": state["reaped"], "wait_result": "ECHILD",
        })
    except OSError:
        pass
    return 0


# --------------------------------------------------------------------------- caller


class LinuxProcessTreeSupervisor:
    """Run one process with pre-exec evidence and a kernel-proven drained tree."""

    name = "linux-child-subreaper-v1"

    def run(self, argv, *, cwd, env, input_data, timeout, observer=None):
        from git_runtime import ProcessIdentity, SpawnResult, utc_now

        if not sys.platform.startswith("linux"):
            raise OSError("The Linux supervisor requires Linux.")
        started = utc_now()
        evidence: list[tuple[str, tuple[tuple[str, object], ...]]] = []

        def record(name: str, **fields: object) -> None:
            entry = (name, tuple(sorted(fields.items())))
            if observer is not None:
                observer(name, dict(fields))  # Durable before the next sensitive step.
            evidence.append(entry)

        def failed(kind: str, error_type: str | None, *, drained: bool | None,
                   identity=None) -> SpawnResult:
            return SpawnResult(
                b"", b"", None, identity, started, utc_now(), kind, error_type,
                supervisor=self.name, process_tree_drained=drained,
                containment_records=tuple(evidence))

        token = secrets.token_hex(16)
        env = {**env, CONTAINMENT_VARIABLE: token}
        record("PROCESS_CREATE_INTENT", supervisor=self.name, containment=token,
               boot=boot_identity())
        ours, theirs = socket.socketpair()
        helper = None
        identity = None
        resumed = False
        try:
            deadline = time.monotonic() + timeout
            ours.settimeout(min(max(timeout, 1.0), _HANDSHAKE_SECONDS))
            try:
                helper = subprocess.Popen(
                    [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()),
                     "--supervise", str(theirs.fileno())],
                    env=dict(env), close_fds=True, pass_fds=(theirs.fileno(),),
                    stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError as error:
                record("NO_PROCESS_LAUNCHED", reason="helper-spawn-failed")
                return failed("spawn", type(error).__name__, drained=None)
            theirs.close()
            lines = _Lines(ours)
            try:
                _send(ours, {"argv": list(argv), "cwd": str(cwd) if cwd is not None else None,
                             "env": dict(env)})
                created = lines.read()
            except (OSError, ValueError) as error:
                return failed("supervision", type(error).__name__, drained=None)
            if created is None or created.get("event") != "created":
                record("NO_PROCESS_LAUNCHED", reason="subreaper-unavailable")
                return failed("supervision", "ContainmentUnavailable", drained=None)
            identity = ProcessIdentity(
                created["pid"], sys.platform, started, created["start"],
                "linux-proc-starttime-ticks" if created["start"] else "unavailable")
            record("ROOT_CREATED_SUSPENDED", pid=created["pid"], start=created["start"],
                   boot=boot_identity())
            record("ROOT_RESUME_INTENT", pid=created["pid"])
            _send(ours, {"command": "resume"})
            resumed = True
            answer = lines.read()
            if answer is not None and answer.get("event") == "exec-failed":
                record("LAUNCH_GATE_CLOSED", exec_failed=True)
                record("VERIFY_PROCESS_TREE_DRAINED", wait_result="ECHILD", root_status=None)
                return failed("spawn", str(answer["type"]), drained=True)
            if answer is None or answer.get("event") != "resumed":
                return failed("supervision", "UnexpectedReply", drained=None, identity=identity)
            record("ROOT_RESUMED", pid=created["pid"])
            record("LAUNCH_GATE_CLOSED", exec_failed=False)
            kind = None
            try:
                stdout, stderr = helper.communicate(
                    input=input_data, timeout=max(deadline - time.monotonic(), 0.001))
            except subprocess.TimeoutExpired:
                kind = "timeout"
                try:
                    _send(ours, {"command": "terminate"})
                except OSError:
                    pass
                try:
                    stdout, stderr = helper.communicate(timeout=_DRAIN_GRACE_SECONDS)
                except subprocess.TimeoutExpired as late:
                    # Termination was requested but is not proven, and is not claimed.
                    return SpawnResult(
                        late.output or b"", late.stderr or b"", None, identity, started, utc_now(),
                        kind, None, False, False, supervisor=self.name,
                        process_tree_drained=False, containment_records=tuple(evidence))
            ours.settimeout(1.0)
            try:
                final = lines.read()
            except (OSError, ValueError):
                final = None
            drained = bool(final and final.get("event") == "drained")
            if drained:
                record("VERIFY_PROCESS_TREE_DRAINED", wait_result=final["wait_result"],
                       root_status=final["root_status"], terminated=final["terminated"],
                       descendants_reaped=final["descendants_reaped"])
            return SpawnResult(
                stdout, stderr, final["root_status"] if drained else None, identity, started,
                utc_now(), kind or (None if drained else "supervision"),
                None if drained else "DrainNotProven", drained, True, supervisor=self.name,
                process_tree_drained=drained, containment_records=tuple(evidence))
        finally:
            # Closing the channel makes a live helper end its whole tree.
            ours.close()
            theirs.close()
            if helper is not None and helper.poll() is None:
                try:
                    helper.communicate(timeout=_DRAIN_GRACE_SECONDS if not resumed else 1.0)
                except (subprocess.TimeoutExpired, ValueError):
                    pass
            if helper is not None:
                for stream in (helper.stdin, helper.stdout, helper.stderr):
                    if stream is not None:
                        stream.close()


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--supervise":
        sys.exit("This module is an internal Bridge supervision helper.")
    sys.exit(_helper(int(sys.argv[2])))
