# LLM Bridge v0.4.5

## What's new

- **Work from `main`.** Applying a mission on `main` or `master` no longer needs a branch first. Bridge leaves your checkout as it is and prepares a **Mission Candidate**: a separate folder with the finished changes on its own branch. On other branches, Apply works as before.
- **Prepare Patch Candidate** creates an independent repository with the finished changes and asks GitHub Desktop to open it. You review and commit there. It also works without a network remote.
- **Recover Candidates** handles an interruption. Bridge continues only where its records prove that this is safe. Otherwise it asks for a review and keeps every file.
- Bridge never commits, pushes, merges or deletes a Candidate.
- Deletions stay inside the repository, even if another program swaps a folder for a link at the last moment.
- Protocol 3 is unchanged. Earlier Snapshots and Missions remain valid.

## Before you update

- Bridge needs Git 2.40.0 or newer. The Git inside current GitHub Desktop versions is new enough.
- Candidates need an NTFS drive on Windows, or ext4, XFS or Btrfs on Linux.
- Preparing a Patch Candidate stops if the repository has ignored local files other than known caches.
- Keep editors and other Git tools paused while Bridge works. An edit in the exact moment of a direct Apply can still be lost. A Candidate avoids this.

## Windows package

Download `LLM-Bridge-v0.4.5-Windows.zip` and verify it using `SHA256SUMS.txt`. Extract it separately from your development checkout and double-click `Launch.cmd`. See README.md for uv and Git requirements, Candidates, Sync limitations and the Owner workflow.

Open `SOURCE.txt` to identify the exact source commit. The packaged tool, Snapshot and instructions are delivered together when you capture for a specialist.
