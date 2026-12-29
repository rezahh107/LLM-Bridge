"""The Stage lifecycle against real Git repositories. Expectations are written by hand."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import sys
import unittest
from unittest.mock import patch

import bridge
import ci_result
from candidate_fixtures import git, tree
import stage_lifecycle
import stage_package
from stage_fixtures import BINARY, STAGE, StageCase, build_zip, read_zip

ALPHA = {"a.txt": ("M", b"alpha one\n")}


class Verdicts(StageCase):
    """The locked identity scenarios."""

    def commit_applied(self, message="mission"):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message)
        self.push()
        return self.head

    def deliver(self, changes, name="M1-r1", **options):
        mission = self.make(changes, name, **options)
        self.apply(mission)
        return mission, self.commit_applied(name)

    def test_added_modified_and_deleted_files_match(self):
        self.assertEqual(self.check()["result"], "BASELINE")
        mission, head = self.deliver({"new/added.txt": ("A", b"added\n"), "a.txt": ("M", b"alpha one\n"),
                                      "folder/gone.txt": ("D", None)})
        self.assertEqual(self.state()["pending"]["base_head"], self.base)
        meta = self.capture()
        self.assertEqual(meta["identity_check"], {
            "result": "MATCH", "reason": "HEAD has exactly the content of the mission.",
            "commits_since_base": 1, "restored_to": None, "eol_only": False})
        sha256 = hashlib.sha256(mission[0].read_bytes()).hexdigest()
        self.assertEqual(meta["last_applied"], {
            "mission": "M1", "rev": 1, "base_head": self.base, "mission_zip_sha256": sha256, "review": "APPROVED"})
        self.assertEqual(json.loads(self.captured["last_applied/manifest.json"]),
                         json.loads(read_zip(mission[0])["manifest.json"]))
        state = self.state()
        self.assertIsNone(state["pending"])
        self.assertEqual((state["last_confirmed_head"], state["last_confirmed_mission"],
                          state["last_confirmed_rev"]), (head, "M1", 1))

    def test_the_snapshot_has_exactly_the_documented_content(self):
        _, head = self.deliver(ALPHA)
        meta = self.capture()
        self.assertEqual(set(self.captured), {
            "snapshot.json", "last_applied/manifest.json", "files/.gitattributes", "files/a.txt", "files/keep.txt",
            "files/folder/gone.txt", "files/.github/workflows/ci.yml"})
        self.assertEqual(self.captured["files/a.txt"], b"alpha one\n")
        self.assertEqual(set(meta), {
            "version", "bridge_version", "created_at", "repo", "origin", "branch", "head", "parent_heads",
            "last_commit_changed_paths", "last_commit_diff_hash", "last_applied", "identity_check", "sync",
            "hashes", "binary_files"})
        self.assertEqual((meta["version"], meta["bridge_version"], meta["repo"], meta["branch"], meta["head"]),
                         (3, bridge.VERSION, "repo", "stage/ABC-STG-002", head))
        self.assertIsNotNone(datetime.fromisoformat(meta["created_at"]).tzinfo)
        self.assertEqual(meta["parent_heads"], [self.base])
        self.assertEqual(meta["last_commit_changed_paths"], [{"path": "a.txt", "status": "M"}])
        self.assertEqual(meta["binary_files"], [{"path": "folder/data.bin", "size": 256}])
        self.assertEqual(meta["hashes"], {path: hashlib.sha256(data).hexdigest() for path, data in
                                          {**self.BASE, "a.txt": b"alpha one\n"}.items()})
        self.assertIsNone(meta["sync"])
        patch_bytes = subprocess.check_output([
            "git", "-C", str(self.repo), "diff-tree", "--root", "-p", "--binary", "--no-ext-diff",
            "--no-textconv", "--full-index", "HEAD"])
        self.assertEqual(meta["last_commit_diff_hash"], "sha256:" + hashlib.sha256(patch_bytes).hexdigest())
        self.assertTrue((self.out / "0" / f"ABC-STG-002_SNAP_{head[:7]}.zip").is_file())
        self.assertIn(b'\n  "version": 3', self.captured["snapshot.json"])

    def test_a_root_commit_has_no_parents(self):
        git(self.repo, "switch", "-q", "--orphan", "fresh")
        self.commit({"only.txt": b"root\n"}, "root")
        git(self.repo, "push", "-q", "--force", "origin", "HEAD:refs/heads/main")
        self.start_stage("NEW-STG-001")
        meta = self.capture()
        self.assertEqual((meta["parent_heads"], meta["identity_check"]["result"]), ([], "BASELINE"))
        self.assertEqual(meta["last_commit_changed_paths"], [{"path": "only.txt", "status": "A"}])
        self.assertRegex(meta["last_commit_diff_hash"], r"\Asha256:[0-9a-f]{64}\Z")

    def test_a_manual_edit_is_a_mismatch(self):
        self.apply(self.make(ALPHA))
        self.write({"a.txt": b"alpha edited by hand\n"})
        self.commit_applied()
        before = self.state()
        meta = self.capture()
        self.assertEqual(meta["identity_check"]["result"], "MISMATCH")
        self.assertEqual(meta["last_applied"]["mission"], "M1")
        self.assertEqual(self.state(), before)

    def test_a_file_outside_the_manifest_is_a_mismatch(self):
        self.apply(self.make(ALPHA))
        self.write({"extra.txt": b"extra\n"})
        self.commit_applied()
        self.assertEqual(self.check()["result"], "MISMATCH")

    def test_two_commits_count_from_the_base(self):
        self.apply(self.make({"a.txt": ("M", b"alpha one\n"), "keep.txt": ("M", b"kept\n")}))
        git(self.repo, "commit", "-q", "-m", "first", "a.txt")
        self.commit_applied("second")
        found = self.check()
        self.assertEqual((found["result"], found["commits_since_base"]), ("MATCH", 2))

    def test_only_line_endings_differ(self):
        self.commit({".gitattributes": None}, "no attributes")
        git(self.repo, "push", "-q", "origin", "HEAD:refs/heads/main")
        self.push()
        self.apply(self.make(ALPHA))
        self.write({"a.txt": b"alpha one\r\n"})
        self.commit_applied()
        found = self.check()
        self.assertEqual((found["result"], found["eol_only"]), ("MATCH", True))

    def test_stat_cached_unattributed_crlf_capture_rejected_until_attributes_set(self):
        import time

        self.commit({".gitattributes": None}, "no attributes")
        git(self.repo, "push", "-q", "origin", "HEAD:refs/heads/main")
        self.push()
        text_paths = ("a.txt", "keep.txt", "folder/gone.txt", ".github/workflows/ci.yml")
        self.assertFalse((self.repo / ".gitattributes").exists())
        for path in text_paths:
            (self.repo / path).unlink()
        git(self.repo, "-c", "core.autocrlf=true", "checkout", "--", ".")
        older = time.time() - 10
        for path in (*text_paths, "folder/data.bin"):
            os.utime(self.repo / path, (older, older))
        git(self.repo, "-c", "core.autocrlf=true", "status")
        crlf_out = self.out / "crlf"
        local_attr_out = self.out / "local-attr"
        re_rejected_out = self.out / "re-rejected"
        tracked_attr_out = self.out / "tracked-attr"
        clone_out = self.out / "clone-attr"
        for folder in (crlf_out, local_attr_out, re_rejected_out, tracked_attr_out, clone_out):
            folder.mkdir()
        with bridge.GitRuntime() as runtime:
            with self.assertRaises(bridge.Rejected) as caught:
                stage_lifecycle.capture(self.repo, crlf_out, runtime=runtime)
            message = str(caught.exception)
            self.assertIn("4 tracked files have CRLF line endings", message)
            self.assertIn("'.github/workflows/ci.yml', 'a.txt', 'folder/gone.txt' and 1 more", message)
            self.assertIn(".gitattributes", message)

            # Repository-local .git/info/attributes is unversioned and only unblocks this checkout.
            attributes = self.repo / ".git/info/attributes"
            attributes.parent.mkdir(exist_ok=True)
            attributes.write_text("* text=auto eol=lf\n", encoding="utf-8")
            local_result = stage_lifecycle.capture(self.repo, local_attr_out, runtime=runtime)
            self.assertTrue(local_result.path.is_file())

            attributes.unlink()
            with self.assertRaises(bridge.Rejected) as re_caught:
                stage_lifecycle.capture(self.repo, re_rejected_out, runtime=runtime)
            self.assertIn("4 tracked files have CRLF line endings", str(re_caught.exception))

            # Normalize working tree, commit tracked .gitattributes, push, and verify both
            # this checkout and a fresh CRLF clone succeed portably without .git/info/attributes.
            git(self.repo, "checkout", "--", ".")
            self.commit({".gitattributes": b"* text=auto eol=lf\n"}, "add portable gitattributes")
            git(self.repo, "push", "-q", "origin", "HEAD:refs/heads/main")
            self.push()
            for path in (*text_paths, ".gitattributes"):
                (self.repo / path).unlink()
            git(self.repo, "-c", "core.autocrlf=true", "checkout", "--", ".")
            older = time.time() - 10
            for path in (*text_paths, ".gitattributes", "folder/data.bin"):
                os.utime(self.repo / path, (older, older))
            git(self.repo, "-c", "core.autocrlf=true", "status")
            tracked_result = stage_lifecycle.capture(self.repo, tracked_attr_out, runtime=runtime)
            self.assertTrue(tracked_result.path.is_file())

            clone = self.root / "clone-portable"
            git(self.root, "-c", "core.autocrlf=true", "clone", "-q", "-b", self.branch,
                str(self.origin), str(clone))
            self.assertFalse((clone / ".git/info/attributes").exists())
            self.assertEqual((clone / "a.txt").read_bytes(), b"alpha\n")
            for path in (*text_paths, ".gitattributes", "folder/data.bin"):
                os.utime(clone / path, (older, older))
            git(clone, "-c", "core.autocrlf=true", "status")
            clone_result = stage_lifecycle.capture(clone, clone_out, runtime=runtime)
            self.assertTrue(clone_result.path.is_file())

    def merge_main(self, change=None):
        git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "merge", "-q", "--no-commit", "--no-ff", "origin/main")
        self.write(change or {})
        return self.commit_applied("merge")

    def test_an_untouched_merge_of_main_is_sync_ok_with_its_overlap(self):
        self.BASE_LINES = b"".join(b"line %d\n" % number for number in range(30))
        self.commit({"both.txt": self.BASE_LINES}, "long file")
        git(self.repo, "push", "-q", "origin", "HEAD:refs/heads/main")
        self.push()
        self.deliver({"both.txt": ("M", b"stage\n" + self.BASE_LINES)})
        self.assertEqual(self.check()["result"], "MATCH")
        self.advance_main({"both.txt": self.BASE_LINES + b"main\n", "main.txt": b"main\n"})
        head = self.merge_main()
        meta = self.capture()
        self.assertEqual(meta["identity_check"]["result"], "SYNC_OK")
        self.assertEqual(meta["sync"], {"overlap_paths": ["both.txt"]})
        self.assertEqual((meta["last_commit_changed_paths"], meta["last_commit_diff_hash"]), ([], None))
        self.assertEqual(len(meta["parent_heads"]), 2)
        self.assertEqual((meta["last_applied"]["mission"], self.state()["last_confirmed_head"]), ("M1", head))
        repeated = self.capture()
        self.assertEqual((repeated["identity_check"], repeated["sync"]), (meta["identity_check"], meta["sync"]))

    def test_a_changed_merge_is_a_mismatch(self):
        self.deliver(ALPHA)
        self.assertEqual(self.check()["result"], "MATCH")
        self.advance_main({"main.txt": b"main\n"})
        self.merge_main({"main.txt": b"tampered\n"})
        self.assertEqual(self.check()["result"], "MISMATCH")

    def test_a_merge_of_another_branch_is_a_mismatch(self):
        self.deliver(ALPHA)
        self.check()
        git(self.repo, "switch", "-q", "-c", "side", self.base)
        self.commit({"side.txt": b"side\n"})
        git(self.repo, "switch", "-q", self.branch)
        git(self.repo, "merge", "-q", "--no-ff", "-m", "side", "side")
        self.push()
        self.assertEqual(self.check()["result"], "MISMATCH")

    def test_a_revert_restores_and_never_lowers_the_order(self):
        self.check()
        _, first = self.deliver(ALPHA)
        self.assertEqual(self.check()["result"], "MATCH")
        self.deliver({"a.txt": ("M", b"alpha two\n")}, "M2-r1")
        self.assertEqual(self.check()["result"], "MATCH")
        git(self.repo, "revert", "--no-edit", "HEAD")
        self.push()
        meta = self.capture()
        self.assertEqual((meta["identity_check"]["result"], meta["identity_check"]["restored_to"]),
                         ("RESTORED", first))
        self.assertEqual(meta["last_applied"]["mission"], "M1")
        state = self.state()
        self.assertEqual((state["last_confirmed_mission"], state["last_confirmed_rev"]), ("M2", 1))
        with self.assertRaisesRegex(bridge.Rejected, "STALE_MISSION"):
            self.apply(self.make({"a.txt": ("M", b"again\n")}, "M2-r1"))
        self.apply(self.make({"a.txt": ("M", b"again\n")}, "M2-r2"))

    def test_the_reverted_first_mission_restores_the_baseline(self):
        self.check()
        self.deliver(ALPHA)
        self.check()
        git(self.repo, "revert", "--no-edit", "HEAD")
        self.push()
        meta = self.capture()
        self.assertEqual(meta["identity_check"]["restored_to"], self.base)
        self.assertIsNone(meta["last_applied"])
        self.assertNotIn("last_applied/manifest.json", self.captured)

    def test_the_verdict_of_an_unchanged_head_repeats(self):
        self.deliver(ALPHA)
        first = self.check()
        self.assertEqual((self.check(), first["result"]), (first, "MATCH"))
        self.assertEqual(len(self.state()["confirmed"]), 1)

    def test_an_uncommitted_history_without_a_mission_is_a_mismatch(self):
        self.commit({"a.txt": b"by hand\n"})
        self.push()
        meta = self.capture()
        self.assertEqual((meta["identity_check"]["result"], meta["last_applied"]), ("MISMATCH", None))

    def test_the_reviewer_may_accept_a_head_after_a_mismatch(self):
        """The next mission may start at an unconfirmed HEAD that the reviewer accepted."""
        self.deliver(ALPHA)
        self.assertEqual(self.check()["result"], "MATCH")
        self.commit({"keep.txt": b"by hand\n"})
        self.push()
        self.assertEqual(self.check()["result"], "MISMATCH")
        self.assertNotEqual(self.state()["last_confirmed_head"], self.head)
        self.deliver({"a.txt": ("M", b"alpha two\n")}, "M2-r1")
        self.assertEqual(self.check()["result"], "MATCH")

    def test_every_worktree_shares_one_record(self):
        self.apply(self.make(ALPHA))
        self.commit_applied()
        git(self.repo, "switch", "-q", "main")
        linked = self.root / "linked"
        git(self.repo, "worktree", "add", "-q", str(linked), self.branch)
        self.repo, main = linked, self.repo
        self.assertEqual(self.check()["result"], "MATCH")
        self.repo = main
        self.assertEqual(self.state()["last_confirmed_mission"], "M1")

    def test_an_unreachable_origin_is_reported_as_possibly_stale(self):
        self.deliver(ALPHA)
        self.origin.rename(self.root / "gone.git")
        found = self.check()
        self.assertEqual(found["result"], "MATCH")
        self.assertIn("may be stale", found["reason"])
        self.commit({"keep.txt": b"local only\n"})
        with self.assertRaisesRegex(bridge.Rejected, "NOT_PUSHED"):
            self.capture()

    def test_capture_needs_a_clean_and_pushed_stage_branch(self):
        self.commit({"a.txt": b"not pushed\n"})
        with self.assertRaisesRegex(bridge.Rejected, "NOT_PUSHED"):
            self.capture()
        self.push()
        self.write({"a.txt": b"not committed\n"})
        with self.assertRaisesRegex(bridge.Rejected, "uncommitted"):
            self.capture()
        git(self.repo, "checkout", "-q", "--", ".")
        git(self.repo, "switch", "-q", "main")
        with self.assertRaisesRegex(bridge.Rejected, "WRONG_BRANCH"):
            self.capture()
        self.assertIsNone(self.state())

    def test_a_failed_capture_keeps_an_existing_file(self):
        folder = self.out / "own"
        folder.mkdir()
        existing = folder / f"{STAGE}_SNAP_{self.head[:7]}.zip"
        existing.write_bytes(b"mine")
        with self.assertRaisesRegex(bridge.Rejected, "already exists"):
            self.capture(folder)
        self.assertEqual(existing.read_bytes(), b"mine")

    def test_a_tracked_credential_is_reported_without_its_value(self):
        secret = "ghp_" + "a1B2" * 9
        self.commit({"config.txt": secret.encode()})
        self.push()
        self.capture()
        self.assertEqual(len(self.notices), 1)
        self.assertIn("config.txt", self.notices[0])
        self.assertNotIn(secret, self.notices[0])

    def test_every_part_of_a_snapshot_is_checked_for_credentials(self):
        secret = "ghp_" + "a1B2" * 9
        self.apply(self.make(ALPHA))
        path = self.repo / ".git/llm-bridge" / f"{STAGE}.json"
        state = json.loads(path.read_bytes())
        state["pending"]["manifest"]["commit"] = secret  # A record that an earlier build could write.
        path.write_text(json.dumps(state))
        self.commit({}, "applied")
        self.push()
        self.assertEqual(self.check()["result"], "MATCH")
        self.assertIn(secret.encode(), self.captured["last_applied/manifest.json"])
        self.assertEqual(len(self.notices), 1)
        self.assertIn("last_applied/manifest.json", self.notices[0])


class Preconditions(StageCase):
    def rejected(self, code, mission):
        before = self.everything()
        with self.assertRaisesRegex(bridge.Rejected, code) as caught:
            self.apply(mission)
        self.assertNotIn("\n", str(caught.exception))
        self.assertEqual(self.everything(), before)

    def test_the_key_the_name_and_the_manifest_must_agree(self):
        path, key = self.make(ALPHA)
        base = self.head[:7]
        for bad in ("", "APPLY-KEY:", key[:-1], key.replace("APPROVED", "approved"), key + " extra"):
            self.rejected("BAD_APPLY_KEY", (path, bad))
        for bad in (key.replace("M1-r1", "M1-r2"), key.replace("ABC-STG-002", "ABC-STG-003"),
                    key.replace(base, "0000000")):
            self.rejected("KEY_MISMATCH", (path, bad))
        digest = key.split("_")[3]
        self.rejected("ZIP_HASH_MISMATCH", (path, key.replace(digest, "0" * 12)))
        path.write_bytes(path.read_bytes() + b"x")
        self.rejected("ZIP_HASH_MISMATCH", (path, key))
        for field, value in (("stage_id", "ABC-STG-003"), ("mission", "M2"), ("rev", 2),
                             ("base_head", "0" * 40)):
            self.rejected("MANIFEST_MISMATCH", self.make(ALPHA, manifest={field: value}))
        # The seven digits of the ZIP name are only a label. The manifest must name the whole commit.
        for value in (None, "main", "A" * 40, 7, self.head[:7], self.head[:39], self.head + "0"):
            self.rejected("BAD_MANIFEST: base_head", self.make(ALPHA, manifest={"base_head": value}))
        self.rejected("BAD_ZIP_NAME", self.make(ALPHA, filename="mission.zip"))

    def test_a_copied_key_and_a_browser_name_are_accepted(self):
        path, key = self.make(ALPHA, filename=f"{STAGE}_M1-r1_{self.head[:7]} (1).zip", manifest={"rev": 1})
        self.apply((path, f"\n `APPLY-KEY: {key}` \r\n"))
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"alpha one\n")
        self.assertEqual(self.state()["pending"]["rev"], 1)

    def test_only_the_exact_stage_branch_is_accepted(self):
        mission = self.make(ALPHA)
        for branch in ("main", "master", "stage/ABC-STG-003", "stage/ABC-STG-002-fix", "feature"):
            if branch != "main":
                git(self.repo, "branch", branch)
            git(self.repo, "switch", "-q", branch)
            self.rejected("WRONG_BRANCH", mission)

    def test_a_successor_stage_retires_the_old_one(self):
        mission = self.make(ALPHA)
        git(self.repo, "branch", "stage/ABC-STG-002B")
        self.rejected("STAGE_RETIRED", mission)
        git(self.repo, "switch", "-q", "stage/ABC-STG-002B")
        self.rejected("WRONG_BRANCH", mission)
        self.apply(self.make(ALPHA, stage="ABC-STG-002B"))

    def test_the_checkout_must_be_clean_and_at_the_base(self):
        mission = self.make(ALPHA)
        self.write({"untracked.txt": b"mine\n"})
        self.rejected("uncommitted", mission)
        (self.repo / "untracked.txt").unlink()
        self.write({"keep.txt": b"staged\n"})
        git(self.repo, "add", "keep.txt")
        self.rejected("uncommitted", mission)
        self.commit({}, "moved")
        self.rejected("HEAD_MISMATCH", mission)

    def test_the_head_must_equal_the_whole_base(self):
        path, key = self.make(ALPHA)
        mission = stage_package.read_mission(path.name, path.read_bytes(), key)
        state = {"last_confirmed_mission": None, "pending": None}
        stage_lifecycle.require_stage_head(state, mission, self.head)
        for base in (self.head[:7], self.head[:39], self.head[:7] + "0" * 33):
            with self.assertRaisesRegex(bridge.Rejected, "HEAD_MISMATCH"):
                stage_lifecycle.require_stage_head(state, replace(mission, base_head=base), self.head)

    def test_missions_only_move_forward(self):
        def confirm(name, text):
            self.apply(self.make({"a.txt": ("M", text)}, name))
            self.commit({}, name)
            self.push()
            self.assertEqual(self.check()["result"], "MATCH")

        confirm("M1-r2", b"one\n")
        self.rejected("STALE_MISSION", self.make(ALPHA, "M1-r2"))
        self.rejected("STALE_MISSION", self.make(ALPHA, "M1-r1"))
        confirm("M2-r1", b"two\n")  # A new mission starts again at r1.
        confirm("M2-r2", b"three\n")
        self.rejected("STALE_MISSION", self.make(ALPHA, "M2-r1"))
        confirm("M10-r1", b"ten\n")  # Numbers, not text.
        self.rejected("STALE_MISSION", self.make(ALPHA, "M9-r9"))

    def test_a_discarded_mission_can_be_applied_again_but_not_an_older_one(self):
        older = self.make({"a.txt": ("M", b"older\n")}, "M2-r1")
        mission = self.make(ALPHA, "M2-r2")
        self.apply(mission)
        git(self.repo, "checkout", "-q", "--", ".")
        self.rejected("STALE_MISSION", older)
        self.apply(mission)
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"alpha one\n")

    def test_the_archive_has_exactly_the_files_of_the_manifest(self):
        self.rejected("ZIP_CONTENT", self.make(ALPHA, extra=[("files/more.txt", b"x")]))
        self.rejected("ZIP_CONTENT", self.make(ALPHA, extra=[("START-HERE.md", b"x")]))
        self.rejected("ZIP_CONTENT", self.make(ALPHA, extra=[("requests.json", b"{}")]))
        self.rejected("ZIP_CONTENT", self.make(ALPHA, manifest={
            "changes": [{"path": "a.txt", "status": "M"}, {"path": "keep.txt", "status": "M"}]}))
        self.rejected("ZIP_CONTENT", self.make(ALPHA, manifest={"changes": [{"path": "a.txt", "status": "D"}]}))

    def test_unknown_statuses_and_manifests_are_rejected(self):
        for changes in ([], None, [{"path": "a.txt", "status": "R"}], [{"path": "a.txt"}], ["a.txt"]):
            self.rejected("BAD_MANIFEST", self.make(ALPHA, manifest={"changes": changes}))
        for version in (None, 2, "3", True):
            self.rejected("BAD_MANIFEST", self.make(ALPHA, manifest={"version": version}))
        self.rejected("BAD_MANIFEST", self.make(ALPHA, manifest={"rev": "1a"}))

    def test_unsafe_and_repeated_paths_are_rejected(self):
        for path in ("../out.txt", "/etc/x", "C:/x", "a\\b", "a//b", "a/./b", ".git/config", "././a.txt",
                     "nul", "tail.", "", "a/", "x\ny"):
            self.rejected("BAD_PATH", self.make({"a.txt": ("M", b"x\n")}, manifest={
                "changes": [{"path": path, "status": "D"}]}))
        for pair in (("a.txt", "./a.txt"), ("a.txt", "A.TXT")):
            self.rejected("DUPLICATE_PATH", self.make(ALPHA, manifest={
                "changes": [{"path": path, "status": "D"} for path in pair]}))

    def test_one_leading_dot_slash_is_removed_and_dotfiles_stay(self):
        mission = self.make({".config/.keep": ("A", b"dot\n")}, manifest={
            "changes": [{"path": "./.config/.keep", "status": "A"}]})
        self.apply(mission)
        self.assertEqual((self.repo / ".config/.keep").read_bytes(), b"dot\n")

    def test_statuses_must_fit_the_base(self):
        self.rejected("ADDED_FILE_ALREADY_EXISTS", self.make({"a.txt": ("A", b"x\n")}))
        self.rejected("ADDED_FILE_ALREADY_EXISTS", self.make({"folder/data.bin": ("A", b"x\n")}))
        self.rejected("ADDED_FILE_ALREADY_EXISTS", self.make({"A.txt": ("A", b"x\n")}))
        self.rejected("FILE_NOT_TRACKED", self.make({"none.txt": ("M", b"x\n")}))
        self.rejected("FILE_NOT_TRACKED", self.make({"none.txt": ("D", None)}))
        self.rejected("UNCHANGED_FILE_MARKED_M", self.make({"a.txt": ("M", b"alpha\n")}))
        self.rejected("UNCHANGED_FILE_MARKED_M", self.make({"a.txt": ("M", b"alpha\r\n")}))
        self.apply(self.make({"folder/data.bin": ("M", BINARY.replace(b"\n", b"\r\n"))}))

    def test_ignore_rules_exclude_new_files_only(self):
        self.commit({"folder/.gitignore": b"*.log\nsecret/\n", "folder/tracked.log": b"old\n"})
        git(self.repo, "add", "-f", "folder/tracked.log")
        self.commit({}, "tracked although ignored")
        self.assertIn("folder/tracked.log", git(self.repo, "ls-files"))
        for path in ("folder/new.log", "folder/secret/x.txt"):
            self.rejected("IGNORED_FILE", self.make({path: ("A", b"x\n")}))
        self.rejected("IGNORED_FILE", self.make({
            "keep/.gitignore": ("A", b"*.tmp\n"), "keep/x.tmp": ("A", b"x\n")}))
        self.apply(self.make({"folder/tracked.log": ("M", b"new\n"), "other/new.log": ("A", b"x\n")}))
        self.commit({}, "applied")
        self.push()
        self.assertEqual(self.check()["result"], "MATCH")

    def test_a_manifest_carries_no_credential_and_only_valid_text(self):
        secret = "ghp_" + "a1B2" * 9
        key = "-----BEGIN RSA PRIVATE" + " KEY-----"  # Assembled, so that this file has no match itself.
        for manifest in ({"commit": f"use {secret}"}, {"note": [{"deep": key}]}, {secret: 1}):
            self.rejected("CREDENTIAL_FOUND", self.make(ALPHA, manifest=manifest))
            with self.assertRaisesRegex(bridge.Rejected, "CREDENTIAL_FOUND"):
                path, apply_key = self.make(ALPHA, manifest=manifest)
                stage_lifecycle.create_candidate(self.repo, path.name, path.read_bytes(), apply_key,
                                                 runtime=self.runtime)
        escaped = json.dumps({"version": 3, "commit": secret}).replace("ghp_", "\\u0067hp_")
        self.assertNotIn(secret, escaped)
        with self.assertRaisesRegex(bridge.Rejected, "CREDENTIAL_FOUND"):
            stage_package.require_clean_manifest(stage_package.read_document(escaped.encode(), "manifest.json"))
        self.rejected("BAD_MANIFEST", self.make(ALPHA, manifest={"commit": "\ud800"}))
        with self.assertRaisesRegex(bridge.Rejected, "CREDENTIAL_FOUND"):
            stage_package.build_mission(STAGE, "M1", 1, self.head, {}, {"a": b"x"}, commit=secret)
        notices = []  # A file may be a test fixture, so the Owner decides about it.
        self.apply(self.make({"new.txt": ("A", secret.encode())}), notify=notices.append)
        self.assertIn("new.txt", notices[0])
        self.assertNotIn(secret, "".join(notices))

    def test_credential_forms_are_precise(self):
        """The samples are assembled, so that this file does not look like it has a credential itself."""
        slack = "xoxb-" + "123456789012-" + "a1B2" * 6
        token = ".".join(("eyJ" + "hbGciOiJIUzI1NiJ9", "eyJ" + "zdWIiOiIxMjM0In0", "aB3_" * 8))
        for sample in (slack, slack.replace("xoxb", "xoxp"), token, f"Authorization: Bearer {token}"):
            self.assertEqual(stage_package.credential_parts({"a": f"x = '{sample}'".encode()}), ["a"], sample)
        for ordinary in ("xoxb-your-token-goes-right-here-please", "xoxb-1234", "eyJhbGciOiJIUzI1NiJ9",
                         token.rsplit(".", 1)[0], token.replace(".eyJ", ".abc"), "password=hunter2",
                         "api_key: str = os.environ['KEY']", "postgres://user:password@localhost/db"):
            self.assertEqual(stage_package.credential_parts({"a": ordinary.encode()}), [], ordinary)
        for sample in (slack, token, "ghp_" + "a1B2" * 9, "AKIA" + "A" * 16, "-----BEGIN PRIVATE" + " KEY-----"):
            self.assertRegex(sample, ci_result.SECRETS)  # A CI result redacts at least the same forms.

    def test_ci_files_need_an_approved_key(self):
        guarded = (".github/workflows/ci.yml", ".github/actions/x/action.yml", "ci/run.sh", ".circleci/config.yml",
                   ".gitlab-ci.yml", "azure-pipelines.yml", "bitbucket-pipelines.yml", "Jenkinsfile",
                   ".GitHub/Workflows/x.yml", "jenkinsfile", ".travis.yml", "appveyor.yml",
                   ".appveyor.yml", ".drone.yml", ".woodpecker.yml", ".woodpecker/x.yml", ".buildkite/pipeline.yml")
        for path in guarded:
            self.rejected("CI_FILES_NEED_APPROVAL", self.make({path: ("A", b"x\n")}, review="NOREVIEW"))
        self.rejected("CI_FILES_NEED_APPROVAL", self.make({guarded[0]: ("D", None)}, review="NOREVIEW"))
        # The documented boundary: a script that CI runs is a project file, not configuration.
        self.apply(self.make({"docs/ci/notes.md": ("A", b"x\n"), "tests/run.py": ("A", b"x\n"), "a.txt": ("M", b"y\n")}, review="NOREVIEW"))
        self.assertEqual(self.state()["pending"]["review"], "NOREVIEW")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "applied")
        self.apply(self.make({guarded[0]: ("M", b"on: [push, pull_request]\n")}, "M2-r1"))

    def test_a_damaged_record_blocks_without_being_replaced(self):
        folder = self.repo / ".git/llm-bridge"
        folder.mkdir()
        for content in (b"", b"{}", b"[]", b'{"version": 1}'):
            (folder / f"{STAGE}.json").write_bytes(content)
            self.rejected("STAGE_STATE_DAMAGED", self.make(ALPHA))

    def test_a_stage_branch_refuses_the_classic_operations(self):
        with self.assertRaisesRegex(bridge.Rejected, "own Snapshot"):
            bridge.capture_handoff(self.repo, self.out / "specialist.zip", runtime=self.runtime)
        self.assertEqual(tree(self.out), {})


class Effects(StageCase):
    def test_apply_keeps_the_owner_index_and_leaves_no_temporary_file(self):
        before = (self.repo / ".git/index").read_bytes()
        temporary = self.root / "temporary"
        temporary.mkdir()
        with patch("tempfile.tempdir", str(temporary)):
            self.apply(self.make({"new.txt": ("A", b"new\n"), "folder/gone.txt": ("D", None)}))
        self.assertEqual((self.repo / ".git/index").read_bytes(), before)
        self.assertEqual(tree(temporary), {})
        self.assertFalse((self.repo / ".git/index.lock").exists())
        expected = git(self.repo, "ls-tree", "-r", "--name-only", self.state()["pending"]["expected_tree"]).split()
        self.assertEqual(expected, sorted([*self.BASE.keys() - {"folder/gone.txt"}, "new.txt"]))

    def test_a_failure_during_apply_rolls_back(self):
        mission = self.make({"a.txt": ("M", b"x\n"), "new.txt": ("A", b"new\n"), "folder/gone.txt": ("D", None)})
        before = self.everything()
        for name in ("save_state", "expected_tree"):
            with self.subTest(name), patch.object(stage_lifecycle, name, side_effect=OSError(28, "disk full")):
                with self.assertRaises(bridge.ApplyFailed) as caught:
                    self.apply(mission)
            self.assertTrue(caught.exception.restored)
            self.assertIn("ROLLED_BACK", str(caught.exception))
            after = self.everything()
            self.assertEqual({p: d for p, d in after.items() if "/objects/" not in p},
                             {p: d for p, d in before.items() if "/objects/" not in p})
        self.assertIsNone(self.state())
        self.apply(mission)

    def test_an_unproven_rollback_names_the_recovery_steps(self):
        mission = self.make(ALPHA)

        def interfere(*_args, **_options):
            self.write({"a.txt": b"someone else\n"})
            raise OSError(5, "failed")

        with patch.object(stage_lifecycle, "save_state", interfere), self.assertRaises(bridge.ApplyFailed) as caught:
            self.apply(mission)
        self.assertFalse(caught.exception.restored)
        self.assertRegex(str(caught.exception), r"(?s)\ARECOVERY_REQUIRED: .*discard all changes.*Recover Candidates")
        self.assertNotIn("PARTIAL", str(caught.exception))
        self.assertIsNone(self.state())
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"someone else\n")
        for operation in (lambda: self.apply(mission), self.capture):
            with self.assertRaisesRegex(bridge.Rejected, "RECOVERY_REQUIRED"):
                operation()

    def test_a_killed_apply_is_recovered_after_a_discard(self):
        self.recover_after_a_discard()

    def test_a_discard_may_write_the_line_endings_of_windows(self):
        """Git for Windows checks text files out with CRLF, also where the Owner had LF before."""
        git(self.repo, "config", "core.eol", "crlf")
        self.recover_after_a_discard()

    def recover_after_a_discard(self):
        mission, key = self.make({"a.txt": ("M", b"x\n"), "new.txt": ("A", b"new\n")})
        code = f"""if True:
            import os, bridge, stage_lifecycle
            save = bridge.save_file
            def die(*args, **options):
                save(*args, **options)
                os._exit(9)
            bridge.save_file = die
            stage_lifecycle.apply_mission({str(self.repo)!r}, {str(mission)!r}, {key!r},
                                          operational={str(self.root / 'bridge')!r})
        """
        environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
        self.assertEqual(subprocess.run([sys.executable, "-c", code], env=environment).returncode, 9)
        with self.assertRaisesRegex(bridge.Rejected, "RECOVERY_REQUIRED"):
            self.apply((mission, key))
        from journal_store import CandidateStorage
        storage = CandidateStorage(self.root / "state")

        def recover():
            return bridge.recover_candidates(runtime=self.runtime, storage=storage, repo=self.repo)

        self.assertFalse(recover().complete)  # Still partly applied: nothing is closed.
        git(self.repo, "checkout", "-q", "--", ".")
        git(self.repo, "clean", "-fdq")
        self.assertTrue(recover().complete)
        self.apply((mission, key))
        self.assertEqual((self.repo / "new.txt").read_bytes(), b"new\n")

    def test_a_recovery_needs_the_exact_original_state(self):
        """A clean checkout is not enough: the Owner may have committed the partial change."""
        from journal_store import CandidateStorage
        mission = self.make(ALPHA)

        def interfere(*_args, **_options):
            self.write({"a.txt": b"someone else\n"})
            raise OSError(5, "failed")

        with patch.object(stage_lifecycle, "save_state", interfere), self.assertRaises(bridge.ApplyFailed):
            self.apply(mission)
        slot = tree(self.repo / ".git/llm-bridge-recovery")
        self.commit({}, "partial work")
        report = bridge.recover_candidates(runtime=self.runtime, storage=CandidateStorage(self.root / "state"),
                                           repo=self.repo)
        self.assertFalse(report.complete)
        self.assertEqual(tree(self.repo / ".git/llm-bridge-recovery"), slot)

    def temporary_files(self):
        folder = self.root / "temporary"
        folder.mkdir(exist_ok=True)
        return folder, patch.object(tempfile, "tempdir", str(folder))

    def test_no_temporary_index_or_object_survives_a_failure(self):
        """Real Git fails in the middle of each Stage operation. Nothing may stay behind."""
        folder, redirect = self.temporary_files()
        common = self.repo / ".git"
        missing = "0" * 39 + "1"
        reader = stage_lifecycle.Reader(self.repo, self.runtime)

        def expected(worktree, head, paths):
            with bridge.mutation_lock(self.repo) as lock:
                return stage_lifecycle.expected_tree(common, worktree, head, [("M", path) for path in paths],
                                                     runtime=self.runtime, lock=lock)

        before = self.everything()
        with redirect:
            for failing in (lambda: stage_lifecycle.merged_tree(self.repo, common, self.head, missing, self.runtime),
                            lambda: expected(self.repo, missing, ["a.txt"]),
                            lambda: expected(self.repo, self.head, ["nothing.txt"])):
                with self.assertRaises(bridge.Rejected):
                    failing()
                self.assertEqual(list(folder.iterdir()), [])
            self.assertEqual(self.everything(), before)
            # The successful forms leave nothing either, and the index of the Owner stays the same.
            (self.repo / "a.txt").write_bytes(b"other\n")
            index = (common / "index").read_bytes()
            wanted = expected(self.repo, self.head, ["a.txt"])
            self.assertEqual(list(folder.iterdir()), [])
            self.assertEqual((common / "index").read_bytes(), index)
        self.assertEqual(reader.changes(self.head, wanted), [("M", "a.txt")])

    def test_a_merge_simulation_adds_no_object_to_the_repository(self):
        folder, redirect = self.temporary_files()
        first = self.commit({"a.txt": b"ours\n"})
        git(self.repo, "switch", "-q", "main")
        second = self.commit({"keep.txt": b"theirs\n"})
        before = self.everything()
        with redirect:
            merged = stage_lifecycle.merged_tree(self.repo, self.repo / ".git", first, second, self.runtime)
            self.assertEqual(list(folder.iterdir()), [])
        self.assertEqual(self.everything(), before)
        git(self.repo, "merge", "-q", "--no-edit", first)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD^{tree}").strip(), merged)

    def test_a_second_operation_waits_for_nobody(self):
        with bridge.mutation_lock(self.repo), self.assertRaises(bridge.Busy):
            self.apply(self.make(ALPHA))


class DirectCandidate(StageCase):
    def create(self, mission):
        path, key = mission
        return stage_lifecycle.create_candidate(self.repo, path.name, path.read_bytes(), key, runtime=self.runtime)

    def push_candidate(self, **options):
        return stage_lifecycle.push(self.repo, STAGE, runtime=self.runtime, **options)

    def remote(self):
        return git(self.origin, "rev-parse", f"refs/heads/{self.branch}").strip()

    def test_commit_and_push_update_the_same_record(self):
        (self.repo / "run.sh").write_bytes(b"#!/bin/sh\n")
        git(self.repo, "add", "run.sh")
        git(self.repo, "update-index", "--chmod=+x", "run.sh")
        if os.name != "nt":
            (self.repo / "run.sh").chmod(0o755)
        git(self.repo, "commit", "-q", "-m", "tool")
        self.push()
        mission = self.make({"run.sh": ("M", b"#!/bin/sh\necho\n"), "new.txt": ("A", b"new\n"),
                             "folder/gone.txt": ("D", None)}, manifest={"commit": "Three changes"})
        work = {path: data for path, data in tree(self.repo).items() if not path.startswith(".git/")}
        index, head = (self.repo / ".git/index").read_bytes(), self.head
        candidate = self.create(mission)
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)
        self.assertEqual({p: d for p, d in tree(self.repo).items() if not p.startswith(".git/")}, work)
        self.assertEqual((self.head, self.remote()), (head, head))
        self.assertEqual(git(self.repo, "log", "-1", "--format=%P|%an|%ae|%B", candidate.commit).strip(),
                         f"{head}|Owner|owner@example.invalid|Three changes")
        self.assertEqual(git(self.repo, "diff", "--name-status", "--no-renames", head, candidate.commit).split(),
                         ["D", "folder/gone.txt", "A", "new.txt", "M", "run.sh"])
        self.assertTrue(git(self.repo, "ls-tree", candidate.commit, "run.sh").startswith("100755"))
        self.assertIsNone(self.state()["last_confirmed_head"])
        result = self.push_candidate()
        self.assertEqual((result.status, result.remote_head, self.remote()), ("PUSHED", candidate.commit, candidate.commit))
        state = self.state()
        self.assertEqual((state["pending"], state["last_confirmed_head"], state["last_confirmed_mission"]),
                         (None, candidate.commit, "M1"))
        self.assertEqual(state["confirmed"][-1]["identity_check"]["result"], "MATCH")
        self.assertEqual(self.push_candidate().status, "ALREADY_PRESENT")
        git(self.repo, "merge", "-q", "--ff-only", candidate.commit)
        meta = self.capture()
        self.assertEqual((meta["identity_check"]["result"], meta["last_applied"]["mission"]), ("MATCH", "M1"))
        self.assertEqual(json.loads(self.captured["last_applied/manifest.json"])["commit"], "Three changes")

    def test_the_same_guards_protect_a_candidate(self):
        path, key = self.make(ALPHA)
        for mission, code in (((path, key.replace("APPROVED", "NOREVIEW") + "x"), "BAD_APPLY_KEY"),
                              (self.make({".gitlab-ci.yml": ("A", b"x\n")}, review="NOREVIEW"), "CI_FILES"),
                              (self.make({"a.txt": ("A", b"x\n")}), "ADDED_FILE")):
            before = self.everything()
            with self.assertRaisesRegex(bridge.Rejected, code):
                self.create(mission)
            self.assertEqual(self.everything(), before)

    def test_a_remote_that_moved_is_never_overwritten(self):
        self.create(self.make(ALPHA))
        peer = self.root / "peer"
        git(self.root, "clone", "-q", "-b", self.branch, str(self.origin), str(peer))
        (peer / "peer.txt").write_bytes(b"peer\n")
        git(peer, "add", "-A")
        git(peer, "commit", "-q", "-m", "peer")
        git(peer, "push", "-q", "origin", self.branch)
        other = self.remote()
        result = self.push_candidate()
        self.assertEqual((result.status, result.remote_head, self.remote()), ("NOT_PUSHED", other, other))
        self.assertIsNone(self.state()["last_confirmed_head"])

    def test_the_remote_decides_after_a_timeout(self):
        """A timeout says nothing. The push may have arrived, and it is never sent twice."""
        candidate = self.create(self.make(ALPHA))
        real, pushes = bridge.git, []

        def timeout(*args, **options):
            if args[1] == "push":
                pushes.append(args)
                real(*args, **options)
                raise subprocess.TimeoutExpired("git", 120)
            return real(*args, **options)

        with patch.object(bridge, "git", timeout):
            result = self.push_candidate()
        self.assertEqual((result.status, result.remote_head, len(pushes)), ("PUSHED", candidate.commit, 1))
        self.assertEqual(self.state()["last_confirmed_head"], candidate.commit)

    def pushes(self):
        """Count what really leaves for origin."""
        real, sent = bridge.git, []
        return sent, patch.object(bridge, "git", lambda *args, **options: (
            sent.append(args[1]) if args[1] == "push" else None, real(*args, **options))[1])

    def test_a_candidate_that_was_never_recorded_is_not_pushed(self):
        """The process can end after the reference and before the record."""
        head = self.head
        with patch.object(stage_lifecycle, "save_state", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            self.create(self.make(ALPHA))
        orphan = git(self.repo, "rev-parse", f"refs/bridge/stage/{STAGE}").strip()
        self.assertNotEqual(orphan, head)
        sent, counted = self.pushes()
        with counted, self.assertRaisesRegex(bridge.Rejected, "CANDIDATE_NOT_RECORDED"):
            self.push_candidate()
        # The same content in the working tree does not make the orphan a Candidate.
        self.apply(self.make(ALPHA))
        with counted, self.assertRaisesRegex(bridge.Rejected, "CANDIDATE_NOT_RECORDED"):
            self.push_candidate()
        self.assertEqual((sent, self.remote(), self.state()["last_confirmed_head"]), ([], head, None))
        git(self.repo, "checkout", "-q", "--", ".")
        candidate = self.create(self.make(ALPHA))  # The documented way out.
        self.assertEqual((self.push_candidate().status, self.remote()), ("PUSHED", candidate.commit))

    def test_a_replaced_candidate_reference_is_not_pushed(self):
        candidate = self.create(self.make(ALPHA))
        tree_id = git(self.repo, "rev-parse", candidate.commit + "^{tree}").strip()
        other = git(self.repo, "commit-tree", tree_id, "-p", self.head, "-m", "somebody else").strip()
        git(self.repo, "update-ref", f"refs/bridge/stage/{STAGE}", other)
        before = self.state()
        sent, counted = self.pushes()
        with counted, self.assertRaisesRegex(bridge.Rejected, "CANDIDATE_NOT_RECORDED"):
            self.push_candidate()
        git(self.repo, "update-ref", f"refs/bridge/stage/{STAGE}", candidate.commit)
        path = self.repo / ".git/llm-bridge" / f"{STAGE}.json"
        other_tree = git(self.repo, "rev-parse", "HEAD^{tree}").strip()
        path.write_text(json.dumps({**before, "pending": {**before["pending"], "expected_tree": other_tree}}))
        with counted, self.assertRaisesRegex(bridge.Rejected, "CANDIDATE_MISMATCH"):
            self.push_candidate()
        self.assertEqual((sent, self.remote()), ([], self.head))

    def test_a_local_commit_after_the_candidate_stops_the_push(self):
        """origin has not moved, but the push would make the local branch and origin diverge."""
        head = self.head
        candidate = self.create(self.make(ALPHA))
        self.commit({"keep.txt": b"later\n"}, "local work")
        before = self.everything()
        sent, counted = self.pushes()
        with counted, self.assertRaisesRegex(bridge.Rejected, "LOCAL_BRANCH_MOVED"):
            self.push_candidate()
        self.assertEqual((sent, self.remote(), self.everything()), ([], head, before))
        # On top of the Candidate the same work does not diverge, and only the Candidate is pushed.
        git(self.repo, "reset", "-q", "--hard", candidate.commit)
        self.commit({"keep.txt": b"later\n"}, "local work")
        self.assertEqual((self.push_candidate().status, self.remote()), ("PUSHED", candidate.commit))

    def test_a_candidate_that_could_not_be_kept_is_not_recorded(self):
        execute = self.runtime.execute

        def broken(args, **options):
            if args[0] == "update-ref":
                args = (*args[:-1], "0" * 39 + "1")  # Real Git refuses an object that does not exist.
            return execute(args, **options)

        with patch.object(self.runtime, "execute", broken), self.assertRaises(bridge.Rejected):
            self.create(self.make(ALPHA))
        self.assertIsNone(self.state())
        self.assertEqual(git(self.repo, "for-each-ref", "refs/bridge/"), "")

    def test_no_answer_after_a_push_is_unknown(self):
        self.create(self.make(ALPHA))
        real, pushes = bridge.git, []

        def unplugged(*args, **options):
            if args[1] == "push" or args[1] == "ls-remote" and pushes:
                pushes.append(args[1])
                raise subprocess.TimeoutExpired("git", 120)
            return real(*args, **options)

        with patch.object(bridge, "git", unplugged):
            result = self.push_candidate()
        self.assertEqual((result.status, pushes), ("UNKNOWN", ["push", "ls-remote"]))
        self.assertIsNone(self.state()["last_confirmed_head"])
        self.origin.rename(self.root / "gone.git")
        with self.assertRaisesRegex(bridge.Rejected, "NO_REMOTE_READBACK"):
            self.push_candidate()


class Packages(StageCase):
    def test_missions_are_reproducible_and_accepted(self):
        meta = self.capture()
        snapshot = next((self.out / "0").iterdir())
        work = self.root / "work"
        for path, data in stage_package.read_snapshot(snapshot).files.items():
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            (work / path).write_bytes(data)
        (work / "a.txt").write_bytes(b"alpha one\n")
        (work / "folder/gone.txt").unlink()
        folders = [self.root / name for name in ("one", "two")]
        paths = []
        for folder in folders:
            folder.mkdir()
            paths.append(stage_package.mission_from_work(snapshot, work, "M1", "r1", folder,
                                                         delete=["folder/gone.txt"], commit="Two changes"))
        self.assertEqual(paths[0].read_bytes(), paths[1].read_bytes())
        self.assertEqual(paths[0].name, f"{STAGE}_M1-r1_{meta['head'][:7]}.zip")
        import zipfile
        with zipfile.ZipFile(paths[0]) as archive:
            self.assertEqual([(item.filename, item.date_time, item.compress_type, item.external_attr >> 16)
                              for item in archive.infolist()],
                             [(name, (1980, 1, 1, 0, 0, 0), zipfile.ZIP_DEFLATED, 0o100644)
                              for name in ("files/a.txt", "manifest.json")])
        digest = hashlib.sha256(paths[0].read_bytes()).hexdigest()[:12]
        result = self.apply((paths[0], f"{paths[0].stem}_{digest}_APPROVED"))
        self.assertEqual(result.commit_message, "Two changes")
        self.assertFalse((self.repo / "folder/gone.txt").exists())
        with self.assertRaisesRegex(bridge.Rejected, "--delete"):
            stage_package.mission_from_work(snapshot, work, "M1", "r2", folders[0])

    def test_the_reader_accepts_every_unambiguous_layout(self):
        self.commit({"files/a.txt": b"nested\n", "snapshot.json": b"{}\n"}, "tricky names")
        self.push()
        meta = self.capture()
        entries, files = self.captured, {p: d for p, d in {
            **self.BASE, "files/a.txt": b"nested\n", "snapshot.json": b"{}\n"}.items() if p != "folder/data.bin"}

        def pack(name, content):
            import zipfile
            with zipfile.ZipFile(self.root / name, "w") as archive:
                for path, data in content.items():
                    archive.writestr(path, data)
            return self.root / name

        folder = self.root / "folder"
        for path, data in entries.items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_bytes(data)
        for source in (pack("same.zip", entries), pack("wrapped.zip", {"top/" + p: d for p, d in entries.items()}),
                       folder):
            content = stage_package.read_snapshot(source)
            self.assertEqual((content.files, content.document), (files, meta))
        plain = {p: d for p, d in files.items() if p != "snapshot.json"}
        legacy = {**plain, "snapshot.json": json.dumps({**meta, "hashes": {
            p: h for p, h in meta["hashes"].items() if p != "snapshot.json"}}).encode()}
        self.assertEqual(stage_package.read_snapshot(pack("legacy.zip", legacy)).files, plain)
        for name, content, code in (
                ("own.zip", {"files/snapshot.json": b"{}", "files/a.txt": b"x"}, "NO_ROOT_SNAPSHOT"),
                ("fixture.zip", {"repo/snapshot.json": b"{}", "repo/a.txt": b"x"}, "BAD_MANIFEST|NO_ROOT"),
                ("both.zip", {**legacy, "files/keep.txt": b"keep\n"}, "DUPLICATE_PATH"),
                ("missing.zip", {p: d for p, d in entries.items() if p != "files/keep.txt"}, "missing"),
                ("changed.zip", {**entries, "files/keep.txt": b"other"}, "integrity"),
                ("more.zip", {**entries, "more.txt": b"x"}, "Unexpected")):
            with self.subTest(name), self.assertRaisesRegex(bridge.Rejected, code):
                stage_package.read_snapshot(pack(name, content))

    def test_other_captures_say_whether_the_commit_is_on_origin(self):
        git(self.repo, "switch", "-q", "main")
        git(self.repo, "fetch", "-q", "origin")
        for name, expected in (("pushed.zip", None), ("local.zip", True)):
            bridge.snapshot(self.repo, self.root / name, runtime=self.runtime, notify=lambda text: None)
            document = json.loads(read_zip(self.root / name)["snapshot.json"])
            self.assertEqual(document.get("unpushed"), expected)
            self.commit({"a.txt": b"local\n"})


if __name__ == "__main__":
    unittest.main()
