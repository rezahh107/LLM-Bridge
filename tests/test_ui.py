"""Focused qualification of the native Tkinter UI and offline guide."""
import os
from pathlib import Path
import tempfile
import unittest

try:
    import tkinter as tk
except ImportError:  # Tk is optional on headless Unix Python builds.
    tk = None

import app
from scripts import release_package
try:
    import qualify_delivery
except ImportError:
    qualify_delivery = None

ROOT = Path(__file__).resolve().parents[1]
TK_REQUIRED = unittest.skipUnless(
    os.environ.get("BRIDGE_TEST_TK") == "1" and tk is not None,
    "requires a Tk display",
)


class RepositoryStatus(unittest.TestCase):
    def make_checkout(self, root, head):
        repo = root / "project"
        (repo / ".git").mkdir(parents=True)
        (repo / ".git" / "HEAD").write_text(head + "\n", encoding="ascii")
        return repo

    def test_not_a_git_repository_is_read_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "project"
            repo.mkdir()
            kind, branch, message = app.repository_status(repo)
            self.assertEqual((kind, branch), ("not_git", ""))
            self.assertIn("Not a Git repository", message)
            self.assertFalse((repo / ".git").exists())

    def test_detached_head_is_recognized_without_a_mutation_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = self.make_checkout(Path(temporary), "a" * 40)
            kind, branch, message = app.repository_status(repo)
            self.assertEqual((kind, branch), ("detached", ""))
            self.assertIn("Detached HEAD", message)
            self.assertFalse((repo / ".git" / "llm-bridge.lock").exists())

    def test_main_and_master_are_protected(self):
        for name in ("main", "master"):
            with self.subTest(branch=name), tempfile.TemporaryDirectory() as temporary:
                repo = self.make_checkout(Path(temporary), f"ref: refs/heads/{name}")
                kind, branch, message = app.repository_status(repo)
                self.assertEqual((kind, branch), ("protected", name))
                self.assertIn("separate Candidate folder", message)
                self.assertFalse((repo / ".git" / "llm-bridge.lock").exists())

    def test_stage_branch_is_recognized(self):
        with tempfile.TemporaryDirectory() as temporary:
            name = "stage/ABC-STG-001"
            repo = self.make_checkout(Path(temporary), f"ref: refs/heads/{name}")
            kind, branch, message = app.repository_status(repo)
            self.assertEqual((kind, branch), ("stage", name))
            self.assertIn("APPLY-KEY", message)
            self.assertFalse((repo / ".git" / "llm-bridge.lock").exists())

    def test_normal_working_branch_is_direct_apply(self):
        with tempfile.TemporaryDirectory() as temporary:
            name = "feat/ui-refresh"
            repo = self.make_checkout(Path(temporary), f"ref: refs/heads/{name}")
            kind, branch, message = app.repository_status(repo)
            self.assertEqual((kind, branch), ("normal", name))
            self.assertIn("pause GitHub Desktop", message)
            self.assertFalse((repo / ".git" / "llm-bridge.lock").exists())


class OfflineGuidePackaging(unittest.TestCase):
    def test_non_consumable_candidates_are_never_presented_as_ready(self):
        key, first, second, tag = app.lifecycle_presentation(
            "Patch Candidate stopped as QUARANTINED. Everything is preserved. "
            "Folder for review only, not for a commit: /external/candidate"
        )
        self.assertEqual(key, "review")
        self.assertIn("Review required", first)
        self.assertEqual(tag, "banner_review")

    def test_candidate_creation_failure_is_presented_as_rejected(self):
        key, first, second, tag = app.lifecycle_presentation(
            "Mission Candidate was not created. No Git change was made."
        )
        self.assertEqual(key, "rejected")
        self.assertIn("Rejected", first)
        self.assertEqual(tag, "banner_rejected")

    def test_thread_start_failure_is_rejected_without_a_recovery_lock(self):
        key, first, second, tag = app.lifecycle_presentation(
            "Bridge could not confirm the result because the operation thread did not start. "
            "No repository operation was started."
        )
        self.assertEqual(key, "rejected")
        self.assertIn("Rejected", first)
        self.assertEqual(tag, "banner_rejected")

    def test_recovery_is_not_complete_is_never_presented_as_success(self):
        key, first, second, tag = app.lifecycle_presentation(
            "Recovery is not complete. The parts below need another attempt."
        )
        self.assertEqual(key, "recovery")
        self.assertIn("Recovery required", first)
        self.assertEqual(tag, "banner_recovery")

    def test_guide_exists_and_is_in_both_packaging_inventories(self):
        guide = ROOT / "QUICK_GUIDE.html"
        self.assertTrue(guide.is_file())
        content = guide.read_text(encoding="utf-8")
        self.assertIn('lang="en"', content)
        self.assertIn('id="persian-content"', content)
        self.assertNotRegex(content, r"https?://")
        self.assertIn("QUICK_GUIDE.html", release_package.CONTENTS)
        if qualify_delivery is not None:
            self.assertIn("QUICK_GUIDE.html", qualify_delivery.OPERATIONAL)


@TK_REQUIRED
class NativeTkUI(unittest.TestCase):
    def setUp(self):
        self.window = tk.Tk()
        self.interface = app.App(self.window)
        self.addCleanup(self.window.destroy)
        self.window.update()

    def test_two_tabs_keep_labels_and_disable_repo_actions(self):
        tabs = [
            self.interface.notebook.tab(tab, "text")
            for tab in self.interface.notebook.tabs()
        ]
        self.assertEqual(tabs, ["Main Workflow", "More Tools & Recovery"])
        self.assertEqual(
            [button.cget("text") for button in self.interface.buttons],
            [
                "Select repository", "Sync repository", "Capture for specialist",
                "Apply mission", "Prepare Patch Candidate", "Recover Candidates",
                "Check Snapshot", "Run Exchange",
            ],
        )
        for button in (
            self.interface.sync_button, self.interface.capture_button,
            self.interface.apply_button, self.interface.patch_button,
            self.interface.refresh_button,
        ):
            self.assertTrue(button.instate(["disabled"]))
        for button in (
            self.interface.recover_button, self.interface.inspect_button,
            self.interface.exchange_button,
        ):
            self.assertTrue(button.instate(["!disabled"]))
        self.assertIn("How the handoff loop works", self.interface.report.get("1.0", "end"))

    def test_detached_repository_can_be_refreshed_after_a_branch_switch(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            (repo / ".git").mkdir(parents=True)
            head = repo / ".git" / "HEAD"
            head.write_text("a" * 40 + "\n", encoding="ascii")
            self.interface.repo = repo
            self.interface._update_repository_context()
            self.interface._update_action_states()
            self.assertIn("Detached HEAD", self.interface.branch_status.get())
            self.assertTrue(self.interface.refresh_button.instate(["!disabled"]))
            for button in (
                self.interface.sync_button, self.interface.capture_button,
                self.interface.apply_button, self.interface.patch_button,
            ):
                self.assertTrue(button.instate(["disabled"]))
            head.write_text("ref: refs/heads/feature/recovered\n", encoding="ascii")
            self.interface.refresh()
            self.window.update()
            self.assertIn("feature/recovered", self.interface.branch_status.get())
            for button in (
                self.interface.sync_button, self.interface.capture_button,
                self.interface.apply_button, self.interface.patch_button,
            ):
                self.assertTrue(button.instate(["!disabled"]))

    def test_copy_result_excludes_the_visual_summary_banner(self):
        technical = "Applied and verified 1 changes\nchanged.txt"
        self.interface.results.put((technical, "", None))
        self.interface.poll()
        shown = self.interface.report.get("1.0", "end")
        self.assertEqual(self.interface.clip, technical)
        self.assertNotIn("Success / Ready", self.interface.clip)
        self.assertIn("Success / Ready", shown)
        self.assertIn(technical, shown)

    def test_tab_one_recovery_action_appears_for_every_recovery_state(self):
        for report in (
            "Partial: restoration could not be verified",
            "Review required: manual review",
            "Recovery required: pending candidate",
            "Cleanup pending: remove verified temporary folder",
        ):
            with self.subTest(report=report):
                self.interface.show(report)
                self.window.update()
                self.assertTrue(self.interface.recovery_bar.winfo_manager())
                self.assertTrue(self.interface.direct_recover_button.instate(["!disabled"]))
        self.interface.recovery_in_flight = True
        self.interface.results.put(("Nothing needs recovery. No Candidate is recorded.", "", None))
        self.interface.poll()
        self.assertFalse(self.interface.recovery_locked)
        self.assertFalse(self.interface.recovery_bar.winfo_manager())
        self.assertTrue(self.interface.direct_recover_button.instate(["disabled"]))


    def test_recovery_lock_keeps_the_action_visible_and_blocks_repo_work_until_recovery_succeeds(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            (repo / ".git").mkdir(parents=True)
            (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="ascii")
            self.interface.repo = repo
            self.interface._update_repository_context()
            self.interface.show("Partial: restoration could not be verified.")
            self.interface._update_action_states()
            self.window.update()
            self.assertTrue(self.interface.recovery_locked)
            self.assertTrue(self.interface.recovery_bar.winfo_manager())
            self.assertTrue(self.interface._has_repository())
            for button in (
                self.interface.sync_button, self.interface.capture_button,
                self.interface.apply_button, self.interface.patch_button,
            ):
                self.assertTrue(button.instate(["disabled"]))
            self.assertTrue(self.interface.recover_button.instate(["!disabled"]))
            self.interface.recovery_in_flight = True
            self.interface.results.put(("Nothing needs recovery. No Candidate is recorded.", "", None))
            self.interface.poll()
            self.assertFalse(self.interface.recovery_locked)
            self.assertFalse(self.interface.recovery_bar.winfo_manager())
            for button in (
                self.interface.sync_button, self.interface.capture_button,
                self.interface.apply_button, self.interface.patch_button,
            ):
                self.assertTrue(button.instate(["!disabled"]))

    def test_permission_dialog_default_focus_and_escape_refusal(self):
        seen = {}

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        def inspect_and_refuse():
            dialog = next(
                child for child in self.window.winfo_children()
                if isinstance(child, tk.Toplevel) and child.title() == "Allow this step?"
            )
            refuse = next(
                child for child in descendants(dialog)
                if child.winfo_class() == "TButton" and child.cget("text") == "Do not allow"
            )
            focused = dialog.focus_get()
            seen["default_focus"] = focused is not None and str(focused) == str(refuse)
            dialog.event_generate("<Escape>")

        self.window.after(150, inspect_and_refuse)
        self.assertFalse(app.ask_permission(self.window, "Read this permission request."))
        self.assertTrue(seen.get("default_focus", False))


if __name__ == "__main__":
    unittest.main()
