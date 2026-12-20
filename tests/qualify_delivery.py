"""Verify extracted-file identity and the checksum of a Windows operational ZIP."""
import argparse
import hashlib
from pathlib import Path
import re
import stat
import subprocess
import zipfile

# An explicit expectation: removal from the committed tree is a failure, even
# if a builder happens to omit the same file.
OPERATIONAL = {"Launch.cmd", "app.py", "bridge.py", "pyproject.toml", "uv.lock",
               ".python-version", "README.md", "SPECIALIST.md", "LICENSE", "SOURCE.txt"}


def archived_files(path):
    with zipfile.ZipFile(path) as archive:
        files, directories, entries, case_names = {}, set(), set(), {}
        roots = set()
        for item in archive.infolist():
            name = item.orig_filename
            relative = name.removesuffix("/")
            parts = relative.split("/")
            if (name != item.filename or any(
                    part in {"", ".", ".."} or part.endswith((" ", "."))
                    or re.search(r'[<>:"|?*\\\x00-\x1f]', part) for part in parts)):
                raise ValueError(f"Unexpected archive path: {name!r}")
            if relative in entries:
                raise ValueError(f"Duplicate archive entry: {name}")
            entries.add(relative)
            for i in range(1, len(parts) + 1):
                prefix = "/".join(parts[:i])
                if case_names.setdefault(prefix.upper().casefold(), prefix) != prefix:
                    raise ValueError(f"Archive case conflict: {name}")
            roots.add(parts[0])
            mode = stat.S_IFMT(item.external_attr >> 16)
            if (item.flag_bits & 1 or item.external_attr & 0x400
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or mode not in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
                    or (not item.is_dir() and item.external_attr & 0x10)):
                raise ValueError(f"Unsupported archive metadata: {name}")
            if item.is_dir():
                directories.add(relative)
            elif len(parts) < 2:
                raise ValueError(f"Archive file outside its root folder: {name}")
            else:
                files["/".join(parts[1:])] = archive.read(item)
        if len(roots) != 1:
            raise ValueError("Expected one top-level directory.")
        root = roots.pop()
        for name in files:
            parts = name.split("/")
            if any("/".join(parts[:i]) in files for i in range(1, len(parts))):
                raise ValueError(f"Archive file/directory conflict: {name}")
        required_dirs = {root}
        for name in files:
            parts = [root, *name.split("/")]
            required_dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))
        if directories - required_dirs:
            raise ValueError("Unexpected empty archive directory.")
    return files


def verify_release(path, commit, *, operational=False):
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("Require exact 40-character commit")
    raw = subprocess.check_output(["git", "ls-tree", "-r", "-z", commit])
    expected = {}
    for entry in raw.split(b"\0")[:-1]:
        fields, name = entry.split(b"\t", 1)
        mode, kind, oid = fields.split()
        name = name.decode("utf-8")
        if operational and name not in OPERATIONAL:
            continue
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise ValueError(f"Unsupported source entry: {name!r}")
        committed = subprocess.check_output(["git", "cat-file", "blob", oid.decode()])
        if name == "SOURCE.txt":
            if committed != b"$Format:%H$\n":
                raise ValueError("Unexpected SOURCE.txt template.")
            committed = commit.encode("ascii") + b"\n"
        expected[name] = committed
    if operational and expected.keys() != OPERATIONAL:
        raise ValueError(f"Missing required committed files: {OPERATIONAL - expected.keys()}")
    actual = archived_files(path)
    if actual.keys() != expected.keys():
        raise ValueError(f"ZIP inventory differs from Git: {actual.keys() ^ expected.keys()}")
    different = [name for name, data in expected.items() if actual[name] != data]
    if different:
        raise ValueError(f"ZIP content differs from Git: {', '.join(different)}")
    if operational:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        checksum = path.with_name("SHA256SUMS.txt").read_text(encoding="ascii").splitlines()
        if checksum != [f"{digest}  {path.name}"]:
            raise ValueError("SHA256SUMS.txt does not match the ZIP bytes and filename.")
    print(f"Verified {len(expected)} ZIP files against {commit}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("commit")
    parser.add_argument("--operational", action="store_true")
    args = parser.parse_args()
    try:
        verify_release(args.archive, args.commit, operational=args.operational)
    except (ValueError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        raise SystemExit(str(error)) from error
