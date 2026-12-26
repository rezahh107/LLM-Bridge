# v0.4.5 Qualification Matrix

Only this file asserts a gate. Each result names the commit and the run that produced it.

## 1. What was qualified

- Repository: `rezahh107/LLM-Bridge`, [PR #11](https://github.com/rezahh107/LLM-Bridge/pull/11)
- Base: `3fd555637174b29c74d5f3a7a3f1755427907254`
- **Qualified implementation commit:** `9d48586ec67851890020a3e835248e52f221e3b4`
- **Run:** [51841744790](https://github.com/rezahh107/LLM-Bridge/actions/runs/51841744790), workflow `Verify`. A pull request run tests GitHub's merge of this commit into the base. The base is an ancestor, so the tested files are exactly the files of the commit (both have the tree `846125703317347de2bad8ce81c4b0c47b1fdd8c`).
- **Later commits:** the commit that records this result changes only this file.
- **Earlier green runs:** [51827255948](https://github.com/rezahh107/LLM-Bridge/actions/runs/51827255948) for `c51b28f`, before recovery was bound to the recorded repository. [51807864321](https://github.com/rezahh107/LLM-Bridge/actions/runs/51807864321) for `eed4868`, before the single read of a mission and the recovery fixes of the Mission Candidate. [51605600765](https://github.com/rezahh107/LLM-Bridge/actions/runs/51605600765) for `b5c2a84`, before the repository lock, path containment, receipt and Windows changes.
- **Release commit:** it needs its own green run. A commit cannot contain its own result: see the checks of PR #11 for its last commit. The Release workflow refuses a `main` commit without a successful run on both platforms.

| Environment | Ubuntu | Windows |
| --- | --- | --- |
| System | Linux 7.0.0-1021-aws, x86_64 | Windows Server 2025, 10.0.26100, x64 |
| Python | 3.12.16 | 3.12.16 for the qualifiers; the first environment step reports 3.12.10 |
| Git | 2.56.1 | 2.56.1.windows.2; the Desktop checks use the Git of GitHub Desktop 4.0.1 |
| Test volume | ext4 | NTFS |
| User | not root | hosted runner account |

## 2. Gates

| Gate | Ubuntu | Windows | Status |
| --- | --- | --- | --- |
| 1. Implementation complete | PASS | PASS | SATISFIED for the qualified commit |
| 2. Qualification complete | PASS | PASS | SATISFIED for the qualified commit, within the limits of section 5 |
| 3. Release ready | See PR #11 | See PR #11 | Needs the green run of the exact release commit |

Release ready does not mean released. Merge, tag and publication stay with the Owner.

## 3. Requirements of Gate 2

| Requirement | Evidence in the run | Status |
| --- | --- | --- |
| Python 3.12 | Environment step of both jobs | PASS |
| Linux regression | `run_suite.py`: 442 tests, 413 passed, 0 failed, 29 skipped | PASS |
| Windows runtime | `run_suite.py`: 442 tests, 412 passed, 0 failed, 30 skipped | PASS |
| Actual NTFS | `qualify_windows_ntfs.py`: 102 tests ran on NTFS with real junctions and Job Objects. It fails on a skipped mandatory test. | PASS |
| Job Object and process tree | The same step and `test_windows_process`; on Linux `test_linux_process` | PASS |
| Real GitHub Desktop | `qualify_github_desktop.py package`: the window of the published Desktop 4.0.1 receives the folder from Bridge, shows the right repository, branch and changes, and makes the commit | PASS |
| Desktop Git without another Git | `qualify_desktop_git.py`: a normal round and both Candidates | PASS |
| Local commit | `qualify_candidate_lifecycles.py`, `qualify_operation.py` and the Desktop check read the commit with independent Git commands | PASS |
| Exact baseline, end to end | `qualify_candidate_lifecycles.py --reference`: one mission on `78cf41866b11bb9d18804b8e66c988fcbd6241a5` as Mission and as Patch Candidate, 26 files each | PASS |
| Interruptions | The same script ends the process at six points of each lifecycle | PASS |
| Operational package | `qualify_delivery.py` (21 files against the commit) and two rounds with the extracted Handoff | PASS |
| Recovery keeps to the recorded repository | `test_repository_identity`, 18 tests on both platforms, on Windows also in the NTFS step. A second process keeps replacing the repository. Ubuntu: 196 replacements. Windows: 315 and 201 replacements, and every attempt on a held directory was refused. The replacement was never changed. The defect in the earlier code was reproduced on Linux only. | PASS, with the limits of the [race boundary record](../audits/linux-filesystem-race-boundaries.md) |
| FND-10 to FND-14 | [Individual dispositions](../audits/fnd-10-to-fnd-14.md) | All five MITIGATED, with limits |

## 4. Skipped tests

`tests/run_suite.py` accepts only an exact list of reasons per platform and fails on any other skip. No test was missing, and no skip was unexpected.

- **Ubuntu, 29 skipped:** 27 tests need Windows (Job Objects, NTFS, share modes) and run in the Windows job. 2 need a Tk display and run there too.
- **Windows, 30 skipped:** all need Linux or POSIX (child subreaper, `renameat2`, mounts, ACLs, modes, symlinks) and run in the Ubuntu job. Real NTFS junctions replace the symlink tests of Candidate state.

## 5. Limits of this evidence

- The Desktop check uses a new disposable profile without a GitHub account and without network name resolution. It covers version 4.0.1 only. The Owner's own installation, sign-in and publishing are **NOT RUN**. `qualify_github_desktop.py owner` is available for them.
- XFS and Btrfs are accepted but **NOT RUN**. ReFS and network drives are refused, including mapped ones. The refusal of a mapped drive is tested with a scripted drive type only; a real one is **NOT RUN**.
- Power loss is **NOT RUN**. The tests end processes, not the machine.
- Hosted runners are Windows Server and x64. Windows on ARM and client editions are **NOT RUN**.
- The tests that follow leftover Git processes of a Sync by their marker exist only on Linux. On Windows, the process death tests cover Sync with a Job Object.
- Sync keeps its earlier trust boundary and Git route. It is regression-tested only.

## 6. Adverse results on the way

| Run and commit | Result | Cause and correction |
| --- | --- | --- |
| [51589242479](https://github.com/rezahh107/LLM-Bridge/actions/runs/51589242479), `72e9fc2` | Ubuntu failed 1 test, Windows failed 2 tests and 2 qualifiers | Recovery took a starting process for an unknown one (fixed in `f14f66e`). A lease could exceed its bound by a rounding error (fixed in `ebfaf2c`). The breakaway test did not test the contract JO-R08, which allows the child to stay inside the Job; it now proves that. Two checks compared or skipped the wrong thing on Windows. |
| [51593079612](https://github.com/rezahh107/LLM-Bridge/actions/runs/51593079612), `114f32f` | Failed on both | The new test found that an unreadable helper of a virtual environment was ignored instead of unknown (fixed in `06acdef`). The Desktop Git script reused an output folder, which Bridge refused correctly (fixed in `e3a4d21`). |
| [51594657291](https://github.com/rezahh107/LLM-Bridge/actions/runs/51594657291), `06acdef` | Only the Desktop Git script failed | As above. |

Runs 51594391829 and 51596310254 were cancelled because a newer commit replaced them.

## 7. Repeat the checks

```bash
uv run --locked python tests/run_suite.py
uv run --locked python tests/qualify_candidate_lifecycles.py <zip> <commit> --reference <repository>
uv run --locked python tests/qualify_windows_ntfs.py
```

The exact commands of both jobs are in `.github/workflows/verify.yml`.
