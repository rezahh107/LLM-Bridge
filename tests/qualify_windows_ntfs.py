"""Run the native Windows filesystem and process checks on a proven NTFS volume.

    python tests/qualify_windows_ntfs.py

The volume, Windows version and Git version are read without Bridge code. Every
selected test must run and pass. One skip or one missing test is a failure.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parent), str(TESTS)]
from run_suite import POSIX_ONLY

# Named tests: removing or renaming one of them must be a visible failure.
MANDATORY = (
    "test_windows_process.NativeJob",
    "test_filesystem.FilesystemTests.test_windows_uses_ntfs_and_handle_relative_file_identity",
    "test_filesystem.FilesystemTests.test_windows_junction_is_rejected_as_a_reparse_component",
    "test_filesystem.FilesystemTests.test_windows_parent_junction_swap_keeps_mutation_on_pinned_directory",
    "test_filesystem.FilesystemTests.test_windows_list_names_remains_bound_to_pinned_directory_after_path_swap",
    "test_filesystem.FilesystemTests.test_windows_rejects_named_alternate_data_streams",
    "test_filesystem.FilesystemTests.test_windows_authentication_failures_close_owned_handles",
    "test_filesystem.DurableIdentity",
    "test_candidate_registry",
    "test_journal_store",
    "test_git_metadata.Inventory",
    "test_patch_candidate.Integrity.test_linked_marker_directory_is_rejected",
    "test_verification.WorkingTree.test_linked_directory_with_the_same_content_fails",
    "test_findings",
    "test_repository_identity",
)


def volume_filesystem(path: Path) -> str:
    """Ask Windows for the filesystem, independent of the product code."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    root = ctypes.create_unicode_buffer(32768)
    name = ctypes.create_unicode_buffer(64)
    if not kernel.GetVolumePathNameW(ctypes.c_wchar_p(str(path)), root, len(root)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.GetVolumeInformationW(root, None, 0, None, None, None, name, len(name)):
        raise ctypes.WinError(ctypes.get_last_error())
    return name.value


def main() -> int:
    if os.name != "nt":
        raise SystemExit("This qualification needs real Windows. Nothing was run.")
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Python 3.12 is required.")
    with tempfile.TemporaryDirectory() as temporary:
        filesystem = volume_filesystem(Path(temporary))
        print(f"Windows {platform.version()} {platform.win32_edition()}; Python {platform.python_version()}; "
              f"{subprocess.check_output(['git', '--version'], text=True).strip()}; "
              f"test volume {Path(temporary).anchor} is {filesystem}", flush=True)
    if filesystem != "NTFS":
        raise SystemExit(f"The test volume is {filesystem}, not NTFS. Nothing was qualified.")
    suite = unittest.defaultTestLoader.loadTestsFromNames(MANDATORY)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    skipped = [(test, reason) for test, reason in result.skipped if reason not in POSIX_ONLY]
    for test, reason in skipped:
        print(f"MANDATORY TEST SKIPPED: {test}: {reason}")
    if not result.wasSuccessful() or skipped:
        return 1
    print(f"WINDOWS_NTFS_VERIFIED ran={result.testsRun} skipped_other_platform={len(result.skipped)} "
          "native junction, stream, identity, rename and Job Object checks executed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
