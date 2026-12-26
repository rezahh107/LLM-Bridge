"""GitHub through the Owner's own GitHub CLI: fixed reads, one Draft pull request, honest readback.

Every request is one fixed ``gh api`` form. There is no free URL, header, method
or command, and no credential ever passes through Bridge.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import quote

from bridge import Rejected, configured_origins
from ci_result import EvidenceError, fetch_result, pages, redact, select
from git_runtime import GitRuntime

TIMEOUT = 60
_SLUG = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9._-]+"
_ORIGIN = re.compile(
    rf"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)({_SLUG}?)(?:\.git)?/?", re.IGNORECASE)
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,200}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_DRAFT_REFUSED = re.compile(r"draft pull requests are not supported", re.IGNORECASE)


class GitHubError(Rejected):
    """GitHub gave a known answer that is not a success."""

    def __init__(self, message: str, status: int | None = None):
        self.status = status
        super().__init__(message)


class NoAnswer(GitHubError):
    """Nobody knows whether GitHub received the request."""


def executable() -> str | None:
    command = shutil.which("gh")
    if command is None and os.name == "nt":
        installed = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "GitHub CLI/gh.exe"
        command = str(installed) if installed.is_file() else None
    return command


def run_gh(arguments: list[str], body: bytes | None = None) -> bytes:
    """Run one fixed request without a shell, prompt or repeated error output."""
    command = executable()
    if command is None:
        raise GitHubError("GH_NOT_INSTALLED: Install the GitHub CLI from https://cli.github.com, then try again.")
    environment = {**os.environ, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}
    environment.pop("GH_DEBUG", None)  # Its output contains request headers.
    try:
        done = subprocess.run([command, *arguments], input=body or b"", capture_output=True, timeout=TIMEOUT,
                              env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise NoAnswer("GITHUB_TIMEOUT: GitHub did not answer in time.") from None
    except OSError as error:
        raise GitHubError(f"GH_FAILED: The GitHub CLI could not start ({type(error).__name__}).") from None
    if done.returncode == 0:
        return done.stdout
    detail = done.stderr.decode("utf-8", "replace")
    if done.returncode == 4 or "HTTP 401" in detail:
        raise GitHubError("GH_NOT_SIGNED_IN: Run 'gh auth login' once in a terminal, then try again.", 401)
    match = re.search(r"\(HTTP (\d{3})\)", detail)
    message = _api_message(done.stdout) or detail.splitlines()[0] if detail else "no detail"
    if match is None or match[1].startswith("5"):
        raise NoAnswer(f"GITHUB_UNREACHABLE: {redact(message)}")
    raise GitHubError(f"GITHUB_REFUSED: {redact(message)} (HTTP {match[1]})", int(match[1]))


def _api_message(raw: bytes) -> str:
    """GitHub explains a refused request in its JSON answer."""
    try:
        answer = json.loads(raw)
        details = [item.get("message", "") for item in answer.get("errors", []) if isinstance(item, dict)]
        return " ".join([answer.get("message", ""), *filter(None, details)]).strip()
    except (ValueError, AttributeError, TypeError):
        return ""


def repository_of(repo, *, runtime: GitRuntime) -> str:
    """The one GitHub repository that origin names."""
    urls = configured_origins(repo, runtime=runtime)
    match = _ORIGIN.fullmatch(urls[0]) if len(urls) == 1 else None
    if match is None:
        raise GitHubError("NOT_A_GITHUB_REPOSITORY: The origin of this repository is not on github.com.")
    return match[1]


@dataclass(frozen=True)
class PullRequest:
    status: str  # CREATED, EXISTING, NOT_CREATED or UNKNOWN; only the first two are proven.
    detail: str
    number: int | None = None
    url: str | None = None
    draft: bool | None = None
    title: str | None = None
    state: str | None = None
    head: str | None = None
    head_sha: str | None = None
    base: str | None = None

    @property
    def proven(self) -> bool:
        return self.status in {"CREATED", "EXISTING"}


class GitHub:
    """Fixed requests for one repository. ``run`` is replaceable only for tests."""

    def __init__(self, repository: str, run=run_gh):
        if not re.fullmatch(_SLUG, repository):
            raise GitHubError(f"BAD_REPOSITORY: {repository!r} is not a repository name.")
        self.repository, self._run = repository, run

    def get(self, path: str):
        answer = self._run(["api", f"repos/{self.repository}{path}"])
        try:
            return json.loads(answer)
        except ValueError:
            raise NoAnswer("GITHUB_UNREACHABLE: The answer is not JSON.") from None

    def _all(self, path: str, key: str | None = None) -> list[dict[str, object]]:
        """A complete list. A list that GitHub does not end is an error, never a silent part."""
        try:
            return pages(self.get, path, key)
        except EvidenceError as error:
            raise GitHubError(f"TOO_MANY_ENTRIES: {error}") from error

    def _evidence(self, path: str, *, raw=False):
        """The same requests in the form that ci_result.py expects."""
        try:
            answer = self._run(["api", path])
            return answer if raw else json.loads(answer)
        except (Rejected, ValueError) as error:
            raise EvidenceError(str(error)) from error

    # -------------------------------------------------------------- reads

    def repository_state(self):
        found = self.get("")
        return {"repository": found["full_name"], "private": found["private"], "default_branch": found["default_branch"],
                "archived": found["archived"]}

    def branch(self, name: str):
        found = self.get("/branches/" + quote(branch_name(name), safe=""))
        return {"branch": found["name"], "head": found["commit"]["sha"], "protected": found["protected"]}

    def commit(self, sha: str):
        found = self.get("/commits/" + commit_id(sha))
        return {"sha": found["sha"], "parents": [parent["sha"] for parent in found["parents"]],
                "message": found["commit"]["message"]}

    def protection(self, name: str):
        """What GitHub really reports. An answer that needs more rights is unknown, not unprotected."""
        path = quote(branch_name(name), safe="")
        try:
            classic = self.get(f"/branches/{path}/protection")
        except GitHubError as error:
            # Without admin rights GitHub answers "Not Found", which says nothing about protection.
            state = "not_protected" if error.status == 404 and "not protected" in str(error).lower() else "unknown"
            detail = None
        else:
            state, detail = "protected", sorted(key for key, value in classic.items() if value and key != "url")
        try:
            rules = sorted({rule["type"] for rule in self._all(f"/rules/branches/{path}")})
        except GitHubError:
            rules = None
        return {"branch": name, "classic": state, "classic_settings": detail, "rulesets": rules}

    def pull(self, number: int):
        if type(number) is not int or number < 1:
            raise GitHubError("BAD_REQUEST: A pull request needs its number.")
        return _pull(self.get(f"/pulls/{number}"))

    def pulls(self, head: str, *, base: str | None = None, state: str = "open"):
        """Pull requests of one branch of this repository. GitHub allows one open one for each base."""
        owner = self.repository.split("/")[0]
        query = "&head=" + quote(f"{owner}:{branch_name(head)}", safe="")
        if base is not None:
            query += "&base=" + quote(branch_name(base), safe="")
        found = [_pull(item) for item in self._all(f"/pulls?state={state}{query}")]
        return [item for item in found if item["head"] == head and base in (None, item["base"])]

    def runs(self, sha: str):
        found = self._all(f"/actions/runs?head_sha={commit_id(sha)}", "workflow_runs")
        return [{key: run[key] for key in ("id", "name", "event", "head_branch", "head_sha", "status", "conclusion",
                                           "run_attempt", "updated_at", "html_url")} for run in found]

    def checks(self, sha: str):
        found = self._all(f"/commits/{commit_id(sha)}/check-runs", "check_runs")
        return [{key: check[key] for key in ("name", "status", "conclusion")} for check in found]

    def reference_result(self, sha: str, branch: str):
        """The decision of the public Consumer about the newest reference run."""
        return select(self.repository, commit_id(sha), branch_name(branch), api=self._evidence).document()

    def run_result(self, run_id: int):
        """The validated ci-result.json of exactly one run and its last attempt."""
        if type(run_id) is not int or run_id < 1:
            raise GitHubError("BAD_REQUEST: A run needs its number.")
        try:
            return fetch_result(self.repository, self.get(f"/actions/runs/{run_id}"), api=self._evidence)
        except EvidenceError as error:
            raise GitHubError(f"NO_CI_RESULT: {error}") from error

    # -------------------------------------------------------------- the one write

    def create_draft(self, head: str, base: str, title: str, body: str) -> PullRequest:
        """Create one Draft pull request, or report the one that exists. Never send it twice blindly."""
        branch_name(head), branch_name(base)
        if head == base or not title.strip() or "\n" in title or "\r" in title:
            raise GitHubError("BAD_REQUEST: A pull request needs two branches and a title of one line.")
        known = self.pulls(head, base=base, state="all")
        if found := [item for item in known if item["state"] == "open"]:
            return PullRequest("EXISTING", f"This branch already has an open pull request to {base}.", **found[0])
        before = {item["number"] for item in known}
        note, request = "", {"title": title, "head": head, "base": base, "body": body, "draft": True}
        try:
            try:
                answer = self._post(request)
            except NoAnswer:
                raise
            except GitHubError as error:
                if not _DRAFT_REFUSED.search(str(error)):
                    raise
                # Only this exact refusal allows a normal pull request, and the title says so.
                note = " This plan does not support Draft pull requests, so it is a normal one marked WIP."
                request.update(title=title if title.startswith("WIP") else "WIP: " + title, draft=False)
                answer = self._post(request)
        except NoAnswer as error:
            return self._after_silence(request, before, str(error))
        except GitHubError as error:
            return PullRequest("NOT_CREATED", str(error))
        try:
            found = self.pull(answer["number"])
        except (GitHubError, KeyError, TypeError):
            return self._after_silence(request, before, "The new pull request could not be read back.")
        if (found["head"], found["base"]) != (head, base):
            return PullRequest("UNKNOWN", "GitHub reports a pull request of other branches. Look at GitHub.", **found)
        if request["draft"] and not found["draft"]:
            note = " GitHub made it a normal pull request, although a Draft was requested."
        return PullRequest("CREATED", "GitHub reports the new pull request." + note, **found)

    def _post(self, request: dict[str, object]):
        answer = self._run(["api", "--method", "POST", f"repos/{self.repository}/pulls", "--input", "-"],
                           json.dumps(request).encode("utf-8"))
        try:
            return json.loads(answer)
        except ValueError:
            raise NoAnswer("GITHUB_UNREACHABLE: The answer is not JSON.") from None

    def _after_silence(self, request: dict[str, object], before: set[int], problem: str) -> PullRequest:
        """Look at GitHub before anybody decides about a retry, also for one that was closed meanwhile."""
        try:
            found = [item for item in self.pulls(request["head"], base=request["base"], state="all")
                     if item["number"] not in before]
        except GitHubError as error:
            return PullRequest("UNKNOWN", f"{problem} The readback failed too: {error} Look at GitHub before a retry.")
        for item in found:
            if item["title"] == request["title"]:
                closed = "" if item["state"] == "open" else " It is already closed."
                return PullRequest("CREATED", f"{problem} The readback found the pull request.{closed}", **item)
        # A request without an answer may still arrive, so an empty list proves nothing.
        return PullRequest("UNKNOWN", f"{problem} The readback found no such pull request yet. "
                           "Look at GitHub before a retry.")


def _pull(found) -> dict[str, object]:
    return {"number": found["number"], "url": found["html_url"], "draft": found["draft"], "title": found["title"],
            "state": found["state"], "head": found["head"]["ref"], "head_sha": found["head"]["sha"],
            "base": found["base"]["ref"]}


def branch_name(value: object) -> str:
    if not isinstance(value, str) or not _BRANCH.fullmatch(value) or ".." in value:
        raise GitHubError("BAD_REQUEST: This is not a branch name.")
    return value


def commit_id(value: object) -> str:
    if not isinstance(value, str) or not _COMMIT.fullmatch(value):
        raise GitHubError("BAD_REQUEST: A complete commit identifier is required.")
    return value


def tool_status(run=run_gh) -> dict[str, object]:
    """Whether the GitHub CLI is there and signed in. The probe reads no private data."""
    try:
        version = run(["--version"]).decode("utf-8", "replace").splitlines()[0]
    except (Rejected, IndexError) as error:
        return {"installed": False, "signed_in": False, "version": None, "detail": str(error)}
    try:
        run(["api", "rate_limit"])
    except Rejected as error:
        return {"installed": True, "signed_in": False if getattr(error, "status", None) == 401 else None,
                "version": redact(version), "detail": str(error)}
    return {"installed": True, "signed_in": True, "version": redact(version), "detail": "Ready."}
