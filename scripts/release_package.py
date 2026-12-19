"""Canonical minimal Bridge Windows operational ZIP builder."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CONTENTS = ("Launch.cmd", "app.py", "bridge.py", "pyproject.toml", "uv.lock",
            ".python-version", "README.md", "SPECIALIST.md", "LICENSE")


def version():
    with (ROOT / "pyproject.toml").open("rb") as stream:
        return tomllib.load(stream)["project"]["version"]


def check_version(value):
    if not re.fullmatch(r"0\\.[0-9]+\\.[0-9]+", value):
        raise ValueError("Unexpected release version")
    if version() != value:
        raise ValueError("pyproject.toml version mismatch")
    bridge_source = (ROOT / "bridge.py").read_text(encoding="utf-8")
    match = re.search(r'^VERSION = "([^"]+)"$', bridge_source, re.MULTILINE)
    if not match or match.group(1) != value:
        raise ValueError("bridge.py version mismatch")
    if f"# LLM Bridge v{value}\\n" not in (ROOT / "README.md").read_text(encoding="utf-8"):
        raise ValueError("README.md version mismatch")
    if f'version = "{value}"' not in (ROOT / "uv.lock").read_text(encoding="utf-8"):
        raise ValueError("uv.lock version mismatch")


def build(tag, commit, output):
    if tag != f"v{version()}":
        raise ValueError("Tag does not match current version")
    check_version(version())
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("Require exact 40-character commit")
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if actual != commit:
        raise ValueError("Checkout commit mismatch")
    output.mkdir(parents=True, exist_ok=True)
    name = f"LLM-Bridge-{tag}-Windows.zip"
    target = output / name
    # Export-subst embeds the exact commit into the existing identity file.
    source = subprocess.check_output(
        ["git", "archive", "--format=tar", "HEAD", "SOURCE.txt"], cwd=ROOT
    )
    import io
    import tarfile
    with tarfile.open(fileobj=io.BytesIO(source)) as archive:
        source_bytes = archive.extractfile("SOURCE.txt").read()
    if source_bytes != (commit + "\\n").encode("ascii"):
        raise ValueError("Git archive did not substitute SOURCE.txt")
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in (*CONTENTS, "SOURCE.txt"):
            data = source_bytes if path == "SOURCE.txt" else subprocess.check_output(
                ["git", "show", f"{commit}:{path}"], cwd=ROOT
            )
            record = zipfile.ZipInfo(f"LLM-Bridge-{tag}/{path}", (2024, 1, 1, 0, 0, 0))
            record.compress_type = zipfile.ZIP_DEFLATED
            record.external_attr = 0o644 << 16
            archive.writestr(record, data)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    (output / "SHA256SUMS.txt").write_text(f"{digest}  {name}\\n", encoding="ascii")
    print(f"{target.name} SHA256={digest}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check-version", "build"])
    parser.add_argument("value")
    parser.add_argument("commit", nargs="?")
    parser.add_argument("output", nargs="?")
    args = parser.parse_args()
    if args.command == "check-version":
        check_version(args.value)
    else:
        if not args.commit or not args.output:
            parser.error("build needs commit and output")
        build(args.value, args.commit, Path(args.output))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"Release packaging failed: {error}", file=sys.stderr)
        sys.exit(1)
