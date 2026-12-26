"""Protocol 3 Extended packages: names, APPLY-KEY, paths, Stage Missions and Stage Snapshots.

Nothing here reads or changes a repository. The writer is strict, and the
Snapshot reader is tolerant only where an older or repacked copy is unambiguous.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import zipfile
import zlib

import bridge
from bridge import Rejected

STAGE_ID = r"[A-Z0-9]+-STG-[0-9]{3}[A-Z]?"
_ZIP_NAME = re.compile(rf"({STAGE_ID})_(M[0-9]+)-r([0-9]+)_([0-9a-f]{{7}})(?: ?\([0-9]+\))?\.zip")
_KEY = re.compile(rf"({STAGE_ID})_(M[0-9]+)-r([0-9]+)_([0-9a-f]{{7}})_([0-9a-f]{{12}})_(APPROVED|NOREVIEW)")
_REVISION = re.compile(r"r?([0-9]+)")
STAGE_BRANCH_PREFIX = "stage/"
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
BINARY_PROBE = 8000  # Git looks for a NUL in the same number of leading bytes.
# Files that configure CI. Scripts and tests that CI runs are project files and cannot be listed here.
CI_DIRECTORIES = (".github/workflows/", ".github/actions/", "ci/", ".circleci/", ".buildkite/", ".woodpecker/")
CI_FILES = {".gitlab-ci.yml", "azure-pipelines.yml", "bitbucket-pipelines.yml", "jenkinsfile", ".travis.yml",
            "appveyor.yml", ".appveyor.yml", ".drone.yml", ".woodpecker.yml"}
# Written so that Python and Git's extended regular expressions read it alike. These forms almost never
# occur in ordinary code. ci_result.SECRETS also has "://user:password@" and "password=", but only to
# redact short messages: here a match refuses a transfer, and normal code, tests and documentation
# are full of both. The history of Bridge itself has such URLs and could not be bundled any more.
CREDENTIAL_PATTERN = ("gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{60}|AKIA[0-9A-Z]{16}"
                      "|xox[abeprs]-[0-9]+-[0-9A-Za-z-]{20,}"
                      "|eyJ[A-Za-z0-9_-]{10,}\\.eyJ[A-Za-z0-9_-]{10,}\\.[A-Za-z0-9_-]{20,}"
                      "|-----BEGIN ([A-Z]+ )?PRIVATE KEY-----")
CREDENTIAL = re.compile(CREDENTIAL_PATTERN.encode("ascii"))


@dataclass(frozen=True)
class MissionName:
    stage_id: str
    mission: str
    rev: int
    base: str  # The first seven digits of the base commit.

    @property
    def order(self) -> tuple[int, int]:
        """Missions are ordered by number first, then by revision."""
        return mission_order(self.mission, self.rev)

    @property
    def canonical(self) -> str:
        return f"{self.stage_id}_{self.mission}-r{self.rev}_{self.base}"


@dataclass(frozen=True)
class ApplyKey:
    name: MissionName
    zip_prefix: str
    review: str

    def __str__(self) -> str:
        return f"{self.name.canonical}_{self.zip_prefix}_{self.review}"


@dataclass(frozen=True)
class StageMission:
    name: MissionName
    base_head: str  # 40 digits, or the 7 digits that the file name also has.
    changes: tuple[tuple[str, str], ...]  # (status, path) in path order.
    payload: dict[str, bytes]
    manifest: dict[str, object]
    review: str
    zip_sha256: str

    @property
    def commit_message(self) -> str:
        text = self.manifest.get("commit")
        if isinstance(text, str) and text.strip() and "\0" not in text:
            return text
        return f"{self.name.stage_id} {self.name.mission}-r{self.name.rev}"


def mission_order(mission: str, rev: int) -> tuple[int, int]:
    return int(mission[1:]), rev


def parse_stage_id(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(STAGE_ID, value):
        raise Rejected(f"BAD_STAGE_ID: {value!r} is not a Stage-ID.")
    return value


def stage_of_branch(branch: str | None) -> str | None:
    """Return the Stage-ID of an exact ``stage/<Stage-ID>`` branch."""
    if branch is None or not branch.startswith(STAGE_BRANCH_PREFIX):
        return None
    name = branch.removeprefix(STAGE_BRANCH_PREFIX)
    return name if re.fullmatch(STAGE_ID, name) else None


def parse_zip_name(name: str) -> MissionName | None:
    """Read a Stage Mission file name. A browser suffix such as " (1)" has no meaning."""
    match = _ZIP_NAME.fullmatch(name)
    return MissionName(match[1], match[2], int(match[3]), match[4]) if match else None


def clean_key(text: str) -> str:
    """Remove only what copying a key adds around it, never a part of the key itself."""
    value = text
    while True:
        trimmed = value.strip().strip("`").strip()
        trimmed = re.sub(r"\AAPPLY-KEY\s*:", "", trimmed, flags=re.IGNORECASE)
        if trimmed == value:
            return value
        value = trimmed


def parse_key(text: str) -> ApplyKey:
    match = _KEY.fullmatch(clean_key(text)) if isinstance(text, str) else None
    if not match:
        raise Rejected("BAD_APPLY_KEY: Paste the complete APPLY-KEY from the review result.")
    return ApplyKey(MissionName(match[1], match[2], int(match[3]), match[4]), match[5], match[6])


def clean_path(path: object) -> str:
    """Return the repository path. Only one exact leading "./" is removed."""
    if not isinstance(path, str):
        raise Rejected("BAD_PATH: Every path must be a string.")
    value = path.removeprefix("./")
    parts = value.split("/")
    if ("\\" in value or re.match(r"[A-Za-z]:", value) or any(ord(char) < 32 for char in value)
            or any(part in {"", ".", ".."} for part in parts) or parts[0].casefold() == ".git"):
        raise Rejected(f"BAD_PATH: {path!r} is not a safe repository path.")
    try:
        bridge.path_parts(value)  # Names that Windows cannot keep apart or create.
    except Rejected as error:
        raise Rejected(f"BAD_PATH: {error}") from None
    return value


def unique_paths(paths) -> list[str]:
    cleaned, seen = [], set()
    for path in map(clean_path, paths):
        if path.lower() in seen:
            raise Rejected(f"DUPLICATE_PATH: {path!r} occurs more than once.")
        seen.add(path.lower())
        cleaned.append(path)
    return cleaned


def is_ci_path(path: str) -> bool:
    """Decide without regard to case, because Windows and macOS checkouts ignore it."""
    folded = path.casefold()
    return folded.startswith(CI_DIRECTORIES) or folded in CI_FILES


def is_binary(data: bytes) -> bool:
    return b"\0" in data[:BINARY_PROBE]


def same_text(old: bytes, new: bytes) -> bool:
    """Only the line endings of text may differ; every byte of a binary file counts."""
    if is_binary(old) or is_binary(new):
        return old == new
    return old.replace(b"\r\n", b"\n") == new.replace(b"\r\n", b"\n")


def revision(value: object) -> int:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and (match := _REVISION.fullmatch(value)):
        return int(match[1])
    raise Rejected("BAD_MANIFEST: rev must be a number such as 1 or \"r1\".")


def read_entries(raw: bytes) -> dict[str, bytes]:
    """Read every member of a bounded ZIP that holds only plain, distinct files."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
            if len(members) > bridge.MAX_FILES + 2 or sum(item.file_size for item in members) > bridge.LIMIT:
                raise Rejected("The archive exceeds the file count or 256 MiB limit.")
            entries = {}
            for item in members:
                name, mode = item.orig_filename, stat.S_IFMT(item.external_attr >> 16)
                if (name != item.filename or name in entries or item.is_dir() or mode not in (0, stat.S_IFREG)
                        or item.external_attr & 0x410 or item.flag_bits & 1):
                    raise Rejected(f"Unsupported or duplicate archive entry {name!r}.")
                entries[name] = archive.read(item)
            return entries
    except (OSError, zipfile.BadZipFile, UnicodeError, RuntimeError, NotImplementedError, EOFError, zlib.error) as error:
        raise Rejected(f"Cannot read the ZIP. {bridge.diagnostic(error)}") from error


def credential_parts(entries: dict[str, bytes]) -> list[str]:
    """Name every part that looks like it has a credential. The parts must be uncompressed."""
    return sorted(name for name, data in entries.items() if CREDENTIAL.search(data))


def require_clean_manifest(manifest: dict[str, object]) -> None:
    """The manifest reaches the commit message, the stage record and every later Snapshot."""
    try:
        data = bridge.encode(manifest)  # Decoded text, so an escape sequence hides nothing.
    except UnicodeEncodeError:
        raise Rejected("BAD_MANIFEST: manifest.json has text that is not valid Unicode.") from None
    if CREDENTIAL.search(data):
        raise Rejected("CREDENTIAL_FOUND: manifest.json looks like it contains a credential.")


def read_document(data: bytes, name: str) -> dict[str, object]:
    try:
        if len(data) > bridge.MAX_METADATA:
            raise Rejected("Archive metadata exceeds 16 MiB.")
        document = json.loads(data.decode("utf-8-sig"), object_pairs_hook=bridge.json_object)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise Rejected(f"BAD_MANIFEST: {name} is not valid UTF-8 JSON.") from error
    if not isinstance(document, dict) or type(document.get("version")) is not int or document["version"] != 3:
        raise Rejected(f"BAD_MANIFEST: {name} is not a Protocol 3 document.")
    return document


# ------------------------------------------------------------------ Stage Mission


def read_mission(filename: str, raw: bytes, key_text: str) -> StageMission:
    """Check everything that the name, the bytes, the manifest and the key can prove together."""
    name = parse_zip_name(filename)
    if name is None:
        raise Rejected(f"BAD_ZIP_NAME: {filename!r} is not named like a Stage Mission.")
    key = parse_key(key_text)
    if key.name != name:
        raise Rejected(f"KEY_MISMATCH: The APPLY-KEY belongs to {key.name.canonical}, "
                       f"but the ZIP is {name.canonical}.")
    sha256 = hashlib.sha256(raw).hexdigest()
    if sha256[:12] != key.zip_prefix:
        raise Rejected("ZIP_HASH_MISMATCH: These are not the ZIP bytes that the APPLY-KEY names.")
    entries = read_entries(raw)
    if "manifest.json" not in entries:
        raise Rejected("BAD_MANIFEST: The ZIP has no manifest.json.")
    manifest = read_document(entries.pop("manifest.json"), "manifest.json")
    require_clean_manifest(manifest)
    base_head = manifest.get("base_head")
    if not isinstance(base_head, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{7}", base_head):
        raise Rejected("BAD_MANIFEST: base_head is not a commit identifier.")
    found = (manifest.get("stage_id"), manifest.get("mission"), revision(manifest.get("rev")), base_head[:7])
    if found != (name.stage_id, name.mission, name.rev, name.base):
        raise Rejected("MANIFEST_MISMATCH: stage_id, mission, rev or base_head differs from the ZIP name.")
    changes = read_changes(manifest.get("changes"))
    wanted = {"files/" + path for status, path in changes if status != "D"}
    if entries.keys() != wanted:
        difference = ", ".join(sorted(entries.keys() ^ wanted)[:5])
        raise Rejected(f"ZIP_CONTENT_DIFFERS_FROM_MANIFEST: {difference}")
    if key.review == "NOREVIEW" and (guarded := [path for _, path in changes if is_ci_path(path)]):
        raise Rejected(f"CI_FILES_NEED_APPROVAL: {guarded[0]!r} configures CI. A NOREVIEW key cannot apply it.")
    return StageMission(name, base_head, changes, {item[6:]: data for item, data in entries.items()},
                        manifest, key.review, sha256)


def read_changes(value: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, list) or not value or not all(isinstance(item, dict) for item in value):
        raise Rejected("BAD_MANIFEST: changes must name at least one file.")
    if any(item.get("status") not in ("A", "M", "D") for item in value):
        raise Rejected("BAD_MANIFEST: Every status must be A, M or D. Describe a rename as D and A.")
    paths = unique_paths(item.get("path") for item in value)
    return tuple(sorted(((item["status"], path) for item, path in zip(value, paths, strict=True)),
                        key=lambda change: change[1]))


def write_zip(entries: dict[str, bytes]) -> bytes:
    """The same entries always give the same bytes with the same zlib."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name in sorted(entries):
            record = zipfile.ZipInfo(name, ZIP_TIME)
            record.compress_type = zipfile.ZIP_DEFLATED
            record.create_system = 3
            record.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(record, entries[name])
    return stream.getvalue()


def build_mission(stage_id: str, mission: str, rev: object, base_head: str, base: dict[str, str],
                  output: dict[str, bytes | None], *, base_files=None, commit: str = "") -> tuple[str, bytes]:
    """Build the canonical file name and the reproducible bytes of one Stage Mission.

    ``base`` has the SHA-256 of every tracked file, ``output`` the new bytes of
    each changed path, or None for a deletion. ``base_files`` has the known old bytes.
    """
    parse_stage_id(stage_id)
    if not re.fullmatch(r"M[0-9]+", mission) or not re.fullmatch(r"[0-9a-f]{40}", base_head):
        raise Rejected("A mission such as M1 and a complete base commit are required.")
    unique_paths(output)
    changes, entries = [], {}
    for path, data in sorted((clean_path(path), data) for path, data in output.items()):
        if data is None:
            if path not in base:
                raise Rejected(f"A deleted file is not tracked: {path!r}.")
            changes.append({"path": path, "status": "D"})
            continue
        if path in base and (bridge.digest(data) == base[path] or
                             path in (base_files or {}) and same_text(base_files[path], data)):
            raise Rejected(f"UNCHANGED_FILE_MARKED_M: {path!r} has no change.")
        changes.append({"path": path, "status": "M" if path in base else "A"})
        entries["files/" + path] = data
    if not changes:
        raise Rejected("A mission needs at least one change.")
    number = revision(rev)
    manifest = {"version": 3, "stage_id": stage_id, "mission": mission, "rev": number,
                "base_head": base_head, "changes": changes}
    if commit.strip():
        manifest["commit"] = commit
    require_clean_manifest(manifest)
    entries["manifest.json"] = bridge.encode(manifest)
    return f"{stage_id}_{mission}-r{number}_{base_head[:7]}.zip", write_zip(entries)


# ------------------------------------------------------------------ Stage Snapshot


@dataclass(frozen=True)
class SnapshotContent:
    document: dict[str, object]
    files: dict[str, bytes]
    last_manifest: dict[str, object] | None


def is_stage_snapshot(document: dict[str, object]) -> bool:
    return isinstance(document.get("identity_check"), dict)


def _folder_entries(root: Path) -> dict[str, bytes]:
    """Read an unpacked Snapshot without following any link."""
    root = bridge.directory(root)
    names, unsafe = bridge.walk_work(root)
    if unsafe:
        raise Rejected(f"The Snapshot folder contains a link or special file: {sorted(unsafe)[0]!r}.")
    if len(names) > bridge.MAX_FILES + 2:
        raise Rejected("The Snapshot folder exceeds the file count limit.")
    entries, total = {}, 0
    for name in sorted(names):
        with (root / name).open("rb") as stream:
            entries[name] = stream.read(bridge.LIMIT - total + 1)
        total += len(entries[name])
        if total > bridge.LIMIT:
            raise Rejected("The Snapshot folder exceeds 256 MiB.")
    return entries


def _root_document(entries: dict[str, bytes]) -> tuple[dict[str, bytes], dict[str, object]]:
    """Find snapshot.json at the root, or in one folder that wraps everything.

    A snapshot.json that is a file of the captured repository is never used.
    """
    if "snapshot.json" not in entries:
        tops = {name.split("/", 1)[0] for name in entries}
        wrapper = tops.pop() if len(tops) == 1 else None
        if wrapper in (None, "files", "last_applied") or f"{wrapper}/snapshot.json" not in entries:
            raise Rejected("NO_ROOT_SNAPSHOT: This is not a Bridge Snapshot. It has no snapshot.json of its own.")
        entries = {name.split("/", 1)[1]: data for name, data in entries.items()}
    document = read_document(entries.pop("snapshot.json"), "snapshot.json")
    bridge.identity(document)
    hashes = document.get("hashes")
    if (not isinstance(hashes, dict) or not hashes
            or not all(isinstance(value, str) and bridge.SHA.fullmatch(value) for value in hashes.values())):
        raise Rejected("NO_ROOT_SNAPSHOT: snapshot.json has no complete file inventory.")
    return entries, document


def _layout(entries: dict[str, bytes], hashes, binary) -> dict[str, bytes]:
    """Match the entries with exactly one layout: everything in files/, or everything at the root."""
    required = hashes.keys() - binary.keys()
    for prefix in ("files/", ""):
        if {prefix + name for name in required} <= entries.keys() <= {prefix + name for name in hashes}:
            return {name.removeprefix(prefix): data for name, data in entries.items()}
    both = sorted(name for name in hashes if name in entries and "files/" + name in entries
                  and name.removeprefix("files/") not in (hashes.keys() - {name}))
    if both:
        raise Rejected(f"DUPLICATE_PATH: {both[0]!r} is both at the root and in files/.")
    absent = sorted(name for name in required if name not in entries and "files/" + name not in entries)
    if absent:
        raise Rejected(f"Snapshot integrity mismatch: {absent[0]!r} is missing.")
    extra = sorted(name for name in entries if name not in hashes and name.removeprefix("files/") not in hashes)
    raise Rejected(f"Unexpected Snapshot entry {(extra or sorted(entries))[0]!r}.")


def read_snapshot(source) -> SnapshotContent:
    """Read a Snapshot ZIP or folder: canonical, wrapped, or with files at the root."""
    path = Path(source)
    if path.is_dir():
        entries = _folder_entries(path)
    else:
        entries = read_entries(bridge.package_bytes(path))
    entries, document = _root_document(entries)
    hashes = document["hashes"]
    bridge.check_paths(hashes)
    binary = {}
    for item in document.get("binary_files", []):
        if (not isinstance(item, dict) or item.get("path") not in hashes
                or type(item.get("size")) is not int or item["size"] < 0):
            raise Rejected("Snapshot integrity mismatch: binary_files.")
        binary[item["path"]] = item["size"]
    manifest = None
    if "last_applied/manifest.json" in entries and "last_applied/manifest.json" not in hashes:
        manifest = read_document(entries.pop("last_applied/manifest.json"), "last_applied/manifest.json")
    files = _layout(entries, hashes, binary)
    if any(bridge.digest(data) != hashes[name] for name, data in files.items()):
        raise Rejected("Snapshot integrity mismatch.")
    return SnapshotContent(document, files, manifest)


def snapshot_entries(document: dict[str, object], files: dict[str, bytes],
                     manifest: dict[str, object] | None) -> dict[str, bytes]:
    """Every part of a canonical Snapshot, exactly as it leaves this computer."""
    entries = {"files/" + path: data for path, data in files.items()}
    entries["snapshot.json"] = bridge.encode(document)
    if manifest is not None:
        entries["last_applied/manifest.json"] = bridge.encode(manifest)
    if (len(entries) > bridge.MAX_FILES + 2 or len(entries["snapshot.json"]) > bridge.MAX_METADATA
            or sum(map(len, entries.values())) > bridge.LIMIT):
        raise Rejected("Output exceeds the Protocol 3 package limits used by Bridge.")
    return entries


def write_snapshot(output: Path, entries: dict[str, bytes]) -> None:
    with bridge.new_archive(output, zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(entries, key=lambda name: (name != "snapshot.json", name)):
            record = zipfile.ZipInfo(name, ZIP_TIME)
            record.compress_type = zipfile.ZIP_DEFLATED
            record.create_system = 3
            record.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(record, entries[name])


def mission_from_work(snapshot, work, mission: str, rev: object, output, *, delete=(), commit: str = "") -> Path:
    """Compare an edited folder with a Stage Snapshot and write the Stage Mission."""
    content = read_snapshot(snapshot)
    stage_id = stage_of_branch(content.document["branch"])
    if stage_id is None:
        raise Rejected("This Snapshot does not belong to a stage branch.")
    work, output = bridge.directory(work), bridge.directory(output)
    if output.is_relative_to(work):
        raise Rejected(f"Choose an output folder outside {work}.")
    names, unsafe = bridge.walk_work(work)
    if unsafe:
        raise Rejected(f"The work folder contains a link or special file: {sorted(unsafe)[0]!r}.")
    absent = {path for path in content.files if path not in names}
    known_binary = content.document["hashes"].keys() - content.files.keys()
    if not absent <= set(delete) or not set(delete) <= absent | known_binary - names:
        raise Rejected("Confirm every intentionally removed tracked path with --delete. Missing: "
                       + (", ".join(sorted(absent)) or "none") + ".")
    base_dirs = {parent.as_posix().casefold() for path in content.document["hashes"] for parent in Path(path).parents}
    changes: dict[str, bytes | None] = dict.fromkeys(delete)
    for name in sorted(names):
        if name not in content.document["hashes"] and bridge.new_junk(name, base_dirs):
            raise Rejected(f"Remove the generated file {name!r} from the work folder.")
        data = (work / name).read_bytes()
        if bridge.digest(data) != content.document["hashes"].get(name):
            changes[name] = data
    filename, raw = build_mission(stage_id, mission, rev, content.document["head"], content.document["hashes"],
                                  changes, base_files=content.files, commit=commit)
    target = output / filename
    with target.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return target
