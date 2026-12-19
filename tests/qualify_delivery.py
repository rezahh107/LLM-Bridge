"""Compare a release ZIP's file inventory and bytes with an exact Git commit."""
import argparse
from pathlib import Path, PurePosixPath
import subprocess
import zipfile


def archived_files(path):
    with zipfile.ZipFile(path) as archive:
        files = {}
        roots = set()
        for item in archive.infolist():
            parts = PurePosixPath(item.filename).parts
            if (not parts or item.filename.startswith("/") or ".." in parts
                    or "\\" in item.filename):
                raise ValueError(f"Unexpected archive path: {item.filename}")
            roots.add(parts[0])
            if not item.is_dir():
                name = "/".join(parts[1:])
                if not name or name in files:
                    raise ValueError(f"Unexpected or duplicate entry: {item.filename}")
                files[name] = archive.read(item)
        if len(roots) != 1:
            raise ValueError("Expected one top-level directory.")
    return files


def verify_release(path, commit, *, operational=False):
    raw = subprocess.check_output(["git", "ls-tree", "-r", "-z", commit])
    expected = {}
    for entry in raw.split(b"\0")[:-1]:
        fields, name = entry.split(b"\t", 1)
        mode, kind, oid = fields.split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise ValueError(f"Unsupported source entry: {name!r}")
        name = name.decode("utf-8")
        committed = subprocess.check_output(["git", "cat-file", "blob", oid.decode()])
        if name == "SOURCE.txt":
            if committed != b"$Format:%H$\n":
                raise ValueError("Unexpected SOURCE.txt template.")
            committed = commit.encode("ascii") + b"\n"
        expected[name] = committed
    actual = archived_files(path)
    if operational:
        runtime = {"Launch.cmd", "app.py", "bridge.py", "pyproject.toml", "uv.lock",
                   ".python-version", "README.md", "SPECIALIST.md", "LICENSE", "SOURCE.txt"}
        expected = {key: value for key, value in expected.items() if key in runtime}
    if actual.keys() != expected.keys():
        raise ValueError(f"ZIP inventory differs from Git: {actual.keys() ^ expected.keys()}")
    different = [name for name, data in expected.items() if actual[name] != data]
    if different:
        raise ValueError(f"ZIP content differs from Git: {', '.join(different)}")
    print(f"Verified {len(expected)} ZIP files against {commit}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("commit")
    parser.add_argument("--operational", action="store_true")
    args = parser.parse_args()
    verify_release(args.archive, args.commit, operational=args.operational)
