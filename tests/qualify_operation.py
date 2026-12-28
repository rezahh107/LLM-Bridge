"""Qualify an extracted package and independently consume its actual handoffs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import zipfile


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-C", str(repo), "-c", "user.name=Bridge Qualification",
         "-c", "user.email=bridge@example.invalid", *args],
    )


def cli(tool, *args, code=0):
    result = subprocess.run([sys.executable, "-X", "utf8", tool, *map(str, args)],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == code, result.stdout + result.stderr
    return result.stdout + result.stderr


def read_files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts}


def start_gui(stable, repo):
    """Use the packaged Tk widgets with controlled file selection."""
    sys.path.insert(0, str(stable))
    import tkinter as tk
    import app

    # The module under test must be the one that was packaged, with its own Quick Guide.
    assert Path(app.__file__).resolve().parent == Path(stable).resolve(), app.__file__
    assert app.guide_path() == Path(stable).resolve() / "QUICK_GUIDE.html" and app.guide_path().is_file()
    window = tk.Tk()
    interface = app.App(window)
    with patch.object(app.filedialog, "askdirectory", return_value=str(repo)):
        interface.select()
    return app, window, interface


def gui_operation(gui, path=None, *, apply=False, sync=False, button=None):
    app, window, interface = gui
    picker = "askopenfilename" if apply or button else "asksaveasfilename"
    with patch.object(app.filedialog, picker, return_value=str(path)):
        if button:
            wanted, = [b for b in interface.buttons if b.cget("text") == button]
            wanted.invoke()
        elif sync:
            button, = [b for b in interface.buttons if b.cget("text") == "Sync repository"]
            button.invoke()
        elif apply:
            interface.receive()
        else:
            interface.capture()
    assert interface.busy
    assert all(b.instate(["disabled"]) for b in interface.buttons)
    deadline = time.monotonic() + 45
    while interface.busy and time.monotonic() < deadline:
        window.update()
        time.sleep(0.02)
    assert not interface.busy, "Packaged GUI did not finish in time"
    assert all(b.instate(["!disabled"]) for b in interface.buttons)
    report = interface.technical_report().strip()
    # The summary banner sits above the technical report and must never be part of Copy result.
    assert report and interface.report.get("1.0", "end").strip().endswith(report)
    interface.copy.invoke()
    copied = window.clipboard_get().replace("\r\n", "\n")
    assert copied == report
    assert interface.banner is not None and not any(line in copied for line in interface.banner)
    return report


def candidate_rounds(lab, owner, repo, gui):
    """From main, both product paths give a separate checkout and change nothing else."""
    git(repo, "switch", "-q", "-c", "main")
    git(repo, "remote", "set-url", "origin", "https://example.invalid/owner/repo.git")
    base = {name: data for name, data in read_files(repo).items() if not name.startswith("private/")}
    before = (read_files(repo), git(repo, "rev-parse", "HEAD"), (repo / ".git/index").read_bytes())
    snap, work, mission = (lab / "candidate" / name for name in ("snapshot.zip", "work", "mission.zip"))
    snap.parent.mkdir()
    cli(owner, "snapshot", repo, snap)
    cli(owner, "unpack", snap, work)
    (work / "note").write_bytes(b"from a Candidate\n")
    cli(owner, "mission", snap, work, "Candidate round", mission)
    expected = base | {"note": b"from a Candidate\n"}
    # An ignored private file would silently be missing from a standalone repository.
    refusal = cli(owner, "patch-candidate", repo, mission, code=3)
    assert "ignored local files" in refusal and "private/" in refusal
    for command, label in (("apply", "Folder "), ("patch-candidate", "You own this repository: ")):
        if command == "patch-candidate":
            (repo / "private").rename(lab / "candidate/private")
            before = (read_files(repo), *before[1:])
        if gui and command == "apply":
            report = gui_operation(gui, mission, apply=True)
        elif gui:
            # A developer's installed Desktop must not open during qualification.
            with patch.object(gui[0].bridge.candidate_module("patch_candidate"), "find_desktop", return_value=None):
                report = gui_operation(gui, mission, button="Prepare Patch Candidate")
        else:
            report = cli(owner, command, repo, mission)
        line, = [line for line in report.splitlines() if label in line]
        path = Path(line.split(label, 1)[1].strip())
        assert read_files(path) == expected
        assert (read_files(repo), git(repo, "rev-parse", "HEAD"), (repo / ".git/index").read_bytes()) == before
        assert "Candidate round" in report
        git(path, "add", "-A")
        git(path, "commit", "-qm", "Candidate round")
        assert git(path, "cat-file", "blob", "HEAD:note") == expected["note"]
        assert git(path, "status", "--porcelain") == b""
        assert git(repo, "rev-parse", "refs/heads/main") == before[1]
    recovered = gui_operation(gui, button="Recover Candidates") if gui else cli(owner, "recover-candidates")
    assert "READY_FOR_OWNER_REVIEW" in recovered or "OWNER_OWNED" in recovered, recovered
    print(f"Candidates from main through the packaged {'GUI' if gui else 'CLI'}: "
          "both committed; main and its checkout unchanged")


def wait_for(gui, seconds=90):
    _, window, interface = gui
    deadline = time.monotonic() + seconds
    while interface.busy and time.monotonic() < deadline:
        window.update()
        time.sleep(0.02)
    assert not interface.busy, "Packaged GUI did not finish in time"
    window.update()


def recovery_lifecycle(lab, owner, gui):
    """Real core, packaged window: a direct apply needs review, stays locked, and is released by evidence."""
    app, window, interface = gui
    repo = lab / "recovery" / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "--template=", "-b", "recovery-lab")
    git(repo, "config", "core.autocrlf", "false")
    (repo / "bin").write_bytes(b"first\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Base")
    snap, work, mission = (lab / "recovery" / name for name in ("snapshot.zip", "work", "mission.zip"))
    cli(owner, "snapshot", repo, snap)
    cli(owner, "unpack", snap, work)
    (work / "bin").write_bytes(b"second\n")
    cli(owner, "mission", snap, work, "Recovery lab", mission)
    with patch.object(app.filedialog, "askdirectory", return_value=str(repo)):
        interface.select()
    window.update()
    actions = [b for b in interface.buttons if b.cget("text") in (
        "Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate")]
    assert len(actions) == 4 and all(b.instate(["!disabled"]) for b in actions)
    # The verification record cannot be written, so the apply ends as REVIEW_REQUIRED. Nothing else
    # is left behind in the recovery slot, which is what a later recovery has to work with.
    with patch.object(app.bridge, "finish_recovery", return_value=app.bridge.Readiness.REVIEW_REQUIRED), \
            patch.object(app.filedialog, "askopenfilename", return_value=str(mission)):
        interface.receive()
        wait_for(gui)
    assert "REVIEW_REQUIRED" in interface.clip and interface.lifecycle == "review", interface.clip
    assert interface.recovery_locked and interface.recovery_shown
    assert all(b.instate(["disabled"]) for b in actions)
    assert interface.copy_commit.instate(["disabled"]) and interface.commit_message == ""
    assert (repo / "bin").read_bytes() == b"second\n"
    # A fresh window after restart must still detect the durable on-disk recovery slot and stay locked.
    restarted_window = app.tk.Tk()
    try:
        restarted = app.App(restarted_window)
        with patch.object(app.filedialog, "askdirectory", return_value=str(repo)):
            restarted.select()
        restarted_window.update()
        assert restarted.recovery_locked and restarted.recovery_shown
        restarted_actions = [b for b in restarted.buttons if b.cget("text") in (
            "Sync repository", "Capture for specialist", "Apply mission", "Prepare Patch Candidate")]
        assert all(b.instate(["disabled"]) for b in restarted_actions)
        if restarted.poll_job is not None:
            restarted_window.after_cancel(restarted.poll_job)
    finally:
        restarted_window.destroy()
    # The core cannot prove the original state, so recovery is incomplete and the lock stays.
    interface.recovery_button.invoke()
    wait_for(gui)
    assert interface.recovery_locked and interface.recovery_shown
    assert all(b.instate(["disabled"]) for b in actions)
    assert interface.lifecycle in ("review", "recovery"), interface.lifecycle
    # The Owner discards the changes in GitHub Desktop. Only now can recovery be proven complete.
    git(repo, "reset", "--hard", "-q")
    assert (repo / "bin").read_bytes() == b"first\n"
    interface.recovery_button.invoke()
    wait_for(gui)
    assert not interface.recovery_locked and not interface.recovery_shown, interface.clip
    assert all(b.instate(["!disabled"]) for b in actions)
    # Packaged write-ahead external-effect durability: hard-killed subprocess leaves in_flight record;
    # fresh packaged App converts it to unknown, blocks literal & $ref retries from clone_b, and reconciles cleanly.
    stable_dir = Path(app.__file__).resolve().parent
    clone_a = lab / "ext-clone-a"
    clone_b = lab / "ext-clone-b"
    other = lab / "ext-other"
    for target_repo, origin_url in (
            (clone_a, "https://github.com/Owner/Repo.git"),
            (clone_b, "git@github.com:Owner/Repo.git"),
            (other, "https://github.com/Owner/Other.git")):
        target_repo.mkdir(parents=True, exist_ok=True)
        git(target_repo, "init", "-q", "--template=", "-b", "stage/ABC-STG-001")
        git(target_repo, "remote", "add", "origin", origin_url)
    sentinel = lab / "ext-remote-pr.done"
    child_code = (
        "import os, sys, tkinter as tk\n"
        "from pathlib import Path\n"
        "from types import SimpleNamespace\n"
        f"sys.path.insert(0, {str(stable_dir)!r})\n"
        "os.environ['LLM_BRIDGE_STATE_DIR'] = sys.argv[1]\n"
        "import app\n"
        "repo = Path(sys.argv[2])\n"
        "sentinel = Path(sys.argv[3])\n"
        "w = tk.Tk()\n"
        "ui = app.App(w)\n"
        "ui.repo = repo\n"
        "ui.refresh_context()\n"
        "c = SimpleNamespace(name='c1', op='git.candidate', args={'mission': 'm.zip'})\n"
        "p = SimpleNamespace(name='pr1', op='github.write', args={'stage_id': {'$ref': 'c1.output.stage_id'}, 'base': 'main'})\n"
        "req = SimpleNamespace(steps=(c, p), effects=(c, p))\n"
        "approval = app.ExchangeApproval('qual-tok', id(req), frozenset({'c1', 'pr1'}))\n"
        "ui._approvals['qual-tok'] = approval\n"
        "def boom(*_a):\n"
        "    st = app.load_external_effects()\n"
        "    assert st.healthy and len(st.effects) == 2 and all(e.status == 'in_flight' for e in st.effects)\n"
        "    sentinel.write_text('PR_CREATED', encoding='utf-8')\n"
        "    print('READY', flush=True)\n"
        "    sys.stdin.read()\n"
        "ui.launch(boom, req, repo, repo.parent, frozenset({'c1', 'pr1'}), action='Run Exchange', approval=approval)\n"
        "sys.stdin.read()\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", child_code, os.environ["LLM_BRIDGE_STATE_DIR"], str(clone_a), str(sentinel)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        line = proc.stdout.readline().strip()
        assert line == "READY", proc.stderr.read()
        assert sentinel.is_file()
    finally:
        proc.kill()
        proc.wait(timeout=10)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream:
                stream.close()

    class FakeStep:
        def __init__(self, name, op, args):
            self.name, self.op, self.args = name, op, args

    class FakeReq:
        def __init__(self, steps):
            self.steps = steps

    literal_pr = FakeReq([FakeStep("w", "github.write", {"stage_id": "ABC-STG-001", "base": "main"})])
    chained_pr = FakeReq([
        FakeStep("c1", "git.candidate", {"mission": "m.zip"}),
        FakeStep("pr1", "github.write", {"stage_id": {"$ref": "c1.output.stage_id"}, "base": "main"}),
    ])
    w_ext = app.tk.Tk()
    try:
        ext_restarted = app.App(w_ext)
        w_ext.update()
        assert ext_restarted.external_shown and len(ext_restarted.external_store.effects) == 2
        assert all(e.status == "unknown" for e in ext_restarted.external_store.effects)
        assert all(app.INTERRUPTED_NOTE in e.guidance for e in ext_restarted.external_store.effects)
        assert app.check_external_retry_block(literal_pr, clone_b, frozenset({"w"})) is not None
        assert app.check_external_retry_block(chained_pr, clone_b, frozenset({"c1", "pr1"})) is not None
        assert app.check_external_retry_block(literal_pr, other, frozenset({"w"})) is None
        pr_eff = next(e for e in ext_restarted.external_store.effects if e.domain == "github_pr")
        assert ext_restarted.acknowledge_external(pr_eff.effect_id, pr_eff.target)
        assert [e.domain for e in ext_restarted.external_store.effects] == ["local_git_ref"]
        cand_eff = ext_restarted.external_store.effects[0]
        assert ext_restarted.acknowledge_external(cand_eff.effect_id, cand_eff.target)
        assert not ext_restarted.external_shown
        if ext_restarted.poll_job is not None:
            w_ext.after_cancel(ext_restarted.poll_job)
    finally:
        w_ext.destroy()
    print("Packaged GUI recovery: review lock, write-ahead crash recovery, cross-clone and $ref retry blocking verified")


def qualify(package, commit, *, use_gui=False):
    with tempfile.TemporaryDirectory() as temp:
        lab = Path(temp).resolve()
        os.environ["LLM_BRIDGE_STATE_DIR"] = str(lab / "state")
        with zipfile.ZipFile(package) as archive:
            root = archive.namelist()[0].split("/")[0]
            archive.extractall(lab)
        stable = lab / root
        assert (stable / "SOURCE.txt").read_bytes() == (commit + "\n").encode()
        owner = stable / "bridge.py"
        original_tool = owner.read_bytes()
        repo = lab / "development"
        repo.mkdir()
        git(repo, "init", "-q", "--template=", "-b", "qualification")
        git(repo, "config", "core.autocrlf", "false")
        remote = lab / "remote.git"
        git(repo, "init", "--bare", "--template=", "-b", "qualification", str(remote))
        git(repo, "remote", "add", "origin", str(remote))
        expected = {".gitignore": b"private/\n", "binary": b"\x00\xff\r\n",
                    "note": b"begin\n", "delete": b"old"}
        for path, data in expected.items():
            (repo / path).write_bytes(data)
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "Base")
        (repo / "private").mkdir()
        (repo / "private/local").write_bytes(b"private")
        git(repo, "push", "-u", "origin", "qualification")
        peer = lab / "peer"
        git(repo, "clone", str(remote), str(peer))
        git(peer, "config", "core.autocrlf", "false")
        (peer / "incoming").write_bytes(b"remote update\n")
        git(peer, "add", "incoming")
        git(peer, "commit", "-qm", "Remote update")
        git(peer, "push")
        remote_head = git(peer, "rev-parse", "HEAD").strip().decode()
        gui = start_gui(stable, repo) if use_gui else None
        if gui:
            app, _, interface = gui
            old_head = git(repo, "rev-parse", "HEAD")
            with patch.object(app.threading.Thread, "start", side_effect=RuntimeError("controlled start failure")):
                report = gui_operation(gui, sync=True)
            assert "did not start" in report and "RuntimeError" in report
            assert "could not confirm the result" not in report
            assert git(repo, "rev-parse", "HEAD") == old_head
            assert read_files(repo) == expected | {"private/local": b"private"}
            (repo / "note").write_bytes(b"local edit")
            report = gui_operation(gui, sync=True)
            assert "blocked" in report
            assert git(repo, "rev-parse", "HEAD") == old_head
            assert (repo / "note").read_bytes() == b"local edit"
            (repo / "note").write_bytes(expected["note"])
            report = gui_operation(gui, sync=True)
            assert "Synced by fast-forward" in report and remote_head in report
            expected["incoming"] = b"remote update\n"
            assert git(repo, "rev-parse", "HEAD").strip().decode() == remote_head
            assert git(repo, "write-tree").strip() == git(repo, "rev-parse", "HEAD^{tree}").strip()
            assert git(repo, "branch", "--show-current").strip() == b"qualification"
            assert git(repo, "status", "--porcelain") == b""
            assert read_files(repo) == expected | {"private/local": b"private"}
            assert "up to date" in gui_operation(gui, sync=True)
            assert interface.copy_commit.instate(["disabled"])
            print("Packaged GUI Sync: start failure, dirty rejection, fast-forward and up-to-date verified")

        for number in (1, 2):
            stage = lab / f"specialist-{number}"
            stage.mkdir()
            head = git(repo, "rev-parse", "HEAD").strip().decode()
            index = (repo / ".git/index").read_bytes()
            handoff = stage / "handoff.zip"
            captured = gui_operation(gui, handoff) if gui else cli(owner, "handoff", repo, handoff)
            assert head in captured
            with zipfile.ZipFile(handoff) as archive:
                assert set(archive.namelist()) == {
                    "snapshot.zip", "bridge.py", "git_runtime.py", "SPECIALIST.md"}
                assert archive.read("git_runtime.py") == (stable / "git_runtime.py").read_bytes()
                archive.extractall(stage)
            specialist = stage / "bridge.py"
            assert specialist.read_bytes() == original_tool
            snap, work, mission = (stage / p for p in ("snapshot.zip", "work", "mission.zip"))
            assert head in cli(specialist, "unpack", snap, work)
            assert read_files(work) == expected
            if number == 1:
                wanted = {"binary": b"\x00\xff\n", "فارسی": b""}
                deleted = ["delete"]
            else:
                wanted = {"note": b"second round\n"}
                deleted = []
            for name, data in wanted.items():
                (work / name).write_bytes(data)
            for name in deleted:
                (work / name).unlink()
            delete_args = [arg for name in deleted for arg in ("--delete", name)]
            cli(specialist, "mission", snap, work, f"Round {number}", mission, *delete_args)
            with zipfile.ZipFile(mission) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                assert manifest["head"] == head
                assert {c["path"] for c in manifest["changes"]} == set(wanted) | set(deleted)
                assert all(archive.read("files/" + name) == data for name, data in wanted.items())
            expected.update(wanted)
            for name in deleted:
                del expected[name]
            prediction = stage / "next-base.zip"
            with zipfile.ZipFile(prediction) as archive:
                predicted = {name[6:]: archive.read(name) for name in archive.namelist()
                             if name.startswith("files/")}
            assert predicted == expected
            cli(specialist, "unpack", prediction, stage / "wrong-base", code=3)
            if gui and number == 1:
                app, _, _ = gui
                save = app.bridge.save_file

                def fail_bin(path, *args, **kwargs):
                    if path.name == "binary":
                        raise PermissionError("controlled Windows qualification failure")
                    return save(path, *args, **kwargs)

                original = read_files(repo)
                with patch.object(app.bridge, "save_file", side_effect=fail_bin):
                    report = gui_operation(gui, mission, apply=True)
                assert "ROLLED_BACK" in report and "Continuation READY" in report
                assert read_files(repo) == original
                assert (repo / ".git/index").read_bytes() == index
                assert git(repo, "rev-parse", "HEAD").strip().decode() == head
            result = gui_operation(gui, mission, apply=True) if gui else cli(owner, "apply", repo, mission)
            assert "Continuation READY" in result
            assert read_files(repo) == expected | {"private/local": b"private"}
            assert git(repo, "rev-parse", "HEAD").strip().decode() == head
            assert (repo / ".git/index").read_bytes() == index
            cli(owner, "apply", repo, mission, code=3)
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", f"Round {number}")
            assert all(git(repo, "cat-file", "blob", f"HEAD:{name}") == data
                       for name, data in expected.items())
            assert git(repo, "status", "--porcelain") == b""
            changed_head = git(repo, "rev-parse", "HEAD").strip().decode()
            assert changed_head != head
            fresh = stage / "fresh.zip"
            assert changed_head in cli(owner, "snapshot", repo, fresh)
            with zipfile.ZipFile(fresh) as archive:
                files = {name[6:]: archive.read(name) for name in archive.namelist()
                         if name.startswith("files/")}
            assert files == expected
            assert "differs" in cli(owner, "apply", repo, mission, code=3)
            print(f"Round {number}: {head} -> {changed_head}; real Git and fresh capture verified")
        candidate_rounds(lab, owner, repo, gui)
        if gui:
            recovery_lifecycle(lab, owner, gui)
            gui[1].destroy()
        assert owner.read_bytes() == original_tool
        with package.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        print(f"Operational ZIP {digest}; SOURCE {commit}; Handoff tool "
              f"{hashlib.sha256(original_tool).hexdigest()}; "
              f"{sys.platform} {sys.version.split()[0]}; {git(repo, '--version').decode().strip()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("commit")
    parser.add_argument("--gui", action="store_true")
    args = parser.parse_args()
    qualify(args.archive.resolve(), args.commit, use_gui=args.gui)
