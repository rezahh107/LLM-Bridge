# Changelog

Changes are recorded by release version. Only confirmed project changes belong here; unpublished work is not a release.

## [0.5.0] — published on 2026-12-27

- Add **stage branches** with Protocol 3 Extended: Stage Missions with a reproducible ZIP and an APPLY-KEY, canonical Stage Snapshots, a durable record per stage and an identity check of every HEAD. Classic packages are unchanged.
- Refuse a stage mission before any change if its name, key, bytes, manifest, branch, base, order, paths or ignore rules do not fit. A key without a review cannot change CI files.
- Report `RECOVERY_REQUIRED` with exact steps if a failed stage mission could not be rolled back. **Recover Candidates** now also closes an interrupted Direct Apply after it has proven that every file is at HEAD again.
- Add **Run Exchange**: a bounded list of named operations in a ZIP or pasted JSON. Steps can use earlier results, a failure stops only dependent steps, and every step with an effect needs the Owner's permission.
- Build a Candidate commit of a stage mission without the checkout, push it without force and confirm it by reading `origin`. Create a Draft pull request with the GitHub CLI and read it back. Bridge never merges, tags or releases.
- Add **Check Snapshot**, which reads Snapshot ZIPs and unpacked folders.
- Mark a classic Snapshot as `unpushed` if this computer knows of no push of its commit. Bridge does not ask `origin` for it.
- Look for credentials in every uncompressed part of a Snapshot and in the whole history of a Git bundle. Refuse a stage mission whose manifest looks like it contains one.
- Replace the CI matrix with one reusable platform workflow and one result per run, `ci-result/2`. The Release workflow now requires the newest complete result of the exact commit and the same package bytes that CI tested.
- The test runner now rejects unknown, missing and contradictory results and every test process that did not end normally.

## [0.6.0] — unreleased

### User-facing changes
- Reorganize the native Tkinter window into a clearer two-tab workflow, with a persistent purpose and repository context area, branch-state guidance, and concise result summaries.
- Add an offline English/Persian Quick Guide and include it in the operational Windows ZIP.
- Make repository actions branch-aware: detached HEAD remains inspectable, while operations that require a named branch are unavailable until one is selected.

### Recovery and Exchange integrity
- Scope recovery locks to the affected repository and retain unverified recovery state across application restarts; only complete, job-correlated recovery evidence can release the lock.
- Add durable write-ahead records for uncertain external and remote Exchange effects, stable target identities across clones/worktrees, and explicit reconciliation before a potentially duplicate retry.
- Strengthen fail-closed handling for malformed worker results, uncertain mutations, stale job results, and synchronous worker-start failures.

### Git reliability
- Isolate Git system attributes from the controlled runtime and prevent host-level attributes from silently changing Bridge's byte interpretation.
- Detect tracked working-tree CRLF bytes that differ from LF index blobs even when Git's status/stat cache appears clean; distinguish line-ending-only diagnostics from actual path/index content discrepancies.
- Expand regression coverage for CRLF handling, stat-cache masking, attribute portability, UI state transitions, recovery, external effects, and packaged delivery.


## [0.4.5] — merged on 2026-12-26, no GitHub Release

- Apply missions on `main` and `master` without changing the checkout: Bridge prepares a **Mission Candidate**, a linked worktree on its own branch. The file transaction refuses a protected branch at the point of change. Other branches keep direct Apply.
- Add **Prepare Patch Candidate**: an independent repository with the finished changes on the exact baseline commit, handed to GitHub Desktop for review and commit. A network `origin` is optional.
- Add **Open Candidate folder** and **Recover Candidates**. Recovery continues only from complete records, otherwise it asks for review and keeps every file. It handles each Candidate on its own, removes proven leftover references, closes a verified Direct Apply and reports an incomplete run. Bridge never commits, pushes, merges or deletes a Candidate.
- Missions can now be built for `main` and `master`. Capture also accepts a repository without a usable `origin`. The Protocol 3 format is unchanged, but v0.4.4 rejects a package with an empty `origin` and does not apply a mission for `main` or `master`.
- Allow only one changing operation per repository at a time, across linked worktrees, and report **busy** otherwise. A new operation also waits for Git processes that an interrupted one left behind. Open only one Bridge window.
- Refuse a Patch Candidate that was not handed over as a source for Capture, Apply, Sync or another Candidate, and offer no commit message for it.
- Read a mission file only once, so the checked bytes are exactly the bytes that a Candidate stores and applies. A file that is replaced meanwhile has no effect.
- Recover a leftover reference and an interrupted Mission Candidate only in the repository that was recorded. Another repository that took its place, such as a new clone, is reported and never changed.
- Finish the pending cleanup of a Mission Candidate with **Recover Candidates**, and do not report a finished Candidate that the Owner removed as incomplete.
- Record the Expected Tree, the Working Tree, the metadata and the verification result in the handoff receipt.
- Write, remove and clean up files only relative to their checked parent folder. Before this change, a parent folder swapped for a link at the last moment could redirect a deletion outside the repository.
- Refuse Candidate storage on mapped network drives, optical drives and RAM disks.
- Run every Git operation except Sync through a controlled runtime. Bridge now requires Git 2.40.0 or newer, also for Sync. Candidate operations also prove that every process they started has ended, with a Job Object on Windows and a child subreaper on Linux.
- Candidates need NTFS on Windows, or ext4, XFS or Btrfs on Linux.
- CI now fails on unexpected skipped tests and operates the window of the real GitHub Desktop.

## [0.4.4] — 2026-12-20

- Add optional **Sync repository**: fetch the active branch's configured upstream and advance a clean, behind-only checkout by fast-forward, without opening GitHub Desktop.
- Preserve local commits, uncommitted changes and ignored files; report ahead/diverged branches, missing upstream, fetch failures and unconfirmed results. No push, reset, rebase or automatic conflict resolution.
- Protect checkout transitions against unsupported path changes, external filters, changed conversion policies and relevant Git hooks; retain configured SSH and signature verification.
- Recover the interface when a worker fails to start; strengthen encoding and operational GUI qualification, including Sync and subsequent exchange rounds.
- Retain Protocol 3, Capture, Apply, Recovery and the existing release workflow.

## [0.4.3] — 2026-12-19

First stable Windows distribution candidate after the D01–D10 foundation and D10-F01/D10-F03 corrections.

- Protocol 3 snapshot, unpack, mission, apply, recovery and subsequent snapshot workflow retained.
- Tkinter Owner interface and Windows `Launch.cmd` retained.
- GitHub Desktop Git fallback and diagnostic safeguards retained.
- Official operational ZIP release path, version consistency checks, SHA-256 integrity record and last-mile download comparison added to the release system.

The first public release is not established by this changelog entry alone; check GitHub Releases and the successful publication run.
