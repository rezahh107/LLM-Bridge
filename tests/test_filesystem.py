from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from filesystem import (
    FileIdentity,
    FilesystemCapabilityError,
    FilesystemConflict,
    FilesystemIdentityError,
    FilesystemIntegrityError,
    SafeDirectory,
    SafeFile,
    atomic_write_no_replace,
    same_filesystem_mount,
)


class FilesystemTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name).resolve()
        self.root = SafeDirectory.open(self.path)

    def tearDown(self):
        self.root.close()

    def test_windows_legacy_identity_migrates_to_ntfs_file_reference(self):
        mft_index = 0x123456789ABC
        sequence = 0xBEEF
        original_reference = (sequence << 48) | mft_index
        legacy = {
            "platform": "windows",
            "volume_id": "0000000000000001",
            "file_id": original_reference.to_bytes(16, "little").hex(),
            "generation": "01b4d6e8f0123456",
            "kind": "file",
            "size": 9,
            "change_time_ns": 0,
        }

        original = FileIdentity.from_dict(legacy)
        same_file_different_legacy_timestamp = FileIdentity.from_dict({
            **legacy, "generation": "01b4d6e8f0654321",
        })
        self.assertTrue(original.same_object(same_file_different_legacy_timestamp))
        self.assertEqual(original.file_id, f"{mft_index:012x}")
        self.assertEqual(original.generation, f"{original_reference:016x}")

        reused_mft_reference = ((sequence + 1) << 48) | mft_index
        reused_mft_entry = FileIdentity.from_dict({
            **legacy,
            "file_id": reused_mft_reference.to_bytes(16, "little").hex(),
        })
        self.assertFalse(original.same_object(reused_mft_entry))
        self.assertNotEqual(original.generation, reused_mft_entry.generation)

        different_mft_reference = (sequence << 48) | (mft_index + 1)
        different_mft_entry = FileIdentity.from_dict({
            **legacy,
            "file_id": different_mft_reference.to_bytes(16, "little").hex(),
        })
        self.assertFalse(original.same_object(different_mft_entry))
        self.assertNotEqual(original.generation, different_mft_entry.generation)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux mkdirat/openat race only.")
    def test_create_directory_exclusive_detects_name_swap_after_first_handle_pin(self):
        moved = self.path / "created-directory-original"
        replacement = self.path / "created-directory"

        def replace_after_pin(stage):
            self.assertEqual(stage, "after_directory_pin")
            os.rename(self.path / "created-directory", moved)
            replacement.mkdir(mode=0o700)
            (replacement / "owner-data.txt").write_bytes(b"replacement-must-be-preserved")

        with self.assertRaisesRegex(FilesystemIdentityError, "no longer identifies"):
            self.root.create_directory_exclusive("created-directory", fault_hook=replace_after_pin)

        self.assertTrue(moved.is_dir())
        self.assertTrue(replacement.is_dir())
        self.assertEqual(
            (replacement / "owner-data.txt").read_bytes(),
            b"replacement-must-be-preserved",
        )
        with SafeDirectory.open(moved) as original:
            self.assertEqual(original.identity.kind, "directory")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux parent write policy only.")
    def test_create_directory_exclusive_fails_closed_for_group_writable_parent(self):
        from unittest.mock import patch

        shared = self.path / "shared-writable-parent"
        shared.mkdir(mode=0o700)
        shared.chmod(0o770)
        with SafeDirectory.open(shared) as parent:
            with patch("filesystem._linux_group_is_private_to_user", return_value=False):
                with self.assertRaisesRegex(FilesystemCapabilityError, "group-write is allowed only"):
                    parent.create_directory_exclusive("must-not-exist")
        self.assertFalse((shared / "must-not-exist").exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux UPG directory policy only.")
    def test_create_directory_exclusive_accepts_verified_private_upg_parent(self):
        import filesystem

        self.path.chmod(0o775)
        with SafeDirectory.open(self.path) as parent:
            gid = os.fstat(parent._handle).st_gid
            if not filesystem._linux_group_is_private_to_user(gid, parent._handle):
                self.skipTest(
                    "The hosted account/group or parent ACL does not qualify for single-user UPG."
                )
            with parent.create_directory_exclusive("private-upg-child") as child:
                self.assertEqual(child.identity.kind, "directory")
        self.assertTrue((self.path / "private-upg-child").is_dir())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux UPG directory policy only.")
    def test_create_directory_exclusive_rejects_other_write_even_with_private_group(self):
        from unittest.mock import patch

        parent_path = self.path / "other-writable-parent"
        parent_path.mkdir(mode=0o700)
        parent_path.chmod(0o777)
        with SafeDirectory.open(parent_path) as parent:
            with patch("filesystem._linux_group_is_private_to_user", return_value=True):
                with self.assertRaisesRegex(FilesystemCapabilityError, "without other-write permission"):
                    parent.create_directory_exclusive("must-not-exist")
        self.assertFalse((parent_path / "must-not-exist").exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux UPG ACL qualification only.")
    def test_create_directory_exclusive_rejects_extended_acl_on_upg_parent(self):
        from unittest.mock import patch

        parent_path = self.path / "upg-with-extended-acl"
        parent_path.mkdir(mode=0o700)
        parent_path.chmod(0o775)
        with SafeDirectory.open(parent_path) as parent, patch(
            "filesystem.os.getxattr", return_value=b"extended-acl"
        ):
            with self.assertRaisesRegex(FilesystemCapabilityError, "group-write is allowed only"):
                parent.create_directory_exclusive("must-not-exist")
        self.assertFalse((parent_path / "must-not-exist").exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux mount traversal qualification only.")
    def test_absolute_open_can_resolve_a_mountpoint_but_child_open_cannot_cross_it(self):
        target = Path("/dev/shm")
        if not target.is_dir():
            self.skipTest("/dev/shm is unavailable on this Linux runner.")
        with SafeDirectory.open("/") as root, SafeDirectory.open("/dev") as dev:
            with SafeDirectory.open(target) as opened:
                self.assertEqual(opened.filesystem_name, "tmpfs")
                if not same_filesystem_mount(dev.identity, opened.identity):
                    with self.assertRaisesRegex(FilesystemCapabilityError, "Cross-volume"):
                        dev.open_directory("shm")
            if not same_filesystem_mount(root.identity, dev.identity):
                with self.assertRaisesRegex(FilesystemCapabilityError, "Cross-volume"):
                    root.open_directory("dev")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux overlayfs identity semantics only.")
    def test_mount_comparison_does_not_weaken_overlay_copy_up_object_identity(self):
        lower = FileIdentity("linux", "0:42:9001", "123", "456", "file", 1, 1)
        upper = FileIdentity("linux", "0:58:9001", "123", "456", "file", 1, 1)
        self.assertTrue(same_filesystem_mount(lower, upper))
        self.assertFalse(lower.same_object(upper))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux FD leak qualification only.")
    def test_failed_safe_file_and_directory_authentication_close_fd(self):
        hardlink = self.path / "hardlink-target"
        hardlink.write_bytes(b"payload")
        os.link(hardlink, self.path / "hardlink-alias")
        fd = os.open(self.path / "hardlink-alias", os.O_RDONLY)
        with self.assertRaises(FilesystemIntegrityError):
            SafeFile(self.root, "hardlink-alias", fd)
        with self.assertRaises(OSError):
            os.fstat(fd)

        fd = os.open(hardlink, os.O_RDONLY)
        with self.assertRaises(FilesystemIntegrityError):
            SafeDirectory._from_handle(fd, str(hardlink))
        with self.assertRaises(OSError):
            os.fstat(fd)

    @unittest.skipUnless(os.name == "nt", "Windows native-handle release qualification only.")
    def test_windows_authentication_failures_close_owned_handles(self):
        import ctypes
        from ctypes import wintypes
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import filesystem

        kernel = SimpleNamespace(
            CreateFileW=Mock(return_value=12345),
            CloseHandle=Mock(return_value=1),
            GetDriveTypeW=Mock(return_value=3),
        )
        api = {"kernel": kernel, "wintypes": wintypes}

        with patch.object(filesystem, "_win_api", return_value=api), patch.object(
            filesystem, "_win_identity", return_value=object()
        ), patch.object(
            filesystem, "_win_filesystem_name", side_effect=FilesystemCapabilityError("injected fs query failure")
        ):
            with self.assertRaises(FilesystemCapabilityError):
                filesystem._win_root_handle("C:\\temp")
        self.assertEqual(kernel.CloseHandle.call_count, 1)

        kernel.CloseHandle.reset_mock()
        with patch.object(filesystem, "_win_api", return_value=api), patch.object(
            filesystem, "_win_identity", side_effect=FilesystemIntegrityError("injected directory identity failure")
        ):
            with self.assertRaises(FilesystemIntegrityError):
                SafeDirectory._from_handle(23456, "C:\\temp")
        self.assertEqual(kernel.CloseHandle.call_count, 1)

        kernel.CloseHandle.reset_mock()
        with patch.object(filesystem, "_win_api", return_value=api), patch.object(
            filesystem, "_win_identity", side_effect=FilesystemIntegrityError("injected file identity failure")
        ):
            with self.assertRaises(FilesystemIntegrityError):
                SafeFile(self.root, "untrusted.bin", 34567)
        self.assertEqual(kernel.CloseHandle.call_count, 1)

    def test_windows_drive_types_are_qualified_before_the_volume_is_opened(self):
        """Scripted native answers on any host. A mapped Z: may itself report NTFS."""
        import ntpath
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import filesystem

        for kind, reason in ((0, "unknown type"), (1, "without a volume"), (2, None), (3, None),
                             (4, "network drive"), (5, "optical"), (6, "RAM disk"), (99, "unknown type")):
            kernel = SimpleNamespace(GetDriveTypeW=Mock(return_value=kind), CreateFileW=Mock(return_value=77),
                                     CloseHandle=Mock())
            with self.subTest(kind=kind), patch.object(
                    filesystem, "_win_api", return_value={"kernel": kernel, "wintypes": None}), patch.object(
                    filesystem, "_win_identity"), patch.object(
                    filesystem, "_win_filesystem_name", return_value="NTFS"), patch.object(
                    filesystem.os, "path", ntpath), patch.object(
                    ntpath, "abspath", side_effect=lambda path: path):
                if reason is None:
                    self.assertEqual(filesystem._win_root_handle("Z:\\state"), (77, "Z:\\"))
                else:
                    with self.assertRaisesRegex(FilesystemCapabilityError, "Z:.*" + reason):
                        filesystem._win_root_handle("Z:\\state")
                    kernel.CreateFileW.assert_not_called()
                kernel.GetDriveTypeW.assert_called_once_with("Z:\\")

    @unittest.skipUnless(os.name == "nt", "Windows NTFS qualification only.")
    def test_the_native_drive_type_of_the_test_volume_is_accepted(self):
        import filesystem
        filesystem._win_require_local_drive(os.path.splitdrive(os.path.abspath(self.path))[0] + "\\")

    def test_directory_identity_is_native_and_reopens_to_same_generation(self):
        self.assertTrue(self.root.identity.volume_id)
        self.assertTrue(self.root.identity.file_id)
        self.assertTrue(self.root.identity.generation)
        with SafeDirectory.open(self.path) as reopened:
            self.assertTrue(self.root.identity.same_object(reopened.identity))

    def test_fnd12_directory_rename_rejects_swapped_target_parent_without_redirecting(self):
        with self.root.create_directory_exclusive("source-parent") as source_parent, \
             self.root.create_directory_exclusive("target-parent") as target_parent, \
             self.root.create_directory_exclusive("outside") as outside:
            with source_parent.create_directory_exclusive("staging") as staging_created:
                identity = staging_created.identity
                with staging_created.create_file_exclusive("marker.txt") as marker:
                    marker.write_all(b"pinned-source")
                    marker.flush()
            moved_target = self.path / "target-parent-moved"
            os.rename(self.path / "target-parent", moved_target)
            link = self.path / "target-parent"
            try:
                os.symlink(outside.path_hint, link, target_is_directory=True)
            except (OSError, NotImplementedError) as error:
                os.rename(moved_target, link)
                self.skipTest(f"Directory symlinks are unavailable: {error}")
            with source_parent.open_directory("staging", for_rename=True) as staging:
                with self.assertRaises(FilesystemIdentityError):
                    source_parent.rename_directory_no_replace(staging, target_parent, "ready")
                self.assertTrue(staging.identity.same_object(identity))
            self.assertTrue((self.path / "source-parent" / "staging" / "marker.txt").is_file())
            self.assertFalse((Path(outside.path_hint) / "ready").exists())

    def test_directory_rename_no_replace_with_same_parent(self):
        with self.root.create_directory_exclusive("same-parent") as parent:
            with parent.create_directory_exclusive("before") as created:
                original_identity = created.identity
                with created.create_file_exclusive("payload.bin") as payload:
                    payload.write_all(b"preserve")
                    payload.flush()
            with self.root.open_directory("same-parent") as target_parent_alias:
                with parent.open_directory("before", for_rename=True) as source:
                    moved = parent.rename_directory_no_replace(
                        source, target_parent_alias, "after"
                    )
                    self.assertTrue(moved.same_object(original_identity))
            with parent.open_directory("after") as renamed:
                self.assertTrue(renamed.identity.same_object(original_identity))
                with renamed.open_file("payload.bin") as payload:
                    self.assertEqual(payload.read_all(), b"preserve")
            self.assertNotIn("before", parent.list_names())
            self.assertIn("after", parent.list_names())

    def test_directory_rename_no_replace_is_atomic_and_preserves_identity(self):
        with self.root.create_directory_exclusive("source-parent") as source_parent, \
             self.root.create_directory_exclusive("target-parent") as target_parent:
            with source_parent.create_directory_exclusive("staging") as staging_created:
                staging_identity = staging_created.identity
                with staging_created.create_file_exclusive("marker.txt") as marker:
                    marker.write_all(b"staged-owner-data")
                    marker.flush()
            with target_parent.create_directory_exclusive("occupied") as occupied:
                occupied_identity = occupied.identity
            with source_parent.open_directory("staging", for_rename=True) as staging:
                with self.assertRaises(FilesystemConflict):
                    source_parent.rename_directory_no_replace(staging, target_parent, "occupied")
                self.assertTrue(staging.identity.same_object(staging_identity))
                self.assertTrue(target_parent.open_directory("occupied").identity.same_object(occupied_identity))
                published_identity = source_parent.rename_directory_no_replace(
                    staging, target_parent, "ready"
                )
                self.assertTrue(published_identity.same_object(staging_identity))
                self.assertEqual(staging.name, "ready")
            with target_parent.open_directory("ready") as ready:
                self.assertTrue(ready.identity.same_object(staging_identity))
                with ready.open_file("marker.txt") as marker:
                    self.assertEqual(marker.read_all(), b"staged-owner-data")
            self.assertNotIn("staging", source_parent.list_names())
            self.assertIn("occupied", target_parent.list_names())
            self.assertIn("ready", target_parent.list_names())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux renameat2 source-name race only.")
    def test_file_rename_source_swap_after_identity_check_fails_closed(self):
        with self.root.create_file_exclusive("staging.bin") as source:
            source.write_all(b"pinned-original")
            source.flush()
            (self.path / "attacker.bin").write_bytes(b"replacement-entry")

            def replace_source(stage):
                self.assertEqual(stage, "after_source_entry_verified")
                os.rename(self.path / "staging.bin", self.path / "pinned-original.bin")
                os.rename(self.path / "attacker.bin", self.path / "staging.bin")

            with self.assertRaisesRegex(FilesystemIdentityError, "does not identify the pinned source file"):
                self.root.rename_no_replace(source, "published.bin", fault_hook=replace_source)
            self.assertEqual(source.name, "staging.bin")

        self.assertEqual((self.path / "pinned-original.bin").read_bytes(), b"pinned-original")
        self.assertEqual((self.path / "published.bin").read_bytes(), b"replacement-entry")
        self.assertFalse((self.path / "staging.bin").exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux renameat2 source-name race only.")
    def test_directory_rename_source_swap_after_identity_check_fails_closed(self):
        with self.root.create_directory_exclusive("source-parent") as source_parent, \
             self.root.create_directory_exclusive("target-parent") as target_parent:
            with source_parent.create_directory_exclusive("staging") as original:
                with original.create_file_exclusive("owner.txt") as marker:
                    marker.write_all(b"pinned-directory")
                    marker.flush()
            with source_parent.create_directory_exclusive("attacker") as replacement:
                with replacement.create_file_exclusive("owner.txt") as marker:
                    marker.write_all(b"replacement-directory")
                    marker.flush()
            with source_parent.open_directory("staging", for_rename=True) as source:
                def replace_source(stage):
                    self.assertEqual(stage, "after_source_entry_verified")
                    os.rename(
                        self.path / "source-parent" / "staging",
                        self.path / "source-parent" / "pinned-original",
                    )
                    os.rename(
                        self.path / "source-parent" / "attacker",
                        self.path / "source-parent" / "staging",
                    )

                with self.assertRaisesRegex(FilesystemIdentityError, "does not identify the pinned source directory"):
                    source_parent.rename_directory_no_replace(
                        source, target_parent, "published", fault_hook=replace_source
                    )
                self.assertEqual(source.name, "staging")
                self.assertEqual(source.path_hint, os.path.join(source_parent.path_hint, "staging"))

            with source_parent.open_directory("pinned-original") as original:
                with original.open_file("owner.txt") as marker:
                    self.assertEqual(marker.read_all(), b"pinned-directory")
            with target_parent.open_directory("published") as published:
                with published.open_file("owner.txt") as marker:
                    self.assertEqual(marker.read_all(), b"replacement-directory")

    def test_atomic_no_replace_publication_and_readback(self):
        payload = b'{"sequence":0,"state":"REQUESTED"}'
        identity = atomic_write_no_replace(self.root, "record-00000000000000000000.json", payload)
        self.assertEqual(identity.kind, "file")
        with self.root.open_file("record-00000000000000000000.json") as opened:
            self.assertTrue(opened.identity.same_object(identity))
            self.assertEqual(opened.read_all(), payload)

    def test_no_replace_never_overwrites_existing_user_data(self):
        atomic_write_no_replace(self.root, "receipt.json", b"owner-data")
        with self.assertRaises(FilesystemConflict):
            atomic_write_no_replace(self.root, "receipt.json", b"bridge-data")
        with self.root.open_file("receipt.json") as opened:
            self.assertEqual(opened.read_all(), b"owner-data")
        # The failed publication's private staging file is deliberately retained.
        pending = [name for name in self.root.list_names() if name.startswith(".pending-")]
        self.assertEqual(len(pending), 1)

    def test_interrupted_write_preserves_pending_artifact_and_does_not_publish(self):
        def crash(stage):
            if stage == "after_file_flush":
                raise RuntimeError("simulated process interruption")

        with self.assertRaisesRegex(RuntimeError, "simulated"):
            atomic_write_no_replace(self.root, "state.json", b"complete", fault_hook=crash)
        names = self.root.list_names()
        self.assertFalse("state.json" in names)
        pending = [name for name in names if name.startswith(".pending-")]
        self.assertEqual(len(pending), 1)
        with self.root.open_file(pending[0]) as opened:
            self.assertEqual(opened.read_all(), b"complete")

    def test_failure_after_rename_keeps_published_object(self):
        def crash(stage):
            if stage == "after_rename":
                raise RuntimeError("interrupted before final directory flush")

        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            atomic_write_no_replace(self.root, "state.json", b"published", fault_hook=crash)
        with self.root.open_file("state.json") as opened:
            self.assertEqual(opened.read_all(), b"published")

    def test_fnd10_recreated_file_has_a_distinct_generation(self):
        atomic_write_no_replace(self.root, "identity.bin", b"same bytes")
        with self.root.open_file("identity.bin") as first:
            first_identity = first.identity
        (self.path / "identity.bin").unlink()
        atomic_write_no_replace(self.root, "identity.bin", b"same bytes")
        with self.root.open_file("identity.bin") as replacement:
            self.assertFalse(first_identity.same_object(replacement.identity))
            self.assertNotEqual(first_identity.generation, replacement.identity.generation)

    def test_fnd12_parent_symlink_swap_cannot_redirect_pinned_handle(self):
        (self.path / "parent").mkdir()
        outside = self.path / "outside"
        outside.mkdir()
        parent = self.root.open_directory("parent")
        self.addCleanup(parent.close)

        moved = self.path / "moved"
        os.rename(self.path / "parent", moved)
        try:
            os.symlink(outside, self.path / "parent", target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"Directory symlinks are unavailable: {error}")

        with self.assertRaises(FilesystemIdentityError):
            parent.assert_path_binding()

        # The operation is relative to the pinned parent object, not the swapped
        # path component. The symlink target outside the original parent is untouched.
        with parent.create_file_exclusive("marker.txt") as marker:
            marker.write_all(b"pinned")
            marker.flush()
        self.assertEqual((moved / "marker.txt").read_bytes(), b"pinned")
        self.assertFalse((outside / "marker.txt").exists())

    def test_open_rejects_symlinked_parent_components(self):
        outside = self.path / "outside"
        outside.mkdir()
        link = self.path / "linked"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"Directory symlinks are unavailable: {error}")
        with self.assertRaises(FilesystemIntegrityError):
            SafeDirectory.open(link)

    def test_component_validation_rejects_ads_and_traversal(self):
        for invalid in ("../escape", "a/b", "a\\b", "file:stream", ".", "..", ""):
            with self.subTest(name=invalid):
                with self.assertRaises(FilesystemIntegrityError):
                    self.root.create_file_exclusive(invalid)

    @unittest.skipUnless(os.name == "nt", "Windows handle-relative enumeration only.")
    def test_windows_list_names_remains_bound_to_pinned_directory_after_path_swap(self):
        (self.path / "parent").mkdir()
        outside = self.path / "outside"
        outside.mkdir()
        pinned = self.root.open_directory("parent")
        self.addCleanup(pinned.close)
        moved = self.path / "moved-parent"
        os.rename(self.path / "parent", moved)
        try:
            os.symlink(outside, self.path / "parent", target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            os.rename(moved, self.path / "parent")
            self.skipTest(f"Directory symlinks are unavailable: {error}")
        with pinned.create_file_exclusive("pinned.txt") as created:
            created.write_all(b"pinned")
            created.flush()
        self.assertIn("pinned.txt", pinned.list_names())
        self.assertFalse((outside / "pinned.txt").exists())
        self.assertEqual((moved / "pinned.txt").read_bytes(), b"pinned")

    @unittest.skipUnless(os.name == "nt", "Windows NTFS alternate stream qualification only.")
    def test_windows_rejects_named_alternate_data_streams(self):
        path = self.path / "ads-target.txt"
        path.write_bytes(b"default")
        stream_path = str(path) + ":bridge-test"
        try:
            with open(stream_path, "wb") as stream:
                stream.write(b"named-stream")
        except OSError as error:
            self.skipTest(f"NTFS alternate streams are unavailable: {error}")
        with self.assertRaises(FilesystemIntegrityError):
            self.root.open_file(path.name)

    @unittest.skipUnless(os.name == "nt", "Windows NTFS qualification only.")
    def test_windows_uses_ntfs_and_handle_relative_file_identity(self):
        self.assertEqual(self.root.filesystem_name, "NTFS")
        with self.root.create_file_exclusive("windows.bin") as created:
            expected = created.identity
            created.write_all(b"ntfs")
            created.flush()
        with self.root.open_file("windows.bin") as opened:
            self.assertTrue(opened.identity.same_object(expected))
            self.assertEqual(opened.read_all(), b"ntfs")

    @unittest.skipUnless(os.name == "nt", "Windows NTFS junction qualification only.")
    def test_windows_junction_is_rejected_as_a_reparse_component(self):
        target = self.path / "junction-target"
        target.mkdir()
        junction = self.path / "junction-link"
        result = subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(target)],
            capture_output=True, text=True, check=False,
        )
        if result.returncode != 0:
            self.fail(
                "mklink /J failed; Junction qualification must not be skipped. "
                f"returncode={result.returncode}; stdout={result.stdout!r}; stderr={result.stderr!r}"
            )
        print(
            "NTFS_JUNCTION_CREATE test_windows_junction_is_rejected_as_a_reparse_component "
            f"returncode={result.returncode} stdout={result.stdout!r} stderr={result.stderr!r}"
        )
        with self.assertRaises(FilesystemIntegrityError):
            self.root.open_directory("junction-link")

    @unittest.skipUnless(os.name == "nt", "Windows NTFS junction race qualification only.")
    def test_windows_parent_junction_swap_keeps_mutation_on_pinned_directory(self):
        (self.path / "parent").mkdir()
        outside = self.path / "outside"
        outside.mkdir()
        pinned = self.root.open_directory("parent")
        self.addCleanup(pinned.close)
        moved = self.path / "moved-parent"
        os.rename(self.path / "parent", moved)

        junction = self.path / "parent"
        result = subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
            capture_output=True, text=True, check=False,
        )
        if result.returncode != 0:
            os.rename(moved, self.path / "parent")
            self.fail(
                "mklink /J failed; Junction race qualification must not be skipped. "
                f"returncode={result.returncode}; stdout={result.stdout!r}; stderr={result.stderr!r}"
            )
        print(
            "NTFS_JUNCTION_CREATE test_windows_parent_junction_swap_keeps_mutation_on_pinned_directory "
            f"returncode={result.returncode} stdout={result.stdout!r} stderr={result.stderr!r}"
        )
        with self.assertRaises(FilesystemIdentityError):
            pinned.assert_path_binding()

        with pinned.create_file_exclusive("pinned-marker.txt") as marker:
            marker.write_all(b"pinned-directory")
            marker.flush()
        self.assertEqual((moved / "pinned-marker.txt").read_bytes(), b"pinned-directory")
        self.assertFalse((outside / "pinned-marker.txt").exists())


    def windows_streams(self, results):
        """Drive the native stream parser with scripted kernel results on any host."""
        import ctypes
        from ctypes import wintypes
        from types import SimpleNamespace
        from unittest.mock import patch
        import filesystem

        class StreamInfo(ctypes.Structure):
            _fields_ = [
                ("NextEntryOffset", ctypes.c_uint32), ("StreamNameLength", ctypes.c_uint32),
                ("StreamSize", ctypes.c_longlong), ("StreamAllocationSize", ctypes.c_longlong),
                ("StreamName", ctypes.c_uint16 * 1),
            ]

        sizes, pending = [], list(results)

        def query(handle, kind, buffer, size):
            self.assertEqual(kind, 7)
            sizes.append(size)
            outcome = pending.pop(0) if len(pending) > 1 else pending[0]
            if isinstance(outcome, int):
                query.error = outcome
                return 0
            ctypes.memmove(buffer, outcome, len(outcome))
            return 1

        api = {"kernel": SimpleNamespace(GetFileInformationByHandleEx=query),
               "wintypes": wintypes, "FileStreamInfo": StreamInfo}
        with patch.object(filesystem, "_win_api", return_value=api), patch.object(
                filesystem.ctypes, "get_last_error", side_effect=lambda: query.error, create=True):
            try:
                return filesystem._win_stream_names(1), sizes
            except filesystem.FilesystemError as error:
                return error, sizes

    @staticmethod
    def stream_entries(*names):
        import struct
        entries = b""
        for number, name in enumerate(names):
            data = name.encode("utf-16-le")
            length = (24 + len(data) + 7) // 8 * 8
            following = 0 if number == len(names) - 1 else length
            entries += (struct.pack("<IIqq", following, len(data), 0, 0) + data).ljust(length, b"\0")
        return entries

    def test_stream_enumeration_resizes_after_more_data_and_uses_only_the_full_result(self):
        names = ["::$DATA", *(f":stream-{number}:$DATA" for number in range(3000))]
        found, sizes = self.windows_streams([234, 234, self.stream_entries(*names)])
        self.assertEqual(found, names)
        self.assertEqual(sizes, [64 * 1024, 256 * 1024, 1024 * 1024])

    def test_stream_enumeration_stops_at_its_bound_and_on_other_errors(self):
        error, sizes = self.windows_streams([234])
        self.assertIsInstance(error, FilesystemCapabilityError)
        self.assertIn("234", str(error))
        self.assertEqual(sizes[-1], 4 * 1024 * 1024)
        self.assertLessEqual(len(sizes), 5)
        error, sizes = self.windows_streams([5])
        self.assertIsInstance(error, FilesystemCapabilityError)
        self.assertEqual(sizes, [64 * 1024])

    def test_stream_enumeration_rejects_malformed_native_buffers(self):
        import struct
        for label, data in {
            "odd name length": struct.pack("<IIqq", 0, 3, 0, 0),
            "name beyond buffer": struct.pack("<IIqq", 0, 0x7FFFFFFE, 0, 0),
            "backward entry": struct.pack("<IIqq", 8, 0, 0, 0),
            "entry beyond buffer": struct.pack("<IIqq", 0x7FFFFFF8, 0, 0, 0),
            "invalid UTF-16": struct.pack("<IIqq", 0, 2, 0, 0) + b"\x00\xd8",
        }.items():
            with self.subTest(label):
                error, _ = self.windows_streams([data])
                self.assertIsInstance(error, FilesystemIntegrityError)



class DurableIdentity(unittest.TestCase):
    def test_only_the_linux_mount_id_is_ignored_across_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            with SafeDirectory.open(Path(folder).resolve()) as directory:
                identity = directory.identity
        self.assertTrue(identity.same_durable_object(identity))
        for field in ("file_id", "generation"):
            self.assertFalse(identity.same_durable_object(replace(identity, **{field: "other"})), field)
        if identity.platform == "linux":
            device, _, mount = identity.volume_id.rpartition(":")
            remounted = replace(identity, volume_id=f"{device}:{mount}9")
            self.assertTrue(identity.same_durable_object(remounted))
            self.assertFalse(identity.same_object(remounted))
        self.assertFalse(identity.same_durable_object(replace(identity, volume_id="9:9:9")))


if __name__ == "__main__":
    unittest.main()
