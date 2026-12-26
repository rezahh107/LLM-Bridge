"""Source qualification, pin, bundle and recovery on real Git."""
from __future__ import annotations

import os
from pathlib import Path
import unittest

import bridge
import source_snapshot
from candidate_fixtures import CandidateCase, Crash, git, tree
from source_snapshot import (
    PIN_PREFIX, SnapshotReviewRequired, SnapshotStatus, create_snapshot, pin_target, qualify_source,
    recover_snapshot, revalidate_bundle,
)


class SnapshotCase(CandidateCase):
    ID = "snapshot-1"

    def pins(self):
        return git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/bridge").strip()

    def create(self, **options):
        return create_snapshot(self.repo, self.storage, self.runtime, snapshot_id=self.ID, **options)

    def recover(self):
        return recover_snapshot(self.storage, self.ID, self.runtime)

    @property
    def bundles(self):
        return self.root / "state/bundles" / self.ID


class Creation(SnapshotCase):
    def test_bundle_alone_rebuilds_the_exact_history(self):
        (self.repo / "a.txt").write_bytes(b"second\n")
        git(self.repo, "commit", "-q", "-am", "second")
        head = git(self.repo, "rev-parse", "HEAD").strip()
        owner = self.owner_state()
        snapshot = self.create()
        self.assertEqual((snapshot.source_commit, snapshot.source_ref), (head, "main"))
        self.assertEqual(snapshot.source_tree, git(self.repo, "rev-parse", "HEAD^{tree}").strip())
        self.assertEqual(self.owner_state(), owner)
        self.assertEqual(self.pins(), "")
        self.assertEqual(os.listdir(self.bundles), ["source.bundle"])
        clone = self.root / "independent"
        git(self.root, "init", "-q", str(clone))
        git(clone, "fetch", "-q", snapshot.bundle_path, "+refs/*:refs/*")
        self.assertEqual(git(clone, "rev-list", head).split(), git(self.repo, "rev-list", "HEAD").split())
        git(clone, "fsck", "--full", "--strict")

    def test_sha256_and_linked_worktree_sources(self):
        self.reinitialize(object_format="sha256")
        self.assertEqual(self.create().object_format, "sha256")
        linked = self.root / "linked"
        git(self.repo, "worktree", "add", "-q", "-b", "topic", str(linked))
        facts = qualify_source(linked, self.runtime)
        self.assertEqual(facts.git_common_dir, (self.repo / ".git").resolve())
        self.assertEqual(facts.identity["branch"], "topic")
        self.assertEqual(create_snapshot(linked, self.storage, self.runtime).source_commit, self.head)

    def test_branch_name_is_provenance_and_movement_during_capture_stops(self):
        def move(stage):
            if stage == "pinned":
                git(self.repo, "commit", "-q", "--allow-empty", "-m", "moved")
        with self.assertRaisesRegex(bridge.Rejected, "changed during capture"):
            self.create(checkpoint=move)
        self.assertEqual(self.pins(), "")
        self.assertEqual(self.recover(), (SnapshotStatus.NOT_PERSISTED, None))

    def test_foreign_reference_with_the_pin_name_is_never_overwritten(self):
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "other")
        other = git(self.repo, "rev-parse", "HEAD").strip()
        git(self.repo, "reset", "-q", "--hard", "HEAD^")
        git(self.repo, "update-ref", PIN_PREFIX + self.ID, other)
        with self.assertRaises(Exception):
            self.create()
        self.assertEqual(self.pins(), f"{PIN_PREFIX}{self.ID} {other}")


class Qualification(SnapshotCase):
    def assert_rejected(self, pattern):
        owner = self.owner_state()
        with self.assertRaisesRegex(bridge.Rejected, pattern):
            self.create()
        self.assertEqual(self.owner_state(), owner)
        self.assertEqual(self.pins(), "")
        self.assertFalse((self.root / "state/bundles").exists())

    def test_every_dirty_state_is_rejected_without_hiding_or_discarding_it(self):
        def conflict():
            git(self.repo, "switch", "-q", "-c", "side")
            (self.repo / "a.txt").write_bytes(b"side\n")
            git(self.repo, "commit", "-q", "-am", "side")
            git(self.repo, "switch", "-q", "main")
            (self.repo / "a.txt").write_bytes(b"main\n")
            git(self.repo, "commit", "-q", "-am", "main")
            git(self.repo, "merge", "side", check=False)

        def staged():
            (self.repo / "a.txt").write_bytes(b"staged\n")
            git(self.repo, "add", "a.txt")

        cases = {
            "unstaged": lambda: (self.repo / "a.txt").write_bytes(b"changed\n"),
            "staged": staged, "deleted": (self.repo / "a.txt").unlink,
            "staged-delete": lambda: git(self.repo, "rm", "-q", "a.txt"),
            "untracked": lambda: (self.repo / "new.txt").write_bytes(b"new\n"),
            "unmerged": conflict,
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.reinitialize()
                change()
                self.assert_rejected("")

    def test_assume_unchanged_cannot_hide_a_modification(self):
        git(self.repo, "update-index", "--assume-unchanged", "a.txt")
        (self.repo / "a.txt").write_bytes(b"hidden\n")
        self.assert_rejected("")

    def test_ignored_owner_file_is_named_and_stops_but_generated_caches_do_not(self):
        (self.repo / ".git/info/exclude").write_text("*.local\n__pycache__/\n")
        cache = self.repo / "__pycache__"
        cache.mkdir()
        (cache / "m.cpython-312.pyc").write_bytes(b"cache")
        facts = qualify_source(self.repo, self.runtime)
        self.assertEqual(facts.ignored_caches, ("__pycache__/",))
        (self.repo / "settings.local").write_bytes(b"private")
        self.assert_rejected("settings.local")
        self.assertEqual((self.repo / "settings.local").read_bytes(), b"private")
        self.assertEqual(qualify_source(self.repo, self.runtime, reject_ignored=False).ignored_files,
                         ("settings.local",))

    def test_incomplete_or_redirected_object_stores_are_rejected(self):
        def shallow():
            git(self.repo, "commit", "-q", "--allow-empty", "-m", "2")
            clone = self.root / "shallow"
            git(self.root, "clone", "-q", "--depth=1", self.repo.as_uri(), str(clone))
            return clone

        def alternate():
            clone = self.root / "alternate"
            git(self.root, "clone", "-q", "--shared", str(self.repo), str(clone))
            return clone

        def replaced():
            git(self.repo, "replace", self.head, git(self.repo, "rev-parse", "HEAD").strip())
            return self.repo

        def partial():
            clone = self.root / "partial"
            git(self.root, "clone", "-q", str(self.repo), str(clone))
            git(clone, "config", "remote.origin.promisor", "true")
            return clone

        for name, build, pattern in (("shallow", shallow, "shallow"), ("alternate", alternate, "alternate"),
                                     ("replace", replaced, "replacement"), ("partial", partial, "partial")):
            with self.subTest(name):
                with self.assertRaisesRegex(bridge.Rejected, pattern):
                    qualify_source(build(), self.runtime)


class Recovery(SnapshotCase):
    def crash(self, stage):
        with self.assertRaises(Crash):
            self.create(checkpoint=self.crash_at(stage))

    def test_each_interruption_is_reconciled_without_touching_the_owner(self):
        expected = {"qualified": SnapshotStatus.NOT_PERSISTED, "pinned": SnapshotStatus.NOT_PERSISTED,
                    "bundled": SnapshotStatus.NOT_PERSISTED, "renamed": SnapshotStatus.NOT_PERSISTED,
                    "persisted": SnapshotStatus.BUNDLE_READY}
        for number, (stage, status) in enumerate(expected.items()):
            with self.subTest(stage):
                self.ID = f"stage-{number}"
                owner = self.owner_state()
                self.crash(stage)
                files = tree(self.bundles) if self.bundles.exists() else {}
                self.assertEqual(self.recover()[0], status)
                self.assertEqual(self.recover()[0], status)
                self.assertEqual(self.pins(), "")
                self.assertEqual(self.owner_state(), owner)
                self.assertEqual(tree(self.bundles) if self.bundles.exists() else {}, files)

    def test_changed_pin_is_reported_and_preserved(self):
        self.crash("pinned")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "x")
        moved = git(self.repo, "rev-parse", "HEAD").strip()
        git(self.repo, "update-ref", PIN_PREFIX + self.ID, moved)
        self.assertEqual(self.recover()[0], SnapshotStatus.REVIEW_REQUIRED)
        self.assertEqual(self.pins(), f"{PIN_PREFIX}{self.ID} {moved}")

    def test_missing_pin_does_not_invalidate_a_complete_bundle(self):
        self.crash("persisted")
        git(self.repo, "update-ref", "-d", PIN_PREFIX + self.ID)
        status, snapshot = self.recover()
        self.assertEqual(status, SnapshotStatus.BUNDLE_READY)
        revalidate_bundle(snapshot)

    def test_unavailable_source_never_loses_the_bundle(self):
        self.crash("persisted")
        self.repo.rename(self.root / "moved")
        self.assertEqual(self.recover()[0], SnapshotStatus.BUNDLE_READY)
        self.repo = self.root / "moved"
        self.assertIn(self.head, self.pins())

    def test_changed_or_replaced_bundle_is_not_trusted(self):
        snapshot = self.create()
        path = Path(snapshot.bundle_path)
        data = path.read_bytes()
        path.rename(self.root / "kept")
        path.write_bytes(data)
        with self.assertRaises(SnapshotReviewRequired):
            revalidate_bundle(snapshot)
        self.assertEqual(self.recover(), (SnapshotStatus.REVIEW_REQUIRED, None))
        path.unlink()
        self.assertEqual(self.recover(), (SnapshotStatus.REVIEW_REQUIRED, None))

    def test_pin_reader_ignores_similar_names(self):
        git(self.repo, "update-ref", PIN_PREFIX + self.ID + "/nested", self.head)
        facts = qualify_source(self.repo, self.runtime)
        with source_snapshot.hold_repository(facts.git_common_dir, facts.git_common_dir_identity) as source:
            self.assertIsNone(pin_target(source, self.ID, self.runtime))

    def test_failed_bundle_check_never_persists(self):
        original = source_snapshot.verify_bundle
        self.addCleanup(setattr, source_snapshot, "verify_bundle", original)

        def reject(*_args, **_options):
            raise bridge.Rejected("injected")
        source_snapshot.verify_bundle = reject
        with self.assertRaisesRegex(bridge.Rejected, "injected"):
            self.create()
        self.assertEqual(self.pins(), "")
        self.assertEqual(self.recover(), (SnapshotStatus.NOT_PERSISTED, None))


if __name__ == "__main__":
    unittest.main()
