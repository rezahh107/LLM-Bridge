"""Qualify the Stage lifecycle and the general exchange of an extracted package, using only its CLI.

    python tests/qualify_stage_lifecycle.py ZIP COMMIT

Two rounds run against a real bare origin: one applied and committed by the
Owner, and one built, pushed and confirmed by Bridge. The Owner's Git converts
line endings, as Git for Windows does by default. Plain Git is the oracle.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import zipfile

from qualify_candidate_lifecycles import Lab, git

STAGE = "QA-STG-001"


def contents(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def qualify(package: Path, commit: str) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        root = Path(temporary).resolve()
        lab = Lab(root, package, commit)
        config = root / "owner.gitconfig"
        config.write_text("[user]\n\tname = Stage Owner\n\temail = owner@example.invalid\n"
                          "[core]\n\tautocrlf = true\n", encoding="utf-8")
        lab.environment = {**{key: value for key, value in lab.environment.items() if not key.upper().startswith("GIT_")},
                           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(config)}
        origin, repo, out = root / "origin.git", root / "Development Checkout", root / "out"
        out.mkdir()
        git(root, "init", "-q", "--bare", "-b", "main", str(origin))
        git(root, "init", "-q", "-b", "main", str(repo))
        git(repo, "config", "core.autocrlf", "true")
        for name, data in ((".gitattributes", b"* text=auto\n*.sh text eol=lf\n"), ("notes.txt", b"one\r\ntwo\r\n"),
                           ("run.sh", b"#!/bin/sh\n"), ("image.bin", bytes(range(256)))):
            (repo / name).write_bytes(data)
        git(repo, "-c", "core.autocrlf=true", "add", "-A")
        git(repo, "commit", "-q", "-m", "base")
        git(repo, "remote", "add", "origin", str(origin))
        git(repo, "push", "-q", "origin", "main")
        git(repo, "switch", "-q", "-c", "stage/" + STAGE)
        git(repo, "push", "-q", "-u", "origin", "stage/" + STAGE)

        def capture(expected: str) -> tuple[Path, dict[str, object]]:
            head = git(repo, "rev-parse", "HEAD").decode().strip()
            report = lab.cli("stage-capture", repo, out)
            path = out / f"{STAGE}_SNAP_{head[:7]}.zip"
            document = json.loads(contents(path)["snapshot.json"])
            if document["identity_check"]["result"] != expected or expected not in report:
                raise AssertionError(report)
            if document["binary_files"] != [{"path": "image.bin", "size": 256}] or document["head"] != head:
                raise AssertionError(document)
            return path, document

        def build(snapshot: Path, mission: str, changes: dict[str, bytes]) -> tuple[Path, str]:
            work = root / ("work-" + mission)
            for name, data in contents(snapshot).items():
                if name.startswith("files/"):
                    (work / name[6:]).parent.mkdir(parents=True, exist_ok=True)
                    (work / name[6:]).write_bytes(data)
            for name, data in changes.items():
                (work / name).write_bytes(data)
            lab.cli("stage-mission", snapshot, work, mission, "r1", out, "--commit", f"Round {mission}")
            path, = out.glob(f"{STAGE}_{mission}-r1_*.zip")
            return path, f"{path.stem}_{hashlib.sha256(path.read_bytes()).hexdigest()[:12]}_APPROVED"

        snapshot, _ = capture("BASELINE")
        mission, key = build(snapshot, "M1", {"notes.txt": b"one\r\nthree\r\n", "new.txt": b"new\r\n"})
        before = (repo / ".git/index").read_bytes()
        lab.cli("stage-apply", repo, mission, key.replace("_APPROVED", "_NOREVIEW") + "x", code=3)
        lab.cli("stage-apply", repo, mission, f"`APPLY-KEY: {key}`")
        if ((repo / ".git/index").read_bytes(), (repo / "notes.txt").read_bytes()) != (before, b"one\r\nthree\r\n"):
            raise AssertionError("The Owner's index changed, or the applied bytes differ.")
        git(repo, "-c", "core.autocrlf=true", "add", "-A")
        git(repo, "commit", "-q", "-m", "Round M1")
        git(repo, "push", "-q", "origin", "stage/" + STAGE)
        if git(repo, "cat-file", "blob", "HEAD:notes.txt") != b"one\nthree\n":
            raise AssertionError("The independent commit has other bytes.")
        snapshot, document = capture("MATCH")
        if document["last_applied"]["mission_zip_sha256"] != hashlib.sha256(mission.read_bytes()).hexdigest():
            raise AssertionError(document["last_applied"])
        lab.cli("stage-apply", repo, mission, key, code=3)  # The same mission is stale now.
        print("Round 1: applied by Bridge, committed by the Owner, confirmed as MATCH")

        mission, key = build(snapshot, "M2", {"run.sh": b"#!/bin/sh\necho two\n"})
        request = root / "request.zip"
        with zipfile.ZipFile(request, "w") as archive:
            archive.writestr("manifest.json", json.dumps({
                "schema": "llm-bridge-exchange/1", "exchange_id": "QA-1", "stage_id": STAGE, "mission_id": "M2", "rev": 1}))
            archive.writestr("requests.json", json.dumps([
                {"id": "build", "op": "git.candidate", "args": {"mission": mission.name, "key": key}},
                {"id": "push", "op": "git.push", "args": {"stage_id": {"$ref": "build.output.stage_id"}}},
                {"id": "broken", "op": "git.inspect", "args": {"what": "nothing"}},
                {"id": "status", "op": "git.inspect", "args": {"what": "status"}}]))
            archive.write(mission, "payload/" + mission.name)
        head = git(repo, "rev-parse", "HEAD").decode().strip()
        for allowed, wanted in (((), ["NOT_AUTHORIZED", "SKIPPED", "FAILED", "OK"]),
                                (("--allow", "build", "--allow", "push"), ["OK", "OK", "FAILED", "OK"])):
            report = lab.cli("exchange", request, out, "--repo", repo, *allowed, code=6)
            answer = contents(Path(report.split(": ", 1)[1].strip().splitlines()[0]))
            results = json.loads(answer["results.json"])
            if [result["status"] for result in results] != wanted or not report.startswith("PARTIAL"):
                raise AssertionError(results)
        pushed = git(origin, "rev-parse", "stage/" + STAGE).decode().strip()
        if (pushed != results[0]["output"]["commit"] or git(repo, "rev-parse", "HEAD").decode().strip() != head
                or git(origin, "log", "-1", "--format=%P|%an|%s", pushed).decode().strip() != f"{head}|Stage Owner|Round M2"
                or git(origin, "cat-file", "blob", pushed + ":run.sh") != b"#!/bin/sh\necho two\n"):
            raise AssertionError("The pushed commit differs from the mission.")
        git(repo, "merge", "-q", "--ff-only", pushed)
        _, document = capture("MATCH")
        if document["last_applied"]["mission"] != "M2":
            raise AssertionError(document["last_applied"])
        print("Round 2: built, pushed and read back by Bridge; partial exchange reported as PARTIAL")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("package", type=Path)
    parser.add_argument("commit")
    options = parser.parse_args()
    qualify(options.package.resolve(), options.commit)
    print("STAGE LIFECYCLE QUALIFIED")
