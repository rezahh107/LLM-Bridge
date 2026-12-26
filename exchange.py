"""The general exchange: a bounded list of named operations in a ZIP or in pasted JSON.

This is Profile B. It is separate from the Stage packages of Profile A, whose ZIP
never contains any of its files. A request is data. It can only name operations
from the table below, and only the Owner can allow an operation with an effect.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
import re
import tempfile
from uuid import uuid4

import bridge
from bridge import Rejected
from ci_result import SECRETS
from git_runtime import GitRuntime, GitRuntimeError
import github_cli
import stage_lifecycle
import stage_package as package

SCHEMA = "llm-bridge-exchange/1"
MISSING = "MISSING"
MAX_STEPS, MAX_DEPTH, MAX_REQUEST = 32, 6, 32 * 1024 * 1024
PROVENANCE = {"exchange_id": "Exchange-ID", "parent_exchange_id": "Parent Exchange ID", "stage_id": "Stage-ID",
              "mission_id": "Mission-ID", "rev": "rev"}
_STEP_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
_REFERENCE = re.compile(r"([A-Za-z][A-Za-z0-9_-]{0,31})\.output((?:\.[A-Za-z0-9_]{1,64}){1,6})")
_TRIGGER = re.compile(r"[^\S\n]*(?:TO:|PACKET:|@[A-Za-z0-9])", re.IGNORECASE)
MANUAL = {
    "merge": "Review and merge the pull request on GitHub yourself.",
    "release": "Start the release in GitHub Actions yourself, after the review of the CI result.",
    "protection": "Change branch protection in the settings of the repository yourself.",
    "delete_branch": "Delete the branch on GitHub yourself, if it is no longer needed.",
    "sign_in": "Run 'gh auth login' once in a terminal.",
}


def quote_triggers(text: str) -> str:
    """Quote every line that a chat or a bot could take for an address or a packet."""
    return "".join("> " + line if _TRIGGER.match(line) else line for line in text.splitlines(keepends=True))


# ------------------------------------------------------------------ request


@dataclass(frozen=True)
class Step:
    name: str
    op: str
    args: dict[str, object]
    needs: tuple[str, ...]


@dataclass(frozen=True)
class Request:
    provenance: dict[str, object]
    steps: tuple[Step, ...]
    payload: dict[str, bytes]
    source: list[object]  # The requests as they were received.

    @property
    def effects(self) -> list[Step]:
        """The steps that need the Owner's permission."""
        return [step for step in self.steps if OPERATIONS[step.op].effect]


def read_request(source) -> Request:
    """Read an Exchange.zip from a path or from bytes, or a pasted JSON text or .json file."""
    pasted = source.encode("utf-8", "surrogatepass") if isinstance(source, str) else None
    if isinstance(source, Path) and source.suffix.lower() == ".json":
        pasted = bridge.package_bytes(source)
    if pasted is not None:
        document = _json(pasted, "The request")
        requests, payload = document.get("requests"), _pasted_payload(document.get("payload", {}))
    else:
        entries = package.read_entries(source if isinstance(source, bytes) else bridge.package_bytes(source))
        if not {"manifest.json", "requests.json"} <= entries.keys():
            raise Rejected("BAD_EXCHANGE: The ZIP needs manifest.json and requests.json.")
        document = _json(entries.pop("manifest.json"), "manifest.json")
        requests = _json(entries.pop("requests.json"), "requests.json", kind=list)
        for optional in ("results.json", "START-HERE.md"):  # The files of an earlier answer.
            entries.pop(optional, None)
        if stray := sorted(name for name in entries if not name.startswith("payload/")):
            raise Rejected(f"BAD_EXCHANGE: Unexpected entry {stray[0]!r}.")
        payload = {name.removeprefix("payload/"): data for name, data in entries.items()}
    if document.get("schema") != SCHEMA:
        raise Rejected(f"BAD_EXCHANGE: The schema must be {SCHEMA}.")
    bridge.check_paths(payload)
    provenance = {key: document.get(key, MISSING) for key in PROVENANCE}
    for key, value in provenance.items():
        if value is None:
            provenance[key] = MISSING
        elif not (type(value) is int or isinstance(value, str) and re.fullmatch(r"[\w. :-]{1,100}", value)):
            raise Rejected(f"BAD_EXCHANGE: {PROVENANCE[key]} is malformed.")
    return Request(provenance, _steps(requests), payload, requests)


def _json(raw: bytes, name: str, *, kind=dict):
    """Refuse here what the answer could not repeat, because effects may run before it is written."""
    try:
        if len(raw) > MAX_REQUEST:
            raise ValueError
        document = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=bridge.json_object)
        if not isinstance(document, kind):
            raise ValueError
        json.dumps(document, ensure_ascii=False).encode("utf-8")
        return document
    except Rejected:
        raise
    except (ValueError, RecursionError) as error:
        raise Rejected(f"BAD_EXCHANGE: {name} is not a valid JSON {'object' if kind is dict else 'list'}.") from error


def _pasted_payload(value: object) -> dict[str, bytes]:
    def decode(item) -> bytes:
        (form, text), = item.items()  # Two forms could disagree, so there is exactly one.
        return {"text": lambda: text.encode("utf-8"), "base64": lambda: base64.b64decode(text, validate=True)}[form]()

    try:
        return {name: decode(item) for name, item in value.items()}
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise Rejected("BAD_EXCHANGE: Every payload entry needs exactly text or base64.") from error


def _steps(requests: object) -> tuple[Step, ...]:
    """Check the whole request before its first step runs."""
    if not isinstance(requests, list) or not 1 <= len(requests) <= MAX_STEPS:
        raise Rejected(f"BAD_EXCHANGE: A request has 1 to {MAX_STEPS} steps.")
    steps, seen = [], set()
    for item in requests:
        if (not isinstance(item, dict) or not item.keys() <= {"id", "op", "args", "needs"}
                or not isinstance(item.get("id"), str) or not _STEP_ID.fullmatch(item["id"]) or item["id"] in seen):
            raise Rejected("BAD_EXCHANGE: Every step needs its own simple id, an op, and only args and needs.")
        name, op, args, needs = item["id"], item.get("op"), item.get("args", {}), item.get("needs", [])
        if not isinstance(op, str) or op not in OPERATIONS:
            raise Rejected(f"UNKNOWN_OPERATION: Step {name} names {op!r}. Known: {', '.join(OPERATIONS)}.")
        operation = OPERATIONS[op]
        if (not isinstance(args, dict) or not isinstance(needs, list)
                or not all(isinstance(need, str) for need in needs)):
            raise Rejected(f"BAD_EXCHANGE: The args or needs of step {name} are malformed.")
        if unknown := args.keys() - operation.required - operation.optional:
            raise Rejected(f"BAD_EXCHANGE: Step {name} has the unknown argument {sorted(unknown)[0]!r}.")
        if absent := operation.required - args.keys():
            raise Rejected(f"BAD_EXCHANGE: Step {name} needs the argument {sorted(absent)[0]!r}.")
        wanted = tuple(dict.fromkeys([*needs, *_references(args)]))
        if later := [need for need in wanted if need not in seen]:
            raise Rejected(f"BAD_EXCHANGE: Step {name} needs {later[0]!r}, which is not an earlier step.")
        seen.add(name)
        steps.append(Step(name, op, args, wanted))
    return tuple(steps)


def _references(value: object, depth: int = 0) -> list[str]:
    if depth > MAX_DEPTH:
        raise Rejected("BAD_EXCHANGE: The arguments are nested too deeply.")
    if isinstance(value, dict):
        if "$ref" in value:
            match = _REFERENCE.fullmatch(value["$ref"]) if len(value) == 1 and isinstance(value["$ref"], str) else None
            if match is None:
                raise Rejected('BAD_EXCHANGE: A reference has the form {"$ref": "step.output.name"}.')
            return [match[1]]
        return [name for item in value.values() for name in _references(item, depth + 1)]
    if isinstance(value, list):
        return [name for item in value for name in _references(item, depth + 1)]
    return []


def _resolve(value: object, outputs: dict[str, dict[str, object]]) -> object:
    if isinstance(value, dict):
        if "$ref" in value:
            step, path = _REFERENCE.fullmatch(value["$ref"]).groups()
            found: object = outputs[step]
            for key in path[1:].split("."):
                try:
                    found = found[int(key)] if isinstance(found, list) else found[key]
                except (KeyError, IndexError, ValueError, TypeError):
                    raise Rejected(f"NO_SUCH_OUTPUT: {value['$ref']} does not exist.") from None
            return found
        return {key: _resolve(item, outputs) for key, item in value.items()}
    return [_resolve(item, outputs) for item in value] if isinstance(value, list) else value


# ------------------------------------------------------------------ operations


class Unproven(RuntimeError):
    """The effect of an operation could not be read back."""


class OwnerAction(RuntimeError):
    """Only the Owner can take this step."""


@dataclass
class Session:
    repo: Path | None
    runtime: GitRuntime
    request: Request
    github_run: object = github_cli.run_gh
    storage: object = None
    payload: dict[str, bytes] = field(default_factory=dict)
    notices: list[str] = field(default_factory=list)

    def repository(self) -> Path:
        if self.repo is None:
            raise Rejected("NO_REPOSITORY: Select the repository in Bridge first.")
        return self.repo

    def github(self) -> github_cli.GitHub:
        name = github_cli.repository_of(self.repository(), runtime=self.runtime)
        return github_cli.GitHub(name, self.github_run)

    def add(self, name: str, data: bytes) -> dict[str, object]:
        """Add one file to the answer. It must fit, and no part of it may carry a credential."""
        parts = package.read_entries(data) if name.endswith(".zip") else {name: data}
        if flagged := package.credential_parts(parts):
            raise Rejected(f"CREDENTIAL_FOUND: {flagged[0]} looks like it contains a credential, so it is not sent.")
        original, number = name, 1
        while self.payload.get(name, data) != data:  # Two captures of one commit differ in their time.
            number += 1
            name = f"{number}_{original}"
        if sum(map(len, self.payload.values())) + len(data) > bridge.LIMIT // 2:
            raise Rejected("TOO_LARGE: The answer would exceed 128 MiB.")
        self.payload[name] = data
        return {"payload": "payload/" + name, "size": len(data), "sha256": bridge.digest(data)}


def _describe(session, args):
    return {"bridge_version": bridge.VERSION, "schema": SCHEMA,
            "operations": {name: {"required": sorted(item.required), "optional": sorted(item.optional),
                                  "needs_permission": bool(item.effect), "effect": item.effect,
                                  "purpose": item.purpose}
                           for name, item in OPERATIONS.items()},
            "limits": {"steps": MAX_STEPS, "references": '{"$ref": "step.output.name"}'},
            "github_cli": github_cli.tool_status(session.github_run)}


def _capture(session, args):
    repo = session.repository()
    with tempfile.TemporaryDirectory(prefix="llm-bridge-exchange-") as temporary:
        meta, *_ = bridge.git_state(bridge.directory(repo), clean=False, runtime=session.runtime)
        stage = package.stage_of_branch(meta["branch"])
        if stage is not None:
            found = stage_lifecycle.capture(repo, temporary, runtime=session.runtime, storage=session.storage,
                                            notify=session.notices.append)
            path = found.path
            result = {"head": found.meta["head"], "branch": found.meta["branch"], "stage_id": stage,
                      "identity_check": found.meta["identity_check"], "last_applied": found.meta["last_applied"]}
        else:
            path = Path(temporary) / f"snapshot_{meta['head'][:7]}.zip"
            bridge.snapshot(repo, path, runtime=session.runtime, storage=session.storage,
                            notify=session.notices.append)
            document, _ = bridge.load_snapshot(path)
            result = {"head": document["head"], "branch": document["branch"],
                      "unpushed": document.get("unpushed", False)}
        return {**result, **session.add(path.name, path.read_bytes())}


def _commit(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise Rejected("BAD_ARGUMENT: A complete commit identifier is required.")
    return value


def _inspect(session, args):
    repo = bridge.directory(session.repository())
    reader = stage_lifecycle.Reader(repo, session.runtime)
    what = args["what"]
    meta, *_ = bridge.git_state(repo, clean=False, runtime=session.runtime)
    if what == "status":
        dirty = bridge.git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none",
                           runtime=session.runtime)
        return {"branch": meta["branch"], "head": meta["head"], "clean": not dirty,
                "uncommitted": bridge.nul(dirty)[:200], "uncommitted_total": len(bridge.nul(dirty)),
                "pushed": bridge.pushed_to_origin(repo, meta, runtime=session.runtime)}
    if what == "log":
        count = args.get("count", 20)
        if type(count) is not int or not 1 <= count <= 99:
            raise Rejected("BAD_ARGUMENT: count must be 1 to 99.")
        raw = reader.run("log", "-z", f"--max-count={count}", "--no-show-signature",
                         "--format=%H%x1f%P%x1f%cI%x1f%s", _commit(args.get("to", meta["head"]))).stdout
        rows = [row.split("\x1f", 3) for row in raw.decode("utf-8", "replace").split("\0") if row]
        return {"commits": [{"sha": row[0], "parents": row[1].split(), "date": row[2], "subject": row[3]}
                            for row in rows]}
    if what == "changes":
        base, head = _commit(args.get("from")), _commit(args.get("to", meta["head"]))
        return {"from": base, "to": head,
                "changes": [{"status": status, "path": path} for status, path in reader.changes(base, head)]}
    if what == "commit":
        head = _commit(args.get("to", meta["head"]))
        if len(reader.parents(head)) > 1:
            raise Rejected("BAD_ARGUMENT: A merge commit has no single patch.")
        patch = reader.run("diff-tree", "--root", "-p", "--binary", "--no-ext-diff", "--no-textconv", "--full-index",
                           head).stdout
        return {"commit": head, **session.add(f"commit_{head[:7]}.patch", patch)}
    raise Rejected("BAD_ARGUMENT: what must be status, log, changes or commit.")


def _bundle(session, args):
    repo = bridge.directory(session.repository())
    meta, *_ = bridge.git_state(repo, clean=True, runtime=session.runtime)
    since = _commit(args["since"]) if args.get("since") is not None else None
    # A bundle has every version of a file, and the commit messages. A removed credential is still in it.
    commits = f"{since}..{meta['head']}" if since else meta["head"]
    for search in ("-G", "--grep="):
        found = session.runtime.execute(
            ("log", "--max-count=1", "--format=%h", "--no-show-signature", "--no-ext-diff", "--no-textconv", "--text",
             "--root", "--diff-merges=separate", "--no-patch", "--extended-regexp",
             search + package.CREDENTIAL_PATTERN, commits),
            cwd=repo, profile="stage-bundle").stdout.decode("ascii").strip()
        if found:
            raise Rejected(f"CREDENTIAL_FOUND: Commit {found} looks like it contains a credential, so its history "
                           "is not sent.")
    with tempfile.TemporaryDirectory(prefix="llm-bridge-exchange-") as temporary:
        path = Path(temporary).resolve() / f"{repo.name}_{meta['head'][:7]}.bundle"
        session.runtime.execute(("bundle", "create", "--quiet", str(path), "HEAD", *(["^" + since] if since else [])),
                                cwd=repo, profile="stage-bundle")
        data = path.read_bytes()
        if f"{meta['head']} HEAD" not in data.split(b"\n\n", 1)[0].decode("utf-8", "replace").split("\n"):
            raise Rejected("HEAD moved while the bundle was written, so its history was not checked. Try again.")
        return {"head": meta["head"], "since": since, **session.add(path.name, data)}


def _payload_file(session, name: object) -> tuple[str, bytes]:
    """An input can name only a file that came with the request, never a path of this computer."""
    name = name.removeprefix("payload/") if isinstance(name, str) else name
    if name not in session.request.payload:
        raise Rejected("NO_SUCH_PAYLOAD: Name one file of payload/ in this exchange.")
    return name.rsplit("/", 1)[-1], session.request.payload[name]


def _candidate(session, args):
    filename, raw = _payload_file(session, args["mission"])
    found = stage_lifecycle.create_candidate(session.repository(), filename, raw, args["key"], runtime=session.runtime,
                                             storage=session.storage, notify=session.notices.append)
    return {"stage_id": found.stage_id, "commit": found.commit, "tree": found.tree, "parent": found.parent,
            "changes": [{"status": status, "path": path} for status, path in found.changes]}


def _push(session, args):
    found = stage_lifecycle.push(session.repository(), args["stage_id"], source=args.get("source", "candidate"),
                                 runtime=session.runtime, storage=session.storage, notify=session.notices.append)
    result = {"push": found.status, "commit": found.commit, "remote_head": found.remote_head,
              "branch": "stage/" + args["stage_id"], "detail": found.detail}
    if found.present:
        return result
    raise (Unproven if found.status == "UNKNOWN" else Rejected)(f"{found.status}: {found.detail}")


def _read(session, args):
    github, what, value = session.github(), args["what"], args.get("name")
    operations = {"repository": lambda: github.repository_state(), "branch": lambda: github.branch(value),
                  "commit": lambda: github.commit(value), "pull_request": lambda: github.pull(value),
                  "pull_requests": lambda: {"pull_requests": github.open_pulls(value)},
                  "protection": lambda: github.protection(value)}
    if not isinstance(what, str) or what not in operations:
        raise Rejected(f"BAD_ARGUMENT: what must be one of {', '.join(operations)}.")
    return operations[what]()


def _download(session, args):
    document = session.github().run_result(args["run_id"])
    data = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return {"run_id": document["run_id"], "run_attempt": document["run_attempt"], "outcome": document["outcome"],
            "execution_state": document["execution_state"], "head_sha": document["head_sha"],
            **session.add(f"ci-result_{document['head_sha'][:7]}_a{document['run_attempt']}.json", data)}


def _write(session, args):
    if args["what"] != "pull_request":
        raise Rejected("BAD_ARGUMENT: Bridge can only create a Draft pull request.")
    package.parse_stage_id(args["stage_id"])
    if not all(isinstance(args.get(key, ""), str) for key in ("title", "body", "base")):
        raise Rejected("BAD_ARGUMENT: title, body and base must be text.")
    if _TRIGGER.match(args["title"]) or SECRETS.search(args["title"] + "\n" + args.get("body", "")):
        raise Rejected("BAD_ARGUMENT: The title or body starts an address line or looks like it has a credential.")
    found = session.github().create_draft("stage/" + args["stage_id"], args.get("base", "main"), args["title"],
                                          quote_triggers(args.get("body", "")))
    if not found.proven:
        raise (Unproven if found.status == "UNKNOWN" else Rejected)(f"{found.status}: {found.detail}")
    return dict(found.__dict__)


def _observe(session, args):
    github, commit = session.github(), _commit(args["commit"])
    what = args.get("what", "ci_result")
    if what == "ci_result":
        return github.reference_result(commit, args.get("branch", "main"))
    if what == "runs":
        return {"runs": github.runs(commit)}
    if what == "checks":
        return {"checks": github.checks(commit)}
    raise Rejected("BAD_ARGUMENT: what must be ci_result, runs or checks.")


def _manual(session, args):
    if not isinstance(args["action"], str) or args["action"] not in MANUAL:
        raise Rejected(f"BAD_ARGUMENT: action must be one of {', '.join(MANUAL)}.")
    raise OwnerAction(MANUAL[args["action"]])


@dataclass(frozen=True)
class Operation:
    run: object
    purpose: str
    required: frozenset[str] = frozenset()
    optional: frozenset[str] = frozenset()
    effect: str = ""  # What changes outside Bridge. Such a step needs the Owner's permission.


OPERATIONS = {
    "bridge.describe": Operation(_describe, "List the operations, limits and tools of this Bridge."),
    "context.capture": Operation(_capture, "Capture the selected repository as a Snapshot."),
    "git.inspect": Operation(_inspect, "Read the status, log, changed paths or one patch.",
                             frozenset({"what"}), frozenset({"count", "from", "to"})),
    "git.bundle": Operation(_bundle, "Export the committed history of HEAD as a Git bundle.",
                            optional=frozenset({"since"})),
    "git.candidate": Operation(_candidate, "Build one commit of a keyed Stage Mission without touching the checkout.",
                               frozenset({"mission", "key"}), effect=(
                                   "Creates one commit in your repository and keeps it under refs/bridge/stage/. "
                                   "Your files, index and branches stay unchanged.")),
    "git.push": Operation(_push, "Push the Candidate or the stage branch to stage/<Stage-ID>, never by force.",
                          frozenset({"stage_id"}), frozenset({"source"}), effect=(
                              "Publishes a commit on origin as stage/<Stage-ID>. Without a source, this is the "
                              "Candidate commit that Bridge built.")),
    "github.read": Operation(_read, "Read a repository, branch, commit, pull request or protection.",
                             frozenset({"what"}), frozenset({"name"})),
    "github.download": Operation(_download, "Download and validate the CI result of one run.", frozenset({"run_id"})),
    "github.write": Operation(_write, "Create a Draft pull request for a stage branch.",
                              frozenset({"what", "stage_id", "title"}), frozenset({"body", "base"}), effect=(
                                  "Creates a Draft pull request on GitHub. Without a base, it goes to main. "
                                  "If GitHub answers that this repository cannot have Draft pull requests, Bridge "
                                  "creates a NORMAL pull request instead and puts \"WIP: \" before the title. "
                                  "Lines of the body that would address somebody are quoted.")),
    "github.observe": Operation(_observe, "Read the newest CI result, runs or checks of a commit.",
                                frozenset({"commit"}), frozenset({"what", "branch"})),
    "github.manual": Operation(_manual, "Name a step that only the Owner takes.", frozenset({"action"})),
}


def approval_text(step: Step) -> str:
    """Everything that the Owner allows with this step. Nothing is shortened or left out silently."""
    def visible(text: str) -> str:
        # Joiners are ordinary in Persian text. Other invisible characters could disguise it.
        return "".join(char if char in "\n\t\u200c\u200d" or char.isprintable() else f"\\u{ord(char):04x}"
                       for char in text)

    operation = OPERATIONS[step.op]
    lines = [f"Step {step.name}: {step.op}", operation.purpose, "", "What it changes:", operation.effect]
    if sources := sorted(set(_references(step.args))):
        lines += ["", "Not visible yet: some values come from the result of " + ", ".join(sources)
                  + " while the exchange runs."]
    # Short values first, so that a long text cannot push them out of sight.
    values = {key: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
              for key, value in step.args.items()}
    for key, text in sorted(values.items(), key=lambda item: len(item[1])):
        lines += ["", f"{key} ({len(text)} characters):", visible(text)]
    return "\n".join(lines) + "\n\nEnd of the step."


# ------------------------------------------------------------------ execution and answer


@dataclass(frozen=True)
class Answer:
    status: str
    results: list[dict[str, object]]
    path: Path | None  # None if the answer was not saved; then ``text`` has every result.
    text: str


def overall(results: list[dict[str, object]]) -> str:
    """A step that did not succeed always shows in the result of the whole exchange."""
    found = {result["status"] for result in results}
    if found == {"OK"}:
        return "OK"
    if found <= {"OK", "OWNER_ACTION"}:
        return "OWNER_ACTION"
    return "PARTIAL" if "OK" in found else "FAILED"


def _clean(value: object) -> object:
    """No result repeats a credential that a message or a commit might contain."""
    if isinstance(value, dict):
        return {_clean(key): _clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    return SECRETS.sub("[REDACTED]", value) if isinstance(value, str) else value


def execute(request: Request, session: Session, allowed=frozenset()) -> list[dict[str, object]]:
    """Run every step once, in order. A failure stops only the steps that need its output."""
    outputs, results = {}, []
    for step in request.steps:
        entry = {"id": step.name, "op": step.op, "status": "OK", "output": None, "error": None}
        results.append(entry)
        blocked = [need for need in step.needs if need not in outputs]
        if blocked:
            entry.update(status="SKIPPED", error=f"Not run, because {', '.join(blocked)} did not succeed.")
            continue
        if OPERATIONS[step.op].effect and step.name not in allowed:
            entry.update(status="NOT_AUTHORIZED", error="Not run, because the Owner did not allow this step.")
            continue
        try:
            entry["output"] = outputs[step.name] = OPERATIONS[step.op].run(session, _resolve(step.args, outputs))
        except OwnerAction as error:
            entry.update(status="OWNER_ACTION", error=str(error))
        except Unproven as error:
            entry.update(status="UNKNOWN", error=str(error))
        except (Rejected, bridge.ApplyFailed, GitRuntimeError) as error:
            entry.update(status="FAILED", error=str(error))
        except Exception as error:  # One broken step must not hide the results of the others.
            uncertain = OPERATIONS[step.op].effect
            entry.update(status="UNKNOWN" if uncertain else "FAILED", error=bridge.diagnostic(error))
    # Clean only the report. A later step already used the exact values.
    return [_clean(entry) for entry in results]


def start_here(manifest: dict[str, object], results: list[dict[str, object]], notices: list[str]) -> str:
    lines = ["# LLM Bridge exchange", ""]
    lines += [f"{label}: {manifest[key]}" for key, label in PROVENANCE.items()]
    lines += [f"Bridge: {manifest['bridge_version']}", f"Result: {manifest['status']}", "",
              "Read results.json for every output. Files are in payload/. "
              "A step without the status OK had no confirmed success.", "", "## Steps", ""]
    for result in results:
        detail = str(result["error"] or "").replace("\r", "\n")
        lines.append(f"- {result['id']} · {result['op']} · {result['status']}")
        lines += [f"  {line}" for line in detail.split("\n") if line.strip()]
    if notices:
        lines += ["", "## Notices", "", *notices]
    return quote_triggers("\n".join(lines) + "\n")


def run(source, repo=None, output=None, *, allowed=frozenset(), runtime: GitRuntime | None = None,
        github_run=github_cli.run_gh, storage=None) -> Answer:
    """Execute one request and write its answer as a new Exchange ZIP in the ``output`` folder."""
    request = source if isinstance(source, Request) else read_request(source)
    if unknown := set(allowed) - {step.name for step in request.effects}:
        raise Rejected(f"There is no step {sorted(unknown)[0]!r} that needs a permission.")
    folder = bridge.directory(output) if output is not None else None
    if folder is not None and repo is not None:
        bridge.outside(folder, bridge.directory(repo))
    if runtime is None:
        with GitRuntime() as owned:
            return run(request, repo, output, allowed=allowed, runtime=owned, github_run=github_run, storage=storage)
    session = Session(Path(repo) if repo is not None else None, runtime, request, github_run, storage)
    results = execute(request, session, allowed)
    parent = request.provenance["exchange_id"]
    manifest = {
        "schema": SCHEMA, "kind": "response", **request.provenance, "exchange_id": f"X-{uuid4().hex[:12]}",
        "parent_exchange_id": parent, "bridge_version": bridge.VERSION, "status": overall(results),
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "payload": {name: {"size": len(data), "sha256": bridge.digest(data)}
                    for name, data in sorted(session.payload.items())}}
    manifest = _clean(manifest)
    text = start_here(manifest, results, [_clean(notice) for notice in session.notices])
    if folder is None:
        return Answer(manifest["status"], results, None, text)
    path = folder / f"Exchange_{manifest['exchange_id']}.zip"
    try:
        raw = package.write_zip({
            "manifest.json": bridge.encode(manifest), "requests.json": bridge.encode(_clean(request.source)),
            "results.json": bridge.encode(results), "START-HERE.md": text.encode("utf-8"),
            **{"payload/" + name: data for name, data in session.payload.items()}})
        # The name is new. The complete file appears under it in one step, or not at all.
        bridge.save_file(path, raw, None, root=folder, replace=True,
                         before_publish=lambda: None, on_publish=lambda mode: None)
    except (OSError, ValueError) as error:
        # The steps already ran. Losing their results could make somebody repeat an effect.
        text = quote_triggers(
            f"The answer ZIP could not be saved. {bridge.diagnostic(error)}\nThe steps below did run. Do not repeat a "
            f"step with an effect before you checked it. Files for payload/ are lost.\n\n{text}\n"
            f"{json.dumps(results, indent=2)}\n")
        return Answer(manifest["status"], results, None, text)
    return Answer(manifest["status"], results, path, text)
