# LLM Bridge v0.4.1

LLM Bridge transfers a clean Git checkout to a specialist without GitHub access. The specialist returns a Protocol 3 mission ZIP and Bridge applies its verified file changes locally. You review and commit those changes in GitHub Desktop.

## Windows setup

1. Download the source ZIP for the delivered commit or the supplied `LLM-Bridge-v0.4.1.zip`. In Explorer, right-click the ZIP and choose **Extract All**.
2. Keep the extracted copy in a separate folder, for example `Documents\Bridge-v0.4.1`. Keep your development checkout elsewhere, for example `Documents\GitHub\LLM-Bridge`. Leave the stable folder in place while developing the next version in the checkout.
3. Install [GitHub Desktop](https://desktop.github.com/) if needed. If uv is already installed, continue to step 4. Otherwise, open the [official uv downloads](https://github.com/astral-sh/uv/releases/latest) and download `uv-x86_64-pc-windows-msvc.zip` for standard 64-bit Windows or `uv-aarch64-pc-windows-msvc.zip` for Windows on ARM. Extract it and copy `uv.exe` next to `Launch.cmd`. You can leave the other uv files in the download folder.
4. Double-click **Launch.cmd** in the extracted folder. The first launch may download Python 3.12 and create `.venv` in the stable folder. Keep the launcher and Python files together.

## Run a round

1. In GitHub Desktop, switch to a dedicated mission branch with a commit and an `origin` remote. Commit or otherwise preserve your existing changes before using Bridge.
2. In Bridge, choose **Select repository**, then **Capture snapshot**. Save the ZIP outside the repository. Review the tracked files and share the ZIP, `bridge.py`, [SPECIALIST.md](SPECIALIST.md), and the task with your specialist. The ZIP includes tracked documentation and test assets.
3. Select **Apply mission** and choose the returned ZIP. Leave editors and other Git operations paused while Bridge works. When Bridge reports success, review the actual changes in GitHub Desktop. **Copy result** copies the suggested commit message.
4. Commit the reviewed result in GitHub Desktop and push when appropriate. For the next round, capture a fresh snapshot after the commit. Share relevant test results and decisions with the specialist.

## Operation results

- **Rejected** means validation stopped before changing repository files. A wrong origin, changed branch, newer commit or different file bytes require the correct checkout or a fresh snapshot and mission. A dirty checkout requires preserving your changes before retrying.
- **Applied** means Bridge checked the actual resulting tracked-file bytes, deletions and new files. Review staged/unstaged changes and run the project's own checks before committing or executing specialist code.
- **Rolled back** means Bridge verified original tracked bytes and a clean Git state after a failed apply.
- **Partial** means restoration could not be verified. Preserve the checkout and the reported `.git/llm-bridge-recovery` directory and consult your specialist before retrying. The directory can contain private original files. A leftover recovery directory after forced exit requires the same care.

Bridge supports ordinary local checkouts on filesystems that support hard links, including NTFS. It rejects symlinks, junctions, submodules, special index flags and Windows path aliases. Each exchange package is limited to 256 MiB uncompressed, 50,000 data entries and 16 MiB of metadata. Bridge serializes its own apply operations and rechecks Git and filesystem state during apply. Keep external writers paused. Sudden termination, power loss and a process actively racing filesystem operations fall outside verified rollback.

## Verification

Run the same real-Git test suite locally and in CI.

```sh
uv run --locked python -m unittest discover -s tests -v
```

The Windows CI job also extracts a Git source archive to a separate directory and invokes the launcher to initialize and open Tk. Local and CI results qualify the exercised environments. Explorer interaction and the Owner's real workflow require an actual Owner-machine run.
