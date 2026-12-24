"""Run the complete test suite in parallel and refuse any unexpected skip.

    python tests/run_suite.py [--jobs N]

Each test class runs in its own process. The run fails unless every discovered
test reported exactly one result. A skip is accepted only when its reason
belongs to the other operating system, or to the optional Tk display.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parent), str(TESTS)]

# Exact reasons. A mandatory check that cannot run here has another reason and fails.
WINDOWS_ONLY = {
    "requires Windows share-mode locking",
    "Windows native-handle release qualification only.",
    "Windows handle-relative enumeration only.",
    "Windows NTFS alternate stream qualification only.",
    "Windows NTFS qualification only.",
    "Windows NTFS junction qualification only.",
    "Windows NTFS junction race qualification only.",
    "Job Objects exist only on Windows; the Windows CI job runs these.",
}
POSIX_ONLY = {
    "requires POSIX executable mode",
    "tmpfs is a Linux-only capability check.",
    "Linux mkdirat/openat race only.",
    "Linux parent write policy only.",
    "Linux UPG directory policy only.",
    "Linux UPG ACL qualification only.",
    "Linux mount traversal qualification only.",
    "Linux overlayfs identity semantics only.",
    "Linux FD leak qualification only.",
    "Linux renameat2 source-name race only.",
    "Unprivileged symlinks and FIFOs.",
    "The Linux recovery token; Job Objects cover Windows.",
    "Linux child-subreaper backend only.",
    "NTFS has no POSIX execute bit.",
    "Creating links on Windows needs a privilege; NTFS suite covers it.",
    "POSIX modes and unprivileged symlinks.",
}
# The account layout decides this one; two neighbouring tests cover the refusals.
ACCOUNT = {"The hosted account/group or parent ACL does not qualify for single-user UPG."}


def allowed_skips() -> set[str]:
    allowed = POSIX_ONLY if os.name == "nt" else WINDOWS_ONLY | ACCOUNT
    return allowed if os.environ.get("BRIDGE_TEST_TK") == "1" else allowed | {"requires a Tk display"}


def discover() -> list[str]:
    found = []

    def walk(item):
        if isinstance(item, unittest.TestSuite):
            for child in item:
                walk(child)
        else:
            found.append(item.id())
    walk(unittest.defaultTestLoader.discover(str(TESTS), top_level_dir=str(TESTS)))
    return found


class Recorder(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcomes: dict[str, list[str]] = defaultdict(list)
        self.durations: dict[str, float] = {}

    def startTest(self, test):
        self.began = time.monotonic()
        super().startTest(test)

    def stopTest(self, test):
        self.durations[test.id()] = time.monotonic() - self.began
        super().stopTest(test)

    def addSuccess(self, test):
        super().addSuccess(test)
        self.outcomes[test.id()].append("passed")

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        # A skip inside a subtest belongs to the whole test.
        self.outcomes[getattr(test, "test_case", test).id()].append("skipped: " + reason)

    def addFailure(self, test, error):
        super().addFailure(test, error)
        self.outcomes[test.id()].append("failed")

    def addError(self, test, error):
        super().addError(test, error)
        self.outcomes[test.id()].append("failed")

    def addSubTest(self, test, subtest, error):
        super().addSubTest(test, subtest, error)
        if error is not None:
            self.outcomes[test.id()].append("failed")

    def addExpectedFailure(self, test, error):
        super().addExpectedFailure(test, error)
        self.outcomes[test.id()].append("failed")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.outcomes[test.id()].append("failed")


def child(output: str, names: list[str]) -> int:
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(verbosity=2, resultclass=Recorder).run(suite)
    Path(output).write_text(json.dumps([result.outcomes, result.durations]), encoding="utf-8")
    return 0


def classify(outcomes: list[str]) -> str:
    """One result for one test: a failure wins, then a skip."""
    for outcome in outcomes:
        if outcome == "failed":
            return outcome
    skips = [outcome for outcome in outcomes if outcome.startswith("skipped: ")]
    return skips[0] if skips else outcomes[0] if outcomes else "missing"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    jobs = parser.parse_args().jobs
    names = discover()
    if len(names) != len(set(names)):
        raise SystemExit("The suite discovers a test more than once.")
    groups: dict[str, list[str]] = defaultdict(list)
    for name in names:
        groups[name.rsplit(".", 1)[0]].append(name)
    # Split large classes, so that one of them does not decide the duration.
    batches = [group[start:start + 8] for group in groups.values() for start in range(0, len(group), 8)]
    outcomes: dict[str, list[str]] = {}
    durations: dict[str, float] = {}
    began = time.monotonic()
    with tempfile.TemporaryDirectory() as temporary, ThreadPoolExecutor(jobs) as pool:
        def run(item):
            number, batch = item
            output = Path(temporary) / f"{number}.json"
            process = subprocess.run(
                [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--child", str(output), *batch],
                cwd=TESTS.parent, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT)
            result = json.loads(output.read_text(encoding="utf-8")) if output.is_file() else [{}, {}]
            return result, process.stdout.decode("utf-8", "replace")
        for (recorded, seconds), text in pool.map(run, enumerate(batches)):
            print(text, flush=True)
            outcomes.update(recorded)
            durations.update(seconds)
    results = {name: classify(outcomes.get(name, [])) for name in names}
    counts = Counter(result.split(":")[0] for result in results.values())
    skips = Counter(result.removeprefix("skipped: ") for result in results.values()
                    if result.startswith("skipped: "))
    refused = [name for name, result in results.items()
               if result.startswith("skipped: ") and result.removeprefix("skipped: ") not in allowed_skips()]
    print("=" * 70)
    print("Slowest:", ", ".join(f"{name.split('.', 1)[-1]} {seconds:.0f}s" for name, seconds in
                                sorted(durations.items(), key=lambda item: -item[1])[:5]))
    for reason, count in sorted(skips.items()):
        print(f"SKIPPED {count}: {reason}")
    for name, result in results.items():
        if result in {"failed", "missing"}:
            print(f"FAIL: {name} ({result})")
    for name in refused:
        print(f"FAIL: {name} (unexpected skip: {results[name].removeprefix('skipped: ')})")
    print(f"SUITE total={len(names)} passed={counts['passed']} failed={counts['failed']} "
          f"missing={counts['missing']} skipped={counts['skipped']} unexpected_skips={len(refused)} "
          f"seconds={time.monotonic() - began:.0f}")
    return 1 if counts["failed"] or counts["missing"] or refused or not names else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        sys.exit(child(sys.argv[2], sys.argv[3:]))
    sys.exit(main())
