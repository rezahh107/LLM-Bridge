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
- **Handoff is not acceptance.** A marker alone changes no state. `OWNER_OWNED` needs the activated directory. The [Final Engineering Mission Errata](../contracts/final-engineering-mission-errata.md) then fix the order: the Handoff Receipt first, the Post-Activation Verification second. The receipt holds the digests of the Expected Tree, the Working Tree and the metadata, and the outcome of the verification **before** activation. The later check has its own journal record, so a receipt never stands for a check that failed. The older order in the transition table of Contract Errata §4.1 is superseded by the later accepted text.
- **An allowlist decides what may be used.** Only `OWNER_OWNED` and `OWNER_ACTIVE` make a Patch Candidate a source or offer a commit. `patch_candidate.require_consumable` decides from the managed path, the journal and the recorded directory identity, not from a branch name. Opening a folder for review stays possible in every state.
- **One changing operation per repository.** `bridge.mutation_lock` uses an operating system lock in the Git common directory, so linked worktrees share it. The lock file also records the running Git process. After a crash, the next operation starts only when the whole process tree of that record has proven to have ended. A review or an idle window holds no lock.
- **`references_sha256` is evidence, not a guard.** Errata §2.2 asks for a recorded initial metadata snapshot and names no comparison of all references. The Owner may fetch and tag at any time, so a difference is not a conflict. The Candidate's own branch and worktree registration are compared.
- **A fetch is not Owner activity.** GitHub Desktop fetches by itself. Remote branches and tags therefore do not turn `OWNER_OWNED` into `OWNER_ACTIVE`; a new or moved branch, a stash or a published Candidate branch does.
- **The changed set is exact.** `verification.compute_expected_tree` rejects a changed path that is not declared and a declared path that does not change.
- **A removed Candidate folder is not an error.** The Owner may remove a Mission Candidate with `git worktree remove`. The registry has no state for that and gets no new one. Recovery only reports that the folder is absent, and only if its parent directory is still the recorded one. Another object at the same place still stops.
- **Recovery belongs to the recorded repository.** The path of a repository does not identify it. `source_snapshot.hold_repository` keeps the recorded Git common directory open from the identity check to the last journal record, for the lock, every reference read and the Git change. The [race boundary record](../audits/linux-filesystem-race-boundaries.md) describes both platforms and the remaining limits.
- **No automatic destruction.** Bridge deletes no branch, worktree, Candidate directory, pin or bundle after the first possible Git change.
- **Sync keeps its approved trust boundary** and its direct Git route. It now also holds the repository lock, records its Git processes there and requires Git 2.40.0.
- **Protocol 3 is unchanged.** Only the generator and Apply now accept `main` and `master`, and an unusable `origin` is recorded as an empty string. v0.4.4 rejects such a package, and it does not apply a mission for `main` or `master`. This was checked by running both versions against each other.

## 4. Phase 1 issues

| Issue | Status | Where |
| --- | --- | --- |
| ISS-pr10-008, ISS-pr10-019 | IMPLEMENTED | Durable Git-mutation leases and refusal of volatile storage: `candidate_registry.py`, `filesystem.py` |
| ISS-pr10-009 | IMPLEMENTED | Process supervision and proven process-tree drain: `linux_runtime.py`, `windows_runtime.py` |
| ISS-pr10-012 | IMPLEMENTED | Rejection of `core.fsmonitor`, exact read-only configuration queries and bounded NTFS stream enumeration: `git_runtime.py`, `filesystem.py` |
| ISS-pr10-005 | RESOLVED | An internal audit ID of PR #10. The Owner supplied its definition on PR #11: this file, the qualification matrix and the traceability matrix must match the actual code and evidence. They were compared at `b5c2a84` and updated with the changes after it. |
| NS-09 | RESOLVED | `scripts/release_package.py` reads Git only through the `release-read` profile. `tests/test_release.py` proves it. |

## 5. Known limits

- The five audit findings are [dispositioned individually](../audits/fnd-10-to-fnd-14.md) as MITIGATED, with their limits.
- The GitHub Desktop check uses the published version 4.0.1 in a disposable profile on a hosted Windows runner. The Owner's own installation, other Desktop versions, a GitHub sign-in and publishing are not covered.
- If a process dies in the middle of writing one journal or registry record, the unfinished file stays and that Candidate or Source snapshot can only be reviewed. Recover Candidates then keeps naming it. The Owner's repository is not affected, and a new Candidate can be prepared.
- If Git is ended while it removes a pin, its own `.lock` file can stay next to the reference. Recovery then stays incomplete until that file is removed.
- A Patch Candidate stops at ignored Owner files, except known caches.
- After an interruption on Windows, the name of a Job Object can be gone before its processes have ended. Bridge then looks for processes that could still belong to it. If one cannot be excluded, the repository stays busy until that process ends or Windows restarts. An unrelated process can cause this too.
- The repository lock coordinates Bridge operations only. Git, GitHub Desktop, editors and v0.4.4 do not know it.
- CI does not publish the verified ZIP as an artifact. The Release workflow builds it again from the same commit and compares the download.
- Candidate state needs NTFS, ext4, XFS or Btrfs. Only NTFS and ext4 are exercised.
