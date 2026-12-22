# Engineering Correction Mission — LLM-Bridge Native Main Support v0.3.0
## Transaction Recovery Integrity, Ownership Safety & Race-Condition Corrections

### 1. Mission Objective

Continue engineering from the attached package:

`LLM-Bridge-Native-Main-Support-v0.3.0-CANDIDATE.zip`

The latest independent audit returned:

`RETURN TO ENGINEERING FOR CORRECTIONS`

The existing Candidate Worktree architecture remains acceptable. Do not redesign it.

The previous v0.3.0 implementation made meaningful progress:
- FND-01 — Sidecar retry failure: resolved.
- FND-02 — Git fsmonitor execution: resolved.
- FND-04 — Installer crash recovery: partially resolved.

However, the independent audit identified five additional findings in the new transaction and recovery implementation.

Your mission is to correct these defects using the most reliable, proportionate engineering approach, preserve previously validated functionality, and deliver a new complete candidate package ready for independent re-audit.

This is an implementation task. Do not return only recommendations, a design document, or a patch description.

### 2. Authoritative Baseline

Repository:

`rezahh107/LLM-Bridge`

Required source HEAD:

`78cf41866b11bb9d18804b8e66c988fcbd6241a5`

Source version: `0.4.4`

Target version: `0.4.5`

Mission Protocol: `3` — unchanged.

Current engineering candidate:

`LLM-Bridge-Native-Main-Support-v0.3.0-CANDIDATE.zip`

Use the attached v0.3.0 package as the engineering starting point.

Do not silently substitute another baseline.

If the exact baseline is available, use a disposable checkout for integration. Never modify the Owner's actual working repository.

If it is unavailable, continue package-level engineering and testing, but clearly identify integration qualification as blocked.

---

### 3. Findings Requiring Correction

#### FND-05 — Missing transaction manifest can destroy recovery backups

**Severity: High — Confirmed and reproduced**

Observed behavior:

1. Installer replaces at least one destination.
2. The process is interrupted.
3. The transaction manifest is deleted.
4. Recovery does not recognize the incomplete transaction.
5. Backup files are removed.
6. The modified destination remains.

This can destroy the only remaining copy of the original file.

**Required outcome:**

Transaction recovery information and original backups must have a lifecycle that cannot silently discard the only recoverable original state.

Determine the correct design for:
- Discovering incomplete transactions.
- Detecting missing or malformed manifests.
- Preserving orphaned backups.
- Distinguishing incomplete, committed, and fully cleaned transactions.
- Safely handling incomplete metadata cleanup.

Do not assume that a missing manifest means there is no active transaction.

If transaction metadata is incomplete or inconsistent, recovery must fail safely and preserve all potentially necessary backups.

Do not delete backups merely because the primary manifest is absent or invalid.

The implementation must make the recovery state discoverable without relying exclusively on one disposable metadata file.

Add regression tests for:
- Manifest deletion after partial installation.
- Manifest corruption.
- Missing manifest with existing backup artifacts.
- Repeated recovery attempts.
- Safe cleanup after successful recovery.

#### FND-06 — Recovery can overwrite or delete independent user changes

**Severity: Medium — Confirmed and reproduced**

Two cases were reproduced:

1. A user deletes a destination that existed before installation. Recovery recreates the original file, ignoring the user's subsequent deletion.
2. A user independently creates a file with content identical to an expected installer output. Recovery identifies it as installer-owned and deletes it.

The underlying problem is treating content equality or hash equality as sufficient proof of file ownership.

**Required outcome:**

Recovery must distinguish transaction-owned changes from independent modifications as reliably as the available filesystem information allows.

Evaluate and implement a suitable ownership and state-tracking strategy.

Consider:
- Original existence and content.
- Expected post-install content.
- Persisted transaction state.
- File identity and metadata where reliable.
- The timing and durability of state transitions.
- Concurrent or independent user modifications.

Do not rely solely on matching SHA-256 hashes to prove ownership.

When ownership or state cannot be established confidently, fail safely:
- Do not overwrite ambiguous user content.
- Do not delete ambiguous files.
- Preserve backups and transaction metadata.
- Report the conflicting destination precisely.
- Allow a subsequent safe recovery attempt after the conflict is resolved.

The implementation must not sacrifice data integrity merely to achieve automatic rollback.

Add regression tests for both previously reproduced cases and additional realistic conflict scenarios.

#### FND-07 — Installer can report success without validating final destination contents

**Severity: Medium — Confirmed and reproduced**

Observed behavior:

A destination file was independently modified after the last replacement but before COMMITTED was persisted.

The installer still reported success and deleted the backups.

**Required outcome:**

Before persisting COMMITTED and beginning irreversible backup cleanup, independently verify the complete final destination state.

At minimum:
1. Verify every expected destination exists or is absent as intended.
2. Verify every expected file's content against its expected hash.
3. Verify that no required destination has unexpected content.
4. Verify the transaction still corresponds to the intended repository and source state.
5. Do not report success if any destination fails verification.
6. Preserve sufficient recovery information if verification fails.

The final verification must be based on actual filesystem state, not merely the installer's internal list of successful `os.replace()` calls.

Add a regression test that modifies a destination between replacement and COMMITTED and confirms that the installer cannot report successful completion or prematurely discard required recovery data.

Also test interruption during final verification.

#### FND-08 — Windows Directory Junction can bypass path containment checks

**Severity: High — Conditional, requires Windows qualification**

The current implementation checks symbolic links but does not independently handle Windows Directory Junctions.

A junction can redirect filesystem operations outside the intended repository even when ordinary symlink checks appear to pass.

**Required outcome:**

Make all transaction and recovery destination operations safe against Windows reparse-point and junction redirection.

Inspect the actual path-resolution and filesystem-operation behavior.

Evaluate:
- Directory junctions.
- Other relevant reparse-point types.
- Parent-directory replacement between validation and use.
- Path traversal.
- Absolute and relative path injection.
- Race conditions between path validation and file replacement.
- Windows-specific path semantics.

Do not assume that `Path.is_symlink()` alone provides sufficient protection.

Use a reliable Windows-compatible strategy that prevents writes or deletions outside the intended repository.

Where the platform cannot provide a strong guarantee through the chosen implementation, explicitly reject the unsafe condition before modifying any destination.

Add tests for junction and reparse-point scenarios where possible.

If the current environment is not Windows:
- Implement based on documented platform semantics and inspect the relevant code paths.
- Add tests that can run in the available environment.
- Clearly report that Windows-specific runtime qualification remains pending.
- Do not claim Windows verification without actual Windows evidence.

#### FND-09 — HEAD validation occurs before installer lock acquisition

**Severity: Medium — Confirmed and reproduced**

The current ordering allows repository HEAD to change between initial validation and lock acquisition.

Another process, such as GitHub Desktop or an independent Git operation, may change the checkout during this interval.

Recovery may then operate on a checkout different from the one originally validated.

**Required outcome:**

Establish a safe validation and locking sequence.

At minimum:
1. Acquire the installer lock before transaction-sensitive operations.
2. Revalidate repository identity and HEAD immediately after lock acquisition.
3. Perform recovery or cleanup only after validating that the active transaction belongs to the intended repository and source state.
4. Recheck relevant repository state before operations whose correctness depends on it.
5. Fail safely when repository identity or expected state has changed.
6. Do not perform recovery or cleanup against an unexpected checkout.

Inspect whether GitHub Desktop and other Git processes can still change relevant state while the installer lock is held. The lock must not be assumed to coordinate with external Git applications unless that is actually guaranteed.

Do not introduce destructive Git commands or unnecessary repository-wide locking.

Add a regression test that changes HEAD between initial validation and lock acquisition and verifies that no transaction-sensitive filesystem mutation occurs on the unexpected checkout.

---

### 4. Resolve the Underlying Design Problem

Do not implement five disconnected workarounds.

Analyze the common causes behind FND-05 through FND-09.

The transaction system must reliably answer these questions:

1. What exact repository and source state does this transaction belong to?
2. What were the original states of all affected destinations?
3. Which modifications were actually performed by this transaction?
4. Which files are currently safe to restore, preserve, or remove?
5. Is the transaction incomplete, committed, or awaiting cleanup?
6. Is the recovery metadata sufficient and trustworthy?
7. Can recovery proceed without overwriting unrelated user changes?
8. Can the process safely resume after interruption at any point?

Use these answers to establish a coherent transaction state model.

The solution should preserve the current architecture where possible.

A small extension to the current journal, backup layout, validation sequence, and recovery algorithm is preferable to a new transaction framework if it provides the required guarantees.

However, do not preserve an inadequate design merely to minimize code changes.

**Choose the best technically justified implementation, not the smallest textual patch.**

Document important design decisions and their failure semantics.

---

### 5. Required Transaction Safety Properties

The corrected implementation must satisfy these properties:

**A. Original data preservation**
- Never delete the only remaining original backup while recovery is incomplete.
- Never treat missing metadata as proof that recovery is unnecessary.
- Preserve sufficient evidence to resume after interruption.

**B. Ownership and conflict safety**
- Never infer file ownership from content equality alone.
- Do not overwrite or delete ambiguous independent user changes.
- Report conflicts explicitly.
- Preserve backups and metadata until safe resolution.

**C. Commit correctness**
- Do not persist COMMITTED before verifying the complete expected final filesystem state.
- Do not remove required backups before commit verification succeeds.
- Do not roll back a verified committed transaction merely because cleanup was interrupted.

**D. Recovery idempotency**
- Repeated recovery must be safe.
- Recovery interrupted midway must remain recoverable.
- One failed restoration must not prevent attempts on independent safe entries.
- Unresolved entries must remain identifiable.

**E. Repository identity**
- Transaction operations must be bound to the correct repository and intended source state.
- HEAD and repository identity must be validated under the installer lock.
- Unexpected state changes must stop unsafe operations.

**F. Filesystem containment**
- No transaction or recovery operation may escape the intended repository destination boundary.
- Windows junction and relevant reparse-point behavior must be addressed.
- Unsafe or ambiguous filesystem states must fail closed.

**G. Existing behavior preservation**
- Preserve exact-baseline validation.
- Preserve existing cleanliness requirements for new installations.
- Preserve Mission Protocol 3.
- Preserve Candidate Worktree routing and Owner-controlled publication.
- Do not introduce destructive Git operations.

---

### 6. Mandatory Regression Tests

Add executable tests that exercise production transaction and recovery code.

At minimum, cover:

| Test | Required scenario |
|---|---|
| T01 | Manifest deleted after partial installation |
| T02 | Manifest corrupted while backups remain |
| T03 | Recovery does not delete a user-deleted original destination |
| T04 | Recovery does not delete an independently created identical-content file |
| T05 | Recovery detects and preserves unrelated user modifications |
| T06 | Final destination modified before COMMITTED |
| T07 | Final verification failure preserves recovery information |
| T08 | Recovery does not follow unsafe directory redirection |
| T09 | Windows junction/reparse-point containment |
| T10 | HEAD changes between initial validation and lock acquisition |
| T11 | Concurrent installer/recovery attempts |
| T12 | Hard process termination during transaction preparation |
| T13 | Hard process termination during destination replacement |
| T14 | Hard process termination during rollback |
| T15 | Hard process termination during committed cleanup |
| T16 | Repeated recovery remains idempotent |
| T17 | Normal successful installation remains correct |

Use subprocess-based interruption tests where necessary.

Test the actual production functions, not a separate simulation that only resembles their behavior.

Platform-specific tests must be clearly identified.

Do not mark Windows-only tests as passed merely because they are skipped successfully on Linux.

---

### 7. Preserve Previously Validated Functionality

#### FND-01 — Candidate Sidecar

Previously resolved and independently tested.

Preserve:
- Unique temporary files.
- Complete write handling.
- fsync.
- Atomic replacement.
- Cleanup on failure.
- Previous valid record preservation.
- Successful retry.

Do not redesign this subsystem without a concrete regression or dependency.

#### FND-02 — Git fsmonitor

Previously resolved and independently tested.

Preserve:
- `-c core.fsmonitor=false` on all Installer Git execution paths.
- Existing environment sanitization.
- Regression protection against external fsmonitor execution.

#### Candidate Worktree architecture

Preserve:
- Main/master routing to isolated Candidate Worktree.
- Existing ordinary-branch behavior.
- Protocol 3 compatibility.
- Original checkout protection.
- Owner-controlled local commit and publication.
- No automatic push, merge, PR, or release.

Do not introduce Candidate Manager functionality or unrelated UI changes.

---

### 8. Exact-Baseline Integration

If exact-baseline access is available:

1. Create a disposable checkout at:
   `78cf41866b11bb9d18804b8e66c988fcbd6241a5`
2. Verify the exact HEAD.
3. Apply the corrected source-transform installer.
4. Inspect the full resulting Git diff.
5. Verify every intended existing-file transformation.
6. Verify all expected new files.
7. Verify generated `bridge.py` and `app.py`.
8. Run integration tests against the actual generated application.
9. Run the existing project regression suite.

The previous manifest expected:
- 11 existing repository files patched.
- 4 new repository files.

Verify the actual changed-file inventory rather than assuming these counts remain correct.

If the baseline is unavailable, report integration qualification as BLOCKED and do not claim it succeeded.

---

### 9. Test and Platform Qualification

Run the complete available test suite.

At minimum:

```bash
python -m unittest tests.test_candidate_worktree -v
python -m unittest tests.test_installer_safety -v
python -m unittest tests.test_installer_transaction -v
python -m unittest tests.test_candidate_integration -v
python -m unittest tests.test_linked_worktree_support -v
```

Also:

```bash
python -m unittest discover -s tests -v
python -m py_compile apply_patch.py candidate_worktree.py tests/*.py
```

Run Python 3.12 qualification where available.

Report:
- Actual Python version.
- OS and architecture.
- Git version.
- Exact commands.
- Test counts.
- Actual failures and tracebacks.
- Skipped tests and reasons.
- Environment limitations.

If Windows is available, test:
- Junction/reparse-point containment.
- Windows file replacement and locking.
- Installer interruption and restart recovery.
- GitHub Desktop bundled-Git compatibility.
- Tkinter Candidate workflow.

If Windows is unavailable, report the limitation honestly.

Do not represent Linux results as Windows qualification.

---

### 10. Deliverables

Deliver a complete new candidate package:

`LLM-Bridge-Native-Main-Support-v0.4.0-CANDIDATE.zip`

Required contents:

1. Corrected source-transform implementation.
2. Updated manifest.
3. Updated implementation and recovery documentation.
4. New and preserved regression tests.
5. Updated verification report.
6. SHA-256 checksum file.
7. Exact baseline and target version declaration.
8. Complete changed-file inventory.
9. Known limitations and blocked qualifications.
10. Explanation of the revised transaction state model and recovery behavior.

The package must be independently auditable and reproducible.

Do not return only a diff or selected source files.

---

### 11. Final Engineering Report

Include:

#### A. Findings resolution

| Finding | Result | Evidence |
|---|---|---|
| FND-01 | Resolved / Regression | |
| FND-02 | Resolved / Regression | |
| FND-04 | Resolved / Partially Resolved / Still Present | |
| FND-05 | Resolved / Partially Resolved / Still Present | |
| FND-06 | Resolved / Partially Resolved / Still Present | |
| FND-07 | Resolved / Partially Resolved / Still Present | |
| FND-08 | Resolved / Partially Resolved / Still Present / Windows Not Qualified | |
| FND-09 | Resolved / Partially Resolved / Still Present | |

#### B. Implementation summary
- Root causes addressed.
- Selected technical approach.
- Transaction state model.
- Recovery semantics.
- Important limitations and assumptions.

#### C. Test evidence
- Test names.
- Actual commands.
- Pass/fail counts.
- Environment.
- Skipped or blocked qualifications.

#### D. Integration status
- Exact-baseline availability.
- Installer application status.
- Resulting diff inspection.
- Integration test results.
- Windows status.

#### E. Remaining risks
List all unresolved material issues and distinguish defects from missing evidence.

#### F. Final engineering recommendation

State whether the new package is ready for independent re-audit.

Do not declare v0.4.5 accepted. That decision belongs to independent audit and operational qualification.

---

### 12. Engineering Constraints

- Do not modify the Owner's real repository.
- Do not commit, push, merge, create PRs, tag, release, or publish.
- Do not change Mission Protocol 3.
- Do not change the approved Candidate Worktree architecture without concrete technical necessity.
- Do not introduce unnecessary dependencies or large frameworks.
- Do not claim tests or platform qualifications that were not actually performed.
- Do not hide unresolved conflicts or recovery failures.
- Do not sacrifice user data integrity to make automatic recovery appear successful.

**Priority: Correct the underlying transaction and recovery model, preserve all validated functionality, and deliver a complete v0.4.0-CANDIDATE package with reproducible evidence.**