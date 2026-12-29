# LLM Bridge v0.6.0

LLM Bridge transfers a clean Git checkout to a specialist without GitHub access. The specialist returns a Protocol 3 mission ZIP. Bridge applies its verified file changes locally, or prepares them in a separate Candidate folder. You review and commit those changes in GitHub Desktop.

## Windows setup

1. Use the supplied `LLM-Bridge-v<version>-Windows.zip`, or download the same asset if it is listed in [GitHub Releases](https://github.com/rezahh107/LLM-Bridge/releases). In Explorer, right-click the operational ZIP and choose **Extract All**. The accompanying `SHA256SUMS.txt` checks the ZIP's SHA-256.
2. Keep the extracted copy in a separate folder, for example `Documents\Bridge-v0.6.0`. Keep your development checkout elsewhere, for example `Documents\GitHub\LLM-Bridge`. Leave the stable folder in place while developing the next version in the checkout.
3. Install [GitHub Desktop](https://desktop.github.com/) if needed. It contains the Git that Bridge can use. Bridge needs Git 2.40.0 or newer. If uv is already installed, continue to step 4. Otherwise, open the [official uv downloads](https://github.com/astral-sh/uv/releases/latest) and download `uv-x86_64-pc-windows-msvc.zip` for standard 64-bit Windows or `uv-aarch64-pc-windows-msvc.zip` for Windows on ARM. Extract it and copy `uv.exe` next to `Launch.cmd`. You can leave the other uv files in the download folder.
4. Double-click **Launch.cmd** in the extracted folder. The first launch may download Python 3.12 and create `.venv` in the stable folder. Keep the launcher and Python files together. Open `SOURCE.txt` in the operational ZIP to see its source commit.

## Run a round

1. In GitHub Desktop, open a repository with at least one commit, on any branch. Commit or otherwise preserve your existing changes before using Bridge.
2. In Bridge, choose **Select repository**, optionally **Sync repository**, then **Capture for specialist**. Save the ZIP outside the repository. Review the tracked files before sharing. Send the one ZIP with the change you want and any relevant decisions or acceptance criteria. The ZIP contains the snapshot with tracked project guidance, the standalone tool and its [specialist instructions](SPECIALIST.md).
3. Select **Apply mission** and choose the returned ZIP. On `main` or `master`, Bridge leaves your checkout unchanged and prepares a [Mission Candidate](#candidates). On any other branch, it changes your checkout directly. Leave editors and other Git operations paused while Bridge works. When Bridge reports success, review the actual changes in GitHub Desktop. **Copy commit message** copies the suggested text for GitHub Desktop. **Copy result** copies the operation, base identity, changed paths and warnings for your specialist.
4. Commit the reviewed result in GitHub Desktop and push when appropriate. For the next round, capture a fresh snapshot after the commit. Share relevant test results and decisions with the specialist.

## The window

The window keeps a purpose line, **Quick Guide (60s)** and the repository bar with its branch status above two tabs. The branch is read when you select a repository, after each operation and when you press **Refresh**. It is not a live view of changes that you make in GitHub Desktop. **Main Workflow** holds **Capture for specialist** and **Apply mission**, and shows **Recover Candidates** as soon as a result needs recovery. **More Tools & Recovery** holds **Prepare Patch Candidate**, **Run Exchange**, **Check Snapshot** and **Recover Candidates**, each with its impact. Every result starts with a two-line summary above the technical report. **Copy result** copies only the technical report. A repository on a detached HEAD can be read and refreshed, but Sync, Capture, Apply, Prepare Patch Candidate and branch-dependent Exchange steps need a branch. After a Partial, Review required, Recovery required or unconfirmed result from a local repository action (Apply or Sync), those actions and repository steps of **Run Exchange** stay locked for that repository—including across restarts while an unverified recovery slot remains on disk—until **Recover Candidates** reports a complete recovery of the same repository. Unconfirmed external or remote Exchange steps (`github.write`, `git.push`, `git.candidate`) are protected by a write-ahead `in_flight` journal written to Bridge's private state folder *before* the step starts (using stable GitHub repository or remote identities across clones, and the shared Git common directory for local stage refs). On restart, leftover `in_flight` records become `UNKNOWN` and block repeating that target without locking your local checkout; inspect GitHub or `origin` and use **Reconcile external effects** before retrying (**Recover Candidates** does not reconcile GitHub PRs or remote pushes). Another repository, **Refresh** or a report cannot release a lock, and read-only actions never lock a repository. A pending cleanup locks nothing; retry Capture or choose **Recover Candidates**. `QUICK_GUIDE.html` is the offline guide in English and Persian. It works from the extracted folder without a network.

## Stage branches

On a branch `stage/<Stage-ID>`, such as `stage/ABC-STG-001`, the same two buttons use a stricter form of Protocol 3. **Capture for specialist** needs the pushed branch and writes `<Stage-ID>_SNAP_<commit>.zip` to a folder. **Apply mission** asks for the APPLY-KEY that belongs to exactly this ZIP. The next Snapshot says whether your commit is exactly the reviewed mission, an unchanged merge of `main`, a restored earlier state, or something else. Bridge refuses outdated missions and missions for another stage.

**Check Snapshot** reads a Snapshot ZIP, or `snapshot.json` in an unpacked folder, without changing anything. The [stage documentation](https://github.com/rezahh107/LLM-Bridge/blob/main/docs/STAGES.md) has the format, all messages and the command line.

## Run an exchange

**Run Exchange** takes a pasted JSON request or an Exchange ZIP with a short list of named operations, for example reading the Git status, capturing or observing CI. Bridge asks before every step that commits, pushes or creates a Draft pull request, and saves the answer as a new ZIP. Steps for GitHub need the [GitHub CLI](https://cli.github.com) and one `gh auth login`. See the [exchange documentation](https://github.com/rezahh107/LLM-Bridge/blob/main/docs/EXCHANGE.md).

## Candidates

A Candidate is a separate folder with the finished changes. Your own checkout keeps its files, branch and index. Bridge never commits, pushes or merges a Candidate.

| | Mission Candidate | Patch Candidate |
| --- | --- | --- |
| Start it with | **Apply mission** on `main` or `master` | **Prepare Patch Candidate** on any branch |
| What you get | A linked worktree of your repository on a new branch `bridge/mission-candidate/<id>` | An independent repository on a new branch `bridge/patch-candidate/<id>` |
| Shared with your repository | Commits and branches | Nothing |
| Use it when | You want to continue in the same repository | You want a copy that later Git work in your repository cannot affect |

1. When Bridge reports the Candidate as ready, choose **Open Candidate folder**. For a Mission Candidate, this also records that you own it now. Bridge asks GitHub Desktop to open a Patch Candidate. If that does not happen, use **File → Add local repository** in GitHub Desktop with the reported folder.
2. Review the changes, commit them in GitHub Desktop and publish the branch if you want a pull request.
3. When you no longer need a Mission Candidate, remove it with `git worktree remove <folder>`. You can delete the folder of a Patch Candidate. Bridge never deletes either one.

After an interruption, select the repository and choose **Recover Candidates**. Bridge continues only where its records prove that this is safe. Otherwise it reports the Candidate for review and keeps every file. It handles each Candidate on its own, removes its temporary references that are proven to be left over, and finishes a verified Direct Apply in the selected repository. If one part cannot be recovered, the report says so and the other parts still run. A finished Candidate that you removed needs no recovery. Pause other Git tools in the repository until the result appears.

A Patch Candidate that was not handed to you, for example one that stopped as `QUARANTINED`, is for review only. You can open its folder, but Bridge offers no commit message and refuses to capture, apply, sync or build another Candidate from it.

A Patch Candidate stops if your repository contains ignored local files other than known caches, because the independent copy would not contain them. A repository without a network `origin` also works. Then the Patch Candidate has no remote, and Bridge says so. Bridge keeps Candidates and its records in `%LOCALAPPDATA%\LLM-Bridge` on Windows and in `~/.local/state/llm-bridge` on Linux. Candidates need NTFS on Windows, or ext4, XFS or Btrfs on Linux.

The same operations exist on the command line: `bridge.py patch-candidate <repo> <mission.zip>`, `bridge.py open-candidate <id>` and `bridge.py recover-candidates [<repo>]`.

## Repository sync

**Sync repository** fetches the active branch's configured remote upstream without opening GitHub Desktop. It is optional and independent of Capture. A clean branch that is only behind is advanced by fast-forward; an up-to-date, ahead or diverged branch is left unchanged. Uncommitted changes block the local update, not Fetch. Sync needs Git 2.40.0 or later. A missing upstream, pending recovery, unsupported checkout or network/credential failure is reported. Configure credentials and upstream using your normal Git tools. Sync never pushes, resets, rebases, stashes or resolves conflicts. Ignored local files are protected against incoming collisions. Case-only renames and file/directory transitions are conservatively blocked by Sync; use your normal Git workflow for these transitions. Keep other Git operations and editors paused during Sync; an interrupted or unconfirmed update needs inspection before retrying. Capture a fresh snapshot after a successful update. Sync reports the configured upstream remote and branch; Capture still records origin as the Protocol 3 identity. Sync does not override configured SSH commands or signature verification. Credential helpers and SSH configuration are trusted Git facilities; prompts may require normal Git tools and a timeout is possible. Sync stops before Fetch if a relevant executable Git hook is configured, and before checkout if external content filters or changes to effective conversion attributes on existing retained files are detected. These restrictions apply only to Sync, not ordinary Git operations. Built-in conversions on new files (such as CRLF and working-tree encoding) are supported when the resulting checkout verifies. Git must support check-attr --source for local advancement; otherwise Sync stops without advancing HEAD. Remote tracking updates may occur even when checkout advancement is blocked. A remote rewind rejected by Git is not necessarily a network error.

## Operation results

- **Busy** means another Bridge operation is changing the same repository, or a Git process of an interrupted operation is still running. Nothing was changed. Wait until it has finished and try again. If the message stays although no Bridge operation is open, restart the computer. Linked worktrees of one repository count as the same repository; other repositories are not affected.
- **Bridge is already open** means one window is already running. Use that window.
- **Rejected** means validation stopped before changing repository files. A wrong origin, changed branch, newer commit or different file bytes require the correct checkout or a fresh snapshot and mission. A dirty checkout requires preserving your changes before retrying.
- **Applied** means Bridge checked the actual bytes, deletions and new files. Bridge checks how Git will record the affected content and reports permitted line-ending normalization. When continuation is **Ready**, review the result in GitHub Desktop and run the project's own checks before committing or executing specialist code.
- **Rolled back** means Bridge verified original tracked bytes and a clean Git state after a failed apply.
- **Recovery required** means the same as Partial for a stage mission. Follow the steps in the message.
- **Partial** means restoration could not be verified. Leave the checkout and its private backup in place. Copy the report to your specialist before committing or retrying. Bridge blocks capture and apply while recovery is unverified.
- **Could not confirm the result** means Bridge could not establish the outcome. Keep the checkout and send **Copy result** before retrying. Diagnostic details include the operation and relevant error codes and locations in Bridge.
- **Cleanup pending** means the result was verified and the active recovery slot still needs cleanup. Close other tools using the repository, then retry Capture in Bridge before committing. Once Capture reports uncommitted changes, review and commit the applied changes and capture again. For a Mission Candidate, choose **Recover Candidates** instead. It finishes the cleanup and then shows the suggested commit message.
- **Review required** means recovery could not be verified or Bridge could not record its verification. Keep the checkout and its private backup and share the report before committing or retrying. Bridge withholds the suggested commit message while continuation is blocked.

The Apply CLI returns exit code 0 for an applied result with continuation ready and 6 for an applied result with continuation blocked. `patch-candidate` returns 0 for a completed handoff and 6 for a handoff that needs review. `recover-candidates` returns 6 if a part could not be recovered. A busy repository returns 3 like other rejections. Rollback and partial operation keep their existing exit codes 5 and 4.

Send an ignore-rule change in its own mission before sending additions that need the rule change. Changed files requiring an external Git content filter or a non-line-ending transformation are outside the verified local workflow. A raw-only edit that Git would erase during staging is rejected.

Bridge supports ordinary local checkouts on filesystems that support hard links, including NTFS. It rejects symlinks, junctions, submodules, special index flags and Windows path aliases. Each exchange package is limited to 256 MiB uncompressed, 50,000 data entries and 16 MiB of metadata. Bridge runs one changing operation per repository at a time and rechecks Git and filesystem state during apply. For this it keeps the small file `llm-bridge.lock` in the Git directory. Other programs do not know this lock, so keep external writers paused. Sudden termination, power loss and a process actively racing filesystem operations fall outside verified rollback.

## Go back to v0.4.5

v0.4.5 opens and applies the classic packages of v0.5.0. It does not know Stage packages, the APPLY-KEY or exchanges. Finish an applied stage mission first: commit it, or discard it in GitHub Desktop. Leave `llm-bridge/` in the Git directory in place. It holds the stage records, and v0.4.5 ignores it. If you delete it, Bridge forgets which missions were applied. `refs/bridge/stage/…` keeps Candidate commits. You can delete these references after you pushed the commits.

## Go back to v0.4.4

v0.4.4 does not know Candidates or the lock. Do not run both versions on one repository at the same time.

1. Close Bridge. In the newer version, choose **Recover Candidates** for each repository until nothing is unfinished.
2. Commit the work in each Candidate that you want to keep. Commits of a Mission Candidate are in your repository. Commits of a Patch Candidate exist only in its own folder until you push or fetch them.
3. Capture again before you exchange with v0.4.4. It cannot open a newer Snapshot or Mission of a repository without a usable network `origin`, and it does not apply a mission for `main` or `master`.

Leaving everything in place is safe, because v0.4.4 ignores it. To clean up:

| Data | How to remove it | If you delete it blindly |
| --- | --- | --- |
| Mission Candidate folder, and its entry in the Git directory of your repository | `git worktree remove <folder>` in your repository. It refuses to discard uncommitted files. The branch stays until you delete it. | Uncommitted changes are lost. A stale entry stays until `git worktree prune`. |
| Patch Candidate folder | Delete it after you pushed or fetched its commits. | Unpublished commits and changes are lost. |
| `%LOCALAPPDATA%\LLM-Bridge` on Windows, `~/.local/state/llm-bridge` on Linux | Delete it only after both rows above are done for every repository. It holds the folders of all Candidates and their records. | All Candidates of all repositories are lost, and none can be recovered. |
| `llm-bridge.lock` in the Git directory | Delete it when no Bridge operation runs. | During an operation, a second one could start. |
| `refs/bridge/pins/…` in your repository | **Recover Candidates** removes proven leftovers. | An unfinished Candidate can no longer be recovered. |
| `llm-bridge-recovery` in the Git directory | Never by hand. It holds the only backup of an unfinished Direct Apply. | The original files cannot be restored. |

## Verification

Run the same real-Git test suite locally and in CI.

```sh
uv run --locked python tests/run_suite.py
```

This runs every test in parallel and fails on any skip that does not belong to the other operating system, on any unknown or missing result, and on a test process that did not end normally.

Each push to `main` or a stage branch gives one CI result for both platforms, described in the [CI documentation](https://github.com/rezahh107/LLM-Bridge/blob/main/docs/CI.md). Each platform job builds and verifies the operational ZIP against its commit, then completes two rounds using the independently extracted Handoff tool and actual Git commits. The Windows job exercises Sync (including worker-start failure, dirty rejection and fast-forward), Capture, Apply and Clipboard in the unpacked Tk interface with controlled file selection, checks the launcher with uv-managed Python, uses GitHub Desktop's Git binary with standalone Git absent from PATH, runs the native NTFS and Job Object checks, and operates the window of a disposable GitHub Desktop: it receives a Patch Candidate from Bridge, checks the shown folder, branch and changes, and commits there. Both jobs run the Stage lifecycle and the two Candidate lifecycles from the operational ZIP, including process deaths. To check your own installed GitHub Desktop, run `python tests/qualify_github_desktop.py owner <extracted folder>`. Explorer interaction and real collaboration remain Owner acceptance activities.
