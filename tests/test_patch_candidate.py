"""Patch Candidate lifecycle, marker, recovery and handoff on real Git."""
from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest
from unittest.mock import patch

import bridge
import patch_candidate
from candidate_fixtures import CandidateCase, Crash, git, link_directory, remove_tree, tree
from filesystem import FilesystemError
from git_metadata import MetadataDrift
from git_runtime import PATCH_BRANCH_PREFIX
from journal_store import JournalStore
from patch_candidate import (
    DesktopCli, LaunchStatus, PatchCandidateStopped, PatchState as S, TRANSITIONS, prepare, resume,
)

MARKER = ".git/bridge-meta/patch-candidate/handoff-marker.v1.json"


class PatchCase(CandidateCase):
    ID = "candidate-1"

    def setUp(self):
        super().setUp()
        self.staging = self.root / "state/patch/.staging" / self.ID
        self.ready = self.root / "state/patch/.ready" / self.ID

    def prepare(self, mission=None, **options):
        return prepare(self.repo, mission or self.make_mission(), runtime=self.runtime,
                       storage=self.storage, candidate_id=self.ID, launch=False, **options)

    def resume(self, **options):
        return resume(self.ID, runtime=self.runtime, storage=self.storage, **options)

    def crash(self, stage):
        with self.assertRaises(Crash):
            self.prepare(checkpoint=self.crash_at(stage))

    def assert_quarantined(self, pattern=""):
        before = tree(self.staging) if self.staging.is_dir() else None
        with self.assertRaisesRegex(PatchCandidateStopped, pattern) as caught:
            self.resume()
        self.assertEqual(caught.exception.state, S.QUARANTINED)
        self.assertFalse(self.ready.exists())
        if before is not None:
            self.assertEqual(tree(self.staging), before, "Quarantine changed evidence.")
        # Quarantine is terminal: another attempt neither retries nor repairs.
        report = self.resume()
        self.assertEqual(report.state, S.QUARANTINED)
        if before is not None:
            self.assertEqual(tree(self.staging), before)
        return report

    def assert_output(self, root, output=None):
        files = {p: d for p, d in tree(root).items() if not p.startswith(".git/")}
        self.assertEqual(files, output or self.OUTPUT)


class Lifecycle(PatchCase):
    def test_complete_handoff_is_standalone_reviewable_and_committable(self):
        owner = self.owner_state()
        report = self.prepare()
        self.assertEqual((report.state, report.receipt), (S.OWNER_OWNED, "VALID"))
        self.assertEqual(report.path, self.ready)
        self.assertEqual(report.review_required, ())
        self.assertEqual(report.commit_message, self.MESSAGE)
        self.assertEqual(self.owner_state(), owner)
        self.assertEqual(git(self.repo, "for-each-ref", "refs/bridge"), "")
        self.assertFalse(self.staging.exists())
        self.assert_output(self.ready)

        branch = "bridge/patch-candidate/" + self.ID
        self.assertEqual(git(self.ready, "symbolic-ref", "HEAD").strip(), "refs/heads/" + branch)
        self.assertEqual(git(self.ready, "for-each-ref", "--format=%(refname) %(objectname) %(upstream)").strip(),
                         f"refs/heads/{branch} {self.head}")
        self.assertEqual(git(self.ready, "diff", "--cached", "--name-only"), "")
        self.assertEqual(git(self.ready, "status", "--porcelain", "-uall"),
                         " M a.txt\n D folder/gone.txt\n?? new/added.txt\n")
        self.assertTrue((self.ready / ".git").is_dir())
        for forbidden in ("objects/info/alternates", "FETCH_HEAD", "ORIG_HEAD", "shallow", "hooks"):
            self.assertFalse((self.ready / ".git" / forbidden).exists(), forbidden)
        self.assertEqual(git(self.ready, "remote", "get-url", "origin").strip(), self.ORIGIN)

        # The repository must work without its source and accept a local commit.
        remove_tree(self.repo)
        git(self.ready, "add", "-A")
        git(self.ready, "commit", "-q", "-m", report.commit_message)
        git(self.ready, "fsck", "--full", "--strict")
        self.assertEqual(git(self.ready, "show", "HEAD:a.txt"), "alpha changed\n")
        self.assertEqual(git(self.ready, "rev-parse", "HEAD^").strip(), self.head)

    def test_sha256_repository_is_supported(self):
        self.reinitialize(object_format="sha256")
        report = self.prepare()
        self.assertEqual(report.state, S.OWNER_OWNED)
        self.assertEqual(git(self.ready, "rev-parse", "HEAD").strip(), self.head)
        self.assertEqual(len(self.head), 64)

    def test_crlf_checkout_keeps_the_snapshot_bytes_and_a_clean_baseline(self):
        for name in ("a.txt", "keep.txt"):
            path = self.repo / name
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        git(self.repo, "add", "--renormalize", ".")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        output = {**self.OUTPUT, "a.txt": b"alpha changed\r\n", "keep.txt": b"keep\r\n",
                  "folder/gone.txt": b"remove me\n"}
        self.assertEqual(self.prepare(self.make_mission(output=output)).state, S.OWNER_OWNED)
        self.assert_output(self.ready, output)
        self.assertEqual(git(self.ready, "diff", "--name-only"), "a.txt\n")

    def test_later_source_branch_movement_does_not_change_the_candidate(self):
        mission = self.make_mission()

        def move(stage):
            if stage == "persisted":
                git(self.repo, "switch", "-q", "-c", "elsewhere")
                (self.repo / "a.txt").write_bytes(b"other\n")
                git(self.repo, "commit", "-q", "-am", "moved")

        report = self.prepare(mission, checkpoint=move)
        self.assertEqual(report.state, S.OWNER_OWNED)
        self.assertEqual(git(self.ready, "rev-parse", "HEAD").strip(), self.head)
        self.assert_output(self.ready)

    @unittest.skipUnless(os.name == "posix", "NTFS has no POSIX execute bit.")
    def test_executable_mode_is_preserved(self):
        (self.repo / "keep.txt").chmod(0o755)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "mode")
        self.assertEqual(self.prepare().state, S.OWNER_OWNED)
        self.assertTrue(os.access(self.ready / "keep.txt", os.X_OK))
        self.assertEqual(git(self.ready, "diff", "--summary"), " delete mode 100644 folder/gone.txt\n")

    def test_unusable_mission_or_overlapping_state_is_rejected_before_any_effect(self):
        mission = self.make_mission()
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "newer")
        owner = self.owner_state()
        with self.assertRaisesRegex(bridge.Rejected, "matching fresh snapshot"):
            self.prepare(mission)
        inside = type(self.storage)(self.repo / "state")
        with self.assertRaises(Exception):
            prepare(self.repo, mission, runtime=self.runtime, storage=inside, launch=False)
        self.assertEqual(self.owner_state(), owner)
        self.assertFalse((self.root / "state").exists())
        self.assertEqual(git(self.repo, "for-each-ref", "refs/bridge"), "")


    def test_a_mission_swapped_after_validation_has_no_effect(self):
        """The bytes that were checked are the bytes that are hashed, stored and applied."""
        mission = self.make_mission()
        original, swap = self.swap_after_first_read(mission)
        with swap:
            report = self.prepare(mission)
        self.assertNotEqual(mission.read_bytes(), original)  # The swap did happen.
        self.assertEqual((report.state, report.commit_message, report.review_required),
                         (S.OWNER_OWNED, self.MESSAGE, ()))
        self.assert_output(self.ready)
        stored = self.root / "state/patch/missions" / (self.ID + ".zip")
        self.assertEqual(stored.read_bytes(), original)
        with self.storage.directory("patch", "journals") as parent, JournalStore.open(
                parent, patch_candidate.JOURNAL_TYPE, self.ID, durability=self.storage.durability) as journal:
            self.assertEqual(journal.records()[0].data["mission_sha256"], bridge.digest(original))

    def test_a_stored_mission_swapped_after_its_check_is_not_applied(self):
        mission = self.make_mission()
        other = self.make_mission("other", {**self.OUTPUT, "a.txt": b"swapped\n"}).read_bytes()
        stored = self.root / "state/patch/missions" / (self.ID + ".zip")
        real = bridge.package

        def package(source, metadata):
            if stored.exists():
                stored.write_bytes(other)
            return real(source, metadata)
        with patch.object(bridge, "package", package):
            self.assertEqual(self.prepare(mission).state, S.OWNER_OWNED)
        self.assertEqual(stored.read_bytes(), other)
        self.assert_output(self.ready)

    def test_an_unreadable_mission_is_rejected_before_any_effect(self):
        before = self.owner_state()
        for operation in (self.prepare, lambda mission: bridge.apply(
                self.repo, mission, runtime=self.runtime, storage=self.storage)):
            for mission in (self.root / "missing.zip", self.root):
                with self.subTest(mission.name), self.assertRaisesRegex(bridge.Rejected, "Cannot read"):
                    operation(mission)
        self.assertEqual(self.owner_state(), before)
        self.assertFalse((self.root / "state").exists())


class Remotes(PatchCase):
    def test_unusable_origins_are_omitted_without_guessing(self):
        cases = {
            "none": [], "local": [str(self.root / "elsewhere")], "relative": ["../elsewhere"],
            "file": ["file:///srv/repo.git"], "unc": [r"\\server\share\repo"],
            "helper": ["ext::sh -c touch% pwned"], "plain-http": ["http://example.invalid/r.git"],
            "multiple": [self.ORIGIN, "https://example.invalid/other.git"],
        }
        for number, (name, urls) in enumerate(cases.items()):
            with self.subTest(name):
                self.ID = f"remote-{number}"
                self.ready = self.root / "state/patch/.ready" / self.ID
                git(self.repo, "config", "--unset-all", "remote.origin.url", check=False)
                for url in urls:
                    git(self.repo, "config", "--add", "remote.origin.url", url)
                report = self.prepare(self.make_mission("m-" + name))
                self.assertEqual(report.state, S.OWNER_OWNED)
                self.assertEqual(git(self.ready, "remote"), "")
                self.assertIn("no remote", report.remote_note)

    def test_unsafe_push_url_omits_the_remote_and_valid_ssh_pair_is_kept(self):
        git(self.repo, "config", "remote.origin.pushurl", str(self.root / "local"))
        self.assertEqual(self.prepare().state, S.OWNER_OWNED)
        self.assertEqual(git(self.ready, "remote"), "")
        self.ID, self.ready = "ssh", self.root / "state/patch/.ready/ssh"
        git(self.repo, "config", "remote.origin.url", "git@example.invalid:owner/repo.git")
        git(self.repo, "config", "remote.origin.pushurl", "ssh://git@example.invalid/owner/repo.git")
        self.assertEqual(self.prepare(self.make_mission("ssh")).state, S.OWNER_OWNED)
        self.assertEqual(git(self.ready, "remote", "get-url", "origin").strip(),
                         "git@example.invalid:owner/repo.git")
        self.assertEqual(git(self.ready, "remote", "get-url", "--push", "origin").strip(),
                         "ssh://git@example.invalid/owner/repo.git")

    def test_embedded_credentials_are_rejected_and_never_reported(self):
        git(self.repo, "config", "remote.origin.url", "https://user:hunter2@example.invalid/r.git")
        with self.assertRaises(bridge.Rejected) as caught:
            self.prepare(self._mission_without_origin())
        self.assertNotIn("hunter2", str(caught.exception))
        self.assertFalse((self.root / "state/patch").exists())

    def _mission_without_origin(self):
        url = git(self.repo, "config", "remote.origin.url").strip()
        git(self.repo, "config", "remote.origin.url", self.ORIGIN)
        mission = self.make_mission()
        git(self.repo, "config", "remote.origin.url", url)
        return mission


class States(unittest.TestCase):
    def test_registry_is_exactly_the_canonical_one(self):
        # Transcribed from the accepted Canonical Patch Candidate State Registry.
        canonical = {
            "BUNDLE_PERSISTED": "ALLOCATING QUARANTINED", "ALLOCATING": "CLONING QUARANTINED",
            "CLONING": "CLONED_UNVERIFIED QUARANTINED",
            "CLONED_UNVERIFIED": "BASELINE_VERIFIED QUARANTINED",
            "BASELINE_VERIFIED": "BRANCH_READY QUARANTINED",
            "BRANCH_READY": "TRANSFORMING QUARANTINED", "TRANSFORMING": "TRANSFORMED QUARANTINED",
            "TRANSFORMED": "VERIFYING QUARANTINED", "VERIFYING": "READY_STAGED QUARANTINED",
            "READY_STAGED": "HANDOFF_PENDING QUARANTINED",
            "HANDOFF_PENDING": "OWNER_OWNED HANDOFF_UNKNOWN QUARANTINED",
            "OWNER_OWNED": "OWNER_ACTIVE OWNER_REMOVED", "OWNER_ACTIVE": "OWNER_REMOVED",
            "OWNER_REMOVED": "", "HANDOFF_UNKNOWN": "", "QUARANTINED": "",
        }
        self.assertEqual({s.value for s in S}, set(canonical))
        for source, target in itertools.product(S, S):
            self.assertEqual(target in TRANSITIONS[source], target.value in canonical[source.value].split(),
                             f"{source.value} -> {target.value}")


class Recovery(PatchCase):
    # Each stage has complete evidence, so continuing cannot guess anything.
    def assert_safe_stages(self, stages):
        mission = self.make_mission()
        for number, stage in enumerate(stages):
            with self.subTest(stage):
                self.ID = f"safe-{number}"
                self.staging = self.root / "state/patch/.staging" / self.ID
                self.ready = self.root / "state/patch/.ready" / self.ID
                with self.assertRaises(Crash):
                    self.prepare(mission, checkpoint=self.crash_at(stage))
                report = self.resume()
                self.assertEqual((report.state, report.receipt, report.review_required),
                                 (S.OWNER_OWNED, "VALID", ()))
                self.assertFalse(self.staging.exists())
                self.assert_output(self.ready)
                self.assertEqual(report.reconstructed, stage == "activated")

    def test_crash_before_transformation_resumes_to_one_verified_candidate(self):
        self.assert_safe_stages(["ALLOCATING", "CLONING", "CLONED_UNVERIFIED", "BASELINE_VERIFIED",
                                 "BRANCH_READY"])

    def test_crash_around_the_marker_resumes_to_one_verified_candidate(self):
        self.assert_safe_stages(["TRANSFORMED", "intent", "marker-intent", "marker-written",
                                 "marker-renamed", "marker-durable"])

    def test_crash_during_verification_resumes_to_one_verified_candidate(self):
        self.assert_safe_stages(["VERIFYING", "attested", "READY_STAGED"])

    def test_crash_around_the_handoff_resumes_to_one_verified_candidate(self):
        self.assert_safe_stages(["HANDOFF_PENDING", "before-activation", "activated", "OWNER_OWNED",
                                 "receipt-written", "receipt", "post-activation"])

    def test_interrupted_effects_without_complete_evidence_are_quarantined(self):
        mission = self.make_mission()
        for number, stage in enumerate(["staging-created", "CANDIDATE_INIT", "BUNDLE_IMPORT",
                                        "CREATE_BRANCH", "READ_INDEX", "CHECKOUT_BASELINE",
                                        "transform-file", "transform-change", "marker-temp-unrecorded", "marker-temp"]):
            with self.subTest(stage):
                self.ID = f"unsafe-{number}"
                self.staging = self.root / "state/patch/.staging" / self.ID
                self.ready = self.root / "state/patch/.ready" / self.ID
                with self.assertRaises(Crash):
                    self.prepare(mission, checkpoint=self.crash_at(stage))
                self.assertTrue(self.staging.exists())
                self.assert_quarantined()

    def test_real_process_death_during_import_ends_git_and_is_not_trusted(self):
        mission = self.make_mission()
        script = textwrap.dedent(f"""
            import os, sys
            sys.path[:0] = {[str(Path(bridge.__file__).parent)]!r}
            from pathlib import Path
            import patch_candidate
            from git_runtime import GitRuntime
            from journal_store import CandidateStorage
            def die(stage):
                if stage == "BUNDLE_IMPORT":
                    os._exit(23)
            patch_candidate.prepare({str(self.repo)!r}, {str(mission)!r}, runtime=GitRuntime(),
                storage=CandidateStorage(Path({str(self.root / 'state')!r})),
                candidate_id={self.ID!r}, launch=False, checkpoint=die)
        """)
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assert_quarantined("interrupted")

    def test_interrupted_line_ending_restore_is_never_accepted(self):
        for name in ("a.txt", "keep.txt"):
            path = self.repo / name
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        git(self.repo, "add", "--renormalize", ".")
        for number, stage in enumerate(("transform-file", "transform-line-ending")):
            with self.subTest(stage):
                self.ID = f"endings-{number}"
                self.staging = self.root / "state/patch/.staging" / self.ID
                self.ready = self.root / "state/patch/.ready" / self.ID
                mission = self.make_mission(
                    f"endings-{number}", {**self.OUTPUT, "keep.txt": b"keep\r\n", "a.txt": b"changed\r\n"})
                with self.assertRaises(Crash):
                    self.prepare(mission, checkpoint=self.crash_at(stage))
                converted = [p for p in ("a.txt", "keep.txt")
                             if b"\r\n" in (self.staging / p).read_bytes()]
                self.assertEqual(len(converted), number)
                self.assert_quarantined("differ|inventory")

    def test_interrupted_transform_never_reports_a_partial_output(self):
        self.crash("transform-file")
        self.assertEqual((self.staging / "a.txt").read_bytes(), b"alpha\n")
        self.assert_quarantined("differ|inventory")

    def test_unknown_staging_directory_is_not_adopted(self):
        self.crash("ALLOCATING")
        self.staging.mkdir(parents=True)
        (self.staging / "foreign").write_bytes(b"keep")
        self.assert_quarantined("without recorded identity")

    def test_replaced_staging_directory_is_detected_by_identity(self):
        self.crash("READY_STAGED")
        moved = self.staging.with_name("moved")
        self.staging.rename(moved)
        import shutil
        shutil.copytree(moved, self.staging)
        self.assert_quarantined("replaced")

    def test_missing_or_changed_bundle_stops_before_import(self):
        self.crash("CLONING")
        bundle = next((self.root / "state/bundles").glob("*/source.bundle"))
        data = bundle.read_bytes()
        bundle.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        self.assert_quarantined("bundle")

    def test_contradictory_journal_is_never_continued(self):
        self.crash("CLONED_UNVERIFIED")
        journal = self.root / "state/patch/journals" / self.ID
        records = sorted(journal.glob("record-*.json"))
        records[-1].write_bytes(records[-1].read_bytes().replace(b"CLONED_UNVERIFIED", b"BASELINE_VERIFIED"))
        with self.assertRaisesRegex(PatchCandidateStopped, "inconsistent"):
            self.resume()
        self.assertTrue(self.staging.is_dir())
        self.assertFalse(self.ready.exists())


class Integrity(PatchCase):
    """Every pre-handoff change must stop activation and stay preserved."""

    def tampered(self, change, pattern="", stage="READY_STAGED"):
        self.crash(stage)
        change()
        return self.assert_quarantined(pattern)

    def test_git_operation_state_files_are_drift(self):
        mission = self.make_mission()
        cases = {
            "FETCH_HEAD": b"", "ORIG_HEAD": self.head.encode() + b"\n", "index.lock": b"",
            "config.lock": b"", "packed-refs.lock": b"", "MERGE_HEAD": b"x", "shallow": b"",
            "objects/info/alternates": b"/elsewhere\n", "objects/pack/tmp_pack_ab12": b"p",
            "objects/tmp_obj_ab12": b"o", "logs/refs/heads/other": b"x", "refs/heads/other": b"x",
            "bridge-meta/patch-candidate/extra.json": b"{}", "bridge-meta/other": b"x",
            "hooks/pre-commit": b"#!/bin/sh\n", "info/exclude": b"*\n", "objects/pack/x.keep": b"",
        }
        with self.assertRaises(Crash):
            self.prepare(mission, checkpoint=self.crash_at("READY_STAGED"))
        with self.storage.directory("patch", "journals") as parent, JournalStore.open(
                parent, patch_candidate.JOURNAL_TYPE, self.ID, durability=self.storage.durability) as journal:
            candidate = patch_candidate.PatchCandidate(self.storage, journal, self.runtime)
            candidate._check_all(self.staging)
            for name, data in cases.items():
                with self.subTest(name):
                    path = self.staging / ".git" / name
                    created = [p for p in path.parents if not p.exists()]
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                    with self.assertRaisesRegex((MetadataDrift, FilesystemError), name.split("/")[0]):
                        candidate._check_all(self.staging)
                    path.unlink()
                    for directory in created:
                        directory.rmdir()
            candidate._check_all(self.staging)  # Only the listed entry caused each rejection.
        path = self.staging / ".git/index.lock"
        path.write_bytes(b"")
        self.assert_quarantined(r"index\.lock")
        self.assertTrue(path.exists(), "Bridge must never remove a lock.")

    def test_real_owner_reset_before_handoff_is_drift(self):
        self.tampered(lambda: git(self.staging, "reset", "-q", "HEAD"), "ORIG_HEAD|changed")

    def test_reference_moved_by_git_before_handoff_is_drift(self):
        self.tampered(lambda: git(self.staging, "commit", "-q", "--allow-empty", "-m", "early"))

    def test_config_change_is_drift(self):
        self.tampered(lambda: git(self.staging, "config", "core.hooksPath", "elsewhere"))

    def test_same_bytes_in_a_replaced_index_are_drift(self):
        def replace():
            index = self.staging / ".git/index"
            data = index.read_bytes()
            index.rename(self.root / "old-index")
            index.write_bytes(data)
        self.tampered(replace, "changed")

    def test_missing_head_is_never_restored(self):
        self.tampered(lambda: (self.staging / ".git/HEAD").unlink())

    def test_working_tree_byte_change_stops_activation(self):
        self.tampered(lambda: (self.staging / "keep.txt").write_bytes(b"kepT\n"), "bytes differ")

    def test_extra_and_marker_like_working_tree_files_are_not_excluded(self):
        self.tampered(lambda: (self.staging / "handoff-marker.v1.json").write_bytes(b"{}"), "extra")

    def test_extra_empty_directory_is_detected(self):
        self.tampered(lambda: (self.staging / "empty").mkdir(), "empty directory")

    def test_ignored_generated_file_is_detected(self):
        self.tampered(lambda: (self.staging / "keep.pyc").write_bytes(b"x"), "extra")

    def test_linked_marker_directory_is_rejected(self):
        """A symlink, or a real NTFS junction on Windows."""
        def link():
            folder = (self.staging / MARKER).parent
            folder.rename(self.root / "marker-directory")
            link_directory(folder, self.root / "marker-directory")
        self.tampered(link)

    @unittest.skipUnless(os.name == "posix", "Creating links on Windows needs a privilege; NTFS suite covers it.")
    def test_marker_symlink_is_rejected(self):
        def link():
            marker = self.staging / MARKER
            marker.rename(self.root / "marker")
            marker.symlink_to(self.root / "marker")
        self.tampered(link)

    def test_marker_edit_replacement_and_removal_are_quarantined(self):
        mission = self.make_mission()

        def edit(path):
            data = path.read_bytes()
            path.write_bytes(data.replace(b'"schema_version":1', b'"schema_version":2'))

        def replace(path):
            data = path.read_bytes()
            path.rename(self.root / "old-marker")
            path.write_bytes(data)

        for number, change in enumerate((edit, replace, Path.unlink)):
            with self.subTest(change=number):
                self.ID = f"marker-{number}"
                self.staging = self.root / "state/patch/.staging" / self.ID
                self.ready = self.root / "state/patch/.ready" / self.ID
                with self.assertRaises(Crash):
                    self.prepare(mission, checkpoint=self.crash_at("HANDOFF_PENDING"))
                marker = self.staging / MARKER
                change(marker)
                present = marker.exists()
                self.assert_quarantined()
                self.assertEqual(marker.exists(), present, "The marker was rebuilt.")
                (self.root / "old-marker").unlink(missing_ok=True)

    def test_marker_holds_the_contract_fields_and_no_lifecycle_state(self):
        self.prepare()
        marker = json.loads((self.ready / MARKER).read_bytes())
        self.assertEqual(set(marker), {
            "schema_version", "candidate_id", "generation_id", "handoff_token", "source_bundle_sha256",
            "source_commit_oid", "source_tree_oid", "object_format", "candidate_directory_identity",
            "git_directory_identity", "expected_head", "expected_index_tree_oid",
            "expected_output_tree_oid", "expected_worktree_manifest_sha256",
            "expected_config_policy_id", "expected_metadata_policy_id"})
        self.assertEqual(marker["source_commit_oid"], self.head)
        # Independent oracle: what plain Git records for the same working tree.
        git(self.ready, "add", "-A")
        self.assertEqual(marker["expected_output_tree_oid"], git(self.ready, "write-tree").strip())
        self.assertEqual(marker["expected_index_tree_oid"],
                         git(self.ready, "rev-parse", "HEAD^{tree}").strip())
        for state in S:
            self.assertNotIn(state.value, (self.ready / MARKER).read_text())


class Handoff(PatchCase):
    def receipt_path(self):
        return self.root / "state/patch/receipts" / f"{self.ID}.receipt.v2.json"

    def receipt(self):
        return json.loads(self.receipt_path().read_bytes())

    def records(self):
        journal = self.root / "state/patch/journals" / self.ID
        return [json.loads(path.read_bytes()) for path in sorted(journal.glob("record-*.json"))]

    def test_receipt_holds_the_contract_evidence_and_precedes_the_final_check(self):
        self.prepare()
        receipt, marker = self.receipt(), json.loads((self.ready / MARKER).read_bytes())
        self.assertEqual(set(receipt), {
            "schema_version", "candidate_id", "generation_id", "handoff_token", "marker_sha256", "ready",
            "candidate_directory_identity", "expected_tree_oid", "worktree_manifest_sha256",
            "metadata_sha256", "verification"})
        self.assertEqual((receipt["candidate_id"], receipt["handoff_token"]), (self.ID, marker["handoff_token"]))
        self.assertEqual(receipt["worktree_manifest_sha256"], marker["expected_worktree_manifest_sha256"])
        self.assertRegex(receipt["metadata_sha256"], r"\A[0-9a-f]{64}\Z")
        self.assertEqual(receipt["verification"], {
            "stage": "BEFORE_ACTIVATION", "result": "PASSED",
            "checks": dict.fromkeys(("metadata", "marker", "index", "working_tree", "object_closure"), True)})
        # Independent oracle: what plain Git records for the same working tree.
        git(self.ready, "add", "-A")
        self.assertEqual(receipt["expected_tree_oid"], git(self.ready, "write-tree").strip())
        kinds = [r["data"].get("state", r["kind"]) for r in self.records()]
        self.assertLess(kinds.index("OWNER_OWNED"), kinds.index("HANDOFF_RECEIPT"))
        self.assertLess(kinds.index("HANDOFF_RECEIPT"), kinds.index("POST_ACTIVATION_CHECKED"))

    def test_changed_or_lost_receipt_is_invalid_and_blocks_the_commit_offer(self):
        for number, change in enumerate((
                lambda p: p.write_bytes(p.read_bytes().replace(b'"PASSED"', b'"FAILED"')),
                lambda p: p.write_bytes(b""), Path.unlink)):
            with self.subTest(change=number):
                self.ID = f"receipt-{number}"
                self.ready = self.root / "state/patch/.ready" / self.ID
                self.prepare(self.make_mission(f"receipt-{number}"))
                change(self.receipt_path())
                for _ in range(2):
                    report = self.resume()
                    self.assertEqual((report.state, report.receipt, report.consumable),
                                     (S.OWNER_OWNED, "INVALID", False))
                    self.assertTrue(any("receipt" in r for r in report.review_required))

    def test_receipt_is_evaluated_without_ownership(self):
        self.crash("HANDOFF_PENDING")
        self.staging.rename(self.root / "taken")
        self.receipt_path().parent.mkdir()
        self.receipt_path().write_bytes(b"{}")
        with self.assertRaises(PatchCandidateStopped):
            self.resume()
        report = self.resume()
        self.assertEqual((report.state, report.receipt), (S.HANDOFF_UNKNOWN, "INVALID"))
        self.assertIn(str(self.staging), report.summary())
        self.assertIn("for review only", report.summary())
        self.assertNotIn("You own", report.summary())
        self.assertTrue(any("not at" in r for r in report.review_required))

    def test_post_activation_failure_keeps_ownership_and_requests_review(self):
        original = patch_candidate.PatchCandidate._check_all

        def fail(candidate, path):
            if path == self.ready:
                raise patch_candidate.VerificationFailed("injected")
            return original(candidate, path)

        with patch.object(patch_candidate.PatchCandidate, "_check_all", fail):
            report = self.prepare()
        self.assertEqual(report.state, S.OWNER_OWNED)
        self.assertTrue(any("Post-activation" in r for r in report.review_required))
        self.assertFalse(report.consumable)
        # The receipt keeps saying only what was true before the activation.
        self.assertEqual(report.receipt, "VALID")
        self.assertEqual(self.receipt()["verification"]["stage"], "BEFORE_ACTIVATION")
        self.assertTrue(self.ready.is_dir())
        self.assertFalse(self.staging.exists())

    def test_receipt_failure_keeps_ownership_and_never_fabricates_one(self):
        original = patch_candidate.atomic_write_no_replace

        def fail(directory, name, payload, **options):
            if name.endswith(".receipt.v2.json"):
                raise FilesystemError("injected")
            return original(directory, name, payload, **options)

        with patch.object(patch_candidate, "atomic_write_no_replace", fail):
            report = self.prepare()
        self.assertEqual((report.state, report.receipt), (S.OWNER_OWNED, "ABSENT"))
        self.assertTrue(report.review_required)
        again = self.resume()
        self.assertEqual((again.state, again.receipt), (S.OWNER_OWNED, "ABSENT"))
        self.assertTrue(again.review_required)

    def test_both_paths_absent_without_receipt_is_unknown_and_not_recreated(self):
        self.crash("HANDOFF_PENDING")
        self.staging.rename(self.root / "taken")
        with self.assertRaises(PatchCandidateStopped) as caught:
            self.resume()
        self.assertEqual(caught.exception.state, S.HANDOFF_UNKNOWN)
        self.assertEqual(self.resume().state, S.HANDOFF_UNKNOWN)
        self.assertFalse(self.ready.exists() or self.staging.exists())

    def test_foreign_ready_directory_is_preserved(self):
        self.crash("HANDOFF_PENDING")
        self.ready.mkdir(parents=True)
        (self.ready / "owner.txt").write_bytes(b"mine")
        staging = tree(self.staging)
        with self.assertRaises(PatchCandidateStopped) as caught:
            self.resume()
        self.assertEqual(caught.exception.state, S.QUARANTINED)
        self.assertEqual(tree(self.ready), {"owner.txt": b"mine"})
        self.assertEqual(tree(self.staging), staging)

    def test_a_proven_failed_rename_is_retried_without_a_state_claim(self):
        original = patch_candidate.SafeDirectory.rename_directory_no_replace
        attempts = []

        def flaky(source, directory, target, name, **options):
            attempts.append(name)
            if len(attempts) < 3:
                raise PermissionError(13, "injected sharing violation")
            return original(source, directory, target, name, **options)

        with patch.object(patch_candidate.SafeDirectory, "rename_directory_no_replace", flaky):
            report = self.prepare()
        self.assertEqual((report.state, len(attempts)), (S.OWNER_OWNED, 3))

    def test_a_rename_that_never_succeeds_leaves_a_resumable_staged_candidate(self):
        with patch.object(patch_candidate.SafeDirectory, "rename_directory_no_replace",
                          side_effect=PermissionError(13, "injected")), \
                patch.object(patch_candidate.time, "sleep"):
            with self.assertRaises(PatchCandidateStopped) as caught:
                self.prepare()
        self.assertEqual(caught.exception.state, S.HANDOFF_PENDING)
        self.assertFalse(self.ready.exists())
        self.assertEqual(self.resume().state, S.OWNER_OWNED)

    def test_ordinary_owner_git_activity_never_costs_ownership(self):
        self.prepare()
        git(self.ready, "add", "-A")
        self.assertEqual(self.resume().state, S.OWNER_OWNED)  # Staging alone is not proof.
        git(self.ready, "commit", "-q", "-m", "mine")
        git(self.ready, "reset", "-q", "--soft", "HEAD^")
        git(self.ready, "commit", "-q", "-m", "mine again")
        git(self.ready, "fetch", "-q", str(self.repo), "main")
        git(self.ready, "switch", "-q", "-c", "topic")
        git(self.ready, "pack-refs", "--all")
        (self.ready / ".git/index.lock").write_bytes(b"")
        before = tree(self.ready)
        self.assertTrue({".git/FETCH_HEAD", ".git/ORIG_HEAD"} <= before.keys())
        report = self.resume()
        self.assertEqual((report.state, report.review_required), (S.OWNER_ACTIVE, ()))
        self.assertEqual(tree(self.ready), before)

    def test_marker_removal_after_handoff_is_reported_but_not_repaired(self):
        self.prepare()
        (self.ready / MARKER).unlink()
        report = self.resume()
        self.assertEqual(report.state, S.OWNER_OWNED)
        self.assertTrue(any("marker" in r for r in report.review_required))
        self.assertFalse((self.ready / MARKER).exists())

    def test_removed_candidate_is_terminal_and_never_recreated(self):
        self.prepare()
        remove_tree(self.ready)
        self.assertEqual(self.resume().state, S.OWNER_REMOVED)
        self.assertEqual(self.resume(launch=True).launch, LaunchStatus.NOT_ATTEMPTED)
        self.assertFalse(self.ready.exists() or self.staging.exists())


class OwnerActivity(PatchCase):
    """OWNER_ACTIVE needs an act of the Owner, not a background fetch."""

    def test_a_background_fetch_is_not_activity(self):
        self.prepare()
        upstream = self.root / "upstream"
        git(self.root, "clone", "-q", str(self.repo), str(upstream))
        git(upstream, "commit", "-q", "--allow-empty", "-m", "other work")
        git(upstream, "tag", "v9")
        git(upstream, "branch", "topic")
        git(self.ready, "-c", f"remote.origin.url={upstream}", "-c", "protocol.file.allow=always",
            "fetch", "-q", "--tags", str(upstream), "+refs/heads/*:refs/remotes/origin/*")
        for pack in (False, True):
            if pack:
                git(self.ready, "pack-refs", "--all")
            refs = git(self.ready, "for-each-ref", "--format=%(refname)").split()
            self.assertIn("refs/remotes/origin/topic", refs)
            self.assertIn("refs/tags/v9", refs)
            self.assertEqual(self.resume().state, S.OWNER_OWNED)

    def test_each_act_of_the_owner_is_activity(self):
        for name, act in {
            "commit": lambda: git(self.ready, "commit", "-q", "--allow-empty", "-m", "x"),
            "branch": lambda: git(self.ready, "branch", "topic"),
            "renamed": lambda: git(self.ready, "branch", "-m", "topic"),
            "stash": lambda: git(self.ready, "update-ref", "refs/stash", self.head),
            "published": lambda: git(self.ready, "update-ref", "refs/remotes/origin/" + PATCH_BRANCH_PREFIX
                                     + self.ID, self.head),
        }.items():
            with self.subTest(name):
                self.ID = f"act-{name}"
                self.ready = self.root / "state/patch/.ready" / self.ID
                self.prepare(self.make_mission(f"act-{name}"))
                self.assertEqual(self.resume().state, S.OWNER_OWNED)
                act()
                self.assertEqual(self.resume().state, S.OWNER_ACTIVE)


class Consumption(PatchCase):
    """Only a handed-off Candidate may be captured, changed, synced or committed."""

    def assert_refused(self, folder, mission, pattern):
        before = tree(self.root)
        for name, operation in {
            "snapshot": lambda: bridge.snapshot(folder, self.root / "x.zip", runtime=self.runtime,
                                                storage=self.storage),
            "apply": lambda: bridge.apply(folder, mission, runtime=self.runtime, storage=self.storage),
            "sync": lambda: bridge.sync_repository(folder, storage=self.storage),
            "patch": lambda: patch_candidate.prepare(folder, mission, runtime=self.runtime,
                                                     storage=self.storage, launch=False),
        }.items():
            with self.subTest(operation=name), self.assertRaisesRegex(bridge.Rejected, pattern):
                operation()
        self.assertEqual(tree(self.root), before)

    def test_the_allowlist_holds_exactly_the_handed_off_states(self):
        self.assertEqual(patch_candidate.CONSUMABLE, {S.OWNER_OWNED, S.OWNER_ACTIVE})
        for state in S:
            report = patch_candidate.PatchReport(self.ID, state, self.ready)
            self.assertEqual(report.consumable, state in {S.OWNER_OWNED, S.OWNER_ACTIVE}, state)
            self.assertFalse(patch_candidate.PatchReport(
                self.ID, state, self.ready, review_required=("x",)).consumable)

    def test_a_quarantined_repository_is_refused_wherever_it_is(self):
        self.crash("BRANCH_READY")
        mission = self.root / "mission/out/mission.zip"
        self.assert_refused(self.staging, mission, "is BRANCH_READY.*not handed to you")
        (self.staging / "a.txt").write_bytes(b"foreign\n")
        self.assert_quarantined()
        git(self.staging, "checkout", "-q", "--", "a.txt")
        # Clean, and on its own Candidate branch: nothing but the record says no.
        self.assertEqual(git(self.staging, "status", "--porcelain"), "")
        self.assert_refused(self.staging, mission, "is QUARANTINED")
        linked = self.root / "linked"
        git(self.staging, "worktree", "add", "-q", "-b", "work", str(linked))
        self.assert_refused(linked, mission, "is QUARANTINED")
        git(self.staging, "worktree", "remove", str(linked))
        moved = self.staging.rename(self.root / "moved")
        self.assert_refused(moved, mission, "is QUARANTINED")
        git(moved, "switch", "-q", "work")
        self.assert_refused(moved, mission, "is QUARANTINED")
        # An ordinary clone that only contains the branch is not the Candidate.
        clone = self.root / "clone"
        git(self.root, "clone", "-q", "-b", PATCH_BRANCH_PREFIX + self.ID, str(moved), str(clone))
        patch_candidate.require_consumable(clone, self.storage)

    def test_an_unrecorded_folder_in_the_managed_area_is_refused(self):
        self.crash("BRANCH_READY")
        import shutil
        shutil.copytree(self.staging, self.staging.with_name("copy"))
        mission = self.root / "mission/out/mission.zip"
        self.assert_refused(self.staging.with_name("copy"), mission, "has no record")

    def test_unreadable_records_refuse_instead_of_allowing(self):
        self.prepare()
        record = sorted((self.root / "state/patch/journals" / self.ID).glob("record-*.json"))[-1]
        record.write_bytes(record.read_bytes() + b" ")
        self.assert_refused(self.ready, self.root / "mission/out/mission.zip", "cannot be read")

    def test_a_handed_off_repository_continues_like_any_other(self):
        self.prepare()
        git(self.ready, "add", "-A")
        git(self.ready, "commit", "-q", "-m", "mine")
        bridge.snapshot(self.ready, self.root / "next.zip", runtime=self.runtime, storage=self.storage)
        self.assertEqual(self.resume().state, S.OWNER_ACTIVE)
        bridge.snapshot(self.ready, self.root / "active.zip", runtime=self.runtime, storage=self.storage)
        moved = self.ready.rename(self.root / "mine")
        self.assertEqual(self.resume().state, S.OWNER_REMOVED)
        bridge.snapshot(moved, self.root / "moved.zip", runtime=self.runtime, storage=self.storage)

    def test_the_interface_offers_a_commit_only_for_a_consumable_candidate(self):
        import app
        environment = {"LLM_BRIDGE_STATE_DIR": str(self.storage.root)}
        opened = []
        with patch.dict(os.environ, environment), patch.object(bridge, "open_folder", opened.append):
            self.prepare()
            report, commit, _, _ = app.App.open_patch_result(self.ID)
            self.assertEqual((commit, opened), (self.MESSAGE, [self.ready]))
            self.assertIn("Suggested commit message", report)
            handed_off = self.ready
            self.ID, self.staging, self.ready = (
                "bad", self.staging.with_name("bad"), self.ready.with_name("bad"))
            mission = self.root / "mission/out/mission.zip"
            with self.assertRaises(Crash):
                self.prepare(mission, checkpoint=self.crash_at("BRANCH_READY"))
            (self.staging / "a.txt").write_bytes(b"foreign\n")
            self.assert_quarantined()
            report, commit, _, _ = app.App.open_patch_result("bad")
            self.assertEqual((commit, opened), ("", [handed_off, self.staging]))
            self.assertIn("review only", report)
            self.assertNotIn("Suggested commit message", report)
            remove_tree(self.staging)
            report, commit, _, _ = app.App.open_patch_result("bad")
            self.assertEqual((commit, len(opened)), ("", 2))
            self.assertIn("no folder to open", report)


class Desktop(PatchCase):
    def cli(self, code):
        script = self.root / "cli.py"
        script.write_text(textwrap.dedent(f"""
            import json, os, sys
            json.dump([sys.argv[1:], os.environ.get("ELECTRON_RUN_AS_NODE"),
                       sorted(k for k in os.environ if k.startswith("GIT_"))],
                      open({str(self.root / 'call.json')!r}, "w"))
            sys.exit({code})
        """))
        return DesktopCli(Path(sys.executable), script)

    def test_cli_receives_the_exact_path_and_success_is_not_activation(self):
        self.prepare()
        report = resume(self.ID, runtime=self.runtime, storage=self.storage, launch=True,
                        desktop=self.cli(0))
        self.assertEqual((report.state, report.launch), (S.OWNER_OWNED, LaunchStatus.REQUESTED))
        self.assertEqual(json.loads((self.root / "call.json").read_text()),
                         [["open", str(self.ready)], "1", []])

    def test_launch_failure_keeps_ownership_and_shows_the_path(self):
        self.prepare()
        for desktop in (self.cli(1), DesktopCli(self.root / "missing.exe", self.root / "cli.js")):
            report = resume(self.ID, runtime=self.runtime, storage=self.storage, launch=True, desktop=desktop)
            self.assertEqual((report.state, report.launch), (S.OWNER_OWNED, LaunchStatus.FAILED))
            self.assertIn(str(self.ready), report.summary())

    def test_discovery_requires_the_real_installed_layout(self):
        base = self.root / "local"
        environment = {"LOCALAPPDATA": str(base)}
        self.assertIsNone(patch_candidate.find_desktop(environment, windows=True))
        for version in ("4.0.1", "3.9.9", "4.0.10"):
            app = base / "GitHubDesktop" / f"app-{version}"
            for name in ("GitHubDesktop.exe", "resources/app/cli.js", "resources/app/static/github.bat"):
                (app / name).parent.mkdir(parents=True, exist_ok=True)
                (app / name).write_bytes(b"")
        found = patch_candidate.find_desktop(environment, windows=True)
        self.assertEqual(found.executable.parent.name, "app-4.0.10")
        (found.executable.parent / "resources/app/static/github.bat").unlink()
        self.assertEqual(patch_candidate.find_desktop(environment, windows=True).executable.parent.name,
                         "app-4.0.1")
        self.assertIsNone(patch_candidate.find_desktop(environment, windows=False))


if __name__ == "__main__":
    unittest.main()
