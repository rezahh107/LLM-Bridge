"""Git metadata inventory policy against entries that real Git produces."""
from __future__ import annotations

import os
import secrets
import subprocess
import sys
import time
import unittest

import git_metadata
from candidate_fixtures import _ENV, CandidateCase, GIT, git, link_directory
from filesystem import SafeDirectory
from git_metadata import (
    CLONE, CREATE_BRANCH, EntryStatus as E, INSTALL_MARKER, MetadataDrift, MetadataExpectation,
    OwnerClass, POPULATE_INDEX, READ_ONLY, WRITE_CONFIG, classify, compare_inventories,
    effective_references, inventory_digest, last_operation_completion, require_reconciled,
    take_inventory, validate_config, validate_stable,
)
from git_runtime import GitRuntimeError
from journal_store import JournalStore


class MetadataCase(CandidateCase):
    def inventory(self):
        with SafeDirectory.open(self.repo / ".git") as git_dir:
            return take_inventory(git_dir)

    def references(self):
        with SafeDirectory.open(self.repo / ".git") as git_dir:
            return effective_references(git_dir, take_inventory(git_dir))


class Policy(unittest.TestCase):
    def test_categories_never_accept_unknown_names(self):
        cases = {
            "HEAD": OwnerClass.GIT_STABLE, "index": OwnerClass.GIT_STABLE,
            "objects/pack/pack-1.pack": OwnerClass.GIT_STABLE, "index.lock": OwnerClass.GIT_TEMPORARY,
            "objects/pack/tmp_pack_X": OwnerClass.GIT_TEMPORARY, "FETCH_HEAD": OwnerClass.UNKNOWN,
            "ORIG_HEAD": OwnerClass.UNKNOWN, "rebase-merge/head": OwnerClass.UNKNOWN,
            "worktrees/x/HEAD": OwnerClass.UNKNOWN, "git-new-feature": OwnerClass.UNKNOWN,
            "bridge-meta/x": OwnerClass.BRIDGE,
        }
        for path, owner in cases.items():
            self.assertEqual(classify(path)[1], owner, path)

    def test_operation_scopes_do_not_overlap_beyond_their_purpose(self):
        self.assertFalse(any(READ_ONLY.permits(p) for p in ("index", "HEAD", "config")))
        self.assertTrue(POPULATE_INDEX.permits("index"))
        self.assertFalse(POPULATE_INDEX.permits("config") or POPULATE_INDEX.permits("index.other"))
        self.assertFalse(CREATE_BRANCH.permits("config") or CREATE_BRANCH.permits("objects/x"))
        self.assertFalse(WRITE_CONFIG.permits("config.worktree"))
        self.assertFalse(INSTALL_MARKER.permits("bridge-meta/patch-candidate/handoff-markerXv1.json"))
        self.assertFalse(CLONE.permits("FETCH_HEAD") or CLONE.permits_transient("other.lock"))


class Inventory(MetadataCase):
    def test_every_entry_is_recorded_with_identity_and_content(self):
        entries = self.inventory()
        actual = {os.path.relpath(os.path.join(f, n), self.repo / ".git").replace(os.sep, "/")
                  for f, ds, ns in os.walk(self.repo / ".git") for n in ds + ns}
        self.assertEqual(set(entries), actual)
        self.assertEqual(inventory_digest(entries), inventory_digest(self.inventory()))
        index = entries["index"]
        self.assertTrue(index.file_identity and index.content_digest and index.volume_identity)

    def test_same_bytes_in_a_new_file_are_not_the_same_entry(self):
        before = self.inventory()
        path = self.repo / ".git/HEAD"
        data = path.read_bytes()
        path.rename(self.root / "HEAD")
        path.write_bytes(data)
        with self.assertRaisesRegex(MetadataDrift, "HEAD"):
            require_reconciled(before, self.inventory(), READ_ONLY)

    @unittest.skipUnless(os.name == "posix", "Unprivileged symlinks and FIFOs.")
    def test_redirected_and_special_entries_are_refused(self):
        for create in (lambda p: p.symlink_to(self.root), os.mkfifo):
            path = self.repo / ".git/hidden"
            create(path)
            with self.assertRaisesRegex(MetadataDrift, "hidden"):
                self.inventory()
            path.unlink()

    def test_linked_directory_is_refused(self):
        """A symlink, or a real NTFS junction on Windows."""
        link_directory(self.repo / ".git/hidden", self.root)
        with self.assertRaisesRegex(MetadataDrift, "hidden"):
            self.inventory()

    def test_permitted_effect_is_completed_and_any_other_is_unexpected(self):
        before = self.inventory()
        (self.repo / "a.txt").write_bytes(b"next\n")
        git(self.repo, "add", "a.txt")
        statuses = compare_inventories(before, self.inventory(), POPULATE_INDEX)
        self.assertEqual(statuses["index"], E.OPERATION_COMPLETED)
        self.assertEqual(statuses["HEAD"], E.STABLE_EXPECTED)
        self.assertIn(E.UNEXPECTED, statuses.values())  # The new blob is outside the scope.
        with self.assertRaisesRegex(MetadataDrift, "objects/"):
            require_reconciled(before, self.inventory(), POPULATE_INDEX)

    def test_real_git_lock_is_in_flight_only_while_its_process_runs(self):
        before = self.inventory()
        # "update-index --stdin" holds index.lock until its input ends.
        child = subprocess.Popen([GIT, "-C", str(self.repo), "update-index", "--stdin"],
                                 stdin=subprocess.PIPE, env=_ENV)
        try:
            lock = self.repo / ".git/index.lock"
            deadline = time.monotonic() + 20
            while not lock.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(lock.exists())
            during = self.inventory()
            active = compare_inventories(before, during, POPULATE_INDEX, active=True)
            self.assertEqual(active["index.lock"], E.OPERATION_IN_FLIGHT)
            foreign = compare_inventories(before, during, WRITE_CONFIG, active=True)
            self.assertEqual(foreign["index.lock"], E.UNEXPECTED)
        finally:
            if os.name == "nt":  # git.exe can be a wrapper; end the real Git below it too.
                subprocess.run(["taskkill.exe", "/F", "/T", "/PID", str(child.pid)], check=False,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            child.kill()
            child.wait()
            child.stdin.close()
        self.assertTrue(lock.exists(), "A killed Git must leave its lock.")
        after = compare_inventories(before, self.inventory(), POPULATE_INDEX)
        self.assertEqual(after["index.lock"], E.INTERRUPTED_ARTIFACT)
        with self.assertRaises(MetadataDrift):
            require_reconciled(before, self.inventory(), POPULATE_INDEX)
        self.assertTrue(lock.exists())

    def test_leftover_object_temporaries_are_not_completed_work(self):
        before = self.inventory()
        for name in ("objects/pack/tmp_pack_a1", "objects/tmp_obj_a1", "config.lock"):
            path = self.repo / ".git" / name
            path.write_bytes(b"part")
            self.assertEqual(compare_inventories(before, self.inventory(), CLONE)[name],
                             E.INTERRUPTED_ARTIFACT)
            path.unlink()


class References(MetadataCase):
    def test_loose_references_override_packed_ones_like_git(self):
        git(self.repo, "branch", "old")
        git(self.repo, "tag", "-a", "v1", "-m", "tag")
        git(self.repo, "pack-refs", "--all")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "next")
        expected = dict(line.split(" ") for line in git(
            self.repo, "for-each-ref", "--format=%(refname) %(objectname)").splitlines())
        self.assertEqual(self.references(), expected)
        self.assertNotEqual(expected["refs/heads/main"], expected["refs/heads/old"])

    def test_symbolic_and_damaged_references_are_drift(self):
        for value in (b"ref: refs/heads/main\n", b"not an id\n", b""):
            (self.repo / ".git/refs/heads/odd").write_bytes(value)
            with self.assertRaises(MetadataDrift):
                self.references()

    def test_packed_representation_change_is_physical_but_not_logical(self):
        before, references = self.inventory(), self.references()
        git(self.repo, "pack-refs", "--all")
        self.assertEqual(self.references(), references)
        with self.assertRaises(MetadataDrift):  # Still not explained by a read-only step.
            require_reconciled(before, self.inventory(), READ_ONLY)


class Stable(MetadataCase):
    def setUp(self):
        super().setUp()
        self._clean()

    def validate(self):
        with SafeDirectory.open(self.repo / ".git") as git_dir:
            return validate_stable(git_dir, take_inventory(git_dir), self.expectation)

    def test_exact_metadata_is_valid(self):
        self.assertTrue(all(e.semantic_validation_result == "VALID" for e in self.validate().values()))

    def test_reflog_head_and_reference_changes_are_drift(self):
        def checks():
            yield lambda: git(self.repo, "commit", "-q", "--amend", "--allow-empty", "-m", "other")
            yield lambda: git(self.repo, "reflog", "expire", "--expire=now", "--all")
            yield lambda: git(self.repo, "symbolic-ref", "HEAD", "refs/heads/other")
            yield lambda: (self.repo / ".git/objects/pack/pack-1.pack").write_bytes(b"x")
        for number, change in enumerate(checks()):
            with self.subTest(number):
                self.reinitialize()
                self._clean()
                self.validate()
                change()
                with self.assertRaises(MetadataDrift):
                    self.validate()

    def _clean(self):
        import shutil
        for name in ("hooks", "info", "branches"):
            shutil.rmtree(self.repo / ".git" / name, ignore_errors=True)
        for name in ("description", "COMMIT_EDITMSG"):
            (self.repo / ".git" / name).unlink(missing_ok=True)
        log = (("0" * 40, self.head),)
        self.expectation = MetadataExpectation(
            "refs/heads/main", {"refs/heads/main": self.head},
            {"HEAD": log, "refs/heads/main": log}, True)

    def test_configuration_allows_only_known_keys_and_the_recorded_origin(self):
        remote = {"fetch_url": self.ORIGIN}
        validate_config(self.runtime, self.repo, remote)
        with self.assertRaises(MetadataDrift):
            validate_config(self.runtime, self.repo, {})
        for key, value in (("core.hooksPath", "x"), ("alias.st", "status"), ("remote.other.url", "x"),
                           ("core.fsmonitor", "true"), ("remote.origin.pushurl", "https://example.invalid/x"),
                           ("filter.x.smudge", "cat")):
            with self.subTest(key):
                git(self.repo, "config", key, value)
                with self.assertRaises((MetadataDrift, GitRuntimeError)):
                    validate_config(self.runtime, self.repo, remote)
                git(self.repo, "config", "--unset", key)
        validate_config(self.runtime, self.repo, remote)


class Recorded(MetadataCase):
    def test_completion_is_decided_from_durable_records(self):
        with self.storage.directory("journals") as parent, JournalStore.create(
                parent, "TEST", "t", "OPENED", {}, durability=self.storage.durability) as journal:
            self.assertEqual(last_operation_completion(journal), "ENDED")
            pin = "refs/bridge/pins/abc"
            git_metadata.run_recorded(
                journal, self.runtime, "SOURCE_PIN_CREATE",
                ("update-ref", "--no-deref", pin, self.head, "0" * 40), cwd=self.repo, profile="source-pin")
            kinds = [r.kind for r in journal.records()]
            self.assertEqual((kinds[1], kinds[-1]), ("GIT_OPERATION_INTENT", "GIT_OPERATION_COMPLETED"))
            self.assertIn("GIT_PROCESS", kinds)
            self.assertEqual(last_operation_completion(journal), "ENDED")

    @unittest.skipUnless(sys.platform == "linux", "The Linux recovery token; Job Objects cover Windows.")
    def test_an_operation_with_a_live_contained_process_is_active(self):
        from linux_runtime import CONTAINMENT_VARIABLE, boot_identity
        with self.storage.directory("journals") as parent, JournalStore.create(
                parent, "TEST", "t", "OPENED", {}, durability=self.storage.durability) as journal:
            token = secrets.token_hex(16)
            journal.append("GIT_OPERATION_INTENT", {"operation": "X"})
            journal.append("GIT_PROCESS", {"operation": "X", "record": "PROCESS_CREATE_INTENT", "fields": {
                "containment": token, "boot": boot_identity(), "supervisor": "test"}})
            child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE,
                                     env={**os.environ, CONTAINMENT_VARIABLE: token})
            try:
                deadline = time.monotonic() + 10
                while last_operation_completion(journal) != "ACTIVE" and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(last_operation_completion(journal), "ACTIVE")
            finally:
                child.communicate(b"\n")
            self.assertEqual(last_operation_completion(journal), "ENDED")


if __name__ == "__main__":
    unittest.main()
