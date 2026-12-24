"""Qualify both Candidate lifecycles of an extracted package, using only its CLI.

    python tests/qualify_candidate_lifecycles.py ZIP COMMIT [--reference PATH]

Every step is a separate process. Real process deaths interrupt both
lifecycles, and plain Git is the independent oracle. --reference also applies
one mission to an exact clone of a real repository at its recorded baseline.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

GIT_ENV = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
GIT_ENV.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_AUTHOR_NAME="Owner", GIT_AUTHOR_EMAIL="owner@example.invalid",
               GIT_COMMITTER_NAME="Owner", GIT_COMMITTER_EMAIL="owner@example.invalid")
BASELINE = "78cf41866b11bb9d18804b8e66c988fcbd6241a5"
BASELINE_TREE = "1972065bfbc2d7508744a21e8f5d470d626d6056"

# Runs inside the packaged Bridge and dies without any cleanup at one checkpoint.
CRASH = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import bridge, mission_candidate, patch_candidate
from git_runtime import GitRuntime
kind, stage, repo, mission = sys.argv[2:]
def checkpoint(current):
    if current == stage:
        os._exit(77)
module = {"mission": mission_candidate, "patch": patch_candidate}[kind]
options = {"launch": False} if kind == "patch" else {}
with GitRuntime() as runtime:
    module.prepare(Path(repo), Path(mission), runtime=runtime, checkpoint=checkpoint, **options)
"""


# The accepted outcome of a process death at each checkpoint, then recovery.
MISSION_STAGES = {"creating": "", "registering": "READY_FOR_OWNER_REVIEW",
                  "worktree-added": "READY_FOR_OWNER_REVIEW", "registered": "READY_FOR_OWNER_REVIEW",
                  "applying": "REVIEW_REQUIRED", "applied": "REVIEW_REQUIRED"}
PATCH_STAGES = {"CLONED_UNVERIFIED": "OWNER_OWNED", "transform-file": "QUARANTINED",
                "marker-written": "OWNER_OWNED", "HANDOFF_PENDING": "OWNER_OWNED",
                "activated": "OWNER_OWNED", "post-activation": "OWNER_OWNED"}


def git(repo, *args, data=None) -> bytes:
    return subprocess.run(["git", "-C", str(repo), "-c", "core.autocrlf=false", *args], env=GIT_ENV,
                          check=True, stdout=subprocess.PIPE, input=data).stdout


def files(root, *, internal=False) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in Path(root).rglob("*")
            if path.is_file() and (internal or path.relative_to(root).parts[0] != ".git")}


class Lab:
    def __init__(self, root: Path, package: Path, commit: str):
        self.root = root
        with zipfile.ZipFile(package) as archive:
            folder = archive.namelist()[0].split("/")[0]
            archive.extractall(root / "installed")
        self.stable = root / "installed" / folder
        if (self.stable / "SOURCE.txt").read_text("ascii") != commit + "\n":
            raise AssertionError("The package belongs to another commit.")
        self.state = root / "state"
        self.environment = {**os.environ, "LLM_BRIDGE_STATE_DIR": str(self.state), "PYTHONUTF8": "1",
                            "LOCALAPPDATA": str(root / "no-desktop")}
        self.number = 0

    def cli(self, *args, code=0) -> str:
        result = subprocess.run([sys.executable, str(self.stable / "bridge.py"), *map(str, args)],
                                env=self.environment, cwd=self.root, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, encoding="utf-8")
        output = result.stdout + result.stderr
        assert result.returncode == code, (args, result.returncode, output)
        return output

    def crash(self, kind: str, stage: str, repo: Path, mission: Path) -> None:
        result = subprocess.run([sys.executable, "-c", CRASH, str(self.stable), kind, stage,
                                 str(repo), str(mission)], env=self.environment, cwd=self.root,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
        assert result.returncode == 77, (kind, stage, result.returncode, result.stdout, result.stderr)

    def repository(self, branch: str) -> tuple[Path, dict[str, bytes]]:
        self.number += 1
        repo = self.root / f"owner-{self.number}"
        repo.mkdir()
        base = {".gitattributes": b"* text=auto\n", "note.txt": b"begin\n", "gone.txt": b"old\n",
                "data.bin": bytes(range(256)), "folder/same.txt": b"same\n"}
        git(repo, "init", "-q", "--template=", "-b", branch)
        for name, data in base.items():
            (repo / name).parent.mkdir(exist_ok=True)
            (repo / name).write_bytes(data)
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "Base")
        git(repo, "remote", "add", "origin", "https://example.invalid/owner/repo.git")
        return repo, base

    def mission(self, repo: Path, base: dict[str, bytes], changed: dict[str, bytes],
                deleted: tuple[str, ...]) -> tuple[Path, dict[str, bytes]]:
        """The specialist side, with only the files of the real handoff."""
        self.number += 1
        stage = self.root / f"specialist-{self.number}"
        stage.mkdir()
        self.cli("handoff", repo, stage / "handoff.zip")
        with zipfile.ZipFile(stage / "handoff.zip") as archive:
            assert set(archive.namelist()) == {"snapshot.zip", "bridge.py", "git_runtime.py", "SPECIALIST.md"}
            archive.extractall(stage)

        def specialist(*args, code=0):
            result = subprocess.run([sys.executable, str(stage / "bridge.py"), *map(str, args)],
                                    cwd=stage, stdin=subprocess.DEVNULL, capture_output=True,
                                    text=True, encoding="utf-8")
            assert result.returncode == code, (args, result.stdout, result.stderr)
            return result.stdout + result.stderr
        specialist("unpack", stage / "snapshot.zip", stage / "work")
        assert files(stage / "work") == base
        for name, data in changed.items():
            (stage / "work" / name).parent.mkdir(parents=True, exist_ok=True)
            (stage / "work" / name).write_bytes(data)
        for name in deleted:
            (stage / "work" / name).unlink()
        specialist("mission", stage / "snapshot.zip", stage / "work", "Qualify Candidate",
                   stage / "mission.zip", *(item for name in deleted for item in ("--delete", name)))
        # The specialist's copy has no Candidate support and must say so.
        assert "complete Bridge installation" in specialist(
            "patch-candidate", repo, stage / "mission.zip", code=3)
        expected = {**base, **changed}
        for name in deleted:
            del expected[name]
        return stage / "mission.zip", expected


CHANGED = {"note.txt": b"finished\n", "added/new.txt": b"new\n", "data.bin": b"\x00\xff\r\n"}


def owner_facts(repo: Path):
    return (files(repo), (repo / ".git/HEAD").read_bytes(), (repo / ".git/index").read_bytes(),
            (repo / ".git/config").read_bytes(), git(repo, "rev-parse", "HEAD"),
            git(repo, "for-each-ref", "refs/remotes", "refs/tags", "refs/stash"))


def commit_locally(path: Path, expected: dict[str, bytes], base_commit: str) -> str:
    """Commit like the Owner and compare every committed blob with exact bytes."""
    git(path, "add", "-A")
    git(path, "commit", "-qm", "Qualify Candidate")
    head = git(path, "rev-parse", "HEAD").decode().strip()
    assert git(path, "rev-parse", "HEAD^").decode().strip() == base_commit
    assert git(path, "status", "--porcelain") == b""
    listed = git(path, "ls-tree", "-r", "-z", "--name-only", "HEAD").decode().split("\0")[:-1]
    assert {name: git(path, "cat-file", "blob", f"HEAD:{name}") for name in listed} == expected
    git(path, "fsck", "--strict", "--no-dangling")
    return head


def field(pattern: str, text: str) -> str:
    match = re.search(pattern, text)
    assert match, text
    return match[1].strip()


def patch_lifecycle(lab: Lab) -> None:
    repo, base = lab.repository("main")
    mission, expected = lab.mission(repo, base, CHANGED, ("gone.txt",))
    before = owner_facts(repo)
    report = lab.cli("patch-candidate", repo, mission)
    assert "OWNER_OWNED" in report and "receipt VALID" in report, report
    path = Path(field(r"You own this repository: (.+)", report))
    assert owner_facts(repo) == before
    assert files(path) == expected
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    # Standalone: no alternates, no shared objects, no Bridge reference.
    assert (path / ".git").is_dir() and not (path / ".git/objects/info/alternates").exists()
    assert git(path, "for-each-ref", "refs/bridge") == b""
    commit = commit_locally(path, expected, head)
    snapshot = lab.root / "fresh-patch.zip"
    captured = json.loads(lab.cli("snapshot", path, snapshot))
    assert captured["head"] == commit
    with zipfile.ZipFile(snapshot) as archive:
        assert {name[6:]: archive.read(name) for name in archive.namelist()
                if name.startswith("files/")} == expected
    # Owner work after handoff is only observed, never changed.
    (path / "owner.txt").write_bytes(b"mine\n")
    owned = files(path, internal=True)
    assert "OWNER_ACTIVE" in lab.cli("recover-candidates")
    assert files(path, internal=True) == owned
    print(f"Patch Candidate: {head} -> {commit}; standalone, committed and freshly captured")


def section(lab: Lab, known: set[str]) -> str:
    """The settled report of the only Candidate that is not known yet."""
    lab.cli("recover-candidates")  # Reconciles; the next call must only repeat the result.
    new = [text for text in lab.cli("recover-candidates").strip().split("\n\n")
           if (match := re.search(r"Candidate (\S+) ·", text)) and match[1] not in known]
    assert len(new) <= 1, new
    return new[0] if new else ""


def candidates(lab: Lab) -> set[str]:
    return set(re.findall(r"Candidate (\S+) ·", lab.cli("recover-candidates")))


def patch_interruptions(lab: Lab) -> None:
    for stage, state in PATCH_STAGES.items():
        repo, base = lab.repository("main")
        mission, expected = lab.mission(repo, base, CHANGED, ("gone.txt",))
        before = owner_facts(repo)
        known, handed_off = candidates(lab), set((lab.state / "patch/.ready").glob("*"))
        lab.crash("patch", stage, repo, mission)
        report = section(lab, known)
        assert owner_facts(repo) == before, stage
        ready = set((lab.state / "patch/.ready").glob("*")) - handed_off
        assert f" · {state} · " in report, (stage, report)
        if state == "QUARANTINED":
            assert not ready, (stage, ready)
            print(f"Patch Candidate: process death at {stage}; preserved as {state}, no handoff")
            continue
        path, = ready
        assert files(path) == expected, stage
        commit_locally(path, expected, git(repo, "rev-parse", "HEAD").decode().strip())
        print(f"Patch Candidate: process death at {stage}; one verified handoff, {state}")


def mission_lifecycle(lab: Lab) -> None:
    for branch in ("main", "master"):
        repo, base = lab.repository(branch)
        mission, expected = lab.mission(repo, base, CHANGED, ("gone.txt",))
        before = owner_facts(repo)
        tip = git(repo, "rev-parse", f"refs/heads/{branch}")
        report = lab.cli("apply", repo, mission)
        assert "READY_FOR_OWNER_REVIEW" in report, report
        path = Path(field(r"Folder (.+)", report))
        candidate = field(r"Candidate (\S+)", report)
        assert owner_facts(repo) == before
        assert files(path) == expected
        head = tip.decode().strip()
        commit = commit_locally(path, expected, head)
        # Committing the Candidate moves neither the protected branch nor its checkout.
        assert git(repo, "rev-parse", f"refs/heads/{branch}") == tip
        assert owner_facts(repo) == before
        assert candidate in lab.cli("recover-candidates")
        print(f"Mission Candidate from {branch}: {head} -> {commit}; {branch} unchanged")


def mission_interruptions(lab: Lab) -> None:
    for stage, state in MISSION_STAGES.items():
        repo, base = lab.repository("main")
        mission, expected = lab.mission(repo, base, CHANGED, ("gone.txt",))
        before, known = owner_facts(repo), candidates(lab)
        lab.crash("mission", stage, repo, mission)
        report = section(lab, known)
        assert owner_facts(repo) == before, stage
        linked = git(repo, "worktree", "list", "--porcelain").decode().count("worktree ") - 1
        if not state:
            assert (report, linked) == ("", 0), (stage, report, linked)
        else:
            assert f" · {state}\n" in report and linked == 1, (stage, report, linked)
            if state == "READY_FOR_OWNER_REVIEW":
                assert files(Path(field(r"Folder (.+)", report))) == expected, stage
        print(f"Mission Candidate: process death at {stage}; {state or 'proven not created'}; "
              "Owner checkout unchanged")


def exact_baseline(lab: Lab, reference: Path) -> None:
    """One end-to-end mission on the exact approved source baseline."""
    repo = lab.root / "baseline"
    git(lab.root, "init", "-q", "--template=", "-b", "main", str(repo))
    git(repo, "fetch", "-q", "--no-tags", str(reference.resolve()), BASELINE)
    git(repo, "update-ref", "refs/heads/main", BASELINE)
    git(repo, "reset", "-q", "--hard")
    (repo / ".git/FETCH_HEAD").unlink(missing_ok=True)
    git(repo, "remote", "add", "origin", "https://example.invalid/owner/baseline.git")
    assert git(repo, "rev-parse", "HEAD^{tree}").decode().strip() == BASELINE_TREE
    base = files(repo)
    mission, expected = lab.mission(repo, base, {"docs/candidate-qualification.txt": b"baseline\n"}, ())
    before = owner_facts(repo)
    # The checkout may have CRLF where a blob has LF. So compare the commit with the real blobs.
    blobs = {name: git(repo, "cat-file", "blob", f"{BASELINE}:{name}") for name in base}
    blobs["docs/candidate-qualification.txt"] = b"baseline\n"
    for command in ("apply", "patch-candidate"):
        report = lab.cli(command, repo, mission)
        path = Path(field(r"(?:Folder|You own this repository:) (.+)", report))
        assert files(path) == expected and owner_facts(repo) == before
        commit = commit_locally(path, blobs, BASELINE)
        print(f"Exact baseline {BASELINE} ({command}): {len(expected)} files verified; local commit {commit}")


def qualify(package: Path, commit: str, reference: Path | None) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        lab = Lab(Path(temporary).resolve(), package, commit)
        original = files(lab.stable)
        mission_lifecycle(lab)
        mission_interruptions(lab)
        patch_lifecycle(lab)
        patch_interruptions(lab)
        if reference is not None:
            exact_baseline(lab, reference)
        current = {name: data for name, data in files(lab.stable).items() if "__pycache__" not in name}
        assert current == original
    print(f"CANDIDATE_LIFECYCLES_VERIFIED {commit} {sys.platform} {sys.version.split()[0]} "
          f"{subprocess.check_output(['git', '--version'], text=True).strip()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("archive", type=Path)
    parser.add_argument("commit")
    parser.add_argument("--reference", type=Path)
    arguments = parser.parse_args()
    qualify(arguments.archive.resolve(), arguments.commit, arguments.reference)
