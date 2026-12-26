"""Mission Candidate routing, registration, recovery and handoff on real Git."""
from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch

import bridge
import mission_candidate
from candidate_fixtures import CandidateCase, Crash, git, remove_tree, tree
from candidate_registry import CandidateRegistry, CandidateState as S
from journal_store import JournalStore
from mission_candidate import MissionCandidateStopped, open_candidate, prepare, recover


class MissionCase(CandidateCase):
    ID = "mission-1"

    def setUp(self):
        super().setUp()
        self.path = self.root / "state/mission/worktrees" / self.ID

    @property
    def branch(self):
        return "bridge/mission-candidate/" + self.ID

    def prepare(self, mission=None, **options):
        return prepare(self.repo, mission or self.make_mission(), runtime=self.runtime,
                       storage=self.storage, candidate_id=self.ID, **options)

    def recover(self, **options):
        return recover(self.ID, runtime=self.runtime, storage=self.storage, **options)

    def crash(self, stage, mission=None):
        with self.assertRaises(Crash):
            self.prepare(mission, checkpoint=self.crash_at(stage))

    def refs(self):
        return git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)").split("\n")

    def registry_state(self):
        with CandidateRegistry.open(self.root / "state/mission/registry", self.ID,
                                    durability=self.storage.durability) as registry:
            return registry.current().state

    def owner_checkout(self):
        """The Owner's files, index, HEAD and current branch; other refs may be added."""
        worktree, head, index, config, _, stash = self.owner_state()
        return worktree, head, index, config, stash, git(self.repo, "rev-parse", "HEAD")

    def assert_output(self, output=None):
        self.assertEqual({p: d for p, d in tree(self.path).items() if p != ".git"}, output or self.OUTPUT)


class Routing(MissionCase):
    def test_protected_branches_in_any_case_use_an_independent_candidate(self):
        for number, branch in enumerate(("main", "master", "Main", "MASTER")):
            with self.subTest(branch):
                self.reinitialize(branch=branch)
                mission = self.make_mission(f"m{number}")
                before = self.owner_checkout()
                result = bridge.apply(self.repo, mission, runtime=self.runtime, storage=self.storage)
                report = result.candidate
                self.assertEqual((result.readiness, report.state),
                                 (bridge.Readiness.READY, S.READY_FOR_OWNER_REVIEW))
                self.assertEqual(self.owner_checkout(), before)
                self.path = report.path
                self.assert_output()
                self.assertEqual(git(report.path, "symbolic-ref", "HEAD").strip(),
                                 "refs/heads/" + report.branch)
                self.assertEqual(git(report.path, "status", "--porcelain", "-uall"),
                                 " M a.txt\n D folder/gone.txt\n?? new/added.txt\n")
                self.assertNotIn("dedicated branch", result.summary())
                self.assertIn(str(report.path), result.summary())

    def test_a_mission_swapped_after_validation_has_no_effect(self):
        """The bytes that were checked are the bytes that are hashed, stored and applied."""
        for direct in (False, True):
            with self.subTest(direct_apply_entry=direct):
                self.reinitialize()
                self.ID = f"swap-{direct}".lower()
                original, swap = self.swap_after_first_read(self.make_mission(f"m-{direct}"))
                with swap:
                    mission = self.root / f"m-{direct}/out/mission.zip"
                    if direct:
                        report = bridge.apply(self.repo, mission, runtime=self.runtime,
                                              storage=self.storage).candidate
                        self.ID = report.candidate_id
                    else:
                        report = self.prepare(mission).candidate
                self.assertNotEqual(mission.read_bytes(), original)  # The swap did happen.
                self.path = report.path
                self.assertEqual((report.state, report.commit_message),
                                 (S.READY_FOR_OWNER_REVIEW, self.MESSAGE))
                self.assert_output()
                stored = self.root / "state/mission/missions" / (self.ID + ".zip")
                self.assertEqual(stored.read_bytes(), original)
                with CandidateRegistry.open(self.root / "state/mission/registry", self.ID,
                                            durability=self.storage.durability) as registry:
                    self.assertEqual(registry.current().data["mission_sha256"], bridge.digest(original))
                remove_tree(self.root / "swapped")

    def test_a_stored_mission_swapped_after_its_check_is_not_applied(self):
        mission = self.make_mission()
        other = self.make_mission("other", {**self.OUTPUT, "a.txt": b"swapped\n"}).read_bytes()
        stored = self.root / "state/mission/missions" / (self.ID + ".zip")
        real = bridge.package

        def package(source, metadata):
            if stored.exists():
                stored.write_bytes(other)
            return real(source, metadata)
        with patch.object(bridge, "package", package):
            self.assertEqual(self.prepare(mission).candidate.state, S.READY_FOR_OWNER_REVIEW)
        self.assertEqual(stored.read_bytes(), other)
        self.assert_output()

    def test_ordinary_branch_keeps_direct_apply(self):
        git(self.repo, "switch", "-q", "-c", "main-work")
        result = bridge.apply(self.repo, self.make_mission(), runtime=self.runtime, storage=self.storage)
        self.assertIsNone(result.candidate)
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"alpha changed\n")
        self.assertFalse((self.root / "state").exists())

    def test_detached_head_is_rejected_with_its_reason(self):
        mission = self.make_mission()
        git(self.repo, "switch", "-q", "--detach")
        with self.assertRaisesRegex(bridge.Rejected, "[Dd]etached|branch"):
            bridge.apply(self.repo, mission, runtime=self.runtime, storage=self.storage)
        self.assertFalse((self.root / "state").exists())

    def test_missing_remote_keeps_the_local_workflow(self):
        git(self.repo, "remote", "remove", "origin")
        self.assertEqual(self.prepare().candidate.state, S.READY_FOR_OWNER_REVIEW)
        git(self.path, "add", "-A")
        git(self.path, "commit", "-q", "-m", self.MESSAGE)
        self.assertEqual(git(self.path, "rev-parse", "HEAD^").strip(), self.head)
        self.assertEqual(git(self.repo, "rev-parse", "main").strip(), self.head)

    def test_legacy_mission_with_a_recorded_local_origin_still_matches(self):
        git(self.repo, "remote", "set-url", "origin", "../elsewhere")
        with patch.object(bridge, "snapshot_origin", lambda repo, runtime: "../elsewhere"):
            mission = self.make_mission()
        self.assertEqual(bridge.package(mission, "manifest.json")[0]["origin"], "../elsewhere")
        self.assertEqual(self.prepare(mission).candidate.state, S.READY_FOR_OWNER_REVIEW)
        git(self.repo, "remote", "set-url", "origin", "../another")
        self.ID = "second"
        with self.assertRaisesRegex(bridge.Rejected, "matching fresh snapshot"):
            self.prepare(mission)

    def test_dirty_or_stale_source_is_rejected_before_any_effect(self):
        mission = self.make_mission()
        (self.repo / "keep.txt").write_bytes(b"dirty\n")
        before = self.owner_state()
        with self.assertRaises(bridge.Rejected):
            self.prepare(mission)
        self.assertEqual(self.owner_state(), before)
        self.assertFalse((self.root / "state").exists())


class MutationBoundary(MissionCase):
    """main/master are protected where files change, not only by routing."""

    def test_transaction_itself_refuses_a_protected_checkout(self):
        manifest, payload = bridge.package(self.make_mission(), "manifest.json")
        for branch in ("main", "Master"):
            with self.subTest(branch):
                git(self.repo, "branch", "-m", branch)
                state = bridge.git_state(self.repo, clean=True, runtime=self.runtime)
                before = self.owner_state()
                with self.assertRaisesRegex(bridge.Rejected, "never changes files on main or master"):
                    bridge.apply_changes(self.repo, manifest, payload, state, runtime=self.runtime)
                self.assertEqual(self.owner_state(), before)

    def test_switch_to_main_during_direct_apply_is_stopped_before_the_first_write(self):
        git(self.repo, "switch", "-q", "-c", "work")
        mission = self.make_mission()
        before = tree(self.repo / "folder"), (self.repo / "a.txt").read_bytes()
        original = bridge.verify_index_bytes

        def switch(repo, index, **options):
            original(repo, index, **options)
            git(self.repo, "switch", "-q", "main")

        with patch.object(bridge, "verify_index_bytes", switch):
            with self.assertRaises((bridge.Rejected, bridge.ApplyFailed)):
                bridge.apply(self.repo, mission, runtime=self.runtime, storage=self.storage)
        self.assertEqual((tree(self.repo / "folder"), (self.repo / "a.txt").read_bytes()), before)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")


class Registration(MissionCase):
    def test_existing_branch_or_directory_is_never_reused(self):
        mission = self.make_mission()
        git(self.repo, "branch", self.branch.upper().replace("BRIDGE/MISSION-CANDIDATE", "bridge/mission-candidate"))
        refs = self.refs()
        with self.assertRaisesRegex(bridge.Rejected, "already exists"):
            self.prepare(mission)
        self.assertEqual((self.refs(), self.registry_state()), (refs, S.CREATION_FAILED))
        self.assertFalse(self.path.exists())
        self.ID = "occupied"
        self.path = self.path.with_name(self.ID)
        self.path.mkdir(parents=True)
        (self.path / "owner.txt").write_bytes(b"mine")
        with self.assertRaises(Exception):
            self.prepare(mission)
        self.assertEqual(self.registry_state(), S.CREATION_FAILED)
        self.assertEqual(tree(self.path), {"owner.txt": b"mine"})
        self.assertEqual(self.refs(), refs)

    def test_foreign_locked_and_missing_registrations_are_preserved(self):
        locked, gone = self.root / "locked", self.root / "gone"
        git(self.repo, "worktree", "add", "-q", "-b", "one", str(locked))
        git(self.repo, "worktree", "lock", "--reason", "mine", str(locked))
        git(self.repo, "worktree", "add", "-q", "-b", "two", str(gone))
        gone.rename(self.root / "elsewhere")
        before = {n: tree(self.repo / ".git/worktrees" / n) for n in ("locked", "gone")}
        self.assertEqual(self.prepare().candidate.state, S.READY_FOR_OWNER_REVIEW)
        self.assertEqual({n: tree(self.repo / ".git/worktrees" / n) for n in ("locked", "gone")}, before)

    def test_repository_hooks_and_checkout_automation_do_not_run(self):
        evidence = self.root / "hook-ran"
        for name in ("post-checkout", "reference-transaction", "post-index-change"):
            hook = self.repo / ".git/hooks" / name
            hook.parent.mkdir(exist_ok=True)
            hook.write_text(f"#!/bin/sh\necho {name} >> '{evidence.as_posix()}'\n")
            hook.chmod(0o755)
        self.assertEqual(self.prepare().candidate.state, S.READY_FOR_OWNER_REVIEW)
        self.assertFalse(evidence.exists())

    def test_crlf_source_bytes_are_reproduced_before_apply(self):
        path = self.repo / "keep.txt"
        path.write_bytes(b"keep\r\n")
        git(self.repo, "add", "--renormalize", ".")
        output = {**self.OUTPUT, "keep.txt": b"keep\r\n"}
        self.assertEqual(self.prepare(self.make_mission(output=output)).candidate.state,
                         S.READY_FOR_OWNER_REVIEW)
        self.assert_output(output)
        self.assertNotIn("keep.txt", git(self.path, "status", "--porcelain"))

    def test_ignored_owner_files_are_recorded_and_do_not_block(self):
        (self.repo / ".git/info/exclude").write_text("*.local\n")
        (self.repo / "settings.local").write_bytes(b"private")
        self.assertEqual(self.prepare().candidate.state, S.READY_FOR_OWNER_REVIEW)
        self.assertFalse((self.path / "settings.local").exists())
        self.assertEqual((self.repo / "settings.local").read_bytes(), b"private")

    def test_owner_change_before_registration_creates_nothing_and_needs_review(self):
        def commit(stage):
            if stage == "registering":
                git(self.repo, "commit", "-q", "--allow-empty", "-m", "owner")
        with self.assertRaises(MissionCandidateStopped) as caught:
            self.prepare(checkpoint=commit)
        self.assertEqual(caught.exception.state, S.REVIEW_REQUIRED)
        self.assertFalse(any(self.branch in ref for ref in self.refs()))
        self.assertEqual(os.listdir(self.path), [])


class Recovery(MissionCase):
    def test_interruption_before_the_intent_is_a_proven_creation_failure(self):
        mission = self.make_mission()
        for number, stage in enumerate(("requested", "creating")):
            with self.subTest(stage):
                self.ID = f"early-{number}"
                refs = self.refs()
                self.crash(stage, mission)
                self.assertEqual(self.recover().state, S.CREATION_FAILED)
                self.assertEqual(self.refs(), refs)

    def recover_all(self):
        return bridge.recover_candidates(runtime=self.runtime, storage=self.storage, repo=self.repo)

    def test_death_before_the_operation_journal_is_a_proven_creation_failure(self):
        """The request is durable first, so its journal can be absent or without a record."""
        mission, refs = self.make_mission(), self.refs()
        real = JournalStore.append

        def no_record(journal, *args, **options):
            if journal.journal_type == mission_candidate.OPERATION_JOURNAL:
                raise Crash("before the first record")
            return real(journal, *args, **options)
        for number, (name, effect) in enumerate((("create", Crash("no journal")), ("append", no_record))):
            with self.subTest(name):
                self.ID = f"request-{number}"
                options = {"new": effect} if callable(effect) else {"side_effect": effect}
                with patch.object(JournalStore, name, **options), self.assertRaises(Crash):
                    self.prepare(mission)
                self.assertEqual(self.registry_state(), S.REQUESTED)
                for _ in range(2):
                    report = self.recover_all()
                    self.assertTrue(report.complete, report.summary())
                    self.assertEqual((self.registry_state(), self.refs()), (S.CREATION_FAILED, refs))

    def test_a_later_missing_journal_still_stops_recovery(self):
        self.crash("registering")
        (self.root / "state/mission/operations" / self.ID).rename(self.root / "taken")
        report = self.recover_all()
        self.assertFalse(report.complete)
        self.assertIn("could not be recovered", report.summary())
        self.assertEqual(self.registry_state(), S.REGISTERING)

    def test_a_finished_candidate_that_the_owner_removed_needs_no_recovery(self):
        """README.md tells the Owner to use exactly this Git command."""
        for opened in (False, True):
            with self.subTest(opened=opened):
                self.ID = f"removed-{opened}".lower()
                self.path = self.path.with_name(self.ID)
                self.prepare(self.make_mission(self.ID))
                if opened:
                    open_candidate(self.ID, runtime=self.runtime, storage=self.storage, opener=lambda path: None)
                git(self.path, "add", "-A")
                git(self.path, "commit", "-q", "-m", self.MESSAGE)
                git(self.repo, "worktree", "remove", str(self.path))
                records = tree(self.root / "state/mission/registry" / self.ID)
                report = self.recover_all()
                self.assertTrue(report.complete, report.summary())
                self.assertEqual(report.entries, [])
                self.assertFalse(self.path.exists())
                self.assertEqual(tree(self.root / "state/mission/registry" / self.ID), records)
                with self.assertRaisesRegex(bridge.Rejected, "removed or moved"):
                    open_candidate(self.ID, runtime=self.runtime, storage=self.storage, opener=self.fail)

    def test_a_removed_unfinished_candidate_is_named_and_a_replaced_one_still_stops(self):
        self.crash("applying")
        self.path.rename(self.root / "moved")
        report = self.recover_all()
        self.assertTrue(report.complete)
        self.assertRegex(report.summary(), "removed or moved")
        self.path.mkdir()  # Another object at the recorded place is never accepted.
        report = self.recover_all()
        self.assertFalse(report.complete)
        self.assertIn("could not be recovered", report.summary())
        self.assertEqual(os.listdir(self.path), [])

    def test_a_short_block_of_the_backup_does_not_leave_cleanup_pending(self):
        """A Windows scanner holds a new file open for a moment, and its folder cannot be renamed."""
        real, blocked = os.rename, []

        def rename(source, *args, **options):
            if str(source).endswith("llm-bridge-recovery") and len(blocked) < 2:
                blocked.append(source)
                raise PermissionError(13, "in use")
            return real(source, *args, **options)
        notices = []
        with patch.object(os, "rename", rename):
            result = self.prepare(notify=notices.append)
        self.assertEqual((len(blocked), result.candidate.state, notices),
                         (2, S.READY_FOR_OWNER_REVIEW, []))

    def test_pending_cleanup_is_finished_by_recovery(self):
        with patch.object(bridge, "retire_recovery", return_value=False):
            result = self.prepare()
            self.assertEqual(result.candidate.state, S.CLEANUP_PENDING)
            self.assertIn("choose Recover Candidates", result.summary())
            report = self.recover_all()
            self.assertFalse(report.complete)
            self.assertNotIn(self.MESSAGE, report.summary())
        slot = self.repo / ".git/worktrees" / self.ID / "llm-bridge-recovery"
        self.assertTrue(slot.exists())
        for _ in range(2):
            report = self.recover_all()
            self.assertTrue(report.complete, report.summary())
            self.assertIn(f"Suggested commit message: {self.MESSAGE}", report.summary())
        self.assertFalse(slot.exists())
        self.assert_output()

    def test_an_unverified_recovery_slot_is_never_closed(self):
        with patch.object(bridge, "finish_recovery", return_value=bridge.Readiness.REVIEW_REQUIRED):
            self.assertEqual(self.prepare().candidate.state, S.CLEANUP_PENDING)
        slot = self.repo / ".git/worktrees" / self.ID / "llm-bridge-recovery"
        before = tree(slot)
        report = self.recover_all()
        self.assertFalse(report.complete)
        self.assertIn("REVIEW_REQUIRED", report.summary())
        self.assertNotIn(self.MESSAGE, report.summary())
        self.assertEqual(tree(slot), before)

    def test_proven_no_effect_is_retried_only_on_request(self):
        self.crash("registering")
        self.assertEqual(self.recover().state, S.REGISTERING)
        self.assertEqual(self.recover(retry=True).state, S.READY_FOR_OWNER_REVIEW)
        self.assert_output()

    def test_other_references_are_recorded_evidence_and_never_a_conflict(self):
        """The Owner may fetch and tag between an interruption and its recovery."""
        self.crash("registering")
        git(self.repo, "tag", "owner-tag")
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.head)
        self.assertEqual(self.recover(retry=True).state, S.READY_FOR_OWNER_REVIEW)
        records = b"".join(tree(self.root / "state/mission/registry" / self.ID).values())
        self.assertRegex(records, rb'"references_sha256":"[0-9a-f]{64}"')

    def test_durable_success_with_matching_postconditions_reconstructs_registered(self):
        self.crash("worktree-added")
        report = self.recover()
        self.assertEqual((report.state, report.reconstructed), (S.REGISTERED, True))
        self.assertEqual(self.recover(retry=True).state, S.READY_FOR_OWNER_REVIEW)
        self.assert_output()

    def assert_review_preserves_everything(self):
        files, refs = tree(self.path), self.refs()
        registrations = tree(self.repo / ".git/worktrees") if (self.repo / ".git/worktrees").exists() else {}
        for _ in range(2):
            self.assertEqual(self.recover(retry=True).state, S.REVIEW_REQUIRED)
            self.assertEqual((tree(self.path), self.refs()), (files, refs))
            after = tree(self.repo / ".git/worktrees") if registrations else {}
            self.assertEqual(after, registrations)

    def test_branch_without_registration_requires_review(self):
        self.crash("registering")
        git(self.repo, "branch", self.branch, self.head)
        self.assert_review_preserves_everything()

    def test_complete_looking_registration_without_durable_success_requires_review(self):
        self.crash("registering")
        git(self.repo, "worktree", "add", "-q", "-b", self.branch, str(self.path), self.head)
        self.assert_review_preserves_everything()

    def test_drift_after_registration_requires_review(self):
        self.crash("worktree-added")
        (self.path / "a.txt").write_bytes(b"someone else\n")
        self.assert_review_preserves_everything()

    def test_reference_lock_is_preserved(self):
        self.crash("registering")
        lock = self.repo / ".git/refs/heads" / (self.branch + ".lock")
        lock.parent.mkdir(parents=True)
        lock.write_bytes(b"")
        self.assert_review_preserves_everything()
        self.assertTrue(lock.exists())

    def test_interrupted_application_requires_review_and_keeps_the_owner_checkout(self):
        mission = self.make_mission()
        for number, stage in enumerate(("applying", "applied")):
            with self.subTest(stage):
                self.ID = f"apply-{number}"
                self.path = self.path.with_name(self.ID)
                before = self.owner_checkout()
                self.crash(stage, mission)
                self.assert_review_preserves_everything()
                self.assertEqual(self.owner_checkout(), before)

    def test_failed_application_is_reported_as_review_not_success(self):
        error = bridge.ApplyFailed("injected", restored=False, readiness=bridge.Readiness.REVIEW_REQUIRED)
        before = self.owner_checkout()
        with patch.object(bridge, "apply_changes", side_effect=error):
            with self.assertRaises(MissionCandidateStopped) as caught:
                self.prepare()
        self.assertEqual(caught.exception.state, S.REVIEW_REQUIRED)
        self.assertEqual(self.recover().state, S.REVIEW_REQUIRED)
        self.assertEqual(self.owner_checkout(), before)
        self.assertTrue(self.path.is_dir())


class Handoff(MissionCase):
    def open(self, opener):
        return open_candidate(self.ID, runtime=self.runtime, storage=self.storage, opener=opener)

    def test_ownership_is_durable_before_the_folder_opens(self):
        self.prepare()
        seen = []
        report, problem = self.open(lambda path: seen.append((path, self.registry_state())))
        self.assertEqual(seen, [(self.path, S.OWNER_OWNED)])
        self.assertEqual((report.state, problem), (S.OWNER_OWNED, ""))

    def test_open_failure_keeps_ownership_and_names_the_path(self):
        self.prepare()

        def fail(_path):
            raise OSError("no desktop")
        report, problem = self.open(fail)
        self.assertEqual(report.state, S.OWNER_OWNED)
        self.assertIn(str(self.path), problem)
        self.assertEqual(self.open(lambda path: None)[1], "")

    def test_unfinished_candidate_cannot_be_opened_as_ready(self):
        self.crash("registering")
        opened = []
        with self.assertRaisesRegex(bridge.Rejected, "not ready"):
            self.open(opened.append)
        self.assertEqual((opened, self.registry_state()), ([], S.REGISTERING))


if __name__ == "__main__":
    unittest.main()
