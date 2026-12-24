# Changelog

Changes are recorded by release version. Only confirmed project changes belong here; unpublished work is not a release.

## [0.4.5] — prepared for release

- Apply missions on `main` and `master` without changing the checkout: Bridge prepares a **Mission Candidate**, a linked worktree on its own branch. The file transaction refuses a protected branch at the point of change. Other branches keep direct Apply.
- Add **Prepare Patch Candidate**: an independent repository with the finished changes on the exact baseline commit, handed to GitHub Desktop for review and commit. A network `origin` is optional.
- Add **Open Candidate folder** and **Recover Candidates**. Recovery continues only from complete records, otherwise it asks for review and keeps every file. Bridge never commits, pushes, merges or deletes a Candidate.
- Missions can now be built for `main` and `master`. Capture also accepts a repository without a usable `origin`. The Protocol 3 format is unchanged.
- Remove files only relative to their checked parent folder. Before this change, a parent folder swapped for a link at the last moment could redirect a deletion outside the repository.
- Run every Git operation except Sync through a controlled runtime that requires Git 2.40.0 or newer. Candidate operations also prove that every process they started has ended, with a Job Object on Windows and a child subreaper on Linux.
- Candidates need NTFS on Windows, or ext4, XFS or Btrfs on Linux.
- CI now fails on unexpected skipped tests and operates the window of the real GitHub Desktop.

## [0.4.4] — prepared for release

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
