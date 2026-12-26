# CI evidence

`verify.yml` is the only Verify workflow that starts by itself. It calls `verify-platform.yml` once for Ubuntu and once for Windows. Its last job, `aggregate_ci_result`, combines both into one result. `ci_result.py` holds the whole contract: the last job uses it to write the result, and the Release workflow uses it to read one.

| Event | Meaning |
| --- | --- |
| Push to `main` or `stage/**` (and the listed feature branches), manual start | Reference: `ci-result/2` for the exact commit |
| Pull request | Supplemental: `pr-compatibility/1` for GitHub's merge commit |

## From a run to a decision

Each step is separate evidence. A later one never follows from an earlier one.

1. **Qualification.** Each platform job runs its steps. The step ids in `verify-platform.yml` and `STEPS` in `ci_result.py` are the same list.
2. **Result.** The last job runs even if a platform failed. It checks the evidence, classifies it and writes `ci-result.json` and the summary page.
3. **Upload.** The file is stored as the only artifact of the run: `ci-result_<7 digits of the commit>_a<attempt>`.
4. **Gate.** The last step checks the whole contract again and makes the run red unless the result is valid, complete, passed and stored. It never changes the result.
5. **Readback and decision.** A Consumer downloads the artifact and decides. HOLD is a decision of a Consumer, not an outcome.

The last job needs one file, so it reads `ci_result.py` of the tested commit through the GitHub API instead of a checkout. Only that step has a token, and it runs no project code. A pull request can change `ci_result.py` too, so the steps that run it have none.

## ci-result/2

| Field | Content |
| --- | --- |
| `schema` | `ci-result/2` |
| `execution_state` | `complete` or `incomplete` |
| `outcome` | `PASS`, `TEST_FAILED`, `INFRA_FAILED` or `null` |
| `head_sha`, `checkout_sha` | The commit of the run, and the commit that both jobs measured |
| `branch`, `event`, `run_id`, `run_attempt`, `finished_at` | The execution. The time has a zone. |
| `platforms.ubuntu`, `platforms.windows` | See below |

| Platform field | Content |
| --- | --- |
| `job_result`, `checkout_sha` | What GitHub reported, and the measured commit |
| `failed_phase` | `setup`, `build`, `test` or `null` |
| `failures` | `[{"code", "phase", "category", "message"}]`; `category` is `infrastructure` or `project` |
| `environment` | `os`, `python`, `git`, `uv` |
| `tests` | `total`, `passed`, `failed`, `skipped` |
| `package` | `name` and `sha256` of the built operational ZIP |
| `evidence`, `evidence_errors` | `valid`, `missing` or `invalid`, and why |

An unknown value is `null`, never 0. The file is smaller than 50 KB. It has names of steps and tests, but no log output.

`pr-compatibility/1` has the same execution and platform fields, and `pr_number`, `base_sha`, `head_sha` and `merge_commit_sha`. Its artifact is `pr-compatibility_<number>_<7 digits>_a<attempt>`.

### Classification

| Ubuntu and Windows | State | Outcome |
| --- | --- | --- |
| Both passed | `complete` | `PASS` |
| Both finished, at least one build or test failure | `complete` | `TEST_FAILED` |
| Both finished, only setup failures | `complete` | `INFRA_FAILED` |
| A build or test failure, the other cancelled or missing | `incomplete` | `TEST_FAILED` |
| A setup failure, the other cancelled or missing | `incomplete` | `INFRA_FAILED` |
| One passed, the other cancelled or missing | `incomplete` | `null` |
| Contradictory evidence without its own failed step | `incomplete` | `null` |

- `INFRA_FAILED` needs a failed setup step before any project code ran. A cancelled job or missing evidence is not an infrastructure failure.
- `PASS` needs at least one executed test, no failed test, no unexpected skip, consistent counts, a known environment and the same package bytes on both platforms. A Consumer checks this again and does not trust the outcome alone. A finished test phase without an executed test is `TEST_FAILED`.
- Evidence of another run, attempt, event or commit is invalid. So **Re-run all jobs** gives a new complete result, but **Re-run failed jobs** gives an incomplete one.

## Choosing a reference

```sh
python ci_result.py select --repository OWNER/NAME --commit SHA --branch main --output selected.json
python ci_result.py compare selected.json LLM-Bridge-v0.5.0-Windows.zip
```

`select` looks at every push and manual run of that commit on that branch and takes the one with the newest `finished_at`. For a run without a usable result, it uses the time of GitHub instead. It accepts only if the artifact of exactly this run and attempt is valid, complete and `PASS`. An older pass never replaces a newer result that failed, is incomplete or is missing. An unfinished run also means HOLD. `conflicting` says that runs of this commit had different outcomes.

`compare` checks that a package has exactly the bytes that CI tested. The Release workflow uses both commands. In Bridge, `github.observe` and `github.download` in the [general exchange](EXCHANGE.md) use the same reader.

GitHub deletes artifacts after its retention time. Then the decision is HOLD until a new run has finished.

## What CI establishes on Windows

The Windows job runs on a hosted GitHub runner with NTFS. It covers the packaged interface, launcher, GitHub Desktop, Stage lifecycle, native file checks and the complete suite. It does not cover the Owner's own computer, Explorer, antivirus software or a signed-in GitHub Desktop.
