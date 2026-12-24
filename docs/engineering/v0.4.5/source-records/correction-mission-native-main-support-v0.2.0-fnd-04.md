# Engineering Follow-up — LLM-Bridge Native Main Support v0.2.0
## FND-04 Recovery Correction + Exact-Baseline Integration Qualification

### 1. Mission

Continue engineering from:

`LLM-Bridge-Native-Main-Support-v0.2.0-CANDIDATE.zip`

The independent audit returned:

`RETURN TO ENGINEERING FOR CORRECTIONS`

The Candidate Worktree architecture was retained. No architectural redesign is requested.

Two previous findings are independently resolved:

- FND-01 — Candidate sidecar update retry failure: RESOLVED.
- FND-02 — Installer core.fsmonitor execution: RESOLVED.

One new confirmed defect must be corrected:

- FND-04 — Installer can leave a partially transformed checkout after process interruption.

Your task is to correct FND-04, preserve the validated fixes and existing architecture, and prepare the implementation for exact-baseline integration and operational qualification.

This is a focused engineering follow-up, not an opportunity to redesign or expand the product.

---

### 2. Authoritative baseline and package identity

Previous package:

`LLM-Bridge-Native-Main-Support-v0.2.0-CANDIDATE.zip`

Previous package SHA-256:

`731c0ef1671769e65f1f97b17fe5ae0d2abb06c2f900d8b2c938448760b48708`

Required source repository:

`rezahh107/LLM-Bridge`

Required source HEAD:

`78cf41866b11bb9d18804b8e66c988fcbd6241a5`

Source version: `0.4.4`

Target version: `0.4.5`

Mission Protocol: `3` — unchanged.

Do not silently use another baseline.

If the exact baseline is accessible, use a disposable checkout for integration and testing. Never use or modify the Owner's actual working repository.

If the exact baseline cannot be obtained, continue the independent correction and package-level tests, but explicitly report the blocked integration work. Do not claim qualification without evidence.

---

### 3. Mandatory correction — FND-04

#### Existing defect

The installer prepares transformed files and temporary files, then replaces destination files sequentially using `os.replace()`.

Rollback and temporary-file cleanup are implemented through Python exception/finally handling.

A hard process termination, SIGKILL, `os._exit()`, or host interruption bypasses these handlers.

The independent audit reproduced the following state:

- First destination file replaced successfully.
- Process terminated during the second destination replacement.
- A partially transformed checkout remained.
- Fourteen patch temporary files remained.
- No automatic rollback or recovery occurred.
- The installer's clean-tree precondition prevented straightforward rerun.

Relevant previous implementation location:

`apply_patch.py:841-870`

Audit evidence: FND-04 in the independent audit report.

#### Required outcome

Make the multi-file installation transaction recoverable after unexpected process termination.

The correction must preserve the existing installer architecture and exact-baseline safety checks.

#### Engineering requirements

Implement a small, reliable recovery mechanism with the following properties:

1. Before the first destination replacement, persist sufficient transaction metadata and preserve the original contents of every destination that may be modified.
2. The recovery information must survive process termination.
3. On a subsequent installer launch, detect an incomplete transaction before normal clean-tree preflight rejects the repository.
4. Provide deterministic recovery that restores the original state of all affected destinations.
5. Recovery must distinguish:
   - Files originally present.
   - Files that did not exist before installation.
   - Files already replaced.
   - Files not yet replaced.
6. Rollback must continue attempting remaining files even if restoration of one file fails.
7. Any file that cannot be restored must be explicitly identified in the recovery result.
8. Do not silently discard transaction metadata while recovery is incomplete.
9. After successful recovery, remove transaction artifacts and temporary files safely.
10. Preserve exact-HEAD validation and existing repository cleanliness requirements for a new installation.
11. Avoid destructive Git operations such as reset, clean, checkout, or stash.
12. Do not overwrite unrelated user files or follow unsafe paths outside the intended repository destinations.
13. Keep the recovery implementation understandable and proportionate. Do not introduce a large transaction framework or unnecessary dependencies.

You may choose a different implementation mechanism if it provides equivalent or stronger guarantees, but explain the choice and its failure semantics.

#### Important distinction

A Python `try/except/finally` block alone is not a solution to this defect.

The recovery mechanism must work when the original installer process no longer exists.

Also consider interruption during recovery itself. A second interruption must not destroy the only remaining copy of original file contents or make recovery impossible.

---

### 4. Mandatory regression tests

Add executable tests covering at least these scenarios.

**Test A — Failure during a later destination replacement**

- Begin with multiple original destination files.
- Allow the first replacement to succeed.
- Inject failure during a later replacement.
- Verify that all original files are restored.
- Verify that originally absent destinations remain absent.
- Verify that no unnecessary temporary files remain.

**Test B — Rollback operation itself fails**

- Inject failure while restoring one previously replaced destination.
- Verify that recovery continues attempting all other destinations.
- Verify that unresolved paths are explicitly reported.
- Verify that transaction metadata and necessary backups remain available for a later retry.

**Test C — Hard process termination**

- Run installation in a separate subprocess.
- Terminate it after at least one destination has been replaced and before the transaction completes.
- Start a fresh process.
- Verify that incomplete transaction detection occurs before ordinary clean-tree rejection.
- Execute recovery.
- Verify that all original files are restored and originally absent destinations are removed.
- Verify that no unmanaged patch temporary files remain.

**Test D — Recovery interruption**

- Interrupt recovery after at least one restoration operation.
- Start recovery again in a fresh process.
- Verify that recovery can safely complete without losing the remaining original backups.

**Test E — Normal successful installation**

- Verify that a successful transaction produces all expected transformed files.
- Verify that transaction metadata and backups are cleaned up only after successful completion.
- Verify that the existing installer behavior and output remain correct.

Tests must exercise actual transaction and recovery code, not a separate mock implementation that merely reproduces expected results.

---

### 5. Preserve previously validated functionality

Do not unnecessarily modify the following:

#### FND-01 — Sidecar reliability

The previous audit verified:

- Unique temporary files.
- Complete write loop.
- fsync.
- Atomic replacement.
- Best-effort temporary-file cleanup.
- Preservation of the previous valid record.
- Successful retry after injected write/fsync/replace failures.

The focused test suite passed 15/15.

Preserve this behavior and its regression tests.

#### FND-02 — Git fsmonitor protection

The previous audit verified that installer Git operations use the protected wrapper with:

`-c core.fsmonitor=false`

The marker-writing regression test passed.

Preserve this protection across all installer Git execution paths.

Do not introduce a regression.

#### Candidate Worktree architecture

Preserve:

- Main/master routing to isolated Candidate Worktree.
- Ordinary branch behavior.
- Mission Protocol 3.
- Source checkout protection.
- Owner-controlled local commit and publication.
- No automatic push, merge, PR, or release.

No architectural redesign is authorized by this request.

---

### 6. Exact-baseline integration qualification

If the exact baseline is available:

1. Create a disposable checkout at:
   `78cf41866b11bb9d18804b8e66c988fcbd6241a`
2. Apply the corrected installer/package.
3. Record the exact command and environment.
4. Inspect the complete resulting Git diff.
5. Verify all intended existing-file transformations.
6. Verify all intended new files.
7. Confirm no unrelated files or source areas were changed.
8. Confirm generated `bridge.py` and `app.py` are syntactically valid.
9. Run integration tests against the actual generated application.

The previous package manifest expected:

- 11 existing repository files patched.
- 4 new repository files.

Verify these counts and actual paths against the new package. Do not assume they remain correct.

If baseline access is unavailable, report this as BLOCKED and provide the exact evidence required to complete it later.

Do not substitute a different commit.

---

### 7. Test qualification

Run all available relevant tests, including:

```bash
python -m unittest tests.test_candidate_worktree -v
python -m unittest tests.test_installer_safety -v
python -m unittest tests.test_candidate_integration -v
python -m unittest tests.test_linked_worktree_support -v
```

Also run:

```bash
python -m unittest discover -s tests -v
python -m py_compile apply_patch.py candidate_worktree.py tests/*.py
```

Run the complete existing project test suite on Python 3.12 when available.

Distinguish clearly between:

- PASS
- FAIL
- PARTIAL
- NOT RUN
- BLOCKED

A missing baseline import is not proof of a code defect, but it is also not successful integration evidence.

Do not report Python 3.13 results as Python 3.12 qualification.

---

### 8. Windows and GitHub Desktop qualification

If a real Windows environment is available, qualify the actual patched application using GitHub Desktop's bundled Git.

Verify the intended workflow:

1. Open Bridge on `main` or `master`.
2. Capture Snapshot.
3. Load a valid Protocol 3 Mission.
4. Apply through Bridge.
5. Confirm Candidate Worktree creation.
6. Confirm original checkout invariants.
7. Open Candidate folder from Tkinter.
8. Confirm Candidate visibility and selection in GitHub Desktop.
9. Verify local Candidate changes.
10. If practical, perform a local Owner-controlled commit only.

Do not push, merge, create PRs, or publish anything.

If Windows is unavailable, mark the qualification BLOCKED. Do not infer success from Linux tests or source inspection.

---

### 9. Out-of-scope items

Do not expand this correction into unrelated work.

Specifically:

- FND-03 macOS folder opener is conditional and not a Windows acceptance blocker.
- Candidate discovery/reopen after application restart is optional and not part of the mandatory correction.
- Do not add a general Candidate manager.
- Do not add unnecessary approval steps.
- Do not alter Mission Protocol 3.
- Do not change the Owner-controlled publication workflow.
- Do not redesign Candidate Worktree architecture.

If you discover a separate confirmed defect that materially affects safety or the intended workflow, document it independently rather than silently expanding implementation scope.

---

### 10. Deliverables

Return a new candidate package, not merely a patch description.

Required deliverables:

1. Corrected source-transform package:
   `LLM-Bridge-Native-Main-Support-v0.3.0-CANDIDATE.zip`
2. Updated manifest and documentation.
3. Regression tests for all required transaction/recovery scenarios.
4. Verification report with exact commands and actual results.
5. SHA-256 checksum file.
6. Exact baseline and target version declaration.
7. Complete changed-file inventory.
8. List of known limitations and blocked qualifications.
9. Clear explanation of the recovery mechanism and its behavior under interruption.

Do not modify the Owner's real repository or perform any GitHub publication operation.

---

### 11. Final engineering report

Conclude with:

- FND-04: Resolved / Partially Resolved / Still Present.
- FND-01 and FND-02: preserved and retested or regression detected.
- Results of every new recovery test.
- Exact-baseline integration status.
- Python 3.12 qualification status.
- Windows/GitHub Desktop qualification status.
- Any newly discovered material defects.
- Whether the new package is ready for independent re-audit.

Do not declare v0.4.5 accepted. That decision belongs to the independent audit and subsequent operational qualification.

**Priority: Correct FND-04 with the smallest reliable implementation, preserve validated functionality, and produce verifiable evidence.**