"""Build the Windows operational ZIP and checksum from a selected Git commit."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CONTENTS = ("Launch.cmd", "app.py", "bridge.py", "git_runtime.py", "pyproject.toml", "uv.lock",
            ".python-version", "README.md", "SPECIALIST.md", "LICENSE", "SOURCE.txt")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def checkout_commit():
    return git("rev-parse", "--verify", "HEAD").decode("ascii").strip()


def version(contents):
    return tomllib.loads(contents["pyproject.toml"].decode("utf-8"))["project"]["version"]


def check_version(value, contents):
    if not re.fullmatch(r"0\.[0-9]+\.[0-9]+", value):
        raise ValueError("Unexpected release version")
    project = tomllib.loads(contents["pyproject.toml"].decode("utf-8"))["project"]
    if project["version"] != value:
        raise ValueError("Committed pyproject.toml version mismatch")
    bridge_source = contents["bridge.py"].decode("utf-8")
    match = re.search(r'^VERSION = "([^"]+)"$', bridge_source, re.MULTILINE)
    if not match or match[1] != value:
        raise ValueError("bridge.py version mismatch")
    if not contents["README.md"].decode("utf-8").startswith(f"# LLM Bridge v{value}\n"):
        raise ValueError("README.md version mismatch")
    lock = tomllib.loads(contents["uv.lock"].decode("utf-8"))
    project_packages = [p for p in lock["package"]
                        if p.get("name") == project["name"] and p.get("source") == {"virtual": "."}]
    if len(project_packages) != 1 or project_packages[0].get("version") != value:
        raise ValueError("uv.lock project version mismatch")


def release_contents(commit):
    entries = {}
    for entry in git("ls-tree", "-z", commit, "--", *CONTENTS).split(b"\0")[:-1]:
        fields, path = entry.split(b"\t", 1)
        mode, kind, oid = fields.split()
        if kind == b"blob" and mode in (b"100644", b"100755"):
            entries[path.decode("ascii")] = oid.decode("ascii")
    for path in CONTENTS:
        if path not in entries:
            raise ValueError(f"Missing regular committed release member: {path}")
    return {path: git("cat-file", "blob", entries[path]) for path in CONTENTS}


def build(tag, commit, output):
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("Require exact 40-character commit")
    if checkout_commit() != commit:
        raise ValueError("Checkout commit mismatch")
    contents = release_contents(commit)
    value = version(contents)
    if tag != f"v{value}":
        raise ValueError("Tag does not match committed version")
    check_version(value, contents)
    if contents["SOURCE.txt"] != b"$Format:%H$\n":
        raise ValueError("Unexpected SOURCE.txt source template")
    contents["SOURCE.txt"] = (commit + "\n").encode("ascii")

    output.mkdir(parents=True, exist_ok=True)
    name = f"LLM-Bridge-{tag}-Windows.zip"
    checksum = "SHA256SUMS.txt"
    published = []
    with tempfile.TemporaryDirectory(prefix=".bridge-build-", dir=output) as temp:
        staging = Path(temp)
        # The small runtime fits comfortably without compression. Stored
        # records avoid zlib-dependent bytes between Linux and Windows.
        with zipfile.ZipFile(staging / name, "x") as archive:
            for path, data in contents.items():
                record = zipfile.ZipInfo(f"LLM-Bridge-{tag}/{path}", (2024, 1, 1, 0, 0, 0))
                record.create_system = 3
                record.external_attr = 0o100644 << 16
                archive.writestr(record, data)
        with (staging / name).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        (staging / checksum).write_bytes(f"{digest}  {name}\n".encode("ascii"))
        try:
            # Expose only completed files, publishing the ZIP last. Each link
            # refuses existing outputs even if another build races this one.
            for filename in (checksum, name):
                target = output / filename
                os.link(staging / filename, target)
                published.append(target)
        except BaseException:
            for target in reversed(published):
                target.unlink()
            raise
    print(f"{name} SHA256={digest}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check-version", "build"])
    parser.add_argument("value")
    parser.add_argument("commit", nargs="?")
    parser.add_argument("output", nargs="?")
    args = parser.parse_args()
    if args.command == "check-version":
        check_version(args.value, release_contents(checkout_commit()))
    else:
        if not args.commit or not args.output:
            parser.error("build needs commit and output")
        build(args.value, args.commit, Path(args.output))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        print(f"Release packaging failed: {error}", file=sys.stderr)
        sys.exit(1)
