# Verification Report — LLM-Bridge Native Main Support v0.4.0-CANDIDATE

## 1. Identity

| Field | Value |
|---|---|
| Repository | `rezahh107/LLM-Bridge` |
| Required baseline | `78cf41866b11bb9d18804b8e66c988fcbd6241a5` |
| Remote root tree | `1972065bfbc2d7508744a21e8f5d470d626d6056` |
| Remote recursive tree entries | 30 (not truncated) |
| Source version | 0.4.4 |
| Target version | 0.4.5 |
| Mission Protocol | 3 (unchanged) |
| Package version | 0.4.0-CANDIDATE |

The exact remote commit and root tree were inspected via read-only GitHub access. A local disposable checkout could not be materialized: `git ls-remote https://github.com/rezahh107/LLM-Bridge.git` failed with `Could not resolve host: github.com`. No other commit was substituted.

## 2. Environment

| Item | Actual environment |
|---|---|
| OS | Linux 6.18.64 x86_64, glibc 2.41 |
| Python | 3.13.5 |
| Git | 2.47.3 |
| Python 3.12 | Not available |
| Windows | Not available |
| GitHub Desktop | Not available |
| Local exact-baseline checkout | Not available |

The target project's `pyproject.toml` requires Python `>=3.12,<3.13`. Therefore the results below are package-level tests under Python 3.13.5, not supported-runtime qualification.

## 3. Test commands and actual outcomes

| Command | Result | Evidence |
|---|---|---|
| `python -m unittest tests.test_candidate_worktree -v` | PASS | 15 tests passed |
| `python -m unittest tests.test_installer_safety -v` | PASS | 1 test passed; marker-writing positive control proved plain Git status invokes configured fsmonitor and protected `run_git()` does not |
| `python -m unittest tests.test_installer_transaction -v` | PASS | 8 tests passed; replacement failure, rollback continuation, hard termination, recovery interruption, successful installation and terminal cleanup |
| `python -m unittest tests.test_installer_integrity -v` | PASS | 24 tests run: 23 passed, 1 Windows-only test skipped |
| `python -m py_compile apply_patch.py candidate_worktree.py tests/*.py` | PASS | No syntax errors |
| `python -m unittest tests.test_candidate_integration -v` | BLOCKED | ImportError: `No module named 'bridge'`; source-transform package intentionally excludes baseline `bridge.py` |
| `python -m unittest tests.test_linked_worktree_support -v` | BLOCKED | ImportError: `No module named 'bridge'`; requires patched target application |
| `python -m unittest discover -s tests -v` | PARTIAL | 50 discovered test entries: 47 passed, 1 skipped, 2 module import errors for the missing baseline `bridge.py` |

The standalone module runs comprise 48 actual test cases: 47 passed, 1 skipped. Full discovery adds the two integration-module import errors described above. There were no failures among the 47 tests that executed.

### Integrity scenarios covered

- Missing manifest after partial installation: repeated recovery fails closed and preserves backups/artifacts.
- Corrupt manifest while backups remain: fails closed without deleting backups.
- Existing destination deleted by the user: not recreated automatically; explicit `--keep-current` can preserve the missing state.
- Independently created file with identical output bytes: not deleted because file identity differs; explicit keep-current is recorded and revalidated.
- In-place independent edit: preserved as conflict; not overwritten.
- Final destination changed during commit verification: commit does not complete; backups remain and owned files are rolled back where safe.
- Terminal marker without manifest: destination attestations are checked; changed destination causes fail-closed behavior and preserves residual backups.
- Symlink parent: rejected before transaction directory or outside content is modified.
- Reparse-point attribute detection: passed on Linux; actual Windows directory-junction test skipped.
- HEAD is read only after lock acquisition; an unexpected locked HEAD prevents recovery and any destination mutation.
- Public recovery is serialized against an active installer; a second process cannot acquire the lock.
- Hard process termination during PREPARING, destination replacement, recovery and terminal cleanup; fresh-process recovery/finalization succeeds in tested scenarios.
- Interrupted recovery-temp write: the partial temporary is recognized by reserved path and file identity, rewritten from backup and recovery completes.
- `COMMITTING` interruption: a fresh process re-verifies all destinations and finalizes commit only when the complete expected state remains intact.
- Normal successful transaction: expected contents installed; backups, journal and temporary artifacts removed.

## 4. Findings status

| Finding | Package-level result | Evidence / limitation |
|---|---|---|
| FND-01 | Preserved and retested | 15 Candidate tests including write/fsync/replace failure and retry |
| FND-02 | Preserved and retested | 1 marker-writing fsmonitor regression with positive control |
| FND-04 | Corrected at package level; not integration-qualified | Durable transaction, restartable rollback and cleanup tests passed; local exact baseline unavailable |
| FND-05 | Corrected at package level | Missing/corrupt manifest and terminal marker/attestation tests passed |
| FND-06 | Corrected at package level | File identity + digest ownership, keep-current snapshot and user conflict tests passed |
| FND-07 | Corrected at package level | `COMMITTING` plus independent final destination verification tests passed |
| FND-08 | Implemented, Windows not qualified | POSIX symlink and reparse-attribute tests passed; real Windows junction test skipped |
| FND-09 | Corrected at package level | HEAD validation under lock/order and concurrent installer/recovery tests passed |

## 5. Changed-file inventory

The source-transform manifest targets 11 existing files and 4 new files in the destination repository.

### Existing target files patched (11)

1. `bridge.py`
2. `app.py`
3. `pyproject.toml`
4. `uv.lock`
5. `scripts/release_package.py`
6. `tests/qualify_delivery.py`
7. `tests/test_release.py`
8. `tests/test_bridge.py`
9. `tests/qualify_desktop_git.py`
10. `README.md`
11. `SPECIALIST.md`

### New target files added (4)

1. `candidate_worktree.py`
2. `tests/test_candidate_worktree.py`
3. `tests/test_candidate_integration.py`
4. `tests/test_linked_worktree_support.py`

### Installer package-only files

`apply_patch.py`, `tests/test_installer_safety.py`, `tests/test_installer_transaction.py` and `tests/test_installer_integrity.py` are not copied into the target repository. The installer itself remains an external source-transform package.

The 11 + 4 paths above are verified against the current installer's `source_files` and `new_files` declarations by source inspection. They are not a locally observed Git diff because the installer could not be applied to a disposable exact-baseline checkout in this environment.

## 6. Exact-baseline integration status

- Remote commit identity: VERIFIED READ-ONLY.
- Remote recursive tree: VERIFIED READ-ONLY; 30 entries, not truncated.
- Local checkout at the exact commit: BLOCKED by DNS/network failure.
- Installer application: NOT RUN.
- Complete generated Git diff: NOT INSPECTED.
- Generated `bridge.py` and `app.py` syntax: NOT RUN against transformed baseline.
- Candidate Bridge integration and linked-worktree tests: BLOCKED by absent local `bridge.py`.
- Existing Bridge project regression suite: NOT RUN against patched application.

No statement in this report implies that the source-transform transformations have been applied to or tested against the actual exact-baseline working tree.

## 7. Windows and Owner workflow

Windows/ GitHub Desktop qualification was NOT RUN. No Windows junction creation, Windows lock/replacement test, Windows process-kill recovery, Tkinter UI, bundled-Git Worktree discovery, Candidate folder opening, or local Owner commit was performed. Linux results do not establish Windows compatibility.

## 8. Remaining risks and limitations

1. Exact-baseline installer application and generated diff are still required.
2. Python 3.12 project test suite must be run.
3. Windows junction/reparse-point, lock, replacement and process-interruption tests must run on an actual supported Windows environment.
4. GitHub Desktop visibility/selection and end-to-end Snapshot → Protocol 3 Mission → Candidate → Owner local commit remain unverified.
5. The installer lock does not coordinate with GitHub Desktop or arbitrary external Git/editor processes; repeated checks are best-effort fail-closed protections, not a global repository lock.
6. Windows directory-fsync/power-loss durability is not claimed.
7. If the manifest is missing/corrupt without a valid terminal marker and attestations, automatic recovery intentionally stops and retains artifacts; human engineering review is required.

## 9. Conclusion

The package-level tests provide evidence that the transaction/recovery model now covers the FND-05 through FND-09 scenarios tested here, while preserving the FND-01 and FND-02 tests. This does not establish exact-baseline integration or operational acceptance. The package is ready for independent re-audit of its source and package tests, with exact-baseline, Python 3.12 and Windows qualification still outstanding. It is not an accepted v0.4.5 implementation and no release/publishing action was performed.