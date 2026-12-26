# LLM Bridge v0.5.0

These notes describe v0.5.0. GitHub Releases shows whether it is published. The last published version before it is v0.4.4, so these notes also name the changes of v0.4.5.

## What's new

- **Stage branches.** On `stage/<Stage-ID>`, Bridge applies a mission only together with the APPLY-KEY of its review. The next Snapshot says whether your commit is exactly that mission. See the [stage documentation](https://github.com/rezahh107/LLM-Bridge/blob/main/docs/STAGES.md).
- **Run Exchange.** Paste a JSON request or choose an Exchange ZIP. Bridge runs a short list of named operations and saves the answer. It asks before every step that commits, pushes or creates a Draft pull request. See the [exchange documentation](https://github.com/rezahh107/LLM-Bridge/blob/main/docs/EXCHANGE.md).
- **Check Snapshot** shows what a Snapshot ZIP or an unpacked Snapshot folder contains.
- **Clearer recovery.** After an interrupted apply, discard the changes in GitHub Desktop and choose **Recover Candidates**. Bridge checks every file before it continues.
- **One CI result per run.** A release needs the newest complete result of its exact commit, and the package must have the bytes that CI tested. See the [CI documentation](https://github.com/rezahh107/LLM-Bridge/blob/main/docs/CI.md).

Bridge still never merges, tags, releases or deletes a branch.

## New since v0.4.4, from v0.4.5

- Applying a mission on `main` or `master` leaves your checkout as it is and prepares a **Mission Candidate** in a separate folder.
- **Prepare Patch Candidate** creates an independent repository with the finished changes for GitHub Desktop.
- **Recover Candidates** continues only where Bridge's records prove that this is safe.
- Only one Bridge operation changes a repository at a time, and only one Bridge window opens.

## Before you update

- Bridge needs Git 2.40.0 or newer. The Git inside current GitHub Desktop versions is new enough.
- Steps for GitHub in an exchange need the GitHub CLI and one `gh auth login`. Nothing else needs it.
- A branch with a name such as `stage/ABC-STG-001` no longer accepts classic missions.
- Candidates need an NTFS drive on Windows, or ext4, XFS or Btrfs on Linux.
- Keep editors and other Git tools paused while Bridge works. An edit in the exact moment of a direct Apply can still be lost.

## Going back

v0.4.5 opens the classic packages of v0.5.0, but not Stage packages or exchanges. v0.4.4 also rejects packages without a network `origin` and missions for `main` or `master`. Read "Go back to v0.4.5" and "Go back to v0.4.4" in README.md before you delete any data of Bridge.

## Windows package

Download `LLM-Bridge-v0.5.0-Windows.zip` and verify it using `SHA256SUMS.txt`. Extract it separately from your development checkout and double-click `Launch.cmd`. See README.md for the requirements and the Owner workflow.

Open `SOURCE.txt` to identify the exact source commit.
