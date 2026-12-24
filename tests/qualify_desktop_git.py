"""Exercise the real GitHub Desktop Git distribution with no Git in PATH."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
import zipfile


def fixture_git(executable: Path, cwd: Path, *args: str) -> bytes:
    """Prepare/assert the disposable fixture using an explicit Git executable."""
    env = {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
    }
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    })
    result = subprocess.run(
        [str(executable), *args],
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
        timeout=30,
    )
    return result.stdout


def qualify(nupkg: Path, stable: Path, expected_digest: str) -> None:
    with nupkg.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected_digest:
            raise ValueError("GitHub Desktop package checksum mismatch.")
    sys.path.insert(0, str(stable.resolve()))
    import bridge
    import patch_candidate
    from git_runtime import GitRuntime
    from journal_store import CandidateStorage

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
            if not parts or ".." in parts or parts[0] == "/" or any("\\" in part for part in parts):
                raise ValueError(f"Unexpected Git bundle path: {entry.filename}")
            path = target.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, path.open("xb") as destination:
                shutil.copyfileobj(source, destination)

        os.chdir(home)
        os.environ["LOCALAPPDATA"] = str(home)
        os.environ["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        assert shutil.which("git") is None
        desktop_git = Path(bridge.git_executable()).resolve()
        expected_git = (target / "cmd/git.exe").resolve()
        assert desktop_git == expected_git

        repo = home / "lab"
        repo.mkdir()
        tracked = repo / "note.txt"
        tracked.write_bytes(b"before\n")
        fixture_git(desktop_git, repo, "init", "-q", "--template=", "-b", "lab")
        fixture_git(desktop_git, repo, "config", "core.autocrlf", "false")
        fixture_git(desktop_git, repo, "config", "user.name", "Bridge Qualification")
        fixture_git(desktop_git, repo, "config", "user.email", "bridge@example.invalid")
        fixture_git(desktop_git, repo, "remote", "add", "origin", "https://example.invalid/lab.git")
        fixture_git(desktop_git, repo, "add", "note.txt")
        fixture_git(desktop_git, repo, "commit", "-qm", "base")

        snapshot = home / "snapshot.zip"
        work = home / "work"
        mission = home / "mission.zip"
        fresh = home / "next.zip"
        with GitRuntime(environment_source=dict(os.environ)) as runtime:
            if Path(runtime.executable) != desktop_git:
                raise AssertionError("Git Runtime did not select the published GitHub Desktop executable.")
            version = runtime.execute(("--version",), profile="version-probe")
            print(version.stdout.decode("utf-8", "replace").strip())

            # All product exchange operations use the injected, controlled Runtime.
            bridge.snapshot(repo, snapshot, runtime=runtime)
            bridge.unpack(snapshot, work)
            (work / "note.txt").write_bytes(b"after\n")
            bridge.mission(snapshot, work, "Desktop Git exchange", mission, runtime=runtime)
            bridge.apply(repo, mission, runtime=runtime)
            assert tracked.read_bytes() == b"after\n"

            # A direct explicit-executable fixture commit verifies the resulting tree.
            fixture_git(desktop_git, repo, "add", "note.txt")
            fixture_git(desktop_git, repo, "commit", "-qm", "round")
            assert fixture_git(desktop_git, repo, "show", "HEAD:note.txt") == b"after\n"

            bridge.snapshot(repo, fresh, runtime=runtime)
            assert bridge.load_snapshot(fresh)[1] == {"note.txt": b"after\n"}

            # Both Candidate lifecycles with the same published Git and no other one.
            fixture_git(desktop_git, repo, "switch", "-q", "-c", "main")
            (home / "candidate").mkdir()  # A mission also writes next-base.zip beside it.
            snapshot, work, mission = (home / "candidate" / name for name in ("s.zip", "work", "m.zip"))
            bridge.snapshot(repo, snapshot, runtime=runtime)
            bridge.unpack(snapshot, work)
            (work / "note.txt").write_bytes(b"candidate\n")
            bridge.mission(snapshot, work, "Desktop Git Candidate", mission, runtime=runtime)
            head = fixture_git(desktop_git, repo, "rev-parse", "HEAD")
            storage = CandidateStorage(home / "state")
            linked = bridge.apply(repo, mission, runtime=runtime, storage=storage).candidate
            standalone = patch_candidate.prepare(repo, mission, runtime=runtime, storage=storage, launch=False)
            assert linked.state.value == "READY_FOR_OWNER_REVIEW"
            assert (standalone.state.value, standalone.receipt) == ("OWNER_OWNED", "VALID")
            for candidate in (linked, standalone):
                assert (candidate.path / "note.txt").read_bytes() == b"candidate\n"
                fixture_git(desktop_git, candidate.path, "-c", "user.name=Bridge Qualification",
                            "-c", "user.email=bridge@example.invalid", "commit", "-qam", "candidate")
                assert fixture_git(desktop_git, candidate.path, "show", "HEAD:note.txt") == b"candidate\n"
                assert fixture_git(desktop_git, candidate.path, "rev-parse", "HEAD^") == head
            assert fixture_git(desktop_git, repo, "rev-parse", "HEAD") == head
            assert tracked.read_bytes() == b"after\n"
        os.chdir(stable)
    print("Verified capture, mission, apply, both Candidates, commits and fresh capture using GitHub "
          "Desktop Git. The Desktop application itself was not used.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nupkg", type=Path)
    parser.add_argument("stable", type=Path)
    parser.add_argument("digest")
    args = parser.parse_args()
    qualify(args.nupkg, args.stable.resolve(), args.digest)
