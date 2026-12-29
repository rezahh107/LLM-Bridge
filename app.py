"""Owner interface for LLM Bridge."""
import bridge  # First, because it stops with a clear message when Python is too old.

from contextlib import contextmanager
from datetime import datetime, timezone
from functools import partial
import json
from pathlib import Path
import os
import queue
import re
import stat
import sys
import threading
import time
try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk
    from tkinter import font as tkfont
except ImportError as error:  # Keep non-UI repository and qualification helpers importable.
    tk = None
    filedialog = simpledialog = ttk = tkfont = None

    class _UnavailableMessageBox:
        @staticmethod
        def showinfo(*_args, **_kwargs):
            raise RuntimeError("Tkinter is unavailable; the desktop interface cannot show a dialog.")

        @staticmethod
        def showerror(*_args, **_kwargs):
            raise RuntimeError("Tkinter is unavailable; the desktop interface cannot show a dialog.")

    # Keep the dialog namespace patchable by non-GUI process-lifecycle tests.
    messagebox = _UnavailableMessageBox()
    TK_IMPORT_ERROR = error
else:
    TK_IMPORT_ERROR = None
from typing import NamedTuple
from uuid import uuid4
import webbrowser

PURPOSE = ("Safely exchange project files between your local Git repository and an "
           "AI/remote specialist who cannot access GitHub.")
GUIDE = "QUICK_GUIDE.html"
MIN_SIZE = (820, 560)  # Pixels at 100%. The window scales this by the display scaling.

# ------------------------------------------------------------------ repository context


class RepoState(NamedTuple):
    kind: str      # none, not_git, unreadable, detached, protected, stage or branch
    headline: str
    note: str
    impact: str    # The impact note of Apply mission in this state.
    color: str


REPOSITORY_STATES = frozenset({"detached", "protected", "stage", "branch"})
USABLE = frozenset({"protected", "stage", "branch"})
REPOSITORY_ACTIONS = frozenset({
    "Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate"})
SAFE_APPLY = "External folder only (safe on main)"
DIRECT_APPLY = "Can modify checkout"


def inspect_repository(repo):
    """Name the branch mode from .git/HEAD alone.

    This is a read-only look: no Git process, no lock and no write. It is not a
    live view. The window calls it when a repository is selected, after each
    operation and when Refresh is pressed.
    """
    if repo is None:
        return RepoState("none", "Not available yet", (
            "Pick your project folder (the one that contains .git) so Bridge can read its "
            "branch and files."), "Select a repository first", "#444444")
    try:
        git_dir = bridge.git_directory(repo)
    except Exception:
        return RepoState("not_git", "Not a Git repository", (
            "Warning: this folder has no readable .git. Select the project's root folder. "
            "Repository actions stay disabled."), "Select a Git repository first", "#9b1c1c")
    try:
        lines = (git_dir / "HEAD").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        lines = []
    # Exactly one plain line. Anything else is unreadable, so it can never be taken for a branch.
    head = lines[0].strip() if len(lines) == 1 and not any(ord(c) < 32 for c in lines[0]) else ""
    prefix = "ref: refs/heads/"
    if head.startswith(prefix) and len(head) > len(prefix):
        name = head[len(prefix):]
        if name in ("main", "master"):
            return RepoState("protected", f"{name} (protected)", (
                "Protected: Apply mission prepares a separate Candidate folder; "
                "your checkout stays unchanged."), SAFE_APPLY, "#0b5d1e")
        if bridge.STAGE_BRANCH.fullmatch(name):
            return RepoState("stage", f"{name} (stage)", (
                "Stage mode: Capture writes a Stage Snapshot; Apply requires an APPLY-KEY."),
                DIRECT_APPLY, "#0b3d91")
        return RepoState("branch", name, (
            "Direct apply branch: pause GitHub Desktop while Bridge runs."), DIRECT_APPLY, "#7a4b00")
    if bridge.HEAD.fullmatch(head):
        return RepoState("detached", "Detached HEAD", (
            "Notice: HEAD points to a commit, not to a branch. Switch to a branch in GitHub "
            "Desktop before you rely on Capture or Apply."),
            "Unavailable until a branch is checked out", "#7a4b00")
    return RepoState("unreadable", "Git HEAD could not be read", (
        "Warning: Bridge cannot tell which branch this is. Check the repository in GitHub "
        "Desktop, then press Refresh. Repository actions stay disabled."),
        "Select a Git repository first", "#9b1c1c")


# ------------------------------------------------------------------ result lifecycle

RESULT_STATES = frozenset({"success", "rejected", "partial", "review", "recovery"})
BANNER_STATES = RESULT_STATES | {"busy"}
RECOVERY_STATES = frozenset({"partial", "review", "recovery"})
RECOVERY_RANK = {"recovery": 1, "review": 2, "partial": 3}
# Background, text. Every pair keeps a contrast of at least 4.5:1 (checked by the tests).
BANNER_COLORS = {
    "success": ("#e3f3e6", "#0b3d17"),
    "busy": ("#e1ecfa", "#0a2a55"),
    "rejected": ("#fff1c9", "#4d3300"),
    "partial": ("#fbd9d7", "#6e0a0a"),
    "review": ("#ffd9a8", "#3f1f00"),
    "recovery": ("#e6dcf7", "#2a0e5c"),
}
RECOVERY_NOTES = {
    "partial": "Partial result: restoration could not be verified. Copy result first, then check with Recover Candidates.",
    "review": "Manual review required. Copy result for your specialist, then check with Recover Candidates.",
    "recovery": "Recovery or cleanup is pending. Finish it with Recover Candidates before your next commit or capture.",
    "progress": "Recovery is in progress. Repository actions stay as they were until Bridge reports the result.",
}
LOCKED_NOTE = " Repository actions for this repository are locked until Bridge confirms that recovery is complete."
RECOVER = "Recover Candidates"
OPEN_CANDIDATE = "Open Candidate folder"
# The results of these actions can leave something for Recover Candidates to look at.
DIRECT_ACTIONS = frozenset({"Sync repository", "Capture for specialist", "Apply mission"})
RECORDED_ACTIONS = frozenset({
    "Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate",
    "Run Exchange", RECOVER, OPEN_CANDIDATE})
# Statuses that Bridge itself writes for an unfinished Direct Apply that its core refuses to continue past.
# A pending cleanup is not among them: its documented way out is to retry Capture, so it never locks.
DIRECT_BLOCK = re.compile(r"(?m)^PARTIAL:|RECOVERY_REQUIRED|Continuation REVIEW_REQUIRED")
UNCERTAIN_MARKS = re.compile(r"could not confirm the result")
EXCHANGE_STEP_LINE = re.compile(r"(?m)^- (?P<id>\S+) · (?P<op>[A-Za-z0-9._-]+) · (?P<status>[A-Z_]+)\b")
EFFECTFUL_EXCHANGE_OPS = frozenset({"git.candidate", "git.push", "github.write"})
EXCHANGE_BRANCH_OPS = frozenset({"context.capture", "git.inspect", "git.bundle", "git.candidate", "git.push"})
EXCHANGE_GITHUB_OPS = frozenset({"github.read", "github.download", "github.write", "github.observe"})
EXTERNAL_EFFECT_SCHEMA_V1 = "llm-bridge-ui-effects/1"
EXTERNAL_EFFECT_SCHEMA = "llm-bridge-ui-effects/2"
EXTERNAL_EFFECT_STATUSES = frozenset({"in_flight", "unknown"})
EXTERNAL_EFFECT_DOMAINS = frozenset({"github_pr", "remote_git", "local_git_ref", "external_exchange"})
INTERRUPTED_NOTE = "[Interrupted before completion in a previous Bridge session — verify externally before retrying.]"
ACTIONS = {
    "sync_result": "Sync repository", "capture_result": "Capture for specialist",
    "stage_capture_result": "Capture for specialist", "apply_result": "Apply mission",
    "stage_apply_result": "Apply mission", "patch_result": "Prepare Patch Candidate",
    "inspect_result": "Check Snapshot", "exchange_result": "Run Exchange",
    "recover_result": "Recover Candidates", "open_mission_result": "Open Candidate folder",
    "open_patch_result": "Open Candidate folder",
}
KNOWN_ACTIONS = frozenset(ACTIONS.values())
CANDIDATE_ACTIONS = frozenset({"Apply mission", "Prepare Patch Candidate", OPEN_CANDIDATE})
REVIEW_MARKS = re.compile(r"REVIEW_REQUIRED|requires review|Review required:|stopped as|"
                          r"could not confirm the result")
CLEANUP_MARKS = re.compile(r"CLEANUP_PENDING|cleanup is pending|recovery or cleanup pending", re.IGNORECASE)
REJECTED_MARKS = re.compile(
    r"(?m)^(?:Rejected:|Sync blocked:|Capture rejected for |ROLLED_BACK:|"
    r"The Snapshot could not be read\.|Mission Candidate was not created)")
EXCHANGE_STATUS = re.compile(r"(?m)^Exchange (\w+)\.")
REJECTION_GUIDANCE = (
    (r"(?m)^(?![^\n]*Tracked files differ from the index\. Preserve your changes first\.)"
     r"(?:Rejected:|Sync blocked:|Capture rejected for [^\n]+?\.)\s+"
     r"(?:\d+ tracked files? (?:has|have) CRLF line endings in the working tree while the Git index stores LF blobs \("
     r"|(?:Git \S+ failed\.\s+)?Git's line-ending policy rejects these bytes\.)",
     "Windows line-ending conversion differs from the repository's .gitattributes rules, so GitHub "
     "Desktop may show no changes. Share Copy result with your specialist to add .gitattributes rules "
     "or normalize tracked files to LF, then try again."),
    (r"uncommitted|dirty|Preserve|differ from the index",
     "Commit or stash your changes in GitHub Desktop, then try again."),
    (r"differs|HEAD_MISMATCH|newer|stale|fresh snapshot|matching",
     "The mission no longer matches your project. Switch to the matching branch, or capture a "
     "fresh snapshot and ask your specialist for a new mission."),
    (r"Busy|Another Bridge operation|already open",
     "Wait until the other Bridge operation has finished, then try again."),
    (r"Git repository root|regular Git checkout|not a Git|Cannot resolve",
     "Select the project's root folder, the one that contains .git."),
    (r"upstream|credential|network",
     "Check the upstream branch and credentials with your normal Git tools, then run Sync again."),
    (r"new ZIP filename|writable",
     "Choose a new file name or a writable folder outside the repository, then try again."),
)


class Outcome(NamedTuple):
    state: str | None
    line1: str
    line2: str


def action_label(operation):
    """The button name of an operation, for the banner."""
    return ACTIONS.get(getattr(getattr(operation, "func", operation), "__name__", ""), "")


def busy_lines(action):
    what = f"{action} is in progress." if action else "A Bridge operation is in progress."
    return (f"Working: {what}",
            "Keep editors and GitHub Desktop paused. The window cannot be closed until Bridge finishes safely.")


def success_lines(action, commit, candidate):
    if action == "Sync repository":
        return ("Sync finished: the active branch was checked against its upstream.",
                "Next: after an update, capture a fresh snapshot. Review any changes in GitHub Desktop.")
    if action == "Capture for specialist":
        return ("Snapshot saved outside your repository.",
                "Next: click Open capture folder, review the ZIP, then send it to your specialist.")
    if action in ("Apply mission", "Prepare Patch Candidate") and candidate:
        return ("Candidate prepared in a separate folder. Your checkout is unchanged.",
                "Next: click Open Candidate folder, review in GitHub Desktop, click Copy commit message, "
                "then commit there.")
    if action == "Apply mission":
        return ("Mission applied and verified.",
                "Next: review the changes in GitHub Desktop, click Copy commit message, then commit there."
                if commit else "Next: review the changes in GitHub Desktop and commit them there.")
    if action == "Prepare Patch Candidate":
        return ("Patch Candidate prepared.", "Next: read the report below and open the folder for review.")
    if action == "Check Snapshot":
        return ("Snapshot checked. Nothing was changed.",
                "Next: use it for Capture or Apply, or copy the result for your specialist.")
    if action == "Run Exchange":
        return ("Exchange completed.",
                "Next: click Open capture folder and send the saved answer ZIP to your specialist.")
    if action == "Recover Candidates":
        return ("Recovery check finished.",
                "Next: read each Candidate below. If one is ready, click Open Candidate folder.")
    return ("Candidate folder opened.", "Next: review in GitHub Desktop and commit there if it is ready.")


def classify_result(action, report, *, commit=False, candidate=False):
    """Map a finished operation to one of the lifecycle states of the summary banner.

    Only the technical report decides. The banner never changes what is copied.
    """
    text = report or ""
    if re.search(r"(?m)^PARTIAL:", text):
        return Outcome(
            "partial", "Restoration could not be verified. Leave your checkout and its private backup in place.",
            "Click Copy result and send it to your specialist before committing or retrying. "
            "Recover Candidates (Main Workflow tab) acts only where Bridge can prove it is safe.")
    if "RECOVERY_REQUIRED" in text:
        return Outcome(
            "recovery", "Pending recovery must finish before your next commit or capture.",
            "Follow the steps in the report below, then click Recover Candidates in the Main Workflow tab. "
            "Copy result first if you need help.")
    if REVIEW_MARKS.search(text):
        first = ("Bridge could not confirm the result, so a manual review is needed "
                 "(suggested commit message intentionally withheld)."
                 if "could not confirm the result" in text else
                 "Recovery or verification needs manual review (suggested commit message intentionally withheld).")
        return Outcome(
            "review", first, "Keep your checkout and its private backup intact, send Copy result to your "
            "specialist, and use Recover Candidates in the Main Workflow tab.")
    if CLEANUP_MARKS.search(text):
        return Outcome(
            "recovery", "Cleanup is pending. It must finish before your next commit or capture.",
            "Close other tools that use the repository, then click Recover Candidates in the Main Workflow tab.")
    if "Recovery is not complete" in text:
        return Outcome(
            "recovery", "Recovery is not complete. Parts named in the report were left unchanged.",
            "Close other tools that use the repository, then click Recover Candidates again. "
            "Send Copy result to your specialist if it repeats.")
    unknown_ops = {match["op"] for match in EXCHANGE_STEP_LINE.finditer(text)
                   if match["status"] == "UNKNOWN" and is_effectful_exchange_op(match["op"])}
    if unknown_ops:
        return external_unknown_outcome(unknown_ops)
    exchange = EXCHANGE_STATUS.search(text)
    if exchange:
        if exchange[1] == "OWNER_ACTION":
            return Outcome(
                "success", "Exchange finished: an Owner-only manual step remains on GitHub.",
                "Bridge did not execute the manual merge or release. Follow the instruction below on GitHub.")
        if exchange[1] != "OK":
            succeeded_effects = [match["op"] for match in EXCHANGE_STEP_LINE.finditer(text)
                                 if match["status"] == "OK" and is_effectful_exchange_op(match["op"])]
            if succeeded_effects:
                return Outcome(
                    "rejected", f"Exchange {exchange[1]}: an earlier effectful step succeeded before a later step stopped.",
                    "Inspect which steps already took effect below before retrying. Do not blindly re-run completed effects.")
            return Outcome(
                "rejected", f"Exchange {exchange[1]}: not every step was completed.",
                "Read which step did what in the report below, then send Copy result to your specialist.")
    if re.search(r"(?m)^ROLLED_BACK:", text):
        return Outcome(
            "rejected", "The apply failed, and Bridge verified that your original files were restored.",
            "Fix the cause shown below (for example a file locked by another program), then apply again.")
    if REJECTED_MARKS.search(text):
        guidance = next((advice for pattern, advice in REJECTION_GUIDANCE
                         if re.search(pattern, text, re.IGNORECASE)),
                        "Read the reason below, fix that one thing and try again. "
                        "Copy result gives your specialist the details.")
        return Outcome("rejected", "Stopped safely before changing repository files.", guidance)
    if not action:
        return Outcome(None, "", "")
    return Outcome("success", *success_lines(action, commit, candidate))


def wrap_to(label, margin=6, minimum=160):
    """Keep a wrapping label as wide as the space that the layout gives it."""
    def adjust(event):
        width = max(minimum, event.width - margin)
        if int(label.cget("wraplength")) != width:
            label.configure(wraplength=width)
    label.bind("<Configure>", adjust, add="+")


def guide_path():
    return Path(__file__).resolve().with_name(GUIDE)


class TargetIdentityError(ValueError):
    """A stable, credential-free target identity could not be established."""


class PreflightTarget(NamedTuple):
    """Stable external target identity resolved before an effectful Exchange runs."""
    step_id: str
    op: str
    domain: str
    scope: str
    target: str
    guidance: str


class ExchangeApproval(NamedTuple):
    """Single-use proof that the Owner explicitly authorized specific Exchange steps."""
    token: str
    request_id: int
    allowed: frozenset[str]


class JobContext(NamedTuple):
    """Immutable execution identity captured when an operation is launched."""
    job_id: int
    action: str
    repo: Path | None
    repo_key: str | None
    can_mutate_repo: bool
    exchange_targets: tuple[PreflightTarget, ...] = ()
    preflight_effect_ids: tuple[str, ...] = ()


class RecoveryEvidence(NamedTuple):
    """What a finished Recover Candidates run proves, and for which repository (None: none selected)."""
    repo_key: str | None
    complete: bool
    job_id: int | None = None


class ExchangeStepOutcome(NamedTuple):
    """Structured outcome for one step of an Exchange run."""
    step_id: str
    op: str
    status: str
    domain: str
    target: str
    guidance: str
    scope: str = ""
    error: str = ""


class ExchangeEvidence(NamedTuple):
    """Structured outcomes of an Exchange execution, bound to the originating job."""
    status: str
    steps: tuple[ExchangeStepOutcome, ...]
    repo_key: str | None
    job_id: int | None = None


class PendingExternalEffect(NamedTuple):
    """Durable record of an in-flight or unconfirmed external, remote or stage-ref side effect."""
    effect_id: str
    job_id: int
    domain: str       # github_pr, remote_git, local_git_ref, external_exchange
    op: str
    target: str
    repo_key: str | None
    created_at: str
    guidance: str
    scope: str = ""
    status: str = "unknown"  # "in_flight" or "unknown"
    step_id: str = ""


class ExternalStoreState(NamedTuple):
    """Result of reading the durable pending-effects store (distinguishes missing vs corrupt)."""
    healthy: bool
    effects: tuple[PendingExternalEffect, ...]
    error: str = ""


class JobResult(NamedTuple):
    """Structured result envelope placed on the worker queue (index 0 stays report for callers)."""
    report: str
    commit: str
    output: Path | None
    extra: object = None
    job: JobContext | None = None
    kind: str = "returned"  # returned, not_started, worker_error, malformed


class MalformedResult(ValueError):
    """The worker produced a result that does not satisfy the UI result contract."""


class Pending(NamedTuple):
    state: str      # partial, review or recovery: the strongest state seen for this key
    blocking: bool  # Repository actions are locked until a complete recovery names this key


def is_effectful_exchange_op(op):
    """Check whether an Exchange operation has a non-empty effect contract."""
    if op in EFFECTFUL_EXCHANGE_OPS:
        return True
    try:
        ops = bridge.candidate_module("exchange").OPERATIONS
        spec = ops.get(op)
        return bool(spec and getattr(spec, "effect", ""))
    except Exception:
        return False


def external_unknown_outcome(ops):
    """Distinct, actionable banner for uncertain external/remote/stage Exchange outcomes."""
    if "github.write" in ops and len(ops) == 1:
        return Outcome(
            "review", "GitHub Pull Request creation could not be confirmed (it may already exist on GitHub).",
            "Inspect Pull Requests on GitHub before retrying. Reconcile the pending external effect above "
            "once verified; Recover Candidates does not check GitHub.")
    if "git.push" in ops and len(ops) == 1:
        return Outcome(
            "review", "Remote push could not be confirmed (origin may already have received the commit).",
            "Inspect origin / GitHub before pushing again. Reconcile the pending remote effect above "
            "once verified; Recover Candidates does not check remote pushes.")
    if "git.candidate" in ops and len(ops) == 1:
        return Outcome(
            "review", "Stage Candidate commit creation could not be confirmed in your repository.",
            "Inspect stage refs in your repository before retrying, then reconcile the pending effect above.")
    names = ", ".join(sorted(ops))
    return Outcome(
        "review", f"Multiple external or remote steps could not be confirmed ({names}).",
        "Inspect GitHub and origin for every UNKNOWN step below before retrying, then reconcile each pending effect.")


def _resolve_step_args(args, outputs):
    """Best-effort resolution of {"$ref": "step.output.field"} values from prior OK step outputs."""
    if not isinstance(args, dict) or not outputs:
        return args if isinstance(args, dict) else {}
    resolved = {}
    for key, value in args.items():
        if isinstance(value, dict) and "$ref" in value and isinstance(value["$ref"], str):
            parts = value["$ref"].split(".")
            if len(parts) >= 3 and parts[1] == "output" and parts[0] in outputs:
                cur = outputs[parts[0]]
                for part in parts[2:]:
                    if isinstance(cur, dict) and part in cur:
                        cur = cur[part]
                    else:
                        cur = value
                        break
                resolved[key] = cur
                continue
        resolved[key] = value
    return resolved


def _is_ref(value):
    return isinstance(value, dict) and "$ref" in value


_GITHUB_PORT_ORIGIN = re.compile(
    r"(?:https://github\.com(?::443)?/|ssh://git@github\.com(?::22)?/|git@github\.com:)"
    r"([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9._-]+?)(?:\.git)?/?",
    re.IGNORECASE,
)


def _contains_secret_url_parts(text):
    if not isinstance(text, str) or not text:
        return True
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in text):
        return True
    if any(ch in text for ch in "\\?#"):
        return True
    if re.search(r"://[^/]*@", text) or bridge.may_hold_credentials(text):
        return True
    return False


def _strip_git_suffix(path):
    cleaned = path.strip("/")
    if cleaned.lower().endswith(".git"):
        cleaned = cleaned[:-4]
    return cleaned.strip("/")


def read_origin_urls(repo):
    """Read configured origin URLs without modifying the repository or acquiring mutation locks."""
    path = normalize_repo_arg(repo)
    if path is None:
        raise TargetIdentityError("Select a Git repository first.")
    try:
        git_dir = bridge.git_directory(path)
        bridge.common_directory(git_dir)
        with bridge.GitRuntime() as runtime:
            return bridge.configured_origins(path, runtime=runtime)
    except TargetIdentityError:
        raise
    except Exception as error:
        raise TargetIdentityError(f"Could not read origin remote: {bridge.diagnostic(error)}") from error


def canonical_github_repo(url):
    """Return canonical lowercase 'owner/repository' for a credential-free github.com origin."""
    if not isinstance(url, str) or not url.strip():
        raise TargetIdentityError("Origin URL is missing.")
    # Allow git@github.com: / ssh://git@github.com/ while rejecting user:pass@, ?query, #frag, https://user@.
    if (any(ord(ch) <= 32 or ord(ch) == 127 for ch in url)
            or any(ch in url for ch in "\\?#")
            or bridge.may_hold_credentials(url)
            or re.search(r"https?://[^/]*@", url, re.IGNORECASE)
            or re.search(r"ssh://(?!git@)[^/]*@", url, re.IGNORECASE)):
        raise TargetIdentityError("Origin URL contains credentials or forbidden components.")
    try:
        gh_origin = bridge.candidate_module("github_cli")._ORIGIN
    except Exception:
        gh_origin = None
    match = gh_origin.fullmatch(url) if gh_origin is not None else None
    if match is None:
        match = _GITHUB_PORT_ORIGIN.fullmatch(url)
    if match is None:
        raise TargetIdentityError("Origin is not a credential-free github.com repository.")
    return _strip_git_suffix(match.group(1)).lower()


def canonical_remote_identity(url, repo=None):
    """Canonical, credential-free identity for a push target remote."""
    if not isinstance(url, str) or not url.strip():
        raise TargetIdentityError("Origin remote URL is missing.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url) or any(ch in url for ch in "?#"):
        raise TargetIdentityError("Origin remote URL contains forbidden control or query characters.")
    if re.match(r"http://", url, re.IGNORECASE):
        raise TargetIdentityError("Insecure http:// origin remote is not supported.")
    if (re.search(r"https?://[^/]*@", url, re.IGNORECASE)
            or re.search(r"ssh://[^/@:]+:[^/@]+@", url, re.IGNORECASE)
            or bridge.may_hold_credentials(url)):
        raise TargetIdentityError("Origin remote URL may contain credentials.")
    try:
        slug = canonical_github_repo(url)
    except TargetIdentityError:
        pass
    else:
        return f"github.com/{slug}"
    if bridge.network_url(url):
        https = re.fullmatch(r"https://([^/:]+)(?::(\d+))?/(\S+)", url, re.IGNORECASE)
        if https:
            host, port, path = https.group(1).lower(), https.group(2), _strip_git_suffix(https.group(3))
            if not path:
                raise TargetIdentityError("Origin remote URL path is empty.")
            port_part = f":{port}" if port and port != "443" else ""
            return f"{host}{port_part}/{path}"
        ssh = re.fullmatch(r"ssh://(?:[a-z0-9._-]+@)?([^/:]+)(?::(\d+))?/(\S+)", url, re.IGNORECASE)
        if ssh:
            host, port, path = ssh.group(1).lower(), ssh.group(2), _strip_git_suffix(ssh.group(3))
            if not path:
                raise TargetIdentityError("Origin remote URL path is empty.")
            port_part = f":{port}" if port and port != "22" else ""
            return f"{host}{port_part}/{path}"
        scp = re.fullmatch(r"[a-z0-9._][a-z0-9._-]*@([^/:]+):(?!//)([^\s:]+)", url, re.IGNORECASE)
        if scp:
            host, path = scp.group(1).lower(), _strip_git_suffix(scp.group(2))
            if not path:
                raise TargetIdentityError("Origin remote URL path is empty.")
            return f"{host}/{path}"
        raise TargetIdentityError("Could not canonicalize network origin remote.")
    raw = url
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        if not raw.lower().startswith("file://"):
            raise TargetIdentityError("Unsupported origin remote URL scheme.")
        if "@" in raw:
            raise TargetIdentityError("Origin remote URL may contain credentials.")
        raw = raw[7:]
        if os.name == "nt" and re.match(r"^/[A-Za-z]:/", raw):
            raw = raw[1:]
    if not raw.strip() or re.search(r"[^/@:\s]+:[^/@:\s]+@", raw):
        raise TargetIdentityError("Origin remote URL is ambiguous or may contain credentials.")
    candidate = Path(raw)
    if not candidate.is_absolute() and repo is not None:
        candidate = normalize_repo_arg(repo) / raw
    if not candidate.exists():
        raise TargetIdentityError("Origin remote is neither a supported network URL nor an existing local remote.")
    return f"local-remote:{repo_key(candidate)}"


def local_git_common_key(repo):
    """Canonical identity of the shared Git reference store (shared across linked worktrees)."""
    path = normalize_repo_arg(repo)
    if path is None:
        raise TargetIdentityError("Select a Git repository first.")
    try:
        git_dir = bridge.git_directory(path)
        common = bridge.common_directory(git_dir)
    except Exception as error:
        raise TargetIdentityError(f"Could not resolve Git common directory: {bridge.diagnostic(error)}") from error
    return repo_key(common)


def resolve_domain_scope(op, repo):
    """Resolve the stable (domain, scope) pair for an effectful Exchange operation."""
    if op == "github.write":
        urls = read_origin_urls(repo)
        if len(urls) != 1:
            raise TargetIdentityError("Exactly one credential-free origin remote is required for github.write.")
        return ("github_pr", canonical_github_repo(urls[0]))
    if op == "git.push":
        urls = read_origin_urls(repo)
        if len(urls) != 1:
            raise TargetIdentityError("Exactly one credential-free origin remote is required for git.push.")
        return ("remote_git", canonical_remote_identity(urls[0], repo))
    if op == "git.candidate":
        return ("local_git_ref", local_git_common_key(repo))
    return ("external_exchange", local_git_common_key(repo) if repo is not None else "no-repo")


def _sanitize_target_segment(value, fallback):
    text = str(value or fallback).strip()
    if not text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text) or bridge.may_hold_credentials(text):
        raise TargetIdentityError("Target argument contains forbidden characters or credentials.")
    return text


def exchange_step_target(op, args, repo, step_id="", *, scope_override=None):
    """Build a canonical, credential-free (domain, scope, target, guidance) tuple for an effectful step."""
    domain, scope = scope_override if scope_override is not None else resolve_domain_scope(op, repo)
    mapping = args if isinstance(args, dict) else {}
    if op == "github.write":
        raw_stage = mapping.get("stage_id")
        raw_base = mapping.get("base")
        stage_part = "$ref" if _is_ref(raw_stage) else f"stage/{_sanitize_target_segment(raw_stage, step_id or 'unknown')}"
        base_part = "$ref" if _is_ref(raw_base) else _sanitize_target_segment(raw_base, "main")
        target = f"github.pr:{scope}:{stage_part}->{base_part}"
        if "$ref" in target:
            guidance = (f"Check GitHub Pull Requests in {scope} for any newly created stage PR "
                        f"({stage_part} -> {base_part}) before retrying.")
        else:
            guidance = f"Check GitHub Pull Requests in {scope} for {stage_part} -> {base_part} before retrying."
    elif op == "git.push":
        raw_stage = mapping.get("stage_id")
        branch_part = "$ref" if _is_ref(raw_stage) else f"stage/{_sanitize_target_segment(raw_stage, step_id or 'unknown')}"
        target = f"remote.branch:{scope}:{branch_part}"
        if "$ref" in target:
            guidance = f"Check remote {scope} for any newly pushed stage branch before pushing again."
        else:
            guidance = f"Check remote {scope} branch {branch_part} before pushing again."
    elif op == "git.candidate":
        raw_mission = mapping.get("mission")
        mission_part = "$ref" if _is_ref(raw_mission) else _sanitize_target_segment(raw_mission, step_id or "unknown")
        target = f"local.stage_candidate:{scope}:{mission_part}"
        guidance = f"Check refs/bridge/stage/ in this repository for {mission_part} before retrying."
    else:
        seg = _sanitize_target_segment(step_id, "step")
        target = f"exchange.{op}:{scope}:{seg}"
        guidance = f"Inspect the external target of {op} before retrying."
    if bridge.may_hold_credentials(target) or bridge.may_hold_credentials(guidance):
        raise TargetIdentityError("Refusing to persist a target containing potential credentials.")
    return (domain, scope, target, guidance)


def exchange_effect_targets(request, repo, allowed=None):
    """Resolve PreflightTarget entries for effectful steps in ``request`` (optionally filtered by ``allowed``)."""
    steps = getattr(request, "steps", None)
    if not steps:
        return ()
    found = []
    for step in steps:
        op = getattr(step, "op", "")
        name = getattr(step, "name", "")
        if not is_effectful_exchange_op(op):
            continue
        if allowed is not None and name not in allowed:
            continue
        domain, scope, target, guidance = exchange_step_target(op, getattr(step, "args", None), repo, name)
        found.append(PreflightTarget(str(name), str(op), domain, scope, target, guidance))
    return tuple(found)


def external_effects_path():
    """Durable per-user path in Bridge's private state root, separate from every repository."""
    return bridge.candidate_module("journal_store").default_state_root() / "ui-pending-effects.json"


def _derive_v1_scope(domain, target, rkey):
    if domain == "github_pr" and target.startswith("github.pr:"):
        rest = target[len("github.pr:"):]
        return rest.split(":stage/", 1)[0].split(":$ref", 1)[0] or (rkey or "")
    if domain == "remote_git" and target.startswith("remote.branch:"):
        rest = target[len("remote.branch:"):]
        return rest.split(":stage/", 1)[0].split(":$ref", 1)[0] or (rkey or "")
    if domain == "local_git_ref" and target.startswith("local.stage_candidate:"):
        rest = target[len("local.stage_candidate:"):]
        return rest.rsplit(":", 1)[0] or (rkey or "")
    return rkey or ""


def _parse_external_effect(raw, schema):
    if not isinstance(raw, dict):
        raise ValueError("Pending external effect entry must be an object.")
    status = raw.get("status")
    if schema == EXTERNAL_EFFECT_SCHEMA_V1:
        if status != "unknown":
            raise ValueError("Legacy v1 pending external effect status must be 'unknown'.")
    elif status not in EXTERNAL_EFFECT_STATUSES:
        raise ValueError(f"Unsupported pending external effect status: {status!r}.")
    effect_id = raw.get("effect_id")
    job_id = raw.get("job_id")
    domain = raw.get("domain")
    op = raw.get("op")
    target = raw.get("target")
    rkey = raw.get("repo_key")
    created_at = raw.get("created_at")
    guidance = raw.get("guidance")
    if (not isinstance(effect_id, str) or not effect_id.strip()
            or type(job_id) is not int or job_id <= 0
            or domain not in EXTERNAL_EFFECT_DOMAINS
            or not isinstance(op, str) or not op.strip()
            or not isinstance(target, str) or not target.strip()
            or bridge.may_hold_credentials(target)
            or (rkey is not None and not isinstance(rkey, str))
            or not isinstance(created_at, str) or not created_at.strip()
            or not isinstance(guidance, str) or not guidance.strip()):
        raise ValueError("Pending external effect entry has invalid fields.")
    if schema == EXTERNAL_EFFECT_SCHEMA_V1:
        scope = _derive_v1_scope(domain, target, rkey)
        step_id = ""
    else:
        scope = raw.get("scope")
        step_id = raw.get("step_id", "")
        if not isinstance(scope, str) or not scope.strip() or not isinstance(step_id, str):
            raise ValueError("Pending external effect entry has invalid scope or step_id.")
    if not scope:
        raise ValueError("Pending external effect scope is empty.")
    return PendingExternalEffect(effect_id, job_id, domain, op, target, rkey, created_at, guidance,
                                 scope, status, step_id)


def _fsync_parent_dir(path):
    """Best-effort directory metadata durability after atomic replace (POSIX)."""
    if os.name == "nt":
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(path.parent, flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


@contextmanager
def _external_store_lock(store_path):
    """Serialize cross-process mutations to ui-pending-effects.json using an OS file lock."""
    store_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = store_path.with_suffix(".lock")
    descriptor = None
    last_error = None
    for _ in range(25):
        try:
            descriptor = bridge.acquire_lock(lock_path, "External effects store is busy.")
            break
        except bridge.Busy as error:
            last_error = error
            time.sleep(0.04)
    if descriptor is None:
        raise OSError(f"External effects store lock busy: {last_error}")
    try:
        yield
    finally:
        os.close(descriptor)


def load_external_effects(path=None):
    """Load pending external effects (v1 or v2), failing closed on unreadable or corrupt records."""
    store_path = Path(path) if path is not None else external_effects_path()
    try:
        raw = store_path.read_bytes()
    except FileNotFoundError:
        return ExternalStoreState(True, (), "")
    except OSError as error:
        return ExternalStoreState(False, (), f"Pending external-effects record could not be read. {bridge.diagnostic(error)}")
    try:
        doc = json.loads(raw.decode("utf-8"))
        if not isinstance(doc, dict):
            raise ValueError("Pending external-effects root must be a JSON object.")
        schema = doc.get("schema")
        if schema not in (EXTERNAL_EFFECT_SCHEMA_V1, EXTERNAL_EFFECT_SCHEMA):
            raise ValueError(f"Unexpected pending external-effects schema: {schema!r}.")
        entries = doc.get("effects")
        if not isinstance(entries, list):
            raise ValueError("Pending external-effects list is missing.")
        effects = tuple(_parse_external_effect(item, schema) for item in entries)
        ids = [item.effect_id for item in effects]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate effect_id in pending external-effects store.")
    except Exception as error:
        return ExternalStoreState(False, (), f"Pending external-effects record is malformed. {bridge.diagnostic(error)}")
    return ExternalStoreState(True, effects, "")


def save_external_effects(effects, path=None):
    """Atomically write v2 pending external effects via unique temp file + fsync + replace."""
    store_path = Path(path) if path is not None else external_effects_path()
    if not effects:
        try:
            store_path.unlink()
            _fsync_parent_dir(store_path)
            return
        except FileNotFoundError:
            return
        except OSError:
            pass  # Fall through and write an empty valid document atomically.
    store_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = {
        "schema": EXTERNAL_EFFECT_SCHEMA,
        "effects": [
            {
                "effect_id": item.effect_id, "job_id": item.job_id, "domain": item.domain,
                "scope": item.scope or _derive_v1_scope(item.domain, item.target, item.repo_key),
                "op": item.op, "step_id": item.step_id, "target": item.target,
                "repo_key": item.repo_key, "status": item.status if item.status in EXTERNAL_EFFECT_STATUSES else "unknown",
                "created_at": item.created_at, "guidance": item.guidance,
            }
            for item in effects
        ],
    }
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    temp = store_path.with_name(f"{store_path.name}.{os.getpid()}.{uuid4().hex}.tmp")
    try:
        with temp.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, store_path)
        _fsync_parent_dir(store_path)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def targets_conflict(pending, candidate_domain, candidate_scope, candidate_target):
    """True when an unresolved pending effect overlaps a proposed target across clones/worktrees."""
    if pending.target == candidate_target:
        return True
    p_scope = pending.scope or _derive_v1_scope(pending.domain, pending.target, pending.repo_key)
    if pending.domain == candidate_domain and p_scope == candidate_scope:
        if "$ref" in pending.target or "$ref" in candidate_target:
            return True
    if pending.domain == "external_exchange" and p_scope == candidate_scope:
        return True
    return False


def commit_preflight_effects(new_effects, path=None):
    """Atomically record write-ahead 'in_flight' effects under lock before starting a worker."""
    store_path = Path(path) if path is not None else external_effects_path()
    if not new_effects:
        state = load_external_effects(store_path)
        return state.healthy, state, state.error
    try:
        with _external_store_lock(store_path):
            current = load_external_effects(store_path)
            if not current.healthy:
                return False, current, current.error
            for eff in new_effects:
                for pending in current.effects:
                    if targets_conflict(pending, eff.domain, eff.scope, eff.target):
                        msg = (f"Unresolved external effect for {pending.target} ({pending.op}, "
                               f"status={pending.status}, job #{pending.job_id}). {pending.guidance}")
                        return False, current, msg
            merged = current.effects + tuple(new_effects)
            try:
                save_external_effects(merged, store_path)
            except OSError as error:
                err = f"Could not persist write-ahead external effect. {bridge.diagnostic(error)}"
                return False, ExternalStoreState(False, merged, err), err
            return True, ExternalStoreState(True, merged, ""), ""
    except OSError as error:
        err = f"Could not lock pending external-effects store. {bridge.diagnostic(error)}"
        return False, ExternalStoreState(False, tuple(new_effects), err), err


def remove_job_effects(job_id, effect_ids, path=None):
    """Remove preflight 'in_flight' records ONLY after synchronous proof that no worker started."""
    store_path = Path(path) if path is not None else external_effects_path()
    wanted = set(effect_ids)
    if not wanted:
        state = load_external_effects(store_path)
        return state.healthy, state
    try:
        with _external_store_lock(store_path):
            current = load_external_effects(store_path)
            if not current.healthy:
                return False, current
            remaining = tuple(
                item for item in current.effects
                if not (item.job_id == job_id and item.effect_id in wanted and item.status == "in_flight")
            )
            try:
                save_external_effects(remaining, store_path)
            except OSError as error:
                err = f"Could not remove unstarted preflight effect record. {bridge.diagnostic(error)}"
                return False, ExternalStoreState(False, current.effects, err)
            return True, ExternalStoreState(True, remaining, "")
    except OSError as error:
        err = f"Could not lock pending external-effects store for cleanup. {bridge.diagnostic(error)}"
        return False, ExternalStoreState(False, load_external_effects(store_path).effects, err)


def reconcile_job_effects(job_id, preflight_ids, *, clear_ids=frozenset(), updates=None,
                          extra_unknowns=(), path=None):
    """Reconcile one job's preflight records atomically without clearing unrelated records."""
    store_path = Path(path) if path is not None else external_effects_path()
    pf_set = set(preflight_ids)
    clear_set = set(clear_ids)
    update_map = dict(updates or {})
    try:
        with _external_store_lock(store_path):
            current = load_external_effects(store_path)
            if not current.healthy:
                return False, current
            result = []
            for item in current.effects:
                if item.job_id == job_id and item.effect_id in clear_set:
                    continue
                if item.job_id == job_id and item.effect_id in update_map:
                    result.append(update_map[item.effect_id])
                elif item.job_id == job_id and item.effect_id in pf_set and item.status == "in_flight":
                    result.append(item._replace(status="unknown"))
                else:
                    result.append(item)
            existing_ids = {item.effect_id for item in result}
            for extra in extra_unknowns:
                if extra.effect_id not in existing_ids:
                    result.append(extra)
                    existing_ids.add(extra.effect_id)
            merged = tuple(result)
            try:
                save_external_effects(merged, store_path)
            except OSError as error:
                err = f"Could not update pending external-effects record. {bridge.diagnostic(error)}"
                return False, ExternalStoreState(False, merged, err)
            return True, ExternalStoreState(True, merged, "")
    except OSError as error:
        err = f"Could not lock pending external-effects store. {bridge.diagnostic(error)}"
        return False, ExternalStoreState(False, load_external_effects(store_path).effects, err)


def recover_interrupted_external_effects(path=None):
    """Convert any leftover 'in_flight' entries from a crashed session into blocking 'unknown' entries."""
    store_path = Path(path) if path is not None else external_effects_path()
    if not store_path.exists():
        return ExternalStoreState(True, (), "")
    try:
        with _external_store_lock(store_path):
            current = load_external_effects(store_path)
            if not current.healthy:
                return current
            if not any(item.status == "in_flight" for item in current.effects):
                return current
            promoted = tuple(
                item._replace(
                    status="unknown",
                    guidance=(item.guidance if INTERRUPTED_NOTE in item.guidance
                              else f"{item.guidance} {INTERRUPTED_NOTE}"),
                ) if item.status == "in_flight" else item
                for item in current.effects
            )
            try:
                save_external_effects(promoted, store_path)
            except OSError as error:
                err = f"Could not persist interrupted external-effect promotion. {bridge.diagnostic(error)}"
                return ExternalStoreState(False, promoted, err)
            return ExternalStoreState(True, promoted, "")
    except OSError as error:
        current = load_external_effects(store_path)
        return ExternalStoreState(False, current.effects,
                                  f"Could not lock pending external-effects store on startup. {bridge.diagnostic(error)}")


def record_external_effects(new_effects, path=None):
    """Merge and durably persist pending external effects without overwriting a corrupt store."""
    store_path = Path(path) if path is not None else external_effects_path()
    if not new_effects:
        return load_external_effects(store_path)
    try:
        with _external_store_lock(store_path):
            current = load_external_effects(store_path)
            if not current.healthy:
                return current
            by_target = {(item.domain, item.target): item for item in current.effects}
            for item in new_effects:
                scope = item.scope or _derive_v1_scope(item.domain, item.target, item.repo_key)
                by_target[(item.domain, item.target)] = item._replace(scope=scope)
            merged = tuple(by_target.values())
            try:
                save_external_effects(merged, store_path)
            except OSError as error:
                return ExternalStoreState(False, merged,
                                          f"Could not persist pending external effect. {bridge.diagnostic(error)}")
            return ExternalStoreState(True, merged, "")
    except OSError as error:
        return ExternalStoreState(False, tuple(new_effects),
                                  f"Could not lock pending external-effects store. {bridge.diagnostic(error)}")


def acknowledge_external_effect(effect_id, expected_target, path=None):
    """Clear exactly one pending external effect after explicit Owner verification of its target."""
    store_path = Path(path) if path is not None else external_effects_path()
    try:
        with _external_store_lock(store_path):
            current = load_external_effects(store_path)
            if not current.healthy:
                return False, current
            matched = [item for item in current.effects if item.effect_id == effect_id and item.target == expected_target]
            if len(matched) != 1:
                return False, current
            remaining = tuple(item for item in current.effects if item.effect_id != effect_id)
            try:
                save_external_effects(remaining, store_path)
            except OSError as error:
                return False, ExternalStoreState(False, current.effects,
                                                 f"Could not update pending external-effects record. {bridge.diagnostic(error)}")
            return True, ExternalStoreState(True, remaining, "")
    except OSError as error:
        return False, ExternalStoreState(False, load_external_effects(store_path).effects,
                                         f"Could not lock pending external-effects store. {bridge.diagnostic(error)}")


def reset_corrupt_external_store(path=None):
    """Explicitly clear a corrupted pending-effects store after the Owner checked external targets."""
    store_path = Path(path) if path is not None else external_effects_path()
    try:
        with _external_store_lock(store_path):
            save_external_effects((), store_path)
    except OSError as error:
        return ExternalStoreState(False, (),
                                  f"Could not reset pending external-effects record. {bridge.diagnostic(error)}")
    return ExternalStoreState(True, (), "")


def normalize_repo_arg(value):
    """Accept a Path or non-empty path string so string arguments cannot bypass repo identity."""
    if value is None:
        return None
    if isinstance(value, Path):
        return value
    if isinstance(value, (str, os.PathLike)):
        raw = os.fspath(value)
        if isinstance(raw, str) and raw.strip():
            return Path(raw)
    return None


def repo_key(repo):
    """One stable canonical name for a repository, resolving symlinks, junctions and case."""
    path = normalize_repo_arg(repo)
    if path is None:
        return None
    try:
        return os.path.normcase(os.path.realpath(os.fspath(path)))
    except (OSError, RuntimeError, ValueError):
        try:
            return os.path.normcase(os.path.abspath(os.fspath(path)))
        except (OSError, ValueError):
            return os.path.normcase(str(path))


def disk_recovery_state(repo):
    """Read-only inspection of the per-worktree Direct Apply recovery slot.

    Returns "none", "cleanup" (verified marker present), or "blocked" (unverified or unreadable).
    Takes no lock, writes nothing and starts no Git process.
    """
    path = normalize_repo_arg(repo)
    if path is None:
        return "none"
    try:
        recovery = bridge.recovery_path(path)
    except Exception:
        return "none"
    try:
        info = bridge.file_info(recovery)
    except Exception:
        return "blocked"
    if info is None:
        return "none"
    try:
        if stat.S_ISDIR(info.st_mode):
            marker = recovery / "verified"
            marker_info = bridge.file_info(marker)
            if (marker_info is not None and stat.S_ISREG(marker_info.st_mode)
                    and marker_info.st_size == 1 and marker.read_bytes() == b"1"):
                return "cleanup"
    except Exception:
        return "blocked"
    return "blocked"


def recovery_slot_present(repo):
    """Read-only look at whether any Direct Apply recovery slot exists."""
    return disk_recovery_state(repo) != "none"


def recovery_effect(action, state, report):
    """How a result that needs recovery binds its repository: "block" or "attention"."""
    text = report or ""
    if state in RECOVERY_STATES and action in DIRECT_ACTIONS and DIRECT_BLOCK.search(text):
        return "block"
    if state in RECOVERY_STATES and action in {"Sync repository", "Apply mission"} and UNCERTAIN_MARKS.search(text):
        return "block"
    return "attention"


def job_repo(action, args):
    """The repository that a launched operation works on, if it works on one."""
    index = 1 if action == "Run Exchange" else 0
    if action in REPOSITORY_ACTIONS or action in ("Run Exchange", RECOVER):
        value = args[index] if len(args) > index else None
        return normalize_repo_arg(value)
    return None


def operation_mutates_repo(action, args, repo):
    """Whether an operation can mutate the selected local checkout/Direct Apply state if it starts.

    Remote pushes, GitHub Pull Request writes and stage Candidate refs are tracked in their own
    durable external-effect domains rather than conflated with local checkout recovery locks.
    """
    if repo is None:
        return False
    return action in {"Sync repository", "Apply mission"}


def check_branch_eligibility(action, repo, request=None):
    """Execution-boundary policy independent of Tkinter button states.

    Returns an error report string when ``action`` is prohibited, or None when permitted.
    """
    if action in REPOSITORY_ACTIONS:
        state = inspect_repository(repo)
        if state.kind not in USABLE:
            if action == "Capture for specialist" and repo is not None:
                return f"Capture rejected for {repo.name}. {state.headline}. {state.note}"
            return f"Rejected: {action} requires a checked-out branch ({state.headline}). {state.note}"
        return None
    if action == "Run Exchange" and request is not None:
        steps = getattr(request, "steps", None) or ()
        branch_ops = [step.op for step in steps if getattr(step, "op", None) in EXCHANGE_BRANCH_OPS]
        if branch_ops:
            state = inspect_repository(repo)
            if state.kind not in USABLE:
                ops = ", ".join(sorted(set(branch_ops)))
                return (f"Rejected: Run Exchange step(s) ({ops}) require a checked-out branch "
                        f"({state.headline}). {state.note}")
        github_ops = [step.op for step in steps if getattr(step, "op", None) in EXCHANGE_GITHUB_OPS]
        if github_ops and repo is not None:
            state = inspect_repository(repo)
            if state.kind not in REPOSITORY_STATES:
                ops = ", ".join(sorted(set(github_ops)))
                return (f"Rejected: Run Exchange step(s) ({ops}) require a valid Git repository "
                        f"({state.headline}). {state.note}")
    return None


def check_external_retry_block(request, repo, allowed=None, *, store=None, targets=None):
    """Block repeating an effectful Exchange step whose external/remote target is still unresolved."""
    if targets is None:
        try:
            targets = exchange_effect_targets(request, repo, allowed=allowed)
        except TargetIdentityError as error:
            return (f"Rejected: Cannot establish a safe stable target identity for effectful Exchange "
                    f"step(s): {error}")
    if not targets:
        return None
    state = store if store is not None else load_external_effects()
    if not state.healthy:
        return (f"Rejected: Cannot run effectful Exchange steps while the pending external-effects record "
                f"is unreadable ({state.error}). Inspect GitHub/origin and reconcile the record first.")
    for item in targets:
        for pending in state.effects:
            if targets_conflict(pending, item.domain, item.scope, item.target):
                return (f"Rejected: Unresolved external effect for {pending.target} ({pending.op}, "
                        f"status={pending.status}, job #{pending.job_id}). {pending.guidance} "
                        f"Reconcile it before retrying {item.op}.")
    return None


def step_failure_proves_no_effect(step):
    """True only when Core's contract proves an effectful step did not leave an unconfirmed mutation."""
    if step.status in ("OK", "SKIPPED", "NOT_AUTHORIZED", "OWNER_ACTION"):
        return True
    if step.status != "FAILED":
        return False
    err = step.error or ""
    low = err.lower()
    if "unknown" in low or "could not confirm" in low:
        return False
    if step.op in ("github.write", "git.push"):
        return True
    if step.op == "git.candidate":
        # stage_lifecycle.create_candidate wraps update-ref GitRuntimeError as Rejected -> FAILED.
        return "update-ref" not in low
    return False


def validate_result_fields(action, report, commit, output, extra):
    """Validate result field types and action-specific payload strictly."""
    if action not in KNOWN_ACTIONS:
        raise MalformedResult(f"Unknown operation action: {action!r}")
    if not isinstance(report, str) or not isinstance(commit, str):
        raise MalformedResult("Report and commit message must be strings.")
    if output is not None and not isinstance(output, Path):
        raise MalformedResult("Output folder must be a Path or None.")
    if action == RECOVER:
        if extra is not None:
            if not isinstance(extra, RecoveryEvidence):
                raise MalformedResult("Recovery result carried invalid evidence.")
            if type(extra.complete) is not bool:
                raise MalformedResult("Recovery completion flag must be a bool.")
            if extra.repo_key is not None and not isinstance(extra.repo_key, str):
                raise MalformedResult("Recovery evidence repository key must be a string or None.")
            if extra.job_id is not None and type(extra.job_id) is not int:
                raise MalformedResult("Recovery evidence job id must be an int or None.")
    elif action == "Run Exchange":
        if extra is not None:
            if not isinstance(extra, ExchangeEvidence):
                raise MalformedResult("Exchange result carried invalid evidence.")
            if not isinstance(extra.status, str) or not isinstance(extra.steps, tuple):
                raise MalformedResult("Exchange evidence is malformed.")
            if extra.job_id is not None and type(extra.job_id) is not int:
                raise MalformedResult("Exchange evidence job id must be an int or None.")
    elif action in CANDIDATE_ACTIONS:
        if extra is not None and not callable(extra):
            raise MalformedResult("Candidate opener must be callable or None.")
    else:
        if extra is not None:
            raise MalformedResult(f"Unexpected extra payload for {action}.")


def parse_result(item, active_job):
    """Validate a queue item into a typed JobResult bound to the expected job."""
    if isinstance(item, JobResult):
        job = item.job or active_job
        if job is None:
            raise MalformedResult("Result has no job context.")
        if active_job is not None and item.job is not None:
            if (item.job.job_id != active_job.job_id
                    or item.job.action != active_job.action
                    or item.job.repo_key != active_job.repo_key):
                raise MalformedResult("Result context does not match the active operation.")
        if item.kind == "malformed":
            raise MalformedResult(item.report or "Worker returned a malformed result.")
        if item.kind not in ("returned", "not_started", "worker_error"):
            raise MalformedResult(f"Unknown result kind: {item.kind!r}")
        if item.kind == "returned":
            validate_result_fields(job.action, item.report, item.commit, item.output, item.extra)
        elif not isinstance(item.report, str):
            raise MalformedResult("Error report must be a string.")
        return item._replace(job=job)
    if type(item) is not tuple or not (3 <= len(item) <= 4):
        raise MalformedResult("Result must be a 3- or 4-element tuple.")
    if active_job is None:
        raise MalformedResult("Raw result arrived without an active job.")
    report, commit, output = item[0], item[1], item[2]
    extra = item[3] if len(item) == 4 else None
    validate_result_fields(active_job.action, report, commit, output, extra)
    return JobResult(report, commit, output, extra, active_job, "returned")


def pack_worker_result(raw, job):
    """Wrap a raw worker return tuple into a validated JobResult bound to ``job``."""
    if type(raw) is not tuple or not (3 <= len(raw) <= 4):
        return JobResult("Worker returned a malformed result.", "", None, None, job, "malformed")
    report, commit, output = raw[0], raw[1], raw[2]
    extra = raw[3] if len(raw) == 4 else None
    if job.action == RECOVER and isinstance(extra, RecoveryEvidence) and extra.job_id is None:
        extra = extra._replace(job_id=job.job_id)
    elif job.action == "Run Exchange" and isinstance(extra, ExchangeEvidence) and extra.job_id is None:
        extra = extra._replace(job_id=job.job_id)
    try:
        validate_result_fields(job.action, report, commit, output, extra)
    except MalformedResult as error:
        return JobResult(str(error), "", None, None, job, "malformed")
    return JobResult(report, commit, output, extra, job, "returned")


class App:
    def __init__(self, window):
        self.window = window
        self.repo = None
        self.output = None
        self.clip = ""
        self.commit_message = ""
        self.results = queue.Queue()
        self.busy = False
        self.candidate = None  # Worker that opens the reported Candidate folder.
        self.lifecycle, self.banner, self.action = "overview", None, ""
        self.recovery_shown = False
        self.external_shown = False
        self.external_store = ExternalStoreState(True, (), "")
        self._external_memory_error = ""
        self._external_memory_effects = ()
        self._approvals = {}
        self.job_key, self.job_repo = None, None
        self.active_job, self._next_job_id, self.poll_job = None, 0, None
        self.repo_state = inspect_repository(None)
        window.title(f"LLM Bridge {bridge.VERSION}{source_label()}")
        self.size_window()
        window.protocol("WM_DELETE_WINDOW", self.close)
        self.styles()
        body = ttk.Frame(window, padding=12)
        body.pack(fill="both", expand=True)
        self.selection = tk.StringVar(value="No repository selected")
        # The footer is packed ahead of the expanding report (see build_footer), so a small window
        # or a large display scale can shrink the report but never hides these buttons.
        self.build_top(body)
        self.build_tabs(body)
        self.build_external_bar(body)
        self.build_report(body)
        self.build_footer(body)
        self.buttons = [
            self.select_button, self.sync_button, self.capture_button, self.apply_button,
            self.patch_button, self.recover_button, self.inspect_button, self.exchange_button]
        self.needs_repo = [self.sync_button, self.capture_button, self.apply_button, self.patch_button]
        startup_store = recover_interrupted_external_effects()
        if not startup_store.healthy:
            self._external_memory_error = startup_store.error
            self._external_memory_effects = startup_store.effects
        self.external_store = startup_store
        self.refresh_context()
        self.show_overview()
        self.schedule_poll()

    # -------------------------------------------------------------- layout

    def size_window(self):
        window = self.window
        try:
            scale = max(1.0, window.winfo_fpixels("1i") / 96.0)
        except tk.TclError:
            scale = 1.0
        width, height = window.winfo_screenwidth() - 40, window.winfo_screenheight() - 80
        window.minsize(min(int(MIN_SIZE[0] * scale), width), min(int(MIN_SIZE[1] * scale), height))
        window.geometry(f"{min(int(940 * scale), width)}x{min(int(680 * scale), height)}")

    def styles(self):
        style = ttk.Style(self.window)
        self.fonts = {"ui": tkfont.nametofont("TkDefaultFont"), "bold": tkfont.nametofont("TkDefaultFont").copy()}
        self.fonts["bold"].configure(weight="bold")
        style.configure("Caption.TLabel", font=self.fonts["bold"])
        style.configure("Muted.TLabel", foreground="#4a4a4a")
        style.configure("Alert.TLabel", font=self.fonts["bold"], foreground="#6e0a0a")

    def build_footer(self, body):
        # Created last, so that Tab visits it last, but packed first, so that it keeps its space.
        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x", pady=(8, 0), before=self.strip)
        self.folder = ttk.Button(footer, text="Open capture folder", command=self.open_output,
                                 state="disabled")
        self.folder.pack(side="left", padx=(0, 8))
        self.open_candidate = ttk.Button(footer, text="Open Candidate folder",
                                         command=lambda: self.launch(self.candidate, action=OPEN_CANDIDATE), state="disabled")
        self.open_candidate.pack(side="left", padx=(0, 8))
        self.copy = ttk.Button(footer, text="Copy result", command=self.copy_result,
                               state="disabled")
        self.copy.pack(side="left", padx=(0, 8))
        self.copy_commit = ttk.Button(footer, text="Copy commit message",
                                      command=lambda: self.copy_text(self.commit_message), state="disabled")
        self.copy_commit.pack(side="left")

    def build_top(self, body):
        strip = self.strip = ttk.Frame(body)
        strip.pack(side="top", fill="x", pady=(0, 8))
        self.guide = ttk.Button(strip, text="Quick Guide (60s)", command=self.open_guide)
        self.guide.pack(side="right", padx=(8, 0))
        purpose = ttk.Label(strip, text=PURPOSE, wraplength=560)
        purpose.pack(side="left", fill="x", expand=True)
        wrap_to(purpose)

        repo = ttk.Frame(body, padding=(8, 6), relief="groove", borderwidth=1)
        repo.pack(side="top", fill="x")
        repo.columnconfigure(1, weight=1)
        ttk.Label(repo, text="Repository", style="Caption.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.path_entry = ttk.Entry(repo, textvariable=self.selection, state="readonly")
        self.path_entry.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=2)
        self.select_button = ttk.Button(repo, text="Select repository", command=self.select)
        self.sync_button = ttk.Button(repo, text="Sync repository", command=self.sync)
        self.refresh_button = ttk.Button(repo, text="Refresh", command=self.refresh)
        for column, button in enumerate((self.select_button, self.sync_button, self.refresh_button), start=2):
            button.grid(row=0, column=column, padx=(0, 0) if column == 2 else (6, 0))
        ttk.Label(repo, text="Branch", style="Caption.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 8))
        self.branch = ttk.Label(repo, text="", style="Caption.TLabel")
        self.branch.grid(row=1, column=1, sticky="w")
        self.checked = tk.StringVar()
        ttk.Label(repo, textvariable=self.checked, style="Muted.TLabel").grid(
            row=1, column=2, columnspan=3, sticky="e")
        self.note = ttk.Label(repo, text="", wraplength=560)
        self.note.grid(row=2, column=1, columnspan=4, sticky="ew")
        wrap_to(self.note)

    def build_tabs(self, body):
        self.tabs = ttk.Notebook(body)
        self.tabs.pack(side="top", fill="x", pady=(8, 0))
        main = self.main_tab = ttk.Frame(self.tabs, padding=10)
        tools = self.tools_tab = ttk.Frame(self.tabs, padding=10)
        self.tabs.add(main, text="Main Workflow")
        self.tabs.add(tools, text="More Tools & Recovery")

        main.columnconfigure(1, weight=1)
        ttk.Label(main, text="Step 1 — Send your project to the specialist",
                  style="Caption.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        self.capture_button = ttk.Button(main, text="Capture for specialist", width=24, command=self.capture)
        self.capture_button.grid(row=1, column=0, sticky="w", pady=(4, 10))
        self.capture_impact = ttk.Label(main, text="Impact: External ZIP only", style="Caption.TLabel")
        self.capture_impact.grid(row=1, column=1, sticky="w", padx=12)
        ttk.Label(main, text="Step 2 — Bring the specialist's mission back",
                  style="Caption.TLabel").grid(row=2, column=0, columnspan=2, sticky="w")
        self.apply_button = ttk.Button(main, text="Apply mission", width=24, command=self.receive)
        self.apply_button.grid(row=3, column=0, sticky="w", pady=(4, 6))
        self.apply_impact = ttk.Label(main, text="", style="Caption.TLabel")
        self.apply_impact.grid(row=3, column=1, sticky="w", padx=12)
        self.recovery_box = ttk.LabelFrame(main, text="Recovery needed", padding=8)
        self.recovery_box.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.recovery_text = ttk.Label(self.recovery_box, text="", style="Alert.TLabel", wraplength=480)
        self.recovery_text.pack(side="left", fill="x", expand=True)
        wrap_to(self.recovery_text, margin=12)
        # Looked up when pressed, so it always runs the current Recover Candidates action.
        self.recovery_button = ttk.Button(self.recovery_box, text="Recover Candidates",
                                          command=lambda: self.recover())
        self.recovery_button.pack(side="right", padx=(8, 0))
        self.recovery_box.grid_remove()

        tools.columnconfigure(1, weight=1)
        rows = (
            ("patch_button", "Prepare Patch Candidate", self.patch,
             "An isolated, safe copy of a Mission ZIP. Your checkout is not touched. Needs a repository.",
             "External folder only"),
            ("exchange_button", "Run Exchange", self.exchange,
             "Runs a pasted JSON request or an Exchange ZIP. GitHub-only requests work before you select "
             "a repository; repository steps need one.", "Asks permission per effect"),
            ("inspect_button", "Check Snapshot", self.inspect,
             "Inspects and verifies any Snapshot ZIP without touching a repository. "
             "Works before you select a repository.", "Read-only"),
            ("recover_button", "Recover Candidates", self.recover,
             "Checks and safely recovers interrupted Candidates or an unfinished Direct Apply. Works "
             "before you select a repository, and also checks Direct Apply once one is selected.",
             "Recovery / cleanup"),
        )
        for row, (name, label, action, description, impact) in enumerate(rows):
            button = ttk.Button(tools, text=label, width=24, command=action)
            button.grid(row=row, column=0, sticky="nw", pady=3)
            setattr(self, name, button)
            text = ttk.Label(tools, text=description, wraplength=360)
            text.grid(row=row, column=1, sticky="ew", padx=12, pady=3)
            wrap_to(text)
            ttk.Label(tools, text=impact, style="Caption.TLabel").grid(row=row, column=2, sticky="nw", pady=3)

    def build_external_bar(self, body):
        """Visible above the report only when an external/remote effect needs manual reconciliation."""
        self.external_box = ttk.LabelFrame(body, text="External reconciliation needed", padding=8)
        self.external_text = ttk.Label(self.external_box, text="", style="Alert.TLabel", wraplength=540)
        self.external_text.pack(side="left", fill="x", expand=True)
        wrap_to(self.external_text, margin=12)
        self.external_button = ttk.Button(self.external_box, text="Reconcile external effects",
                                          command=self.reconcile_external)
        self.external_button.pack(side="right", padx=(8, 0))

    def build_report(self, body):
        frame = self.report_frame = ttk.Frame(body)
        frame.pack(fill="both", expand=True, pady=(8, 0))
        self.report = tk.Text(frame, height=6, wrap="word", state="disabled", padx=8, pady=8,
                              takefocus=True, highlightthickness=2, highlightcolor="#0b57d0",
                              highlightbackground="#767676")
        bar = ttk.Scrollbar(frame, command=self.report.yview)
        self.report.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.report.pack(side="left", fill="both", expand=True)
        # Reachable by Tab, so the keyboard can scroll and select it. Tab leaves it again, because a
        # read-only Text would otherwise keep that key for itself.
        self.report.bind("<Tab>", lambda event: self.move_focus(event.widget.tk_focusNext()))
        for sequence in ("<Shift-Tab>", "<ISO_Left_Tab>"):
            try:
                self.report.bind(sequence, lambda event: self.move_focus(event.widget.tk_focusPrev()))
            except tk.TclError:
                pass
        base, ui = self.fonts["bold"], self.fonts["ui"]
        self.fonts["head"] = base.copy()
        self.fonts["head"].configure(size=base.cget("size") + (1 if base.cget("size") > 0 else -1))
        report = self.report
        # The summary and the overview use the interface font. The technical report keeps the
        # fixed-width font of the Text widget.
        report.tag_configure("heading", font=self.fonts["head"], foreground="#0a2a55", spacing1=2, spacing3=4)
        report.tag_configure("loop", font=ui, background="#e8eef9", foreground="#0a2a55", lmargin1=8,
                             lmargin2=8, rmargin=8, spacing1=6, spacing3=6)
        report.tag_configure("muted", font=ui, foreground="#4a4a4a")
        report.tag_configure("step", font=ui, lmargin1=8, lmargin2=24, spacing1=3)
        report.tag_configure("banner", font=ui, lmargin1=12, lmargin2=12, rmargin=12)
        report.tag_configure("banner_head", font=base, spacing1=8)
        report.tag_configure("banner_last", spacing3=8)
        for state, (background, foreground) in BANNER_COLORS.items():
            report.tag_configure(f"banner_{state}", background=background, foreground=foreground)
        report.tag_raise("sel")  # A selection must stay visible on the tinted bands.

    @staticmethod
    def move_focus(widget):
        widget.focus_set()
        return "break"

    # -------------------------------------------------------------- repository context

    # -------------------------------------------------------------- recovery state

    @property
    def pending(self):
        """Unfinished recovery by repository key. None is the key of a recovery that names no repository."""
        return self.__dict__.setdefault("_pending", {})

    def locked_for(self, repo):
        """Whether Bridge refuses repository actions on this repository until recovery is confirmed."""
        path = normalize_repo_arg(repo)
        if path is None:
            return False
        entry = self.pending.get(repo_key(path))
        if entry is not None and entry.blocking:
            return True
        return disk_recovery_state(path) == "blocked"

    @property
    def recovery_locked(self):
        return self.locked_for(self.repo)

    def hold(self, key, state, blocking):
        """Record unfinished recovery. A lock is never weakened here; only release() ends one."""
        old = self.pending.get(key)
        if old is not None:
            state = max((old.state, state), key=lambda name: RECOVERY_RANK.get(name, 0))
        self.pending[key] = Pending(state, blocking or (old is not None and old.blocking))

    def release(self, key):
        """Only a complete recovery of this repository, as evidence, calls this."""
        self.pending.pop(key, None)
        self.pending.pop(None, None)  # A complete run also covers the Candidates that no repository owns.

    def current_pending(self):
        found = [self.pending[key] for key in {repo_key(self.repo), None} if key in self.pending]
        disk = disk_recovery_state(self.repo)
        if disk == "blocked":
            found.append(Pending("review", True))
        elif disk == "cleanup":
            found.append(Pending("recovery", False))
        return max(found, key=lambda item: (item.blocking, RECOVERY_RANK.get(item.state, 0)), default=None)

    @staticmethod
    def _configure_safe(widget, **options):
        if widget is None:
            return
        try:
            widget.configure(**options)
        except Exception:
            pass

    def sync_recovery_view(self):
        """Show the first-tab recovery box exactly while something is pending for the selected repository."""
        entry = self.current_pending()
        self.recovery_shown = entry is not None
        if entry is None:
            try:
                self.recovery_box.grid_remove()
            except Exception:
                pass
        else:
            if self.busy and self.action == RECOVER:
                note = RECOVERY_NOTES["progress"]
            else:
                note = RECOVERY_NOTES.get(entry.state, RECOVERY_NOTES["recovery"])
            self._configure_safe(self.recovery_text, text=note + (LOCKED_NOTE if entry.blocking else ""))
            try:
                self.recovery_box.grid()
            except Exception:
                pass
        self._configure_safe(
            getattr(self, "recovery_button", None),
            state="normal" if entry is not None and not self.busy else "disabled")

    def effective_external_store(self):
        """Read disk store while preserving any in-session persistence failure (fail closed)."""
        disk = load_external_effects()
        if not disk.healthy:
            return disk
        mem_err = getattr(self, "_external_memory_error", "")
        if mem_err:
            return ExternalStoreState(False, getattr(self, "_external_memory_effects", ()) or disk.effects, mem_err)
        return disk

    def _discard_approval(self, approval):
        if isinstance(approval, ExchangeApproval):
            self._approvals.pop(approval.token, None)

    def _consume_approval(self, approval, request, allowed_set):
        if not isinstance(approval, ExchangeApproval):
            return False
        stored = self._approvals.pop(approval.token, None)
        if stored is None:
            return False
        return (stored.token == approval.token
                and stored.request_id == id(request)
                and stored.allowed == allowed_set)

    def authorize_exchange(self, request):
        """Run explicit Owner permission prompts and mint a single-use approval bound to ``request``."""
        module = bridge.candidate_module("exchange")
        effects = getattr(request, "effects", None)
        if effects is None:
            effects = [s for s in (getattr(request, "steps", None) or ()) if is_effectful_exchange_op(s.op)]
        allowed = frozenset(
            step.name for step in effects
            if ask_permission(self.window, module.approval_text(step))
        )
        if not allowed:
            return allowed, None
        approval = ExchangeApproval(uuid4().hex, id(request), allowed)
        self._approvals[approval.token] = approval
        return allowed, approval

    def commit_preflight_effects(self, new_effects):
        """Durably write 'in_flight' records before launching an effectful worker (fail closed)."""
        ok, store, err = commit_preflight_effects(new_effects)
        if not ok and not store.healthy:
            self._external_memory_error = store.error or err
            self._external_memory_effects = store.effects
        self.external_store = store
        return ok, store, err

    def reconcile_external_job(self, job_id, preflight_ids, *, clear_ids=frozenset(), updates=None,
                               extra_unknowns=()):
        ok, store = reconcile_job_effects(job_id, preflight_ids, clear_ids=clear_ids,
                                          updates=updates, extra_unknowns=extra_unknowns)
        if not ok and not store.healthy:
            self._external_memory_error = store.error
            self._external_memory_effects = store.effects
        self.external_store = store
        return ok, store

    def persist_external_effects(self, new_effects):
        store = record_external_effects(new_effects)
        if not store.healthy:
            self._external_memory_error = store.error
            self._external_memory_effects = store.effects
        self.external_store = store
        return store

    def sync_external_view(self):
        """Load and surface durable external/remote reconciliation state independently of local locks."""
        store = self.external_store = self.effective_external_store()
        wanted = (not store.healthy) or bool(store.effects)
        self.external_shown = wanted
        box = getattr(self, "external_box", None)
        if box is None:
            return
        if not wanted:
            try:
                box.pack_forget()
            except Exception:
                pass
        else:
            if not store.healthy:
                summary = (f"Pending external-effects record is unreadable ({store.error}). "
                           "Effectful Exchange steps are blocked until reconciled; read-only actions remain available.")
            elif len(store.effects) == 1:
                eff = store.effects[0]
                prefix = "In-flight" if eff.status == "in_flight" else "Unconfirmed"
                summary = (f"{prefix} {eff.op} ({eff.domain}): {eff.guidance} "
                           "Repeating that target is blocked until verified; Recover Candidates does not check GitHub or origin.")
            else:
                ops = ", ".join(sorted({eff.op for eff in store.effects}))
                summary = (f"{len(store.effects)} in-flight or unconfirmed external/remote effects ({ops}) require manual "
                           "inspection before retrying those targets. Recover Candidates does not reconcile external targets.")
            self._configure_safe(getattr(self, "external_text", None), text=summary)
            try:
                if not box.winfo_ismapped():
                    box.pack(side="top", fill="x", pady=(8, 0), before=self.report_frame)
            except Exception:
                pass
        self._configure_safe(
            getattr(self, "external_button", None),
            state="normal" if wanted and not self.busy else "disabled")

    def acknowledge_external(self, effect_id, expected_target):
        """Programmatic and dialog hook to clear one verified external target."""
        ok, store = acknowledge_external_effect(effect_id, expected_target)
        if not store.healthy:
            self._external_memory_error = store.error
            self._external_memory_effects = store.effects
        self.external_store = store
        self.sync_external_view()
        return ok

    def reset_corrupt_external(self):
        """Clear a corrupted external-effects store after explicit Owner acknowledgment."""
        store = reset_corrupt_external_store()
        if store.healthy:
            self._external_memory_error = ""
            self._external_memory_effects = ()
        else:
            self._external_memory_error = store.error
        self.external_store = store
        self.sync_external_view()
        return store.healthy

    def reconcile_external(self):
        if self.busy:
            return
        self.sync_external_view()
        if not self.external_shown:
            return
        ask_reconcile_external(self.window, self)

    def refresh_context(self):
        """Read the branch again. It is a snapshot of this moment, never a live view."""
        state = self.repo_state = inspect_repository(self.repo)
        self.selection.set(str(self.repo) if self.repo is not None else "No repository selected")
        if self.repo is not None:
            self.window.after_idle(lambda: self.path_entry.xview_moveto(1.0))  # The folder name is the tail.
        self.branch.configure(text=state.headline, foreground=state.color)
        self.note.configure(text=state.note)
        self.apply_impact.configure(text="Impact: " + state.impact)
        self.checked.set(time.strftime("Read at %H:%M:%S") + " · not live")
        self.update_controls()
        self.sync_recovery_view()
        self.sync_external_view()

    def safe_refresh_controls(self):
        """Restore safe button and recovery states even if a display widget fails."""
        try:
            self.refresh_context()
        except Exception:
            self.repo_state = inspect_repository(self.repo)
            self.update_controls()
            self.sync_recovery_view()
            self.sync_external_view()

    def update_controls(self):
        if self.busy:
            return
        repository_selected = self.repo_state.kind in REPOSITORY_STATES
        usable = self.repo_state.kind in USABLE and not self.recovery_locked
        for button in self.buttons:
            self._configure_safe(button, state="disabled" if button in self.needs_repo and not usable else "normal")
        self._configure_safe(getattr(self, "refresh_button", None),
                             state="normal" if repository_selected else "disabled")
        self._configure_safe(getattr(self, "select_button", None), default="normal" if usable else "active")
        self._configure_safe(getattr(self, "capture_button", None), default="active" if usable else "normal")

    def refresh(self):
        if not self.busy:
            self.refresh_context()

    def selection_message(self):
        state = self.repo_state
        if state.kind not in REPOSITORY_STATES:
            return f"{self.repo.name} was not accepted.\n{state.headline}. {state.note}"
        if state.kind == "detached":
            return (f"Selected {self.repo.name} · Detached HEAD\n{self.repo}\n\n{state.note}\n\n"
                    "Switch to a branch in GitHub Desktop, then press Refresh before using repository actions.")
        if self.recovery_locked:
            return (f"Selected {self.repo.name} · {state.headline}\n{self.repo}\n\n{state.note}\n\n"
                    "Recovery is still pending for this repository. Use Recover Candidates before "
                    "Sync, Capture, Apply or Prepare Patch Candidate.")
        return (f"Selected {self.repo.name} · {state.headline}\n{self.repo}\n\n{state.note}\n\n"
                "Next: Sync repository, Capture for specialist, or Apply mission. Commit or preserve "
                "existing changes in GitHub Desktop before capture or apply.")

    def open_guide(self):
        path = guide_path()
        if not path.is_file():
            messagebox.showinfo("Quick Guide not found", f"The guide file is missing: {path}")
            return
        try:
            opened = webbrowser.open(path.as_uri())
        except Exception as error:
            messagebox.showerror("Could not open the Quick Guide", f"{bridge.diagnostic(error)}\nOpen it yourself: {path}")
        else:
            if not opened:
                messagebox.showinfo("Could not open the Quick Guide", f"Open this file in your browser: {path}")

    def close(self):
        if self.busy:
            messagebox.showinfo("Bridge is still working", (
                "Bridge may be changing files, so it cannot stop safely now. Wait for the result. "
                "Then you can close this window."))
        else:
            self.window.destroy()

    def select(self):
        if self.busy:
            return  # The repository of a running operation must not change under it.
        selected = filedialog.askdirectory(title="Select the Git repository root")
        if selected:
            self.repo = Path(selected)
            self.clear_result()
            self.refresh_context()
            self.lifecycle, self.banner = None, None
            self.show(self.selection_message())

    def show_policy_block(self, report, action):
        """Refuse an action at the execution boundary (branch or external-retry policy)."""
        self.clear_result()
        self.present(report, action)
        self.safe_refresh_controls()

    def sync(self):
        if self.busy:
            return
        if self.repo is None:
            self.select()
        if self.repo is not None:
            self.launch(self.sync_result, self.repo, action="Sync repository")

    @staticmethod
    def sync_result(repo):
        notices = []
        try:
            report = bridge.sync_repository(repo, notify=notices.append)
        except bridge.Rejected as error:
            report = f"Sync blocked: {error}"
        except Exception as error:
            report = uncertain_failure(error)
        return with_notices(f"{report}\n\nSync · {repo.name}", notices), "", None

    def capture(self):
        if self.busy:
            return
        if self.repo is None:
            self.select()
        if self.repo is None:
            return
        if self.locked_for(self.repo):
            self.show_recovery_block("Capture for specialist")
            return
        if problem := check_branch_eligibility("Capture for specialist", self.repo):
            self.show_policy_block(problem, "Capture for specialist")
            return
        if stage_branch(self.repo):
            folder = filedialog.askdirectory(title="Save the Stage Snapshot in a folder outside the repository")
            if folder:
                self.launch(self.stage_capture_result, self.repo, Path(folder), action="Capture for specialist")
            return
        selected = filedialog.asksaveasfilename(
            title="Save specialist ZIP outside the repository", defaultextension=".zip",
            filetypes=[("Specialist ZIP", "*.zip")],
            initialfile=f"specialist-{self.repo.name}-{uuid4().hex[:8]}.zip",
        )
        if selected:
            self.launch(self.capture_result, self.repo, Path(selected), action="Capture for specialist")

    def receive(self):
        self.use_mission(self.apply_result, stage=self.stage_apply_result, action="Apply mission")

    def patch(self):
        self.use_mission(self.patch_result, action="Prepare Patch Candidate")

    def use_mission(self, operation, stage=None, action=None):
        if self.busy:
            return
        if self.repo is None:
            self.select()
        if self.repo is None:
            return
        label = action or action_label(operation)
        if self.locked_for(self.repo):
            self.show_recovery_block(label)
            return
        if problem := check_branch_eligibility(label, self.repo):
            self.show_policy_block(problem, label)
            return
        selected = filedialog.askopenfilename(title="Select mission ZIP", filetypes=[("Mission ZIP", "*.zip")])
        if not selected:
            return
        if stage is not None and bridge.candidate_module("stage_package").parse_zip_name(Path(selected).name):
            key = simpledialog.askstring("APPLY-KEY", "Paste the APPLY-KEY for this Stage Mission:",
                                         parent=self.window)
            if key:
                self.launch(stage, self.repo, Path(selected), key, action=action)
            return
        self.launch(operation, self.repo, Path(selected), action=action)

    def inspect(self):
        if self.busy:
            return
        selected = filedialog.askopenfilename(
            title="Select a Snapshot ZIP, or snapshot.json in an unpacked folder",
            filetypes=[("Snapshot", "*.zip snapshot.json")])
        if selected:
            path = Path(selected)
            self.launch(self.inspect_result, path.parent if path.name == "snapshot.json" else path,
                        action="Check Snapshot")

    def exchange(self):
        """Take a pasted request or a ZIP, and ask about every step that has an effect."""
        if self.busy:
            return
        if self.locked_for(self.repo):
            self.show_recovery_block("Run Exchange")
            return
        source = ask_exchange(self.window)
        if source is None:
            return
        module = bridge.candidate_module("exchange")
        try:
            request = module.read_request(source)
        except bridge.Rejected as error:
            self.clear_result()
            self.present(rejection(error), "Run Exchange")
            return
        except OSError as error:
            self.clear_result()
            self.present(f"Rejected: {bridge.diagnostic(error)}", "Run Exchange")
            return
        if problem := check_branch_eligibility("Run Exchange", self.repo, request):
            self.show_policy_block(problem, "Run Exchange")
            return
        store = self.effective_external_store()
        if not store.healthy and request.effects:
            self.show_policy_block(
                f"Rejected: Cannot run effectful Exchange steps while the pending external-effects record "
                f"is unreadable ({store.error}). Inspect GitHub/origin and reconcile the record first.",
                "Run Exchange")
            return
        allowed, approval = self.authorize_exchange(request)
        if allowed:
            if problem := check_external_retry_block(request, self.repo, allowed=allowed, store=store):
                self._discard_approval(approval)
                self.show_policy_block(problem, "Run Exchange")
                return
        folder = filedialog.askdirectory(title="Save the answer in a folder outside the repository")
        if folder:
            self.launch(self.exchange_result, request, self.repo, Path(folder), allowed,
                        action="Run Exchange", approval=approval)
        else:
            self._discard_approval(approval)

    def recover(self):
        if self.busy:
            return
        target = self.repo if self.repo is not None and inspect_repository(self.repo).kind != "not_git" else None
        self.launch(self.recover_result, target, action=RECOVER)

    @staticmethod
    def capture_result(repo, output):
        notices, identity = [], {}
        try:
            with bridge.GitRuntime() as runtime:
                bridge.capture_handoff(repo, output, notify=notices.append,
                                       describe=identity.update, runtime=runtime)
        except Exception as error:
            report = f"Capture rejected for {repo.name}. {capture_failure(error)}"
            folder = None
        else:
            report = (f"Specialist ZIP saved to {output}\n\n"
                      "Review the tracked contents before sharing. Send this ZIP and describe "
                      "the change you want, any decisions it must preserve, and how you will "
                      "recognize success. The ZIP includes the snapshot, tool, Runtime, and instructions.")
            folder = output.parent
        context = operation_context("Capture", repo, output, identity)
        return with_notices(report + "\n\n" + context, notices), "", folder

    @staticmethod
    def stage_capture_result(repo, folder):
        notices, identity = [], {}
        try:
            with bridge.GitRuntime() as runtime:
                report = bridge.candidate_module("stage_lifecycle").capture(
                    repo, folder, notify=notices.append, describe=identity.update, runtime=runtime).summary()
        except Exception as error:
            report, folder = f"Capture rejected for {repo.name}. {capture_failure(error)}", None
        else:
            report += "\n\nReview the tracked contents before sharing this ZIP."
        context = operation_context("Stage Capture", repo, folder or repo, identity)
        return with_notices(report + "\n\n" + context, notices), "", folder

    @staticmethod
    def stage_apply_result(repo, path, key):
        return App.apply_result(repo, path, partial(
            bridge.candidate_module("stage_lifecycle").apply_mission, key=key))

    @staticmethod
    def inspect_result(path):
        try:
            content = bridge.candidate_module("stage_package").read_snapshot(path)
            report = snapshot_summary(content)
        except bridge.Rejected as error:
            report = rejection(error)
        except Exception as error:
            report = f"The Snapshot could not be read. {bridge.diagnostic(error)}"
        return f"{report}\n\nLLM Bridge {bridge.VERSION}{source_label()}\nCheck Snapshot · {path.name}", "", None

    @staticmethod
    def exchange_result(request, repo, folder, allowed):
        steps_by_id = {getattr(step, "name", ""): step for step in (getattr(request, "steps", None) or ())}
        evidence = None
        try:
            answer = bridge.candidate_module("exchange").run(request, repo, folder, allowed=allowed)
        except bridge.Rejected as error:
            report, folder = rejection(error), None
            evidence = ExchangeEvidence("REJECTED_BEFORE_EXECUTION", (), repo_key(repo))
        except Exception as error:
            report, folder = uncertain_failure(error), None
            evidence = ExchangeEvidence("WORKER_EXCEPTION", (), repo_key(repo))
        else:
            saved = f"The answer was saved to {answer.path}" if answer.path else "The answer was NOT saved."
            report, folder = f"Exchange {answer.status}. {saved}\n\n{answer.text}", folder if answer.path else None
            outcomes = []
            prior_outputs = {}
            for entry in getattr(answer, "results", ()):
                sid = str(entry.get("id", ""))
                op = str(entry.get("op", ""))
                status = str(entry.get("status", ""))
                error_text = str(entry.get("error") or "")
                if status == "OK" and isinstance(entry.get("output"), dict):
                    prior_outputs[sid] = entry["output"]
                step = steps_by_id.get(sid)
                if is_effectful_exchange_op(op):
                    resolved = _resolve_step_args(getattr(step, "args", None), prior_outputs)
                    try:
                        domain, scope, target, guidance = exchange_step_target(op, resolved, repo, sid)
                    except TargetIdentityError:
                        domain, scope, target, guidance = ("external_exchange", repo_key(repo) or "no-repo", "", "")
                else:
                    domain, scope, target, guidance = "read_only", "", "", ""
                outcomes.append(ExchangeStepOutcome(sid, op, status, domain, target, guidance, scope, error_text))
            evidence = ExchangeEvidence(str(answer.status), tuple(outcomes), repo_key(repo))
        return report, "", folder, evidence

    @staticmethod
    def apply_result(repo, path, operation=None):
        notices, identity = [], {}
        commit, candidate = "", None
        try:
            with bridge.GitRuntime() as runtime:
                applied = (operation or bridge.apply)(repo, path, notify=notices.append,
                                                       describe=identity.update, runtime=runtime)
        except bridge.ApplyFailed as error:
            result = str(error)
        except bridge.Rejected as error:
            result = rejection(error)
        except Exception as error:
            result = uncertain_failure(error)
        else:
            if applied.candidate is not None and applied.readiness is bridge.Readiness.READY:
                candidate = partial(App.open_mission_result, applied.candidate.candidate_id)
            paths = "\n".join(f"{'A' if c.old is None else 'D' if c.new is None else 'M'} {c.path}"
                              for c in applied.changes)
            result = applied.summary() + "\n\n" + paths
            if applied.readiness is bridge.Readiness.READY:
                commit = applied.commit_message
                result += f"\n\nSuggested commit message\n{commit}"
        context = operation_context("Apply", repo, path, identity)
        return with_notices(result + "\n\n" + context, notices), commit, None, candidate

    @staticmethod
    def patch_result(repo, path):
        identity, commit, candidate = {}, "", None
        try:
            with bridge.GitRuntime() as runtime:
                report = bridge.candidate_module("patch_candidate").prepare(
                    repo, path, describe=identity.update, runtime=runtime)
        except bridge.Rejected as error:
            result = rejection(error)
        except Exception as error:
            result = uncertain_failure(error)
        else:
            result = report.summary() + "\n\n" + "\n".join(f"{op} {name}" for op, name in report.changes)
            if report.path.is_dir():
                candidate = partial(App.open_patch_result, report.candidate_id)
            if candidate is not None and report.consumable:
                commit = report.commit_message
                result += f"\n\nSuggested commit message\n{commit}"
        context = operation_context("Patch Candidate", repo, path, identity)
        return result + "\n\n" + context, commit, None, candidate

    @staticmethod
    def open_mission_result(candidate_id):
        """Ownership is recorded before the folder opens, and a failed open keeps it."""
        return open_result(candidate_id, App.open_mission_result, lambda runtime: bridge.candidate_module(
            "mission_candidate").open_candidate(candidate_id, runtime=runtime, opener=bridge.open_folder))

    @staticmethod
    def open_patch_result(candidate_id):
        def operation(runtime):
            report = bridge.candidate_module("patch_candidate").resume(candidate_id, runtime=runtime)
            problem = ""
            if not report.path.is_dir():
                return report, f"There is no folder to open at {report.path}"
            try:
                bridge.open_folder(report.path)  # Looking at files is allowed in every state.
            except Exception as error:
                problem = f"The folder could not be opened. Open it yourself: {report.path} ({type(error).__name__})"
            return report, problem
        return open_result(candidate_id, App.open_patch_result, operation)

    @staticmethod
    def recover_result(repo=None):
        """Recover, and report what that proves. Anything unexpected proves nothing."""
        recovery_complete = False
        try:
            with bridge.GitRuntime() as runtime:
                recovery = bridge.recover_candidates(runtime=runtime, repo=repo)
                report = recovery.summary()
                recovery_complete = recovery.complete is True
        except bridge.Rejected as error:
            report = rejection(error)
        except Exception as error:
            report = uncertain_failure(error)
        else:
            if repo is None:
                report += "\n\nTo check a Direct Apply too, select its repository and recover again."
        return (f"{report}\n\nLLM Bridge {bridge.VERSION}{source_label()}\nRecover Candidates",
                "", None, RecoveryEvidence(repo_key(repo), recovery_complete))

    def clear_result(self):
        self.output = None
        self.clip = self.commit_message = ""
        self.candidate = None
        for button in (self.folder, self.open_candidate, self.copy, self.copy_commit):
            self._configure_safe(button, state="disabled")

    def present(self, report, action, outcome=None):
        """Show one technical report with its summary, and make Copy result copy exactly that report."""
        report = bridge.candidate_module("exchange").quote_triggers(report)
        self.clip = report
        if outcome is None:
            try:
                outcome = classify_result(action, report)
            except Exception:  # A summary problem must never hide the technical report.
                outcome = Outcome(None, "", "")
        self.lifecycle = outcome.state
        self.banner = (outcome.line1, outcome.line2) if outcome.state else None
        self.show(report)
        self.copy.configure(state="normal")
        return outcome

    def show_recovery_block(self, action):
        """Refuse a repository action while recovery is pending, and say why."""
        self.clear_result()
        self.present(
            f"Rejected: Recovery is pending. Complete Recover Candidates before {action}.", action,
            Outcome("recovery", "Recovery must finish before repository work can continue.",
                    "Run Recover Candidates and wait for a complete recovery before trying this action."))
        self.safe_refresh_controls()

    def window_alive(self):
        window = getattr(self, "window", None)
        if tk is None or window is None:
            return False
        try:
            return bool(window.winfo_exists())
        except tk.TclError:
            return False

    def schedule_poll(self):
        if not self.window_alive():
            self.poll_job = None
            return
        existing = getattr(self, "poll_job", None)
        if existing is not None:
            try:
                self.window.after_cancel(existing)
            except tk.TclError:
                pass
        try:
            self.poll_job = self.window.after(100, self.poll)
        except tk.TclError:
            self.poll_job = None

    def _fallback_job(self):
        action = getattr(self, "action", "")
        repo = normalize_repo_arg(getattr(self, "job_repo", None))
        key = getattr(self, "job_key", None) or repo_key(repo)
        return JobContext(0, action, repo, key, operation_mutates_repo(action, (repo,), repo))

    def launch(self, operation, *args, action=None, approval=None):
        if self.busy:
            self._discard_approval(approval)
            return  # A second event can arrive before the buttons are disabled.
        action = action or action_label(operation)
        repo = job_repo(action, args)
        if (action in REPOSITORY_ACTIONS or action == "Run Exchange") and self.locked_for(repo):
            self._discard_approval(approval)
            self.show_recovery_block(action)  # Whatever reached this point, a lock cannot be bypassed.
            return
        request = args[0] if action == "Run Exchange" and len(args) > 0 else None
        raw_allowed = args[3] if action == "Run Exchange" and len(args) > 3 else frozenset()
        allowed_set = frozenset()
        targets = ()
        if problem := check_branch_eligibility(action, repo, request):
            self._discard_approval(approval)
            self.show_policy_block(problem, action)
            return
        if action == "Run Exchange" and request is not None:
            if not isinstance(raw_allowed, (set, frozenset)):
                self._discard_approval(approval)
                self.show_policy_block("Rejected: Invalid Exchange authorization payload.", action)
                return
            allowed_set = frozenset(raw_allowed)
            if allowed_set:
                if not self._consume_approval(approval, request, allowed_set):
                    self.show_policy_block(
                        "Rejected: Effectful Exchange steps require explicit Owner approval.", action)
                    return
                store = self.effective_external_store()
                if not store.healthy:
                    self.show_policy_block(
                        f"Rejected: Cannot run effectful Exchange steps while the pending external-effects record "
                        f"is unreadable ({store.error}). Inspect GitHub/origin and reconcile the record first.",
                        action)
                    return
                try:
                    targets = exchange_effect_targets(request, repo, allowed=allowed_set)
                except TargetIdentityError as error:
                    self.show_policy_block(
                        f"Rejected: Cannot establish a safe stable target identity for effectful Exchange "
                        f"step(s): {error}", action)
                    return
                if problem := check_external_retry_block(
                        request, repo, allowed=allowed_set, store=store, targets=targets):
                    self.show_policy_block(problem, action)
                    return
        else:
            self._discard_approval(approval)
        job_id = getattr(self, "_next_job_id", 0) + 1
        self._next_job_id = job_id
        preflight_effects = ()
        if targets:
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            preflight_effects = tuple(
                PendingExternalEffect(
                    f"eff-{uuid4().hex[:12]}", job_id, item.domain, item.op, item.target,
                    repo_key(repo), now, item.guidance, item.scope, "in_flight", item.step_id)
                for item in targets
            )
            ok, _store, err = self.commit_preflight_effects(preflight_effects)
            if not ok:
                self.show_policy_block(
                    f"Rejected: Could not durably record write-ahead pending effect before execution; "
                    f"no operation was started. {err}", action)
                return
        preflight_ids = tuple(item.effect_id for item in preflight_effects)
        job = JobContext(job_id, action, repo, repo_key(repo), operation_mutates_repo(action, args, repo),
                         targets, preflight_ids)
        self.busy = True
        self.clear_result()
        self.active_job = job
        self.action, self.job_repo, self.job_key = job.action, job.repo, job.repo_key
        self.lifecycle, self.banner = "busy", busy_lines(self.action)
        self.show("Working… Keep editors and Git operations paused until the result appears.")
        for button in [*self.buttons, getattr(self, "refresh_button", None),
                       getattr(self, "recovery_button", None),
                       getattr(self, "external_button", None)]:
            self._configure_safe(button, state="disabled")

        def worker():
            try:
                raw = operation(*args)
            except BaseException as error:
                self.results.put(JobResult(uncertain_failure(error), "", None, None, job, "worker_error"))
            else:
                if job.action in KNOWN_ACTIONS:
                    self.results.put(pack_worker_result(raw, job))
                elif type(raw) is tuple and len(raw) >= 3:
                    extra = raw[3] if len(raw) == 4 else None
                    self.results.put(JobResult(raw[0], raw[1], raw[2], extra, job, "returned"))
                else:
                    self.results.put(JobResult("Worker returned a malformed result.", "", None, None,
                                               job, "malformed"))

        try:
            # Not a daemon: the interpreter waits for a running change to finish.
            threading.Thread(target=worker, name="bridge-operation", daemon=False).start()
        except Exception as error:
            # Thread.start failed synchronously: the worker never ran, so no repository
            # operation began. Remove write-ahead records only if durable cleanup succeeds.
            cleanup_note = ""
            if preflight_effects:
                cleaned, store = remove_job_effects(job.job_id, set(preflight_ids))
                if not cleaned:
                    self._external_memory_error = store.error
                    self._external_memory_effects = store.effects
                    cleanup_note = ("\nWarning: write-ahead cleanup failed, so conservative pending protection "
                                    f"was retained. {store.error}")
                self.external_store = store
            self.results.put(JobResult(
                "Rejected: Bridge operation did not start; no worker was launched, "
                "so no repository action ran.\n" + bridge.diagnostic(error) + cleanup_note,
                "", None, None, job, "not_started"))

    def poll(self):
        self.poll_job = None
        if not self.window_alive():
            return
        while True:
            try:
                item = self.results.get_nowait()
            except queue.Empty:
                item = None
            if item is None:
                break
            if isinstance(item, JobResult) and item.job is not None:
                if self.active_job is not None and item.job.job_id != self.active_job.job_id:
                    continue  # Ignore a stale result from an earlier job; keep waiting for the active one.
                if self.active_job is None and not self.busy:
                    continue  # Ignore a stray result when no operation is active.
            job = self.active_job or self._fallback_job()
            self.process_item(item, job)
            break
        self.schedule_poll()

    def _make_pending_effects(self, job, items, *, status="unknown"):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        effects = []
        for entry in items:
            if isinstance(entry, PreflightTarget):
                step_id, op, domain, scope, target, guidance = entry
            else:
                step_id, op, domain, scope, target, guidance = "", entry[0], entry[1], "", entry[2], entry[3]
            effects.append(PendingExternalEffect(
                f"eff-{uuid4().hex[:12]}", max(job.job_id, 1), domain, op, target,
                job.repo_key, now, guidance, scope, status, step_id))
        return tuple(effects)

    def _reconcile_preflight_exchange(self, job, exchange_evidence, parsed_kind, report):
        """Reconcile write-ahead Exchange records strictly from trusted job-bound evidence.

        Returns a tuple of ops that remain pending/unknown (empty when all cleared cleanly).
        """
        if not job.preflight_effect_ids:
            return set()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        target_by_id = dict(zip(job.preflight_effect_ids, job.exchange_targets))
        trusted = (
            parsed_kind == "returned"
            and isinstance(exchange_evidence, ExchangeEvidence)
            and job.job_id > 0
            and type(exchange_evidence.job_id) is int
            and exchange_evidence.job_id == job.job_id
            and exchange_evidence.repo_key == job.repo_key
            and all(isinstance(step, ExchangeStepOutcome) for step in exchange_evidence.steps)
        )
        if not trusted:
            # Missing, foreign, or worker-error evidence never clears write-ahead records.
            self.reconcile_external_job(job.job_id, job.preflight_effect_ids, clear_ids=set())
            return {item.op for item in job.exchange_targets}
        if exchange_evidence.status == "REJECTED_BEFORE_EXECUTION":
            self.reconcile_external_job(job.job_id, job.preflight_effect_ids,
                                        clear_ids=set(job.preflight_effect_ids))
            return set()
        report_unknown_ids = {
            match["id"] for match in EXCHANGE_STEP_LINE.finditer(report or "")
            if match["status"] == "UNKNOWN"
        }
        by_step = {step.step_id: step for step in exchange_evidence.steps}
        clear_ids = set()
        updates = {}
        retained_ops = set()
        for eff_id, info in target_by_id.items():
            step_res = by_step.get(info.step_id)
            if (step_res is not None
                    and step_res.op == info.op
                    and step_res.step_id not in report_unknown_ids
                    and step_failure_proves_no_effect(step_res)):
                clear_ids.add(eff_id)
            else:
                refined_target = info.target
                refined_guidance = info.guidance
                if (step_res is not None
                        and step_res.target
                        and "$ref" not in step_res.target
                        and step_res.scope == info.scope):
                    refined_target = step_res.target
                    refined_guidance = step_res.guidance or info.guidance
                updates[eff_id] = PendingExternalEffect(
                    eff_id, job.job_id, info.domain, info.op, refined_target,
                    job.repo_key, now, refined_guidance, info.scope, "unknown", info.step_id)
                retained_ops.add(info.op)
        ok, _store = self.reconcile_external_job(job.job_id, job.preflight_effect_ids,
                                                 clear_ids=clear_ids, updates=updates)
        if not ok:
            retained_ops |= {item.op for item in job.exchange_targets}
        return retained_ops

    def process_item(self, item, job):
        stage = "parse"
        try:
            parsed = parse_result(item, job)
            job = parsed.job
            self.busy = False
            self.active_job = None
            self.action, self.job_repo, self.job_key = job.action, job.repo, job.repo_key
            evidence = parsed.extra if job.action == RECOVER else None
            exchange_evidence = parsed.extra if job.action == "Run Exchange" else None
            candidate = parsed.extra if job.action in CANDIDATE_ACTIONS else None
            unknown_ops = set()
            if parsed.kind == "not_started":
                outcome = Outcome(
                    "rejected", "Stopped safely before starting any operation.",
                    "No worker ran and no repository files were changed. Review the diagnostic below, "
                    "then try again.")
                complete, commit, output, candidate = False, "", None, None
            elif parsed.kind == "worker_error":
                outcome = Outcome(
                    "review", "Bridge could not confirm the result, so a manual review is needed "
                    "(suggested commit message intentionally withheld).",
                    "Keep your checkout and its private backup intact, send Copy result to your specialist, "
                    "and use Recover Candidates in the Main Workflow tab.")
                complete, commit, output, candidate = False, "", None, None
                self.record_worker_error(job)
                if job.action == "Run Exchange" and job.preflight_effect_ids:
                    unknown_ops = self._reconcile_preflight_exchange(job, None, "worker_error", parsed.report)
                    if unknown_ops:
                        outcome = external_unknown_outcome(unknown_ops)
            else:
                outcome = classify_result(job.action, parsed.report, commit=bool(parsed.commit),
                                          candidate=candidate is not None)
                if job.action == "Run Exchange" and job.preflight_effect_ids:
                    unknown_ops = self._reconcile_preflight_exchange(
                        job, exchange_evidence, parsed.kind, parsed.report)
                    if unknown_ops:
                        outcome = external_unknown_outcome(unknown_ops)
                slot_blocked = job.repo_key is not None and disk_recovery_state(job.repo) == "blocked"
                # Strict job correlation: job_id MUST be positive int matching this exact active job.
                complete = (
                    job.action == RECOVER
                    and job.job_id > 0
                    and isinstance(evidence, RecoveryEvidence)
                    and evidence.complete is True
                    and evidence.repo_key == job.repo_key
                    and type(evidence.job_id) is int
                    and evidence.job_id == job.job_id
                    and outcome.state == "success"
                    and not slot_blocked
                )
                if job.action == RECOVER and not complete and outcome.state in (None, "success"):
                    # The report reads like a success, but nothing proves it. Never show that as one.
                    outcome = Outcome(
                        "recovery", "Recovery could not be confirmed complete.",
                        "Repository actions stay locked where they were. Click Recover Candidates again; "
                        "send Copy result to your specialist if it repeats.")
                commit = parsed.commit if outcome.state == "success" else ""
                output = parsed.output
                if not unknown_ops:
                    self.record_recovery(job, outcome, complete, parsed.report)
            stage = "present"
            self.commit_message = commit
            self.present(parsed.report, job.action, outcome)
            if self.commit_message:
                self.copy_commit.configure(state="normal")
            if output is not None:
                self.output = output
                self.folder.configure(state="normal")
            if candidate is not None:
                self.candidate = candidate
                self.open_candidate.configure(state="normal")
            if outcome.state in RECOVERY_STATES and not unknown_ops:
                try:
                    self.tabs.select(self.main_tab)
                except Exception:
                    pass
            if complete:
                self.release(job.repo_key)  # Last, and only after the result was shown without any failure.
            self.safe_refresh_controls()
        except Exception as error:
            # Presenting or validating a result must never freeze the window or weaken a lock.
            self.finish_failed(error, job, stage=stage)

    def record_worker_error(self, job):
        key = job.repo_key
        if key is not None and (job.can_mutate_repo or disk_recovery_state(job.repo) == "blocked"):
            self.hold(key, "review", True)
        elif job.action == RECOVER or (job.action in RECORDED_ACTIONS and job.action != "Run Exchange"):
            self.hold(key, "review", False)

    def record_recovery(self, job, outcome, complete, report):
        key = job.repo_key
        if job.action == RECOVER:
            if not complete:
                blocking = key is not None and disk_recovery_state(job.repo) == "blocked"
                self.hold(key, outcome.state if outcome.state in RECOVERY_STATES else "recovery", blocking)
        elif job.action == "Run Exchange":
            # External Exchange outcomes live in ExternalEffectStore; never conflate them with
            # local checkout locks unless a durable Direct Apply recovery slot already exists.
            if key is not None and disk_recovery_state(job.repo) == "blocked":
                self.hold(key, "review", True)
        elif job.action in RECORDED_ACTIONS and outcome.state in RECOVERY_STATES:
            blocking = False
            if key is not None:
                if recovery_effect(job.action, outcome.state, report) == "block":
                    blocking = True
                elif job.can_mutate_repo and UNCERTAIN_MARKS.search(report or ""):
                    blocking = True
                elif disk_recovery_state(job.repo) == "blocked":
                    blocking = True
            self.hold(key, outcome.state, blocking)

    def finish_failed(self, error, job=None, *, stage="parse"):
        # Commit safety state first, before any UI widget call that could also fail.
        self.busy = False
        self.active_job = None
        self.commit_message = ""
        self.output = None
        self.candidate = None
        if job is None:
            job = self._fallback_job()
        key = job.repo_key
        if stage == "parse":
            if job.action == "Run Exchange" and job.preflight_effect_ids:
                self.reconcile_external_job(job.job_id, job.preflight_effect_ids, clear_ids=set())
            elif job.action == "Run Exchange" and job.exchange_targets:
                self.persist_external_effects(self._make_pending_effects(job, job.exchange_targets))
            blocking = key is not None and (job.can_mutate_repo or disk_recovery_state(job.repo) == "blocked")
            if blocking or (job.action in RECORDED_ACTIONS and job.action != "Run Exchange") or job.action == "":
                self.hold(key, "review", blocking)
        else:
            # The operation's own result was already recorded; keep any existing lock without
            # releasing it and without falsely locking a clean non-recovery operation.
            if job.action == RECOVER or (job.action in RECORDED_ACTIONS and job.action != "Run Exchange"):
                self.hold(key, "review", False)
        self.clear_result()
        report = uncertain_failure(error)
        outcome = Outcome(
            "review", "Bridge could not confirm the result, so a manual review is needed "
            "(suggested commit message intentionally withheld).",
            "Keep your checkout and its private backup intact, send Copy result to your specialist, "
            "and use Recover Candidates in the Main Workflow tab.")
        try:
            self.present(report, job.action, outcome)
        except Exception:
            try:
                self.clip = bridge.candidate_module("exchange").quote_triggers(report)
            except Exception:
                self.clip = report
            self.lifecycle = "review"
            self.banner = (outcome.line1, outcome.line2)
            self._configure_safe(getattr(self, "copy", None), state="normal")
        self.safe_refresh_controls()

    def show(self, text):
        report = self.report
        state = self.lifecycle
        report.configure(state="normal")
        report.delete("1.0", "end")
        if state == "overview":
            self.render_overview()
        else:
            if state in BANNER_STATES and self.banner:
                first, last = self.banner
                tags = ("banner", f"banner_{state}")
                report.insert("end", first + "\n", (*tags, "banner_head"))
                report.insert("end", last + "\n", (*tags, "banner_last"))
                report.insert("end", "\n")
            report.insert("end", text, "technical" if state in RESULT_STATES else ())
        report.configure(state="disabled")
        report.yview_moveto(0)
        self.sync_recovery_view()

    def show_overview(self):
        self.lifecycle, self.banner = "overview", None
        self.show("")

    def render_overview(self):
        report = self.report
        report.insert("end", "How the handoff loop works\n", "heading")
        report.insert("end", "[Your Project (Repo)] -> Snapshot ZIP -> [Specialist works offline] -> "
                      "Mission ZIP -> [Bridge verifies] -> [You commit in GitHub Desktop]\n", "loop")
        for number, text in (
                (1, "Select repository — choose the project folder that contains .git."),
                (2, "Capture for specialist — save a Snapshot ZIP outside your repository and send it."),
                (3, "Apply mission & commit in GitHub Desktop — Bridge checks the returned Mission ZIP, "
                    "then you review and commit it yourself.")):
            report.insert("end", f"{number}. {text}\n", "step")
        report.insert("end", "\nWhy a repository? Bridge reads the branch and exact files so it can refuse "
                      "a mission that does not match your project. Before capture or apply, commit or "
                      "preserve existing changes in GitHub Desktop. New here? Click Quick Guide (60s).\n",
                      "muted")

    def technical_report(self):
        """The text that Copy result copies, without the summary banner."""
        ranges = self.report.tag_ranges("technical")
        return self.report.get(ranges[0], ranges[-1]) if ranges else ""

    def copy_result(self):
        self.copy_text(self.clip)

    def copy_text(self, text):
        self.window.clipboard_clear()
        self.window.clipboard_append(text)

    def open_output(self):
        try:
            bridge.open_folder(self.output)
        except OSError as error:
            messagebox.showerror("Could not open folder", bridge.diagnostic(error))


def rejection(error):
    # A stopped Candidate reports its own state; nothing was simply refused.
    return str(error) if getattr(error, "candidate_id", None) else f"Rejected: {error}"


def open_result(candidate_id, action, operation):
    commit = ""
    try:
        with bridge.GitRuntime() as runtime:
            report, problem = operation(runtime)
    except bridge.Rejected as error:
        result = rejection(error)
    except Exception as error:
        result = uncertain_failure(error)
    else:
        result = report.summary() + (f"\n{problem}" if problem else "")
        if report.consumable:
            commit = report.commit_message
            result += f"\n\nSuggested commit message\n{commit}"
        else:
            result += "\n\nOpen this folder for review only. Do not commit from it."
    result += f"\n\nLLM Bridge {bridge.VERSION}{source_label()}\nOpen Candidate · {candidate_id}"
    return result, commit, None, partial(action, candidate_id)


def stage_branch(repo):
    """Whether the checkout is on an exact stage branch. Every operation checks it again."""
    return inspect_repository(repo).kind == "stage"


def snapshot_summary(content):
    document = content.document
    lines = [f"The Snapshot is complete: {len(content.files)} files, "
             f"{len(document['hashes']) - len(content.files)} listed without their content.",
             f"Repository {document['repo']}", f"Branch {document['branch']}", f"HEAD {document['head']}"]
    check, applied = document.get("identity_check"), document.get("last_applied")
    if isinstance(check, dict):
        lines.append(f"Identity check {check.get('result')}: {check.get('reason')}")
    if isinstance(applied, dict):
        lines.append(f"Last mission {applied.get('mission')}-r{applied.get('rev')} ({applied.get('review')})")
    if document.get("unpushed"):
        lines.append("When it was captured, no push of this commit was known on that computer. "
                     "Bridge did not ask origin.")
    return "\n".join(lines)


def ask_permission(window, description):
    """Show the complete step in a scrollable window. Only the button Allow this step allows it."""
    dialog = tk.Toplevel(window)
    dialog.title("Allow this step?")
    dialog.transient(window)
    body = ttk.Frame(dialog, padding=12)
    body.pack(fill="both", expand=True)
    lines = description.count("\n") + 1
    ttk.Label(body, text=f"The exchange asks for your permission. Read all {lines} lines before you allow it."
              ).pack(anchor="w")
    answer = []
    row = ttk.Frame(body)
    row.pack(side="bottom", fill="x")  # Packed first, so a small window never hides the buttons.
    frame = ttk.Frame(body)
    frame.pack(fill="both", expand=True, pady=8)
    text = tk.Text(frame, height=20, width=88, wrap="word")
    bar = ttk.Scrollbar(frame, command=text.yview)
    text.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    text.insert("1.0", description)
    text.configure(state="disabled")

    def finish(allowed):
        answer.append(allowed)
        dialog.destroy()

    refuse = ttk.Button(row, text="Do not allow", command=lambda: finish(False))
    refuse.pack(side="left", padx=(0, 8))
    ttk.Button(row, text="Allow this step", command=lambda: finish(True)).pack(side="left")
    dialog.bind("<Escape>", lambda event: finish(False))
    refuse.focus_set()
    dialog.grab_set()
    window.wait_window(dialog)
    return answer == [True]


def ask_reconcile_external(window, interface):
    """Explicit Owner reconciliation dialog for unconfirmed external/remote effects."""
    dialog = tk.Toplevel(window)
    dialog.title("Reconcile external effects")
    dialog.transient(window)
    body = ttk.Frame(dialog, padding=12)
    body.pack(fill="both", expand=True)
    footer = ttk.Frame(body)
    footer.pack(side="bottom", fill="x", pady=(10, 0))
    close_btn = ttk.Button(footer, text="Close", command=dialog.destroy)
    close_btn.pack(side="right")
    content = ttk.Frame(body)
    content.pack(fill="both", expand=True)

    def render():
        for child in content.winfo_children():
            child.destroy()
        store = interface.external_store
        if not store.healthy:
            ttk.Label(content, text=f"The pending external-effects record is unreadable:\n{store.error}\n\n"
                      "Inspect GitHub and origin manually before resetting this record.",
                      wraplength=600).pack(anchor="w", pady=(0, 8))
            ttk.Button(content, text="I checked externally — reset record",
                       command=lambda: (interface.reset_corrupt_external(), dialog.destroy())).pack(anchor="w")
            return
        if not store.effects:
            ttk.Label(content, text="All pending external effects have been reconciled.").pack(anchor="w")
            return
        ttk.Label(content, text="Bridge cannot automatically verify external Pull Requests or remote pushes. "
                  "Inspect each target below, then mark it verified only after checking externally.",
                  wraplength=640).pack(anchor="w", pady=(0, 8))
        for eff in store.effects:
            row = ttk.Frame(content, padding=(6, 4), relief="groove", borderwidth=1)
            row.pack(fill="x", pady=3)
            info = (f"{eff.op} [{eff.domain} · {eff.status}] · job #{eff.job_id} · {eff.created_at}\n"
                    f"Target: {eff.target}\n{eff.guidance}")
            ttk.Label(row, text=info, wraplength=480).pack(side="left", fill="x", expand=True)
            ttk.Button(row, text="Mark verified & clear",
                       command=lambda eid=eff.effect_id, tgt=eff.target: (
                           interface.acknowledge_external(eid, tgt), render())).pack(side="right", padx=(8, 0))

    render()
    dialog.bind("<Escape>", lambda _event: dialog.destroy())
    close_btn.focus_set()
    dialog.grab_set()
    window.wait_window(dialog)


def ask_exchange(window):
    """Return pasted text, the path of a ZIP, or None."""
    dialog = tk.Toplevel(window)
    dialog.title("Run Exchange")
    dialog.transient(window)
    body = ttk.Frame(dialog, padding=12)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="Paste the JSON request, or choose an Exchange ZIP.").pack(anchor="w")
    text = tk.Text(body, height=12, width=72)
    text.pack(fill="both", expand=True, pady=8)
    answer = []

    def finish(value):
        if value:
            answer.append(value)
        dialog.destroy()

    def choose():
        selected = filedialog.askopenfilename(title="Select Exchange ZIP", parent=dialog,
                                              filetypes=[("Exchange ZIP", "*.zip")])
        if selected:
            finish(Path(selected))

    row = ttk.Frame(body)
    row.pack(fill="x")
    for label, action in (("Run pasted request", lambda: finish(text.get("1.0", "end").strip())),
                          ("Choose ZIP", choose), ("Cancel", lambda: finish(None))):
        ttk.Button(row, text=label, command=action).pack(side="left", padx=(0, 8))
    text.focus_set()
    dialog.grab_set()
    window.wait_window(dialog)
    return answer[0] if answer else None


def operation_context(action, repo, path, identity):
    context = f"LLM Bridge {bridge.VERSION}{source_label()}\n{action} · {repo.name} · {path.name}"
    if identity:
        context += f"\nBranch {identity['branch']}\nHEAD {identity['head']}"
    return context


def capture_failure(error):
    if isinstance(error, bridge.Rejected):
        return str(error)
    if isinstance(error, FileExistsError):
        guidance = "Choose a new ZIP filename."
    elif isinstance(error, PermissionError):
        guidance = "Close tools using the files or select a writable destination, then retry."
    else:
        guidance = "Copy this result for your specialist."
    return f"{guidance}\n{bridge.diagnostic(error)}"


def uncertain_failure(error):
    return ("Bridge could not confirm the result. Keep the checkout and copy this report "
            f"to your specialist before retrying.\n{bridge.diagnostic(error)}")


def with_notices(report, notices):
    return report + ("\n\n" + "\n".join(notices) if notices else "")


def source_label():
    try:
        source = Path(__file__).with_name("SOURCE.txt").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""
    return f" ({source[:12]})" if re.fullmatch(r"[a-f0-9]{40}", source) else ""


def acquire_instance():
    """Hold the one interface lock of this user until the process ends.

    The descriptor is never closed here. So a running operation keeps the lock
    even if the window has already disappeared.
    """
    root = bridge.candidate_module("journal_store").default_state_root()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return bridge.acquire_lock(root / "interface.lock", (
        "LLM Bridge is already open. Use the open window. If it was just closed, it may still be "
        "finishing an operation; wait a moment and start it again."))


def main():
    if tk is None:
        print(f"LLM Bridge requires Tkinter for its desktop interface: {TK_IMPORT_ERROR}", file=sys.stderr)
        return 2
    window = tk.Tk()
    if sys.argv[1:] == ["--smoke"]:
        app = App(window)
        window.update()
        assert bridge.VERSION in window.title() and app.selection.get() and app.report.get("1.0", "end").strip()
        window.destroy()
        return 0
    try:
        acquire_instance()
    except bridge.Busy as error:
        window.withdraw()
        messagebox.showinfo("LLM Bridge is already open", str(error))
        return 0
    except Exception as error:
        window.withdraw()
        messagebox.showerror("LLM Bridge could not start", (
            f"Bridge cannot use its private data folder.\n{bridge.failure_detail(error)}"))
        return 1
    App(window)
    window.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
