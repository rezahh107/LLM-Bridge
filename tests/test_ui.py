"""The v0.6.0 Owner window: repository context, tabs, result summary, recovery access, guide."""
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
try:
    import tkinter as tk
except ImportError:
    tk = None
import unittest
from unittest.mock import patch

import app
import bridge
import qualify_delivery

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_package", ROOT / "scripts/release_package.py")
release_package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_package)
HAS_TK = unittest.skipUnless(
    tk is not None and os.environ.get("BRIDGE_TEST_TK") == "1", "requires Tkinter and a Tk display")
LABELS = ["Select repository", "Sync repository", "Capture for specialist", "Apply mission",
          "Prepare Patch Candidate", "Recover Candidates", "Check Snapshot", "Run Exchange"]
HEAD = "a" * 40

PAYLOADS = {
    "partial": str(bridge.ApplyFailed("The restoration of bin failed.", restored=False,
                                      readiness=bridge.Readiness.REVIEW_REQUIRED)),
    "recovery": str(bridge.ApplyFailed("The restoration of bin failed.", restored=False,
                                       readiness=bridge.Readiness.REVIEW_REQUIRED,
                                       status="RECOVERY_REQUIRED", guidance="Close editors. Recover.")),
    "review": "Applied and verified 1 changes. " + bridge.Readiness.REVIEW_REQUIRED.guidance(applied=True),
    "cleanup": "Applied and verified 1 changes. " + bridge.Readiness.CLEANUP_PENDING.guidance(applied=True),
    "rejected": "Rejected: Repository has uncommitted changes. Preserve them in GitHub Desktop first.",
    "success": ("Applied and verified 1 changes. " + bridge.Readiness.READY.guidance(applied=True)
                + "\n\nM a.txt\n\nSuggested commit message\nSubject"),
}


def luminance(color):
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first, second):
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def fake_repo(root, head, name="project"):
    path = Path(root) / name
    (path / ".git").mkdir(parents=True)
    (path / ".git" / "HEAD").write_text(head + "\n", encoding="utf-8")
    return path


def buttons(widget):
    for child in widget.winfo_children():
        yield from [child] if child.winfo_class() == "TButton" else buttons(child)


class RepositoryState(unittest.TestCase):
    """The five states are read from .git/HEAD alone, without a lock, a process or a write."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def state(self, head):
        return app.inspect_repository(fake_repo(self.root, head, f"r{len(list(self.root.iterdir()))}"))

    def test_the_five_states_and_their_notes(self):
        notes = {
            "protected": "Protected: Apply mission prepares a separate Candidate folder; "
                         "your checkout stays unchanged.",
            "stage": "Stage mode: Capture writes a Stage Snapshot; Apply requires an APPLY-KEY.",
            "branch": "Direct apply branch: pause GitHub Desktop while Bridge runs.",
        }
        for head, kind, headline in (
                ("ref: refs/heads/main", "protected", "main (protected)"),
                ("ref: refs/heads/master", "protected", "master (protected)"),
                ("ref: refs/heads/stage/ABC-STG-001", "stage", "stage/ABC-STG-001 (stage)"),
                ("ref: refs/heads/feature/x", "branch", "feature/x"),
                ("ref: refs/heads/stage/not-a-stage", "branch", "stage/not-a-stage"),
                (HEAD, "detached", "Detached HEAD")):
            with self.subTest(head=head):
                state = self.state(head)
                self.assertEqual((state.kind, state.headline), (kind, headline))
                if kind in notes:
                    self.assertEqual(state.note, notes[kind])
        self.assertIn("commit", self.state(HEAD).note)
        empty = self.root / "plain"
        empty.mkdir()
        missing = app.inspect_repository(empty)
        self.assertEqual((missing.kind, missing.headline), ("not_git", "Not a Git repository"))
        self.assertEqual(app.inspect_repository(self.root / "absent").kind, "not_git")
        self.assertEqual(app.inspect_repository(None).headline, "Not available yet")
        self.assertEqual(self.state("garbage").kind, "unreadable")
        self.assertNotIn(self.state("garbage").kind, app.USABLE)

    def test_apply_impact_follows_the_branch(self):
        self.assertEqual(self.state("ref: refs/heads/main").impact, "External folder only (safe on main)")
        for head in ("ref: refs/heads/work", "ref: refs/heads/stage/ABC-STG-001"):
            self.assertEqual(self.state(head).impact, "Can modify checkout")
        self.assertEqual(self.state(HEAD).impact, "Unavailable until a branch is checked out")

    def test_reading_the_state_takes_no_lock_and_writes_nothing(self):
        repo = fake_repo(self.root, "ref: refs/heads/main", "locked")
        before = sorted(path.relative_to(repo).as_posix() for path in repo.rglob("*"))
        head = (repo / ".git/HEAD").read_bytes()
        forbidden = AssertionError("A read-only inspection must not take a lock or start a process.")
        with patch.object(bridge, "mutation_lock", side_effect=forbidden), \
                patch.object(bridge, "acquire_lock", side_effect=forbidden), \
                patch.object(subprocess, "Popen", side_effect=forbidden):
            self.assertEqual(app.inspect_repository(repo).kind, "protected")
        self.assertEqual(sorted(path.relative_to(repo).as_posix() for path in repo.rglob("*")), before)
        self.assertEqual((repo / ".git/HEAD").read_bytes(), head)
        self.assertFalse((repo / ".git" / bridge.LOCK_NAME).exists())


class ResultSummary(unittest.TestCase):
    def test_every_lifecycle_state_has_a_two_line_summary(self):
        expected = {"partial": "partial", "recovery": "recovery", "review": "review", "cleanup": "recovery",
                    "rejected": "rejected", "success": "success"}
        for name, state in expected.items():
            with self.subTest(name=name):
                outcome = app.classify_result("Apply mission", PAYLOADS[name], commit=True)
                self.assertEqual(outcome.state, state)
                self.assertTrue(outcome.line1.strip() and outcome.line2.strip())
        self.assertIn("Restoration could not be verified", app.classify_result("Apply mission", PAYLOADS["partial"]).line1)
        self.assertIn("Copy result", app.classify_result("Apply mission", PAYLOADS["partial"]).line2)
        self.assertIn("suggested commit message intentionally withheld",
                      app.classify_result("Apply mission", PAYLOADS["review"]).line1)
        self.assertIn("must finish before your next commit or capture",
                      app.classify_result("Apply mission", PAYLOADS["cleanup"]).line1)
        rejected = app.classify_result("Apply mission", PAYLOADS["rejected"])
        self.assertEqual(rejected.line1, "Stopped safely before changing repository files.")
        self.assertIn("Commit or stash", rejected.line2)
        self.assertTrue(app.classify_result("Apply mission", PAYLOADS["success"], commit=True).line2.startswith("Next:"))

    def test_more_real_messages_are_not_mistaken_for_success(self):
        for action, report, state in (
                ("Apply mission", "ROLLED_BACK: x\nContinuation READY. Resolve it.", "rejected"),
                ("Apply mission", "Bridge could not confirm the result. Keep the checkout.", "review"),
                ("Sync repository", "Sync blocked: Repository has uncommitted changes.", "rejected"),
                ("Capture for specialist", "Capture rejected for repo. Choose a new ZIP filename.", "rejected"),
                ("Prepare Patch Candidate", "Patch Candidate stopped as QUARANTINED. Everything is preserved.", "review"),
                ("Apply mission", "Rejected: RECOVERY_REQUIRED: Bridge recovery is pending in r. "
                 "Continuation REVIEW_REQUIRED.", "recovery"),
                ("Recover Candidates", "Recovery is not complete. The parts named below were left unchanged.", "recovery"),
                ("Recover Candidates", "Nothing needs recovery. No Candidate is recorded.", "success"),
                ("Run Exchange", "Exchange PARTIAL. The answer was saved to x", "rejected"),
                ("Run Exchange", "Exchange OK. The answer was saved to x", "success"),
                ("Check Snapshot", "The Snapshot is complete: 3 files, 0 listed without their content.", "success"),
                ("", "something unknown", None)):
            with self.subTest(report=report[:40]):
                self.assertEqual(app.classify_result(action, report).state, state)

    def test_banner_colors_keep_the_contrast_floor(self):
        self.assertEqual(set(app.BANNER_COLORS), {"success", "busy", "rejected", "partial", "review", "recovery"})
        for state, (background, foreground) in app.BANNER_COLORS.items():
            with self.subTest(state=state):
                self.assertGreaterEqual(contrast(background, foreground), 4.5)
        for color in ("#0b5d1e", "#0b3d91", "#7a4b00", "#9b1c1c", "#444444", "#4a4a4a", "#6e0a0a"):
            self.assertGreaterEqual(contrast(color, "#f0f0f0"), 4.5, color)


class QuickGuide(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "QUICK_GUIDE.html").read_text(encoding="utf-8")

    def test_it_ships_with_the_operational_package(self):
        self.assertTrue((ROOT / "QUICK_GUIDE.html").is_file())
        self.assertEqual(app.guide_path(), ROOT / "QUICK_GUIDE.html")
        self.assertIn("QUICK_GUIDE.html", release_package.CONTENTS)
        self.assertIn("QUICK_GUIDE.html", qualify_delivery.OPERATIONAL)

    def test_it_is_fully_offline(self):
        for forbidden in ("http://", "https://", "//cdn", "<link", " src=", "@import", "url(", "<iframe", "<img"):
            self.assertNotIn(forbidden, self.html, forbidden)
        self.assertLess(len(self.html.encode("utf-8")), 150_000)

    def test_it_has_both_languages_and_the_required_content(self):
        english = self.html.split('id="en"', 1)[1].split('id="fa"', 1)[0]
        persian = self.html.split('id="fa"', 1)[1]
        self.assertIn('lang="fa" dir="rtl"', self.html)
        self.assertIn('lang="en" dir="ltr"', self.html)
        self.assertIn("Vazirmatn", self.html)
        self.assertGreater(persian.count("<bdi"), 20)
        for section in (english, persian):
            self.assertEqual(len(re.findall(r"<dt>", section)), 4)
            self.assertEqual(section.count("<li>"), 3)
            self.assertEqual(section.count("<h2>"), 5)
            for label in LABELS + ["Open capture folder", "Open Candidate folder", "Copy result",
                                   "Copy commit message", "Refresh", "Partial", "Rejected", "Review required",
                                   "Cleanup pending"]:
                self.assertIn(label, section, label)
        for term in ("Repo", "Snapshot ZIP", "Mission ZIP", "Candidate"):
            self.assertIn(f"<dt>{term}</dt>", english)
            self.assertRegex(persian, rf'<dt><bdi dir="ltr" class="latin">{term}</bdi></dt>')

    def test_colors_keep_wcag_aa(self):
        colors = dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})", self.html))
        self.assertGreaterEqual(contrast(colors["text"], colors["bg"]), 4.5)
        for name in ("muted", "head"):
            self.assertGreaterEqual(contrast(colors[name], colors["bg"]), 4.5, name)
        self.assertGreaterEqual(contrast(colors["head"], colors["th-bg"]), 4.5)
        self.assertGreaterEqual(contrast(colors["btn-text"], colors["btn"]), 4.5)
        self.assertGreaterEqual(contrast(colors["btn"], colors["bg"]), 3)
        for name in ("line", "focus"):
            self.assertGreaterEqual(contrast(colors[name], colors["bg"]), 3, name)
        for group in ("ok", "info", "warn", "bad", "act"):
            self.assertGreaterEqual(contrast(colors[f"{group}-text"], colors[f"{group}-bg"]), 4.5, group)
            self.assertGreaterEqual(contrast(colors[f"{group}-line"], colors[f"{group}-bg"]), 3, group)
            self.assertGreaterEqual(contrast(colors[f"{group}-line"], colors["bg"]), 3, group)


class Window(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.window = tk.Tk()
        self.addCleanup(self.window.destroy)
        self.interface = app.App(self.window)
        self.addCleanup(lambda: self.window.after_cancel(self.interface.poll_job))
        self.window.update()

    def button(self, label):
        found, = [b for b in self.interface.buttons if b.cget("text") == label]
        return found

    def select(self, head, name="project"):
        repo = fake_repo(self.root, head, name)
        with patch.object(app.filedialog, "askdirectory", return_value=str(repo)):
            self.interface.select()
        self.window.update()
        return repo

    def feed(self, action, report, commit="", candidate=None):
        interface = self.interface
        interface.action, interface.busy = action, True
        interface.results.put((report, commit, None, candidate) if candidate else (report, commit, None))
        deadline = time.monotonic() + 10
        while interface.busy and time.monotonic() < deadline:  # The window's own poll takes it.
            self.window.update()
            time.sleep(0.01)
        self.assertFalse(interface.busy)
        self.window.update()

    def shown(self):
        return self.interface.report.get("1.0", "end")


@HAS_TK
class Layout(Window):
    def test_top_area_tabs_and_labels(self):
        interface = self.interface
        self.assertEqual([str(b.cget("text")) for b in interface.buttons], LABELS)
        self.assertEqual([interface.tabs.tab(tab, "text") for tab in interface.tabs.tabs()],
                         ["Main Workflow", "More Tools & Recovery"])
        top = {str(b.cget("text")) for b in buttons(interface.strip.master)} - {
            str(b.cget("text")) for b in buttons(interface.main_tab)} - {
            str(b.cget("text")) for b in buttons(interface.tools_tab)}
        self.assertTrue({"Quick Guide (60s)", "Select repository", "Sync repository", "Refresh"} <= top)
        main = {str(b.cget("text")) for b in buttons(interface.main_tab)}
        self.assertEqual(main, {"Capture for specialist", "Apply mission", "Recover Candidates"})
        self.assertEqual({str(b.cget("text")) for b in buttons(interface.tools_tab)},
                         {"Prepare Patch Candidate", "Run Exchange", "Check Snapshot", "Recover Candidates"})
        self.assertEqual([str(c.cget("text")) for c in interface.copy.master.winfo_children()],
                         ["Open capture folder", "Open Candidate folder", "Copy result", "Copy commit message"])
        self.assertIn(PURPOSE_LINE, [str(w.cget("text")) for w in interface.strip.winfo_children()
                                     if w.winfo_class() == "TLabel"])

    def test_the_footer_is_packed_before_the_expanding_report(self):
        footer = self.interface.copy.master
        slaves = footer.master.pack_slaves()
        self.assertEqual(footer.pack_info()["side"], "bottom")
        self.assertLess(slaves.index(footer), slaves.index(self.interface.report.master))
        self.assertEqual(slaves[0], footer)

    def test_the_footer_stays_inside_the_window_at_the_minimum_size_with_a_long_path(self):
        window, interface = self.window, self.interface
        deep = self.root
        for index in range(6):
            deep = deep / f"a-very-long-project-folder-name-{index}"
        self.select("ref: refs/heads/main", "/".join(deep.relative_to(self.root).parts + ("repo",)))
        window.geometry("%dx%d" % window.minsize())
        for tab in (interface.main_tab, interface.tools_tab):
            interface.tabs.select(tab)
            window.update()
            right, bottom = window.winfo_rootx() + window.winfo_width(), window.winfo_rooty() + window.winfo_height()
            for widget in buttons(interface.copy.master):
                self.assertTrue(widget.winfo_ismapped())
                self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), right)
                self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), bottom)
            self.assertGreaterEqual(window.minsize()[0], 820)

    def test_tab_visits_the_window_in_reading_order(self):
        self.select("ref: refs/heads/main")
        interface = self.interface
        interface.copy.configure(state="normal")
        order, widget = [], interface.guide
        for _ in range(80):
            order.append(widget)
            widget = widget.tk_focusNext()
            if widget is interface.guide:
                break
        names = [interface.select_button, interface.sync_button, interface.refresh_button, interface.capture_button,
                 interface.apply_button, interface.report, interface.copy]
        positions = [order.index(item) for item in names]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(order[0], interface.guide)
        self.assertTrue(interface.report.bind("<Tab>"), "The read-only report must not trap Tab.")

    def test_startup_state_explains_the_loop_and_disables_repository_actions(self):
        interface = self.interface
        text = self.shown()
        self.assertIn("How the handoff loop works", text)
        self.assertIn("[Your Project (Repo)] -> Snapshot ZIP -> [Specialist works offline] -> Mission ZIP -> "
                      "[Bridge verifies] -> [You commit in GitHub Desktop]", text)
        for step in ("1. Select repository", "2. Capture for specialist", "3. Apply mission & commit in GitHub Desktop"):
            self.assertIn(step, text)
        self.assertNotIn("dedicated", text)
        self.assertEqual(interface.selection.get(), "No repository selected")
        for label in ("Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate"):
            self.assertTrue(self.button(label).instate(["disabled"]), label)
        self.assertTrue(interface.refresh_button.instate(["disabled"]))
        for label in ("Select repository", "Recover Candidates", "Check Snapshot", "Run Exchange"):
            self.assertTrue(self.button(label).instate(["!disabled"]), label)
        self.assertEqual((interface.clip, str(interface.copy.cget("state"))), ("", "disabled"))
        self.assertFalse(interface.recovery_shown)

    def test_selecting_each_kind_of_folder_updates_the_bar_and_the_actions(self):
        interface = self.interface
        for head, kind, impact, enabled in (
                ("ref: refs/heads/main", "protected", "External folder only (safe on main)", True),
                ("ref: refs/heads/work", "branch", "Can modify checkout", True),
                ("ref: refs/heads/stage/ABC-STG-001", "stage", "Can modify checkout", True),
                (HEAD, "detached", "Unavailable until a branch is checked out", False)):
            with self.subTest(kind=kind):
                repo = self.select(head, kind)
                self.assertEqual(interface.repo_state.kind, kind)
                self.assertEqual(interface.selection.get(), str(repo))
                self.assertEqual(str(interface.apply_impact.cget("text")), "Impact: " + impact)
                self.assertEqual(interface.capture_impact.cget("text"), "Impact: External ZIP only")
                self.assertEqual(interface.note.cget("text"), interface.repo_state.note)
                for label in ("Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate"):
                    self.assertEqual(self.button(label).instate(["!disabled"]), enabled, label)
                self.assertTrue(interface.refresh_button.instate(["!disabled"]))
                self.assertIn(interface.repo_state.headline, self.shown())
        plain = self.root / "plain"
        plain.mkdir()
        with patch.object(app.filedialog, "askdirectory", return_value=str(plain)):
            interface.select()
        self.assertEqual(interface.branch.cget("text"), "Not a Git repository")
        for label in ("Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate"):
            self.assertTrue(self.button(label).instate(["disabled"]), label)
        self.assertTrue(interface.refresh_button.instate(["disabled"]))
        self.assertTrue(self.button("Select repository").instate(["!disabled"]))

    def test_refresh_reads_again_and_nothing_polls_the_repository(self):
        repo = self.select("ref: refs/heads/main")
        interface = self.interface
        (repo / ".git/HEAD").write_text("ref: refs/heads/work\n", encoding="utf-8")
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:  # Several poll cycles of the window.
            self.window.update()
            time.sleep(0.02)
        self.assertEqual(interface.repo_state.kind, "protected")
        with patch.object(bridge, "mutation_lock", side_effect=AssertionError("no lock")):
            interface.refresh_button.invoke()
        self.assertEqual(interface.repo_state.kind, "branch")
        self.assertEqual(interface.apply_impact.cget("text"), "Impact: Can modify checkout")
        self.assertIn("not live", interface.checked.get())


@HAS_TK
class Results(Window):
    STATES = {"partial": "partial", "recovery": "recovery", "review": "review", "cleanup": "recovery",
              "rejected": "rejected", "success": "success"}

    def test_each_state_shows_its_banner_tag_above_the_technical_report(self):
        interface = self.interface
        for name, state in self.STATES.items():
            with self.subTest(name=name):
                self.feed("Apply mission", PAYLOADS[name], "Subject" if name == "success" else "")
                self.assertIn(f"banner_{state}", interface.report.tag_names("1.0"))
                line1, line2 = interface.banner
                self.assertTrue(self.shown().startswith(line1 + "\n" + line2))
                self.assertTrue(self.shown().strip().endswith(interface.clip.strip()))

    def test_copy_result_holds_only_the_clean_technical_report(self):
        interface = self.interface
        report = PAYLOADS["partial"] + "\n@someone Please look at this.\nTO: somebody"
        self.feed("Apply mission", report)
        line1, line2 = interface.banner
        # The banner is shown, so the check below can fail.
        self.assertIn(line1, self.shown())
        self.assertIn(line2, self.shown())
        clean = bridge.candidate_module("exchange").quote_triggers(report)
        self.assertNotEqual(clean, report)
        self.assertEqual(interface.clip, clean)
        self.assertEqual(interface.technical_report(), clean)
        interface.copy.invoke()
        copied = self.window.clipboard_get().replace("\r\n", "\n")
        self.assertEqual(copied, clean)
        for banner in (line1, line2, "Quick Guide", "How the handoff loop works"):
            self.assertNotIn(banner, copied)
        self.assertNotEqual(self.shown().strip(), copied.strip())  # Negative control: the widget has more.

    def test_recovery_is_offered_in_the_first_tab_when_a_result_needs_it(self):
        interface = self.interface
        self.select("ref: refs/heads/work")
        self.assertFalse(interface.recovery_shown)
        self.assertFalse(interface.recovery_box.winfo_ismapped())
        for name in ("partial", "recovery", "review", "cleanup"):
            with self.subTest(name=name):
                # Each report is an independent presentation case; clear the prior case's lock.
                interface.recovery_locked = False
                interface.recovery_shown = False
                interface.recovery_box.grid_remove()
                interface.update_controls()
                interface.tabs.select(interface.tools_tab)
                self.feed("Apply mission", PAYLOADS[name])
                self.assertTrue(interface.recovery_shown)
                self.assertTrue(interface.recovery_box.winfo_ismapped())
                self.assertEqual(interface.tabs.select(), str(interface.main_tab))
                self.assertEqual(interface.recovery_button.cget("text"), "Recover Candidates")
                self.assertTrue(interface.recovery_button.instate(["!disabled"]))
                with patch.object(interface, "recover") as recover:
                    interface.recovery_button.invoke()
                recover.assert_called_once_with()
        for name in ("success", "rejected"):
            with self.subTest(name=name):
                interface.recovery_locked = False
                interface.recovery_shown = False
                interface.recovery_box.grid_remove()
                interface.update_controls()
                self.feed("Apply mission", PAYLOADS[name])
                self.assertFalse(interface.recovery_shown)
                self.assertFalse(interface.recovery_box.winfo_ismapped())

    def test_the_recovery_button_runs_the_same_operation_as_the_tool_tab(self):
        interface = self.interface
        self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["partial"])
        def recover_result(repo=None):
            return "recovered", "", None, True

        with patch.object(app.App, "recover_result", staticmethod(recover_result)):
            interface.recovery_button.invoke()
            self.assertTrue(interface.busy)
            self.assertEqual(interface.banner[0], "Working: Recover Candidates is in progress.")
            self.assertFalse(interface.recovery_shown)
            deadline = time.monotonic() + 30
            while interface.busy and time.monotonic() < deadline:
                self.window.update()
                time.sleep(0.02)
        self.assertEqual(interface.clip, "recovered")
        self.assertFalse(interface.recovery_locked)
        for label in ("Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate"):
            self.assertTrue(self.button(label).instate(["!disabled"]), label)

    def test_recovery_failure_keeps_repository_actions_locked_until_a_complete_retry(self):
        interface = self.interface
        self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["partial"])
        for label in ("Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate"):
            self.assertTrue(self.button(label).instate(["disabled"]), label)
        self.assertTrue(interface.refresh_button.instate(["!disabled"]))
        self.assertTrue(interface.recovery_button.instate(["!disabled"]))

        def incomplete(repo=None):
            return "Recovery is not complete. A Candidate still needs review.", "", None, False

        with patch.object(app.App, "recover_result", staticmethod(incomplete)):
            interface.recovery_button.invoke()
            deadline = time.monotonic() + 30
            while interface.busy and time.monotonic() < deadline:
                self.window.update()
                time.sleep(0.02)
        self.assertTrue(interface.recovery_locked)
        self.assertTrue(interface.recovery_shown)
        self.assertTrue(interface.recovery_button.instate(["!disabled"]))
        for label in ("Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate"):
            self.assertTrue(self.button(label).instate(["disabled"]), label)

        def complete(repo=None):
            return "Nothing needs recovery. No Candidate is recorded.", "", None, True

        with patch.object(app.App, "recover_result", staticmethod(complete)):
            interface.recovery_button.invoke()
            deadline = time.monotonic() + 30
            while interface.busy and time.monotonic() < deadline:
                self.window.update()
                time.sleep(0.02)
        self.assertFalse(interface.recovery_locked)
        self.assertFalse(interface.recovery_shown)
        for label in ("Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate"):
            self.assertTrue(self.button(label).instate(["!disabled"]), label)

    def test_recovery_lock_cannot_be_bypassed_by_calling_a_repository_action(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["partial"])
        with patch.object(app.threading.Thread, "start") as start:
            interface.launch(interface.sync_result, repo)
        start.assert_not_called()
        with patch.object(app, "ask_exchange") as ask:
            interface.exchange()
        ask.assert_not_called()  # A repo-bound Exchange must be gated before approval prompts.
        with patch.object(app.threading.Thread, "start") as start:
            interface.launch(interface.exchange_result, object(), repo, self.root, frozenset())
        start.assert_not_called()
        self.assertFalse(interface.busy)
        self.assertTrue(interface.recovery_locked)
        self.assertIn("Rejected: Recovery is pending", interface.technical_report())

    def test_a_synchronous_thread_start_failure_is_a_safe_rejection(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work")
        with patch.object(app.threading.Thread, "start", side_effect=RuntimeError("controlled start failure")):
            interface.launch(interface.sync_result, repo)
            deadline = time.monotonic() + 10
            while interface.busy and time.monotonic() < deadline:
                self.window.update()
                time.sleep(0.01)
        self.assertFalse(interface.busy)
        self.assertIn("Rejected:", interface.clip)
        self.assertIn("did not start", interface.clip)
        self.assertNotIn("could not confirm the result", interface.clip)
        self.assertFalse(interface.recovery_locked)

    def test_a_busy_operation_shows_the_wait_banner_and_locks_the_buttons(self):
        interface, release = self.interface, threading.Event()

        def recover_result():
            release.wait(30)
            return "done", "", None, True

        interface.launch(recover_result)
        self.window.update()
        self.assertIn("banner_busy", interface.report.tag_names("1.0"))
        self.assertIn("window cannot be closed until Bridge finishes safely", interface.banner[1])
        self.assertTrue(all(b.instate(["disabled"]) for b in interface.buttons))
        self.assertTrue(interface.recovery_button.instate(["disabled"]))
        refreshed = interface.repo_state
        interface.refresh()
        self.assertIs(interface.repo_state, refreshed)
        with patch.object(app.messagebox, "showinfo") as message:
            interface.close()
        self.assertTrue(message.called)
        release.set()
        deadline = time.monotonic() + 30
        while interface.busy and time.monotonic() < deadline:
            self.window.update()
            time.sleep(0.02)
        self.assertFalse(interface.busy)
        self.assertEqual(interface.clip, "done")


@HAS_TK
class Guide(Window):
    def test_the_guide_opens_in_the_browser(self):
        with patch.object(app.webbrowser, "open", return_value=True) as opened:
            self.interface.guide.invoke()
        self.assertTrue(opened.call_args[0][0].startswith("file:///"))
        self.assertTrue(opened.call_args[0][0].endswith("QUICK_GUIDE.html"))

    def test_a_missing_file_or_a_failing_browser_is_reported_without_a_crash(self):
        missing = self.root / "QUICK_GUIDE.html"
        with patch.object(app, "guide_path", return_value=missing), \
                patch.object(app.messagebox, "showinfo") as info, \
                patch.object(app.webbrowser, "open") as opened:
            self.interface.guide.invoke()
        self.assertTrue(info.called)
        self.assertFalse(opened.called)
        with patch.object(app.webbrowser, "open", side_effect=OSError("no browser")), \
                patch.object(app.messagebox, "showerror") as error:
            self.interface.guide.invoke()
        self.assertTrue(error.called)
        with patch.object(app.webbrowser, "open", return_value=False), \
                patch.object(app.messagebox, "showinfo") as info:
            self.interface.guide.invoke()
        self.assertIn("QUICK_GUIDE.html", info.call_args[0][1])


@HAS_TK
class Permission(Window):
    def test_the_permission_window_defaults_to_refusing(self):
        window, seen = self.window, {}

        def probe():
            dialog = next(child for child in window.winfo_children() if isinstance(child, tk.Toplevel))
            seen["focus"] = dialog.focus_lastfor().cget("text")
            seen["escape"] = dialog.bind("<Escape>")
            seen["labels"] = [b.cget("text") for b in buttons(dialog)]
            next(b for b in buttons(dialog) if b.cget("text") == "Do not allow").invoke()

        window.after(50, probe)
        self.assertIs(app.ask_permission(window, "line one\nline two"), False)
        self.assertEqual(seen["focus"], "Do not allow")
        self.assertTrue(seen["escape"])
        self.assertEqual(seen["labels"], ["Do not allow", "Allow this step"])


PURPOSE_LINE = ("Safely exchange project files between your local Git repository and an "
                "AI/remote specialist who cannot access GitHub.")

if __name__ == "__main__":
    unittest.main()
