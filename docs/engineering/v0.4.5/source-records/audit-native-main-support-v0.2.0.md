# Independent Engineering Audit — LLM-Bridge Native Main Support v0.2.0-CANDIDATE

**Audit scope:** Read-only review of `LLM-Bridge-Native-Main-Support-v0.2.0-CANDIDATE.zip` and its source, tests, manifest, README, implementation notes, and verification report.

**Required baseline:** `78cf41866b11bb9d18804b8e66c988fcbd6241a5` (`rezahh107/LLM-Bridge`, v0.4.4)

**Target:** v0.4.5, Mission Protocol 3 unchanged.

**Audit environment:** Linux x86_64, Python 3.13.5, Git 2.47.3.

**Scope boundary:** No package or repository files were edited. The ZIP was extracted to a separate temporary directory for inspection and tests. No branch, commit, push, merge, PR, or release was created.

---

## 1. Executive verdict

# RETURN TO ENGINEERING FOR CORRECTIONS

The two defects carried from v0.1.0 are corrected in the inspected v0.2.0 source and their focused regression tests pass. The Candidate Worktree implementation remains a reasonable architecture; this audit found no evidence requiring redesign.

However, one additional **Medium** installer defect is confirmed: the multi-file source transformation is not crash-transactional. A process interruption during the sequence of `os.replace()` operations can leave a partially patched checkout and temporary files, with no journal or automatic recovery. A controlled process-termination probe reproduced this state. This should be corrected before treating the installer as safe for routine use.

The exact required baseline was not available in the audit workspace. Consequently, the installer transformations could not be applied to the actual v0.4.4 checkout, the Bridge integration suites could not be run, and no claim can be made about the full application workflow. Python 3.12 and Windows/GitHub Desktop qualification also remain outstanding. The package is **not accepted as the v0.4.5 implementation**.

## 2. Previous findings reassessment

### FND-01 — Candidate sidecar update retry failure

**Status: RESOLVED (implementation and focused tests verified).**

**Evidence inspected**

- `candidate_worktree.py:99-139` uses `tempfile.mkstemp()` to create a unique temporary file in the record's parent directory.
- It loops over a `memoryview` until all bytes have been written (`:116-121`), calls `os.fsync()` (`:122`), closes the descriptor (`:123-124`), and only then calls `os.replace()` (`:125`).
- The `finally` block closes an outstanding descriptor and best-effort removes only the current attempt's temporary file (`:126-139`).
- The previous record is not opened for writing or removed before the replacement operation.
- A stale legacy `candidate.json.tmp` is not reused or removed; unique temporary names mean it does not block subsequent updates.

**Tests executed**

`python -m unittest tests.test_candidate_worktree -v`

Result: **15/15 PASS**. The failure-injection tests at `tests/test_candidate_worktree.py:278-337` exercise write, fsync, and replace errors, assert that the old sidecar remains byte-for-byte unchanged, and then retry the update successfully. The legacy stale-temp test also passes.

**Remaining concerns**

- The write-failure test injects an immediate `os.write()` exception; it does not separately exercise a successful short write followed by a later write failure. The implementation's write loop is present, but that exact path lacks a dedicated regression test.
- The tests do not kill a process between temporary-file creation and replacement. Based on the implementation, such a kill may leave an orphan uniquely named temporary file, but it does not reuse the name on retry and should not block the next update.
- The containing directory is not fsynced after `os.replace()`. The update is atomic at runtime, but full persistence of the rename across sudden host power loss is not established. This is a durability enhancement, not evidence that the previous valid record is overwritten on ordinary write/fsync/replace failures.

**Conclusion:** The prior fixed-name retry defect is resolved. The new failure-injection tests are real tests of the implementation, not merely documentation claims.

### FND-02 — Installer preflight executes configured `core.fsmonitor`

**Status: RESOLVED (implementation and focused regression verified).**

**Evidence inspected**

- `apply_patch.py:22-39` routes installer Git commands through `run_git()` and supplies `-c core.fsmonitor=false` on the Git command line.
- The installer entry point's Git preflight calls at `:779-786` and the recheck at `:837-839` all use `run_git()`.
- Review of the installer found no other runtime Git subprocess path bypassing `run_git()`. The `subprocess.check_output()` text around `:537-548` is source text inserted into a target release test; it is not invoked by the installer itself.
- `tests/test_installer_safety.py:15-48` creates a real temporary Git repository, proves the configured marker-writing fsmonitor command executes under plain `git status`, then proves it remains unexecuted through `run_git()`.

**Test executed**

`python -m unittest tests.test_installer_safety -v`

Result: **1/1 PASS**.

**Remaining concerns**

The regression test directly exercises the wrapper with `status`, not every `main()` preflight call. Static inspection confirms those calls all use the same protected wrapper, so this is adequate evidence for the specific fsmonitor issue. No alternative fsmonitor execution path was identified in the installer.

**Conclusion:** FND-02 is resolved for the installer's Git operations. No compatibility regression was observed in the available Linux/Git 2.47.3 test.

## 3. New findings

### FND-04 — Installer can leave a partially transformed checkout after process interruption

- **Severity:** Medium
- **Status:** Confirmed — reproduced using a controlled installer transaction harness
- **Location:** `apply_patch.py:841-870`

**Technical explanation**

The installer correctly prepares all transformed bytes and writes all temporary files before replacing destinations. It then replaces the destination files sequentially (`:852-854`). Rollback is attempted only inside the Python `except BaseException` block (`:855-867`), and temporary-file cleanup is in `finally` (`:868-870`).

A hard process termination, `os._exit()`, SIGKILL, or host interruption does not execute either block. In addition, if an exception occurs during rollback itself, the rollback loop has no per-file error handling or durable recovery record; the first rollback error aborts restoration of any remaining previously replaced files.

**Reproduction and evidence**

A controlled harness used the actual `main()` installation transaction code with deterministic placeholder source transforms and a stubbed Git preflight (the exact baseline was unavailable). `os.replace()` was instrumented to terminate the process on its second destination replacement. The observed state was:

- `bridge.py` had already been replaced with transformed content.
- `app.py` and later destinations were not yet replaced.
- Fourteen `.bridge-patch-*.tmp` files remained beside target files.
- No rollback or `finally` cleanup ran.
- The working tree would no longer satisfy the installer's clean-tree precondition, so the same installer cannot simply be rerun.

This probe validates the installer's transaction control flow. It does **not** validate the source transformations against the unavailable v0.4.4 baseline.

**Real-world consequence**

A process or host interruption during installation can leave a mixed-version source tree. The repository's clean baseline still permits manual recovery from Git, but recovery is not automatic: the operator must identify the partially replaced files, restore tracked files, remove the untracked temporary files, and rerun from a clean checkout. The package does not create a durable transaction journal or offer a recovery command.

**Recommended correction**

Add a small durable install journal and staged backups for every destination before the first replacement. On startup, detect an incomplete prior transaction and offer/perform deterministic rollback or completion. The recovery path must itself continue across individual file errors and report any paths that could not be restored. Keep the existing exact-HEAD and clean-tree checks; do not broaden the installer scope.

**Regression test needed**

- Inject failure during a later destination replacement and verify all earlier destinations are restored.
- Inject failure during one rollback operation and verify remaining rollback entries are still processed and residual paths are reported.
- Terminate a subprocess after the first destination replacement; run the recovery path in a fresh process and verify all original files and new-file destinations are restored, with no patch temporary files left.

### FND-03 — Candidate folder opener is not macOS-native (carried forward; not a new v0.2.0 regression)

- **Severity:** Low
- **Status:** Conditional — code path confirmed; native macOS runtime not available
- **Locations:** `candidate_worktree.py:35-43`; `apply_patch.py:469-478`

`default_candidate_root()` explicitly defines a macOS Application Support location (`candidate_worktree.py:39-40`). The new `open_candidate_folder()` uses `os.startfile()` on Windows and `xdg-open` on every non-Windows platform (`apply_patch.py:469-476`). If macOS is within the intended support scope and `xdg-open` is not installed, Candidate creation can succeed while the **Open Candidate folder** action fails.

**Correction:** Use `open` on macOS, `xdg-open` on Linux, and `os.startfile` on Windows, or explicitly limit the supported UI platforms. This is not a Windows acceptance blocker. The finding was already recorded in the v0.1.0 audit and remains unresolved; it is included here for completeness, not presented as a newly discovered defect.

### No additional confirmed Candidate Worktree lifecycle defect found in the package-only review

The following controls were inspected and no bypass was demonstrated in the available environment:

- Main/master routing creates a uniquely named `bridge/candidate/<32-hex-id>` branch and uses `git worktree add --no-track -b` at the captured source HEAD (`candidate_worktree.py:142-258`).
- Candidate creation checks a clean source checkout, index/file identity, source branch OID, relevant hooks, configured filter attributes, Candidate path separation, and the registered worktree after creation (`:145-176`, `:207-255`).
- `_hook_path()` obtains the hook path through `git rev-parse --git-path`, which resolves configured `core.hooksPath`; custom absolute and relative hook paths were probed and were detected in this environment.
- Candidate validation rechecks source identity, source index digest, Mission identity, sidecar provenance, Candidate branch, HEAD, common Git directory, and worktree registration (`:318-349`).
- Cleanup requires a clean Candidate, refuses ignored files, uses non-forced `git worktree remove`, and deletes only the Candidate branch after identity checks (`:361-391`).
- The main/master `apply()` path revalidates the original checkout after applying the Mission in the Candidate (`apply_patch.py:198-267`).
- Production Candidate code contains no automatic commit, push, merge, PR, release, or publication operation. Test-only qualification code may perform local test commits; it is not the production Apply path.

This is a source-level assessment, not a substitute for the unexecuted Bridge integration and Windows qualification.

## 4. Test and evidence matrix

| Test / Qualification | Result | Environment | Evidence / Limitation |
|---|---|---|---|
| ZIP checksum and archive integrity | PASS | Linux; `sha256sum`, `unzip -t` | SHA-256 matches the supplied `.sha256` file and `CHECKSUMS.txt`; ZIP integrity test reports no errors. |
| Package inventory and manifest consistency | PASS | Static inspection | ZIP contains 10 files; the manifest lists the same package files and the intended 11 existing + 4 new repository-file change set. |
| Candidate Worktree unit tests | PASS | Linux, Python 3.13.5, Git 2.47.3 | `python -m unittest tests.test_candidate_worktree -v` — 15 tests passed. These tests use temporary real Git repositories with a Bridge stub. |
| Installer fsmonitor regression | PASS | Linux, Python 3.13.5, Git 2.47.3 | `python -m unittest tests.test_installer_safety -v` — 1 test passed; positive control executed the marker, protected wrapper did not. |
| Candidate Bridge integration tests | BLOCKED | Linux, Python 3.13.5; baseline app unavailable | `python -m unittest tests.test_candidate_integration -v` — import blocked by `ModuleNotFoundError: No module named 'bridge'`. This is a package-boundary/environment limitation, not proof of a product defect. |
| Linked Worktree support tests | BLOCKED | Linux, Python 3.13.5; baseline app unavailable | `python -m unittest tests.test_linked_worktree_support -v` — import blocked by `ModuleNotFoundError: No module named 'bridge'`. |
| Syntax compilation | PASS | Linux, Python 3.13.5 | `python -m py_compile apply_patch.py candidate_worktree.py tests/*.py` — PASS. This does not compile the generated patched `bridge.py` or `app.py`. |
| Full package test discovery | PARTIAL | Linux, Python 3.13.5, Git 2.47.3 | `python -m unittest discover -s tests -v` — 16 tests passed; 2 modules failed to import because `bridge.py` is absent. |
| Installer interruption/recovery probe | FAIL | Linux, Python 3.13.5; synthetic placeholder checkout | Hard termination on the second `os.replace()` left one destination transformed and 14 patch temp files. This is a transaction-control probe, not an exact-baseline install. |
| Exact v0.4.4 baseline checkout | BLOCKED | Current audit workspace | No local checkout of `rezahh107/LLM-Bridge` or `.git` repository was available. The exact GitHub commit URL was not accessible from this environment. No alternate baseline was substituted. |
| Apply installer to exact baseline and inspect resulting diff | NOT RUN | Exact baseline unavailable | Required next evidence; all source transformation anchors remain unverified against actual baseline contents. |
| Full test suite on Python 3.12 | BLOCKED | Current runtime has Python 3.13.5 only | `uv python list --only-installed` lists only CPython 3.13.5. Python 3.12 suite not run. |
| Tk Candidate UI test | NOT RUN | Tkinter imports; Linux display environment present, but patched app unavailable | Requires the exact patched Bridge checkout and `BRIDGE_TEST_TK=1`; no GUI claim is made. |
| Windows GitHub Desktop bundled-Git qualification | BLOCKED | Linux only; GitHub Desktop executable unavailable | No Windows runtime or actual Desktop Worktree selector available. |
| Local Candidate commit through Owner workflow | NOT RUN | Windows/Desktop unavailable | No commit or publication was attempted. |

### Commands executed

```bash
python -m unittest tests.test_candidate_worktree -v
python -m unittest tests.test_installer_safety -v
python -m unittest tests.test_candidate_integration -v
python -m unittest tests.test_linked_worktree_support -v
python -m py_compile apply_patch.py candidate_worktree.py tests/*.py
python -m unittest discover -s tests -v
```

Environment checks:

```bash
python --version
# Python 3.13.5

git --version
# git version 2.47.3

uv python list --only-installed
# CPython 3.13.5 only
```

## 5. End-to-end readiness

| Intended stage | Assessment | Evidence boundary |
|---|---|---|
| Owner opens Bridge on `main` or `master` | NOT VERIFIED | UI integration depends on applying the source transform to the exact baseline. |
| Capture Snapshot from `main`/`master` | NOT VERIFIED | The mission guard is removed by a source transform, but the actual transformed Bridge was unavailable. |
| Specialist creates Protocol 3 Mission | NOT VERIFIED end-to-end | Source transform removes the main/master Mission restriction; no generated application ran. Protocol 3 is not modified in the patch source. |
| Owner reviews and applies Mission through Bridge | NOT VERIFIED | Supplied integration tests could not import `bridge.py`. |
| Candidate Worktree creation | VERIFIED at helper level | Real temporary Git repositories passed main/master Candidate creation tests using BridgeStub. |
| Mission applied inside Candidate | NOT VERIFIED | This requires the patched existing Bridge Apply engine; integration suite was blocked. |
| Original checkout remains unchanged | VERIFIED at helper level; integration NOT VERIFIED | Candidate helper tests verify source branch, HEAD, index, and tracked files remain unchanged. Full Bridge application path was not executed. |
| Owner opens Candidate folder from Tkinter | NOT VERIFIED | The app transform compiles only as installer source; patched app was not generated or run. |
| Candidate appears/selects in GitHub Desktop | NOT VERIFIED | No Windows/Desktop runtime. The Desktop qualification script was inspected, not executed. |
| Owner makes a local Candidate commit | NOT VERIFIED | No actual Desktop UI or Owner workflow was available. |
| No automatic push/merge/PR/release | VERIFIED by source inspection only | Production Candidate/apply implementation adds no such operation; runtime not exercised. |

The helper component is more strongly evidenced than in v0.1.0. The application integration and the actual Windows user workflow remain unproven.

## 6. Required corrections

### Mandatory before accepting the installer/package

1. **FND-04:** Add a durable recovery mechanism for interruption or rollback failure during the multi-file installer replacement phase. Include forward-replace, rollback-failure, and forced-process-termination regression tests.
2. Apply v0.2.0 to a disposable checkout at the exact required SHA `78cf41866b11bb9d18804b8e66c988fcbd6241a5`; inspect the complete diff and confirm all 11 existing-file transforms and 4 new files.
3. Run the full project suite on Python 3.12, including Candidate Bridge integration, linked-worktree recovery, and existing Bridge regression tests.
4. Complete the Windows qualification using GitHub Desktop's bundled Git: Snapshot → Mission → Candidate creation → Candidate Apply → original checkout invariants → folder opener → Desktop Worktree selection → local Owner commit only.

### Conditional / optional

- Resolve FND-03 if macOS is an intended supported UI platform.
- Add a Candidate discovery/reopen path after Bridge restart. The sidecar persists, but the app's `candidate_path` is in-memory state and is cleared when a new result operation starts (`apply_patch.py:295-297`, `:403-408`). This is a recovery/usability limitation, not a demonstrated loss of the Candidate: the registered worktree remains available to Git tooling/Desktop.
- Add a short-write-then-error sidecar test and, if power-loss durability is a requirement, fsync the containing directory after atomic replacement.

No architectural redesign is recommended.

## 7. Final acceptance recommendation

**Is v0.2.0 ready to be accepted as the v0.4.5 implementation?**

**No.** FND-01 and FND-02 are resolved and independently retested, but FND-04 is a confirmed installer recovery defect. Separately, the exact-baseline integration and Windows operational evidence required for acceptance is missing.

**Exact evidence still missing**

- A successful install to the exact v0.4.4 commit and review of the generated repository diff.
- Python 3.12 full-suite results, including both currently blocked integration modules and all existing Bridge regression tests.
- A real Windows run using the GitHub Desktop bundled Git, including UI worktree visibility/selection and an Owner-controlled local commit.
- Installer recovery tests proving interrupted or failed multi-file replacement does not leave an unmanaged partially patched checkout.

**Smallest next engineering action**

Correct the Installer's interrupted-transaction recovery (FND-04), then apply the revised package to a disposable checkout of the exact SHA and run the Python 3.12 suite. Only after that should the same exact patched checkout proceed to the Windows/GitHub Desktop operational qualification. Do not substitute a different baseline or treat helper-only tests as end-to-end acceptance.

---

## Package identity verified during this audit

- Archive: `LLM-Bridge-Native-Main-Support-v0.2.0-CANDIDATE.zip`
- Archive entries: 10 files
- Archive structural test: PASS
- SHA-256: `731c0ef1671769e65f1f97b17fe5ae0d2abb06c2f900d8b2c938448760b48708`
- SHA-256 file and `LLM-Bridge-Native-Main-Support-v0.2.0-CHECKSUMS.txt`: matched
- Manifest baseline: `78cf41866b11bb9d18804b8e66c988fcbd6241a5`
- Manifest target: `0.4.5`
- Manifest Mission Protocol: `3`, unchanged
- Intended repository change set: 11 existing files patched + 4 new files
