"""File publication and cleanup never leave the folder that was checked."""
from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

import bridge
from candidate_fixtures import CandidateCase, link_directory, tree

WINDOWS = os.name == "nt"


class Containment(CandidateCase):
    def setUp(self):
        super().setUp()
        self.outside = self.root / "outside"
        self.outside.mkdir()

    def swap(self, folder):
        """Replace a folder by a link to the outside, as a racing program would."""
        folder.rename(self.root / "taken")
        link_directory(folder, self.outside)
        return self.root / "taken"

    def save(self, name, data=b"new", *, replace, before=lambda: None):
        published = []
        bridge.save_file(self.repo / name, data, None, root=self.repo, replace=replace,
                         before_publish=before, on_publish=published.append)
        self.assertEqual(len(published), 1)

    def test_a_linked_parent_is_refused_before_any_file_is_created(self):
        (self.outside / "data.bin").write_bytes(b"precious")
        self.swap(self.repo / "folder")
        for name, replace in (("folder/data.bin", True), ("folder/added", False)):
            with self.subTest(name), self.assertRaises((OSError, bridge.Rejected)):
                self.save(name, replace=replace)
        self.assertEqual(tree(self.outside), {"data.bin": b"precious"})

    def test_a_parent_swapped_after_the_check_is_not_followed(self):
        (self.outside / "data.bin").write_bytes(b"precious")
        folder, moved = self.repo / "folder", []

        def race():
            if WINDOWS:  # The held handles do not share delete access.
                with self.assertRaises(PermissionError):
                    folder.rename(self.root / "taken")
            else:
                moved.append(self.swap(folder))
        self.save("folder/data.bin", replace=True, before=race)
        self.assertEqual(tree(self.outside), {"data.bin": b"precious"})
        self.assertEqual(tree(folder if WINDOWS else moved[0]),
                         {"data.bin": b"new", "gone.txt": b"remove me\n"})

    def test_a_failed_publication_leaves_no_staging_file(self):
        before = tree(self.repo / "folder")

        def fail():
            raise bridge.Rejected("changed")
        for name, replace, check, error in (
                ("folder/data.bin", True, fail, bridge.Rejected),
                ("folder/data.bin", False, lambda: None, FileExistsError)):
            with self.subTest(replace=replace), self.assertRaises(error):
                self.save(name, replace=replace, before=check)
            self.assertEqual(tree(self.repo / "folder"), before)

    def archive(self, output, fail):
        with self.assertRaisesRegex(RuntimeError, "injected"):
            with bridge.new_archive(output, zipfile.ZIP_STORED) as archive:
                archive.writestr("partial", b"x")
                fail()
                raise RuntimeError("injected")

    def test_an_incomplete_archive_is_removed(self):
        self.archive(self.outside / "odd~1 name.zip", lambda: None)
        self.assertEqual(tree(self.outside), {})

    @unittest.skipIf(WINDOWS, "Unprivileged symlinks and FIFOs.")
    def test_cleanup_of_an_archive_never_removes_another_file(self):
        output = self.outside / "out.zip"

        def replace_file():
            output.unlink()
            output.write_bytes(b"owner")
        self.archive(output, replace_file)
        self.assertEqual(tree(self.outside), {"out.zip": b"owner"})

        folder = self.root / "exports"
        folder.mkdir()
        self.archive(folder / "out.zip", lambda: self.swap(folder))
        self.assertEqual(tree(self.outside), {"out.zip": b"owner"})
        self.assertEqual(tree(self.root / "taken"), {})

    def test_a_failed_prediction_removes_only_the_own_mission(self):
        folder = self.root / "handoff"
        folder.mkdir()
        bridge.snapshot(self.repo, folder / "snapshot.zip", runtime=self.runtime)
        bridge.unpack(folder / "snapshot.zip", folder / "work")
        (folder / "work/a.txt").write_bytes(b"changed\n")
        write, output = bridge.write_archive, self.outside / "mission.zip"
        for replaced in (False, True):
            def fail(path, *args, replaced=replaced, **options):
                if path.name == "next-base.zip":
                    if replaced:
                        output.rename(self.root / "kept.zip")
                        output.write_bytes(b"owner")
                    raise RuntimeError("injected")
                return write(path, *args, **options)
            with self.subTest(replaced=replaced), patch.object(bridge, "write_archive", fail):
                with self.assertRaisesRegex(RuntimeError, "injected"):
                    bridge.mission(folder / "snapshot.zip", folder / "work", "x", output, runtime=self.runtime)
            self.assertEqual(tree(self.outside), {"mission.zip": b"owner"} if replaced else {})

    def test_retiring_a_recovery_slot_never_deletes_outside_the_git_directory(self):
        git_dir = self.repo / ".git"
        recovery = git_dir / "llm-bridge-recovery"
        recovery.mkdir()
        (recovery / "original.zip").write_bytes(b"backup")
        rename, notices = os.rename, []

        def race(source, target, **options):
            rename(source, target, **options)
            with patch.object(os, "rename", rename):
                (self.outside / Path(target).name).mkdir()
                (self.outside / Path(target).name / "precious").write_bytes(b"keep")
                if WINDOWS:
                    with self.assertRaises(PermissionError):
                        git_dir.rename(self.root / "taken")
                else:
                    self.swap(git_dir)
        with patch.object(os, "rename", race):
            self.assertTrue(bridge.retire_recovery(recovery, notices.append), notices)
        self.assertEqual(list(tree(self.outside).values()), [b"keep"])
        real = git_dir if WINDOWS else self.root / "taken"
        self.assertEqual([p.name for p in real.iterdir() if p.name.startswith("llm-bridge-")], [])


if __name__ == "__main__":
    unittest.main()
