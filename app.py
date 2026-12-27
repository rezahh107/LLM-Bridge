"""Owner interface for LLM Bridge."""
import bridge  # First, because it stops with a clear message when Python is too old.

from functools import partial
from pathlib import Path
import queue
import re
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, simpledialog, ttk
from uuid import uuid4


class App:
    def __init__(self, window):
        self.window = window
        self.repo = None
        self.repo_kind = "none"
        self.branch_name = ""
        self.output = None
        self.clip = ""
        self.commit_message = ""
        self.results = queue.Queue()
        self.busy = False
        self.candidate = None
        self.recovery_visible = False
        self.recovery_locked = False
        self.recovery_attempt = False
        self.recovery_in_flight = False
        window.title(f"LLM Bridge {bridge.VERSION}{source_label()}")
        window.minsize(820, 520)
        window.protocol("WM_DELETE_WINDOW", self.close)

        body = ttk.Frame(window, padding=12)
        body.pack(fill="both", expand=True)

        purpose = ttk.Frame(body)
        purpose.pack(fill="x", pady=(0, 7))
        ttk.Label(
            purpose,
            text="Safely exchange Git project files with an AI specialist who cannot access GitHub.",
            wraplength=640,
        ).pack(side="left", fill="x", expand=True)
        self.guide_button = ttk.Button(
            purpose, text="Quick Guide (60s)", command=self.open_quick_guide
        )
        self.guide_button.pack(side="right", padx=(8, 0))

        context = ttk.Frame(body)
        context.pack(fill="x", pady=(0, 8))
        self.selection = tk.StringVar(value="No repository selected")
        ttk.Label(context, textvariable=self.selection, wraplength=760, justify="left").pack(anchor="w")
        self.branch_status = tk.StringVar(
            value="No repository selected — Select a project folder to enable repository actions."
        )
        ttk.Label(context, textvariable=self.branch_status, wraplength=760, justify="left").pack(
            anchor="w", pady=(2, 5)
        )

        top_actions = ttk.Frame(context)
        top_actions.pack(fill="x")
        self.select_button = ttk.Button(top_actions, text="Select repository", command=self.select)
        self.select_button.pack(side="left", padx=(0, 7))
        self.sync_button = ttk.Button(top_actions, text="Sync repository", command=self.sync)
        self.sync_button.pack(side="left", padx=(0, 7))
        self.refresh_button = ttk.Button(
            top_actions, text="Refresh", command=self.refresh, state="disabled"
        )
        self.refresh_button.pack(side="left")

        self.notebook = ttk.Notebook(body)
        self.notebook.pack(fill="x", pady=(0, 8))
        main_tab = ttk.Frame(self.notebook, padding=10)
        tools_tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(main_tab, text="Main Workflow")
        self.notebook.add(tools_tab, text="More Tools & Recovery")

        ttk.Label(
            main_tab, text="STEP 1 · Create the specialist handoff",
            font=("TkDefaultFont", 10, "bold"),
        ).pack(anchor="w", pady=(0, 4))
        step_one = ttk.Frame(main_tab)
        step_one.pack(fill="x", pady=(0, 9))
        self.capture_button = ttk.Button(step_one, text="Capture for specialist", command=self.capture)
        self.capture_button.pack(side="left", padx=(0, 12))
        ttk.Label(step_one, text="External ZIP only").pack(side="left")

        ttk.Label(
            main_tab, text="STEP 2 · Verify and apply the returned Mission ZIP",
            font=("TkDefaultFont", 10, "bold"),
        ).pack(anchor="w", pady=(0, 4))
        step_two = ttk.Frame(main_tab)
        step_two.pack(fill="x")
        self.apply_button = ttk.Button(
            step_two, text="Apply mission", command=self.receive, default="active"
        )
        self.apply_button.pack(side="left", padx=(0, 12))
        self.apply_impact = tk.StringVar(value="Select a repository first")
        ttk.Label(step_two, textvariable=self.apply_impact).pack(side="left")

        self.recovery_bar = ttk.Frame(
            main_tab, padding=(8, 6), relief="solid", borderwidth=1
        )
        ttk.Label(
            self.recovery_bar,
            text="Recovery is required before another commit or capture.",
            font=("TkDefaultFont", 9, "bold"),
        ).pack(side="left", padx=(0, 10))
        self.direct_recover_button = ttk.Button(
            self.recovery_bar, text="Recover Candidates", command=self.recover
        )
        self.direct_recover_button.pack(side="right")
        self.recovery_bar.pack_forget()

        def add_tool_row(parent, label, command, description, impact):
            row = ttk.Frame(parent)
            row.pack(fill="x", pady=4)
            button = ttk.Button(row, text=label, command=command, width=24)
            button.pack(side="left", padx=(0, 12))
            details = ttk.Frame(row)
            details.pack(side="left", fill="x", expand=True)
            ttk.Label(details, text=description, wraplength=600, justify="left").pack(anchor="w")
            ttk.Label(
                details, text=f"Impact: {impact}", font=("TkDefaultFont", 9, "bold")
            ).pack(anchor="w", pady=(1, 0))
            return button

        self.patch_button = add_tool_row(
            tools_tab, "Prepare Patch Candidate", self.patch,
            "Prepare an isolated copy of a Mission ZIP without touching your checkout.",
            "External folder only",
        )
        self.exchange_button = add_tool_row(
            tools_tab, "Run Exchange", self.exchange,
            "Run a JSON request or Exchange ZIP; each external effect needs explicit approval. "
            "GitHub-only needs no repository; repository steps do.",
            "Per-effect approval; GitHub-only needs no repo; repository steps do",
        )
        self.inspect_button = add_tool_row(
            tools_tab, "Check Snapshot", self.inspect,
            "Verify a Snapshot ZIP or unpacked Snapshot without changing project files.",
            "Read-only; no repository selection needed",
        )
        self.recover_button = add_tool_row(
            tools_tab, "Recover Candidates", self.recover,
            "Recover interrupted Candidates and unfinished Direct Apply operations.",
            "Recovery / cleanup; repository needed only for Direct Apply",
        )

        # Preserve the original public widget collection and exact label order for qualification.
        self.buttons = [
            self.select_button, self.sync_button, self.capture_button, self.apply_button,
            self.patch_button, self.recover_button, self.inspect_button, self.exchange_button,
        ]

        # Pack the footer before the expanding report: small windows and high DPI must not clip it.
        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x", pady=(7, 0))
        self.folder = ttk.Button(
            footer, text="Open capture folder", command=self.open_output, state="disabled"
        )
        self.folder.pack(side="left", padx=(0, 7))
        self.open_candidate = ttk.Button(
            footer, text="Open Candidate folder",
            command=lambda: self.launch(self.candidate), state="disabled",
        )
        self.open_candidate.pack(side="left", padx=(0, 7))
        self.copy = ttk.Button(footer, text="Copy result", command=self.copy_result, state="disabled")
        self.copy.pack(side="left", padx=(0, 7))
        self.copy_commit = ttk.Button(
            footer, text="Copy commit message",
            command=lambda: self.copy_text(self.commit_message), state="disabled",
        )
        self.copy_commit.pack(side="left")

        report_frame = ttk.Frame(body)
        report_frame.pack(fill="both", expand=True)
        self.report = tk.Text(
            report_frame, height=9, wrap="word", state="disabled", padx=10, pady=8
        )
        report_scroll = ttk.Scrollbar(
            report_frame, orient="vertical", command=self.report.yview
        )
        self.report.configure(yscrollcommand=report_scroll.set)
        report_scroll.pack(side="right", fill="y")
        self.report.pack(side="left", fill="both", expand=True)

        self.report.tag_configure(
            "empty_heading", font=("TkDefaultFont", 11, "bold"), foreground="#172033",
            spacing1=2, spacing3=4,
        )
        self.report.tag_configure(
            "flow", font=("TkDefaultFont", 10, "bold"), foreground="#172033",
            background="#eef2f7", lmargin1=6, lmargin2=6, rmargin=6,
            spacing1=4, spacing3=7,
        )
        self.report.tag_configure("steps", foreground="#263449", lmargin1=8, lmargin2=8)
        self.report.tag_configure("muted", foreground="#526174")
        self.report.tag_configure(
            "banner_success", background="#edf7ef", foreground="#174d2b",
            font=("TkDefaultFont", 10, "bold"), lmargin1=6, lmargin2=6, rmargin=6,
        )
        self.report.tag_configure(
            "banner_busy", background="#edf4ff", foreground="#173e75",
            font=("TkDefaultFont", 10, "bold"), lmargin1=6, lmargin2=6, rmargin=6,
        )
        self.report.tag_configure(
            "banner_rejected", background="#fff5df", foreground="#70420a",
            font=("TkDefaultFont", 10, "bold"), lmargin1=6, lmargin2=6, rmargin=6,
        )
        self.report.tag_configure(
            "banner_partial", background="#feecec", foreground="#8f1d1d",
            font=("TkDefaultFont", 10, "bold"), lmargin1=6, lmargin2=6, rmargin=6,
        )
        self.report.tag_configure(
            "banner_review", background="#fff0e5", foreground="#853b12",
            font=("TkDefaultFont", 10, "bold"), lmargin1=6, lmargin2=6, rmargin=6,
        )
        self.report.tag_configure(
            "banner_recovery", background="#fff6df", foreground="#70420a",
            font=("TkDefaultFont", 10, "bold"), lmargin1=6, lmargin2=6, rmargin=6,
        )
        self.report.tag_configure("report_divider", foreground="#8290a3", spacing1=3, spacing3=5)

        self._update_repository_context()
        self._update_action_states()
        self._show_empty_report()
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
        if not selected:
            return
        self.repo = Path(selected)
        self.clear_result()
        self._update_repository_context()
        self._update_action_states()
        if self.repo_kind == "not_git":
            self.show(
                "Not a Git repository. Select the project's top-level folder containing its .git marker.",
                state="rejected",
            )
        else:
            self.show(
                f"Selected repository {self.repo.name}. Choose Capture for specialist or Apply mission."
            )

    def refresh(self):
        if self.repo is None:
            return
        self._update_repository_context()
        self._update_action_states()
        self.show(f"Repository status refreshed.\n{self.branch_status.get()}")

    def _has_repository(self):
        """Return Git repository validity, including a detached checkout."""
        if self.repo is None:
            return False
        kind, _branch, _message = repository_status(self.repo)
        return kind not in {"none", "not_git"}

    def _has_operational_branch(self):
        """A local branch is required for repository operations, but not for Refresh."""
        if self.repo is None:
            return False
        kind, _branch, _message = repository_status(self.repo)
        return kind not in {"none", "not_git", "detached"}

    def _update_repository_context(self):
        self.repo_kind, self.branch_name, status = repository_status(self.repo)
        self.selection.set(str(self.repo) if self.repo is not None else "No repository selected")
        self.branch_status.set(status)
        if self.repo_kind == "protected":
            self.apply_impact.set("External folder only (safe on main)")
        elif self.repo_kind == "detached":
            self.apply_impact.set("Switch to a local branch before applying")
        elif self.repo_kind in {"none", "not_git"}:
            self.apply_impact.set("Select a valid Git repository first")
        else:
            self.apply_impact.set("Can modify checkout")

    def _update_action_states(self):
        if self.busy:
            for button in self.buttons:
                button.configure(state="disabled")
            self.refresh_button.configure(state="disabled")
            self.direct_recover_button.configure(state="disabled")
            return
        self.select_button.configure(state="normal")
        repository_selected = self._has_repository() and not self.recovery_locked
        branch_ready = self._has_operational_branch() and not self.recovery_locked
        for button in (
            self.sync_button, self.capture_button, self.apply_button, self.patch_button,
        ):
            button.configure(state="normal" if branch_ready else "disabled")
        self.refresh_button.configure(
            state="normal" if repository_selected else "disabled"
        )
        for button in (self.recover_button, self.inspect_button, self.exchange_button):
            button.configure(state="normal")
        self.direct_recover_button.configure(
            state="normal" if self.recovery_visible else "disabled"
        )

    def open_quick_guide(self):
        guide = Path(__file__).with_name("QUICK_GUIDE.html")
        if not guide.is_file():
            messagebox.showerror(
                "Quick Guide unavailable",
                f"The offline guide is missing from this folder:\n{guide}",
                parent=self.window,
            )
            return
        try:
            opened = webbrowser.open(guide.resolve().as_uri())
        except Exception as error:
            messagebox.showerror(
                "Could not open Quick Guide",
                f"Open this file manually:\n{guide}\n\n{type(error).__name__}: {error}",
                parent=self.window,
            )
            return
        if not opened:
            messagebox.showerror(
                "Could not open Quick Guide",
                f"Open this file manually in your browser:\n{guide}",
                parent=self.window,
            )

    def sync(self):
        if self._has_operational_branch():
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
        if not self._has_operational_branch():
            return
        if stage_branch(self.repo):
            folder = filedialog.askdirectory(
                title="Save the Stage Snapshot in a folder outside the repository"
            )
            if folder:
                self.launch(self.stage_capture_result, self.repo, Path(folder))
            return
        selected = filedialog.asksaveasfilename(
            title="Save specialist ZIP outside the repository", defaultextension=".zip",
            filetypes=[("Specialist ZIP", "*.zip")],
            initialfile=f"specialist-{self.repo.name}-{uuid4().hex[:8]}.zip",
        )
        if selected:
            self.launch(self.capture_result, self.repo, Path(selected))

    def receive(self):
        self.use_mission(self.apply_result, stage=self.stage_apply_result)

    def patch(self):
        self.use_mission(self.patch_result)

    def use_mission(self, operation, stage=None):
        if not self._has_operational_branch():
            return
        selected = filedialog.askopenfilename(
            title="Select mission ZIP", filetypes=[("Mission ZIP", "*.zip")]
        )
        if not selected:
            return
        if stage is not None and bridge.candidate_module("stage_package").parse_zip_name(
            Path(selected).name
        ):
            key = simpledialog.askstring(
                "APPLY-KEY", "Paste the APPLY-KEY for this Stage Mission:", parent=self.window
            )
            if key:
                self.launch(stage, self.repo, Path(selected), key)
            return
        self.launch(operation, self.repo, Path(selected))

    def inspect(self):
        selected = filedialog.askopenfilename(
            title="Select a Snapshot ZIP, or snapshot.json in an unpacked folder",
            filetypes=[("Snapshot", "*.zip snapshot.json")])
        if selected:
            path = Path(selected)
            self.launch(self.inspect_result, path.parent if path.name == "snapshot.json" else path)

    def exchange(self):
        """Take a pasted request or a ZIP, and ask about every step that has an effect."""
        source = ask_exchange(self.window)
        if source is None:
            return
        module = bridge.candidate_module("exchange")
        try:
            request = module.read_request(source)
        except bridge.Rejected as error:
            self.clear_result()
            self.clip = module.quote_triggers(rejection(error))
            self.show(self.clip)
            self._update_action_states()
            return
        except OSError as error:
            self.clear_result()
            self.clip = module.quote_triggers(f"Rejected: {bridge.diagnostic(error)}")
            self.show(self.clip, state="rejected")
            self._update_action_states()
            return
        allowed = frozenset(
            step.name for step in request.effects
            if ask_permission(self.window, module.approval_text(step))
        )
        folder = filedialog.askdirectory(
            title="Save the answer in a folder outside the repository"
        )
        if folder:
            self.launch(self.exchange_result, request, self.repo, Path(folder), allowed)

    def recover(self):
        self.recovery_attempt = True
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
            return
        self.busy = True
        self.recovery_in_flight = bool(getattr(self, "recovery_attempt", False))
        self.recovery_attempt = False
        self.clear_result()
        for button in [*self.buttons, getattr(self, "refresh_button", None),
                       getattr(self, "direct_recover_button", None)]:
            if button is not None:
                button.configure(state="disabled")
        self.show(
            "Bridge is performing the requested operation. Keep editors and GitHub Desktop paused.",
            state="busy",
        )

        def worker():
            try:
                self.results.put(operation(*args))
            except BaseException as error:
                self.results.put((uncertain_failure(error), "", None))

        try:
            threading.Thread(target=worker, name="bridge-operation", daemon=False).start()
        except Exception as error:
            # Thread.start failed synchronously: the operation callable never ran.
            report = (
                "Bridge could not confirm the result because the operation thread did not start. "
                "No repository operation was started and no project files were changed.\n"
                + bridge.diagnostic(error)
            )
            self.results.put((report, "", None))

    def poll(self):
        try:
            report, self.commit_message, output, *candidate = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            # UI banners are presentation-only: preserve the clean technical clipboard payload.
            report = bridge.candidate_module("exchange").quote_triggers(report)
            self.clip = report
            was_recovery = self.recovery_in_flight
            self.recovery_in_flight = False
            self.show(report)
            if was_recovery and not recovery_still_pending(report):
                self.recovery_locked = False
                self._set_recovery_visibility(False)
            if self.commit_message:
                self.copy_commit.configure(state="normal")
            if output is not None:
                self.output = output
                self.folder.configure(state="normal")
            if candidate and candidate[0] is not None:
                self.candidate = candidate[0]
                self.open_candidate.configure(state="normal")
            self._update_repository_context()
            self._update_action_states()
            self.copy.configure(state="normal")
        self.window.after(100, self.poll)

    def _show_empty_report(self):
        self.report.configure(state="normal")
        self.report.delete("1.0", "end")
        self.report.insert("end", "How the handoff loop works\n", "empty_heading")
        self.report.insert(
            "end",
            "[Your Project (Repo)]  →  Snapshot ZIP  →  [Specialist works offline]  →  "
            "Mission ZIP  →  [Bridge verifies]  →  [You commit in GitHub Desktop]\n\n",
            "flow",
        )
        self.report.insert("end", "1.  Select repository — choose the project's Git root.\n", "steps")
        self.report.insert(
            "end", "2.  Capture for specialist — review and share the external Snapshot ZIP.\n",
            "steps",
        )
        self.report.insert(
            "end", "3.  Apply mission & commit in GitHub Desktop — review the verified result first.\n",
            "steps",
        )
        self.report.insert(
            "end",
            "\nBridge never commits or pushes for you. Use the tabs above for the main workflow, "
            "independent tools and recovery.\n",
            "muted",
        )
        self.report.configure(state="disabled")
        self.clip = ""
        self._set_recovery_visibility(False)

    def show(self, text, state=None):
        if not hasattr(self, "report"):
            return
        if not text and state is None:
            self._show_empty_report()
            return
        key, first_line, second_line, tag = lifecycle_presentation(text, state)
        self.report.configure(state="normal")
        self.report.delete("1.0", "end")
        self.report.insert("end", first_line + "\n", tag)
        self.report.insert("end", second_line + "\n", tag)
        self.report.insert("end", "─" * 72 + "\n", "report_divider")
        self.report.insert("end", text.rstrip() + "\n")
        self.report.configure(state="disabled")
        if key in {"partial", "review", "recovery"}:
            self.recovery_locked = True
            self._set_recovery_visibility(True)
        elif key != "busy" and not self.recovery_locked:
            self._set_recovery_visibility(False)

    def _set_recovery_visibility(self, visible):
        if not hasattr(self, "recovery_bar"):
            return
        self.recovery_visible = bool(visible)
        if self.recovery_visible:
            if not self.recovery_bar.winfo_manager():
                self.recovery_bar.pack(fill="x", pady=(8, 0))
            self.direct_recover_button.configure(
                state="disabled" if self.busy else "normal"
            )
        else:
            self.recovery_bar.pack_forget()
            self.direct_recover_button.configure(state="disabled")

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


def repository_status(repo):
    """Read the checkout's HEAD without opening a GitRuntime or mutation lock."""
    if repo is None:
        return (
            "none", "",
            "No repository selected — Select a project folder to enable repository actions.",
        )
    try:
        git_dir = bridge.git_directory(repo)
        head = (git_dir / "HEAD").read_text(encoding="ascii").strip()
    except (bridge.Rejected, OSError, UnicodeError, ValueError):
        return (
            "not_git", "",
            "Not a Git repository — Choose the project's top-level folder containing its .git marker.",
        )
    if head.startswith("ref: refs/heads/"):
        branch = head.removeprefix("ref: refs/heads/")
        if not branch or any(ord(char) < 32 for char in branch):
            return (
                "not_git", "",
                "Not a Git repository — The selected folder has an invalid HEAD reference.",
            )
        if branch in {"main", "master"}:
            return (
                "protected", branch,
                f"Branch: {branch} — Protected: Apply mission prepares a separate Candidate folder; "
                "your checkout stays unchanged.",
            )
        if bridge.STAGE_BRANCH.fullmatch(branch):
            return (
                "stage", branch,
                f"Branch: {branch} — Stage mode: Capture writes a Stage Snapshot; "
                "Apply requires an APPLY-KEY.",
            )
        return (
            "normal", branch,
            f"Branch: {branch} — Direct apply branch: pause GitHub Desktop while Bridge runs.",
        )
    if re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", head):
        return (
            "detached", "",
            "Detached HEAD — Switch to a local branch before starting repository operations.",
        )
    return (
        "not_git", "",
        "Not a Git repository — The selected folder has an unreadable or unsupported HEAD state.",
    )


def recovery_still_pending(report):
    """A complete Recover Candidates result releases the UI lock; uncertain results do not."""
    normalized = " ".join(str(report).upper().replace("_", " ").split())
    return any(marker in normalized for marker in (
        "RECOVERY IS NOT COMPLETE", "RECOVERY REQUIRED", "CLEANUP PENDING",
        "PARTIAL", "REVIEW REQUIRED", "MANUAL REVIEW", "BRIDGE COULD NOT CONFIRM",
        "COULD NOT CONFIRM THE RESULT", "NEEDS ANOTHER ATTEMPT",
    )) or normalized.startswith("REJECTED")


def lifecycle_presentation(report, override=None):
    """Prepare a human summary without modifying the technical report."""
    normalized = " ".join(str(report).upper().replace("_", " ").split())
    if override is not None:
        key = override
    elif (
        "RESTORATION COULD NOT BE VERIFIED" in normalized
        or "RESTORE FAILED" in normalized
        or "PARTIAL" in normalized
    ):
        key = "partial"
    elif "OPERATION THREAD DID NOT START" in normalized:
        key = "rejected"
    elif (
        "REVIEW REQUIRED" in normalized
        or "MANUAL REVIEW" in normalized
        or "COULD NOT CONFIRM THE RESULT" in normalized
        or "BRIDGE COULD NOT CONFIRM" in normalized
    ):
        key = "review"
    elif (
        "RECOVERY REQUIRED" in normalized
        or "CLEANUP PENDING" in normalized
        or "RECOVERY IS NOT COMPLETE" in normalized
        or "NEEDS ANOTHER ATTEMPT" in normalized
    ):
        key = "recovery"
    elif (
        normalized.startswith("REJECTED")
        or "SYNC BLOCKED" in normalized
        or "CAPTURE REJECTED" in normalized
        or "BAD EXCHANGE" in normalized
        or "THE SNAPSHOT COULD NOT BE READ" in normalized
        or "MISSION CANDIDATE WAS NOT CREATED" in normalized
        or "CREATION FAILED" in normalized
    ):
        key = "rejected"
    elif (
        "FOLDER FOR REVIEW ONLY" in normalized
        or "STOPPED AS" in normalized
        or "CANDIDATE IS INCOMPLETE" in normalized
        or "NO LONGER AT ITS MANAGED PATH" in normalized
        or "CANDIDATE FOLDER WAS REMOVED OR MOVED" in normalized
    ):
        key = "review"
    else:
        key = "success"

    if key == "busy":
        return (
            key,
            "Busy / Working — Bridge is performing the requested operation.",
            "Keep editors and GitHub Desktop paused; the window cannot close until Bridge finishes safely.",
            "banner_busy",
        )
    if key == "partial":
        return (
            key,
            "Partial — Restoration could not be verified; leave your checkout and private backup in place.",
            "Click Copy result for your specialist, then use Recover Candidates before committing or retrying.",
            "banner_partial",
        )
    if key == "review":
        return (
            key,
            "Review required — Recovery or verification needs manual review; no commit message is suggested.",
            "Keep the checkout and backup intact, share Copy result with your specialist, and use Recover Candidates.",
            "banner_review",
        )
    if key == "recovery":
        return (
            key,
            "Recovery required / Cleanup pending — Finish the pending recovery before another commit or capture.",
            "Run Recover Candidates now and keep the checkout unchanged until the report confirms a safe state.",
            "banner_recovery",
        )
    if key == "rejected":
        if "DIRTY" in normalized or "UNCOMMITTED" in normalized:
            advice = "Commit or stash existing changes in GitHub Desktop, then retry."
        elif "BRANCH" in normalized or "DETACHED HEAD" in normalized:
            advice = "Switch to the required local branch, click Refresh, and retry."
        elif "SNAPSHOT" in normalized or "NO ROOT" in normalized:
            advice = "Capture a fresh Snapshot from the current repository and select that ZIP."
        else:
            advice = "Resolve the precondition described in the technical report, then retry."
        return (
            key,
            "Rejected — Bridge stopped safely before making the requested repository changes.",
            advice,
            "banner_rejected",
        )

    if "CANDIDATE" in normalized:
        succeeded = "A Candidate is ready for owner review."
        next_step = "Open Candidate folder, inspect its changes in GitHub Desktop, and commit only after review."
    elif "APPLIED AND VERIFIED" in normalized or "CONTINUATION READY" in normalized:
        succeeded = "The mission changes were applied and verified."
        next_step = "Review the result in GitHub Desktop, copy the commit message, then commit deliberately."
    elif "SYNC" in normalized and ("UP TO DATE" in normalized or "SYNCED" in normalized):
        succeeded = "Repository synchronization completed."
        next_step = "Review the branch in GitHub Desktop, then capture a fresh Snapshot for the next handoff."
    elif (
        "SPECIALIST ZIP SAVED" in normalized
        or "STAGE SNAPSHOT" in normalized
        or ("CAPTURE" in normalized and "SAVED" in normalized)
    ):
        succeeded = "The specialist Snapshot ZIP was saved."
        next_step = "Open the capture folder, review the tracked contents, and share the ZIP with your specialist."
    elif "SNAPSHOT" in normalized and ("SAVED" in normalized or "COMPLETE" in normalized):
        succeeded = "The Snapshot was saved or verified."
        next_step = "Open the capture folder, review the tracked contents, and share the ZIP with your specialist."
    elif "EXCHANGE" in normalized:
        succeeded = "The Exchange request finished."
        next_step = "Review the returned answer and saved output before using any of its results."
    else:
        succeeded = "The requested operation completed."
        next_step = "Review the technical report and choose the next action deliberately."
    return "success", f"Success / Ready — {succeeded}", next_step, "banner_success"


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
