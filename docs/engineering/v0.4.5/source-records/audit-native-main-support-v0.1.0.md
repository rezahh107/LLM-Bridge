# Independent Engineering Audit — LLM-Bridge Native Main Support Candidate

**Audited package:** `LLM-Bridge-Native-Main-Support-v0.1.0-CANDIDATE.zip`  
**Target project:** `rezahh107/LLM-Bridge`  
**Baseline:** `main` at `78cf41866b11bb9d18804b8e66c988fcbd6241a5`  
**Source version:** `0.4.4`  
**Target version:** `0.4.5`  
**Protocol:** Mission Protocol 3  
**Audit mode:** Read-only; no source/package/repository mutations

---

## 1. Executive Verdict

# INSUFFICIENT EVIDENCE

The proposed architecture is coherent: it preserves the Protocol 3 source identity, routes `main`/`master` applications through an isolated linked Git Worktree, keeps ordinary branches on the existing direct-Apply path, and adds a Candidate folder action to the Tkinter application. The isolated Candidate helper passed its 11 real-Git tests in this audit.

However, the required product acceptance is not yet demonstrated. The package does not contain the transformed `bridge.py` or `app.py`; the Bridge integration and linked-worktree tests cannot be run from the package alone. The full patched Bridge workflow, Tkinter flow, supported Python 3.12 suite, and Windows/GitHub Desktop qualification have not been executed. Two reproducible failure-path issues were also identified: a failed Candidate sidecar update leaves a permanent `.tmp` collision for retries, and the patch installer can execute a configured `core.fsmonitor` hook during its `git status` preflight.

**Conclusion:** The Candidate Worktree architecture does not warrant rejection or redesign on the evidence available. The package should return to engineering for the two corrections and exact-baseline integration qualification. It should not yet be accepted as the basis of v0.4.5.

## 2. Package Identity and Integrity

The ZIP contains 11 archive entries: 9 regular files and 2 directory entries, including:

- `apply_patch.py`
- `candidate_worktree.py`
- `tests/test_candidate_worktree.py`
- `tests/test_candidate_integration.py`
- `tests/test_linked_worktree_support.py`
- `PATCH_README.md`
- `IMPLEMENTATION_NOTES.md`
- `VERIFICATION_REPORT.md`
- `PATCH_MANIFEST.json`

The ZIP integrity check passed. Its SHA-256 is:

`edf8a97cb7bcbbc091dedd8524b2a2079dc71f1a6c08df0a6ff93d1b75d9f987`

This exactly matches the supplied `LLM-Bridge-Native-Main-Support-v0.1.0-CANDIDATE-SHA256SUMS.txt`.

**Packaging boundary:** This is a source-transform patch package, not a complete source tree or operational Bridge ZIP. The modified `bridge.py` and `app.py` are generated at installation time by exact-anchor transforms inside `apply_patch.py`. The integration tests import `bridge` and therefore require the actual patched repository checkout.

## 3. Requirement Compliance Matrix

| Requirement | Status | Evidence | Remaining gap |
|---|---|---|---|
| Capture Snapshot from `main` and `master` | PARTIAL | The baseline Snapshot path captures the named current branch and exact HEAD; the new integration fixture constructs both branch cases. | No execution of patched Bridge Snapshot on the actual package baseline in this audit. |
| Generate Mission from a `main`/`master` Snapshot | PARTIAL | `apply_patch.py:142-150` removes the branch rejection in `mission()`; integration tests call `bridge.mission()` for `main` and `master`. | Bridge integration tests were not executable from the supplied ZIP. |
| Apply Mission without manual branch creation/switching | PARTIAL | `apply_patch.py:185-283` routes `main`/`master` to `create_candidate()` and reuses `apply()` inside that Worktree. | Full Bridge path not run against the transformed source. |
| Isolated linked Git Worktree Candidate | PARTIAL | `candidate_worktree.py:108-260`; 11 real-Git helper tests independently pass. | Helper tests do not prove integration with the production Bridge engine. |
| Preserve original checkout branch, HEAD, index and tracked files | PARTIAL | Candidate creation and outer Apply verify source metadata, raw index hash, indexed paths and tracked file bytes (`candidate_worktree.py:111-129, 204-220`; `apply_patch.py:246-255`). | The integrated assertions are present but not executed. |
| Detect pre-existing dirty source state | PARTIAL | Candidate creation calls `git_state(..., clean=True)`; helper test covers a dirty tracked file. | No Candidate integration test run here; additional staged/untracked cases are not covered by the helper suite. |
| Candidate accessible through actual Owner UI | PARTIAL | `patch_app()` adds Candidate path state, result plumbing, an **Open Candidate folder** button and a folder opener (`apply_patch.py:288-480`). | Tk test is conditional and was not run; no actual Desktop Worktree dropdown/selection was tested. |
| Preserve ordinary-branch direct Apply | PARTIAL | `_candidate is None` retains exact identity validation and only routes `main`/`master`; integration test covers ordinary branch direct Apply. | Integration test was not run. |
| Mission Protocol 3 compatibility | PARTIAL | No protocol version or manifest schema change; source `repo`, `origin`, `branch`, `head` and base hashes remain authoritative. | Legacy Protocol 3 regression suite on the patched source was not run. |
| Invalid Mission/conflict/failure/retry safety | PARTIAL | Existing Apply engine is reused; Candidate rollback and partial-failure cases are present in integration tests. | These integration tests were not run; Candidate sidecar retry defect is confirmed (FND-01). |
| Candidate Commit and Owner review | NOT VERIFIED | Candidate is intentionally uncommitted; README directs the Owner to select the linked Worktree in GitHub Desktop and use the existing review/commit flow. | No actual GitHub Desktop selection or Candidate commit qualification was performed. |
| No automatic commit, push, merge, PR or release | PASS (static scope) | Candidate helper contains no publication operation; README and implementation notes state that publication remains Owner-controlled. | Runtime verification on the patched operational build remains outstanding. |
| Python 3.12 compatibility | NOT VERIFIED | Project metadata requires Python `>=3.12,<3.13`. | Audit host has Python 3.13.5 only. |
| Windows/GitHub Desktop compatibility | NOT VERIFIED | A new qualification is added to `tests/qualify_desktop_git.py`. | No Windows host or GitHub Desktop runtime was available. |
| Detached HEAD handling | NOT VERIFIED / inherited unsupported state | Baseline `git_state()` identifies a branch using `git symbolic-ref --short HEAD`; Protocol 3 requires a non-empty branch identity. | Detached HEAD is not currently a supported Snapshot source. This is inherited behavior, not a demonstrated regression in this patch. |

## 4. Findings Register

Findings are ordered by severity. `CONFIRMED` means reproduced or directly demonstrated by source plus a targeted execution. `NOT VERIFIED` means the test or environment needed for a stronger conclusion was unavailable.

### FND-01 — Candidate sidecar update is not retry-safe after a failed write/replace

**Severity:** MEDIUM  
**Classification:** Confirmed defect  
**Location:** `candidate_worktree.py:98-105` and `candidate_worktree.py:318-325`

**Observed behavior**

`_write_record()` always creates the fixed path `candidate.json.tmp` using exclusive mode (`open("xb")`), writes and fsyncs it, then calls `os.replace()`. There is no `try/finally` cleanup around the temporary file. `update_candidate()` calls `_write_record()` directly and does not remove a leftover temporary file after a failed write, fsync or replace.

**Expected behavior**

A failed status update must leave the prior record intact and must permit a later retry. Temporary metadata should be cleaned or uniquely named so a failed attempt cannot permanently block subsequent updates.

**Evidence**

A targeted real-Git reproduction created a Candidate, injected `PermissionError` when `os.replace()` attempted to publish `candidate.json`, then retried `update_candidate()`:

- First update: `PermissionError`.
- `candidate.json.tmp` remained present.
- Second update: `FileExistsError` opening the same `.tmp` path with `xb`.
- Sidecar status remained `CREATED`.
- Candidate Worktree remained present.

This is reproducible under the supplied helper on the audit host.

**Real-world consequence**

If the Mission has been applied but the sidecar status transition fails (for example because of a transient filesystem/permission/disk error), the Candidate may be preserved and opened, but its metadata can remain `CREATED` instead of `READY_FOR_OWNER_REVIEW` or `REVIEW_REQUIRED`. A later status update cannot succeed while the stale `.tmp` file remains. This weakens Candidate lifecycle observability and retry/recovery behavior; it does not itself overwrite the source checkout.

**Recommended corrective direction**

Make `_write_record()` clean its temporary file on every unsuccessful path, preferably use a unique temporary name or securely create a temporary file in the same directory, and preserve atomic replace semantics. Add failure-injection tests for write, `fsync`, and `os.replace`, followed by a successful retry. Verify both the original record and Candidate remain intact.

**Reproducibility:** CONFIRMED.

### FND-02 — Patch installer preflight can execute the configured `core.fsmonitor` command

**Severity:** MEDIUM  
**Classification:** Confirmed safety/side-effect defect  
**Location:** `apply_patch.py:22-39`, used by `apply_patch.py:779-787` and `apply_patch.py:837-839`

**Observed behavior**

The installer’s `run_git()` invokes `git -C <repository> ...` without disabling `core.fsmonitor`. Its `main()` calls this helper for `git status` during the initial and final preflight. By contrast, the existing Bridge Git wrapper uses `-c core.fsmonitor=false` for Git commands.

**Expected behavior**

Patch preflight should inspect the checkout without unexpectedly invoking an externally configured filesystem-monitor command. It should use the same deliberate `core.fsmonitor=false` protection as the production Bridge wrapper, or explicitly reject/report the configuration before running Git operations.

**Evidence**

A disposable Git repository was configured with `core.fsmonitor` pointing to a script that writes a marker file. Running the same `git -C <repo> status --porcelain=v1` command shape used by the installer invoked that script. Git’s official configuration documentation confirms that when `core.fsmonitor` contains a pathname, Git uses it as the fsmonitor hook command and that commands such as `git status` use it. The original Bridge wrapper explicitly disables this configuration, but `apply_patch.py:34-36` does not.

Official references:

- https://git-scm.com/docs/git-config — `core.fsmonitor` may contain the pathname of an fsmonitor hook command.
- https://git-scm.com/docs/githooks — documents the `fsmonitor-watchman` hook.

**Real-world consequence**

Running the patch installer can launch a local external command during its preflight, before the source changes are applied. This is an unintended behavior relative to the Bridge engine’s existing policy and the installer’s stated goal of performing a controlled source transformation.

**Recommended corrective direction**

Add `-c core.fsmonitor=false` to the installer’s Git invocation (or equivalently disable the hook for all preflight commands) and add a regression test that configures a marker-writing `core.fsmonitor` command and proves the installer preflight does not invoke it.

**Reproducibility:** CONFIRMED with a real temporary Git repository and script.

### FND-03 — Candidate folder opener is not macOS-native despite a macOS Candidate storage path

**Severity:** LOW  
**Classification:** Conditional platform defect  
**Location:** `candidate_worktree.py:34-42`; `apply_patch.py:469-478` (generated `app.py` method)

**Observed behavior**

The Candidate root has a dedicated macOS default (`~/Library/Application Support/LLM-Bridge`). The UI’s `open_candidate_folder()` calls `os.startfile()` on Windows and `xdg-open` on every other platform.

**Expected behavior**

When macOS is an intended supported platform, the Candidate folder action should use the native `open` command there (or a platform abstraction), while retaining `xdg-open` for Linux.

**Evidence**

The implementation explicitly selects a macOS Candidate storage path but has no macOS-specific opener. Stock macOS provides `open`, not `xdg-open`. GitHub Desktop’s official Worktree feature is available on macOS and Windows: https://blog.github.com/changelog/2026-06-26-github-desktop-3-6-worktrees-and-deeper-copilot-integration/.

**Real-world consequence**

On macOS, Candidate creation may succeed but pressing **Open Candidate folder** will normally fail with `FileNotFoundError` unless `xdg-open` has been separately installed. The Candidate remains on disk and can still be located through Git tooling/Desktop.

**Recommended corrective direction**

Use `open` on `sys.platform == "darwin"`, `xdg-open` on Linux, and `os.startfile` on Windows. If macOS is explicitly outside the product support scope, document that boundary and avoid implying macOS UI support through the Candidate root helper.

**Reproducibility:** Code path confirmed; native macOS execution NOT RUN in this audit. This is not a Windows acceptance blocker.

### OBS-01 — The Bridge integration and Owner application path have not been qualified

**Severity:** OBSERVATION  
**Classification:** Missing evidence, not a demonstrated product defect  
**Location:** `tests/test_candidate_integration.py`; `tests/test_linked_worktree_support.py`; `apply_patch.py:185-283`; `apply_patch.py:288-480`

**Observed behavior**

The integration tests import `bridge`, and the linked-worktree tests import both `bridge` and `bridge.git_directory()`. The ZIP intentionally does not include the patched `bridge.py`/`app.py`; it supplies source transformation functions in `apply_patch.py`.

**Evidence**

In this audit, both integration modules failed during import with `ModuleNotFoundError: No module named 'bridge'`. Full discovery executed all 11 Candidate helper tests successfully but reported two module import errors. The verification report itself states that Bridge integration, Tk, Python 3.12 and Windows qualifications were not run.

**Real-world consequence**

The central acceptance criterion remains unproven: a normal user has not yet been shown to capture from `main`, generate a Mission, apply it through the actual Tkinter UI, open the Candidate in GitHub Desktop, and commit it through the existing Owner workflow while the original checkout remains unchanged.

**Recommended corrective direction**

Apply the patch to a disposable checkout of the exact baseline, run the full suite on Python 3.12, then run the Windows operational/GitHub Desktop qualification and the Tk Candidate test. The Desktop test should verify that the externally created linked Worktree appears in the Current Worktree dropdown and that a local Candidate commit can be made without changing the original main worktree. Do not push or publish as part of this qualification.

**Reproducibility:** Missing evidence confirmed; product behavior NOT VERIFIED.

### OBS-02 — Recovery after process restart is not surfaced by Bridge’s UI

**Severity:** OBSERVATION  
**Classification:** Usability/recovery limitation  
**Location:** `apply_patch.py:288-480`; `candidate_worktree.py:169-186`

**Observed behavior**

Candidate provenance/status is persisted in `candidate.json`, but the patched Tkinter app stores the currently returned Candidate path in in-memory `self.candidate_path`. No UI path is added to enumerate/reopen prior Candidate sidecars after the app restarts or after another repository is selected.

**Expected behavior**

A retained Candidate remains discoverable after restart. GitHub Desktop’s Worktree dropdown should help locate registered worktrees, but Bridge itself does not surface the persisted Candidate status/record again.

**Consequence and scope**

This does not prevent the normal successful flow, and the Git Worktree remains registered and inspectable through GitHub Desktop. It does make Bridge-level recovery/status orientation less direct after an interrupted session. It should not become a blocker unless unattended/restart recovery is part of the product acceptance scope.

**Recommended direction**

Consider a small “show/reopen existing Candidate” affordance only if Owner recovery experience requires it. Do not add a large Candidate manager without demonstrated need.

**Reproducibility:** Static behavior confirmed; restart scenario not executed in the actual GUI.

## 5. Git Safety Assessment

### What the implementation does correctly by inspection

For a `main`/`master` source branch, the intended path is:

1. Verify the selected checkout against the Mission’s Protocol 3 identity (`repo`, `origin`, `branch`, exact `head`).
2. Require a clean source checkout and verify index-backed file bytes.
3. Verify the source branch ref still points to the captured HEAD.
4. Refuse Candidate roots inside the repository or Bridge installation.
5. Allocate a UUID Candidate directory and `bridge/candidate/<id>` branch.
6. Create the linked Worktree with `git worktree add --no-track -b` and without force flags.
7. Verify source branch/HEAD, raw index bytes and tracked files after creation; verify Candidate files/index, common Git directory and Worktree registration.
8. Validate Candidate provenance before calling the existing Apply engine against the Candidate path.
9. Verify the original checkout identity, index and tracked files again after the Candidate Apply.
10. Keep successful Candidate changes uncommitted for Owner inspection.

The candidate helper also refuses active hooks in its explicit hook list, rejects tracked external content filters before the checkout operation, and refuses cleanup if the Candidate is dirty or contains ignored files. The `bridge.py` transform adds `.git` pointer resolution for linked Worktrees and moves recovery state to each Worktree’s private Git directory.

### Safety conclusion

**The isolation strategy is sound in principle for a clean, named `main`/`master` checkout when the Git commands and integration path behave as intended.** A linked Worktree is an appropriate native Git primitive: it creates a separate working directory and branch while retaining the original worktree on its source branch.

The original checkout is protected by explicit checks rather than by branch-name permission alone. There is no automatic `checkout`, `stash`, `reset`, `commit`, `push` or `merge` in the Candidate helper. The Candidate branch remains local and uncommitted.

### Limits of the safety conclusion

- The original checkout is required to be clean; the design does not attempt to preserve a dirty main worktree by stashing or relocating changes. This is a valid conservative policy.
- The source verification covers branch, HEAD, index entries/raw index bytes and tracked file bytes. It does not fingerprint all ignored data in the source worktree. The Candidate is placed elsewhere and the Worktree creation operation should not need to modify those files, but this is not an exhaustive hash-based proof of every ignored path.
- The hook/filter protections are code-level controls, but the complete patched Bridge integration has not run.
- The sidecar failure path is not retry-safe until FND-01 is fixed.
- The installer preflight has the FND-02 fsmonitor side-effect.
- Concurrent external Git operations and editors remain outside the app’s stated pause-while-working assumption, as in the existing Bridge workflow.

## 6. End-to-End Workflow Assessment

| Transition | Implemented in proposed patch | Test present | Executed in this audit | Operationally verified |
|---|---|---|---|---|
| Snapshot from `main`/`master` | Yes; existing Snapshot path plus linked-worktree metadata handling | Yes, integration fixtures | No | No |
| Mission generation | Yes; main/master rejection removed from `mission()` | Yes, integration fixtures | No | No |
| Mission identity validation | Yes; Protocol 3 identity and base hashes retained | Existing + new integration tests | No | No |
| Candidate Worktree creation | Yes | Yes, 11 helper tests | Yes, 11/11 | Helper only |
| Candidate provenance validation | Yes | Yes, integration tests | No | No |
| Mission Apply in Candidate | Yes; recursive reuse of existing Apply engine | Yes, integration/failure tests | No | No |
| Source checkout post-Apply verification | Yes, explicit checks | Yes, integration tests | No | No |
| Candidate status/sidecar update | Yes | Success-path test only | Success-path only; failure retry independently fails | Partial |
| Candidate folder button | Yes | Conditional Tk test | No | No |
| GitHub Desktop Worktree selection | Documented dependency on Desktop 3.6+ | Desktop helper qualification creates Candidate but does not automate actual Desktop UI | No | No |
| Owner Candidate commit | Existing GitHub Desktop process is retained; Bridge does not commit | No direct UI/commit integration test for Candidate in the supplied qualification | No | No |
| PR/publication | Remains Owner-controlled | Outside patch scope | Not attempted | Not applicable |

GitHub’s official documentation confirms that Desktop 3.6 adds Worktree support and that Desktop exposes a Worktree dropdown for linked worktrees. The official guide says the dropdown appears once a repository has at least one linked Worktree and allows switching between main and linked Worktrees:

- https://blog.github.com/changelog/2026-06-26-github-desktop-3-6-worktrees-and-deeper-copilot-integration/
- https://docs.github.com/en/desktop/making-changes-in-a-branch/managing-worktrees-in-github-desktop

This supports the selected UX dependency. It does not prove that this particular externally created Candidate is discovered/refreshed correctly in the actual Windows application; that remains an integration test.

## 7. Regression and Compatibility Assessment

### Positive compatibility properties

- Protocol 3 remains unchanged; no alternate Snapshot/Mission contract is introduced.
- The source branch and exact source HEAD remain explicit in the existing identity fields.
- The existing Apply engine is reused for Candidate application rather than duplicated.
- Ordinary branches remain on the previous direct Apply route.
- The linked-worktree `.git` pointer case and per-worktree recovery directory are explicitly addressed.
- The operational release inventory and delivery qualification are updated to include `candidate_worktree.py`.
- The Owner-controlled commit/push/PR/publication boundary is preserved in the code and documentation.

### Compatibility items still open

- Project runtime constraint is Python `>=3.12,<3.13`; only Python 3.13.5 was available here.
- No Windows execution was possible.
- No GitHub Desktop binary was available for the new qualification.
- The new helper was exercised on Git 2.47.3 only. The new `git worktree list --porcelain -z`, `rev-parse --absolute-git-dir` and linked-worktree metadata behavior have not been qualified against the exact bundled Git binary.
- The product patch updates the app opener for Candidate folders using `xdg-open` on all non-Windows systems; this is not native macOS behavior (FND-03).
- `apply_patch.py` is pinned to the exact baseline HEAD. This is intentional, but a repository at a later or different commit cannot use this installer without a new patch anchored to that baseline.
- The installer is separate from the product runtime and does not use the Bridge’s Git executable fallback. Its `run_git()` calls `git` from PATH; environments that have only GitHub Desktop’s bundled Git may not be able to run the installer without a standalone `git` executable. The patch README’s manual preflight commands also assume a `git` command is available.

## 8. Test Evidence

### Audit host

- OS: Linux (`os.name == "posix"`)
- Python: `3.13.5`
- Git: `2.47.3`
- `python3.12`: not installed
- `uv`: installed, but Python 3.12 was not available locally
- GitHub network access from the container: unavailable (`Could not resolve host: github.com`)
- Windows / GitHub Desktop: unavailable

### Commands and exact results

| Command / probe | Result | Scope |
|---|---|---|
| `unzip -t LLM-Bridge-Native-Main-Support-v0.1.0-CANDIDATE.zip` | PASS | ZIP structural integrity |
| `sha256sum ...zip` vs supplied checksum file | PASS | Exact SHA-256 match |
| `python -m unittest tests.test_candidate_worktree -v` | PASS — 11 tests | Candidate helper with real temporary Git repositories |
| `python -m py_compile apply_patch.py candidate_worktree.py tests/*.py` | PASS | Syntax only, Python 3.13.5 |
| `python -m unittest tests.test_candidate_integration -v` | ImportError: `No module named 'bridge'` | Cannot execute without patched Bridge checkout |
| `python -m unittest tests.test_linked_worktree_support -v` | ImportError: `No module named 'bridge'` | Cannot execute without patched Bridge checkout |
| `python -m unittest discover -s tests -v` | 11 passed, 2 module import errors | Package-only discovery; integration modules require `bridge.py` |
| Sidecar update failure/retry probe | Reproduced `PermissionError`, stale `.tmp`, then `FileExistsError` on retry | Confirmed FND-01 |
| Git `core.fsmonitor` hook probe | Configured marker-writing hook executed by `git status` | Confirmed FND-02 behavior |
| Exact patched Bridge test suite on Python 3.12 | NOT RUN | Required runtime absent and patched checkout not supplied locally |
| Tkinter Candidate UI test | NOT RUN | Patched app not installed; no qualified GUI display |
| Windows/GitHub Desktop qualification | NOT RUN | No Windows/Desktop runtime |

### Interpretation

The 11 helper tests are genuine execution evidence for `candidate_worktree.py`, not mocks of the Git Worktree operations. They do not establish that the production Bridge integrates with the helper correctly. Syntax compilation proves only that the supplied files parse under Python 3.13.5; it does not prove Python 3.12 runtime behavior, Tkinter behavior, package build correctness, or Windows filesystem semantics.

The two import errors are expected from the source-patch package boundary, not evidence of a product logic failure. They nevertheless mean that the required integration evidence is missing.

## 9. Required Corrections

### Mandatory before acceptance

1. **Fix FND-01:** make Candidate sidecar writes retry-safe after any failed temporary-file write/flush/fsync/replace. Add failure-injection and retry tests.
2. **Fix FND-02:** disable or safely reject configured `core.fsmonitor` for every installer preflight Git command. Add a regression test proving no fsmonitor command is launched.
3. **Apply the patch to an isolated checkout of the exact baseline** and execute the full existing and new test suites on Python 3.12.
4. **Run Windows operational qualification using the actual GitHub Desktop-bundled Git** and the built operational ZIP; include linked Worktree creation, Candidate Apply, source checkout/index preservation and failure recovery.
5. **Run the actual Tk Candidate test** and verify the Candidate folder control is enabled, points to the correct path and opens the Candidate. In GitHub Desktop, verify that the externally created Worktree appears in the Worktree dropdown, select it, inspect the changes and make a local Candidate commit. Do not push or publish during qualification.

### Important improvements

- Test source checkout changes occurring between Candidate creation and Apply, including branch-head movement and index changes.
- Add explicit failure/retry tests for Candidate creation cleanup and `discard_candidate()` when Worktree removal succeeds but branch deletion fails.
- Test each hook in `ACTIVE_HOOKS`, not only `post-checkout`.
- Verify staged and untracked dirty-source states on the Candidate-specific path, in addition to the inherited ordinary-branch dirty tests.
- Confirm the exact minimum Git version required by the new Worktree and metadata commands; document or enforce it if it exceeds existing support.

### Optional improvements

- Add a small way to rediscover an existing Candidate after Bridge restarts, if Owner testing shows that the Desktop Worktree list and persisted sidecar are not sufficient.
- Use the native macOS `open` command for Candidate folders if macOS remains a supported platform.
- Improve Candidate lifecycle status reporting for cleanup failures that leave a branch/sidecar but no Worktree folder.

Do not add automatic Candidate commits, pushes, merges, PRs, releases or a new approval system. Those would conflict with the existing Owner-controlled publication boundary and are not needed to satisfy this feature.

## 10. Final Recommendation

**Recommendation: RETURN TO ENGINEERING FOR CORRECTIONS.**

Do not redesign the architecture. The use of a linked Worktree is appropriate, and the helper-level tests provide useful real-Git evidence. Fix the two demonstrated defects, then apply and qualify the patch against the exact v0.4.4 baseline.

Once the full Python 3.12 suite, Windows operational ZIP qualification and actual Tkinter/GitHub Desktop Candidate review pass, the candidate can proceed through the existing Owner-controlled integration process as the basis for v0.4.5.

**Current acceptance state: NOT ACCEPTED / NOT YET PROVEN.**  
**No files in the supplied package or GitHub repository were modified. No branch, commit, push, PR, merge or release was created during this audit.**

---

## Appendix A — Key source locations

| File | Relevant lines | Purpose |
|---|---:|---|
| `candidate_worktree.py` | 34-42 | Per-user Candidate root |
| `candidate_worktree.py` | 67-76 | Active hook checks |
| `candidate_worktree.py` | 98-105 | Sidecar atomic-write implementation; FND-01 |
| `candidate_worktree.py` | 108-260 | Candidate creation and failure retention |
| `candidate_worktree.py` | 264-315 | Candidate provenance validation |
| `candidate_worktree.py` | 318-325 | Sidecar status update; FND-01 |
| `candidate_worktree.py` | 327-357 | Candidate cleanup |
| `apply_patch.py` | 22-39 | Installer Git wrapper; FND-02 |
| `apply_patch.py` | 60-111 | `.git` directory/file-pointer resolution |
| `apply_patch.py` | 142-150 | Remove main/master Mission-generation rejection |
| `apply_patch.py` | 185-283 | Main/master Candidate Apply routing |
| `apply_patch.py` | 288-480 | Tkinter UI integration; FND-03 |
| `apply_patch.py` | 484-551 | Packaging and release qualification inventory |
| `apply_patch.py` | 554-595 | GitHub Desktop Git qualification extension |
| `tests/test_candidate_worktree.py` | 94-280 | Real-Git helper lifecycle tests |
| `tests/test_candidate_integration.py` | 16-217 | Bridge-level acceptance tests; not executed |
| `tests/test_linked_worktree_support.py` | 9-51 | Linked `.git` pointer and private recovery tests; not executed |

## Appendix B — External technical references

- GitHub Desktop 3.6 Worktree support (official changelog): https://blog.github.com/changelog/2026-06-26-github-desktop-3-6-worktrees-and-deeper-copilot-integration/
- GitHub Desktop Worktree management guide: https://docs.github.com/en/desktop/making-changes-in-a-branch/managing-worktrees-in-github-desktop
- Git `core.fsmonitor` configuration: https://git-scm.com/docs/git-config
- Git fsmonitor hook documentation: https://git-scm.com/docs/githooks