"""Owner interface for LLM Bridge."""
import bridge  # First, because it stops with a clear message when Python is too old.

from functools import partial
from pathlib import Path
import queue
import re
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from uuid import uuid4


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
        window.title(f"LLM Bridge {bridge.VERSION}{source_label()}")
        window.minsize(760, 400)
        window.protocol("WM_DELETE_WINDOW", self.close)
        body = ttk.Frame(window, padding=18)
        body.pack(fill="both", expand=True)
        self.selection = tk.StringVar(value="No repository selected")
        ttk.Label(body, textvariable=self.selection, wraplength=560).pack(anchor="w", pady=(0, 12))
        row = ttk.Frame(body)
        row.pack(fill="x")
        self.buttons = []
        for label, action in (
            ("Select repository", self.select),
            ("Sync repository", self.sync),
            ("Capture for specialist", self.capture),
            ("Apply mission", self.receive),
            ("Prepare Patch Candidate", self.patch),
            ("Recover Candidates", self.recover),
        ):
            button = ttk.Button(row, text=label, command=action)
            button.pack(side="left", padx=(0, 8))
            self.buttons.append(button)
        self.report = tk.Text(body, height=12, wrap="word", state="disabled", padx=8, pady=8)
        self.report.pack(fill="both", expand=True, pady=12)
        footer = ttk.Frame(body)
        footer.pack(fill="x")
        self.folder = ttk.Button(footer, text="Open capture folder", command=self.open_output,
                                 state="disabled")
        self.folder.pack(side="left", padx=(0, 8))
        self.open_candidate = ttk.Button(footer, text="Open Candidate folder",
                                         command=lambda: self.launch(self.candidate), state="disabled")
        self.open_candidate.pack(side="left", padx=(0, 8))
        self.copy = ttk.Button(footer, text="Copy result", command=self.copy_result,
                               state="disabled")
        self.copy.pack(side="left", padx=(0, 8))
        self.copy_commit = ttk.Button(footer, text="Copy commit message",
                                      command=lambda: self.copy_text(self.commit_message), state="disabled")
        self.copy_commit.pack(side="left")
        self.show("Select a repository on any branch. A mission for main or master is prepared in a "
                  "separate Candidate folder, so your checkout stays unchanged. Commit or preserve "
                  "existing changes in GitHub Desktop before capture or apply.")
        window.after(100, self.poll)

    def close(self):
        if self.busy:
            messagebox.showinfo("Bridge is still working", (
                "Bridge may be changing files, so it cannot stop safely now. Wait for the result. "
                "Then you can close this window."))
        else:
            self.window.destroy()

    def select(self):
        selected = filedialog.askdirectory(title="Select the Git repository root")
        if selected:
            self.repo = Path(selected)
            self.selection.set(str(self.repo))
            self.clear_result()
            self.show(f"Selected {self.repo.name}. Sync, capture a snapshot or select a mission.")

    def sync(self):
        if self.repo is None:
            self.select()
        if self.repo is not None:
            self.launch(self.sync_result, self.repo)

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
        selected = filedialog.asksaveasfilename(
            title="Save specialist ZIP outside the repository", defaultextension=".zip",
            filetypes=[("Specialist ZIP", "*.zip")],
            initialfile=f"specialist-{self.repo.name}-{uuid4().hex[:8]}.zip",
        )
        if selected:
            self.launch(self.capture_result, self.repo, Path(selected))

    def receive(self):
        self.use_mission(self.apply_result)

    def patch(self):
        self.use_mission(self.patch_result)

    def use_mission(self, operation):
        if self.repo is None:
            self.select()
        if self.repo is None:
            return
        selected = filedialog.askopenfilename(title="Select mission ZIP", filetypes=[("Mission ZIP", "*.zip")])
        if selected:
            self.launch(operation, self.repo, Path(selected))

    def recover(self):
        self.launch(self.recover_result, self.repo)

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
    def apply_result(repo, path):
        notices, identity = [], {}
        commit, candidate = "", None
        try:
            with bridge.GitRuntime() as runtime:
                applied = bridge.apply(repo, path, notify=notices.append,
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
        try:
            with bridge.GitRuntime() as runtime:
                report = bridge.recover_candidates(runtime=runtime, repo=repo).summary()
        except bridge.Rejected as error:
            report = rejection(error)
        except Exception as error:
            report = uncertain_failure(error)
        else:
            if repo is None:
                report += "\n\nTo check a Direct Apply too, select its repository and recover again."
        return f"{report}\n\nLLM Bridge {bridge.VERSION}{source_label()}\nRecover Candidates", "", None

    def clear_result(self):
        self.output = None
        self.clip = self.commit_message = ""
        self.candidate = None
        for button in (self.folder, self.open_candidate, self.copy, self.copy_commit):
            button.configure(state="disabled")

    def launch(self, operation, *args):
        if self.busy:
            return  # A second event can arrive before the buttons are disabled.
        self.busy = True
        self.clear_result()
        self.show("Working… Keep editors and Git operations paused until the result appears.")
        for button in self.buttons:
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
            # A failed start must not leave the interface permanently busy.
            self.results.put((uncertain_failure(error), "", None))

    def poll(self):
        try:
            report, self.commit_message, output, *candidate = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            self.clip = report
            self.show(report)
            if self.commit_message:
                self.copy_commit.configure(state="normal")
            if output is not None:
                self.output = output
                self.folder.configure(state="normal")
            if candidate and candidate[0] is not None:
                self.candidate = candidate[0]
                self.open_candidate.configure(state="normal")
            for button in [*self.buttons, self.copy]:
                button.configure(state="normal")
        self.window.after(100, self.poll)

    def show(self, text):
        self.report.configure(state="normal")
        self.report.delete("1.0", "end")
        self.report.insert("1.0", text)
        self.report.configure(state="disabled")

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
    window = tk.Tk()
    if sys.argv[1:] == ["--smoke"]:
        app = App(window)
        window.update()
        assert bridge.VERSION in window.title() and app.selection.get()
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
