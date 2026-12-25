"""Independent Expected Tree and working-tree verification on real Git."""
from __future__ import annotations

import os
import unittest

import verification
from candidate_fixtures import CandidateCase, Crash, git, link_directory, tree
from journal_store import JournalStore
from verification import (
    ExpectedFile, VerificationFailed, compute_expected_tree, manifest_sha256, recover_expected_tree,
    verify_worktree, workspace_unchanged,
)


class TreeCase(CandidateCase):
    def setUp(self):
        super().setUp()
        self.number = 0
        self.open_journal()

    def open_journal(self):
        with self.storage.directory("journals") as parent:
            self.number += 1
            self.journal = JournalStore.create(parent, "TEST", f"t{self.number}", "OPENED", {},
                                               durability=self.storage.durability)
        self.addCleanup(self.journal.close)

    def compute(self, expected, changed, **options):
        return compute_expected_tree(
            self.runtime, self.journal, self.storage, candidate_id=f"c{self.number}",
            candidate_root=self.repo, git_dir=self.repo / ".git",
            baseline_tree=git(self.repo, "rev-parse", "HEAD^{tree}").strip(),
            object_format=git(self.repo, "rev-parse", "--show-object-format").strip(),
            expected=expected, changed=changed, **options)

    def oracle(self, files):
        """The tree plain Git records for these files in an unrelated repository."""
        folder = self.root / f"oracle-{self.number}-{len(os.listdir(self.root))}"
        git(self.root, "init", "-q", "--object-format="
            + git(self.repo, "rev-parse", "--show-object-format").strip(), str(folder))
        for path, item in files.items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_bytes(item.data)
        git(folder, "add", "-A")
        for path, item in files.items():
            if item.mode == "100755":
                git(folder, "update-index", "--chmod=+x", path)
        return git(folder, "write-tree").strip()

    def files(self, source=None):
        return {p: ExpectedFile(d) for p, d in (source or self.OUTPUT).items()}


CHANGED = {"a.txt", "folder/gone.txt", "new/added.txt"}


class ExpectedTree(TreeCase):
    def test_tree_matches_plain_git_without_writing_to_the_candidate(self):
        before = tree(self.repo)
        result = self.compute(self.files(), CHANGED)
        self.assertEqual(result.tree_oid, self.oracle(self.files()))
        self.assertEqual(tree(self.repo), before)
        self.assertEqual(recover_expected_tree(self.journal), result.tree_oid)
        self.assertTrue(workspace_unchanged(self.journal, result.verification_id))

    def test_candidate_index_and_working_tree_do_not_influence_the_result(self):
        expected = self.oracle(self.files())
        (self.repo / "a.txt").write_bytes(b"wrong\n")
        git(self.repo, "add", "-A")
        (self.repo / "keep.txt").unlink()
        self.assertEqual(self.compute(self.files(), CHANGED).tree_oid, expected)

    def test_sha256_modes_unicode_and_empty_output(self):
        base = {"tool.sh": b"#!/bin/sh\n", "\u067e\u0631\u0648\u0646\u062f\u0647 \u06cc\u06a9.txt": b"one\n"}
        self.reinitialize(object_format="sha256", base=base)
        git(self.repo, "update-index", "--chmod=+x", "tool.sh")
        git(self.repo, "commit", "-q", "-m", "mode")
        output = {"tool.sh": ExpectedFile(b"#!/bin/sh\nexit\n", "100755"),
                  "b/\u00e9 x.txt": ExpectedFile(b"")}
        changed = set(base) | set(output)
        result = self.compute(output, changed)
        self.assertEqual((result.tree_oid, len(result.tree_oid)), (self.oracle(output), 64))

    def test_crlf_normalization_is_accepted_and_recorded(self):
        files = self.files({**self.OUTPUT, "a.txt": b"alpha changed\r\n"})
        result = self.compute(files, CHANGED)
        self.assertEqual(result.normalized, ("a.txt",))
        self.assertEqual(result.tree_oid, self.oracle(files))

    def test_any_other_content_transformation_fails_closed(self):
        self.reinitialize(base={**self.BASE, ".gitattributes": b"*.txt ident\n*.u16 text working-tree-encoding=UTF-16LE\n"})
        base = {**self.BASE, ".gitattributes": (self.repo / ".gitattributes").read_bytes()}
        for name, data in (("new.txt", b"$Id: secret $\n"), ("new.u16", "x\n".encode("utf-16-le"))):
            with self.subTest(name):
                self.open_journal()
                with self.assertRaisesRegex(VerificationFailed, "transform"):
                    self.compute(self.files({**base, name: data}), {name})
                self.assertIsNone(recover_expected_tree(self.journal))

    def test_the_changed_set_must_be_exact(self):
        files = self.files()
        for changed, pattern in ((CHANGED - {"a.txt"}, "undeclared paths: .'a.txt'"),
                                 (CHANGED - {"new/added.txt"}, "undeclared paths: .'new/added.txt'"),
                                 (CHANGED - {"folder/gone.txt"}, "undeclared paths: .'folder/gone.txt'"),
                                 (set(), "'a.txt', 'folder/gone.txt', 'new/added.txt'"),
                                 (CHANGED | {"absent.txt"}, "not in the baseline"),
                                 (CHANGED | {"keep.txt"}, "no change")):
            with self.subTest(changed=sorted(changed)):
                self.open_journal()
                with self.assertRaisesRegex(VerificationFailed, pattern):
                    self.compute(files, changed)
                self.assertIsNone(recover_expected_tree(self.journal))

    def test_an_undeclared_mode_is_a_change_but_checkout_line_endings_are_not(self):
        files = self.files()
        keep = files["keep.txt"]
        with self.assertRaisesRegex(VerificationFailed, "undeclared paths: .'keep.txt'"):
            self.compute(files | {"keep.txt": ExpectedFile(keep.data, "100755")}, CHANGED)
        self.open_journal()
        converted = files | {"keep.txt": ExpectedFile(keep.data.replace(b"\n", b"\r\n"))}
        self.assertNotEqual(converted["keep.txt"].data, keep.data)
        self.assertEqual(self.compute(converted, CHANGED).tree_oid, self.oracle(files))

    def test_interrupted_workspace_is_kept_but_never_reused(self):
        for stage in ("intent", "workspace", "read-tree", "blobs", "write-tree"):
            with self.subTest(stage):
                self.open_journal()
                with self.assertRaises(Crash):
                    self.compute(self.files(), CHANGED, checkpoint=self.crash_at(stage))
                self.assertIsNone(recover_expected_tree(self.journal))
                folder = self.root / f"state/verification/c{self.number}"
                kept = tree(folder) if folder.exists() else {}
                result = self.compute(self.files(), CHANGED)
                self.assertEqual(result.tree_oid, self.oracle(self.files()))
                after = tree(folder)
                self.assertEqual({p: after[p] for p in kept}, kept)

    def test_foreign_content_in_the_workspace_is_detected(self):
        folder = self.root / "state/verification"

        def plant(name, data):
            def checkpoint(stage):
                if stage == "write-tree":
                    path = next((folder / f"c{self.number}").iterdir()) / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
            return checkpoint

        for name in ("objects/info/alternates", "objects/pack/pack-1.pack", "foreign.txt", "index.lock"):
            with self.subTest(name):
                self.open_journal()
                with self.assertRaises(VerificationFailed):
                    self.compute(self.files(), CHANGED, checkpoint=plant(name, b"x"))
                self.assertIsNone(recover_expected_tree(self.journal))


class WorkingTree(TreeCase):
    def setUp(self):
        super().setUp()
        self.expected = self.files(self.BASE)

    def test_exact_tree_passes_and_each_difference_fails(self):
        verify_worktree(self.repo, self.expected)
        cases = {
            "bytes differ": (lambda: (self.repo / "a.txt").write_bytes(b"Alpha\n")),
            "extra": (lambda: (self.repo / "folder/extra").write_bytes(b"")),
            "missing|Missing": (self.repo / "a.txt").unlink,
            "empty directory": (lambda: (self.repo / "folder/empty").mkdir()),
        }
        for pattern, change in cases.items():
            with self.subTest(pattern):
                self.reinitialize()
                change()
                with self.assertRaisesRegex(VerificationFailed, pattern):
                    verify_worktree(self.repo, self.expected)

    def test_linked_directory_with_the_same_content_fails(self):
        """A symlink, or a real NTFS junction on Windows."""
        (self.repo / "folder").rename(self.root / "real")
        link_directory(self.repo / "folder", self.root / "real")
        with self.assertRaises(VerificationFailed):
            verify_worktree(self.repo, self.expected)

    @unittest.skipUnless(os.name == "posix", "POSIX modes and unprivileged symlinks.")
    def test_modes_links_and_special_files_fail(self):
        outside = self.root / "outside"
        outside.write_bytes(self.BASE["a.txt"])

        def link():
            (self.repo / "a.txt").unlink()
            (self.repo / "a.txt").symlink_to(outside)

        def linked_directory():
            (self.repo / "folder").rename(self.root / "real")
            (self.repo / "folder").symlink_to(self.root / "real")

        def fifo():
            (self.repo / "a.txt").unlink()
            os.mkfifo(self.repo / "a.txt")

        for change in (lambda: (self.repo / "a.txt").chmod(0o755), link, fifo, linked_directory):
            with self.subTest(change=change):
                self.reinitialize()
                change()
                with self.assertRaises(VerificationFailed):
                    verify_worktree(self.repo, self.expected)

    def test_manifest_binds_paths_modes_and_bytes(self):
        base = manifest_sha256(self.expected)
        self.assertEqual(manifest_sha256(dict(reversed(self.expected.items()))), base)
        for change in ({"a.txt": ExpectedFile(b"alphb\n")}, {"b.txt": ExpectedFile(b"")},
                       {"a.txt": ExpectedFile(b"alpha\n", "100755")}):
            self.assertNotEqual(manifest_sha256({**self.expected, **change}), base)

    def test_object_id_agrees_with_git(self):
        for data in (b"", b"alpha\n", bytes(range(256))):
            self.assertEqual(verification.object_id("blob", data, "sha1"),
                             git(self.repo, "hash-object", "--stdin", "--no-filters", input=data).strip())


if __name__ == "__main__":
    unittest.main()
