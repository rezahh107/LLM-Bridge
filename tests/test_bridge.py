import ctypes
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

import bridge


def sha(data):
    return hashlib.sha256(data).hexdigest()


def put(root, path, data):
    full = root / path
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(data)


def tree(root):
    return {f.relative_to(root).as_posix(): f.read_bytes()
            for f in root.rglob("*")
            if ".git" not in f.relative_to(root).parts and f.is_file()}


class Exchange(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name).resolve()
        self.repo = self.directory / "repo"
        self.repo.mkdir()
        self.operational = self.directory / "Stable Bridge"
        self.operational.mkdir()
        self.script = self.operational / "bridge.py"
        shutil.copy2(bridge.__file__, self.script)
        self.base = {
            ".gitignore": b"build/\n",
            "AGENTS.md": b"Read README.md, then run its verification command.\n",
            "README.md": b"Verify with Python unittest.\n",
            "a.txt": b"a\r\n",
            "bin": b"\xff\r\n",
            "delete": b"old",
            "node_modules/kept": b"initial",
        }
        for path, data in self.base.items():
            put(self.repo, path, data)
        self.git("init", "-q", "--template=", "-b", "mission")
        self.git("config", "core.autocrlf", "false")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.git("remote", "add", "origin", "https://example.invalid/repo.git")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.bundle = self.directory / "snapshot.zip"
        self.output = self.directory / "mission.zip"
        self.work = self.directory / "work"

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "-c", "user.name=Bridge Test",
             "-c", "user.email=bridge@example.invalid", *args],
            text=True, encoding="utf-8",
        )

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-X", "utf8", str(self.script), *map(str, args)],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result

    def prepare(self):
        self.cli("snapshot", self.repo, self.bundle)
        self.cli("unpack", self.bundle, self.work)

    def changes(self):
        updates = {"a.txt": b"a\n", "bin": b"\xff\n", "فارسی/خالی": b"",
                   "node_modules/kept": b"changed", "node_modules/new": b"valid"}
        for path, data in updates.items():
            put(self.work, path, data)
        (self.work / "delete").unlink()
        put(self.work, "build/out", b"ignored")
        put(self.work, "__pycache__/junk.pyc", b"cache")
        desired = self.base | updates
        del desired["delete"]
        return desired

    def make(self):
        return self.cli("mission", self.bundle, self.work, "Round", self.output)

    def apply(self):
        return bridge.apply(self.repo, self.output, operational=self.operational)

    def load_mission(self):
        with zipfile.ZipFile(self.output) as z:
            return json.loads(z.read("manifest.json")), {
                n: z.read(n) for n in z.namelist() if n != "manifest.json"
            }

    def write_mission(self, meta, entries, *, bom=False, duplicate=None):
        with zipfile.ZipFile(self.output, "w") as archive:
            archive.writestr("manifest.json", json.dumps(meta).encode("utf-8-sig" if bom else "utf-8"))
            for name, data in entries.items():
                archive.writestr(name, data)
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    archive.writestr(duplicate, entries[duplicate])

    def test_two_rounds_cli_operational_copy(self):
        original_tool = self.script.read_bytes()
        self.prepare()
        self.assertEqual(tree(self.work), self.base)
        self.assertIn(b"verification command", (self.work / "AGENTS.md").read_bytes())
        expected = self.changes()
        self.assertIn("build/out", self.make().stdout)
        meta, entries = self.load_mission()
        self.assertEqual(meta["head"], self.head)
        self.assertEqual(meta["base"], {p: sha(b) for p, b in self.base.items()})
        self.assertEqual(entries["files/bin"], b"\xff\n")
        put(self.repo, "build/private", b"owner")
        self.assertIn("APPLIED", self.cli("apply", self.repo, self.output).stdout)
        self.assertEqual(tree(self.repo), expected | {"build/private": b"owner"})
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.head)
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")
        self.cli("apply", self.repo, self.output, ok=False)
        self.git("add", "-A")
        self.git("commit", "-qm", "round one")
        self.cli("apply", self.repo, self.output, ok=False)
        next_dir = self.directory / "round2"
        next_dir.mkdir()
        fresh = next_dir / "snapshot.zip"
        work = next_dir / "work"
        mission = next_dir / "mission.zip"
        self.cli("snapshot", self.repo, fresh)
        self.cli("unpack", fresh, work)
        self.assertEqual(tree(work), expected)
        self.assertEqual((work / "AGENTS.md").read_bytes(), self.base["AGENTS.md"])
        self.assertEqual(self.cli("unpack", self.directory / "next-base.zip",
                                  next_dir / "predicted", ok=False).returncode, 3)
        put(work, "a.txt", b"round two\r\n")
        self.cli("mission", fresh, work, "Round two", mission)
        self.cli("apply", self.repo, mission)
        self.assertEqual(tree(self.repo), expected | {"a.txt": b"round two\r\n", "build/private": b"owner"})
        self.assertEqual(self.script.read_bytes(), original_tool)

    def test_identity_and_full_base(self):
        self.prepare()
        self.changes()
        self.make()
        original, entries = self.load_mission()
        for key, value in (("repo", "other"), ("origin", "wrong"), ("head", "0" * 40),
                           ("branch", "another"), ("base", {}), ("version", 2)):
            with self.subTest(key=key):
                self.write_mission(original | {key: value}, entries)
                with self.assertRaises(bridge.Rejected):
                    self.apply()
                self.assertEqual(tree(self.repo), self.base)

    def test_dirty_states(self):
        self.prepare()
        self.changes()
        self.make()
        for state in ("modified", "untracked", "staged", "hidden_index_flag"):
            with self.subTest(state=state):
                if state == "modified":
                    put(self.repo, "a.txt", b"private")
                elif state == "untracked":
                    put(self.repo, "private.txt", b"private")
                elif state == "staged":
                    put(self.repo, "a.txt", b"staged")
                    self.git("add", "a.txt")
                else:
                    self.git("update-index", "--assume-unchanged", "a.txt")
                before = tree(self.repo)
                with self.assertRaises(bridge.Rejected):
                    self.apply()
                with self.assertRaises(bridge.Rejected):
                    bridge.snapshot(self.repo, self.directory / "dirty.zip")
                self.assertEqual(tree(self.repo), before)
                self.git("update-index", "--no-assume-unchanged", "a.txt")
                self.git("restore", "--source=HEAD", "--staged", "--worktree", "a.txt")
                (self.repo / "private.txt").unlink(missing_ok=True)

    def test_existing_ignored_destination(self):
        self.prepare()
        self.changes()
        self.make()
        info = self.repo / ".git/info/exclude"
        info.parent.mkdir(exist_ok=True)
        info.write_text("فارسی/\n", encoding="utf-8")
        put(self.repo, "فارسی/خالی", b"existing ignored file")
        with self.assertRaises(bridge.Rejected):
            self.apply()
        self.assertEqual(tree(self.repo), self.base | {"فارسی/خالی": b"existing ignored file"})

    def test_corrupt_missions(self):
        self.prepare()
        self.changes()
        self.make()
        meta, entries = self.load_mission()
        for invalid, duplicate in (
            (entries | {"files/bin": b"tampered"}, None),
            (entries | {"files/../outside": b"escape"}, None),
            (entries | {"files/extra": b"extra"}, None),
            (entries, "files/bin"),
            (entries | {"files/فارسی/خالی/a": b"collision"}, None),
            (entries | {"files/Node_modules/other": b"collision"}, None),
            (entries | {"files/NUL.txt": b"device"}, None),
            (entries | {"files/.git/config": b"config"}, None),
            (entries | {"files/README.md:stream": b"stream"}, None),
            (entries | {"files/.GIT~1/config": b"alias"}, None),
        ):
            with self.subTest(entries=list(invalid), duplicate=duplicate):
                self.write_mission(meta, invalid, duplicate=duplicate)
                with self.assertRaises(bridge.Rejected):
                    self.apply()
                self.assertEqual(tree(self.repo), self.base)
        self.write_mission(meta, entries)
        with zipfile.ZipFile(self.output, "a") as archive:
            link = zipfile.ZipInfo("files/link")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(link, "../outside")
        with self.assertRaises(bridge.Rejected):
            self.apply()
        self.output.write_bytes(b"PK corrupt")
        with self.assertRaises(bridge.Rejected):
            self.apply()

    def test_legacy_protocol_and_bom(self):
        with zipfile.ZipFile(self.bundle, "w") as archive:
            meta = dict(version=3, repo="repo", branch="mission", head=self.head,
                        origin="https://example.invalid/repo.git",
                        hashes={p: sha(b) for p, b in self.base.items()})
            archive.writestr("snapshot.json", json.dumps(meta).encode("utf-8-sig"))
            for path, data in self.base.items():
                archive.writestr("files/" + path, data)
        self.cli("unpack", self.bundle, self.work)
        self.assertEqual(tree(self.work), self.base)
        meta["base"] = meta.pop("hashes")
        meta["commit"] = "Legacy mission"
        meta["changes"] = [{"op": "M", "path": "bin", "sha256": sha(b"\xff\r\n"),
                            "new_sha256": sha(b"\xff\n")}]
        self.write_mission(meta, {"files/bin": b"\xff\n"}, bom=True)
        self.apply()
        self.assertEqual(tree(self.repo), self.base | {"bin": b"\xff\n"})

    def test_bad_snapshot_and_output_preserved(self):
        self.prepare()
        with zipfile.ZipFile(self.bundle, "a") as archive:
            archive.writestr("files/extra", b"extra")
        with self.assertRaises(bridge.Rejected):
            bridge.load_snapshot(self.bundle)
        with self.assertRaises(FileExistsError):
            bridge.snapshot(self.repo, self.bundle)
        with zipfile.ZipFile(self.bundle) as archive:
            self.assertEqual(archive.read("files/extra"), b"extra")
        with self.assertRaises(bridge.Rejected):
            bridge.snapshot(self.repo, self.repo / "build/snapshot.zip")
        self.assertEqual(tree(self.repo), self.base)

    def test_specialist_refusals(self):
        self.prepare()
        self.cli("mission", self.bundle, self.work, "message", self.output, ok=False)
        wrong = self.directory / "wrong"
        put(wrong, "nested/a.txt", b"foreign")
        self.cli("mission", self.bundle, wrong, "message", self.output, ok=False)
        (self.work / "delete").unlink()
        put(self.work, "delete/child", b"invalid")
        self.cli("mission", self.bundle, self.work, "message", self.output, ok=False)
        shutil.rmtree(self.work)
        self.cli("unpack", self.bundle, self.work)
        (self.work / "a.txt").rename(self.work / "tmp")
        (self.work / "tmp").rename(self.work / "A.TXT")
        self.cli("mission", self.bundle, self.work, "message", self.output, ok=False)
        self.assertFalse(self.output.exists())

    def test_origin_with_credentials_rejected(self):
        self.git("remote", "set-url", "origin", "https://secret@example.invalid/repo.git")
        result = self.cli("snapshot", self.repo, self.bundle, ok=False)
        self.assertNotIn("secret", result.stderr)
        self.assertFalse(self.bundle.exists())

    def test_main_protection_and_self_apply(self):
        self.prepare()
        self.changes()
        self.make()
        with self.assertRaises(bridge.Rejected):
            bridge.apply(self.repo, self.output, operational=self.repo)
        self.git("branch", "-m", "main")
        meta, entries = self.load_mission()
        self.write_mission(meta | {"branch": "main"}, entries)
        with self.assertRaisesRegex(bridge.Rejected, "mission branch"):
            self.apply()
        self.assertEqual(tree(self.repo), self.base)

    def test_rollback_after_delete_and_replace(self):
        self.prepare()
        self.changes()
        self.make()
        actual_save = bridge.save_file

        def fail_on_bin(path, *args, **kwargs):
            if path == self.repo / "bin":
                raise PermissionError("test: locked before replacement")
            return actual_save(path, *args, **kwargs)

        with patch.object(bridge, "save_file", side_effect=fail_on_bin):
            with self.assertRaises(bridge.ApplyFailed) as outcome:
                self.apply()
        self.assertTrue(outcome.exception.restored)
        self.assertEqual(tree(self.repo), self.base)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertFalse((self.repo / ".git/llm-bridge-recovery").exists())

    def test_partial_preserves_concurrent_edit_and_backup(self):
        self.prepare()
        self.changes()
        self.make()
        actual_save = bridge.save_file

        def fail_on_bin(path, *args, **kwargs):
            if path == self.repo / "bin":
                put(self.repo, "a.txt", b"concurrent edit")
                raise PermissionError("test: locked")
            return actual_save(path, *args, **kwargs)

        with patch.object(bridge, "save_file", side_effect=fail_on_bin):
            with self.assertRaises(bridge.ApplyFailed) as outcome:
                self.apply()
        self.assertFalse(outcome.exception.restored)
        self.assertEqual(tree(self.repo), self.base | {"a.txt": b"concurrent edit"})
        with zipfile.ZipFile(outcome.exception.recovery / "original.zip") as archive:
            self.assertEqual(archive.read("files/a.txt"), b"a\r\n")

    def test_revalidate_before_writing(self):
        self.prepare()
        self.changes()
        self.make()
        write_archive = bridge.write_archive

        def edit_after_backup(*args, **kwargs):
            write_archive(*args, **kwargs)
            put(self.repo, "a.txt", b"new owner edit")

        with patch.object(bridge, "write_archive", side_effect=edit_after_backup):
            with self.assertRaises(bridge.Rejected):
                self.apply()
        self.assertEqual(tree(self.repo), self.base | {"a.txt": b"new owner edit"})

    def test_edit_during_staging_is_preserved(self):
        self.prepare()
        self.changes()
        self.make()
        actual_sync = os.fsync
        calls = 0

        def edit_during_first_write(fd):
            nonlocal calls
            actual_sync(fd)
            if calls == 0:
                put(self.repo, "a.txt", b"owner edit during staging")
            calls += 1

        with patch.object(bridge.os, "fsync", side_effect=edit_during_first_write):
            with self.assertRaises(bridge.ApplyFailed) as outcome:
                self.apply()
        self.assertFalse(outcome.exception.restored)
        self.assertEqual(tree(self.repo), self.base | {"a.txt": b"owner edit during staging"})

    def test_autocrlf_checkout_uses_raw_bytes(self):
        put(self.repo, ".gitattributes", b"README.md text eol=crlf\na.txt -text\nbin -text\n")
        self.git("add", ".gitattributes")
        self.git("commit", "-qm", "Set checkout attributes")
        self.git("config", "core.autocrlf", "true")
        (self.repo / "README.md").unlink()
        self.git("restore", "README.md")
        raw = (self.repo / "README.md").read_bytes()
        self.assertTrue(raw.endswith(b"\r\n"))
        self.prepare()
        self.assertEqual((self.work / "README.md").read_bytes(), raw)
        put(self.work, "README.md", b"Verify a new workflow.\n")
        self.make()
        self.apply()
        self.assertEqual((self.repo / "README.md").read_bytes(), b"Verify a new workflow.\n")

    def test_linked_path_rejected(self):
        self.prepare()
        self.changes()
        self.make()
        elsewhere = self.directory / "outside"
        elsewhere.mkdir()
        link = self.repo / "فارسی"
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(elsewhere)],
                           check=True, capture_output=True)
            self.addCleanup(os.rmdir, link)
        else:
            link.symlink_to(elsewhere, target_is_directory=True)
        (self.repo / ".git/info").mkdir(exist_ok=True)
        (self.repo / ".git/info/exclude").write_text("فارسی\n", encoding="utf-8")
        with self.assertRaises(bridge.Rejected):
            self.apply()
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_generated_successive_exchanges(self):
        rng = random.Random(741)
        for number in range(8):
            with self.subTest(round=number):
                folder = self.directory / f"round-{number}"
                folder.mkdir()
                snap, work, out = (folder / f for f in ("snapshot.zip", "work", "mission.zip"))
                self.cli("snapshot", self.repo, snap)
                self.cli("unpack", snap, work)
                self.assertEqual(tree(work), self.base)
                desired = self.base | {"bin": rng.randbytes(number) + b"\r\n",
                                       "a.txt": rng.choice([b"", b"x\n", b"x\r\n"]),
                                       f"node_modules/new{number}": b"",
                                       f"فارسی/file{number}": rng.randbytes(13)}
                if number == 0:
                    del desired["delete"]
                    (work / "delete").unlink()
                for path, data in desired.items():
                    put(work, path, data)
                put(work, "build/out", b"ignored")
                self.cli("mission", snap, work, "generated", out)
                self.cli("apply", self.repo, out)
                self.assertEqual(tree(self.repo), desired)
                self.git("add", "-A")
                self.git("commit", "-qm", "generated round")
                self.base = desired

    @unittest.skipUnless(os.name == "nt", "requires Windows share-mode locking")
    def test_windows_locked_target(self):
        self.prepare()
        self.changes()
        self.make()
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                       ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        kernel.CreateFileW.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.CreateFileW(str(self.repo / "bin"), 0x80000000, 1, None, 3, 128, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        try:
            with self.assertRaises(bridge.ApplyFailed) as outcome:
                self.apply()
        finally:
            kernel.CloseHandle(handle)
        self.assertTrue(outcome.exception.restored)
        self.assertEqual(tree(self.repo), self.base)


if __name__ == "__main__":
    unittest.main()
