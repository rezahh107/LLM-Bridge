from contextlib import redirect_stderr, redirect_stdout
import io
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
import time
import unittest
from unittest.mock import patch
import warnings
import zipfile

import bridge
from candidate_fixtures import QUIET
from journal_store import CandidateStorage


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
        shutil.copy2(Path(bridge.__file__).with_name("git_runtime.py"), self.operational / "git_runtime.py")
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
             "-c", "user.email=bridge@example.invalid", *QUIET, *args],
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

    def make(self, *, ok=True):
        return self.cli("mission", self.bundle, self.work, "Round", self.output,
                        *(["--delete", "delete"] if not (self.work / "delete").exists() else []),
                        *(["--skip", "__pycache__/junk.pyc"]
                          if (self.work / "__pycache__/junk.pyc").exists() else []),
                        ok=ok)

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
        applied = self.cli("apply", self.repo, self.output).stdout
        self.assertIn("Continuation READY", applied)
        self.assertIn("Suggested commit message: Round", applied)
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
        self.work.with_name(self.work.name + ".bridge-base").unlink()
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

    def assert_mission_generation_from_branch(self, branch):
        self.git("branch", "-m", branch)
        self.prepare()
        original_tree = tree(self.repo)
        self.changes()
        self.make()
        manifest, payload = self.load_mission()
        self.assertEqual(manifest["branch"], branch)
        self.assertEqual(manifest["head"], self.head.decode() if isinstance(self.head, bytes) else self.head)
        self.assertEqual(manifest["repo"], self.repo.name)
        self.assertIn("files/a.txt", payload)
        self.assertEqual(tree(self.repo), original_tree)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.head)
        self.assertEqual(self.git("status", "--porcelain"), "")

    # v0.4.5 Mission J: a specialist can generate from main and master. The
    # protection moved to Apply, which never changes a checkout on them.
    def test_mission_generation_accepts_main_snapshot(self):
        self.assert_mission_generation_from_branch("main")

    def test_mission_generation_accepts_master_snapshot(self):
        self.assert_mission_generation_from_branch("master")

    def test_snapshot_without_a_usable_origin_records_an_empty_one(self):
        for url in (None, "../local", str(self.directory / "elsewhere"), "file:///srv/x.git",
                    "ext::sh -c true", "http://example.invalid/x.git",
                    "ssh://git@example.invalid/x.git"):
            with self.subTest(url):
                self.git("config", "--remove-section", "remote.origin")
                self.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
                if url is not None:
                    self.git("config", "remote.origin.url", url)
                output = self.directory / f"s-{len(os.listdir(self.directory))}.zip"
                self.cli("snapshot", self.repo, output)
                self.assertEqual(bridge.load_snapshot(output)[0]["origin"], "")
        for url in ("https://example.invalid/x.git", "git@example.invalid:x/y.git",
                    "ssh://example.invalid:22/x.git"):
            with self.subTest(url):
                self.git("config", "remote.origin.url", url)
                output = self.directory / f"s-{len(os.listdir(self.directory))}.zip"
                self.cli("snapshot", self.repo, output)
                self.assertEqual(bridge.load_snapshot(output)[0]["origin"], url)

    def test_git_state_and_recovery_paths_support_linked_worktrees(self):
        work = self.directory / "linked-candidate"
        self.git("worktree", "add", "-b", "bridge-candidate", str(work), self.head)
        with bridge.GitRuntime() as runtime:
            meta, index, paths = bridge.git_state(work, clean=True, runtime=runtime)
            self.assertEqual(meta["head"], self.head)
            self.assertEqual(meta["branch"], "bridge-candidate")
            self.assertEqual(set(paths), set(self.base))
            source_git_dir = bridge.resolve_git_directory(self.repo)
            worktree_git_dir = bridge.resolve_git_directory(work)
            self.assertNotEqual(source_git_dir, worktree_git_dir)
            self.assertEqual(bridge.recovery_path(work), worktree_git_dir / "llm-bridge-recovery")
            self.assertEqual(bridge.recovery_path(self.repo), source_git_dir / "llm-bridge-recovery")
            self.assertNotEqual(bridge.recovery_path(work), bridge.recovery_path(self.repo))
            marker = worktree_git_dir / "llm-bridge-recovery"
            marker.mkdir()
            with self.assertRaisesRegex(bridge.Rejected, "recovery"):
                bridge.require_ready(work, None)
            self.assertTrue(marker.is_dir())
            marker.rmdir()

    def test_non_sync_git_helper_refuses_legacy_fallback_without_runtime(self):
        with patch.object(bridge.subprocess, "run") as child:
            with self.assertRaisesRegex(bridge.Rejected, "requires an explicitly injected GitRuntime"):
                bridge.git(self.repo, "status", profile="read-only")
        child.assert_not_called()

    def test_sync_git_helper_keeps_legacy_route_without_runtime(self):
        expected = subprocess.CompletedProcess(["git"], 0, b"sync-fetch-ok", b"")
        with patch.object(bridge.subprocess, "run", return_value=expected) as child:
            value = bridge.git(self.repo, "fetch", profile="sync-fetch")
        self.assertEqual(value, b"sync-fetch-ok")
        child.assert_called_once()

    def test_main_master_protection_and_self_apply(self):
        self.prepare()
        self.changes()
        self.make()
        with self.assertRaises(bridge.Rejected):
            bridge.apply(self.repo, self.output, operational=self.repo)
        meta, entries = self.load_mission()
        for branch in ("main", "master"):
            if self.git("branch", "--show-current").strip() != branch:
                self.git("branch", "-m", branch)
            self.write_mission(meta | {"branch": branch}, entries)
            state = CandidateStorage(self.directory / f"state-{branch}")
            result = bridge.apply(self.repo, self.output, operational=self.operational, storage=state)
            self.assertEqual(result.candidate.state.value, "READY_FOR_OWNER_REVIEW")
            self.assertEqual(tree(self.repo), self.base)
            self.assertEqual(self.git("status", "--porcelain"), "")
            self.assertEqual(self.git("rev-parse", branch).strip(), self.head)

    def test_specialist_copy_explains_that_candidates_need_the_owner_installation(self):
        self.prepare()
        self.changes()
        self.make()
        result = self.cli("patch-candidate", self.repo, self.output, ok=False)
        self.assertIn("complete Bridge installation", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_candidate_command_line_round(self):
        self.git("branch", "-m", "main")
        self.prepare()
        self.changes()
        self.make()
        environment = os.environ | {"LLM_BRIDGE_STATE_DIR": str(self.directory / "state")}

        def run(*args, code=0):
            result = subprocess.run([sys.executable, "-X", "utf8", bridge.__file__, *map(str, args)],
                                    capture_output=True, text=True, encoding="utf-8", env=environment)
            self.assertEqual(result.returncode, code, result.stderr)
            return result.stdout

        self.assertIn("No Candidate", run("recover-candidates"))
        self.assertIn("READY_FOR_OWNER_REVIEW", run("apply", self.repo, self.output))
        self.assertIn("OWNER_OWNED", run("patch-candidate", self.repo, self.output))
        report = run("recover-candidates")
        self.assertIn("READY_FOR_OWNER_REVIEW", report)
        self.assertIn("OWNER_OWNED", report)
        run("open-candidate", "unknown-id", code=3)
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

    def test_stat_cached_unattributed_crlf_checkout_reports_eol_diagnostics(self):
        import app

        repo = self.directory / "crlf-repo"
        repo.mkdir()
        text_files = {
            "AGENTS.md": b"Line 1\nLine 2\n",
            "README.md": b"Readme line 1\nReadme line 2\n",
            "index.php": b"<?php\necho 'hi';\n",
            "z.txt": b"last\nfile\n",
        }
        binary_data = b"\x00\x01\n\xff"
        for path, data in text_files.items():
            put(repo, path, data)
        put(repo, "bin.dat", binary_data)

        def rgit(*args):
            return subprocess.check_output(
                ["git", "-C", str(repo), "-c", "user.name=Bridge Test",
                 "-c", "user.email=bridge@example.invalid", *QUIET, *args],
            )

        rgit("init", "-q", "--template=", "-b", "mission")
        rgit("config", "core.autocrlf", "false")
        rgit("add", "-A")
        rgit("commit", "-qm", "base")
        rgit("remote", "add", "origin", "https://example.invalid/repo.git")
        self.assertFalse((repo / ".gitattributes").exists())

        for path in (*text_files, "bin.dat"):
            (repo / path).unlink()
        rgit("-c", "core.autocrlf=true", "checkout", "--", ".")
        for path in text_files:
            self.assertIn(b"\r\n", (repo / path).read_bytes())
        self.assertEqual((repo / "bin.dat").read_bytes(), binary_data)

        older = time.time() - 10
        for path in (*text_files, "bin.dat"):
            os.utime(repo / path, (older, older))
        rgit("-c", "core.autocrlf=true", "status")
        self.assertEqual(rgit("-c", "core.autocrlf=true", "diff-files"), b"")

        with bridge.GitRuntime() as runtime:
            status = runtime.execute(("status", "--porcelain=v1", "-z"), cwd=repo)
            self.assertEqual(status.stdout, b"")
            with self.assertRaises(bridge.Rejected) as caught:
                bridge.snapshot(repo, self.directory / "crlf-snap.zip", runtime=runtime)
        message = str(caught.exception)
        self.assertIn("4 tracked files have CRLF line endings", message)
        self.assertIn("'AGENTS.md', 'README.md', 'index.php' and 1 more", message)
        self.assertIn(".gitattributes", message)
        self.assertIn("core.autocrlf=false", message)
        self.assertIn("git status", message)
        self.assertIn("GitHub Desktop", message)
        self.assertNotIn("bin.dat", message)
        self.assertNotIn(str(repo), message)
        self.assertIsNone(app.REVIEW_MARKS.search(message))
        self.assertIsNone(app.CLEANUP_MARKS.search(message))

    def test_stat_masked_same_size_edit_reports_tracked_path(self):
        readme = self.repo / "README.md"
        older = time.time() - 10
        os.utime(readme, (older, older))
        self.git("status")
        original = readme.read_bytes()
        st = readme.stat()
        mutated = (b"X" if original[0:1] != b"X" else b"Y") + original[1:]
        self.assertEqual(len(mutated), len(original))
        readme.write_bytes(mutated)
        os.utime(readme, ns=(st.st_atime_ns, st.st_mtime_ns))

        with bridge.GitRuntime() as runtime:
            _, index, _ = bridge.git_state(self.repo, clean=True, runtime=runtime)
            with self.assertRaises(bridge.Rejected) as caught:
                bridge.verify_index_bytes(self.repo, index, runtime=runtime)
        message = str(caught.exception)
        self.assertIn("Tracked files differ from the index. Preserve your changes first.", message)
        self.assertIn("(1 file: 'README.md')", message)

    def test_apply_rejects_stat_cached_unattributed_crlf_checkout_before_mutation(self):
        repo = self.directory / "apply-crlf-repo"
        repo.mkdir()
        text_files = {
            "AGENTS.md": b"Line 1\nLine 2\n",
            "README.md": b"Readme line 1\nReadme line 2\n",
        }
        binary_data = b"\x00\x01\n\xff"
        for path, data in text_files.items():
            put(repo, path, data)
        put(repo, "bin.dat", binary_data)

        def rgit(*args):
            return subprocess.check_output(
                ["git", "-C", str(repo), "-c", "user.name=Bridge Test",
                 "-c", "user.email=bridge@example.invalid", *QUIET, *args],
            )

        rgit("init", "-q", "--template=", "-b", "mission")
        rgit("config", "core.autocrlf", "false")
        rgit("add", "-A")
        rgit("commit", "-qm", "base")
        rgit("remote", "add", "origin", "https://example.invalid/repo.git")
        self.assertFalse((repo / ".gitattributes").exists())

        snap = self.directory / "apply-crlf-snap.zip"
        work = self.directory / "apply-crlf-work"
        mission_zip = self.directory / "apply-crlf-mission.zip"
        self.cli("snapshot", repo, snap)
        self.cli("unpack", snap, work)
        put(work, "README.md", b"Readme line 1\nReadme updated\n")
        self.cli("mission", snap, work, "Update README", mission_zip)

        for path in (*text_files, "bin.dat"):
            (repo / path).unlink()
        rgit("-c", "core.autocrlf=true", "checkout", "--", ".")
        older = time.time() - 10
        for path in (*text_files, "bin.dat"):
            os.utime(repo / path, (older, older))
        rgit("-c", "core.autocrlf=true", "status")
        self.assertEqual(rgit("-c", "core.autocrlf=true", "diff-files"), b"")

        before = tree(repo)
        with bridge.GitRuntime() as runtime:
            self.assertEqual(runtime.execute(("status", "--porcelain=v1", "-z"), cwd=repo).stdout, b"")
            with self.assertRaises(bridge.Rejected) as caught:
                bridge.apply(repo, mission_zip, operational=self.operational, runtime=runtime)
        message = str(caught.exception)
        self.assertIn("2 tracked files have CRLF line endings", message)
        self.assertIn("'AGENTS.md', 'README.md'", message)
        self.assertNotIn("bin.dat", message)
        self.assertEqual(tree(repo), before)
        self.assertFalse((repo / ".git" / "llm-bridge-recovery").exists())

    def test_mixed_crlf_and_content_mismatch_uses_generic_rejection(self):
        repo = self.directory / "mixed-repo"
        repo.mkdir()
        put(repo, "a.txt", b"alpha\nline2\n")
        put(repo, "b.txt", b"bravo\nline2\n")

        def rgit(*args):
            return subprocess.check_output(
                ["git", "-C", str(repo), "-c", "user.name=Bridge Test",
                 "-c", "user.email=bridge@example.invalid", *QUIET, *args],
            )

        rgit("init", "-q", "--template=", "-b", "mission")
        rgit("config", "core.autocrlf", "false")
        rgit("add", "-A")
        rgit("commit", "-qm", "base")
        rgit("remote", "add", "origin", "https://example.invalid/repo.git")

        (repo / "a.txt").unlink()
        rgit("-c", "core.autocrlf=true", "checkout", "--", "a.txt")
        self.assertIn(b"\r\n", (repo / "a.txt").read_bytes())
        older = time.time() - 10
        for name in ("a.txt", "b.txt"):
            os.utime(repo / name, (older, older))
        rgit("-c", "core.autocrlf=true", "status")

        b_path = repo / "b.txt"
        b_orig = b_path.read_bytes()
        b_stat = b_path.stat()
        b_mut = (b"X" if b_orig[0:1] != b"X" else b"Y") + b_orig[1:]
        self.assertEqual(len(b_mut), len(b_orig))
        b_path.write_bytes(b_mut)
        os.utime(b_path, ns=(b_stat.st_atime_ns, b_stat.st_mtime_ns))

        with bridge.GitRuntime() as runtime:
            _, index, _ = bridge.git_state(repo, clean=True, runtime=runtime)
            with self.assertRaises(bridge.Rejected) as caught:
                bridge.verify_index_bytes(repo, index, runtime=runtime)
        message = str(caught.exception)
        self.assertIn("Tracked files differ from the index. Preserve your changes first.", message)
        self.assertIn("(2 files: 'a.txt', 'b.txt')", message)
        self.assertNotIn("CRLF line endings", message)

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
                self.cli("mission", snap, work, "generated", out,
                         *(["--delete", "delete"] if number == 0 else []))
                self.cli("apply", self.repo, out)
                self.assertEqual(tree(self.repo), desired)
                self.git("add", "-A")
                self.git("commit", "-qm", "generated round")
                self.base = desired

    def test_work_provenance_and_explicit_deletion(self):
        self.cli("snapshot", self.repo, self.bundle)
        original_open = Path.open

        def interrupted_unpack(path, *args, **kwargs):
            if path == self.work / "bin":
                raise OSError("injected extraction failure")
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", interrupted_unpack), self.assertRaises(OSError):
            bridge.unpack(self.bundle, self.work)
        self.assertTrue((self.work / "a.txt").is_file())
        self.assertFalse(bridge.work_receipt(self.work).exists())
        self.cli("mission", self.bundle, self.work, "message", self.output, ok=False)
        self.work = self.directory / "fresh-work"
        bridge.unpack(self.bundle, self.work)
        (self.work / "delete").unlink()
        failure = self.cli("mission", self.bundle, self.work, "message", self.output, ok=False)
        self.assertIn("--delete", failure.stderr)
        self.assertFalse(self.output.exists())
        self.cli("mission", self.bundle, self.work, "message", self.output, "--delete", "delete")
        self.apply()
        self.assertEqual(tree(self.repo), {p: b for p, b in self.base.items() if p != "delete"})

    def test_intent_and_prediction_under_specialist_global_ignore(self):
        self.prepare()
        put(self.work, "needed.dat", b"\x00\r\n")
        put(self.work, "assets/reference.pyc", b"deliberate binary fixture")
        put(self.work, "__pycache__/scratch.pyc", b"disposable")
        global_rules = self.directory / "ignore-global"
        global_rules.write_text("*.dat\n", encoding="utf-8")
        config = self.directory / "gitconfig"
        config.write_text(f'[core]\nexcludesFile = "{global_rules.as_posix()}"\n', encoding="utf-8")
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}):
            result = self.cli("mission", self.bundle, self.work, "message", self.output,
                              "--include", "assets/reference.pyc", "--skip", "__pycache__/scratch.pyc")
        self.assertIn("__pycache__/scratch.pyc", result.stdout)
        expected_additions = {"needed.dat": b"\x00\r\n",
                              "assets/reference.pyc": b"deliberate binary fixture"}
        meta, payload = self.load_mission()
        self.assertEqual({(c["op"], c["path"]) for c in meta["changes"]},
                         {("A", p) for p in expected_additions})
        self.assertEqual(payload, {"files/" + p: b for p, b in expected_additions.items()})
        with zipfile.ZipFile(self.directory / "next-base.zip") as archive:
            prediction = {p[6:]: archive.read(p) for p in archive.namelist() if p.startswith("files/")}
        self.assertEqual(prediction, self.base | expected_additions)
        self.apply()
        self.assertEqual(tree(self.repo), self.base | expected_additions)

    def test_ignore_policy_change_uses_two_rounds(self):
        self.prepare()
        put(self.work, ".gitignore", b"")
        put(self.work, "build/needed", b"data")
        failure = self.cli("mission", self.bundle, self.work, "message", self.output,
                           "--include", "build/needed", ok=False)
        self.assertIn("own mission first", failure.stderr)
        self.assertFalse(self.output.exists())
        (self.work / "build/needed").unlink()
        self.make()
        self.apply()
        self.git("add", "-A")
        self.git("commit", "-qm", "Change ignore rules")
        folder = self.directory / "second"
        folder.mkdir()
        snap, work, out = (folder / f for f in ("snapshot.zip", "work", "mission.zip"))
        self.cli("snapshot", self.repo, snap)
        self.cli("unpack", snap, work)
        put(work, "build/needed", b"data")
        self.cli("mission", snap, work, "message", out, "--include", "build/needed")
        self.cli("apply", self.repo, out)
        self.assertEqual(tree(self.repo), self.base | {".gitignore": b"", "build/needed": b"data"})

    def test_verified_recovery_retries_cleanup(self):
        self.prepare()
        self.changes()
        self.make()
        save, rename = bridge.save_file, os.rename
        recovery = self.repo / ".git/llm-bridge-recovery"
        notices = []

        def locked_recovery(path, *args, **kwargs):
            if Path(path).name == recovery.name:
                raise PermissionError("test: cleanup blocked")
            return rename(path, *args, **kwargs)

        def fail_bin(path, *args, **kwargs):
            if path == self.repo / "bin":
                raise PermissionError("test: write blocked")
            return save(path, *args, **kwargs)

        with patch.object(os, "rename", locked_recovery):
            with patch.object(bridge, "save_file", side_effect=fail_bin):
                with self.assertRaises(bridge.ApplyFailed) as outcome:
                    bridge.apply(self.repo, self.output, operational=self.operational,
                                 notify=notices.append)
            self.assertTrue(outcome.exception.restored)
            self.assertIs(outcome.exception.readiness, bridge.Readiness.CLEANUP_PENDING)
            self.assertIn("Continuation CLEANUP_PENDING", str(outcome.exception))
            self.assertEqual((recovery / "verified").read_bytes(), b"1")
            self.assertTrue((recovery / "original.zip").is_file())
            with self.assertRaisesRegex(bridge.Rejected, "recovery is pending"):
                bridge.snapshot(self.repo, self.directory / "blocked.zip", notify=notices.append)
        self.assertEqual(tree(self.repo), self.base)
        self.assertTrue(any("cleanup is pending" in n for n in notices))
        bridge.snapshot(self.repo, self.directory / "recovered.zip")
        self.assertFalse(recovery.exists())
        self.apply()

    def test_crash_recovery_blocks_clean_capture(self):
        recovery = self.repo / ".git/llm-bridge-recovery"
        recovery.mkdir()
        put(recovery, "original.zip", b"private backup")
        put(self.repo, "a.txt", b"partial")
        self.git("add", "-A")
        self.git("commit", "-qm", "Simulated commit after interruption")
        self.assertEqual(self.git("status", "--porcelain"), "")
        with self.assertRaisesRegex(bridge.Rejected, "recovery is pending"):
            bridge.snapshot(self.repo, self.bundle)
        self.assertEqual((recovery / "original.zip").read_bytes(), b"private backup")
        self.assertFalse(self.bundle.exists())

    def test_preserve_edit_to_published_addition_during_rollback(self):
        self.prepare()
        self.changes()
        put(self.work, "added.txt", b"mission")
        self.make()
        actual_save = bridge.save_file

        def competing_edit(path, *args, **kwargs):
            if path == self.repo / "bin":
                put(self.repo, "added.txt", b"owner")
                raise PermissionError("test: locked")
            return actual_save(path, *args, **kwargs)

        with patch.object(bridge, "save_file", side_effect=competing_edit):
            with self.assertRaises(bridge.ApplyFailed) as outcome:
                self.apply()
        self.assertFalse(outcome.exception.restored)
        self.assertEqual(tree(self.repo), self.base | {"added.txt": b"owner"})

    @unittest.skipIf(os.name == "nt", "requires POSIX executable mode")
    def test_preserve_external_mode_change_during_rollback(self):
        self.prepare()
        self.changes()
        self.make()
        actual_save = bridge.save_file

        def competing_edit(path, *args, **kwargs):
            if path == self.repo / "bin":
                (self.repo / "a.txt").chmod(0o755)
                raise PermissionError("test: locked")
            return actual_save(path, *args, **kwargs)

        with patch.object(bridge, "save_file", side_effect=competing_edit):
            with self.assertRaises(bridge.ApplyFailed) as outcome:
                self.apply()
        self.assertFalse(outcome.exception.restored)
        self.assertEqual(stat.S_IMODE((self.repo / "a.txt").stat().st_mode), 0o755)

    def test_git_noop_and_mixed_mission_restore_all_changes(self):
        def blob(ref):
            return subprocess.check_output(["git", "-C", str(self.repo), "cat-file", "blob", ref])

        put(self.repo, ".gitattributes", b"README.md text eol=crlf\n")
        self.git("add", ".gitattributes")
        self.git("commit", "-qm", "CRLF checkout policy")
        (self.repo / "README.md").unlink()
        self.git("restore", "README.md")
        self.assertEqual(blob("HEAD:README.md"), b"Verify with Python unittest.\n")
        self.assertEqual((self.repo / "README.md").read_bytes(), b"Verify with Python unittest.\r\n")
        before = tree(self.repo)
        index = (self.repo / ".git/index").read_bytes()
        head = self.git("rev-parse", "HEAD")
        self.prepare()

        for mixed in (False, True):
            with self.subTest(mixed=mixed):
                put(self.work, "README.md", b"Verify with Python unittest.\n")
                if mixed:
                    put(self.work, "bin", b"\xffvalid\n")
                self.make()
                meta, payload = self.load_mission()
                intended = {"files/README.md": b"Verify with Python unittest.\n"}
                if mixed:
                    intended["files/bin"] = b"\xffvalid\n"
                self.assertEqual(payload, intended)
                self.assertEqual({(c["op"], "files/" + c["path"]) for c in meta["changes"]},
                                 {("M", name) for name in intended})
                result = self.cli("apply", self.repo, self.output, ok=False)
                self.assertEqual(result.returncode, 5)
                self.assertIn("would record no change for 'README.md'", result.stderr)
                self.assertEqual(tree(self.repo), before)
                self.assertEqual((self.repo / ".git/index").read_bytes(), index)
                self.assertEqual(self.git("rev-parse", "HEAD"), head)
                self.assertFalse((self.repo / ".git/llm-bridge-recovery").exists())
                self.output.unlink()
                (self.directory / "next-base.zip").unlink()

        # A real content change under the same policy remains recordable.
        put(self.work, "README.md", b"A new check.\r\n")
        self.make()
        self.cli("apply", self.repo, self.output)
        self.assertEqual((self.repo / "README.md").read_bytes(), b"A new check.\r\n")
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)
        self.git("add", "-A")
        self.assertEqual(blob(":README.md"), b"A new check.\n")
        self.git("commit", "-qm", "New check")
        self.assertEqual(blob("HEAD:README.md"), b"A new check.\n")
        checkout = self.directory / "fresh"
        self.git("clone", "--no-local", ".", str(checkout))
        self.assertEqual((checkout / "README.md").read_bytes(), b"A new check.\r\n")
        fresh = self.directory / "fresh.zip"
        self.cli("snapshot", self.repo, fresh)
        meta, files = bridge.load_snapshot(fresh)
        self.assertEqual(meta["head"], self.git("rev-parse", "HEAD").strip())
        self.assertEqual(files["README.md"], (checkout / "README.md").read_bytes())

    def test_applied_cleanup_pending_exits_nonzero_until_retired(self):
        self.prepare()
        expected = self.changes()
        self.make()
        recovery = self.repo / ".git/llm-bridge-recovery"
        rename = os.rename

        def lock_recovery(path, *args, **kwargs):
            if Path(path).name == recovery.name:
                raise PermissionError("test: active backup is held")
            return rename(path, *args, **kwargs)

        with patch.object(os, "rename", lock_recovery), patch.object(
            sys, "argv", ["bridge.py", "apply", str(self.repo), str(self.output)]
        ), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            code = bridge.main()
        self.assertEqual(code, 6)
        self.assertIn("Applied and verified", out.getvalue())
        self.assertIn("CLEANUP_PENDING", out.getvalue())
        self.assertNotIn("Suggested commit message", out.getvalue())
        self.assertEqual((recovery / "verified").read_bytes(), b"1")
        self.assertEqual(tree(self.repo), expected)
        fresh = self.directory / "fresh.zip"
        with self.assertRaisesRegex(bridge.Rejected, "uncommitted changes"):
            bridge.snapshot(self.repo, fresh)
        self.assertFalse(recovery.exists())
        self.assertFalse(fresh.exists())
        self.git("add", "-A")
        self.git("commit", "-qm", "Resume after cleanup")
        bridge.snapshot(self.repo, fresh)
        self.assertEqual(bridge.load_snapshot(fresh)[1], expected)

    def test_retired_backup_does_not_block_continuation(self):
        self.prepare()
        expected = self.changes()
        self.make()
        notices = []
        rmtree = bridge.shutil.rmtree

        def lock_retired(path, *args, **kwargs):
            if Path(path).name.startswith("llm-bridge-finished-"):
                raise PermissionError("test: retired backup is held")
            return rmtree(path, *args, **kwargs)

        with patch.object(bridge.shutil, "rmtree", side_effect=lock_retired):
            result = bridge.apply(self.repo, self.output, operational=self.operational,
                                  notify=notices.append)
        self.assertIs(result.readiness, bridge.Readiness.READY)
        self.assertEqual(result.commit_message, "Round")
        self.assertEqual(tree(self.repo), expected)
        self.assertFalse((self.repo / ".git/llm-bridge-recovery").exists())
        retired, = (self.repo / ".git").glob("llm-bridge-finished-*")
        self.assertTrue((retired / "original.zip").is_file())
        self.assertTrue(any("private backup" in notice for notice in notices))
        self.git("add", "-A")
        self.git("commit", "-qm", "Continue with retired backup")
        bridge.snapshot(self.repo, self.directory / "fresh.zip")

    def test_marker_failure_applies_bytes_and_blocks_continuation(self):
        self.prepare()
        expected = self.changes()
        self.make()
        before_index = (self.repo / ".git/index").read_bytes()
        recovery = self.repo / ".git/llm-bridge-recovery"
        replace = Path.replace

        def fail_marker(path, target):
            if target == recovery / "verified":
                raise PermissionError(13, "injected marker publication failure")
            return replace(path, target)

        with patch.object(Path, "replace", fail_marker), patch.object(
            sys, "argv", ["bridge.py", "apply", str(self.repo), str(self.output)]
        ), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = bridge.main()
        self.assertEqual(tree(self.repo), expected)
        self.assertEqual((self.repo / ".git/index").read_bytes(), before_index)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.head)
        self.assertTrue((recovery / "original.zip").is_file())
        self.assertFalse((recovery / "verified").exists())
        self.assertEqual((recovery / "verified.tmp").read_bytes(), b"1")
        self.assertEqual(code, 6, out.getvalue() + err.getvalue())
        self.assertIn("REVIEW_REQUIRED", out.getvalue())
        self.assertIn("before committing or retrying", out.getvalue())
        self.assertNotIn("Suggested commit message", out.getvalue())
        self.cli("apply", self.repo, self.output, ok=False)
        self.cli("snapshot", self.repo, self.directory / "blocked.zip", ok=False)
        self.assertEqual(tree(self.repo), expected)

    def test_safecrlf_and_actual_commit_oracle(self):
        self.prepare()
        put(self.work, "new.txt", b"new line\n")
        self.make()
        self.git("config", "core.autocrlf", "true")
        self.git("config", "core.safecrlf", "true")
        # Make pre-existing CRLF blobs explicitly binary under the Owner's config.
        attributes = self.repo / ".git/info/attributes"
        attributes.parent.mkdir(exist_ok=True)
        attributes.write_text("a.txt -text\nbin -text\n", encoding="utf-8")

        with bridge.GitRuntime() as runtime:
            bridge.apply(self.repo, self.output, operational=self.operational, runtime=runtime)
            object_records = [record for record in runtime.operation_records
                              if record.profile_id == "git-operation-object-write-v1"]
            self.assertTrue(object_records)
            record = object_records[-1]
            autocrlf = [entry.value for entry in record.effective_configuration
                        if entry.key.lower() == "core.autocrlf" and entry.scope == "command"]
            eol = [entry.value for entry in record.effective_configuration
                   if entry.key.lower() == "core.eol" and entry.scope == "command"]
            safecrlf = [entry.value for entry in record.effective_configuration
                        if entry.key.lower() == "core.safecrlf" and entry.scope == "command"]
            self.assertEqual(autocrlf, ["false"])
            self.assertEqual(eol, ["lf"])
            self.assertEqual(safecrlf, ["false"])

        # Bridge wrote the exact mission bytes; it did not apply the Owner's
        # local autocrlf transformation or mutate the Git index.
        self.assertEqual((self.repo / "new.txt").read_bytes(), b"new line\n")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")

        # Owner Git remains free to use its own checkout policy after Apply.
        self.git("config", "core.autocrlf", "false")
        self.git("config", "core.safecrlf", "false")
        self.git("add", "--", "new.txt")
        self.git("commit", "-qm", "Accept new text")
        self.assertEqual(self.git("show", "HEAD:new.txt"), "new line\n")
        self.git("config", "core.autocrlf", "true")
        (self.repo / "new.txt").unlink()
        self.git("restore", "new.txt")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual((self.repo / "new.txt").read_bytes(), b"new line\r\n")

    def test_apply_runtime_rejects_planned_filter_before_repository_mutation(self):
        self.prepare()
        self.changes()
        put(self.work, ".gitattributes", b"*.txt filter=blocked\n")
        self.make()
        before = tree(self.repo)
        with bridge.GitRuntime() as runtime:
            with self.assertRaisesRegex(bridge.Rejected, "content filter") as caught:
                bridge.apply(self.repo, self.output, operational=self.operational, runtime=runtime)
        self.assertIn("operation_id=", str(caught.exception))
        self.assertIn("failure_kind=content-filter", str(caught.exception))
        self.assertEqual(tree(self.repo), before)
        self.assertFalse((self.repo / ".gitattributes").exists())

    def test_external_filter_blocks_unrecordable_payload(self):
        self.prepare()
        attributes = self.repo / ".git/info/attributes"
        attributes.parent.mkdir(exist_ok=True)
        attributes.write_text("new.txt filter=bridge-test\n", encoding="utf-8")
        self.git("config", "filter.bridge-test.clean", "false")
        self.git("config", "filter.bridge-test.required", "true")
        put(self.work, "new.txt", b"content")
        self.make()
        with self.assertRaisesRegex(
                bridge.Rejected,
                "Forbidden repository Git configuration detected: filter.bridge-test.clean") as outcome:
            self.apply()
        self.assertIn("filter.bridge-test.required", str(outcome.exception))
        self.assertEqual(tree(self.repo), self.base)
        self.assertFalse((self.repo / ".git" / "llm-bridge-recovery").exists())

    def test_archive_writer_reader_limits(self):
        data = {"فارسی/test": b"test"}
        meta = dict(version=3, repo="repo", branch="mission", head=self.head,
                    origin="https://example.invalid/repo.git", hashes={p: sha(b) for p, b in data.items()})
        boundary = len(bridge.encode(meta)) + len(data["فارسی/test"])
        with patch.object(bridge, "LIMIT", boundary):
            bridge.write_archive(self.bundle, "snapshot.json", meta, data)
            self.assertEqual(bridge.load_snapshot(self.bundle), (meta, data))
        with patch.object(bridge, "LIMIT", boundary - 1):
            with self.assertRaises(bridge.Rejected):
                bridge.load_snapshot(self.bundle)
            with self.assertRaises(bridge.Rejected):
                bridge.write_archive(self.output, "snapshot.json", meta, data)
        self.assertFalse(self.output.exists())

    def test_snapshot_public_api_uses_controlled_runtime_by_default(self):
        self.git("config", "filter.default-runtime.clean", "false")
        with self.assertRaisesRegex(
                bridge.Rejected,
                "Forbidden repository Git configuration detected: filter.default-runtime.clean"):
            bridge.snapshot(self.repo, self.bundle)
        self.assertFalse(self.bundle.exists())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_handoff_preserves_protocol_and_specialist_materials(self):
        manifest_output = self.directory / "handoff.zip"
        bridge.capture_handoff(self.repo, manifest_output)
        with zipfile.ZipFile(manifest_output) as archive:
            self.assertEqual(set(archive.namelist()), {"snapshot.zip", "bridge.py", "git_runtime.py", "SPECIALIST.md"})
            self.assertEqual(archive.read("bridge.py"), Path(bridge.__file__).read_bytes())
            self.assertEqual(archive.read("git_runtime.py"), Path(bridge.__file__).with_name("git_runtime.py").read_bytes())
            self.assertIn(b"AGENTS.md", archive.read("SPECIALIST.md"))
            self.bundle.write_bytes(archive.read("snapshot.zip"))
        meta, files = bridge.load_snapshot(self.bundle)
        self.assertEqual(meta["head"], self.head)
        self.assertEqual(files, self.base)
        self.assertEqual(tree(self.repo), self.base)
        with self.assertRaises(FileExistsError):
            bridge.capture_handoff(self.repo, manifest_output)

    def test_cache_decision_cannot_silently_discard_intent(self):
        self.prepare()
        put(self.work, "a.txt", b"unrelated edit")
        put(self.work, "binary/reference.pyc", b"required")
        put(self.work, "__pycache__/temporary.pyc", b"disposable")
        result = self.cli("mission", self.bundle, self.work, "message", self.output, ok=False)
        self.assertIn("binary/reference.pyc", result.stderr)
        self.assertIn("__pycache__/temporary.pyc", result.stderr)
        self.assertFalse(self.output.exists())
        self.assertFalse((self.directory / "next-base.zip").exists())
        self.cli("mission", self.bundle, self.work, "message", self.output,
                 "--include", "binary/reference.pyc", "--skip", "__pycache__/temporary.pyc")
        self.apply()
        self.assertEqual(tree(self.repo), self.base | {"a.txt": b"unrelated edit",
                                                      "binary/reference.pyc": b"required"})

    def test_ignored_environment_link_is_skipped_without_traversal(self):
        put(self.repo, ".gitignore", b"build/\n.venv/\n")
        self.git("add", ".gitignore")
        self.git("commit", "-qm", "Ignore local test environment")
        self.prepare()
        put(self.work, "a.txt", b"changed")
        environment = self.work / ".venv"
        environment.mkdir()
        outside = self.directory / "outside"
        put(outside, "private.txt", b"must stay outside")
        link = environment / "linked"
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                           check=True, capture_output=True)
            self.addCleanup(os.rmdir, link)
        else:
            link.symlink_to(outside, target_is_directory=True)
        self.make()
        _, entries = self.load_mission()
        self.assertEqual(entries, {"files/a.txt": b"changed"})
        self.assertEqual((outside / "private.txt").read_bytes(), b"must stay outside")
        self.output.unlink()
        (self.directory / "next-base.zip").unlink()
        put(self.work, ".gitignore", b"build/\n")
        result = self.cli("mission", self.bundle, self.work, "message", self.output, ok=False)
        self.assertIn("Linked or special filesystem entry", result.stderr)
        self.assertFalse(self.output.exists())

    def test_diagnostics_preserve_cause_and_os_code_without_secrets(self):
        try:
            try:
                raise PermissionError(13, "private-secret-detail", "private-secret-path")
            except PermissionError as cause:
                raise RuntimeError("private-secret-context") from cause
        except RuntimeError as error:
            report = bridge.diagnostic(error)
        self.assertIn("RuntimeError", report)
        self.assertIn("PermissionError errno=13", report)
        self.assertNotIn("private-secret", report)

    def test_runtime_git_failure_keeps_owner_mapping_and_safe_correlation(self):
        self.prepare()
        self.git("remote", "remove", "origin")
        with bridge.GitRuntime() as runtime:
            with self.assertRaises(bridge.Rejected) as caught:
                bridge.git(self.repo, "remote", "get-url", "origin", runtime=runtime)
        detail = bridge.failure_detail(caught.exception)
        self.assertIn("origin remote", detail)
        self.assertIn("operation_id=", detail)
        self.assertIn("failure_kind=missing-origin", detail)
        self.assertIn("git_runtime.py:execute:", detail)
        self.assertNotIn("No such remote", detail)
        self.assertNotIn("stderr", detail.lower())

    def test_detached_head_runtime_error_maps_to_owner_guidance(self):
        self.git("checkout", "--detach", "HEAD")
        with bridge.GitRuntime() as runtime:
            with self.assertRaises(bridge.Rejected) as caught:
                bridge.git(self.repo, "symbolic-ref", "--short", "HEAD", runtime=runtime)
        self.assertIn("named mission branch", str(caught.exception))
        self.assertIn("operation_id=", str(caught.exception))
        self.assertIn("failure_kind=detached-head", str(caught.exception))

    def test_ignored_creates_controlled_runtime_when_not_injected(self):
        self.prepare()
        (self.repo / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
        self.assertEqual(
            bridge.ignored(self.repo, ["ignored.txt", "tracked.txt"], work=self.repo),
            {"ignored.txt"},
        )

    def test_reader_writer_share_entry_and_metadata_boundaries(self):
        content = {"فارسی/empty": b"", "blob": b"\x00\xff"}
        meta = dict(version=3, repo="repo", branch="mission", head=self.head,
                    origin="https://example.invalid/repo.git", hashes={p: sha(b) for p, b in content.items()})
        metadata_size = len(bridge.encode(meta))
        with patch.object(bridge, "MAX_FILES", 2), patch.object(bridge, "MAX_METADATA", metadata_size):
            bridge.write_archive(self.bundle, "snapshot.json", meta, content)
            self.assertEqual(bridge.load_snapshot(self.bundle), (meta, content))
        for setting, lower_limit in (("MAX_FILES", 1), ("MAX_METADATA", metadata_size - 1)):
            with patch.object(bridge, setting, lower_limit):
                with self.assertRaises(bridge.Rejected):
                    bridge.load_snapshot(self.bundle)
                with self.assertRaises(bridge.Rejected):
                    bridge.write_archive(self.output, "snapshot.json", meta, content)
            self.assertFalse(self.output.exists())

    def test_backup_overhead_does_not_reduce_exchange_limit(self):
        big = b"x" * 8192
        put(self.repo, "large.dat", big)
        self.git("add", "large.dat")
        self.git("commit", "-qm", "large base")
        self.prepare()
        meta, files = bridge.load_snapshot(self.bundle)
        limit = len(bridge.encode(meta)) + sum(map(len, files.values()))
        (self.work / "large.dat").unlink()
        for path in self.base:
            if path != ".gitignore":
                put(self.work, path, b"smaller")
        with patch.object(bridge, "LIMIT", limit):
            bridge.mission(self.bundle, self.work, "reduce", self.output, delete=["large.dat"])
            self.apply()
        self.assertFalse((self.repo / "large.dat").exists())
        self.assertEqual((self.repo / "bin").read_bytes(), b"smaller")

    @unittest.skipUnless(os.environ.get("BRIDGE_TEST_TK") == "1", "requires a Tk display")
    def test_owner_gui_distinguishes_candidates_and_opens_them(self):
        import tkinter as tk
        import app

        self.git("branch", "-m", "main")
        self.prepare()
        self.changes()
        self.make()
        window = tk.Tk()
        self.addCleanup(window.destroy)
        interface = app.App(window)
        self.assertNotIn("dedicated", interface.report.get("1.0", "end"))
        self.assertEqual([str(b.cget("text")) for b in interface.buttons],
                         ["Select repository", "Sync repository", "Capture for specialist",
                          "Apply mission", "Prepare Patch Candidate", "Recover Candidates",
                          "Check Snapshot", "Run Exchange"])
        interface.repo = self.repo

        def finish():
            deadline = time.monotonic() + 120
            while interface.busy and time.monotonic() < deadline:
                window.update()
                time.sleep(0.02)
            window.update()
            self.assertFalse(interface.busy)
            return interface.report.get("1.0", "end")

        opened = []
        with patch.dict(os.environ, {"LLM_BRIDGE_STATE_DIR": str(self.directory / "state")}), \
                patch.object(app.filedialog, "askopenfilename", return_value=str(self.output)), \
                patch.object(bridge, "open_folder", opened.append):
            interface.receive()
            report = finish()
            self.assertIn("Mission Candidate ready for your review", report)
            self.assertIn("Suggested commit message", report)
            self.assertTrue(interface.open_candidate.instate(["!disabled"]))
            interface.open_candidate.invoke()
            report = finish()
            self.assertIn("OWNER_OWNED", report)
            self.assertTrue(interface.copy_commit.instate(["!disabled"]))
            self.assertEqual(len(opened), 1)
            interface.patch()
            report = finish()
            self.assertIn("Patch Candidate handed off", report)
            self.assertIn("receipt VALID", report)
            interface.recover()
            report = finish()
            self.assertEqual(report.count("OWNER_OWNED"), 2)
            self.assertTrue(interface.open_candidate.instate(["disabled"]))
            self.git("commit", "--allow-empty", "-qm", "newer")
            interface.receive()
            self.assertIn("Rejected: ", finish())
            self.assertTrue(interface.open_candidate.instate(["disabled"]))
        self.assertEqual(tree(self.repo), self.base)

    @unittest.skipUnless(os.environ.get("BRIDGE_TEST_TK") == "1", "requires a Tk display")
    def test_owner_gui_report_and_output_identity(self):
        import tkinter as tk
        import app

        window = tk.Tk()
        self.addCleanup(window.destroy)
        interface = app.App(window)

        def finish():
            deadline = time.monotonic() + 30
            while interface.busy and time.monotonic() < deadline:
                window.update()
                time.sleep(0.02)
            self.assertFalse(interface.busy)
            return interface.report.get("1.0", "end")

        with patch.object(app.filedialog, "askdirectory", return_value=str(self.repo)):
            interface.select()
        with patch.object(app.filedialog, "asksaveasfilename", return_value=str(self.bundle)):
            interface.capture()
        self.assertIn(self.head, finish())
        self.assertTrue(interface.folder.instate(["!disabled"]))
        with zipfile.ZipFile(self.bundle) as handoff:
            self.assertEqual(set(handoff.namelist()), {"bridge.py", "git_runtime.py", "SPECIALIST.md", "snapshot.zip"})
            inner = self.directory / "snapshot.zip"
            inner.write_bytes(handoff.read("snapshot.zip"))
        self.bundle = inner
        bridge.unpack(inner, self.work)
        self.changes()
        self.make()

        save = bridge.save_file

        def denied(path, *args, **kwargs):
            if path.name == "bin":
                raise PermissionError(13, "secret-message", "secret-path")
            return save(path, *args, **kwargs)

        with patch.object(bridge, "save_file", side_effect=denied):
            with patch.object(app.filedialog, "askopenfilename", return_value=str(self.output)):
                interface.receive()
            report = finish()
        self.assertIn("ROLLED_BACK", report)
        self.assertIn("PermissionError errno=13", report)
        self.assertIn("bridge.py:apply_changes:", report)
        self.assertIn(self.head, report)
        self.assertNotIn("secret-", report)
        self.assertEqual(tree(self.repo), self.base)
        interface.copy.invoke()
        self.assertIn("PermissionError errno=13", window.clipboard_get())

        rename = os.rename

        def held_recovery(path, *args, **kwargs):
            if Path(path).name == "llm-bridge-recovery":
                raise PermissionError("test: temporarily held recovery")
            return rename(path, *args, **kwargs)

        with patch.object(os, "rename", held_recovery):
            with patch.object(app.filedialog, "askopenfilename", return_value=str(self.output)):
                interface.receive()
            report = finish()
        self.assertIn("cleanup is pending", report)
        self.assertIn("Applied and verified", report)
        self.assertIn(self.head, report)
        self.assertIn("D delete", report)
        interface.copy.invoke()
        self.assertIn("cleanup is pending", window.clipboard_get())
        self.assertIn("CLEANUP_PENDING", window.clipboard_get())
        self.assertTrue(interface.copy_commit.instate(["disabled"]))
        self.assertIsNone(interface.output)

        # Once the active slot can be retired, the regular dirty-tree check
        # tells the Owner to review and commit before capturing again.
        with patch.object(app.filedialog, "asksaveasfilename",
                          return_value=str(self.directory / "cleanup.zip")):
            interface.capture()
        self.assertIn("uncommitted changes", finish())
        self.assertFalse((self.repo / ".git/llm-bridge-recovery").exists())

        self.git("add", "-A")
        self.git("commit", "-qm", "First round")
        second = self.directory / "second"
        second.mkdir()
        snap, work, output = (second / name for name in ("snapshot.zip", "work", "mission.zip"))
        bridge.snapshot(self.repo, snap)
        bridge.unpack(snap, work)
        put(work, "bin", b"second round")
        bridge.mission(snap, work, "Second round", output)
        replace = Path.replace

        def marker_denied(path, target):
            if target.name == "verified":
                raise PermissionError("test: marker publication denied")
            return replace(path, target)

        with patch.object(Path, "replace", marker_denied):
            with patch.object(app.filedialog, "askopenfilename", return_value=str(output)):
                interface.receive()
            report = finish()
        self.assertIn("Applied and verified", report)
        self.assertIn("REVIEW_REQUIRED", report)
        interface.copy.invoke()
        self.assertIn("before committing or retrying", window.clipboard_get())
        self.assertTrue(interface.copy_commit.instate(["disabled"]))
        self.assertEqual((self.repo / "bin").read_bytes(), b"second round")

        other = self.directory / "another"
        other.mkdir()
        with patch.object(app.filedialog, "askdirectory", return_value=str(other)):
            interface.select()
        with patch.object(app.filedialog, "asksaveasfilename",
                          return_value=str(self.directory / "failed.zip")):
            interface.capture()
        self.assertIn("Capture rejected for another", finish())
        self.assertTrue(interface.folder.instate(["disabled"]))
        self.assertIsNone(interface.output)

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
