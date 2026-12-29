"""Release identity, integrity, and failure tests using disposable Git commits."""
import ast
import hashlib
import importlib.util
import re
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_package", ROOT / "scripts/release_package.py")
release_package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_package)


class ReleasePackage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name).resolve()
        self.repo = self.directory / "fixture"
        self.repo.mkdir()
        for name in ("Launch.cmd", "app.py", "bridge.py", "git_runtime.py", "filesystem.py",
                     "journal_store.py", "candidate_registry.py", "linux_runtime.py",
                     "windows_runtime.py", "git_metadata.py", "source_snapshot.py", "verification.py",
                     "mission_candidate.py", "patch_candidate.py", "stage_package.py", "stage_lifecycle.py",
                     "exchange.py", "github_cli.py", "ci_result.py", "pyproject.toml", "uv.lock",
                     ".python-version", "README.md", "SPECIALIST.md", "QUICK_GUIDE.html", "LICENSE", "SOURCE.txt",
                     "CHANGELOG.md", "RELEASE_NOTES.md"):
            data = subprocess.check_output(["git", "cat-file", "blob", f"HEAD:{name}"], cwd=ROOT)
            (self.repo / name).write_bytes(data)
        self.git("init", "--quiet", "--template=")
        self.git("config", "core.autocrlf", "false")
        self.set_version("0.9.17")
        self.commit = self.save("Future release fixture")
        override = patch.object(release_package, "ROOT", self.repo)
        override.start()
        self.addCleanup(override.stop)
        self.output = self.directory / "dist"
        self.runtime = release_package.GitRuntime()
        self.addCleanup(self.runtime.close)

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "-c", "user.name=Release QA",
             "-c", "user.email=release@example.invalid", *args],
        ).decode().strip()

    def save(self, message):
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def set_version(self, value):
        for name in ("bridge.py", "pyproject.toml", "uv.lock", "README.md"):
            path = self.repo / name
            text = path.read_text(encoding="utf-8")
            text = re.sub(r'(?m)^(VERSION = "|version = "|# LLM Bridge v)0\.\d+\.\d+',
                          rf'\g<1>{value}', text)
            path.write_bytes(text.encode("utf-8"))
        changelog = self.repo / "CHANGELOG.md"
        text = changelog.read_text(encoding="utf-8")
        text = re.sub(r"(?m)^(## \[)\d+\.\d+\.\d+(\])",
                      rf"\g<1>{value}\g<2>", text, count=1)
        changelog.write_text(text, encoding="utf-8")
        notes = self.repo / "RELEASE_NOTES.md"
        text = notes.read_text(encoding="utf-8")
        text = re.sub(r"(?m)^(# LLM Bridge v)\d+\.\d+\.\d+(\s*)$",
                      rf"\g<1>{value}\g<2>", text, count=1)
        notes.write_text(text, encoding="utf-8")

    @staticmethod
    def checksum(archive):
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.with_name("SHA256SUMS.txt").write_bytes(f"{digest}  {archive.name}\n".encode())

    def build(self):
        release_package.build("v0.9.17", self.commit, self.output, runtime=self.runtime)
        return self.output / "LLM-Bridge-v0.9.17-Windows.zip"

    def verify(self, path, error=None):
        result = subprocess.run(
            [sys.executable, str(ROOT / "tests/qualify_delivery.py"), str(path), self.commit,
             "--operational"], cwd=self.repo, capture_output=True, text=True, encoding="utf-8",
        )
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(error, result.stderr)

    def test_current_version_mirrors_are_converged(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        version = project["version"]
        lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        bridge_source = (ROOT / "bridge.py").read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        release_notes = (ROOT / "RELEASE_NOTES.md").read_text(encoding="utf-8")
        project_packages = [p for p in lock["package"]
                            if p.get("name") == project["name"] and p.get("source") == {"virtual": "."}]
        self.assertRegex(version, r"\\A\\d+\\.\\d+\\.\\d+\\Z")
        self.assertEqual(len(project_packages), 1)
        self.assertEqual(project_packages[0]["version"], version)
        self.assertIn(f'VERSION = "{version}"', bridge_source)
        self.assertTrue(readme.startswith(f"# LLM Bridge v{version}" + chr(10)))
        self.assertTrue(any(line.startswith(f"## [{version}]") for line in changelog.splitlines()))
        self.assertTrue(release_notes.startswith(f"# LLM Bridge v{version}" + chr(10)))

    def test_check_version_rejects_misaligned_version_documents(self):
        self.set_version("0.9.17")
        source = {
            name: (self.repo / name).read_bytes()
            for name in (
                "pyproject.toml", "bridge.py", "README.md", "uv.lock",
                "CHANGELOG.md", "RELEASE_NOTES.md",
            )
        }
        release_package.check_version("0.9.17", source)
        bad_changelog = dict(source)
        bad_changelog["CHANGELOG.md"] = source["CHANGELOG.md"].replace(
            b"## [0.9.17]", b"## [0.9.18]", 1
        )
        with self.assertRaisesRegex(ValueError, "CHANGELOG.md version mismatch"):
            release_package.check_version("0.9.17", bad_changelog)
        bad_notes = dict(source)
        bad_notes["RELEASE_NOTES.md"] = source["RELEASE_NOTES.md"].replace(
            b"# LLM Bridge v0.9.17", b"# LLM Bridge v0.9.18", 1
        )
        with self.assertRaisesRegex(ValueError, "RELEASE_NOTES.md version mismatch"):
            release_package.check_version("0.9.17", bad_notes)

    def test_release_package_uses_only_the_scoped_runtime_profile(self):
        archive = self.build()
        self.assertTrue(archive.is_file())
        self.assertTrue(self.runtime.operation_records)
        self.assertEqual(
            {record.profile_id for record in self.runtime.operation_records},
            {"git-operation-release-read-v1"},
        )
        self.assertTrue(all(record.repository_context is not None
                            and record.repository_context.work_tree == self.repo
                            for record in self.runtime.operation_records))
        self.assertTrue(all(record.effective_configuration
                            for record in self.runtime.operation_records))
        self.assertGreaterEqual(len(self.runtime.operation_records), len(release_package.CONTENTS) + 2)

    def test_future_version_and_dirty_checkout_identity(self):
        self.set_version("0.9.18")
        with self.assertRaisesRegex(ValueError, "Tag does not match committed version"):
            release_package.build("v0.9.18", self.commit, self.output)
        archive = self.build()
        self.verify(archive)
        with zipfile.ZipFile(archive) as package:
            self.assertEqual(package.read("LLM-Bridge-v0.9.17/SOURCE.txt"),
                             (self.commit + "\n").encode())
            self.assertIn(b'VERSION = "0.9.17"', package.read("LLM-Bridge-v0.9.17/bridge.py"))
        expected = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.assertEqual((self.output / "SHA256SUMS.txt").read_bytes(),
                         f"{expected}  {archive.name}\n".encode())

    def test_existing_wrong_commit_and_version_mirrors(self):
        self.git("commit", "--allow-empty", "-qm", "Second commit with the same tree")
        with self.assertRaisesRegex(ValueError, "Checkout commit mismatch"):
            self.build()
        self.commit = self.git("rev-parse", "HEAD")
        path = self.repo / "bridge.py"
        original = path.read_bytes()
        path.write_bytes(original.replace(b'VERSION = "0.9.17"', b'VERSION = "0.9.18"'))
        self.commit = self.save("Wrong bridge mirror")
        with self.assertRaisesRegex(ValueError, "bridge.py version mismatch"):
            self.build()
        path.write_bytes(original)
        lock = self.repo / "uv.lock"
        lock.write_bytes(lock.read_bytes().replace(b'version = "0.9.17"', b'version = "0.9.18"')
                         + b'\n[[package]]\nname = "unrelated"\nversion = "0.9.17"\n')
        self.commit = self.save("Wrong lock mirror with unrelated version match")
        with self.assertRaisesRegex(ValueError, "uv.lock project version mismatch"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_zip_bytes_structure_checksum_and_renamed_control(self):
        archive = self.build()
        self.verify(archive)
        copied = self.directory / "copy"
        copied.mkdir()
        renamed = copied / "chosen-local-name.zip"
        renamed.write_bytes(archive.read_bytes())
        self.checksum(renamed)
        self.verify(renamed)
        (copied / "SHA256SUMS.txt").write_text(f"{'0' * 64}  {renamed.name}\n", encoding="ascii")
        self.verify(renamed, "SHA256SUMS.txt does not match")
        with zipfile.ZipFile(archive) as original:
            entries = [(member.filename, original.read(member)) for member in original.infolist()]
        with zipfile.ZipFile(renamed, "w") as alternate:
            alternate.writestr("safe extracted folder/empty/", b"")
            for name, data in entries:
                alternate.writestr("safe extracted folder/" + name.split("/", 1)[1], data)
        self.checksum(renamed)
        self.verify(renamed)
        for case, reason in (
            ("content", "ZIP content differs from Git: bridge.py"),
            ("dot", "Unexpected archive path"),
            ("symlink", "Unsupported archive metadata"),
            ("reserved", "Unexpected archive path"),
            ("source", "ZIP content differs from Git: SOURCE.txt"),
        ):
            with self.subTest(case=case):
                bad = renamed if case == "content" else copied / archive.name
                with zipfile.ZipFile(bad, "w") as mutated:
                    for name, data in entries:
                        if case == "reserved":
                            name = "NUL/" + name.split("/", 1)[1]
                        if name.endswith("/bridge.py"):
                            if case == "content":
                                data = b"wrong bytes"
                            elif case == "dot":
                                name = name.replace("/bridge.py", "/./bridge.py")
                            elif case == "symlink":
                                name = zipfile.ZipInfo(name)
                                name.create_system = 3
                                name.external_attr = (stat.S_IFLNK | 0o777) << 16
                        if case == "source" and name.endswith("/SOURCE.txt"):
                            data = b"0" * 40 + b"\n"
                        mutated.writestr(name, data)
                self.checksum(bad)
                self.verify(bad, reason)

    def test_package_has_every_imported_module_and_nothing_private(self):
        """Compare with the real import graph, so a new module cannot be forgotten."""
        committed = set(subprocess.check_output(
            ["git", "ls-tree", "--name-only", "HEAD"], cwd=ROOT, text=True).split())
        needed, pending = set(), ["app.py"]
        while pending:
            name = pending.pop()
            if name in needed:
                continue
            needed.add(name)
            source = subprocess.check_output(
                ["git", "cat-file", "blob", f"HEAD:{name}"], cwd=ROOT).decode("utf-8")
            modules = set(re.findall(r'candidate_module\("(\w+)"\)', source))
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Import):
                    modules.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules.add(node.module)
            pending += [f"{module}.py" for module in modules if f"{module}.py" in committed]
        with zipfile.ZipFile(self.build()) as archive:
            names = {name.split("/", 1)[1] for name in archive.namelist()}
        self.assertEqual({name for name in names if name.endswith(".py")}, needed)
        self.assertEqual(names - needed, {
            "Launch.cmd", "pyproject.toml", "uv.lock", ".python-version", "README.md",
            "SPECIALIST.md", "QUICK_GUIDE.html", "LICENSE", "SOURCE.txt"})

    def test_missing_member_rejected_by_both_boundaries(self):
        archive = self.build()
        (self.repo / "LICENSE").unlink()
        self.commit = self.save("Missing mandatory license")
        with self.assertRaisesRegex(ValueError, "Missing regular committed release member: LICENSE"):
            self.build()
        self.verify(archive, "Missing required committed files")

    def test_invalid_source_template_cannot_be_substituted(self):
        (self.repo / "SOURCE.txt").write_bytes(b"unexpected content\n")
        self.commit = self.save("Unexpected SOURCE template")
        with self.assertRaisesRegex(ValueError, "Unexpected SOURCE.txt source template"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_failed_build_preserves_existing_outputs_and_can_retry(self):
        self.output.mkdir()
        archive = self.output / "LLM-Bridge-v0.9.17-Windows.zip"
        archive.write_bytes(b"existing output")
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual(archive.read_bytes(), b"existing output")
        self.assertEqual(list(self.output.iterdir()), [archive])
        archive.unlink()
        self.verify(self.build())


if __name__ == "__main__":
    unittest.main()
