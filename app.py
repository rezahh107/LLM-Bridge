"""Owner interface for LLM Bridge."""
import bridge  # First, because it stops with a clear message when Python is too old.

from functools import partial
from pathlib import Path
import os
import queue
import re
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
ACTIONS = {
    "sync_result": "Sync repository", "capture_result": "Capture for specialist",
    "stage_capture_result": "Capture for specialist", "apply_result": "Apply mission",
    "stage_apply_result": "Apply mission", "patch_result": "Prepare Patch Candidate",
    "inspect_result": "Check Snapshot", "exchange_result": "Run Exchange",
    "recover_result": "Recover Candidates", "open_mission_result": "Open Candidate folder",
    "open_patch_result": "Open Candidate folder",
}
REVIEW_MARKS = re.compile(r"REVIEW_REQUIRED|requires review|Review required:|stopped as|"
                          r"could not confirm the result")
CLEANUP_MARKS = re.compile(r"CLEANUP_PENDING|cleanup is pending|recovery or cleanup pending", re.IGNORECASE)
REJECTED_MARKS = re.compile(
    r"(?m)^(?:Rejected:|Sync blocked:|Capture rejected for |ROLLED_BACK:|"
    r"The Snapshot could not be read\.|Mission Candidate was not created)")
EXCHANGE_STATUS = re.compile(r"(?m)^Exchange (\w+)\.")
REJECTION_GUIDANCE = (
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
    exchange = EXCHANGE_STATUS.search(text)
    if exchange and exchange[1] != "OK":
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


class RecoveryEvidence(NamedTuple):
    """What a finished Recover Candidates run proves, and for which repository (None: none selected)."""
    repo_key: str | None
    complete: bool


class Pending(NamedTuple):
    state: str      # partial, review or recovery: the strongest state seen for this key
    blocking: bool  # Repository actions are locked until a complete recovery names this key


def repo_key(repo):
    """One stable name for a repository, so evidence and locks always meet on the same key."""
    if repo is None:
        return None
    try:
        return os.path.normcase(str(Path(repo).resolve()))
    except (OSError, RuntimeError):
        return os.path.normcase(os.path.abspath(str(repo)))


def recovery_slot_present(repo):
    """Read-only look at the active Direct Apply slot. When it cannot be read, assume it exists."""
    try:
        return bridge.file_info(bridge.recovery_path(repo)) is not None
    except Exception:
        return True


def recovery_effect(action, state, report):
    """How a result that needs recovery binds its repository: "block" or "attention" (never a lock)."""
    if state in RECOVERY_STATES and action in DIRECT_ACTIONS and DIRECT_BLOCK.search(report or ""):
        return "block"
    return "attention"


def job_repo(action, args):
    """The repository that a launched operation works on, if it works on one."""
    index = 1 if action == "Run Exchange" else 0
    if action in REPOSITORY_ACTIONS or action in ("Run Exchange", RECOVER):
        value = args[index] if len(args) > index else None
        return value if isinstance(value, Path) else None
    return None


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
        self.job_key, self.job_repo = None, None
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
        self.build_report(body)
        self.build_footer(body)
        self.buttons = [
            self.select_button, self.sync_button, self.capture_button, self.apply_button,
            self.patch_button, self.recover_button, self.inspect_button, self.exchange_button]
        self.needs_repo = [self.sync_button, self.capture_button, self.apply_button, self.patch_button]
        self.refresh_context()
        self.show_overview()
        self.poll_job = window.after(100, self.poll)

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

    def build_report(self, body):
        frame = ttk.Frame(body)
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
        entry = self.pending.get(repo_key(repo)) if repo is not None else None
        return entry is not None and entry.blocking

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
        return max(found, key=lambda item: (item.blocking, RECOVERY_RANK.get(item.state, 0)), default=None)

    def sync_recovery_view(self):
        """Show the first-tab recovery box exactly while something is pending for the selected repository."""
        entry = self.current_pending()
        if entry is None:
            self.recovery_box.grid_remove()
        else:
            if self.busy and self.action == RECOVER:
                note = RECOVERY_NOTES["progress"]
            else:
                note = RECOVERY_NOTES.get(entry.state, RECOVERY_NOTES["recovery"])
            self.recovery_text.configure(text=note + (LOCKED_NOTE if entry.blocking else ""))
            self.recovery_box.grid()
        self.recovery_shown = entry is not None
        self.recovery_button.configure(state="normal" if entry is not None and not self.busy else "disabled")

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

    def update_controls(self):
        if self.busy:
            return
        repository_selected = self.repo_state.kind in REPOSITORY_STATES
        usable = self.repo_state.kind in USABLE and not self.recovery_locked
        for button in self.buttons:
            button.configure(state="disabled" if button in self.needs_repo and not usable else "normal")
        self.refresh_button.configure(state="normal" if repository_selected else "disabled")
        self.select_button.configure(default="normal" if usable else "active")
        self.capture_button.configure(default="active" if usable else "normal")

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

    def sync(self):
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
        if self.repo is None:
            self.select()
        if self.repo is None:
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
        if self.repo is None:
            self.select()
        if self.repo is None:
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
        selected = filedialog.askopenfilename(
            title="Select a Snapshot ZIP, or snapshot.json in an unpacked folder",
            filetypes=[("Snapshot", "*.zip snapshot.json")])
        if selected:
            path = Path(selected)
            self.launch(self.inspect_result, path.parent if path.name == "snapshot.json" else path,
                        action="Check Snapshot")

    def exchange(self):
        """Take a pasted request or a ZIP, and ask about every step that has an effect."""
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
        allowed = frozenset(step.name for step in request.effects
                            if ask_permission(self.window, module.approval_text(step)))
        folder = filedialog.askdirectory(title="Save the answer in a folder outside the repository")
        if folder:
            self.launch(self.exchange_result, request, self.repo, Path(folder), allowed, action="Run Exchange")

    def recover(self):
        self.launch(self.recover_result, self.repo, action=RECOVER)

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
        try:
            answer = bridge.candidate_module("exchange").run(request, repo, folder, allowed=allowed)
        except bridge.Rejected as error:
            report, folder = rejection(error), None
        except Exception as error:
            report, folder = uncertain_failure(error), None
        else:
            saved = f"The answer was saved to {answer.path}" if answer.path else "The answer was NOT saved."
            report, folder = f"Exchange {answer.status}. {saved}\n\n{answer.text}", folder if answer.path else None
        return report, "", folder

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
            button.configure(state="disabled")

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
        self.refresh_context()

    def launch(self, operation, *args, action=None):
        if self.busy:
            return  # A second event can arrive before the buttons are disabled.
        action = action or action_label(operation)
        repo = job_repo(action, args)
        if (action in REPOSITORY_ACTIONS or action == "Run Exchange") and self.locked_for(repo):
            self.show_recovery_block(action)  # Whatever reached this point, a lock cannot be bypassed.
            return
        self.busy = True
        self.clear_result()
        self.action, self.job_repo, self.job_key = action, repo, repo_key(repo)
        self.lifecycle, self.banner = "busy", busy_lines(self.action)
        self.show("Working… Keep editors and Git operations paused until the result appears.")
        for button in [*self.buttons, getattr(self, "recovery_button", None)]:
            if button is not None:
                button.configure(state="disabled")

        def worker():
            try:
                self.results.put(operation(*args))
            except BaseException as error:
                self.results.put((uncertain_failure(error), "", None))

        try:
            # Not a daemon: the interpreter waits for a running change to finish.
            threading.Thread(target=worker, name="bridge-operation", daemon=False).start()
        except Exception as error:
            # Thread.start failed synchronously: the worker never ran, so no repository
            # operation began. Report a safe rejection, not an uncertain operation result.
            self.results.put((
                "Rejected: Bridge operation did not start; no worker was launched, "
                "so no repository action ran.\n" + bridge.diagnostic(error), "", None))

    def poll(self):
        try:
            item = self.results.get_nowait()
        except queue.Empty:
            item = None
        if item is not None:
            try:
                self.finish(item)
            except Exception as error:
                # Presenting a result must never freeze the window, and it must never end a lock.
                self.finish_failed(error)
        self.poll_job = self.window.after(100, self.poll)

    def finish(self, item):
        report, commit, output, *extra = item
        self.busy = False
        self.commit_message = commit
        evidence = next((entry for entry in extra if isinstance(entry, RecoveryEvidence)), None)
        candidate = next((entry for entry in extra if entry is not None
                          and not isinstance(entry, RecoveryEvidence)), None)
        try:
            outcome = classify_result(self.action, report, commit=bool(commit), candidate=candidate is not None)
        except Exception:
            outcome = Outcome(None, "", "")
        complete = (self.action == RECOVER and evidence is not None and evidence.complete is True
                    and evidence.repo_key == self.job_key)
        if self.action == RECOVER and not complete and outcome.state in (None, "success"):
            # The report reads like a success, but nothing proves it. Never show that as one.
            outcome = Outcome(
                "recovery", "Recovery could not be confirmed complete.",
                "Repository actions stay locked where they were. Click Recover Candidates again; "
                "send Copy result to your specialist if it repeats.")
        if outcome.state in ("partial", "review"):
            self.commit_message = ""  # The summary promises that no commit message is offered here.
        self.record_recovery(outcome, complete, report)  # Only holds: they must survive a failure below.
        self.present(report, self.action, outcome)
        if self.commit_message:
            self.copy_commit.configure(state="normal")
        if output is not None:
            self.output = output
            self.folder.configure(state="normal")
        if candidate is not None:
            self.candidate = candidate
            self.open_candidate.configure(state="normal")
        if outcome.state in RECOVERY_STATES:
            self.tabs.select(self.main_tab)
        if complete:
            self.release(self.job_key)  # Last, and only after the result was shown without any failure.
        self.refresh_context()  # Applies the repository and the recovery gates to every control.

    def record_recovery(self, outcome, complete, report):
        key = self.job_key
        if self.action == RECOVER:
            if not complete:
                blocking = key is not None and recovery_slot_present(self.job_repo)
                self.hold(key, outcome.state if outcome.state in RECOVERY_STATES else "recovery", blocking)
        elif self.action in RECORDED_ACTIONS and outcome.state in RECOVERY_STATES:
            effect = recovery_effect(self.action, outcome.state, report)
            self.hold(key, outcome.state, effect == "block" and key is not None)

    def finish_failed(self, error):
        self.busy = False
        report = uncertain_failure(error)
        try:
            self.hold(self.job_key, "review", False)
            self.present(report, self.action, Outcome(
                "review", "Bridge could not confirm the result, so a manual review is needed "
                "(suggested commit message intentionally withheld).",
                "Keep your checkout and its private backup intact, send Copy result to your specialist, "
                "and use Recover Candidates in the Main Workflow tab."))
            self.commit_message = ""
            self.refresh_context()
        except Exception:
            pass  # The window itself is the problem now; polling continues regardless.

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
    try:
        head = (bridge.git_directory(repo) / "HEAD").read_text(encoding="utf-8").strip()
    except (bridge.Rejected, ValueError, OSError):
        return False
    return bridge.STAGE_BRANCH.fullmatch(head.removeprefix("ref: refs/heads/")) is not None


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
