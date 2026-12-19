"""Exercise the actual reusable release package and negative integrity cases."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_package", ROOT / "scripts/release_package.py")
release_package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_package)


class ReleasePackage(unittest.TestCase):
    def test_exact_commit_operational_zip_and_integrity_rejection(self):
        head = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            release_package.build("v0.4.3", head, folder)
            archive = folder / "LLM-Bridge-v0.4.3-Windows.zip"
            check = [sys.executable, str(ROOT / "tests/qualify_delivery.py"),
                     str(archive), head, "--operational"]
            correct = subprocess.run(check, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(correct.returncode, 0, correct.stderr)
            with zipfile.ZipFile(archive) as original:
                entries = [(member, original.read(member.filename))
                           for member in original.infolist()]
            bad = folder / "broken.zip"
            with zipfile.ZipFile(bad, "w") as mutated:
                for member, data in entries:
                    mutated.writestr(member, b"wrong bytes" if member.filename.endswith("/bridge.py") else data)
            invalid = subprocess.run(
                [*check[:2], str(bad), *check[3:]],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertNotEqual(invalid.returncode, 0, invalid.stdout)

    def test_version_and_source_mismatch_are_rejected(self):
        with self.assertRaises(ValueError):
            release_package.check_version("0.4.4")
        with self.assertRaises(ValueError):
            release_package.check_version("not-a-version")
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                release_package.build("v0.4.3", "0" * 40, Path(temp))


if __name__ == "__main__":
    unittest.main()
