# Implementation Status — LLM-Bridge v0.4.5

This record separates committed source from executed checks. Results, commits and CI runs are only in the [qualification matrix](../verification/qualification-matrix.md). The [traceability matrix](../verification/traceability-matrix.md) links each requirement to its code and its tests.

## 1. Source identity

- Repository: `rezahh107/LLM-Bridge`
- Approved baseline: `78cf41866b11bb9d18804b8e66c988fcbd6241a5` (v0.4.4), tree `1972065bfbc2d7508744a21e8f5d470d626d6056`
- Phase 1: [PR #10](https://github.com/rezahh107/LLM-Bridge/pull/10), merged as `3fd555637174b29c74d5f3a7a3f1755427907254`
- Phase 2: [PR #11](https://github.com/rezahh107/LLM-Bridge/pull/11), branch `feat/v0.4.5-phase2-candidate-lifecycle-release`

The earlier version of this file described source snapshot `a9eee1b` of Phase 1. It is preserved in the Git history.

## 2. Work packages

The letters are those of the approved Engineering Mission. The Phase 2 assignment calls the filesystem work E and the registry work H.

| WP | Content | Source | Status |
| --- | --- | --- | --- |
| A | Git Runtime, exact profiles, Git 2.40.0 minimum | `git_runtime.py` | IMPLEMENTED |
| B | Source qualification, pin, bundle and recovery | `source_snapshot.py`, `journal_store.py` | IMPLEMENTED |
| C | Mission Candidate as a linked worktree; routing of `main` and `master` | `mission_candidate.py`, `candidate_registry.py`, `bridge.py` | IMPLEMENTED |
| D | Patch Candidate as a standalone repository | `patch_candidate.py` | IMPLEMENTED |
| E | Canonical Patch Candidate state registry and recovery | `patch_candidate.py`, `journal_store.py` | IMPLEMENTED |
| F | Phase-aware Git metadata inventory | `git_metadata.py` | IMPLEMENTED |
| G | Expected Tree in a separate object store | `verification.py` | IMPLEMENTED |
| H | Filesystem and platform safety | `filesystem.py`, `bridge.remove_entry` | IMPLEMENTED |
| I | Process completion: Job Object and Linux child subreaper | `windows_runtime.py`, `linux_runtime.py` | IMPLEMENTED |
| J | Owner interface and command line | `app.py`, `bridge.py` | IMPLEMENTED |
| K | Explicit runtime manifest and Handoff contents | `scripts/release_package.py`, `bridge.capture_handoff` | IMPLEMENTED |
| L | Regression and qualification suites | `tests/`, `.github/workflows/verify.yml` | IMPLEMENTED |

`IMPLEMENTED` does not mean qualified.

## 3. Decisions that the contracts require

- **Two state machines.** The Mission Candidate uses `CandidateRegistry`. The Patch Candidate has its own states and transitions. They share only the neutral, append-only `JournalStore`.
- **Protection at the mutation boundary.** `bridge.require_mutable_checkout` runs inside the one tracked-file transaction. A switch to `main` during Direct Apply is stopped there too.
- **Handoff is not acceptance.** A marker alone changes no state. `OWNER_OWNED` needs the activated directory, and the receipt needs a second complete check after that.
- **No automatic destruction.** Bridge deletes no branch, worktree, Candidate directory, pin or bundle after the first possible Git change.
- **Sync is unchanged.** It keeps its approved trust boundary and its direct Git route.
- **Protocol 3 is unchanged.** Only the generator and Apply now accept `main` and `master`, and an unusable `origin` is recorded as an empty string.

## 4. Phase 1 issues

| Issue | Status | Where |
| --- | --- | --- |
| ISS-pr10-008, ISS-pr10-019 | IMPLEMENTED | Durable Git-mutation leases and refusal of volatile storage: `candidate_registry.py`, `filesystem.py` |
| ISS-pr10-009 | IMPLEMENTED | Process supervision and proven process-tree drain: `linux_runtime.py`, `windows_runtime.py` |
| ISS-pr10-012 | IMPLEMENTED | Rejection of `core.fsmonitor`, exact read-only configuration queries and bounded NTFS stream enumeration: `git_runtime.py`, `filesystem.py` |
| ISS-pr10-005 | OPEN — DEFINITION MISSING | No text of this issue exists in the repository or in PR #10. The outdated `NOT RUN` and `NOT MIGRATED` entries of the three status documents are corrected, but this record cannot confirm that this is what the issue asks for. |
| NS-09 | RESOLVED | `scripts/release_package.py` reads Git only through the `release-read` profile. `tests/test_release.py` proves it. |

## 5. Known limits

- The five audit findings are [dispositioned individually](../audits/fnd-10-to-fnd-14.md) as MITIGATED, with their limits.
- The GitHub Desktop check uses the published version 4.0.1 in a disposable profile on a hosted Windows runner. The Owner's own installation, other Desktop versions, a GitHub sign-in and publishing are not covered.
- A Patch Candidate stops at ignored Owner files, except known caches.
- Candidate state needs NTFS, ext4, XFS or Btrfs. Only NTFS and ext4 are exercised.
