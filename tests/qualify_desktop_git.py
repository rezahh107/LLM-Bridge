"""Exercise the real GitHub Desktop Git distribution with no Git in PATH."""
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import tempfile
import zipfile


def qualify(nupkg, stable, expected_digest):
    with nupkg.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected_digest:
            raise ValueError("GitHub Desktop package checksum mismatch.")
    sys.path.insert(0, str(stable.resolve()))
    import bridge

    with tempfile.TemporaryDirectory() as temporary, zipfile.ZipFile(nupkg) as archive:
        home = Path(temporary).resolve()
        target = home / "GitHubDesktop/app-4.0.1/resources/app/git"
        suffix = "/resources/app/git/cmd/git.exe"
        name, = (name for name in archive.namelist() if name.endswith(suffix))
        prefix = name[:-len("cmd/git.exe")]
        for entry in archive.infolist():
            if entry.is_dir() or not entry.filename.startswith(prefix):
                continue
            parts = PurePosixPath(entry.filename.removeprefix(prefix)).parts
            if not parts or ".." in parts or parts[0] == "/" or any("\\" in p for p in parts):
                raise ValueError(f"Unexpected Git bundle path: {entry.filename}")
            path = target.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, path.open("xb") as destination:
                shutil.copyfileobj(source, destination)

        os.chdir(home)
        os.environ["LOCALAPPDATA"] = str(home)
        os.environ["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        assert shutil.which("git") is None
        assert Path(bridge.git_executable()) == target / "cmd/git.exe"
        print(bridge.git(home, "--version").decode().strip())

        repo = home / "lab"
        repo.mkdir()
        tracked = repo / "note.txt"
        tracked.write_bytes(b"before\n")
        bridge.git(repo, "init", "-q", "--template=", "-b", "lab")
        bridge.git(repo, "config", "core.autocrlf", "false")
        bridge.git(repo, "config", "user.name", "Bridge Qualification")
        bridge.git(repo, "config", "user.email", "bridge@example.invalid")
        bridge.git(repo, "remote", "add", "origin", "https://example.invalid/lab.git")
        bridge.git(repo, "add", "note.txt")
        bridge.git(repo, "commit", "-qm", "base")
        snapshot = home / "snapshot.zip"
        work = home / "work"
        mission = home / "mission.zip"
        bridge.snapshot(repo, snapshot)
        bridge.unpack(snapshot, work)
        (work / "note.txt").write_bytes(b"after\n")
        bridge.mission(snapshot, work, "Desktop Git exchange", mission)
        bridge.apply(repo, mission)
        assert tracked.read_bytes() == b"after\n"
        bridge.git(repo, "add", "note.txt")
        bridge.git(repo, "commit", "-qm", "round")
        assert bridge.git(repo, "show", "HEAD:note.txt") == b"after\n"
        fresh = home / "next.zip"
        bridge.snapshot(repo, fresh)
        assert bridge.load_snapshot(fresh)[1] == {"note.txt": b"after\n"}
        os.chdir(stable)
    print("Verified capture, mission, apply, commit and fresh capture using GitHub Desktop Git.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nupkg", type=Path)
    parser.add_argument("stable", type=Path)
    parser.add_argument("digest")
    args = parser.parse_args()
    qualify(args.nupkg, args.stable.resolve(), args.digest)
