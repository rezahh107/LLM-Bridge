# LLM Bridge v0.4.5

## What's new

- **Work from `main`.** Applying a mission on `main` or `master` no longer needs a branch first. Bridge leaves your checkout as it is and prepares a **Mission Candidate**: a separate folder with the finished changes on its own branch. On other branches, Apply works as before.
- **Prepare Patch Candidate** creates an independent repository with the finished changes and asks GitHub Desktop to open it. You review and commit there. It also works without a network remote.
- **Recover Candidates** handles an interruption. Bridge continues only where its records prove that this is safe. Otherwise it asks for a review and keeps every file. A problem with one Candidate does not stop the others.
- Bridge changes a repository only with one operation at a time and reports **busy** otherwise. It also opens only one window.
- A Patch Candidate that was not handed to you is for review only. Bridge does not offer it for a commit or use it as a source.
- Bridge never commits, pushes, merges or deletes a Candidate.
- Writes, deletions and cleanup stay inside the repository, even if another program swaps a folder for a link at the last moment.
- Protocol 3 is unchanged. v0.4.5 accepts Snapshots and Missions from v0.4.4. The other direction has [two limits](#going-back-to-v044).

## Before you update

- Bridge needs Git 2.40.0 or newer, now also for Sync. The Git inside current GitHub Desktop versions is new enough.
- Candidates need an NTFS drive on Windows, or ext4, XFS or Btrfs on Linux.
- Preparing a Patch Candidate stops if the repository has ignored local files other than known caches.
- Keep editors and other Git tools paused while Bridge works. An edit in the exact moment of a direct Apply can still be lost. A Candidate avoids this.

## Going back to v0.4.4

v0.4.4 rejects two kinds of packages from v0.4.5. Both use the Protocol 3 format, but v0.4.4 has stricter rules:

- **No usable network `origin`.** v0.4.5 records an empty `origin`. v0.4.4 cannot open such a Snapshot or Mission.
- **A Mission for `main` or `master`.** v0.4.4 does not apply it.

Use v0.4.5 on both sides for these, or capture again with v0.4.4 on another branch of a repository with a network `origin`. Before you go back, read "Go back to v0.4.4" in README.md. It says which files v0.4.5 leaves and which of them you must not delete blindly.

## Windows package

Download `LLM-Bridge-v0.4.5-Windows.zip` and verify it using `SHA256SUMS.txt`. Extract it separately from your development checkout and double-click `Launch.cmd`. See README.md for uv and Git requirements, Candidates, Sync limitations and the Owner workflow.

Open `SOURCE.txt` to identify the exact source commit. The packaged tool, Snapshot and instructions are delivered together when you capture for a specialist.
