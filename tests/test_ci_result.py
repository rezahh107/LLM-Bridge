"""The CI evidence contract: test runner, classification, artifact, gate, release choice and workflows."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import ci_result
import run_suite

ROOT = Path(__file__).resolve().parents[1]
HEAD, OTHER = "a" * 40, "b" * 40
FINISHED = "2026-01-02T03:04:05+00:00"
RUN = {"sha": HEAD, "branch": "main", "event": "push", "run_id": 71, "run_attempt": 2}
PACKAGE = {"name": "LLM-Bridge-v0.5.0-Windows.zip", "sha256": "c" * 64}


def suite(passed=5, failed=0, skipped=1, *, missing=0, invalid=0, problems=(), accepted=None, **changes):
    counts = {"passed": passed, "failed": failed, "skipped": skipped, "missing": missing, "invalid": invalid}
    skips = sum(item["result"] == "unexpected skip" for item in problems)
    if accepted is None:
        accepted = not (failed or missing or invalid or problems) and passed > 0
    return {"schema": "suite-result/1", "total": sum(counts.values()), **counts,
            "unexpected_skips": skips, "problems": list(problems), "accepted": accepted, **changes}


ENVIRONMENT = {"os": "Linux-6", "python": "3.12.1", "git": "git version 2.50", "uv": "uv 0.11"}


def job(name, result="success", *, run=RUN, tests=None, built=PACKAGE, raw_suite=None, measured=HEAD,
        environment_values=ENVIRONMENT, **steps):
    """The needs entry of one platform job. ``steps`` overrides single outcomes."""
    outcomes = {}
    stopped = False
    for step, (_, only) in ci_result.STEPS.items():
        outcome = steps.get(step, "skipped" if stopped or only not in (None, name) else "success")
        stopped = stopped or outcome == "failure" and step != "suite"
        outcomes[step] = outcome
    outputs = {step: {} for step in outcomes}
    outputs["identity"] = {"checkout_sha": measured}
    outputs["environment"] = dict(environment_values)
    if outcomes["package"] == "success":
        outputs["package"] = built
    if outcomes["suite"] in ("success", "failure"):
        outputs["suite"] = {"result": json.dumps(tests or suite()) if raw_suite is None else raw_suite}
    return {"result": result, "outputs": {
        "steps": json.dumps({step: {"outcome": outcome, "conclusion": outcome, "outputs": outputs[step]}
                             for step, outcome in outcomes.items()}),
        "run": json.dumps({"platform": name, "run_id": str(run["run_id"]), "run_attempt": str(run["run_attempt"]),
                           "event": run["event"], "sha": run["sha"]})}}


FAILED = suite(4, 1, problems=[{"test": "test_x.Case.test_y", "result": "failed"}])


def combine(ubuntu, windows, run=RUN):
    return ci_result.aggregate({"verify_ubuntu": ubuntu, "verify_windows": windows}, run, finished_at=FINISHED)


def passing(**changes):
    run = {**RUN, **changes}
    return combine(job("ubuntu", run=run, measured=run["sha"]), job("windows", run=run, measured=run["sha"]), run)


class Runner(unittest.TestCase):
    def test_only_known_outcomes_count(self):
        for outcomes, expected in (
                (["passed"], "passed"), (["failed"], "failed"), (["passed", "failed"], "failed"), ([], "missing"),
                (["skipped: reason"], "skipped: reason"), (["skipped: a", "skipped: b"], "skipped: a"),
                (["ok"], "invalid"), (["PASSED"], "invalid"), (["passed", "passed"], "invalid"),
                (["passed", "skipped: a"], "invalid"), (["skipped: "], "invalid"), (["skipped"], "invalid"),
                ("passed", "invalid"), (None, "invalid"), ([None], "invalid")):
            self.assertEqual(run_suite.classify(outcomes), expected, outcomes)
        allowed = "skipped: " + next(iter(run_suite.allowed_skips()))
        for outcomes in ([allowed, "skipped: hidden"], ["skipped: hidden", allowed], [allowed, allowed, "skipped: hidden"]):
            self.assertEqual(run_suite.classify(outcomes), "skipped: hidden")
        self.assertEqual(run_suite.classify([allowed, allowed]), allowed)

    def test_a_second_skip_of_one_test_is_not_hidden(self):
        reason = next(iter(run_suite.allowed_skips() - {"requires a Tk display"}))
        source = ("class T(unittest.TestCase):\n    def test_ok(self): pass\n    def test_a(self):\n"
                  "        for reason in ({!r}, {!r}):\n            with self.subTest(reason): self.skipTest(reason)\n")
        code, found = self.run_real(source.format(reason, "a mandatory check could not run"))
        self.assertEqual((code, found["accepted"], found["unexpected_skips"], found["problems"][0]["test"]),
                         (1, False, 1, "test_small.T.test_a"))
        code, found = self.run_real(source.format(reason, reason))
        self.assertEqual((code, found["accepted"], found["skipped"]), (0, True, 1))

    def test_a_batch_needs_a_normal_exit_and_a_known_record(self):
        good = json.dumps([{"a": ["passed"], "b": ["failed"]}, {"a": 1.0, "b": 2}])
        self.assertEqual(run_suite.read_batch(["a", "b"], 0, good), ({"a": "passed", "b": "failed"}, {"a": 1, "b": 2}))
        self.assertEqual(run_suite.read_batch(["a", "b"], 1, good)[0], {"a": "invalid", "b": "failed"})
        self.assertEqual(run_suite.read_batch(["a", "b"], -11, good)[0], {"a": "invalid", "b": "failed"})
        self.assertEqual(run_suite.read_batch(["a", "b", "c"], 0, good)[0]["c"], "missing")
        self.assertEqual(run_suite.read_batch(["a"], 0, None)[0], {"a": "missing"})
        for raw in ("", "{}", "[]", "[1, 2]", "[{}]", '[{"other": ["passed"]}, {}]', '[{"a": ["passed"]}, {"a": "x"}]'):
            self.assertEqual(run_suite.read_batch(["a"], 0, raw)[0], {"a": "invalid"}, raw)

    def test_the_report_accepts_only_executed_and_explained_tests(self):
        def outcome(**results):
            found = run_suite.report(list(results), results)
            return found["accepted"], found["total"], [item["result"] for item in found["problems"]]

        known = "skipped: " + next(iter(run_suite.allowed_skips()))
        self.assertEqual(outcome(a="passed", b=known), (True, 2, []))
        self.assertEqual(outcome(a=known, b=known), (False, 2, []))
        self.assertEqual(outcome(), (False, 0, []))
        self.assertEqual(outcome(a="passed", b="skipped: no idea"), (False, 2, ["unexpected skip"]))
        self.assertEqual(outcome(a="passed", b="missing", c="invalid", d="failed"),
                         (False, 4, ["missing", "invalid", "failed"]))

    def run_real(self, source):
        """Run the real runner in a copy that holds one small test module."""
        with tempfile.TemporaryDirectory() as temporary:
            tests = Path(temporary) / "tests"
            tests.mkdir()
            (tests / "run_suite.py").write_bytes((ROOT / "tests/run_suite.py").read_bytes())
            (tests / "test_small.py").write_text("import atexit, os, sys, unittest\n" + source, encoding="utf-8")
            result = subprocess.run([sys.executable, str(tests / "run_suite.py"), "--json", str(tests / "out.json")],
                                    capture_output=True, text=True)
            return result.returncode, json.loads((tests / "out.json").read_text())

    def test_a_crash_after_a_complete_record_is_not_a_pass(self):
        code, found = self.run_real("class T(unittest.TestCase):\n"
                                    "    def test_a(self): atexit.register(os._exit, 3)\n")
        self.assertEqual((code, found["passed"], found["invalid"], found["accepted"]), (1, 0, 1, False))

    def test_a_normal_run_and_a_failure(self):
        code, found = self.run_real("class T(unittest.TestCase):\n    def test_a(self): pass\n")
        self.assertEqual((code, found["passed"], found["total"]), (0, 1, 1))
        code, found = self.run_real("class T(unittest.TestCase):\n    def test_a(self): self.fail('x')\n"
                                    "    def test_b(self): os._exit(0)\n")
        self.assertEqual((code, found["accepted"], found["passed"]), (1, False, 0))


class Outcome(unittest.TestCase):
    def assert_result(self, document, state, outcome):
        self.assertEqual((document["execution_state"], document["outcome"]), (state, outcome), document)
        ci_result.validate(document)  # The Producer never writes what the Consumer refuses.
        self.assertNotIn("HOLD", json.dumps(document))

    def test_a_pass_has_the_complete_documented_content(self):
        document = passing()
        self.assert_result(document, "complete", "PASS")
        self.assertEqual(set(document), {
            "schema", "execution_state", "outcome", "head_sha", "checkout_sha", "branch", "event", "run_id",
            "run_attempt", "finished_at", "platforms"})
        self.assertEqual(document["platforms"]["ubuntu"], {
            "job_result": "success", "checkout_sha": HEAD, "failed_phase": None, "failures": [],
            "environment": {"os": "Linux-6", "python": "3.12.1", "git": "git version 2.50", "uv": "uv 0.11"},
            "tests": {"total": 6, "passed": 5, "failed": 0, "skipped": 1}, "package": PACKAGE,
            "evidence": "valid", "evidence_errors": []})
        self.assertEqual((document["schema"], document["head_sha"], document["run_attempt"]), ("ci-result/2", HEAD, 2))
        self.assertEqual(ci_result.artifact_name(document), "ci-result_aaaaaaa_a2")

    def test_every_combination_of_two_platforms(self):
        kinds = {
            "pass": lambda name: job(name),
            "test": lambda name: job(name, "failure", suite="failure", tests=FAILED),
            "infra": lambda name: job(name, "failure", uv="failure"),
            "cancelled": lambda name: job(name, "cancelled", operation="cancelled", suite="cancelled"),
            "missing": lambda name: None,
            "invalid": lambda name: {"result": "success", "outputs": {"steps": "[", "run": "{}"}},
        }
        finished = {"pass", "test", "infra"}
        for first, one in kinds.items():
            for second, two in kinds.items():
                both = {first, second}
                state = "complete" if both <= finished else "incomplete"
                outcome = ("TEST_FAILED" if "test" in both else "INFRA_FAILED" if "infra" in both
                           else "PASS" if both == {"pass"} else None)
                with self.subTest(ubuntu=first, windows=second):
                    self.assert_result(combine(one("ubuntu"), two("windows")), state, outcome)

    def test_a_failed_phase_names_its_cause(self):
        for step, phase, outcome in (("checkout", "setup", "INFRA_FAILED"), ("environment", "setup", "INFRA_FAILED"),
                                     ("lock", "build", "TEST_FAILED"), ("package", "build", "TEST_FAILED"),
                                     ("operation", "test", "TEST_FAILED")):
            with self.subTest(step):
                document = combine(job("ubuntu", "failure", **{step: "failure"}), job("windows"))
                self.assert_result(document, "complete", outcome)
                ubuntu = document["platforms"]["ubuntu"]
                self.assertEqual(ubuntu["failed_phase"], phase)
                self.assertEqual(ubuntu["failures"], [{
                    "code": "STEP_FAILED", "phase": phase, "message": f"The step {step} failed.",
                    "category": "infrastructure" if phase == "setup" else "project"}])
                self.assertIsNone(ubuntu["tests"])  # Unknown, not zero.

    def test_the_failed_tests_are_named(self):
        document = combine(job("ubuntu", "failure", suite="failure", tests=FAILED), job("windows"))
        self.assertEqual(document["platforms"]["ubuntu"]["failures"], [{
            "code": "TEST_FAILED", "phase": "test", "category": "project", "message": "test_x.Case.test_y (failed)"}])
        self.assertEqual(document["platforms"]["ubuntu"]["tests"], {"total": 6, "passed": 4, "failed": 1, "skipped": 1})

    def test_zero_and_only_skipped_tests_fail(self):
        for tests in (suite(0, 0, 0, accepted=False), suite(0, 0, 7, accepted=False)):
            for result, step in (("failure", "failure"),):
                document = combine(job("ubuntu", result, suite=step, tests=tests), job("windows"))
                self.assert_result(document, "complete", "TEST_FAILED")
                ubuntu = document["platforms"]["ubuntu"]
                self.assertEqual((ubuntu["failed_phase"], ubuntu["failures"][0]["code"]), ("test", "NO_TEST_EXECUTED"))
                self.assertEqual(ubuntu["tests"]["skipped"], tests["skipped"])
        # Even a runner that wrongly accepts such a run cannot pass.
        lying = suite(0, 0, 7, accepted=True)
        self.assert_result(combine(job("ubuntu", tests=lying), job("windows")), "complete", "TEST_FAILED")

    def test_missing_results_are_neither_zero_nor_skipped(self):
        tests = suite(4, 0, 1, missing=1, problems=[{"test": "test_x.Case.test_z", "result": "missing"}])
        document = combine(job("ubuntu", "failure", suite="failure", tests=tests), job("windows"))
        self.assert_result(document, "complete", "TEST_FAILED")
        self.assertIsNone(document["platforms"]["ubuntu"]["tests"])
        self.assertEqual(document["platforms"]["ubuntu"]["failures"][0]["code"], "TEST_RESULT_MISSING")

    def test_contradictions_never_pass(self):
        good = suite()
        contradictions = [
            job("ubuntu", raw_suite=""), job("ubuntu", raw_suite="{}"), job("ubuntu", raw_suite="null"),
            job("ubuntu", tests={**good, "total": 99}), job("ubuntu", tests={**good, "passed": -1}),
            job("ubuntu", tests={**good, "passed": True}), job("ubuntu", tests={**good, "schema": "x"}),
            job("ubuntu", tests=suite(4, 1, accepted=True)), job("ubuntu", tests=FAILED),
            job("ubuntu", tests={**good, "unexpected_skips": 1}), job("ubuntu", tests={**good, "unexpected_skips": None}),
            job("ubuntu", tests={**good, "unexpected_skips": "0"}),
            job("ubuntu", tests=suite(problems=[{"test": "test_x.Case.test_y", "result": "unexpected skip"}],
                                      accepted=True)),
            job("ubuntu", tests={key: value for key, value in good.items() if key != "unexpected_skips"}),
            job("ubuntu", environment_values={}), job("ubuntu", environment_values={"os": "Linux", "python": "3"}),
            job("ubuntu", built={"name": "x", "sha256": "c" * 64}), job("ubuntu", built={}),
            job("ubuntu", built={**PACKAGE, "sha256": "short"}),
            job("ubuntu", measured=""), job("ubuntu", stage="skipped"), job("ubuntu", ntfs="success"),
            job("ubuntu", "failure"), job("ubuntu", "neutral"), job("ubuntu", "skipped"), job("ubuntu", suite="odd"),
            job("ubuntu", measured=OTHER)]
        for number, broken in enumerate(contradictions):
            with self.subTest(number):
                self.assert_result(combine(broken, job("windows")), "incomplete", None)
        extra = job("ubuntu")
        steps = json.loads(extra["outputs"]["steps"])
        steps["surprise"] = {"outcome": "success", "conclusion": "success", "outputs": {}}
        extra["outputs"]["steps"] = json.dumps(steps)
        self.assert_result(combine(extra, job("windows")), "incomplete", None)
        steps = json.loads(job("ubuntu")["outputs"]["steps"])
        steps["ntfs"]["outcome"] = steps["suite"]["outcome"] = "failure"
        steps["suite"]["conclusion"] = "success"  # continue-on-error hides a failure.
        extra["outputs"]["steps"] = json.dumps(steps)
        self.assert_result(combine(extra, job("windows")), "incomplete", None)

    def test_a_decisive_failure_survives_other_damage(self):
        for broken in (job("ubuntu", "failure", suite="failure", raw_suite="{"),
                       job("ubuntu", "failure", suite="failure", tests={**FAILED, "total": 1}),
                       job("ubuntu", "failure", suite="failure", tests={**FAILED, "unexpected_skips": 9}),
                       job("ubuntu", "failure", suite="failure", tests={**FAILED, "problems": []}),
                       job("ubuntu", "failure", suite="failure", tests=suite(accepted=False))):
            document = combine(broken, job("windows"))
            self.assert_result(document, "complete", "TEST_FAILED")
            self.assertIsNone(document["platforms"]["ubuntu"]["tests"])
            self.assertEqual(document["platforms"]["ubuntu"]["failures"][0]["code"], "TEST_RESULTS_INVALID")

    def test_a_setup_failure_counts_only_before_project_code(self):
        self.assert_result(combine(job("ubuntu", "failure", uv="failure", suite="success"), job("windows")),
                           "incomplete", None)
        document = combine(job("ubuntu", "failure", uv="failure", suite="failure", tests=FAILED), job("windows"))
        self.assert_result(document, "complete", "TEST_FAILED")
        self.assertEqual(document["platforms"]["ubuntu"]["failed_phase"], "setup")

    def test_evidence_of_another_execution_is_invalid(self):
        for changes in ({"run_id": 70}, {"run_attempt": 1}, {"event": "workflow_dispatch"}, {"sha": OTHER}):
            stale = job("ubuntu", "failure", run={**RUN, **changes}, suite="failure", tests=FAILED)
            with self.subTest(changes):
                self.assert_result(combine(stale, job("windows")), "incomplete", None)
        self.assert_result(combine(job("windows"), job("windows")), "incomplete", None)

    def test_the_platforms_must_build_the_same_package(self):
        document = combine(job("ubuntu"), job("windows", built={**PACKAGE, "sha256": "d" * 64}))
        self.assert_result(document, "incomplete", None)

    def test_unreadable_needs_are_missing_evidence(self):
        for needs in (None, [], "x", {}, {"verify_ubuntu": 1}):
            document = ci_result.aggregate(needs, RUN, finished_at=FINISHED)
            self.assert_result(document, "incomplete", None)
            self.assertIsNone(document["checkout_sha"])

    def test_a_manual_run_is_a_reference_and_a_pull_request_is_not(self):
        self.assert_result(passing(event="workflow_dispatch"), "complete", "PASS")
        run = {**RUN, "event": "pull_request", "branch": "12/merge", "pr_number": 12, "base_sha": OTHER,
               "head_sha": "d" * 40}
        document = combine(job("ubuntu", run=run), job("windows", run=run), run)
        self.assertEqual({key: document[key] for key in (
            "schema", "outcome", "pr_number", "base_sha", "head_sha", "merge_commit_sha")}, {
            "schema": "pr-compatibility/1", "outcome": "PASS", "pr_number": 12, "base_sha": OTHER,
            "head_sha": "d" * 40, "merge_commit_sha": HEAD})
        self.assertEqual(ci_result.artifact_name(document), "pr-compatibility_12_ddddddd_a2")
        for disguise in (document, {**document, "schema": "ci-result/2"}):
            with self.assertRaises(ci_result.EvidenceError):
                ci_result.validate(disguise)

    def test_failure_details_are_bounded_and_carry_no_secret(self):
        secret = "ghp_" + "a1B2" * 9
        problems = [{"test": f"test_x.Case.test_{number}", "result": "failed"} for number in range(30)]
        problems[0] = {"test": f"x {secret}\n::error::y", "result": secret}
        broken = job("ubuntu", "failure", suite="failure", tests=suite(1, 30, problems=problems))
        steps = json.loads(broken["outputs"]["steps"])
        steps["environment"]["outputs"]["os"] = f"Linux token={secret}"
        broken["outputs"]["steps"] = json.dumps(steps)
        document = combine(broken, job("windows"))
        data = ci_result.encode(document)
        self.assertLess(len(data), 50 * 1024)
        self.assertEqual(len(document["platforms"]["ubuntu"]["failures"]), 20)
        for text in (data.decode(), ci_result.summary(document)):
            self.assertNotIn(secret, text)
            self.assertNotIn("::error::", text)
        for bad in (secret, "https://user:pass@host/", "Authorization: Bearer x", "AKIA" + "A" * 16):
            self.assertNotIn(bad, ci_result.redact("before " + bad))
            document["branch"] = bad
            with self.assertRaises(ci_result.EvidenceError):
                ci_result.encode(document)
        document = combine(job("ubuntu", "failure", suite="failure", tests=FAILED), job("windows"))
        for message in (secret, "line\nbreak", "", "x" * 400, None):
            bad = copy.deepcopy(document)
            bad["platforms"]["ubuntu"]["failures"][0]["message"] = message
            with self.assertRaises(ci_result.EvidenceError):
                ci_result.validate(bad)


    def test_a_consumer_accepts_no_pass_without_its_evidence(self):
        ci_result.validate(passing())
        secret = "ghp_" + "a1B2" * 9
        for key, values in (
                ("evidence", ("invalid", "missing", "", None, True)),
                ("evidence_errors", (None, "x", ["something is wrong"], [5])),
                ("environment", (None, {}, [], "Linux", {**ENVIRONMENT, "git": ""}, {**ENVIRONMENT, "extra": "x"},
                                 {**ENVIRONMENT, "git": 5}, {**ENVIRONMENT, "git": "a\nb"}, {**ENVIRONMENT, "git": secret},
                                 {name: value for name, value in ENVIRONMENT.items() if name != "uv"})),
                ("package", (None, {**PACKAGE, "name": "other.zip"}, {**PACKAGE, "more": 1}, {"sha256": "c" * 64})),
                ("job_result", ("failure", "cancelled", None)), ("checkout_sha", (None, OTHER)), ("tests", (None, {}))):
            for value in values:
                document = passing()
                document["platforms"]["windows"][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ci_result.EvidenceError):
                    ci_result.validate(document)
            document = passing()
            del document["platforms"]["windows"][key]
            with self.subTest(missing=key), self.assertRaises(ci_result.EvidenceError):
                ci_result.validate(document)

    def test_every_result_of_the_producer_is_valid(self):
        """The strict Consumer must still read every honest failure."""
        broken = [job("ubuntu", "failure", suite="failure", tests=FAILED), job("ubuntu", "failure", uv="failure"),
                  job("ubuntu", "cancelled"), job("ubuntu", raw_suite=""), job("ubuntu", environment_values={}), None,
                  job("ubuntu", "failure", package="failure"), job("ubuntu", "failure", suite="failure", raw_suite="{")]
        for number, item in enumerate(broken):
            with self.subTest(number):
                ci_result.validate(json.loads(ci_result.encode(combine(item, job("windows")))))
        document = combine(broken[0], job("windows"))
        document["platforms"]["windows"]["evidence"] = "missing"
        with self.assertRaisesRegex(ci_result.EvidenceError, "no complete evidence"):
            ci_result.validate(document)


class Finalization(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "ci-result.json"

    def gate(self, document, upload="success"):
        self.path.write_bytes(ci_result.encode(document))
        before = self.path.read_bytes()
        with contextlib.redirect_stdout(io.StringIO()):
            code = ci_result.main(["gate", str(self.path), "--upload", upload])
        self.assertEqual(self.path.read_bytes(), before)
        return code

    def test_only_a_complete_stored_pass_is_green(self):
        self.assertEqual(self.gate(passing()), 0)
        for upload in ("failure", "skipped", "cancelled", ""):
            self.assertEqual(self.gate(passing(), upload), 1, upload)
        self.assertEqual(self.gate(combine(job("ubuntu", "failure", suite="failure", tests=FAILED), job("windows"))), 1)
        self.assertEqual(self.gate(combine(job("ubuntu", "failure", uv="failure"), job("windows"))), 1)
        self.assertEqual(self.gate(combine(None, job("windows"))), 1)
        self.assertEqual(self.gate({**passing(), "execution_state": "incomplete"}), 1)
        run = {**RUN, "event": "pull_request", "branch": "12/merge", "pr_number": 12, "base_sha": OTHER,
               "head_sha": "d" * 40}
        compatible = combine(job("ubuntu", run=run), job("windows", run=run), run)
        self.assertEqual(self.gate(compatible), 0)
        self.assertEqual(self.gate(combine(job("ubuntu", "failure", run=run, suite="failure", tests=FAILED),
                                           job("windows", run=run), run)), 1)
        # A complete PASS is not enough: every required field must be there and agree.
        for good, extra in ((passing(), ("branch",)), (compatible, ("pr_number", "base_sha", "merge_commit_sha"))):
            for key in ("schema", "head_sha", "checkout_sha", "event", "run_id", "run_attempt", "finished_at",
                        "platforms", *extra):
                for bad in ({name: value for name, value in good.items() if name != key}, {**good, key: None}):
                    with self.subTest(schema=good["schema"], key=key):
                        self.assertEqual(self.gate(bad), 1)
            for key in ("tests", "package", "environment", "evidence", "checkout_sha"):
                bad = copy.deepcopy(good)
                bad["platforms"]["windows"][key] = None
                with self.subTest(schema=good["schema"], platform=key):
                    self.assertEqual(self.gate(bad), 1)
        self.assertEqual(self.gate({**compatible, "merge_commit_sha": OTHER}), 1)
        self.path.unlink()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ci_result.main(["gate", str(self.path), "--upload", "success"]), 1)

    def test_the_command_writes_the_result_even_for_a_failure(self):
        needs = {"verify_ubuntu": job("ubuntu", "failure", suite="failure", tests=FAILED), "verify_windows": job("windows")}
        environment = {
            "NEEDS_JSON": json.dumps(needs), "GITHUB_SHA": HEAD, "GITHUB_REF_NAME": "main", "GITHUB_EVENT_NAME": "push",
            "GITHUB_RUN_ID": "71", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_STEP_SUMMARY": str(self.root / "summary"),
            "GITHUB_OUTPUT": str(self.root / "output")}
        with patch.dict(os.environ, environment), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ci_result.main(["aggregate", "--output", str(self.path)]), 0)
        document = ci_result.validate(json.loads(self.path.read_bytes()))
        self.assertEqual(document["outcome"], "TEST_FAILED")
        self.assertIsNotNone(ci_result.timestamp(document["finished_at"]).tzinfo)
        self.assertEqual((self.root / "output").read_text(), "name=ci-result_aaaaaaa_a2\n")
        self.assertIn("test_x.Case.test_y", (self.root / "summary").read_text())
        environment["GITHUB_EVENT_NAME"] = "schedule"
        with patch.dict(os.environ, environment), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ci_result.main(["aggregate", "--output", str(self.path)]), 1)


def pack(document, name="ci-result.json", **extra):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(name, document if isinstance(document, bytes) else json.dumps(document))
        for path, data in extra.items():
            archive.writestr(path, data)
    return stream.getvalue()


class GitHub:
    """The few REST answers that the Consumer reads, with every request recorded."""

    def __init__(self):
        self.runs, self.archives, self.requests = [], {}, []

    def run(self, number, finished, outcome="PASS", *, event="push", attempt=1, status="completed", artifact=True,
            head=HEAD, branch="main", document=None, raw=None, name=None, **changes):
        moment = f"2026-01-02T{finished}:00"
        run = {"id": number, "event": event, "head_sha": head, "head_branch": branch, "status": status,
               "conclusion": "success" if outcome == "PASS" else "failure", "run_attempt": attempt,
               "run_started_at": "2026-01-02T00:00:00Z", "updated_at": moment + "Z",
               "repository": {"full_name": "o/r"}, "head_repository": {"full_name": "o/r"}, **changes}
        self.runs.append(run)
        if not artifact:
            return
        identity = {**RUN, "pr_number": 1, "base_sha": OTHER, "head_sha": head, "sha": head, "run_id": number, "run_attempt": attempt, "event": event, "branch": branch}
        jobs = {"PASS": ({}, {}), "TEST_FAILED": ({"suite": "failure", "tests": FAILED}, {}),
                "INFRA_FAILED": ({"uv": "failure"}, {}), None: ({"checkout": "cancelled"}, {})}[outcome]
        ubuntu = job("ubuntu", "success" if outcome == "PASS" else "cancelled" if outcome is None else "failure",
                     run=identity, measured=head, **jobs[0])
        made = ci_result.aggregate({"verify_ubuntu": ubuntu, "verify_windows": job(
            "windows", run=identity, measured=head)}, identity, finished_at=moment + "+00:00")
        made.update(document or {})
        raw = raw or pack(made)
        self.archives[number] = {"id": number * 10, "name": name or f"ci-result_{head[:7]}_a{attempt}", "expired": False,
                                 "digest": "sha256:" + hashlib.sha256(raw).hexdigest(), "raw": raw,
                                 "workflow_run": {"id": number}}

    def __call__(self, path, *, raw=False):
        self.requests.append(path)
        if path.startswith("repos/o/r/actions/workflows/verify.yml/runs?"):
            return {"workflow_runs": self.runs}
        if match := re.fullmatch(r"repos/o/r/actions/runs/(\d+)/artifacts\?.*", path):
            found = self.archives.get(int(match[1]))
            return {"artifacts": [{key: found[key] for key in found if key != "raw"}] if found else []}
        if match := re.fullmatch(r"repos/o/r/actions/artifacts/(\d+)/zip", path):
            return self.archives[int(match[1]) // 10]["raw"]
        raise AssertionError(path)

    def select(self):
        found = ci_result.select("o/r", HEAD, "main", api=self)
        return found.decision, found.run_id


class Selection(unittest.TestCase):
    def setUp(self):
        self.github = GitHub()

    def test_the_newest_execution_decides(self):
        for older, newer, decision in (
                (("push", "PASS"), ("workflow_dispatch", "TEST_FAILED"), "HOLD"),
                (("push", "TEST_FAILED"), ("workflow_dispatch", "PASS"), "ACCEPT"),
                (("workflow_dispatch", "PASS"), ("push", "INFRA_FAILED"), "HOLD"),
                (("push", "PASS"), ("push", None), "HOLD"), (("push", "PASS"), ("push", "PASS"), "ACCEPT")):
            with self.subTest(older=older, newer=newer):
                github = GitHub()
                github.run(2, "09:00", newer[1], event=newer[0])  # The order of the list has no meaning.
                github.run(1, "08:00", older[1], event=older[0])
                self.assertEqual(github.select(), (decision, 2))
        self.assertTrue(ci_result.select("o/r", HEAD, "main", api=github).decision == "ACCEPT")

    def test_the_finish_time_decides_and_not_the_run_number(self):
        self.github.run(1, "10:00", "TEST_FAILED")
        self.github.run(9, "09:00", "PASS")
        self.assertEqual(self.github.select(), ("HOLD", 1))

    def test_an_earlier_other_outcome_is_not_hidden(self):
        self.github.run(1, "08:00", "TEST_FAILED")
        self.github.run(2, "09:00", "PASS")
        self.assertTrue(ci_result.select("o/r", HEAD, "main", api=self.github).conflicting)

    def test_no_older_pass_replaces_a_newest_run_without_evidence(self):
        good = passing(run_id=2, run_attempt=1)
        cases = {
            "missing": {"artifact": False}, "corrupt": {"raw": b"not a zip"}, "empty": {"raw": pack({})},
            "no json": {"raw": pack(b"{")}, "other file": {"raw": pack(good, "other.json")},
            "two files": {"raw": pack(good, extra=b"x")}, "wrong name": {"name": "ci-result_aaaaaaa_a9"},
            "wrong run": {"document": {"run_id": 3}}, "wrong attempt": {"document": {"run_attempt": 9}},
            "wrong head": {"document": {"head_sha": OTHER}}, "wrong branch": {"document": {"branch": "dev"}},
            "no finish time": {"document": {"finished_at": None}},
            "no zone": {"document": {"finished_at": "2026-01-02T09:00:00"}},
            "other day": {"document": {"finished_at": "2027-01-02T09:00:00+00:00"}},
            "old schema": {"document": {"schema": "ci-result/1"}},
            "pull request schema": {"document": {"schema": "pr-compatibility/1"}},
            "contradiction": {"document": {"execution_state": "incomplete"}},
            "relabelled": {"outcome": "TEST_FAILED", "document": {"outcome": "PASS"}, "conclusion": "success"},
        }
        for name, options in cases.items():
            with self.subTest(name):
                github = GitHub()
                github.run(1, "08:00")
                github.run(2, "09:00", **options)
                self.assertEqual(github.select(), ("HOLD", 2))

    def test_a_download_must_match_the_recorded_digest(self):
        self.github.run(1, "08:00")
        self.github.archives[1]["digest"] = "sha256:" + "0" * 64
        self.assertEqual(self.github.select(), ("HOLD", 1))
        self.github.archives[1].update(digest=None, expired=True)
        self.assertEqual(self.github.select(), ("HOLD", 1))

    def test_an_unfinished_reference_run_holds(self):
        self.github.run(1, "08:00")
        self.github.run(2, "07:00", status="in_progress", artifact=False)
        self.assertEqual(self.github.select(), ("HOLD", 2))

    def test_other_runs_are_no_reference(self):
        self.github.run(1, "08:00", event="pull_request")
        self.github.run(2, "08:00", head=OTHER)
        self.github.run(3, "08:00", branch="dev")
        self.github.run(4, "08:00", head_repository={"full_name": "fork/r"})
        self.github.run(5, "08:00", head_repository=None)
        self.assertEqual(self.github.select(), ("HOLD", None))
        self.github.run(6, "07:00")
        self.assertEqual(self.github.select(), ("ACCEPT", 6))

    def test_a_tie_with_different_results_holds(self):
        self.github.run(1, "08:00")
        self.github.run(2, "08:00", "TEST_FAILED")
        self.assertEqual(self.github.select()[0], "HOLD")

    def test_only_the_last_attempt_counts(self):
        self.github.run(1, "08:00", attempt=2)
        self.assertEqual(self.github.select(), ("ACCEPT", 1))
        self.github.runs[0]["run_attempt"] = 3  # Its artifact still belongs to attempt 2.
        self.assertEqual(self.github.select(), ("HOLD", 1))

    def test_an_unexpected_answer_holds(self):
        def broken(path, *, raw=False):
            raise ci_result.EvidenceError("GitHub did not answer")
        for api in (broken, lambda path, raw=False: {}, lambda path, raw=False: None):
            self.assertEqual(ci_result.select("o/r", HEAD, "main", api=api).decision, "HOLD")

    def test_the_package_must_be_the_tested_one(self):
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / PACKAGE["name"]
            package.write_bytes(b"the package")
            digest = hashlib.sha256(b"the package").hexdigest()
            result = passing()
            for item in result["platforms"].values():
                item["package"] = {**PACKAGE, "sha256": digest}
            self.assertEqual(ci_result.compare({"decision": "ACCEPT", "result": result}, package), digest)
            for decision in ({"decision": "HOLD", "result": result}, {"decision": "ACCEPT", "result": passing()}):
                with self.assertRaises(ci_result.EvidenceError):
                    ci_result.compare(decision, package)


class Workflows(unittest.TestCase):
    """The workflow files and ci_result.py are one contract."""

    def setUp(self):
        self.verify, self.platform, self.release = (
            (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
            for name in ("verify.yml", "verify-platform.yml", "release.yml"))

    def test_the_steps_are_exactly_the_classified_steps(self):
        steps = re.findall(r"\n      - name: .*\n        id: (\w+)\n", self.platform)
        self.assertEqual(steps, list(ci_result.STEPS))
        self.assertEqual(self.platform.count("\n      - "), len(steps))
        self.assertNotIn("continue-on-error", self.platform + self.verify + self.release)
        bodies = dict(zip(steps, re.split(r"\n      - name: ", self.platform)[1:], strict=True))
        for step, (phase, only) in ci_result.STEPS.items():
            condition = re.search(r"\n        if: (.*)", bodies[step] + "\n        if: \n")[1]
            self.assertEqual("runner.os == 'Windows'" in condition, only == "windows", step)
            if phase == "setup":
                self.assertNotRegex(bodies[step], r"--locked|tests/|scripts/|\.py\b", step)
            if "!cancelled()" in bodies[step]:
                self.assertRegex(bodies[step], r"steps\.(environment|operation)\.outcome == 'success'", step)

    def test_one_orchestrator_calls_one_reusable_workflow_twice(self):
        self.assertEqual(sorted(path.name for path in (ROOT / ".github/workflows").iterdir()),
                         ["release.yml", "verify-platform.yml", "verify.yml"])
        self.assertEqual(self.verify.count("uses: ./.github/workflows/verify-platform.yml"), 2)
        self.assertNotIn("matrix", self.verify + self.platform + self.release)
        self.assertEqual(re.findall(r"^  (\w+):$", self.verify.split("\njobs:\n")[1], re.MULTILINE),
                         ["verify_ubuntu", "verify_windows", "aggregate_ci_result"])
        self.assertEqual(re.findall(r"^  (\w+):$", self.platform.split("\non:\n")[1].split("\njobs:")[0], re.MULTILINE),
                         ["workflow_call"])
        triggers = self.verify.split("\non:\n")[0] + self.verify.split("\njobs:\n")[0]
        for trigger in ("- main\n", "- 'stage/**'\n", "- feat/v0.4.5-hybrid-candidate-lifecycle\n",
                        "  pull_request:\n", "  workflow_dispatch:\n"):
            self.assertIn(trigger, triggers)

    def test_the_result_is_stored_before_the_final_gate(self):
        last = self.verify.split("aggregate_ci_result:")[1]
        self.assertIn("if: ${{ always() }}\n    runs-on: ubuntu-latest\n    timeout-minutes: 5\n", last)
        self.assertNotRegex(last, r"actions/checkout|setup-")
        steps = last.split("\n      - name: ")[1:]
        self.assertEqual(len(steps), 4)
        self.assertIn("contents/ci_result.py?ref=$GITHUB_SHA", steps[0])
        self.assertIn("ci_result.py aggregate", steps[1])
        self.assertIn("actions/upload-artifact@", steps[2])
        self.assertIn("if-no-files-found: error", steps[2])
        self.assertIn("ci_result.py gate", steps[3])
        self.assertIn("if: ${{ always() }}", steps[3])
        self.assertIn("steps.upload.outcome", steps[3])

    def test_tested_code_never_runs_beside_a_token(self):
        """A pull request controls every file that Verify runs, also ci_result.py."""
        steps = [step for workflow in (self.verify, self.platform) for step in workflow.split("\n      - name: ")[1:]]
        with_token = [step for step in steps if re.search(r"GH_TOKEN|github\.token|secrets\.", step)]
        self.assertEqual(len(with_token), 1)
        self.assertNotRegex(with_token[0], r"\bpython|\buv\b|\./")
        for workflow in (self.verify, self.platform):
            self.assertNotRegex(workflow.split("steps:")[0], r"GH_TOKEN|github\.token|secrets\.")

    def test_every_action_is_pinned_and_verification_cannot_write(self):
        text = self.verify + self.platform + self.release
        for used in re.findall(r"uses: (\S+)", text):
            self.assertRegex(used, r"\A(\./\.github/workflows/verify-platform\.yml|[\w-]+/[\w-]+@[0-9a-f]{40})\Z")
        for workflow in (self.verify, self.platform):
            self.assertEqual(re.findall(r"permissions:\n((?:  .*\n)+)", workflow), ["  contents: read\n"])

    def test_a_release_removes_the_checkout_includes_exactly_as_verify_does(self):
        """On Windows, checkout leaves includeIf entries behind, and the controlled Git refuses them."""
        name = "Remove checkout-only temporary credential includes before isolated Git\n"
        steps = [re.split(r"\n      - (?:name: )?", workflow)[1:] for workflow in (self.platform, self.release)]
        platform, release = ([step for step in found if step.startswith(name)] for found in steps)
        self.assertEqual(len(platform), 1)
        self.assertEqual(release, platform)
        position = steps[1].index(release[0])
        self.assertTrue(steps[1][position - 1].startswith("uses: actions/checkout@"))
        self.assertEqual(sum("actions/checkout@" in step for step in steps[1]), 1)
        self.assertNotRegex("".join(steps[1][:position]), r"\bpython|\buv\b")

    def test_a_release_uses_the_consumer_before_it_publishes(self):
        order = [self.release.index(text) for text in (
            "ci_result.py select", "release_package.py build", "ci_result.py compare", "qualify_delivery.py",
            "--method POST", "gh release create")]
        self.assertEqual(order, sorted(order))
        self.assertNotRegex(self.release, r"gh run (list|view)|verify \(")


if __name__ == "__main__":
    unittest.main()
