"""Qualify the handoff to the real GitHub Desktop application on Windows.

    python tests/qualify_github_desktop.py package NUPKG STABLE SHA256
    python tests/qualify_github_desktop.py owner STABLE

"package" unpacks the published Desktop release into a disposable profile and
operates its real window: Bridge hands over a real Patch Candidate, the window
must show its folder, branch and changes, and the commit is made in the window.
Independent Git reads then check that commit.

"owner" uses the installed Desktop. The Owner adds the Candidate and commits in
the window. Then the script checks that commit with independent Git reads.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

VERSION = "4.0.1"
PREFIX = "lib/net45/"
OUTPUT = {".gitattributes": b"* text=auto\n", "note.txt": b"after\n", "added.txt": b"added\n"}


def git(executable: Path, repo: Path, *args: str) -> bytes:
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    return subprocess.run(
        [str(executable), "-C", str(repo), "-c", "user.name=Bridge Qualification",
         "-c", "user.email=bridge@example.invalid", "-c", "core.autocrlf=false", *args],
        env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, check=True, timeout=60).stdout


def files(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*")
            if path.is_file() and path.relative_to(root).parts[0] != ".git"}


def running(folder: Path) -> list[int]:
    """The processes whose executable lies in exactly this Desktop folder."""
    script = "Get-CimInstance Win32_Process -Filter \"Name='GitHubDesktop.exe'\" | " \
             "Select-Object ProcessId, ExecutablePath | ConvertTo-Json -Compress"
    text = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, check=True, timeout=60,
                          ).stdout.decode("utf-8", "replace").strip()
    found = json.loads(text) if text else []
    root = str(folder.resolve()).casefold() + os.sep
    return [item["ProcessId"] for item in (found if isinstance(found, list) else [found])
            if (item["ExecutablePath"] or "").casefold().startswith(root)]


def unpack(nupkg: Path, digest: str, home: Path) -> Path:
    with nupkg.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("GitHub Desktop package checksum mismatch.")
    target = home / "GitHubDesktop" / f"app-{VERSION}"
    with zipfile.ZipFile(nupkg) as archive:
        for entry in archive.infolist():
            if entry.is_dir() or not entry.filename.startswith(PREFIX):
                continue
            parts = PurePosixPath(entry.filename.removeprefix(PREFIX)).parts
            if not parts or ".." in parts or any("\\" in part or ":" in part for part in parts):
                raise ValueError(f"Unexpected Desktop package path: {entry.filename}")
            path = target.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, path.open("xb") as destination:
                shutil.copyfileobj(source, destination)
    return target


def make_candidate(home: Path, executable: Path, desktop):
    """One real Patch Candidate through the installed product code."""
    import bridge
    from git_runtime import GitRuntime
    from journal_store import CandidateStorage
    from patch_candidate import prepare

    repo = home / "owner"
    repo.mkdir()
    git(executable, repo, "init", "-q", "--template=", "-b", "main")
    (repo / ".gitattributes").write_bytes(OUTPUT[".gitattributes"])
    (repo / "note.txt").write_bytes(b"before\n")
    git(executable, repo, "add", "-A")
    git(executable, repo, "commit", "-qm", "Base")
    # A real local remote, so that any push would be visible.
    git(executable, home, "init", "-q", "--bare", "--template=", str(home / "remote.git"))
    git(executable, repo, "remote", "add", "origin", str(home / "remote.git"))
    git(executable, repo, "push", "-q", "origin", "main")
    with GitRuntime(executable=str(executable)) as runtime:
        bridge.snapshot(repo, home / "snapshot.zip", runtime=runtime)
        bridge.unpack(home / "snapshot.zip", home / "work")
        for name, data in OUTPUT.items():
            (home / "work" / name).write_bytes(data)
        bridge.mission(home / "snapshot.zip", home / "work", "Desktop handoff", home / "mission.zip",
                       runtime=runtime)
        report = prepare(repo, home / "mission.zip", runtime=runtime, desktop=desktop,
                         storage=CandidateStorage(home / "state"))
    assert report.state.value == "OWNER_OWNED" and report.receipt == "VALID", report
    assert files(report.path) == OUTPUT
    return repo, report


def verify_commit(executable: Path, home: Path, repo: Path, path: Path, expected: dict[str, bytes]) -> str:
    base = git(executable, repo, "rev-parse", "HEAD").decode().strip()
    head = git(executable, path, "rev-parse", "HEAD").decode().strip()
    assert git(executable, path, "rev-parse", "HEAD^").decode().strip() == base
    assert git(executable, path, "status", "--porcelain") == b""
    names = git(executable, path, "ls-tree", "-r", "-z", "--name-only", "HEAD").decode().split("\0")[:-1]
    assert {name: git(executable, path, "cat-file", "blob", f"HEAD:{name}") for name in names} == expected
    remote = git(executable, home / "remote.git", "for-each-ref", "--format=%(refname) %(objectname)")
    assert remote.decode().split() == ["refs/heads/main", base], "Something was pushed."
    return head


def fresh_snapshot(executable: Path, home: Path, path: Path, expected: dict[str, bytes]) -> None:
    import bridge
    from git_runtime import GitRuntime

    with GitRuntime(executable=str(executable)) as runtime:
        bridge.snapshot(path, home / "fresh.zip", runtime=runtime)
    assert bridge.load_snapshot(home / "fresh.zip")[1] == expected


def first_start(window) -> None:
    """Pass the welcome screens like a new user without an account."""
    window.click("a.skip-button", "Skip this step")
    window.type("#__TextBox_Name", "Bridge Qualification")
    window.type("#__TextBox_Email", "bridge@example.invalid")
    window.click("button[type=submit]", "Finish")
    window.wait("document.body.innerText.includes(\"Let's get started!\")", "its start page")


def review_and_commit(window, path: Path, branch: str, changes: dict[str, str], message: str) -> None:
    """Add the Candidate, check what Desktop itself shows, and commit in its window."""
    shown = window.wait("(document.querySelector('dialog[open] #__TextBox_Local_path') || {}).value",
                        "the folder that Bridge handed over")
    assert os.path.normcase(shown) == os.path.normcase(str(path)), (shown, path)
    window.click_until("dialog[open] button[type=submit]", "Add repository",
                       "!document.querySelector('dialog[open]')", "the added repository")
    label = f"Commit {len(changes)} files to {branch}"
    window.wait(f"(document.querySelector('.commit-button') || {{innerText: ''}}).innerText.trim() === "
                f"{json.dumps(label)}", f"the button {label!r}")
    seen = window.read("""({
        repository: document.querySelectorAll('.toolbar-button')[
            [...document.querySelectorAll('.toolbar-button')].findIndex(e => e.innerText.includes('Current repository'))
        ].innerText,
        branch: document.querySelector('.branch-toolbar-button').innerText,
        files: [...document.querySelectorAll('.changes-list-container .file')].map(e => e.innerText)})""")
    assert seen["repository"].split() == ["Current", "repository", path.name], seen
    assert seen["branch"].split() == ["Current", "branch", branch], seen
    # Desktop describes each row as "<path> <status> included".
    rows = {" ".join(row.split()[1:]) for row in seen["files"]}
    assert rows == {f"{name} {status} included" for name, status in changes.items()}, seen
    print(f"DESKTOP_WINDOW_RECOGNIZED repository={path.name} branch={branch} changes={sorted(rows)}", flush=True)
    summary, _, description = message.strip().partition("\n")
    window.type(".commit-message-component input[type=text]", summary)
    if description.strip():
        window.type("#commit-message-description", description.strip())
    window.click(".commit-button", label)
    window.wait("document.body.innerText.includes('No local changes')", "a clean repository after the commit")
    # The branch stays unpublished until the Owner decides otherwise.
    assert "Publish" in window.read("document.querySelector('.push-pull-button').innerText")


def package(nupkg: Path, digest: str) -> None:
    from desktop_window import Window, free_port
    from patch_candidate import DesktopCli, LaunchStatus, find_desktop, launch_desktop

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        home = Path(temporary).resolve()
        installed = unpack(nupkg, digest, home)
        for name in ("LOCALAPPDATA", "APPDATA"):  # Desktop must not touch the real profile.
            os.environ[name] = str(home)
        os.environ["GIT_CONFIG_GLOBAL"] = str(home / "gitconfig")
        desktop = find_desktop()
        assert desktop is not None and desktop.executable == installed / "GitHubDesktop.exe"
        bundled = installed / "resources/app/git/cmd/git.exe"
        print(f"GitHub Desktop {VERSION}, package {digest}; Windows {platform.version()}; "
              f"{git(bundled, home, '--version').decode().strip()}", flush=True)
        assert running(installed) == []
        window = None
        try:
            port = free_port()
            # Name resolution is off: this copy cannot update itself, report usage or publish.
            subprocess.Popen([str(desktop.executable), f"--remote-debugging-port={port}",
                              "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            window = Window(port)
            first_start(window)
            # Bridge itself starts Desktop's own CLI, which hands the folder to this window.
            repo, report = make_candidate(home, bundled, desktop)
            assert report.launch is LaunchStatus.REQUESTED, report.launch
            branch = git(bundled, report.path, "symbolic-ref", "--short", "HEAD").decode().strip()
            assert branch == f"bridge/patch-candidate/{report.candidate_id}", branch
            assert files(report.path) == OUTPUT
            review_and_commit(window, report.path, branch, {"added.txt": "New", "note.txt": "Modified"},
                              report.commit_message)
            head = verify_commit(bundled, home, repo, report.path, OUTPUT)
            written = git(bundled, report.path, "log", "-1", "--format=%an <%ae>%n%B").decode().split()
            assert written == ["Bridge", "Qualification", "<bridge@example.invalid>",
                               *report.commit_message.split()], written
            fresh_snapshot(bundled, home, report.path, OUTPUT)
            print(f"DESKTOP_WINDOW_COMMIT {head} on {branch}; content exact, clean, nothing pushed; "
                  "fresh Snapshot verified")
            before = (files(report.path), head)
            broken = DesktopCli(installed / "missing.exe", desktop.script)
            assert launch_desktop(broken, report.path) is LaunchStatus.FAILED
            assert (files(report.path), git(bundled, report.path, "rev-parse", "HEAD").decode().strip()) == before
            print("A failed launch leaves the handoff unchanged")
        finally:
            if window is not None:
                window.close()
            for pid in running(installed):  # Only the processes of this disposable copy.
                subprocess.run(["taskkill.exe", "/F", "/PID", str(pid)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    print("DESKTOP_QUALIFIED")


def owner() -> None:
    from patch_candidate import LaunchStatus, find_desktop

    desktop = find_desktop()
    if desktop is None:
        raise SystemExit("GitHub Desktop is not installed for this user. Nothing was qualified.")
    installed = desktop.executable.parent
    bundled = installed / "resources/app/git/cmd/git.exe"
    home = Path(tempfile.mkdtemp(prefix="bridge-desktop-acceptance-")).resolve()
    repo, report = make_candidate(home, bundled, desktop)
    assert report.launch is LaunchStatus.REQUESTED, report.launch
    branch = git(bundled, report.path, "symbolic-ref", "--short", "HEAD").decode().strip()
    print(f"Candidate folder: {report.path}\n"
          "1. In GitHub Desktop choose Add repository if it asks.\n"
          f"2. Check that it shows the branch {branch}\n"
          "   and the two changed files note.txt and added.txt.\n"
          "3. Commit both files in GitHub Desktop. Do not publish the branch.")
    answer = input("Type yes if Desktop showed exactly this branch and these files: ").strip().lower()
    if answer != "yes":
        raise SystemExit("Not accepted. The folder stays for inspection.")
    head = verify_commit(bundled, home, repo, report.path, OUTPUT)
    fresh_snapshot(bundled, home, report.path, OUTPUT)
    version = re.sub(r"^app-", "", installed.name)
    print(f"DESKTOP_OWNER_ACCEPTANCE_VERIFIED desktop={version} windows={platform.version()} commit={head} "
          f"branch={branch}\nThe test folder {home} can be deleted.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    modes = parser.add_subparsers(dest="mode", required=True)
    automatic = modes.add_parser("package")
    automatic.add_argument("nupkg", type=Path)
    automatic.add_argument("stable", type=Path)
    automatic.add_argument("digest")
    modes.add_parser("owner").add_argument("stable", type=Path)
    arguments = parser.parse_args()
    if os.name != "nt":
        raise SystemExit("GitHub Desktop qualification needs real Windows. Nothing was run.")
    sys.path.insert(0, str(arguments.stable.resolve()))  # The product under test comes first.
    if arguments.mode == "package":
        package(arguments.nupkg.resolve(), arguments.digest)
    else:
        owner()
