"""A real Owner repository with a real bare origin, and hand-built Stage packages. Test-only."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from candidate_fixtures import git, tree
from git_runtime import GitRuntime
import stage_lifecycle

STAGE = "ABC-STG-002"
BINARY = bytes(range(256))


def build_zip(manifest, files, *, extra=()):
    """An independent writer: production code never builds the packages that it is tested with."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", manifest if isinstance(manifest, (str, bytes)) else json.dumps(manifest))
        for path, data in files.items():
            archive.writestr("files/" + path, data)
        for name, data in extra:
            archive.writestr(name, data)
    return stream.getvalue()


def read_zip(path):
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


class StageCase(unittest.TestCase):
    BASE = {".gitattributes": b"* text=auto\n", "a.txt": b"alpha\n", "keep.txt": b"keep\n",
            "folder/data.bin": BINARY, "folder/gone.txt": b"remove me\n",
            ".github/workflows/ci.yml": b"on: push\n"}

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.origin, self.repo, self.out = (self.root / name for name in ("origin.git", "repo", "out"))
        self.out.mkdir()
        self.runtime = GitRuntime()
        self.addCleanup(self.runtime.close)
        git(self.root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(self.root, "init", "-q", "-b", "main", str(self.repo))
        for key, value in (("user.name", "Owner"), ("user.email", "owner@example.invalid"),
                           ("core.autocrlf", "false")):
            git(self.repo, "config", key, value)
        git(self.repo, "remote", "add", "origin", str(self.origin))
        self.base = self.commit(self.BASE, "base")
        git(self.repo, "push", "-q", "origin", "main")
        self.start_stage()

    def start_stage(self, stage=STAGE):
        self.branch = "stage/" + stage
        git(self.repo, "switch", "-q", "-c", self.branch)
        self.push()

    # ---------------------------------------------------------------- the Owner's own Git work

    def write(self, files):
        for path, data in files.items():
            full = self.repo / path
            if data is None:
                full.unlink()
            else:
                full.parent.mkdir(parents=True, exist_ok=True)
                full.write_bytes(data)

    def commit(self, files, message="change"):
        self.write(files)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", message)
        return self.head

    @property
    def head(self):
        return git(self.repo, "rev-parse", "HEAD").strip()

    def push(self):
        git(self.repo, "push", "-q", "--force", "origin", f"HEAD:refs/heads/{self.branch}")
        git(self.repo, "fetch", "-q", "origin")

    def advance_main(self, files):
        """Somebody else commits on origin/main."""
        clone = self.root / f"peer-{len(list(self.root.iterdir()))}"
        git(self.root, "clone", "-q", str(self.origin), str(clone))
        for path, data in files.items():
            (clone / path).parent.mkdir(parents=True, exist_ok=True)
            (clone / path).write_bytes(data)
        git(clone, "add", "-A")
        git(clone, "commit", "-q", "-m", "main moves")
        git(clone, "push", "-q", "origin", "main")
        return git(clone, "rev-parse", "HEAD").strip()

    # ---------------------------------------------------------------- packages

    def make(self, changes, name="M1-r1", *, stage=STAGE, base=None, review="APPROVED", key=None,
             manifest=None, extra=(), filename=None):
        """Write one mission ZIP from {path: (status, bytes)} and return its path and key."""
        base = base or self.head
        mission, rev = name.split("-r")
        document = {"version": 3, "stage_id": stage, "mission": mission, "rev": "r" + rev, "base_head": base,
                    "changes": [{"path": path, "status": status} for path, (status, _) in changes.items()]}
        document.update(manifest or {})
        raw = build_zip(document, {path: data for path, (status, data) in changes.items() if status != "D"},
                        extra=extra)
        title = f"{stage}_{name}_{base[:7]}"
        folder = self.root / f"mission-{len(list(self.root.iterdir()))}"
        folder.mkdir()
        path = folder / (filename or title + ".zip")
        path.write_bytes(raw)
        return path, key or f"{title}_{hashlib.sha256(raw).hexdigest()[:12]}_{review}"

    def apply(self, mission, **options):
        return stage_lifecycle.apply_mission(self.repo, *mission, runtime=self.runtime,
                                             operational=self.root / "bridge", **options)

    def capture(self, folder=None):
        if folder is None:
            folder = self.out / str(len(list(self.out.iterdir())))
            folder.mkdir()
        self.notices = []
        result = stage_lifecycle.capture(self.repo, folder, runtime=self.runtime, notify=self.notices.append)
        self.captured = read_zip(result.path)
        self.assertEqual(json.loads(self.captured["snapshot.json"]), result.meta)
        return result.meta

    def check(self):
        return self.capture()["identity_check"]

    def state(self, stage=STAGE):
        path = self.repo / ".git/llm-bridge" / f"{stage}.json"
        return json.loads(path.read_bytes()) if path.exists() else None

    def everything(self):
        """Every byte in the repository except the lock file, whose presence alone changes nothing."""
        return {path: data for path, data in tree(self.repo).items() if path != ".git/llm-bridge.lock"}
