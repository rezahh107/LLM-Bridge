"""The general exchange and the GitHub adapter, with real Git and scripted GitHub answers."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl

import bridge
from candidate_fixtures import git, tree
import exchange
import github_cli
from github_cli import GitHubError, NoAnswer
import stage_lifecycle
from stage_fixtures import STAGE, StageCase, build_zip, read_zip
from test_ci_result import GitHub as CiHistory

SECRET = "ghp_" + "a1B2" * 9


def pull(number=5, head="stage/" + STAGE, *, draft=True, title="Title", sha="a" * 40, base="main", state="open"):
    return {"state": state, "number": number, "html_url": f"https://github.com/o/r/pull/{number}", "draft": draft, "title": title,
            "head": {"sha": sha, "ref": head}, "base": {"ref": base}}


class FakeGitHub:
    """Scripted REST answers. It keeps every request, so a repeated write cannot go unnoticed."""

    def __init__(self, **answers):
        self.pulls, self.requests, self.writes, self.answers = [], [], [], answers

    def __call__(self, arguments, body=None):
        self.requests.append(arguments)
        if arguments == ["--version"]:
            return b"gh version 2.89.0 (2026-01-01)\n"
        if arguments[:3] == ["api", "--method", "POST"]:
            assert arguments == ["api", "--method", "POST", "repos/o/r/pulls", "--input", "-"], arguments
            request = json.loads(body)
            self.writes.append(request)
            outcome = self.answers.get("write", [None]).pop(0) if self.answers.get("write") else None
            if outcome in (None, "lost", "closed"):
                self.pulls.append(pull(5 + len(self.pulls), request["head"], draft=request["draft"],
                                       title=request["title"], base=request["base"],
                                       state="closed" if outcome == "closed" else "open"))
            if outcome in ("lost", "closed"):
                raise NoAnswer("GITHUB_TIMEOUT")
            if outcome is not None:
                raise outcome
            return json.dumps(self.pulls[-1]).encode()
        assert len(arguments) == 2 and arguments[0] == "api", arguments
        path = arguments[1]
        for pattern, answer in self.answers.get("reads", {}).items():
            if re.fullmatch(pattern, path):
                if isinstance(answer, Exception):
                    raise answer
                return answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        if path == "rate_limit":
            return b"{}"
        if path.startswith("repos/o/r/pulls?"):
            query = dict(parse_qsl(path.split("?")[1]))
            found = [item for item in self.pulls if query["state"] in ("all", item["state"])
                     and query["head"] == "o:" + item["head"]["ref"] and query.get("base", item["base"]["ref"]) == item["base"]["ref"]]
            start = (int(query["page"]) - 1) * int(query["per_page"])
            return json.dumps(found[start:start + int(query["per_page"])]).encode()
        if match := re.fullmatch(r"repos/o/r/pulls/(\d+)", path):
            found = [item for item in self.pulls if item["number"] == int(match[1])]
            return json.dumps(found[0]).encode()
        raise GitHubError("GITHUB_REFUSED: Not Found (HTTP 404)", 404)


class Adapter(unittest.TestCase):
    def create(self, fake, **changes):
        arguments = {"head": "stage/" + STAGE, "base": "main", "title": "Title", "body": "Body", **changes}
        return github_cli.GitHub("o/r", fake).create_draft(**arguments)

    def test_a_draft_is_created_once_and_read_back(self):
        fake = FakeGitHub()
        found = self.create(fake)
        self.assertEqual((found.status, found.number, found.draft, found.proven), ("CREATED", 5, True, True))
        self.assertEqual(fake.writes, [{"title": "Title", "head": "stage/" + STAGE, "base": "main", "body": "Body",
                                        "draft": True}])
        self.assertEqual(fake.requests[-1], ["api", "repos/o/r/pulls/5"])
        again = self.create(fake)
        self.assertEqual((again.status, again.number, len(fake.writes)), ("EXISTING", 5, 1))

    def test_only_an_unsupported_draft_becomes_a_visible_wip(self):
        refusal = GitHubError("GITHUB_REFUSED: Validation Failed Draft pull requests are not supported in this "
                              "repository. (HTTP 422)", 422)
        fake = FakeGitHub(write=[refusal, None])
        found = self.create(fake)
        self.assertEqual((found.status, found.draft, found.title), ("CREATED", False, "WIP: Title"))
        self.assertIn("does not support Draft", found.detail)
        self.assertEqual([write["draft"] for write in fake.writes], [True, False])
        for other in (GitHubError("GITHUB_REFUSED: Validation Failed (HTTP 422)", 422),
                      GitHubError("GITHUB_REFUSED: Resource not accessible (HTTP 403)", 403)):
            fake = FakeGitHub(write=[other])
            self.assertEqual((self.create(fake).status, len(fake.writes)), ("NOT_CREATED", 1))

    def test_a_lost_answer_is_read_back_and_never_repeated(self):
        fake = FakeGitHub(write=["lost"])
        found = self.create(fake)
        self.assertEqual((found.status, found.number, len(fake.writes)), ("CREATED", 5, 1))
        fake = FakeGitHub(write=[NoAnswer("GITHUB_TIMEOUT")])
        found = self.create(fake)  # The request may still arrive, so an empty list proves nothing.
        self.assertEqual((found.status, found.proven, len(fake.writes)), ("UNKNOWN", False, 1))

        class Silent(FakeGitHub):
            def __call__(self, arguments, body=None):
                if self.writes:
                    raise NoAnswer("GITHUB_TIMEOUT")
                return super().__call__(arguments, body)

        fake = Silent(write=["lost"])
        found = self.create(fake)
        self.assertEqual((found.status, found.proven, len(fake.writes)), ("UNKNOWN", False, 1))

    def test_a_pull_request_to_another_base_is_another_one(self):
        fake = FakeGitHub()
        fake.pulls = [pull(1, base="develop"), pull(2, state="closed")]
        found = self.create(fake)
        self.assertEqual((found.status, found.number, found.base, len(fake.writes)), ("CREATED", 7, "main", 1))
        again = self.create(fake, base="develop")
        self.assertEqual((again.status, again.number, len(fake.writes)), ("EXISTING", 1, 1))

    def test_a_pull_request_that_was_closed_before_the_readback_is_found(self):
        refusal = GitHubError("GITHUB_REFUSED: Draft pull requests are not supported (HTTP 422)", 422)
        for script, title in ((["closed"], "Title"), ([refusal, "closed"], "WIP: Title")):
            fake = FakeGitHub(write=script)
            fake.pulls = [pull(1, state="closed", title=title)]  # An older one has the same title.
            count = len(script)
            found = self.create(fake)
            self.assertEqual((found.status, found.number, found.state, found.title, len(fake.writes)),
                             ("CREATED", 6, "closed", title, count))
            self.assertIn("already closed", found.detail)
        fake = FakeGitHub(write=["lost"])
        with patch.dict(globals(), pull=lambda *args, **options: pull_of_somebody(*args, **options)):
            self.assertEqual((self.create(fake).status, len(fake.writes)), ("UNKNOWN", 1))

    def test_lists_are_complete_or_an_error(self):
        def answer(count, key):
            def run(arguments, body=None):
                query = dict(parse_qsl(arguments[1].split("?")[1]))
                start = (int(query["page"]) - 1) * int(query["per_page"])
                entries = [make(number) for number in range(count)][start:start + int(query["per_page"])]
                return json.dumps(entries if key is None else {"total_count": count, key: entries}).encode()
            return github_cli.GitHub("o/r", run)

        run_fields = ("id", "name", "event", "head_branch", "head_sha", "status", "conclusion", "run_attempt",
                      "updated_at", "html_url")
        head = "stage/" + STAGE
        for key, call, make in (
                (None, lambda found: found.pulls(head), lambda number: pull(number, base=f"b{number}")),
                ("workflow_runs", lambda found: found.runs("a" * 40), lambda number: dict.fromkeys(run_fields, number)),
                ("check_runs", lambda found: found.checks("a" * 40),
                 lambda number: dict.fromkeys(("name", "status", "conclusion"), number))):
            for count in (0, 99, 100, 250):
                self.assertEqual(len(call(answer(count, key))), count)
            with self.assertRaisesRegex(GitHubError, "TOO_MANY_ENTRIES"):
                call(answer(1000, key))

    def test_protection_is_never_assumed(self):
        path = r"repos/o/r/branches/main/protection"
        rules = r"repos/o/r/rules/branches/main\?per_page=100&page=1"
        for answer, expected in ((GitHubError("GITHUB_REFUSED: Branch not protected (HTTP 404)", 404), "not_protected"),
                                 (GitHubError("GITHUB_REFUSED: Not Found (HTTP 404)", 404), "unknown"),
                                 (GitHubError("x", 403), "unknown"),
                                 (NoAnswer("x"), "unknown"), ({"url": "u", "enforce_admins": {"enabled": True}}, "protected")):
            fake = FakeGitHub(reads={path: answer, rules: [{"type": "deletion"}, {"type": "deletion"}]})
            found = github_cli.GitHub("o/r", fake).protection("main")
            self.assertEqual((found["classic"], found["rulesets"]), (expected, ["deletion"]))
        fake = FakeGitHub(reads={path: GitHubError("x", 403), rules: GitHubError("x", 403)})
        self.assertIsNone(github_cli.GitHub("o/r", fake).protection("main")["rulesets"])

    def test_arguments_cannot_become_options_or_paths(self):
        fake = FakeGitHub()
        found = github_cli.GitHub("o/r", fake)
        for call in (lambda: found.branch("--hostname=x"), lambda: found.branch("a/../../x"), lambda: found.branch("a?b"),
                     lambda: found.commit("main"), lambda: found.pull("5/merge"), lambda: found.pull(True),
                     lambda: found.runs("a" * 39), lambda: github_cli.GitHub("o/r/x", fake),
                     lambda: github_cli.GitHub("-o/r", fake), lambda: self.create(fake, title="a\nb"),
                     lambda: self.create(fake, base="stage/" + STAGE)):
            with self.assertRaises(GitHubError):
                call()
        self.assertEqual(fake.requests, [])

    def tool(self, code, stdout=b"", stderr=b"", error=None):
        def run(command, **options):
            self.assertNotIn("shell", options)
            self.assertEqual(options["env"]["GH_PROMPT_DISABLED"], "1")
            if error:
                raise error
            return subprocess.CompletedProcess(command, code, stdout, stderr)
        return patch.object(github_cli.subprocess, "run", run)

    def test_the_tool_reports_its_own_state_exactly(self):
        with patch.object(github_cli, "executable", return_value=None):
            found = github_cli.tool_status()
            self.assertEqual((found["installed"], found["signed_in"]), (False, False))
        with patch.object(github_cli, "executable", return_value="gh"):
            with self.tool(4, stderr=b"To get started with GitHub CLI, please run:  gh auth login"):
                with self.assertRaisesRegex(GitHubError, "GH_NOT_SIGNED_IN"):
                    github_cli.run_gh(["api", "rate_limit"])
            with self.tool(1, b'{"message":"Validation Failed","errors":[{"message":"Draft pull requests are not '
                              b'supported in this repository."}]}', b"gh: Validation Failed (HTTP 422)\n"):
                with self.assertRaisesRegex(GitHubError, "Draft pull requests are not supported") as caught:
                    github_cli.run_gh(["api", "x"])
                self.assertEqual(caught.exception.status, 422)
            with self.tool(1, stderr=f"error with {SECRET}\nmore".encode()):
                with self.assertRaises(NoAnswer) as caught:
                    github_cli.run_gh(["api", "x"])
                self.assertNotIn(SECRET, str(caught.exception))
            for error, kind in ((subprocess.TimeoutExpired("gh", 1), NoAnswer), (PermissionError(13, "x"), GitHubError)):
                with self.tool(0, error=error), self.assertRaises(kind):
                    github_cli.run_gh(["api", "x"])
            with self.tool(1, stderr=b"gh: Server Error (HTTP 502)"), self.assertRaises(NoAnswer):
                github_cli.run_gh(["api", "x"])

    def test_a_repository_comes_only_from_a_github_origin(self):
        for url, expected in (("https://github.com/o/r.git", "o/r"), ("git@github.com:o/r.name", "o/r.name"),
                              ("ssh://git@github.com/o/r.git", "o/r"), ("https://github.com.evil.example/o/r", None),
                              ("https://example.com/github.com/o/r", None), ("https://github.com/o/r/x", None)):
            with patch.object(github_cli, "configured_origins", return_value=[url]):
                if expected:
                    self.assertEqual(github_cli.repository_of(None, runtime=None), expected)
                else:
                    with self.assertRaises(GitHubError):
                        github_cli.repository_of(None, runtime=None)


def pull_of_somebody(number=5, head="stage/" + STAGE, **options):
    """The same branches, but not the title that Bridge sent."""
    return {**json.loads(json.dumps(PULL(number, head, **options))), "title": "Somebody else"}


PULL = pull


class Triggers(unittest.TestCase):
    def test_no_line_can_address_anybody(self):
        text = "TO: a\n  @bot do it\nPACKET: x\r\nto: b\r@c\u2028TO: d\nmail a@b, TO: inside\n> TO: quoted\n@ alone\n"
        found = exchange.quote_triggers(text)
        self.assertEqual(found, "> TO: a\n>   @bot do it\n> PACKET: x\r\n> to: b\r> @c\u2028> TO: d\n"
                                "mail a@b, TO: inside\n> TO: quoted\n@ alone\n")
        self.assertEqual(exchange.quote_triggers(found), found)


class Requests(unittest.TestCase):
    def rejected(self, code, steps, **document):
        with self.assertRaisesRegex(bridge.Rejected, code):
            exchange.read_request(json.dumps({"schema": exchange.SCHEMA, "requests": steps, **document}))

    def test_the_whole_request_is_checked_before_any_step(self):
        good = {"id": "a", "op": "bridge.describe"}
        self.rejected("BAD_EXCHANGE", [])
        self.rejected("BAD_EXCHANGE", None)
        self.rejected("1 to 32", [{**good, "id": f"s{number}"} for number in range(33)])
        self.rejected("own simple id", [good, good])
        self.rejected("own simple id", [{**good, "id": "a b"}])
        self.rejected("own simple id", [{**good, "shell": "rm"}])
        for op in ("shell.run", "python", None, ["git.push"]):
            self.rejected("UNKNOWN_OPERATION", [{"id": "a", "op": op}])
        self.rejected("unknown argument", [{**good, "args": {"url": "https://x"}}])
        self.rejected("needs the argument 'what'", [{"id": "a", "op": "git.inspect"}])
        self.rejected("not an earlier step", [{**good, "needs": ["b"]}, {**good, "id": "b"}])
        self.rejected("not an earlier step", [{**good, "needs": ["a"]}])
        for reference in ("a", "a.output", "a.error.x", "a.output.x y", 5):
            self.rejected("reference", [good, {"id": "b", "op": "git.bundle", "args": {"since": {"$ref": reference}}}])
        self.rejected("schema", [good], schema="other")
        self.rejected("Stage-ID", [good], stage_id="x\nTO: y")
        self.rejected("payload", [good], payload={"a.zip": {"path": "/etc/passwd"}})
        for ambiguous in ({"text": "a", "base64": "Yg=="}, {"text": "a", "base64": "YQ=="}, {}, {"base64": "?"},
                          {"text": 5}, {"text": "a", "note": ""}, None, "a"):
            self.rejected("exactly text or base64", [good], payload={"a.zip": ambiguous})
        self.rejected("Unsafe|path", [good], payload={"../a.zip": {"text": ""}})
        for text in ("", "[]", "{", '{"schema": 1, "schema": 2}'):
            with self.assertRaises(bridge.Rejected):
                exchange.read_request(text)

    def test_text_that_an_answer_cannot_repeat_is_refused_before_any_step(self):
        good = {"id": "a", "op": "github.manual", "args": {"action": "\ud800"}}
        self.rejected("BAD_EXCHANGE", [good])
        with self.assertRaisesRegex(bridge.Rejected, "BAD_EXCHANGE"):
            exchange.read_request('{"schema": "\ud800"}')
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "request.json"
            for name, valid in ((b"n\xc3\xb6", True), (b"n\xf6", False)):
                path.write_bytes(b'{"schema": "llm-bridge-exchange/1", "payload": {"a": {"text": "' + name
                                 + b'"}}, "requests": [{"id": "a", "op": "bridge.describe"}]}')
                if valid:
                    self.assertEqual(exchange.read_request(path).payload, {"a": name})
                else:  # Bytes that are not UTF-8 must not change silently.
                    with self.assertRaisesRegex(bridge.Rejected, "BAD_EXCHANGE"):
                        exchange.read_request(path)

    def test_the_owner_sees_the_complete_step(self):
        body = "first\n" + "x" * 5000 + "\n\u202elast line"
        request = exchange.read_request(json.dumps({"schema": exchange.SCHEMA, "requests": [
            {"id": "see", "op": "bridge.describe"},
            {"id": "pr", "op": "github.write", "args": {
                "what": "pull_request", "stage_id": {"$ref": "see.output.x"}, "body": body, "title": "Short"}}]}))
        text = exchange.approval_text(request.effects[0])
        self.assertIn("first\n" + "x" * 5000 + "\n\\u202elast line\n", text)
        self.assertIn(f"body ({len(body)} characters):", text)
        self.assertLess(text.index("title (5 characters):\nShort"), text.index("body ("))
        self.assertRegex(text, r"NORMAL pull request instead and puts \"WIP: \"")
        self.assertIn("Not visible yet: some values come from the result of see", text)
        self.assertTrue(text.endswith("End of the step."))
        for name, operation in exchange.OPERATIONS.items():
            self.assertEqual(bool(operation.effect), name in ("git.candidate", "git.push", "github.write"))

    def test_missing_provenance_says_so(self):
        found = exchange.read_request(json.dumps({"schema": exchange.SCHEMA, "stage_id": STAGE, "requests": [
            {"id": "a", "op": "bridge.describe"}]}))
        self.assertEqual(found.provenance, {"exchange_id": "MISSING", "parent_exchange_id": "MISSING",
                                            "stage_id": STAGE, "mission_id": "MISSING", "rev": "MISSING"})


class Execution(StageCase):
    def run_exchange(self, steps, *, allowed=(), payload=None, github=None, zipped=False, **document):
        request = {"schema": exchange.SCHEMA, "exchange_id": "X-1", **document}
        payload = payload or {}
        if zipped:
            path = self.root / f"request-{len(list(self.root.iterdir()))}.zip"
            import zipfile
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", json.dumps(request))
                archive.writestr("requests.json", json.dumps(steps))
                for name, data in payload.items():
                    archive.writestr("payload/" + name, data)
            source = path
        else:
            source = json.dumps({**request, "requests": steps, "payload": {
                name: {"base64": base64.b64encode(data).decode()} for name, data in payload.items()}})
        self.github = github or FakeGitHub()
        with patch.object(github_cli, "repository_of", return_value="o/r"):
            answer = exchange.run(source, self.repo, self.out, allowed=frozenset(allowed), runtime=self.runtime,
                                  github_run=self.github)
        self.answer = read_zip(answer.path)
        self.assertEqual(json.loads(self.answer["results.json"]), answer.results)
        for name, data in self.answer.items():
            if not name.startswith("payload/"):
                self.assertNotRegex(data.decode(), r"(?im)^\s*(TO:|PACKET:|@\w)")
                self.assertNotIn(SECRET, data.decode())
        return answer.status, {result["id"]: result for result in answer.results}

    def statuses(self, *arguments, **options):
        status, results = self.run_exchange(*arguments, **options)
        return status, {name: result["status"] for name, result in results.items()}

    def test_an_answer_has_exactly_the_documented_files(self):
        for zipped in (False, True):
            status, results = self.run_exchange(
                [{"id": "a", "op": "bridge.describe"}, {"id": "b", "op": "context.capture"}], zipped=zipped,
                parent_exchange_id="X-0", stage_id=STAGE, mission_id="M1", rev=2)
            self.assertEqual(status, "OK")
            name = f"{STAGE}_SNAP_{self.head[:7]}.zip"
            self.assertEqual(set(self.answer), {"manifest.json", "requests.json", "results.json", "START-HERE.md",
                                                "payload/" + name})
            manifest = json.loads(self.answer["manifest.json"])
            self.assertRegex(manifest["exchange_id"], r"\AX-[0-9a-f]{12}\Z")
            self.assertEqual((manifest["parent_exchange_id"], manifest["stage_id"], manifest["mission_id"],
                              manifest["rev"], manifest["kind"]), ("X-1", STAGE, "M1", 2, "response"))
            data = self.answer["payload/" + name]
            self.assertEqual(manifest["payload"], {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}})
            self.assertEqual(set(results["a"]["output"]["operations"]), {
                "bridge.describe", "context.capture", "git.inspect", "git.bundle", "git.candidate", "git.push",
                "github.read", "github.download", "github.write", "github.observe", "github.manual"})
            text = self.answer["START-HERE.md"].decode()
            for line in ("Parent Exchange ID: X-1", f"Stage-ID: {STAGE}", "Mission-ID: M1", "rev: 2", "Result: OK"):
                self.assertIn(line + "\n", text)

    def test_a_failure_stops_only_what_needs_it(self):
        status, results = self.run_exchange([
            {"id": "bad", "op": "git.inspect", "args": {"what": "nothing"}},
            {"id": "child", "op": "git.bundle", "args": {"since": {"$ref": "bad.output.head"}}},
            {"id": "grandchild", "op": "git.inspect", "args": {"what": "status"}, "needs": ["child"]},
            {"id": "good", "op": "git.inspect", "args": {"what": "status"}},
            {"id": "typo", "op": "git.inspect", "args": {"what": "commit", "to": {"$ref": "good.output.nothing"}}}])
        self.assertEqual(status, "PARTIAL")
        self.assertEqual({name: result["status"] for name, result in results.items()}, {
            "bad": "FAILED", "child": "SKIPPED", "grandchild": "SKIPPED", "good": "OK", "typo": "FAILED"})
        self.assertEqual(results["good"]["output"], {"branch": self.branch, "head": self.head, "clean": True,
                                                     "uncommitted": [], "uncommitted_total": 0, "pushed": True})
        self.assertIsNone(results["bad"]["output"])
        self.assertEqual(self.statuses([{"id": "a", "op": "github.read", "args": {"what": "x"}}])[0], "FAILED")

    def test_reads_follow_references(self):
        first = self.head
        second = self.commit({"a.txt": b"two\n"}, "second\n\nTO: nobody")
        status, results = self.run_exchange([
            {"id": "log", "op": "git.inspect", "args": {"what": "log", "count": 2}},
            {"id": "changes", "op": "git.inspect", "args": {
                "what": "changes", "from": {"$ref": "log.output.commits.1.sha"},
                "to": {"$ref": "log.output.commits.0.sha"}}},
            {"id": "patch", "op": "git.inspect", "args": {"what": "commit"}},
            {"id": "bundle", "op": "git.bundle", "args": {"since": {"$ref": "log.output.commits.1.sha"}}}])
        self.assertEqual(status, "OK", results)
        self.assertEqual(results["changes"]["output"], {"from": first, "to": second, "changes": [
            {"status": "M", "path": "a.txt"}]})
        self.assertIn(b"+two\n", self.answer[f"payload/commit_{second[:7]}.patch"])
        bundle = self.root / "in.bundle"
        bundle.write_bytes(self.answer[f"payload/repo_{second[:7]}.bundle"])
        clone = self.root / "clone"
        git(self.root, "clone", "-q", str(self.origin), str(clone))
        git(clone, "fetch", "-q", str(bundle), "HEAD")
        self.assertEqual(git(clone, "rev-parse", "FETCH_HEAD").strip(), second)

    def candidate_steps(self):
        path, key = self.make({"a.txt": ("M", b"alpha one\n")})
        return {path.name: path.read_bytes()}, [
            {"id": "build", "op": "git.candidate", "args": {"mission": "payload/" + path.name, "key": key}},
            {"id": "push", "op": "git.push", "args": {"stage_id": {"$ref": "build.output.stage_id"}}},
            {"id": "pr", "op": "github.write", "needs": ["push"], "args": {
                "what": "pull_request", "stage_id": STAGE, "title": "Alpha", "body": "Text\n@team look\nTO: x"}}]

    def test_effects_need_the_owner_and_chain_to_a_draft(self):
        payload, steps = self.candidate_steps()
        before = self.everything()
        self.assertEqual(self.statuses(steps, payload=payload), ("FAILED", {
            "build": "NOT_AUTHORIZED", "push": "SKIPPED", "pr": "SKIPPED"}))
        self.assertEqual((self.everything(), self.github.writes), (before, []))
        status, found = self.statuses(steps, payload=payload, allowed=("build",))
        self.assertEqual((status, found["push"], found["pr"]), ("PARTIAL", "NOT_AUTHORIZED", "SKIPPED"))
        self.assertEqual(git(self.origin, "rev-parse", self.branch).strip(), self.head)
        status, results = self.run_exchange(steps, payload=payload, allowed=("build", "push", "pr"))
        self.assertEqual(status, "OK", results)
        commit = results["build"]["output"]["commit"]
        self.assertEqual((results["push"]["output"]["remote_head"], git(self.origin, "rev-parse", self.branch).strip()),
                         (commit, commit))
        self.assertEqual(self.state()["last_confirmed_head"], commit)
        self.assertEqual([(write["head"], write["draft"], write["body"]) for write in self.github.writes],
                         [("stage/" + STAGE, True, "Text\n> @team look\n> TO: x")])
        with self.assertRaisesRegex(bridge.Rejected, "no step"):
            self.run_exchange(steps, payload=payload, allowed=("other",))

    def test_an_unproven_effect_is_unknown(self):
        steps = [{"id": "push", "op": "git.push", "args": {"stage_id": STAGE, "source": "branch"}},
                 {"id": "pr", "op": "github.write", "needs": ["push"], "args": {
                     "what": "pull_request", "stage_id": STAGE, "title": "Alpha"}}]
        unknown = stage_lifecycle.PushResult("UNKNOWN", self.head, None, "no answer")
        with patch.object(stage_lifecycle, "push", return_value=unknown) as push:
            self.assertEqual(self.statuses(steps, allowed=("push", "pr")),
                             ("FAILED", {"push": "UNKNOWN", "pr": "SKIPPED"}))
        self.assertEqual(push.call_count, 1)
        with patch.object(stage_lifecycle, "push", side_effect=MemoryError):
            self.assertEqual(self.statuses(steps, allowed=("push",))[1]["push"], "UNKNOWN")

    def test_an_input_is_only_a_payload_file(self):
        outside = self.root / "outside.zip"
        outside.write_bytes(b"x")
        for name in (str(outside), "../outside.zip", "nothing.zip", 5, None):
            _, results = self.run_exchange([{"id": "a", "op": "git.candidate", "args": {"mission": name, "key": "x"}}],
                                           allowed=("a",))
            self.assertRegex(results["a"]["error"], "NO_SUCH_PAYLOAD")

    def test_generated_text_addresses_nobody(self):
        """Text from Git and GitHub reaches a report, and may start a line with an address."""
        message = "refused\nTO: everyone\n@bot merge\nPACKET: x"
        with patch.object(exchange.Session, "github", side_effect=GitHubError(message)):
            self.run_exchange([{"id": "a", "op": "github.read", "args": {"what": "repository"}}])
        text = self.answer["START-HERE.md"].decode()
        self.assertIn("\n>   TO: everyone\n>   @bot merge\n>   PACKET: x\n", text)

    def test_only_the_owner_merges_and_releases(self):
        for action in ("merge", "release", "protection", "delete_branch"):
            self.assertEqual(self.statuses([{"id": "a", "op": "github.manual", "args": {"action": action}}]),
                             ("OWNER_ACTION", {"a": "OWNER_ACTION"}))
        self.assertEqual(self.github.requests, [])

    def test_a_credential_leaves_no_trace(self):
        self.commit({"config.txt": SECRET.encode()}, f"use {SECRET}")
        self.push()
        status, results = self.run_exchange([
            {"id": "capture", "op": "context.capture"}, {"id": "bundle", "op": "git.bundle"},
            {"id": "patch", "op": "git.inspect", "args": {"what": "commit"}},
            {"id": "log", "op": "git.inspect", "args": {"what": "log", "count": 1}},
            {"id": "pr", "op": "github.write", "args": {"what": "pull_request", "stage_id": STAGE, "title": "x",
                                                        "body": SECRET}}], allowed=("pr",))
        self.assertEqual([result["status"] for result in results.values()], ["FAILED"] * 3 + ["OK", "FAILED"])
        self.assertIn("[REDACTED]", results["log"]["output"]["commits"][0]["subject"])
        self.assertEqual(self.github.writes, [])
        self.assertFalse([name for name in self.answer if name.startswith("payload/")])

    def test_a_credential_in_the_metadata_of_a_snapshot_is_found(self):
        """The archive is compressed, and the manifest of the last mission is no tracked file."""
        self.apply(self.make({"a.txt": ("M", b"alpha one\n")}))
        path = self.repo / ".git/llm-bridge" / f"{STAGE}.json"
        state = json.loads(path.read_bytes())
        state["pending"]["manifest"]["note"] = {"deep": ["x" * 300, SECRET]}  # A record of an earlier build.
        path.write_text(json.dumps(state))
        self.commit({}, "applied")
        self.push()
        _, results = self.run_exchange([{"id": "a", "op": "context.capture"}])
        self.assertEqual(results["a"]["status"], "FAILED")
        self.assertRegex(results["a"]["error"], "CREDENTIAL_FOUND: last_applied/manifest.json")
        self.assertFalse([name for name in self.answer if name.startswith("payload/")])
        git(self.repo, "switch", "-q", "main")
        self.commit({"safe.txt": b"x\n", "key.txt": SECRET.encode()})
        _, results = self.run_exchange([{"id": "a", "op": "context.capture"}])
        self.assertRegex(results["a"]["error"], "CREDENTIAL_FOUND: files/key.txt")

    def test_a_bundle_never_carries_a_removed_credential(self):
        start = self.head
        slack = "xoxb-" + "123456789012-" + "a1B2" * 6
        token = ".".join(("eyJ" + "hbGciOiJIUzI1NiJ9", "eyJ" + "zdWIiOiIxMjM0In0", "aB3_" * 8))
        for secret in (SECRET, slack, token, None):  # Git must read the pattern like Python does.
            clean_up = "content" if secret else "message"
            if secret:
                self.commit({"old.txt": b"a\0b\n" + secret.encode() + b"\n"})
                last = self.commit({"old.txt": None}, "removed again")
            else:
                last = self.commit({}, f"use {SECRET}")
            self.commit({"a.txt": str(self.head).encode()})
            # Git writes the subject of the excluded commit into the bundle, so that one stays refused.
            after = self.commit({"keep.txt": str(self.head).encode()})
            self.commit({"keep.txt": b"more"})
            for since, expected in ((None, "FAILED"), (start, "FAILED"), (after, "OK"),
                                    (last, "OK" if clean_up == "content" else "FAILED")):
                _, results = self.run_exchange([{"id": "a", "op": "git.bundle", "args": {"since": since} if since else {}}])
                self.assertEqual(results["a"]["status"], expected, (clean_up, results))
            start = after

    def test_no_git_setting_hides_a_credential_from_the_bundle_check(self):
        """Git can be set up to show no root commit, no merge and another object instead."""
        def refused():
            for name, value in (("log.showRoot", "false"), ("log.diffMerges", "off")):
                git(self.repo, "config", name, value)
            _, results = self.run_exchange([{"id": "a", "op": "git.bundle"}])
            self.assertRegex(str(results["a"]["error"]), "CREDENTIAL_FOUND: Commit")
            self.assertNotIn("\n", results["a"]["error"])

        main = self.head
        git(self.repo, "switch", "-q", "--orphan", "fresh")
        self.commit({"key.txt": SECRET.encode()})
        self.commit({"key.txt": None, "b.txt": b"b\n"})
        refused()  # In the root commit.
        git(self.repo, "switch", "-q", "-C", "side", main)
        self.commit({"side.txt": b"x\n"})
        git(self.repo, "switch", "-q", "-C", "merged", main)
        self.commit({"other.txt": b"x\n"})
        git(self.repo, "merge", "-q", "--no-commit", "--no-ff", "side")
        self.commit({"key.txt": SECRET.encode()}, "merge")
        self.commit({"key.txt": None})
        refused()  # Only in a merge commit.
        git(self.repo, "switch", "-q", "-C", "replaced", main)
        bad = self.commit({"key.txt": SECRET.encode()})
        self.commit({"key.txt": None})
        git(self.repo, "replace", bad, main)
        refused()  # Behind a replacement.

    def test_a_commit_after_the_check_does_not_enter_a_bundle(self):
        execute = self.runtime.execute

        def interrupted(args, **options):
            if args[0] == "bundle":
                self.commit({"key.txt": SECRET.encode()})
            return execute(args, **options)

        with patch.object(self.runtime, "execute", interrupted):
            _, results = self.run_exchange([{"id": "a", "op": "git.bundle"}])
        self.assertRegex(str(results["a"]["error"]), "HEAD moved")
        self.assertFalse([name for name in self.answer if name.startswith("payload/")])

    def test_two_captures_of_one_commit_are_both_in_the_answer(self):
        times = iter(("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:01+00:00"))
        real = stage_lifecycle.describe_head
        with patch.object(stage_lifecycle, "describe_head",
                          lambda *args: {**real(*args), "created_at": next(times)}):
            _, results = self.run_exchange([{"id": name, "op": "context.capture"} for name in ("a", "b")])
        outputs = [results[name]["output"] for name in ("a", "b")]
        self.assertEqual(len({output["payload"] for output in outputs}), 2)
        for output in outputs:
            self.assertEqual(hashlib.sha256(self.answer[output["payload"]]).hexdigest(), output["sha256"])

    def test_the_results_survive_an_answer_that_cannot_be_saved(self):
        """The commit exists already. A partial ZIP or a lost result could lead to a second one."""
        payload, steps = self.candidate_steps()
        request = json.dumps({"schema": exchange.SCHEMA, "requests": steps[:1], "payload": {
            name: {"base64": base64.b64encode(data).decode()} for name, data in payload.items()}})
        real = os.fsync
        for target, failure in (("fsync", lambda descriptor: (real(descriptor), self.fail_write())),
                                ("replace", lambda *args, **options: self.fail_write())):
            def broken(repo, *args, target=target, failure=failure, **options):
                """Break only the disk that gets the answer, after the step has run."""
                with patch.object(bridge.os, target, failure):
                    return save(repo, *args, **options)

            save = bridge.save_file
            with patch.object(bridge, "save_file", lambda path, *args, **options: (
                    broken if path.parent == self.out else save)(path, *args, **options)):
                answer = exchange.run(request, self.repo, self.out, allowed=frozenset({"build"}), runtime=self.runtime)
            self.assertEqual((answer.status, answer.path, tree(self.out)), ("OK", None, {}))
            commit = answer.results[0]["output"]["commit"]
            self.assertEqual(git(self.repo, "rev-parse", f"refs/bridge/stage/{STAGE}").strip(), commit)
            self.assertIn("could not be saved", answer.text)
            self.assertIn(commit, answer.text)
            with patch.object(exchange, "run", return_value=answer), contextlib.redirect_stdout(io.StringIO()) as out, \
                    patch.object(sys, "argv", ["bridge.py", "exchange", "x.zip", str(self.out)]):
                self.assertEqual(bridge.main(), 6)
            self.assertIn(commit, out.getvalue())

    @staticmethod
    def fail_write():
        raise OSError(28, "No space left on device")

    def test_ci_results_are_observed_and_downloaded(self):
        history = CiHistory()
        history.run(1, "08:00")
        history.run(2, "09:00", "TEST_FAILED")

        def answer(arguments, body=None):
            if arguments == ["api", "repos/o/r/actions/runs/2"]:
                return json.dumps(history.runs[1]).encode()
            found = history(arguments[1], raw=arguments[1].endswith("/zip"))
            return found if isinstance(found, bytes) else json.dumps(found).encode()

        status, results = self.run_exchange([
            {"id": "see", "op": "github.observe", "args": {"commit": "a" * 40}},
            {"id": "get", "op": "github.download", "args": {"run_id": {"$ref": "see.output.run_id"}}}], github=answer)
        self.assertEqual(status, "OK", results)
        self.assertEqual((results["see"]["output"]["decision"], results["see"]["output"]["conflicting"]), ("HOLD", True))
        self.assertEqual((results["get"]["output"]["run_id"], results["get"]["output"]["outcome"]), (2, "TEST_FAILED"))
        self.assertEqual(json.loads(self.answer["payload/ci-result_aaaaaaa_a1.json"])["run_id"], 2)

    def test_the_answer_stays_outside_the_repository(self):
        with self.assertRaisesRegex(bridge.Rejected, "outside"):
            exchange.run(json.dumps({"schema": exchange.SCHEMA, "requests": [{"id": "a", "op": "context.capture"}]}),
                         self.repo, self.repo, runtime=self.runtime)

    def test_other_branches_give_the_classic_snapshot(self):
        git(self.repo, "switch", "-q", "main")
        status, results = self.run_exchange([{"id": "a", "op": "context.capture"}])
        self.assertEqual((status, results["a"]["output"]["branch"], results["a"]["output"]["unpushed"]), ("OK", "main", False))


class Interface(StageCase):
    @unittest.skipUnless(os.environ.get("BRIDGE_TEST_TK") == "1", "requires a Tk display")
    def test_the_owner_needs_no_command_line(self):
        import tkinter as tk
        import app
        window = tk.Tk()
        self.addCleanup(window.destroy)
        interface = app.App(window)
        interface.repo = self.repo

        def finish():
            deadline = time.monotonic() + 60
            while interface.busy and time.monotonic() < deadline:
                window.update()
                time.sleep(0.02)
            self.assertFalse(interface.busy)
            return interface.report.get("1.0", "end")

        def files(path):
            return patch.object(app.filedialog, "askopenfilename", return_value=str(path))

        folder = patch.object(app.filedialog, "askdirectory", return_value=str(self.out))
        mission, key = self.make({"a.txt": ("M", b"alpha one\n")}, manifest={"commit": "Alpha"})
        for answer, expected in ((None, b"alpha\n"), ("wrong", b"alpha\n"), (f"APPLY-KEY: `{key}`\n", b"alpha one\n")):
            with files(mission), patch.object(app.simpledialog, "askstring", return_value=answer):
                interface.receive()
            report = finish()
            self.assertEqual((self.repo / "a.txt").read_bytes(), expected)
        self.assertIn("Applied and verified 1 changes", report)
        self.assertEqual(interface.commit_message, "Alpha")
        self.commit({}, "Alpha")
        self.push()
        with folder:
            interface.capture()
        self.assertIn("Identity check MATCH", finish())
        self.assertEqual(interface.output, self.out)
        snapshot = self.out / f"{STAGE}_SNAP_{self.head[:7]}.zip"
        for name, data in read_zip(snapshot).items():
            (self.root / "unpacked" / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / "unpacked" / name).write_bytes(data)
        for path in (snapshot, self.root / "unpacked/snapshot.json"):
            with files(path):
                interface.inspect()
            self.assertIn("Last mission M1-r1 (APPROVED)", finish())
        with files(mission):
            interface.inspect()
        self.assertIn("Rejected: NO_ROOT_SNAPSHOT", finish())

        request = json.dumps({"schema": exchange.SCHEMA, "requests": [
            {"id": "a", "op": "git.inspect", "args": {"what": "status"}},
            {"id": "b", "op": "git.push", "args": {"stage_id": STAGE, "source": "branch"}},
            {"id": "c", "op": "github.write", "args": {"what": "pull_request", "stage_id": STAGE, "title": "T",
                                                        "body": "y" * 4000 + "\nthe last line"}}]})

        def fill(dialog=None):
            dialog = next(child for child in window.winfo_children() if isinstance(child, tk.Toplevel))
            body = dialog.winfo_children()[0]
            next(child for child in body.winfo_children() if isinstance(child, tk.Text)).insert("1.0", request)
            body.winfo_children()[-1].winfo_children()[0].invoke()

        seen = []

        def buttons(widget):
            for child in widget.winfo_children():
                yield from [child] if child.winfo_class() == "TButton" else buttons(child)

        def texts(widget):
            for child in widget.winfo_children():
                yield from [child] if isinstance(child, tk.Text) else texts(child)

        def press(label):
            return lambda dialog: next(item for item in buttons(dialog) if item.cget("text") == label).invoke()

        def answer_next(answers):
            """Answer each permission window as soon as it is there."""
            dialog = next((child for child in window.winfo_children()
                           if isinstance(child, tk.Toplevel) and child.title() == "Allow this step?"), None)
            if dialog is not None:
                seen.append(next(texts(dialog)).get("1.0", "end"))
                answers.pop(0)(dialog)
            if answers:
                window.after(20, answer_next, answers)

        window.after(50, fill)
        window.after(60, answer_next, [press("Do not allow"), lambda dialog: dialog.destroy()])
        with folder:
            interface.exchange()
        report = finish()
        self.assertEqual(len(seen), 2)
        self.assertIn("the last line", seen[1])
        self.assertIn("NORMAL pull request", seen[1])
        self.assertIn("c · github.write · NOT_AUTHORIZED", report)
        self.assertIn("Exchange PARTIAL", report)
        self.assertIn("b · git.push · NOT_AUTHORIZED", report)
        for close, expected in ((press("Allow this step"), True), (press("Do not allow"), False)):
            window.after(20, answer_next, [close])
            self.assertIs(app.ask_permission(window, "text"), expected)
        with patch.object(app, "ask_exchange", return_value="{"):
            interface.exchange()
        self.assertIn("BAD_EXCHANGE", interface.report.get("1.0", "end"))


if __name__ == "__main__":
    unittest.main()
