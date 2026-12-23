# LLM Bridge v0.4.5

LLM Bridge transfers a clean Git checkout to a specialist without GitHub access. The specialist returns a Protocol 3 mission ZIP and Bridge applies its verified file changes locally. You review and commit those changes in GitHub Desktop.

## Windows setup

1. Use the supplied `LLM-Bridge-v<version>-Windows.zip` or download that asset from [GitHub Releases](https://github.com/rezahh107/LLM-Bridge/releases) once published. In Explorer, right-click the operational ZIP and choose **Extract All**. The accompanying `SHA256SUMS.txt` checks the ZIP's SHA-256.
2. Keep the extracted copy in a separate folder, for example `Documents\Bridge-v0.4.5`. Keep your development checkout elsewhere, for example `Documents\GitHub\LLM-Bridge`. Leave the stable folder in place while developing the next version in the checkout.
3. Install [GitHub Desktop](https://desktop.github.com/) if needed. If uv is already installed, continue to step 4. Otherwise, open the [official uv downloads](https://github.com/astral-sh/uv/releases/latest) and download `uv-x86_64-pc-windows-msvc.zip` for standard 64-bit Windows or `uv-aarch64-pc-windows-msvc.zip` for Windows on ARM. Extract it and copy `uv.exe` next to `Launch.cmd`. You can leave the other uv files in the download folder.
4. Double-click **Launch.cmd** in the extracted folder. The first launch may download Python 3.12 and create `.venv` in the stable folder. Keep the launcher and Python files together. Open `SOURCE.txt` in the operational ZIP to see its source commit.

## Run a round

1. In GitHub Desktop, switch to a dedicated mission branch with a commit and an `origin` remote. Commit or otherwise preserve your existing changes before using Bridge.
2. In Bridge, choose **Select repository**, optionally **Sync repository**, then **Capture for specialist**. Save the ZIP outside the repository. Review the tracked files before sharing. Send the one ZIP with the change you want and any relevant decisions or acceptance criteria. The ZIP contains the snapshot with tracked project guidance, the standalone tool and its [specialist instructions](SPECIALIST.md).
3. Select **Apply mission** and choose the returned ZIP. Leave editors and other Git operations paused while Bridge works. When Bridge reports success, review the actual changes in GitHub Desktop. **Copy commit message** copies the suggested text for GitHub Desktop. **Copy result** copies the operation, base identity, changed paths and warnings for your specialist.
4. Commit the reviewed result in GitHub Desktop and push when appropriate. For the next round, capture a fresh snapshot after the commit. Share relevant test results and decisions with the specialist.

## Repository sync

**Sync repository** fetches the active branch's configured remote upstream without opening GitHub Desktop. It is optional and independent of Capture. A clean branch that is only behind is advanced by fast-forward; an up-to-date, ahead or diverged branch is left unchanged. Uncommitted changes block the local update, not Fetch. A missing upstream, pending recovery, unsupported checkout or network/credential failure is reported. Configure credentials and upstream using your normal Git tools. Sync never pushes, resets, rebases, stashes or resolves conflicts. Ignored local files are protected against incoming collisions. Case-only renames and file/directory transitions are conservatively blocked by Sync; use your normal Git workflow for these transitions. Keep other Git operations and editors paused during Sync; an interrupted or unconfirmed update needs inspection before retrying. Capture a fresh snapshot after a successful update. Sync reports the configured upstream remote and branch; Capture still records origin as the Protocol 3 identity. Sync does not override configured SSH commands or signature verification. Credential helpers and SSH configuration are trusted Git facilities; prompts may require normal Git tools and a timeout is possible. Sync stops before Fetch if a relevant executable Git hook is configured, and before checkout if external content filters or changes to effective conversion attributes on existing retained files are detected. These restrictions apply only to Sync, not ordinary Git operations. Built-in conversions on new files (such as CRLF and working-tree encoding) are supported when the resulting checkout verifies. Git must support check-attr --source for local advancement; otherwise Sync stops without advancing HEAD. Remote tracking updates may occur even when checkout advancement is blocked. A remote rewind rejected by Git is not necessarily a network error.

## Operation results

- **Rejected** means validation stopped before changing repository files. A wrong origin, changed branch, newer commit or different file bytes require the correct checkout or a fresh snapshot and mission. A dirty checkout requires preserving your changes before retrying.
- **Applied** means Bridge checked the actual bytes, deletions and new files. Bridge checks how Git will record the affected content and reports permitted line-ending normalization. When continuation is **Ready**, review the result in GitHub Desktop and run the project's own checks before committing or executing specialist code.
- **Rolled back** means Bridge verified original tracked bytes and a clean Git state after a failed apply.
- **Partial** means restoration could not be verified. Leave the checkout and its private backup in place. Copy the report to your specialist before committing or retrying. Bridge blocks capture and apply while recovery is unverified.
- **Could not confirm the result** means Bridge could not establish the outcome. Keep the checkout and send **Copy result** before retrying. Diagnostic details include the operation and relevant error codes and locations in Bridge.
- **Cleanup pending** means the result was verified and the active recovery slot still needs cleanup. Close other tools using the repository, then retry Capture in Bridge before committing. Once Capture reports uncommitted changes, review and commit the applied changes and capture again.
- **Review required** means recovery could not be verified or Bridge could not record its verification. Keep the checkout and its private backup and share the report before committing or retrying. Bridge withholds the suggested commit message while continuation is blocked.

The Apply CLI returns exit code 0 for an applied result with continuation ready and 6 for an applied result with continuation blocked. Rollback and partial operation keep their existing exit codes 5 and 4.

Send an ignore-rule change in its own mission before sending additions that need the rule change. Changed files requiring an external Git content filter or a non-line-ending transformation are outside the verified local workflow. A raw-only edit that Git would erase during staging is rejected.

Bridge supports ordinary local checkouts on filesystems that support hard links, including NTFS. It rejects symlinks, junctions, submodules, special index flags and Windows path aliases. Each exchange package is limited to 256 MiB uncompressed, 50,000 data entries and 16 MiB of metadata. Bridge serializes its own apply operations and rechecks Git and filesystem state during apply. Keep external writers paused. Sudden termination, power loss and a process actively racing filesystem operations fall outside verified rollback.

## Verification

Run the same real-Git test suite locally and in CI.

```sh
uv run --locked python -m unittest discover -s tests -v
```

Each CI job builds and verifies the operational ZIP against its commit, then completes two rounds using the independently extracted Handoff tool and actual Git commits. The Windows job exercises Sync (including worker-start failure, dirty rejection and fast-forward), Capture, Apply and Clipboard in the unpacked Tk interface with controlled file selection, checks the launcher with uv-managed Python, and uses GitHub Desktop's Git binary with standalone Git absent from PATH. Explorer interaction and real collaboration remain Owner acceptance activities.
