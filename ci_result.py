"""The public CI evidence contract: ci-result/2, its Producer in CI and its Consumer.

    python ci_result.py aggregate --output ci-result.json      (last CI job)
    python ci_result.py gate ci-result.json --upload success   (last CI step)
    python ci_result.py select --repository O/R --commit SHA --branch main
    python ci_result.py compare selected.json LLM-Bridge.zip

One execution of the Verify workflow gives one artifact. This module needs only
the standard library, so the last CI job can run it without a checkout or setup.
HOLD is a decision of a Consumer. It is never an outcome in a result.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

REFERENCE, SUPPLEMENTAL = "ci-result/2", "pr-compatibility/1"
FILE_NAME = "ci-result.json"
ENVIRONMENT = ("os", "python", "git", "uv")
MAX_RESULT = 50 * 1024
MAX_ARTIFACT = 1024 * 1024
PLATFORMS = ("ubuntu", "windows")
REFERENCE_EVENTS = ("push", "workflow_dispatch")
JOB_RESULTS = ("success", "failure", "cancelled", "skipped")
OUTCOMES = ("PASS", "TEST_FAILED", "INFRA_FAILED")
WORKFLOW = "verify.yml"

# Every step of verify-platform.yml, in order: (phase, only on this platform).
# No step in the setup phase runs code of this project.
STEPS = {
    "checkout": ("setup", None), "identity": ("setup", None), "credentials": ("setup", None),
    "uv": ("setup", None), "python": ("setup", None), "desktop": ("setup", "windows"),
    "environment": ("setup", None),
    "lock": ("build", None), "package": ("build", None),
    "operation": ("test", None), "stage": ("test", None), "desktop_git": ("test", "windows"),
    "github_desktop": ("test", "windows"), "lifecycles": ("test", None), "ntfs": ("test", "windows"),
    "suite": ("test", None),
}
SHA1, SHA256 = re.compile(r"[0-9a-f]{40}"), re.compile(r"[0-9a-f]{64}")
PACKAGE_NAME = re.compile(r"LLM-Bridge-v[0-9.]+-Windows\.zip")
SAFE_TEXT = re.compile(r"[\w .,:;()/+@#=\[\]'\"!?-]{1,300}")
SECRETS = re.compile(
    r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_\w{16,}|AKIA[0-9A-Z]{16}|-----BEGIN|xox[abeprs]-[\w-]{8,}"
    r"|eyJ[\w-]{8,}\.[\w-]{8,}\.|://[^/\s:@]+:[^/\s@]+@"
    r"|(?:password|passwd|secret|token|api[_-]?key|authorization)\s*[=:]\s*\S+", re.IGNORECASE)
MAX_FAILURES = 20


class EvidenceError(ValueError):
    """Evidence is missing, malformed or belongs to something else."""


def redact(text: object, limit: int = 300) -> str:
    """One harmless line. A result never repeats a credential or raw log output."""
    line = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text)).strip()
    return SECRETS.sub("[REDACTED]", line)[:limit]


def _count(value: object) -> bool:
    return type(value) is int and value >= 0


# ------------------------------------------------------------------ Producer: one platform


def platform_evidence(name: str, need: object, run: dict[str, object]) -> dict[str, object]:
    """Turn the result of one platform job into the public record and one private verdict.

    ``verdict`` is PASS, TEST_FAILED, INFRA_FAILED or None. ``complete`` says
    whether the platform finished with evidence that has no contradiction.
    """
    record = {"job_result": None, "checkout_sha": None, "failed_phase": None, "failures": [],
              "environment": None, "tests": None, "package": None, "evidence": "missing", "evidence_errors": []}
    result = need.get("result") if isinstance(need, dict) else None
    if result not in JOB_RESULTS:
        return _invalid(record, "The job has no known result.")
    record["job_result"] = result
    outputs = need.get("outputs")
    if not isinstance(outputs, dict) or not outputs.get("steps"):
        record["evidence_errors"].append("The job left no evidence.")
        return {"record": record, "verdict": None, "complete": False}
    try:
        steps = json.loads(outputs["steps"])
        found = json.loads(outputs["run"])
        outcomes = {step: entry["outcome"] for step, entry in steps.items()}
        concluded = {step: entry["conclusion"] for step, entry in steps.items()}
        details = {step: entry.get("outputs") or {} for step, entry in steps.items()}
        if not all(isinstance(value, dict) for value in details.values()) or not isinstance(found, dict):
            raise TypeError
    except (KeyError, TypeError, ValueError, AttributeError):
        return _invalid(record, "The evidence of the job is malformed.")
    wanted = {step for step, (_, only) in STEPS.items() if only in (None, name)}
    # GitHub also lists the steps of the other platform; they must have been skipped.
    if any(outcomes.pop(step, "skipped") != "skipped" or concluded.pop(step, "skipped") != "skipped"
           for step in STEPS.keys() - wanted):
        return _invalid(record, "A step of the other platform ran.")
    if not outcomes.keys() <= wanted or not set(outcomes.values()) <= set(JOB_RESULTS) or outcomes != concluded:
        return _invalid(record, "The evidence has an unknown step or outcome.")
    # Without this check, "Re-run failed jobs" would mix two attempts in one result.
    if {key: str(value) for key, value in found.items()} != {
            "platform": name, **{key: str(run[key]) for key in ("run_id", "run_attempt", "event", "sha")}}:
        return _invalid(record, "The evidence belongs to another run, attempt, event, commit or platform.")
    measured = details.get("identity", {}).get("checkout_sha") or None
    if measured is not None and measured != run["sha"]:
        return _invalid(record, "The job tested another commit.")
    record["checkout_sha"] = measured
    record["environment"] = _environment(details.get("environment", {}))
    failed = [step for step in STEPS if outcomes.get(step) == "failure"]
    ran_project = [step for step in STEPS if STEPS[step][0] != "setup"
                   and outcomes.get(step) in ("success", "failure", "cancelled")]
    errors = record["evidence_errors"]
    record["package"] = _package(details.get("package", {}), outcomes.get("package") == "success", errors)
    suite = _suite(details.get("suite", {}).get("result"), outcomes.get("suite"), errors)
    record["tests"], failures = suite
    for step in failed:
        phase = STEPS[step][0]
        if step != "suite" or not failures:
            failures.append(_failure("STEP_FAILED", phase, f"The step {step} failed."))
    failures.sort(key=lambda item: ("setup", "build", "test").index(item["phase"]))
    record["failures"] = failures[:MAX_FAILURES]
    project = [item for item in failures if item["phase"] != "setup"]
    if failures:
        record["failed_phase"] = failures[0]["phase"]
    if failed and STEPS[failed[0]][0] == "setup":
        if not ran_project:  # The project had no chance to fail.
            record["evidence"] = "valid"
            return {"record": record, "verdict": "INFRA_FAILED", "complete": result == "failure" and not errors}
        if not project:
            return _invalid(record, "Project steps ran although the setup failed.")
    elif result == "success":
        if absent := sorted(step for step in wanted if outcomes.get(step) != "success"):
            errors.append("The job reports success without: " + ", ".join(absent) + ".")
        if measured is None:
            errors.append("The tested commit is unknown.")
        if (record["environment"] or {}).keys() != set(ENVIRONMENT):
            errors.append("The environment of the job is unknown.")
        if record["tests"] is None or record["package"] is None:
            errors.append("The job reports success without its results.")
    elif result == "failure" and not project:
        errors.append("The job failed, but no step did.")
    if project:
        record["evidence"] = "valid"
        # A decisive failure stays decisive, even if other details are unusable.
        return {"record": record, "verdict": "TEST_FAILED", "complete": result in ("success", "failure")}
    if errors:
        record["evidence"] = "invalid"
        return {"record": record, "verdict": None, "complete": False}
    if result == "success":
        record["evidence"] = "valid"
        return {"record": record, "verdict": "PASS", "complete": True}
    record["evidence"] = "valid"
    errors.append(f"The job was {result} before it finished.")
    return {"record": record, "verdict": None, "complete": False}


def _invalid(record, message):
    record["evidence"] = "invalid"
    record["evidence_errors"].append(message)
    return {"record": record, "verdict": None, "complete": False}


def _failure(code: str, phase: str, message: str) -> dict[str, str]:
    """Messages have fixed words and names from the repository, never captured output."""
    message = redact(message)
    if not SAFE_TEXT.fullmatch(message):
        message = "The details cannot be shown safely. See the log of the run."
    return {"code": code, "phase": phase, "category": "infrastructure" if phase == "setup" else "project",
            "message": message}


def _environment(values: dict[str, object]) -> dict[str, str] | None:
    known = {key: redact(values[key], 120) for key in ENVIRONMENT if values.get(key)}
    return known or None


def _package(values, built: bool, errors: list[str]) -> dict[str, str] | None:
    if not built:
        return None
    name, sha256 = values.get("name"), values.get("sha256")
    if (not isinstance(name, str) or not PACKAGE_NAME.fullmatch(name)
            or not isinstance(sha256, str) or not SHA256.fullmatch(sha256)):
        errors.append("The identity of the built package is invalid.")
        return None
    return {"name": name, "sha256": sha256}


def _suite(raw: object, outcome: str | None, errors: list[str]):
    """Return the public counts, or None if unknown, and every failure that the suite proves."""
    if outcome not in ("success", "failure"):
        return None, []
    failures = []
    try:
        suite = json.loads(raw)
        counts = {key: suite[key] for key in ("total", "passed", "failed", "skipped", "missing", "invalid")}
        problems = [(item["test"], item["result"]) for item in suite["problems"]]
        unexpected = suite["unexpected_skips"]
        if suite["schema"] != "suite-result/1" or not all(map(_count, (*counts.values(), unexpected))):
            raise ValueError
        # Every count and every named problem must tell the same story.
        faults = counts["failed"] + counts["missing"] + counts["invalid"] + unexpected
        executed = counts["passed"] + counts["failed"]
        if (counts["total"] != sum(counts[key] for key in counts if key != "total")
                or type(suite["accepted"]) is not bool or suite["accepted"] != (outcome == "success")
                or (suite["accepted"] and faults) or (not suite["accepted"] and not faults and executed)
                or unexpected > counts["skipped"] or len(problems) > faults or bool(problems) != bool(faults)):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        errors.append("The test results are missing, malformed or contradictory.")
        if outcome == "failure":
            failures.append(_failure("TEST_RESULTS_INVALID", "test", "The test step failed without usable results."))
        return None, failures
    codes = {"failed": "TEST_FAILED", "missing": "TEST_RESULT_MISSING", "invalid": "TEST_RESULT_INVALID",
             "unexpected skip": "UNEXPECTED_SKIP"}
    for test, result in problems:
        result = result if result in codes else "failed"
        name = test if isinstance(test, str) and re.fullmatch(r"[\w.]{1,200}", test) else "A test"
        failures.append(_failure(codes[result], "test", f"{name} ({result})"))
    if executed == 0:
        failures.append(_failure("NO_TEST_EXECUTED", "test", "The test phase finished without executing any test."))
    if counts["missing"] or counts["invalid"]:
        return None, failures  # The four public numbers cannot express an unknown result.
    return {key: counts[key] for key in ("total", "passed", "failed", "skipped")}, failures


# ------------------------------------------------------------------ Producer: one execution


def aggregate(needs: object, run: dict[str, object], *, finished_at: str) -> dict[str, object]:
    """Combine both platforms. TEST_FAILED wins over INFRA_FAILED; unknown is never PASS."""
    needs = needs if isinstance(needs, dict) else {}
    found = {name: platform_evidence(name, needs.get("verify_" + name), run) for name in PLATFORMS}
    verdicts = [found[name]["verdict"] for name in PLATFORMS]
    complete = all(found[name]["complete"] for name in PLATFORMS)
    packages = {json.dumps(found[name]["record"]["package"]) for name in PLATFORMS}
    if verdicts == ["PASS", "PASS"] and len(packages) != 1:
        for name in PLATFORMS:
            found[name]["record"]["evidence"] = "invalid"
            found[name]["record"]["evidence_errors"].append("The platforms built different packages.")
        complete, verdicts = False, [None, None]
    outcome = next((wanted for wanted in ("TEST_FAILED", "INFRA_FAILED") if wanted in verdicts), None)
    if outcome is None and complete and verdicts == ["PASS", "PASS"]:
        outcome = "PASS"
    checkouts = {found[name]["record"]["checkout_sha"] for name in PLATFORMS} - {None}
    common = {
        "execution_state": "complete" if complete else "incomplete", "outcome": outcome,
        "checkout_sha": checkouts.pop() if len(checkouts) == 1 else None,
        "event": run["event"], "run_id": run["run_id"], "run_attempt": run["run_attempt"],
        "finished_at": finished_at, "platforms": {name: found[name]["record"] for name in PLATFORMS}}
    if run["event"] == "pull_request":
        return {"schema": SUPPLEMENTAL, "pr_number": run["pr_number"], "base_sha": run["base_sha"],
                "head_sha": run["head_sha"], "merge_commit_sha": run["sha"], **common}
    return {"schema": REFERENCE, "head_sha": run["sha"], "branch": run["branch"], **common}


def artifact_name(document: dict[str, object]) -> str:
    """The result of a pull request has another name, so no Consumer can mistake it for a reference."""
    suffix = f"{document['head_sha'][:7]}_a{document['run_attempt']}"
    if document["schema"] == SUPPLEMENTAL:
        return f"pr-compatibility_{document['pr_number']}_{suffix}"
    return f"ci-result_{suffix}"


def encode(document: dict[str, object]) -> bytes:
    data = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(data) >= MAX_RESULT:
        raise EvidenceError("The result is too large.")
    if SECRETS.search(data.decode("utf-8")):
        raise EvidenceError("The result looks like it contains a credential.")
    return data


def summary(document: dict[str, object]) -> str:
    lines = [f"### {document['schema']}: {document['outcome'] or 'no outcome'} ({document['execution_state']})", "",
             f"Head `{document['head_sha']}`, run {document['run_id']}, attempt {document['run_attempt']}", "",
             "| Platform | Job | Total | Passed | Failed | Skipped | Failed phase |", "|---|---|---|---|---|---|---|"]
    for name, item in document["platforms"].items():
        tests = item["tests"] or {}
        counts = " | ".join(str(tests.get(key, "unknown")) for key in ("total", "passed", "failed", "skipped"))
        lines.append(f"| {name} | {item['job_result'] or 'unknown'} | {counts} | {item['failed_phase'] or '-'} |")
    for name, item in document["platforms"].items():
        lines += [f"- {name}: `{entry['code']}` {entry['message']}" for entry in item["failures"]]
        lines += [f"- {name}: {text}" for text in item["evidence_errors"]]
    return "\n".join(lines) + "\n"


def run_identity(environment) -> dict[str, object]:
    """Read who this execution is from GitHub's own variables."""
    run = {"sha": environment["GITHUB_SHA"], "branch": environment["GITHUB_REF_NAME"],
           "event": environment["GITHUB_EVENT_NAME"], "run_id": int(environment["GITHUB_RUN_ID"]),
           "run_attempt": int(environment["GITHUB_RUN_ATTEMPT"])}
    if run["event"] == "pull_request":
        run.update(pr_number=int(environment["PR_NUMBER"]), base_sha=environment["PR_BASE_SHA"],
                   head_sha=environment["PR_HEAD_SHA"])
    elif run["event"] not in REFERENCE_EVENTS:
        raise EvidenceError(f"The event {run['event']!r} has no result contract.")
    if not all(SHA1.fullmatch(run[key]) for key in ("sha", "base_sha", "head_sha") if key in run):
        raise EvidenceError("The execution has no exact commit.")
    return run


def gate(path: Path, upload: str) -> list[str]:
    """Why the CI run must be red. This reads the recorded outcome and never changes it."""
    try:
        document = json.loads(path.read_bytes())
        state, outcome = document["execution_state"], document["outcome"]
        supplemental = document["schema"] == SUPPLEMENTAL
    except (OSError, ValueError, KeyError, TypeError):
        return ["No CI result was written."]
    problems = []
    try:
        (validate_compatibility if supplemental else validate)(document)
    except EvidenceError as error:
        problems.append(f"The result is invalid. {error}")
    if state != "complete":
        problems.append(f"The execution is {state}.")
    if outcome != "PASS":
        problems.append(f"The outcome is {outcome}.")
    if upload != "success":
        problems.append(f"The upload of the result ended as {upload or 'unknown'}.")
    return problems


# ------------------------------------------------------------------ Consumer: one artifact


def timestamp(value: object) -> datetime:
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise EvidenceError("A finish time is missing or malformed.") from None
    if moment.tzinfo is None:
        raise EvidenceError("A finish time has no time zone.")
    return moment


def validate(document: object) -> dict[str, object]:
    """Check one reference result completely, including that its parts agree with its outcome."""
    try:
        if document["schema"] != REFERENCE:
            raise EvidenceError(f"The result is {document['schema']!r}, not the reference contract {REFERENCE}.")
        if document["event"] not in REFERENCE_EVENTS or not isinstance(document["branch"], str):
            raise EvidenceError("The result does not belong to a reference event.")
    except (KeyError, TypeError, AttributeError) as error:
        raise EvidenceError("The result is incomplete or malformed.") from error
    return _validate_execution(document, "head_sha")


def validate_compatibility(document: object) -> dict[str, object]:
    """Check the result of a pull request as completely. No Consumer accepts it as a reference."""
    try:
        if (document["schema"] != SUPPLEMENTAL or document["event"] != "pull_request"
                or not _count(document["pr_number"])
                or not all(SHA1.fullmatch(document[key]) for key in ("base_sha", "head_sha"))):
            raise EvidenceError("The identity of the pull request is malformed.")
    except (KeyError, TypeError, AttributeError) as error:
        raise EvidenceError("The result is incomplete or malformed.") from error
    return _validate_execution(document, "merge_commit_sha")


def _validate_execution(document: dict[str, object], tested: str) -> dict[str, object]:
    """Check what both contracts share. ``tested`` names the field with the commit that the jobs ran."""
    try:
        if not SHA1.fullmatch(document[tested]) or not (_count(document["run_id"]) and _count(document["run_attempt"])):
            raise EvidenceError("The identity of the result is malformed.")
        timestamp(document["finished_at"])
        state, outcome = document["execution_state"], document["outcome"]
        if state not in ("complete", "incomplete") or outcome not in (*OUTCOMES, None):
            raise EvidenceError("The result has an unknown state or outcome.")
        if state == "complete" and outcome is None or state == "incomplete" and outcome == "PASS":
            raise EvidenceError("The state and the outcome contradict each other.")
        if document["platforms"].keys() != set(PLATFORMS):
            raise EvidenceError("The result does not have exactly both platforms.")
        for name, item in document["platforms"].items():
            _validate_platform(name, item, state, outcome, document[tested])
        phases = {entry["phase"] for item in document["platforms"].values() for entry in item["failures"]}
        if (outcome == "TEST_FAILED" and not phases & {"build", "test"}
                or outcome == "INFRA_FAILED" and phases != {"setup"} or outcome == "PASS" and phases):
            raise EvidenceError("The recorded failures do not explain the outcome.")
        if outcome == "PASS":
            packages = [document["platforms"][name]["package"] for name in PLATFORMS]
            if packages[0] != packages[1] or document["checkout_sha"] != document[tested]:
                raise EvidenceError("The passing platforms differ in package or commit.")
    except (KeyError, TypeError, AttributeError) as error:
        raise EvidenceError("The result is incomplete or malformed.") from error
    return document


def _plain(value: object, limit: int) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()
            and not SECRETS.search(value))


def _validate_platform(name, item, state, outcome, head) -> None:
    if item["job_result"] not in (*JOB_RESULTS, None) or item["checkout_sha"] not in (head, None):
        raise EvidenceError(f"The {name} job has an unknown result or tested another commit.")
    for entry in item["failures"]:
        if (not all(isinstance(entry[key], str) for key in ("code", "phase", "category", "message"))
                or entry["phase"] not in ("setup", "build", "test")
                or not SAFE_TEXT.fullmatch(entry["message"]) or SECRETS.search(entry["message"])):
            raise EvidenceError(f"A failure of {name} is malformed.")
    if item["failed_phase"] != (item["failures"][0]["phase"] if item["failures"] else None):
        raise EvidenceError(f"The failed phase of {name} is contradictory.")
    tests, package = item["tests"], item["package"]
    if tests is not None and (not all(_count(tests[key]) for key in ("total", "passed", "failed", "skipped"))
                              or tests["total"] != tests["passed"] + tests["failed"] + tests["skipped"]):
        raise EvidenceError(f"The test counts of {name} are inconsistent.")
    if package is not None and (package.keys() != {"name", "sha256"} or not PACKAGE_NAME.fullmatch(package["name"])
                                or not SHA256.fullmatch(package["sha256"])):
        raise EvidenceError(f"The package of {name} has no exact identity.")
    environment, errors = item["environment"], item["evidence_errors"]
    if environment is not None and (not environment.keys() <= set(ENVIRONMENT)
                                    or not all(_plain(value, 120) for value in environment.values())):
        raise EvidenceError(f"The environment of {name} is malformed.")
    if (item["evidence"] not in ("valid", "missing", "invalid") or not isinstance(errors, list)
            or not all(_plain(text, 300) for text in errors)):
        raise EvidenceError(f"The evidence state of {name} is malformed.")
    if state == "complete" and (item["evidence"] != "valid" or item["job_result"] not in ("success", "failure")):
        raise EvidenceError(f"The {name} job has no complete evidence.")
    if outcome == "PASS" and (
            item["job_result"] != "success" or item["checkout_sha"] != head or tests is None or package is None
            or tests["failed"] or not tests["passed"] or item["failures"] or errors
            or environment is None or environment.keys() != set(ENVIRONMENT)):
        raise EvidenceError(f"The {name} details contradict PASS.")


def read_artifact(raw: bytes) -> dict[str, object]:
    """Read the one file of a downloaded artifact ZIP, and nothing else."""
    if len(raw) > MAX_ARTIFACT:
        raise EvidenceError("The artifact is too large.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
            if [item.filename for item in members] != [FILE_NAME] or members[0].file_size >= MAX_RESULT:
                raise EvidenceError(f"The artifact does not have exactly one small {FILE_NAME} at its root.")
            return json.loads(archive.read(members[0]).decode("utf-8"))
    except (zipfile.BadZipFile, ValueError, RuntimeError, NotImplementedError, EOFError, OSError) as error:
        if isinstance(error, EvidenceError):
            raise
        raise EvidenceError("The artifact is not a readable ZIP with a JSON result.") from error


# ------------------------------------------------------------------ Consumer: choose the reference run


@dataclass(frozen=True)
class Decision:
    decision: str  # ACCEPT or HOLD
    reason: str
    run_id: int | None = None
    run_attempt: int | None = None
    result: dict[str, object] | None = None
    conflicting: bool = False  # Another run of the same Head had another outcome.

    def document(self) -> dict[str, object]:
        return dict(self.__dict__)


def gh_api(path: str, *, raw: bool = False):
    """One read with the GitHub CLI. Its error text may hold request details, so it is not repeated."""
    environment = {**os.environ, "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"}
    try:
        done = subprocess.run(["gh", "api", path], capture_output=True, timeout=120, env=environment,
                              stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            raise EvidenceError(f"GitHub did not answer the request for {path.split('?')[0]}.")
        return done.stdout if raw else json.loads(done.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        if isinstance(error, EvidenceError):
            raise
        raise EvidenceError("The GitHub CLI could not be used.") from error


def pages(api, path: str, key: str | None = None) -> list[dict[str, object]]:
    """Read a complete list. ``key`` names it inside the answer, unless the answer is the list."""
    found = []
    for page in range(1, 11):
        answer = api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        entries = answer if key is None else answer[key]
        found += entries
        if len(entries) < 100:
            return found
    raise EvidenceError("GitHub lists more entries than expected.")


def fetch_result(repository: str, run: dict[str, object], *, api=gh_api) -> dict[str, object]:
    """Download and validate the result of exactly this run and attempt."""
    head, attempt = run["head_sha"], run["run_attempt"]
    name = f"ci-result_{head[:7]}_a{attempt}"
    listed = [item for item in pages(api, f"repos/{repository}/actions/runs/{run['id']}/artifacts", "artifacts")
              if item["name"] == name and not item["expired"]]
    if len(listed) != 1:
        raise EvidenceError(f"The run has no single artifact {name}.")
    if (listed[0].get("workflow_run") or {}).get("id", run["id"]) != run["id"]:
        raise EvidenceError("The artifact belongs to another run.")
    raw = api(f"repos/{repository}/actions/artifacts/{listed[0]['id']}/zip", raw=True)
    digest = listed[0].get("digest")
    if digest is not None and digest != "sha256:" + hashlib.sha256(raw).hexdigest():
        raise EvidenceError("The downloaded artifact differs from the digest that GitHub recorded.")
    document = validate(read_artifact(raw))
    found = (document["run_id"], document["run_attempt"], document["head_sha"], document["event"], document["branch"])
    if found != (run["id"], attempt, head, run["event"], run["head_branch"]):
        raise EvidenceError("The result belongs to another run, attempt, commit, event or branch.")
    finished = timestamp(document["finished_at"])
    if not timestamp(run["run_started_at"]) <= finished <= timestamp(run["updated_at"]) + timedelta(minutes=5):
        raise EvidenceError("The finish time does not fit the run.")
    return document


def select(repository: str, commit: str, branch: str, *, api=gh_api) -> Decision:
    """Accept only the newest reference execution of this exact commit. Never look past it."""
    if not SHA1.fullmatch(commit) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repository):
        raise EvidenceError("An exact repository and commit are required.")
    try:
        listed = pages(api, f"repos/{repository}/actions/workflows/{WORKFLOW}/runs?head_sha={commit}", "workflow_runs")
        runs = [run for run in listed
                if run["event"] in REFERENCE_EVENTS and run["head_sha"] == commit and run["head_branch"] == branch
                and run["repository"]["full_name"].lower() == repository.lower()
                and (run["head_repository"] or {}).get("full_name", "").lower() == repository.lower()]
        if not runs:
            return Decision("HOLD", "No reference run exists for this commit on this branch.")
        observed = []
        for run in runs:
            if run["status"] != "completed":
                return Decision("HOLD", "A reference run of this commit has not finished.", run["id"], run["run_attempt"])
            try:
                result, problem = fetch_result(repository, run, api=api), None
                finished = timestamp(result["finished_at"])
            except EvidenceError as error:
                # GitHub's own time still tells whether the run without a result is the newest one.
                result, problem, finished = None, str(error), timestamp(run["updated_at"])
            observed.append((finished, run, result, problem))
    except EvidenceError as error:
        return Decision("HOLD", str(error))
    except (KeyError, TypeError, AttributeError):
        return Decision("HOLD", "GitHub gave an unexpected answer.")
    newest = max(item[0] for item in observed)
    latest = [item for item in observed if item[0] == newest]
    _, run, result, problem = latest[0]
    seen = {item[2]["outcome"] if item[2] else None for item in observed}
    where = {"run_id": run["id"], "run_attempt": run["run_attempt"], "result": result, "conflicting": len(seen) > 1}
    if len(latest) > 1 and len({json.dumps(item[2] and item[2]["outcome"]) for item in latest}) > 1:
        return Decision("HOLD", "Two runs finished at the same time with different results.", **where)
    if problem is not None:
        return Decision("HOLD", "The newest run has no usable result. " + problem, **where)
    if result["execution_state"] != "complete" or result["outcome"] != "PASS":
        return Decision("HOLD", f"The newest run is {result['execution_state']} with the outcome "
                        f"{result['outcome']}.", **where)
    if run["conclusion"] != "success":
        return Decision("HOLD", "GitHub does not report the newest run as successful.", **where)
    return Decision("ACCEPT", "The newest reference run of this commit passed on both platforms.", **where)


def compare(decision: dict[str, object], package: Path) -> str:
    """Require that CI tested exactly these package bytes."""
    if decision["decision"] != "ACCEPT":
        raise EvidenceError("The CI evidence was not accepted.")
    with package.open("rb") as stream:
        found = {"name": package.name, "sha256": hashlib.file_digest(stream, "sha256").hexdigest()}
    for name in PLATFORMS:
        if decision["result"]["platforms"][name]["package"] != found:
            raise EvidenceError(f"This package is not the package that CI tested on {name}.")
    return found["sha256"]


def main(arguments=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    producer = commands.add_parser("aggregate")
    producer.add_argument("--output", type=Path, required=True)
    final = commands.add_parser("gate")
    final.add_argument("result", type=Path)
    final.add_argument("--upload", required=True)
    consumer = commands.add_parser("select")
    for name in ("--repository", "--commit", "--branch"):
        consumer.add_argument(name, required=True)
    consumer.add_argument("--output", type=Path)
    package = commands.add_parser("compare")
    package.add_argument("selected", type=Path)
    package.add_argument("package", type=Path)
    options = parser.parse_args(arguments)
    try:
        if options.command == "aggregate":
            try:
                needs = json.loads(os.environ.get("NEEDS_JSON", ""))
            except ValueError:
                needs = None  # Unreadable evidence is missing evidence.
            finished = datetime.now(timezone.utc).isoformat(timespec="seconds")
            document = aggregate(needs, run_identity(os.environ), finished_at=finished)
            options.output.write_bytes(encode(document))
            for variable, text in (("GITHUB_STEP_SUMMARY", summary(document)),
                                   ("GITHUB_OUTPUT", f"name={artifact_name(document)}\n")):
                if os.environ.get(variable):
                    with open(os.environ[variable], "a", encoding="utf-8") as stream:
                        stream.write(text)
            print(summary(document))
            return 0  # Recording a failure is a success of this step. The gate decides about the run.
        if options.command == "gate":
            problems = gate(options.result, options.upload)
            print("\n".join(problems) or "The CI result is complete, passed and stored.")
            return 1 if problems else 0
        if options.command == "select":
            decision = select(options.repository, options.commit, options.branch)
            text = json.dumps(decision.document(), indent=2)
            if options.output is not None:
                options.output.write_text(text, encoding="utf-8")
            print(f"{decision.decision}: {decision.reason} Run {decision.run_id}, attempt {decision.run_attempt}.")
            return 0 if decision.decision == "ACCEPT" else 1
        print("Same package as tested by CI: " + compare(json.loads(options.selected.read_bytes()), options.package))
        return 0
    except (EvidenceError, KeyError, OSError, ValueError) as error:
        print(f"CI evidence failed: {redact(error)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
