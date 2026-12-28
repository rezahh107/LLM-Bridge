"""The v0.6.0 Owner window: repository context, tabs, result summary, recovery access, guide."""
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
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
    tk is not None and os.environ.get("BRIDGE_TEST_TK") == "1", "requires a Tk display")
LABELS = ["Select repository", "Sync repository", "Capture for specialist", "Apply mission",
          "Prepare Patch Candidate", "Recover Candidates", "Check Snapshot", "Run Exchange"]
HEAD = "a" * 40
REPO_BUTTONS = ["Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate"]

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

    def test_a_head_that_is_not_one_plain_line_is_never_a_branch(self):
        for head in ("ref: refs/heads/main\nref: refs/heads/other", "ref: refs/heads/ma\tin", "ref: refs/heads/"):
            with self.subTest(head=head):
                repo = fake_repo(self.root, "", f"odd{abs(hash(head))}")
                (repo / ".git/HEAD").write_bytes(head.encode())
                self.assertEqual(app.inspect_repository(repo).kind, "unreadable")
        empty = fake_repo(self.root, "", "empty")
        (empty / ".git/HEAD").write_bytes(b"")
        self.assertEqual(app.inspect_repository(empty).kind, "unreadable")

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

    def test_only_a_direct_apply_that_the_core_refuses_to_continue_locks(self):
        for report, effect in (
                (PAYLOADS["partial"], "block"), (PAYLOADS["recovery"], "block"), (PAYLOADS["review"], "block"),
                (PAYLOADS["cleanup"], "attention"),
                ("Rejected: RECOVERY_REQUIRED: Bridge recovery is pending in r. Continuation CLEANUP_PENDING.",
                 "block"),
                ("Rejected: Bridge recovery is pending in r. Continuation CLEANUP_PENDING. Retry Capture.",
                 "attention")):
            with self.subTest(report=report[:50]):
                state = app.classify_result("Capture for specialist", report).state
                self.assertEqual(app.recovery_effect("Capture for specialist", state, report), effect)
        review = "Mission Candidate requires review. Everything is preserved."
        self.assertEqual(app.recovery_effect("Apply mission", "review", review), "attention")
        self.assertEqual(app.recovery_effect("Prepare Patch Candidate", "review", PAYLOADS["partial"]), "attention")
        self.assertEqual(app.recovery_effect("Run Exchange", "partial", PAYLOADS["partial"]), "attention")

    def test_repository_keys_and_the_repository_of_an_operation(self):
        here = Path(__file__).resolve().parent
        self.assertIsNone(app.repo_key(None))
        self.assertEqual(app.repo_key(here), app.repo_key(here / ".." / here.name))
        self.assertEqual(app.job_repo("Sync repository", (here, "x")), here)
        self.assertEqual(app.job_repo("Run Exchange", (object(), here, here, frozenset())), here)
        self.assertEqual(app.job_repo(app.RECOVER, (here,)), here)
        self.assertIsNone(app.job_repo(app.RECOVER, (None,)))
        self.assertIsNone(app.job_repo("Check Snapshot", (here,)))
        self.assertIsNone(app.job_repo("", ("first",)))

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

    def test_it_states_the_branch_and_recovery_rules_the_window_enforces(self):
        english = self.html.split('id="en"', 1)[1].split('id="fa"', 1)[0]
        persian = self.html.split('id="fa"', 1)[1]
        for fragment in ("Detached HEAD", "for that repository only", "same repository",
                         "never unlocks it", "locks nothing", "Reconcile external effects", "github.write"):
            self.assertIn(fragment, english, fragment)
        for fragment in ("Detached HEAD", "Cleanup", "Recover Candidates", "<em>همان</em>",
                         "Reconcile external effects", "github.write"):
            self.assertIn(fragment, persian, fragment)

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
        env = patch.dict(os.environ, {"LLM_BRIDGE_STATE_DIR": str(self.root / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.window = tk.Tk()
        self.addCleanup(self.window.destroy)
        self.interface = app.App(self.window)
        self.addCleanup(lambda: self.interface.poll_job is not None
                        and self.window.after_cancel(self.interface.poll_job))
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

    def settle(self, seconds=30):
        interface = self.interface
        deadline = time.monotonic() + seconds
        while interface.busy and time.monotonic() < deadline:  # The window's own poll takes it.
            self.window.update()
            time.sleep(0.01)
        self.assertFalse(interface.busy)
        self.window.update()

    def feed(self, action, report, commit="", candidate=None, evidence=None):
        """Deliver a finished operation for the selected repository, as launch() would have."""
        interface = self.interface
        interface.action, interface.busy = action, True
        interface.job_repo, interface.job_key = interface.repo, app.repo_key(interface.repo)
        extra = [item for item in (candidate, evidence) if item is not None]
        interface.results.put((report, commit, None, *extra))
        self.settle(10)

    def recovery_double(self, report, complete, wait=None):
        """Stands in for the recovery worker. Its name is deliberately not the product's."""
        def whatever(repo=None):
            if wait is not None:
                wait.wait(30)
            return report, "", None, app.RecoveryEvidence(app.repo_key(repo), complete)
        return patch.object(app.App, "recover_result", staticmethod(whatever))

    def recover_now(self, panel=True):
        (self.interface.recovery_button if panel else self.button("Recover Candidates")).invoke()
        self.settle()

    def assert_repository_actions(self, enabled):
        for label in REPO_BUTTONS:
            self.assertEqual(self.button(label).instate(["!disabled"]), enabled, label)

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
                self.select("ref: refs/heads/work", f"banner-{name}")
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

    def test_a_direct_rejection_gets_its_own_summary_and_copy_text(self):
        interface = self.interface
        self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["success"], "Subject")
        self.assertEqual(interface.lifecycle, "success")
        with patch.object(app, "ask_exchange", return_value="{"):
            interface.exchange()
        self.assertEqual(interface.lifecycle, "rejected")  # Not the success summary of the earlier result.
        self.assertNotIn("Mission applied", self.shown())
        self.assertIn("BAD_EXCHANGE", interface.clip)
        self.assertEqual(interface.technical_report(), interface.clip)
        self.assertTrue(interface.copy.instate(["!disabled"]))

    def test_no_commit_message_is_offered_while_review_is_required(self):
        interface = self.interface
        self.select("ref: refs/heads/work")
        for name in ("partial", "review"):
            with self.subTest(name=name):
                self.feed("Apply mission", PAYLOADS[name], "Subject")
                self.assertEqual(interface.commit_message, "")
                self.assertTrue(interface.copy_commit.instate(["disabled"]))
        self.feed("Apply mission", PAYLOADS["success"], "Subject")
        self.assertTrue(interface.copy_commit.instate(["!disabled"]))

    def test_recovery_is_offered_in_the_first_tab_when_a_result_needs_it(self):
        interface = self.interface
        self.select("ref: refs/heads/work", "start")
        self.assertFalse(interface.recovery_shown)
        self.assertFalse(interface.recovery_box.winfo_ismapped())
        for name, locks in (("partial", True), ("recovery", True), ("review", True), ("cleanup", False)):
            with self.subTest(name=name):
                self.select("ref: refs/heads/work", name)  # Each case has its own repository.
                interface.tabs.select(interface.tools_tab)
                self.feed("Apply mission", PAYLOADS[name])
                self.assertTrue(interface.recovery_shown)
                self.assertTrue(interface.recovery_box.winfo_ismapped())
                self.assertEqual(interface.tabs.select(), str(interface.main_tab))
                self.assertEqual(interface.recovery_button.cget("text"), "Recover Candidates")
                self.assertTrue(interface.recovery_button.instate(["!disabled"]))
                self.assertEqual(interface.recovery_locked, locks)
                self.assert_repository_actions(not locks)
                with patch.object(interface, "recover") as recover:
                    interface.recovery_button.invoke()
                recover.assert_called_once_with()
        for name in ("success", "rejected"):
            with self.subTest(name=name):
                self.select("ref: refs/heads/work", f"quiet-{name}")
                self.feed("Apply mission", PAYLOADS[name])
                self.assertFalse(interface.recovery_shown)
                self.assertFalse(interface.recovery_box.winfo_ismapped())
                self.assert_repository_actions(True)

    def test_a_pending_cleanup_never_blocks_the_documented_retry_of_capture(self):
        # README: after "Cleanup pending", retry Capture. A lock that stopped it would contradict that.
        interface = self.interface
        self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["cleanup"])
        self.assertTrue(interface.recovery_shown)
        self.assertFalse(interface.recovery_locked)
        self.assert_repository_actions(True)
        with patch.object(app.threading.Thread, "start") as start:
            interface.launch(interface.capture_result, interface.repo, self.root / "out.zip")
        self.assertTrue(start.called)  # It was not refused by a recovery lock.
        interface.busy = False

    def test_the_lock_names_one_repository_and_follows_it(self):
        interface = self.interface
        first = self.select("ref: refs/heads/work", "first")
        self.feed("Apply mission", PAYLOADS["review"])
        self.assertTrue(interface.recovery_locked)
        self.assert_repository_actions(False)
        second = self.select("ref: refs/heads/work", "second")  # Another repository has its own state.
        self.assertFalse(interface.recovery_locked)
        self.assertFalse(interface.recovery_shown)
        self.assert_repository_actions(True)
        with patch.object(app.filedialog, "askdirectory", return_value=str(first)):
            interface.select()  # Coming back does not clear anything.
        self.assertTrue(interface.recovery_locked)
        self.assertTrue(interface.recovery_shown)
        self.assert_repository_actions(False)
        self.assertIn("Recovery is still pending", self.shown())
        self.assertNotEqual(app.repo_key(first), app.repo_key(second))

    def test_refresh_cannot_release_a_lock(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["partial"])
        (repo / ".git/HEAD").write_text("ref: refs/heads/other\n", encoding="utf-8")
        interface.refresh_button.invoke()
        self.assertEqual(interface.repo_state.headline, "other")
        self.assertTrue(interface.recovery_locked)
        self.assert_repository_actions(False)

    def test_recovery_in_progress_keeps_its_panel_and_the_lock(self):
        interface, release = self.interface, threading.Event()
        self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["partial"])
        with self.recovery_double("Nothing needs recovery. No Candidate is recorded.", True, wait=release):
            interface.recovery_button.invoke()
            self.window.update()
            self.assertTrue(interface.busy)
            self.assertEqual(interface.banner[0], "Working: Recover Candidates is in progress.")
            self.assertTrue(interface.recovery_shown)  # The panel explains why the buttons are off.
            self.assertIn("Recovery is in progress", interface.recovery_text.cget("text"))
            self.assertTrue(interface.recovery_button.instate(["disabled"]))
            self.assertTrue(interface.recovery_locked)
            self.assertTrue(all(b.instate(["disabled"]) for b in interface.buttons))
            release.set()
            self.settle()
        self.assertFalse(interface.recovery_locked)
        self.assertFalse(interface.recovery_shown)
        self.assert_repository_actions(True)
        self.assertEqual(interface.clip, "Nothing needs recovery. No Candidate is recorded.")

    def test_an_incomplete_recovery_stays_locked_until_a_complete_retry(self):
        interface = self.interface
        self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["partial"])
        with self.recovery_double("Nothing needs recovery. No Candidate is recorded.", False):
            self.recover_now()  # A success-sounding report without proof is not a success.
        self.assertEqual(interface.lifecycle, "recovery")
        self.assertTrue(interface.recovery_locked)
        self.assertTrue(interface.recovery_shown)
        self.assertTrue(interface.recovery_button.instate(["!disabled"]))
        self.assert_repository_actions(False)
        with self.recovery_double("Recovery is not complete. A Candidate still needs review.", False):
            self.recover_now()
        self.assertTrue(interface.recovery_locked)
        with self.recovery_double("Nothing needs recovery. No Candidate is recorded.", True):
            self.recover_now()
        self.assertFalse(interface.recovery_locked)
        self.assertFalse(interface.recovery_shown)
        self.assert_repository_actions(True)

    def test_only_evidence_for_this_repository_releases_its_lock(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["review"])

        def unrelated(key):
            def whatever(repo=None):
                return "complete", "", None, app.RecoveryEvidence(key, True)
            return patch.object(app.App, "recover_result", staticmethod(whatever))

        for key in (None, app.repo_key(self.root / "elsewhere")):
            with self.subTest(key=key), unrelated(key):
                self.recover_now()
                self.assertTrue(interface.recovery_locked)
        with patch.object(app.App, "recover_result", staticmethod(lambda repo=None: ("complete", "", None, True))):
            self.recover_now()  # A bare flag is not evidence either.
        self.assertTrue(interface.recovery_locked)
        with unrelated(app.repo_key(repo)):
            self.recover_now()
        self.assertFalse(interface.recovery_locked)

    def test_a_complete_global_recovery_cannot_prove_a_repository_specific_one(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["partial"])
        interface.repo = None  # Recovery without a repository never looked at the Direct Apply.
        interface.refresh_context()
        with self.recovery_double("Nothing needs recovery. No Candidate is recorded.", True):
            self.button("Recover Candidates").invoke()
            self.settle()
        interface.repo = repo
        interface.refresh_context()
        self.assertTrue(interface.recovery_locked)
        self.assert_repository_actions(False)

    def test_an_incomplete_recovery_locks_only_where_a_direct_apply_slot_exists(self):
        interface = self.interface
        clean = self.select("ref: refs/heads/work", "clean")
        with self.recovery_double("Recovery is not complete. A Candidate needs review.", False):
            self.recover_now(panel=False)
        self.assertTrue(interface.recovery_shown)
        self.assertFalse(interface.recovery_locked)  # Candidates are not this repository.
        held = self.select("ref: refs/heads/work", "held")
        (held / ".git" / "llm-bridge-recovery").mkdir()
        with self.recovery_double("Recovery is not complete. The Direct Apply needs review.", False):
            self.recover_now(panel=False)
        self.assertTrue(interface.recovery_locked)
        self.assertTrue(app.recovery_slot_present(held))
        self.assertFalse(app.recovery_slot_present(clean))

    def test_a_failure_while_showing_a_result_never_releases_a_lock(self):
        interface = self.interface
        self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["partial"])
        job = interface.poll_job
        present, calls = interface.present, []

        def failing_once(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                raise RuntimeError("could not format")
            return present(*args, **kwargs)

        with self.recovery_double("Nothing needs recovery. No Candidate is recorded.", True), \
                patch.object(interface, "present", failing_once):
            interface.recovery_button.invoke()
            self.settle()
        self.assertTrue(interface.recovery_locked)
        self.assertFalse(interface.busy)
        self.assertNotEqual(interface.poll_job, job)  # Polling carried on.
        self.assertIn("could not confirm the result", interface.clip)

    def test_a_malformed_result_cannot_freeze_the_window(self):
        interface = self.interface
        interface.action, interface.busy = "Sync repository", True
        interface.results.put(("only a report",))
        self.settle(10)
        self.assertEqual(interface.lifecycle, "review")
        self.assertIn("could not confirm the result", interface.clip)
        self.assertTrue(interface.copy.instate(["!disabled"]))

    def test_the_lock_cannot_be_bypassed_by_calling_a_repository_action(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["partial"])
        with patch.object(app.threading.Thread, "start") as start:
            interface.launch(interface.sync_result, repo)
            interface.launch(interface.sync_result, repo, action="Sync repository")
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
        self.assertEqual(interface.technical_report(), interface.clip)
        with patch.object(app.threading.Thread, "start") as start:
            interface.launch(interface.inspect_result, self.root, action="Check Snapshot")
        self.assertTrue(start.called)  # Read-only work is never refused.
        interface.busy = False

    def test_a_github_only_exchange_without_a_repository_stays_available(self):
        interface = self.interface
        self.select("ref: refs/heads/work")
        self.feed("Apply mission", PAYLOADS["partial"])
        interface.repo = None
        interface.refresh_context()
        self.assertFalse(interface.recovery_locked)
        with patch.object(app, "ask_exchange", return_value=None) as ask:
            interface.exchange()
        ask.assert_called_once()
        self.assertTrue(self.button("Run Exchange").instate(["!disabled"]))

    def test_a_second_selection_or_refresh_cannot_change_a_running_operation(self):
        interface, release = self.interface, threading.Event()
        repo = self.select("ref: refs/heads/work")
        with self.recovery_double("Nothing needs recovery. No Candidate is recorded.", True, wait=release):
            interface.launch(interface.recover_result, repo, action=app.RECOVER)
            self.window.update()
            self.assertTrue(interface.busy)
            with patch.object(app.filedialog, "askdirectory", return_value=str(self.root)) as ask:
                interface.select()
            ask.assert_not_called()
            self.assertEqual(interface.repo, repo)
            release.set()
            self.settle()

    def test_a_synchronous_thread_start_failure_is_a_safe_rejection(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work")
        with patch.object(app.threading.Thread, "start", side_effect=RuntimeError("controlled start failure")):
            interface.launch(interface.sync_result, repo)
            self.settle(10)
        self.assertIn("Rejected:", interface.clip)
        self.assertIn("did not start", interface.clip)
        self.assertNotIn("could not confirm the result", interface.clip)
        self.assertFalse(interface.recovery_locked)
        self.assertEqual(interface.lifecycle, "rejected")

    def test_a_busy_operation_shows_the_wait_banner_and_locks_the_buttons(self):
        interface, release = self.interface, threading.Event()
        self.select("ref: refs/heads/work")

        def inspect_result(path):
            release.wait(30)
            return "done", "", None

        interface.launch(inspect_result, self.root)
        self.window.update()
        self.assertIn("banner_busy", interface.report.tag_names("1.0"))
        self.assertIn("window cannot be closed until Bridge finishes safely", interface.banner[1])
        self.assertTrue(all(b.instate(["disabled"]) for b in interface.buttons))
        self.assertTrue(interface.refresh_button.instate(["disabled"]))
        self.assertTrue(interface.recovery_button.instate(["disabled"]))
        refreshed = interface.repo_state
        interface.refresh()
        self.assertIs(interface.repo_state, refreshed)
        with patch.object(app.messagebox, "showinfo") as message:
            interface.close()
        self.assertTrue(message.called)
        release.set()
        self.settle()
        self.assertEqual(interface.clip, "done")
        self.assertTrue(interface.refresh_button.instate(["!disabled"]))


class AdversarialContract(unittest.TestCase):
    """Pure contract checks for typed result parsing, effect domains, branch gates, and durable external state."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {"LLM_BRIDGE_STATE_DIR": str(self.root / "state")})
        env.start()
        self.addCleanup(env.stop)

    def test_parse_result_rejects_malformed_envelopes_and_wrong_types(self):
        repo = fake_repo(self.root, "ref: refs/heads/work")
        job = app.JobContext(1, "Apply mission", repo, app.repo_key(repo), True)
        recover_job = app.JobContext(2, app.RECOVER, repo, app.repo_key(repo), False)
        sync_job = app.JobContext(3, "Sync repository", repo, app.repo_key(repo), True)
        bad_cases = (
            (job, "abc"),
            (job, None),
            (job, ("only",)),
            (job, ("a", "b")),
            (job, ("a", "b", None, None, "extra")),
            (job, (123, "", None)),
            (job, ("ok", 123, None)),
            (job, ("ok", "", "not-a-path")),
            (job, ("ok", "", None, 42)),
            (sync_job, ("ok", "", None, lambda: None)),
            (recover_job, ("ok", "", None, True)),
            (recover_job, ("ok", "", None, app.RecoveryEvidence(app.repo_key(repo), "yes"))),
            (recover_job, ("ok", "", None, app.RecoveryEvidence(123, True))),
            (recover_job, ("ok", "", None, app.RecoveryEvidence(app.repo_key(repo), True, job_id="bad"))),
            (app.JobContext(4, "", repo, app.repo_key(repo), True), ("ok", "", None)),
            (job, app.JobResult("stale", "", None, None, recover_job, "returned")),
            (job, app.JobResult("broken", "", None, None, job, "malformed")),
            (job, app.JobResult("bad", "", None, None, job, "unknown_kind")),
        )
        for active, payload in bad_cases:
            with self.subTest(action=active.action, payload=repr(payload)):
                with self.assertRaises(app.MalformedResult):
                    app.parse_result(payload, active)

    def test_repo_identity_normalizes_strings_and_relative_paths(self):
        repo = fake_repo(self.root, "ref: refs/heads/work", "identity")
        alias = str(repo / ".." / "identity")
        self.assertEqual(app.repo_key(repo), app.repo_key(alias))
        self.assertEqual(app.job_repo("Sync repository", (alias,)), Path(alias))
        self.assertIsNone(app.job_repo("Sync repository", ("   ",)))
        self.assertIsNone(app.job_repo("Check Snapshot", (repo,)))

    def test_operation_mutates_repo_separates_local_checkout_from_external_exchange_domains(self):
        repo = fake_repo(self.root, "ref: refs/heads/work")
        class FakeStep:
            def __init__(self, name, op, args=None):
                self.name, self.op, self.args = name, op, args or {}
        class FakeRequest:
            def __init__(self, steps):
                self.steps = steps
        req = FakeRequest([
            FakeStep("a", "git.inspect"),
            FakeStep("b", "git.candidate", {"mission": "M1.zip"}),
            FakeStep("c", "git.push", {"stage_id": "ABC-STG-001"}),
            FakeStep("d", "github.write", {"stage_id": "ABC-STG-001", "base": "main"}),
        ])
        self.assertTrue(app.operation_mutates_repo("Apply mission", (repo, self.root), repo))
        self.assertTrue(app.operation_mutates_repo("Sync repository", (repo,), repo))
        self.assertFalse(app.operation_mutates_repo("Capture for specialist", (repo, self.root), repo))
        self.assertFalse(app.operation_mutates_repo("Prepare Patch Candidate", (repo, self.root), repo))
        self.assertFalse(app.operation_mutates_repo("Check Snapshot", (self.root,), None))
        # Exchange effects use their own durable domain tracking, not local checkout locks.
        self.assertFalse(app.operation_mutates_repo("Run Exchange", (req, repo, self.root, frozenset({"b", "c", "d"})), repo))
        targets = app.exchange_effect_targets(req, repo, allowed=frozenset({"b", "c", "d"}))
        self.assertEqual([t[1] for t in targets], ["local_git_ref", "remote_git", "github_pr"])
        self.assertEqual(app.exchange_effect_targets(req, repo, allowed=frozenset({"a"})), ())

    def test_external_effect_store_handles_missing_corrupt_truncated_and_targeted_ack(self):
        store_file = self.root / "state" / "ui-pending-effects.json"
        # Missing file is healthy and empty.
        missing = app.load_external_effects(store_file)
        self.assertTrue(missing.healthy)
        self.assertEqual(missing.effects, ())
        # Record two independent targets (GitHub PR + remote push).
        e1 = app.PendingExternalEffect("eff-1", 10, "github_pr", "github.write",
                                       "github.pr:repoA:stage/ABC-STG-001->main", "repoA",
                                       "2026-12-28T00:00:00+00:00", "Inspect PR")
        e2 = app.PendingExternalEffect("eff-2", 11, "remote_git", "git.push",
                                       "remote.branch:repoA:stage/ABC-STG-001", "repoA",
                                       "2026-12-28T00:00:01+00:00", "Inspect origin")
        saved = app.record_external_effects((e1, e2), store_file)
        self.assertTrue(saved.healthy)
        self.assertEqual(len(saved.effects), 2)
        reloaded = app.load_external_effects(store_file)
        self.assertEqual(reloaded.effects, saved.effects)
        # Wrong target identity cannot acknowledge an effect.
        ok, state = app.acknowledge_external_effect("eff-1", "github.pr:repoA:stage/OTHER->main", store_file)
        self.assertFalse(ok)
        self.assertEqual(len(state.effects), 2)
        # Reconciling eff-1 leaves eff-2 pending and durable.
        ok, state = app.acknowledge_external_effect("eff-1", e1.target, store_file)
        self.assertTrue(ok)
        self.assertEqual([e.effect_id for e in state.effects], ["eff-2"])
        # Corrupt / truncated JSON fails closed (never treated as absence of pending work).
        store_file.write_bytes(b'{"schema": "llm-bridge-ui-effects/1", "effects": [{"effect_id":')
        corrupt = app.load_external_effects(store_file)
        self.assertFalse(corrupt.healthy)
        # Recording new effects does not silently overwrite a corrupt store.
        still_corrupt = app.record_external_effects((e1,), store_file)
        self.assertFalse(still_corrupt.healthy)
        # Explicit reset restores a healthy empty store.
        reset = app.reset_corrupt_external_store(store_file)
        self.assertTrue(reset.healthy)
        self.assertEqual(reset.effects, ())

    def test_branch_eligibility_policy_covers_all_repository_and_head_states(self):
        usable_repos = (
            fake_repo(self.root, "ref: refs/heads/main", "b-main"),
            fake_repo(self.root, "ref: refs/heads/master", "b-master"),
            fake_repo(self.root, "ref: refs/heads/work", "b-work"),
            fake_repo(self.root, "ref: refs/heads/stage/ABC-STG-001", "b-stage"),
        )
        for repo in usable_repos:
            for action in app.REPOSITORY_ACTIONS:
                self.assertIsNone(app.check_branch_eligibility(action, repo), (repo.name, action))
        plain = self.root / "b-plain"
        plain.mkdir()
        unreadable = fake_repo(self.root, "", "b-unreadable")
        (unreadable / ".git/HEAD").write_bytes(b"")
        malformed = fake_repo(self.root, "not-a-ref", "b-malformed")
        multiline = fake_repo(self.root, "ref: refs/heads/main\nref: refs/heads/other", "b-multi")
        detached = fake_repo(self.root, HEAD, "b-detached")
        for bad_repo in (None, plain, unreadable, malformed, multiline, detached):
            for action in app.REPOSITORY_ACTIONS:
                self.assertIsNotNone(app.check_branch_eligibility(action, bad_repo), (bad_repo, action))
        class FakeStep:
            def __init__(self, op):
                self.op = op
        class FakeReq:
            def __init__(self, ops):
                self.steps = [FakeStep(op) for op in ops]
        # Branch-dependent Exchange ops blocked on detached/invalid; GitHub-only allowed on detached & None.
        self.assertIsNotNone(app.check_branch_eligibility("Run Exchange", detached, FakeReq(["git.inspect"])))
        self.assertIsNotNone(app.check_branch_eligibility("Run Exchange", detached, FakeReq(["git.push"])))
        self.assertIsNone(app.check_branch_eligibility("Run Exchange", detached, FakeReq(["github.read"])))
        self.assertIsNone(app.check_branch_eligibility("Run Exchange", None, FakeReq(["github.read"])))
        self.assertIsNone(app.check_branch_eligibility("Run Exchange", plain, FakeReq(["bridge.describe", "github.manual"])))
        self.assertIsNotNone(app.check_branch_eligibility("Run Exchange", plain, FakeReq(["github.write"])))

    def test_classify_result_distinguishes_github_write_unknown_owner_action_and_partial_effects(self):
        gw = app.classify_result("Run Exchange",
                                 "Exchange FAILED. The answer was NOT saved.\n\n- c · github.write · UNKNOWN\n  timeout")
        self.assertEqual(gw.state, "review")
        self.assertIn("GitHub", gw.line1)
        self.assertIn("Recover Candidates does not check GitHub", gw.line2)
        oa = app.classify_result("Run Exchange",
                                 "Exchange OWNER_ACTION. The answer was saved to x\n\n- m · github.manual · OWNER_ACTION")
        self.assertEqual(oa.state, "success")
        self.assertIn("Owner-only manual step", oa.line1)
        mixed = app.classify_result("Run Exchange",
                                    "Exchange PARTIAL. The answer was saved to x\n\n"
                                    "- p · git.push · OK\n- w · github.write · FAILED\n  HTTP 422")
        self.assertEqual(mixed.state, "rejected")
        self.assertIn("earlier effectful step succeeded", mixed.line1)

    def test_disk_recovery_state_distinguishes_none_cleanup_and_blocked(self):
        repo = fake_repo(self.root, "ref: refs/heads/work", "disk")
        self.assertEqual(app.disk_recovery_state(repo), "none")
        slot = repo / ".git" / "llm-bridge-recovery"
        slot.mkdir()
        self.assertEqual(app.disk_recovery_state(repo), "blocked")
        (slot / "verified").write_bytes(b"1")
        self.assertEqual(app.disk_recovery_state(repo), "cleanup")
        (slot / "verified").write_bytes(b"0")
        self.assertEqual(app.disk_recovery_state(repo), "blocked")
        self.assertEqual(app.disk_recovery_state(self.root / "not-a-repo"), "none")

    def test_stage_branch_rejects_malformed_head(self):
        repo = fake_repo(self.root, "ref: refs/heads/stage/ABC-STG-001", "valid-stage")
        self.assertTrue(app.stage_branch(repo))
        bad = fake_repo(self.root, "stage/ABC-STG-001", "bare-stage")
        self.assertFalse(app.stage_branch(bad))
        multi = fake_repo(self.root, "ref: refs/heads/stage/ABC-STG-001\nextra", "multi-stage")
        self.assertFalse(app.stage_branch(multi))


@HAS_TK
class AdversarialWindow(Window):
    """Adversarial failure-path tests asserting real enforcement, not just warning text."""

    def test_uncertain_and_malformed_mutating_results_lock_only_that_repository(self):
        interface = self.interface
        repo_a = self.select("ref: refs/heads/work", "repo-a")
        repo_b = fake_repo(self.root, "ref: refs/heads/work", "repo-b")
        # 1. Sync repository returns uncertain_failure -> locks repo_a.
        with patch.object(app.App, "sync_result", staticmethod(lambda r: (app.uncertain_failure(RuntimeError("io")), "", None))):
            interface.sync()
            self.settle()
        self.assertTrue(interface.recovery_locked)
        self.assertTrue(interface.locked_for(repo_a))
        self.assertFalse(interface.locked_for(repo_b))
        self.assert_repository_actions(False)
        # Switch to repo_b: unaffected and usable.
        with patch.object(app.filedialog, "askdirectory", return_value=str(repo_b)):
            interface.select()
        self.assertFalse(interface.recovery_locked)
        self.assert_repository_actions(True)
        # 2. Apply mission worker raises BaseException -> locks repo_b too.
        def exploding_apply(r, p):
            raise RuntimeError("mid-apply crash")
        interface.launch(exploding_apply, repo_b, self.root / "m.zip", action="Apply mission")
        self.settle()
        self.assertTrue(interface.recovery_locked)
        self.assertEqual(interface.lifecycle, "review")
        self.assert_repository_actions(False)
        # 3. Malformed return from Apply mission on a third repo locks it.
        repo_c = self.select("ref: refs/heads/work", "repo-c")
        interface.launch(lambda r, p: ("bad", 99, None), repo_c, self.root / "m.zip", action="Apply mission")
        self.settle()
        self.assertTrue(interface.locked_for(repo_c))
        self.assert_repository_actions(False)
        # Recovering repo_b releases repo_b only, never repo_a or repo_c.
        with patch.object(app.filedialog, "askdirectory", return_value=str(repo_b)):
            interface.select()
        with self.recovery_double("Nothing needs recovery. No Candidate is recorded.", True):
            self.recover_now()
        self.assertFalse(interface.locked_for(repo_b))
        self.assertTrue(interface.locked_for(repo_a))
        self.assertTrue(interface.locked_for(repo_c))

    def test_read_only_and_candidate_failures_never_lock_the_repository(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work", "clean-ro")
        # Read-only Check Snapshot malformed result and worker exception never lock repo.
        interface.launch(lambda p: ("bad",), self.root / "s.zip", action="Check Snapshot")
        self.settle()
        self.assertFalse(interface.recovery_locked)
        self.assertFalse(interface.recovery_shown)
        self.assert_repository_actions(True)
        def boom(_path):
            raise RuntimeError("corrupt zip")
        interface.launch(boom, self.root / "s.zip", action="Check Snapshot")
        self.settle()
        self.assertFalse(interface.recovery_locked)
        self.assertFalse(interface.recovery_shown)
        self.assert_repository_actions(True)
        # Candidate-only Prepare Patch Candidate worker exception shows attention, not a repo lock.
        interface.launch(lambda r, p: (_ for _ in ()).throw(RuntimeError("candidate io")),
                         repo, self.root / "m.zip", action="Prepare Patch Candidate")
        self.settle()
        self.assertFalse(interface.recovery_locked)
        self.assertTrue(interface.recovery_shown)
        self.assert_repository_actions(True)

    def test_exchange_effects_domains_retry_blocking_and_persistence_across_restarts(self):
        interface = self.interface
        class FakeStep:
            def __init__(self, name, op, args=None):
                self.name, self.op, self.args = name, op, args or {}
        class FakeRequest:
            def __init__(self, steps):
                self.steps = steps
            @property
            def effects(self):
                return [s for s in self.steps if app.is_effectful_exchange_op(s.op)]

        # 1. github.write UNKNOWN with no selected repository: review state, durable, retry blocked.
        gw_no_repo = FakeRequest([FakeStep("w", "github.write", {"stage_id": "ABC-STG-001", "base": "main"})])
        gw_report = "Exchange FAILED. The answer was NOT saved.\n\n- w · github.write · UNKNOWN\n  GITHUB_TIMEOUT"
        interface.launch(lambda *a: (gw_report, "", None), gw_no_repo, None, self.root, frozenset({"w"}), action="Run Exchange")
        self.settle()
        self.assertEqual(interface.lifecycle, "review")
        self.assertFalse(interface.recovery_locked)
        self.assertFalse(interface.recovery_shown)
        self.assertTrue(interface.external_shown)
        self.assertEqual(len(interface.external_store.effects), 1)
        eff_no_repo = interface.external_store.effects[0]
        self.assertEqual((eff_no_repo.domain, eff_no_repo.op), ("github_pr", "github.write"))
        # Retry of same target blocked before thread launch.
        with patch.object(app.threading.Thread, "start") as start:
            interface.launch(interface.exchange_result, gw_no_repo, None, self.root, frozenset({"w"}), action="Run Exchange")
        start.assert_not_called()
        self.assertIn("Unresolved external effect", interface.clip)
        self.assertTrue(interface.acknowledge_external(eff_no_repo.effect_id, eff_no_repo.target))
        self.assertFalse(interface.external_shown)

        # 2. github.write UNKNOWN with a selected repository: does NOT lock local repo, DOES block retry & survive restart.
        repo = self.select("ref: refs/heads/stage/ABC-STG-001", "ex-github")
        gw_req = FakeRequest([FakeStep("w", "github.write", {"stage_id": "ABC-STG-001", "base": "main"})])
        interface.launch(lambda *a: (gw_report, "", None), gw_req, repo, self.root, frozenset({"w"}), action="Run Exchange")
        self.settle()
        self.assertEqual(interface.lifecycle, "review")
        self.assertFalse(interface.locked_for(repo))
        self.assert_repository_actions(True)  # Local checkout actions stay usable!
        self.assertTrue(interface.external_shown)
        # Read-only Exchange remains allowed while github.write is pending.
        ro_req = FakeRequest([FakeStep("r", "github.read", {"what": "pull_requests"})])
        interface.launch(lambda *a: ("Exchange OK. Saved.\n\n- r · github.read · OK", "", None),
                         ro_req, repo, self.root, frozenset(), action="Run Exchange")
        self.settle()
        self.assertEqual(interface.lifecycle, "success")
        self.assertTrue(interface.external_shown)
        # Different PR target is allowed; same PR target is blocked.
        gw_other = FakeRequest([FakeStep("w", "github.write", {"stage_id": "ABC-STG-002", "base": "main"})])
        self.assertIsNone(app.check_external_retry_block(gw_other, repo, frozenset({"w"})))
        self.assertIsNotNone(app.check_external_retry_block(gw_req, repo, frozenset({"w"})))
        # 3. git.push UNKNOWN + git.candidate UNKNOWN also record durable targets independently.
        push_req = FakeRequest([FakeStep("p", "git.push", {"stage_id": "ABC-STG-001"})])
        push_report = "Exchange FAILED. The answer was NOT saved.\n\n- p · git.push · UNKNOWN\n  origin unreadable"
        interface.launch(lambda *a: (push_report, "", None), push_req, repo, self.root, frozenset({"p"}), action="Run Exchange")
        self.settle()
        self.assertEqual(interface.lifecycle, "review")
        self.assertFalse(interface.locked_for(repo))
        cand_req = FakeRequest([FakeStep("c", "git.candidate", {"mission": "M1.zip"})])
        cand_report = "Exchange FAILED. The answer was NOT saved.\n\n- c · git.candidate · UNKNOWN\n  interrupted"
        interface.launch(lambda *a: (cand_report, "", None), cand_req, repo, self.root, frozenset({"c"}), action="Run Exchange")
        self.settle()
        self.assertEqual({e.domain for e in interface.external_store.effects}, {"github_pr", "remote_git", "local_git_ref"})
        # 4. Restart: fresh App instance still sees all 3 pending effects and blocks unsafe retries!
        w2 = tk.Tk()
        try:
            restarted = app.App(w2)
            w2.update()
            self.assertTrue(restarted.external_shown)
            self.assertEqual({e.domain for e in restarted.external_store.effects}, {"github_pr", "remote_git", "local_git_ref"})
            with patch.object(app.threading.Thread, "start") as start:
                restarted.launch(restarted.exchange_result, gw_req, repo, self.root, frozenset({"w"}), action="Run Exchange")
                restarted.launch(restarted.exchange_result, push_req, repo, self.root, frozenset({"p"}), action="Run Exchange")
            start.assert_not_called()
            # Reconciling github.write leaves git.push and git.candidate pending & blocked.
            pr_eff = next(e for e in restarted.external_store.effects if e.domain == "github_pr")
            self.assertFalse(restarted.acknowledge_external(pr_eff.effect_id, "wrong-target"))
            self.assertTrue(restarted.acknowledge_external(pr_eff.effect_id, pr_eff.target))
            self.assertEqual({e.domain for e in restarted.external_store.effects}, {"remote_git", "local_git_ref"})
            self.assertIsNone(app.check_external_retry_block(gw_req, repo, frozenset({"w"})))
            self.assertIsNotNone(app.check_external_retry_block(push_req, repo, frozenset({"p"})))
            for rem in list(restarted.external_store.effects):
                self.assertTrue(restarted.acknowledge_external(rem.effect_id, rem.target))
            self.assertFalse(restarted.external_shown)
            if restarted.poll_job is not None:
                w2.after_cancel(restarted.poll_job)
        finally:
            w2.destroy()

    def test_exchange_non_unknown_outcomes_never_record_pending_external_effects(self):
        interface = self.interface
        class FakeStep:
            def __init__(self, name, op, args=None):
                self.name, self.op, self.args = name, op, args or {}
        class FakeRequest:
            def __init__(self, steps):
                self.steps = steps
        repo = self.select("ref: refs/heads/stage/ABC-STG-001", "ex-clean")
        cases = (
            ("owner_action", FakeRequest([FakeStep("m", "github.manual")]), frozenset(),
             "Exchange OWNER_ACTION. The answer was saved to x\n\n- m · github.manual · OWNER_ACTION", "success"),
            ("not_authorized", FakeRequest([FakeStep("w", "github.write", {"stage_id": "ABC-STG-001"})]), frozenset(),
             "Exchange FAILED. The answer was saved to x\n\n- w · github.write · NOT_AUTHORIZED", "rejected"),
            ("proven_failed", FakeRequest([FakeStep("w", "github.write", {"stage_id": "ABC-STG-001"})]), frozenset({"w"}),
             "Exchange FAILED. The answer was saved to x\n\n- w · github.write · FAILED\n  NOT_CREATED: HTTP 422", "rejected"),
            ("all_ok", FakeRequest([FakeStep("w", "github.write", {"stage_id": "ABC-STG-001"})]), frozenset({"w"}),
             "Exchange OK. The answer was saved to x\n\n- w · github.write · OK", "success"),
            ("mixed_ok_failed", FakeRequest([FakeStep("p", "git.push", {"stage_id": "ABC-STG-001"}),
                                             FakeStep("w", "github.write", {"stage_id": "ABC-STG-001"})]),
             frozenset({"p", "w"}),
             "Exchange PARTIAL. The answer was saved to x\n\n- p · git.push · OK\n- w · github.write · FAILED", "rejected"),
        )
        for label, req, allowed, report, expected_state in cases:
            with self.subTest(case=label):
                interface.launch(lambda *a, r=report: (r, "", None), req, repo, self.root, allowed, action="Run Exchange")
                self.settle()
                self.assertEqual(interface.lifecycle, expected_state)
                self.assertEqual(interface.external_store.effects, ())
                self.assertFalse(interface.external_shown)
                self.assertFalse(interface.locked_for(repo))

    def test_corrupt_external_store_blocks_effectful_exchange_but_keeps_readonly_and_local_usable(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/stage/ABC-STG-001", "corrupt-store")
        store_path = app.external_effects_path()
        store_path.parent.mkdir(parents=True, exist_ok=True)
        store_path.write_bytes(b"{corrupt truncated")
        interface.refresh_context()
        self.assertFalse(interface.external_store.healthy)
        self.assertTrue(interface.external_shown)
        self.assert_repository_actions(True)
        class FakeStep:
            def __init__(self, name, op, args=None):
                self.name, self.op, self.args = name, op, args or {}
        class FakeRequest:
            def __init__(self, steps):
                self.steps = steps
        eff_req = FakeRequest([FakeStep("w", "github.write", {"stage_id": "ABC-STG-001"})])
        with patch.object(app.threading.Thread, "start") as start:
            interface.launch(interface.exchange_result, eff_req, repo, self.root, frozenset({"w"}), action="Run Exchange")
        start.assert_not_called()
        self.assertIn("unreadable", interface.clip)
        ro_req = FakeRequest([FakeStep("r", "github.read", {"what": "repository"})])
        interface.launch(lambda *a: ("Exchange OK. Saved.\n\n- r · github.read · OK", "", None),
                         ro_req, repo, self.root, frozenset(), action="Run Exchange")
        self.settle()
        self.assertEqual(interface.lifecycle, "success")
        self.assertTrue(interface.reset_corrupt_external())
        self.assertFalse(interface.external_shown)

    def test_direct_method_and_launch_calls_cannot_bypass_branch_eligibility(self):
        interface = self.interface
        plain = self.root / "direct-plain"
        plain.mkdir()
        unreadable = fake_repo(self.root, "", "direct-unreadable")
        (unreadable / ".git/HEAD").write_bytes(b"")
        malformed = fake_repo(self.root, "not-a-branch", "direct-malformed")
        multiline = fake_repo(self.root, "ref: refs/heads/work\nref: refs/heads/other", "direct-multi")
        detached = fake_repo(self.root, HEAD, "direct-detached")
        class FakeStep:
            def __init__(self, name, op):
                self.name, self.op = name, op
        class FakeReq:
            def __init__(self, ops):
                self.steps = [FakeStep(f"s{i}", op) for i, op in enumerate(ops)]
        branch_ex = FakeReq(["git.inspect"])
        for bad in (detached, plain, unreadable, malformed, multiline):
            with self.subTest(repo=bad.name):
                with patch.object(app.filedialog, "askdirectory", return_value=str(bad)):
                    interface.select()
                with patch.object(app.threading.Thread, "start") as start, \
                        patch.object(app.filedialog, "asksaveasfilename") as save_dlg, \
                        patch.object(app.filedialog, "askopenfilename") as open_dlg:
                    interface.sync()
                    interface.capture()
                    interface.receive()
                    interface.patch()
                    interface.use_mission(interface.apply_result, action="Apply mission")
                    interface.launch(interface.sync_result, bad, action="Sync repository")
                    interface.launch(interface.capture_result, bad, self.root / "z.zip", action="Capture for specialist")
                    interface.launch(interface.apply_result, bad, self.root / "m.zip", action="Apply mission")
                    interface.launch(interface.patch_result, bad, self.root / "m.zip", action="Prepare Patch Candidate")
                    interface.launch(interface.exchange_result, branch_ex, bad, self.root, frozenset(), action="Run Exchange")
                start.assert_not_called()
                save_dlg.assert_not_called()
                open_dlg.assert_not_called()
        # Authorized read-only Check Snapshot, GitHub-only Exchange and global recovery remain allowed on Detached HEAD.
        with patch.object(app.filedialog, "askdirectory", return_value=str(detached)):
            interface.select()
        interface.launch(lambda p: ("The Snapshot is complete: 1 files, 0 listed.", "", None),
                         self.root / "s.zip", action="Check Snapshot")
        self.settle()
        self.assertEqual(interface.lifecycle, "success")
        gh_ex = FakeReq(["github.read"])
        interface.launch(lambda *a: ("Exchange OK. Saved.\n\n- s0 · github.read · OK", "", None),
                         gh_ex, detached, self.root, frozenset(), action="Run Exchange")
        self.settle()
        self.assertEqual(interface.lifecycle, "success")
        with self.recovery_double("Nothing needs recovery.", True):
            self.button("Recover Candidates").invoke()
            self.settle()
        self.assertEqual(interface.lifecycle, "success")

    def test_strict_recovery_evidence_requires_exact_active_job_id_and_blocks_replays(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work", "strict-job")
        self.feed("Apply mission", PAYLOADS["partial"])
        self.assertTrue(interface.recovery_locked)
        # 1. Raw tuple carrying RecoveryEvidence with job_id=None cannot release the lock!
        self.feed(app.RECOVER, "Nothing needs recovery.", evidence=app.RecoveryEvidence(app.repo_key(repo), True, job_id=None))
        self.assertTrue(interface.recovery_locked)
        # 2. Evidence delivered with no active job (stray JobResult) cannot release the lock!
        stray_job = app.JobContext(777, app.RECOVER, repo, app.repo_key(repo), False)
        interface.results.put(app.JobResult("Nothing needs recovery.", "", None,
                                            app.RecoveryEvidence(app.repo_key(repo), True, 777),
                                            stray_job, "returned"))
        interface.poll()
        self.assertTrue(interface.recovery_locked)
        # 3. Real complete recovery releases the lock; replaying that exact JobResult after a new lock fails!
        with self.recovery_double("Nothing needs recovery. No Candidate is recorded.", True):
            self.recover_now()
        self.assertFalse(interface.recovery_locked)
        used_id = interface._next_job_id
        self.feed("Apply mission", PAYLOADS["partial"])
        self.assertTrue(interface.recovery_locked)
        replay_job = app.JobContext(used_id, app.RECOVER, repo, app.repo_key(repo), False)
        interface.results.put(app.JobResult("Nothing needs recovery.", "", None,
                                            app.RecoveryEvidence(app.repo_key(repo), True, used_id),
                                            replay_job, "returned"))
        interface.poll()
        self.assertTrue(interface.recovery_locked)
        # 4. Wrong action carrying RecoveryEvidence raises malformed / never releases lock.
        interface.launch(lambda p: ("Nothing needs recovery.", "", None,
                                    app.RecoveryEvidence(app.repo_key(repo), True, interface._next_job_id + 1)),
                         self.root / "s.zip", action="Check Snapshot")
        self.settle()
        self.assertTrue(interface.recovery_locked)

    def test_foreign_job_id_and_stale_results_cannot_release_lock_or_corrupt_active_job(self):
        interface, release = self.interface, threading.Event()
        repo = self.select("ref: refs/heads/work", "job-id")
        self.feed("Apply mission", PAYLOADS["partial"])
        # Evidence carrying a mismatched job_id cannot release the lock.
        def forged(r=None):
            return "Nothing needs recovery.", "", None, app.RecoveryEvidence(app.repo_key(r), True, job_id=999999)
        with patch.object(app.App, "recover_result", staticmethod(forged)):
            self.recover_now()
        self.assertTrue(interface.recovery_locked)
        # Stale JobResult arriving while a new job is running is ignored without clearing busy.
        with self.recovery_double("Nothing needs recovery. No Candidate is recorded.", True, wait=release):
            interface.recovery_button.invoke()
            self.window.update()
            self.assertTrue(interface.busy)
            stale_job = app.JobContext(999999, app.RECOVER, repo, app.repo_key(repo), False)
            interface.results.put(app.JobResult("stale", "", None,
                                                app.RecoveryEvidence(app.repo_key(repo), True, 999999),
                                                stale_job, "returned"))
            deadline = time.monotonic() + 0.3
            while time.monotonic() < deadline:
                self.window.update()
                time.sleep(0.02)
            self.assertTrue(interface.busy)
            self.assertTrue(interface.recovery_locked)
            release.set()
            self.settle()
        self.assertFalse(interface.recovery_locked)

    def test_repeated_present_and_widget_failures_keep_lock_and_safe_controls(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work", "ui-fail")
        self.feed("Apply mission", PAYLOADS["partial"])
        # 1. present() fails on BOTH finish() and finish_failed(): lock remains, controls stay sane.
        with self.recovery_double("Nothing needs recovery.", True), \
                patch.object(interface, "present", side_effect=RuntimeError("text widget broken")):
            interface.recovery_button.invoke()
            self.settle()
        self.assertTrue(interface.recovery_locked)
        self.assertFalse(interface.busy)
        self.assert_repository_actions(False)
        self.assertTrue(interface.recovery_button.instate(["!disabled"]))
        self.assertTrue(interface.copy_commit.instate(["disabled"]))
        self.assertIsNotNone(interface.poll_job)
        # 2. Failure after partial UI update (copy_commit succeeds, open_candidate fails) clears stale controls.
        repo_ok = self.select("ref: refs/heads/work", "partial-ui")
        with patch.object(interface.open_candidate, "configure", side_effect=RuntimeError("button error")):
            interface.launch(lambda r, p: (PAYLOADS["success"], "Subject", self.root, lambda: ("", "", None)),
                             repo_ok, self.root / "m.zip", action="Apply mission")
            self.settle()
        self.assertEqual(interface.commit_message, "")
        self.assertIsNone(interface.output)
        self.assertIsNone(interface.candidate)
        self.assertTrue(interface.copy_commit.instate(["disabled"]))
        self.assertTrue(interface.folder.instate(["disabled"]))
        self.assertFalse(interface.recovery_locked)  # Clean verified op; only UI failed.
        # 3. refresh_context() failing still enforces update_controls() and sync_recovery_view().
        with patch.object(app.filedialog, "askdirectory", return_value=str(repo)):
            interface.select()
        with patch.object(interface, "refresh_context", side_effect=RuntimeError("label broken")):
            interface.safe_refresh_controls()
        self.assertTrue(interface.recovery_locked)
        self.assert_repository_actions(False)
        self.assertTrue(interface.recovery_button.instate(["!disabled"]))
        # 4. tabs.select() failing on Partial keeps report, clip and lock intact.
        repo_tab = self.select("ref: refs/heads/work", "tab-fail")
        with patch.object(interface.tabs, "select", side_effect=RuntimeError("tab error")):
            self.feed("Apply mission", PAYLOADS["partial"])
        self.assertTrue(interface.locked_for(repo_tab))
        self.assertIn("PARTIAL:", interface.clip)
        self.assert_repository_actions(False)

    def test_durable_on_disk_recovery_survives_restart_and_blocks_false_unlock(self):
        repo = fake_repo(self.root, "ref: refs/heads/work", "restart-blocked")
        slot = repo / ".git" / "llm-bridge-recovery"
        slot.mkdir()
        # Simulate a fresh App instance after restart (empty in-memory pending dict).
        with patch.object(app.filedialog, "askdirectory", return_value=str(repo)):
            self.interface.select()
        self.assertTrue(self.interface.recovery_locked)
        self.assertTrue(self.interface.recovery_shown)
        self.assert_repository_actions(False)
        self.assertIn("Recovery is still pending", self.shown())
        # Direct callbacks refuse BEFORE opening any file/exchange dialog.
        with patch.object(app.filedialog, "asksaveasfilename") as save_dlg, \
                patch.object(app.filedialog, "askopenfilename") as open_dlg, \
                patch.object(app, "ask_exchange") as ex_dlg:
            self.interface.capture()
            self.interface.receive()
            self.interface.patch()
            self.interface.exchange()
        save_dlg.assert_not_called()
        open_dlg.assert_not_called()
        ex_dlg.assert_not_called()
        # Passing a string path cannot bypass the lock either.
        with patch.object(app.threading.Thread, "start") as start:
            self.interface.launch(self.interface.sync_result, str(repo), action="Sync repository")
        start.assert_not_called()
        # Even a complete=True evidence cannot unlock while the unverified slot remains on disk.
        with self.recovery_double("Nothing needs recovery.", True):
            self.recover_now()
        self.assertTrue(self.interface.recovery_locked)
        self.assert_repository_actions(False)
        # Once the slot is actually removed, complete recovery unlocks cleanly.
        slot.rmdir()
        with self.recovery_double("Nothing needs recovery.", True):
            self.recover_now()
        self.assertFalse(self.interface.recovery_locked)
        self.assert_repository_actions(True)
        # Verified cleanup-pending slot on restart surfaces attention without locking Capture.
        cleanup_repo = fake_repo(self.root, "ref: refs/heads/work", "restart-cleanup")
        cslot = cleanup_repo / ".git" / "llm-bridge-recovery"
        cslot.mkdir()
        (cslot / "verified").write_bytes(b"1")
        with patch.object(app.filedialog, "askdirectory", return_value=str(cleanup_repo)):
            self.interface.select()
        self.assertFalse(self.interface.recovery_locked)
        self.assertTrue(self.interface.recovery_shown)
        self.assert_repository_actions(True)

    def test_thread_start_failure_never_weakens_existing_lock_and_destroyed_window_stops_poll(self):
        interface = self.interface
        repo = self.select("ref: refs/heads/work", "start-fail")
        self.feed("Apply mission", PAYLOADS["partial"])
        with patch.object(app.threading.Thread, "start", side_effect=RuntimeError("no thread")):
            interface.recovery_button.invoke()
            self.settle(10)
        self.assertTrue(interface.recovery_locked)
        self.assert_repository_actions(False)
        # Destroying window stops polling cleanly without raising TclError.
        w2 = tk.Tk()
        other = app.App(w2)
        w2.destroy()
        other.poll()
        self.assertIsNone(other.poll_job)

    def test_recover_on_non_git_folder_runs_global_candidate_recovery(self):
        interface = self.interface
        plain = self.root / "plain-folder"
        plain.mkdir()
        with patch.object(app.filedialog, "askdirectory", return_value=str(plain)):
            interface.select()
        seen = []
        def fake_recover(repo=None):
            seen.append(repo)
            return "Nothing needs recovery.", "", None, app.RecoveryEvidence(app.repo_key(repo), True)
        with patch.object(app.App, "recover_result", staticmethod(fake_recover)):
            self.button("Recover Candidates").invoke()
            self.settle()
        self.assertEqual(seen, [None])

    def test_chained_ref_exchange_unknown_resolves_target_and_blocks_ref_retry(self):
        interface = self.interface
        repo = fake_repo(self.root, "ref: refs/heads/work", "chain-repo")
        with patch.object(app.filedialog, "askdirectory", return_value=str(repo)):
            interface.select()
        cand_step = SimpleNamespace(name="c1", op="git.candidate", args={"mission": "m.zip"})
        pr_step = SimpleNamespace(name="pr1", op="github.write",
                                  args={"stage_id": {"$ref": "c1.output.stage_id"}, "base": "main"})
        chained = SimpleNamespace(steps=(cand_step, pr_step), effects=(cand_step, pr_step))
        fake_answer = SimpleNamespace(
            status="PARTIAL", path=self.root / "ans.zip",
            text="- c1 · git.candidate · OK\n- pr1 · github.write · UNKNOWN · timeout",
            results=[
                {"id": "c1", "op": "git.candidate", "status": "OK", "output": {"stage_id": "S77"}},
                {"id": "pr1", "op": "github.write", "status": "UNKNOWN", "error": "timeout"},
            ],
        )
        fake_mod = SimpleNamespace(run=lambda *a, **kw: fake_answer,
                                   quote_triggers=lambda s: s, OPERATIONS={})
        real_cm = app.bridge.candidate_module
        with patch.object(app.bridge, "candidate_module",
                          side_effect=lambda name: fake_mod if name == "exchange" else real_cm(name)):
            interface.launch(interface.exchange_result, chained, repo, self.root, frozenset({"c1", "pr1"}),
                             action="Run Exchange")
            self.settle()
        self.assertEqual(len(interface.external_store.effects), 1)
        self.assertIn("stage/S77->main", interface.external_store.effects[0].target)
        # Both literal stage/S77 and chained $ref retries must be blocked.
        called = []
        literal_pr = SimpleNamespace(steps=(SimpleNamespace(
            name="p2", op="github.write", args={"stage_id": "S77", "base": "main"}),))
        interface.launch(lambda *a: called.append("literal") or ("ok", "", None),
                         literal_pr, repo, self.root, frozenset({"p2"}), action="Run Exchange")
        interface.launch(lambda *a: called.append("ref") or ("ok", "", None),
                         chained, repo, self.root, frozenset({"c1", "pr1"}), action="Run Exchange")
        self.assertEqual(called, [])

    def test_external_store_write_failure_fails_closed_in_memory(self):
        interface = self.interface
        repo = fake_repo(self.root, "ref: refs/heads/work", "disk-fail-repo")
        with patch.object(app.filedialog, "askdirectory", return_value=str(repo)):
            interface.select()
        step = SimpleNamespace(name="pr1", op="github.write", args={"stage_id": "S88", "base": "main"})
        req = SimpleNamespace(steps=(step,), effects=(step,))
        with patch.object(app, "save_external_effects", side_effect=OSError("disk full")):
            interface.launch(lambda *a: ("Exchange FAILED.\n- pr1 · github.write · UNKNOWN", "", None),
                             req, repo, self.root, frozenset({"pr1"}), action="Run Exchange")
            self.settle()
        # Refreshing the UI must NOT wipe the in-memory persistence failure.
        interface.refresh_context()
        self.assertFalse(interface.external_store.healthy)
        self.assertTrue(interface.external_shown)
        called = []
        interface.launch(lambda *a: called.append(True) or ("ok", "", None),
                         req, repo, self.root, frozenset({"pr1"}), action="Run Exchange")
        self.assertEqual(called, [])
        self.assertTrue(interface.reset_corrupt_external())
        self.assertTrue(interface.external_store.healthy)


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
