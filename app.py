"""Owner interface for LLM Bridge."""
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from uuid import uuid4

import bridge


class App:
    def __init__(self, window):
        self.window = window
        self.repo = None
        self.output = None
        self.clip = ""
        self.commit_message = ""
        self.results = queue.Queue()
        self.busy = False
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
        self.copy = ttk.Button(footer, text="Copy result", command=self.copy_result,
                               state="disabled")
        self.copy.pack(side="left", padx=(0, 8))
        self.copy_commit = ttk.Button(footer, text="Copy commit message",
                                      command=lambda: self.copy_text(self.commit_message), state="disabled")
        self.copy_commit.pack(side="left")
        self.show("Select a repository on a dedicated mission branch (not main or master). "
                  "Commit or preserve existing changes in GitHub Desktop before capture or apply.")
        window.after(100, self.poll)

    def close(self):
        if self.busy:
            messagebox.showinfo("Operation running", "Wait for the result before closing Bridge.")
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
        if self.repo is None:
            self.select()
        if self.repo is None:
            return
        selected = filedialog.askopenfilename(title="Select mission ZIP", filetypes=[("Mission ZIP", "*.zip")])
        if selected:
            self.launch(self.apply_result, self.repo, Path(selected))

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
        commit = ""
        try:
            with bridge.GitRuntime() as runtime:
                applied = bridge.apply(repo, path, notify=notices.append,
                                       describe=identity.update, runtime=runtime)
        except bridge.ApplyFailed as error:
            result = str(error)
        except bridge.Rejected as error:
            result = f"Rejected: {error}"
        except Exception as error:
            result = uncertain_failure(error)
        else:
            paths = "\n".join(f"{'A' if c.old is None else 'D' if c.new is None else 'M'} {c.path}"
                              for c in applied.changes)
            result = applied.summary() + "\n\n" + paths
            if applied.readiness is bridge.Readiness.READY:
                commit = applied.commit_message
                result += f"\n\nSuggested commit message\n{commit}"
        context = operation_context("Apply", repo, path, identity)
        return with_notices(result + "\n\n" + context, notices), commit, None

    def clear_result(self):
        self.output = None
        self.clip = self.commit_message = ""
        for button in (self.folder, self.copy, self.copy_commit):
            button.configure(state="disabled")

    def launch(self, operation, *args):
        self.busy = True
        self.clear_result()
        self.show("Working… Keep editors and Git operations paused until the result appears.")
        for button in self.buttons:
            button.configure(state="disabled")

        def worker():
            try:
                self.results.put(operation(*args))
            except Exception as error:
                message = uncertain_failure(error)
                self.results.put((message, "", None))

        try:
            threading.Thread(target=worker, daemon=True).start()
        except Exception as error:
            # A failed start must not leave the interface permanently busy.
            self.results.put((uncertain_failure(error), "", None))

    def poll(self):
        try:
            report, self.commit_message, output = self.results.get_nowait()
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
            if os.name == "nt":
                os.startfile(self.output)
            else:
                subprocess.Popen(["xdg-open", str(self.output)])
        except OSError as error:
            messagebox.showerror("Could not open folder", bridge.diagnostic(error))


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


def main():
    window = tk.Tk()
    if sys.argv[1:] == ["--smoke"]:
        app = App(window)
        window.update()
        assert bridge.VERSION in window.title() and app.selection.get()
        window.destroy()
        return
    App(window)
    window.mainloop()


if __name__ == "__main__":
    main()
