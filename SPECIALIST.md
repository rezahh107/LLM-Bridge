# Offline specialist workflow

This guide is for the classic packages. Work on a branch `stage/<Stage-ID>` uses the stricter [stage packages](https://github.com/rezahh107/LLM-Bridge/blob/main/docs/STAGES.md) instead.

You need Python 3.12 and Git in your sandbox. Extract the Owner's specialist ZIP into a fresh folder. It contains `snapshot.zip`, this guide, the stable `bridge.py` and its controlled Git adapter `git_runtime.py`. Keep the snapshot and generated missions inside the authorized exchange.

1. Unpack into a fresh directory. This checks paths, metadata and the complete byte inventory. Keep the generated `work.bridge-base` receipt beside Work. Mission generation requires a completed unpack of the same snapshot. Use a new directory after an interrupted unpack.

   ```sh
   python bridge.py unpack snapshot.zip work
   ```

2. Start with `work/AGENTS.md` and `work/README.md` when present. Follow the repository's verification instructions, edit files directly in `work`, and preserve the original ZIP. Read the task and applicable decisions from the Owner alongside the tracked guidance. Locate the project's verification command and compatibility constraints before editing. If an omitted decision changes the intended result, ask about that decision. Keep an independent list of intended additions, changes and deletions.
3. Generate a mission in a directory outside `work`.

   ```sh
   python bridge.py mission snapshot.zip work "Fix the documented workflow" mission.zip
   ```

   Repeat `--delete PATH` for every intentional deletion. If Bridge reports unexplained missing files, restore them from the snapshot before generating a mission. If Bridge finds a new cache-like file outside the repository's ignore rules, it lists the unresolved paths and stops. Repeat `--include PATH` for an intended file and `--skip PATH` for a disposable one, or remove disposable files from Work. Neither option overrides repository ignore rules. Send changes to ignore rules separately before additions newly permitted by those changes.

4. Compare the added, modified, deleted and skipped paths to your independent list of intended changes. Reopen the generated ZIP and check it before sending. Return `mission.zip` and your engineering/test results. `next-base.zip` predicts the exact file bytes after apply. Begin the next round from a fresh captured snapshot after the Owner commits.

## Protocol 3

A Snapshot is a ZIP with UTF-8 `snapshot.json` and regular files at `files/<repo-relative path>`. The JSON has `version: 3`, `repo` (checkout folder name), `origin` (the network URL of the Owner's `origin` remote, or an empty string when Bridge cannot record exactly one; return it unchanged), `head` (full commit OID), `branch` and `hashes` (the complete path-to-SHA-256 mapping). The optional field `unpushed: true` says that `head` was not the last known state of the branch on `origin`, according to the local remote-tracking reference of the Owner's computer. It is a hint and no live check: `origin` was not asked. Its absence does not prove that `origin` has the commit now.

A Mission is a ZIP with UTF-8 `manifest.json` and payloads under `files/`. The JSON has the same version and identity fields, a nonempty `commit` message, `base` (equal to the entire Snapshot hash map), and a nonempty `changes` array. The engine accepts the UTF-8 BOM used by v0.4.

| Change | Fields beyond `path` and `op` | Payload |
| --- | --- | --- |
| `A` | `new_sha256` | New bytes |
| `M` | `sha256`, `new_sha256` | New bytes |
| `D` | `sha256` | None |

Hash exact bytes, including CRLF and binary data. The generator reports repository-ignored files and disposable files you explicitly skipped. Only ignore rules from transferred repository content participate on the specialist side. Owner-side local and global ignore rules still protect the destination. Additions in a cache-like directory that already contains tracked files are eligible unless ignored. Use a dedicated branch and ordinary relative file paths compatible with Windows. Split case-only renames and file/directory changes into separately captured rounds with an intermediate path. File permissions are outside Protocol 3. Invoke new scripts through their interpreter when executable mode matters.

Git checkout attributes can change the representation after a commit and fresh checkout. Bridge reports permitted line-ending normalization, rejects changes that Git would erase, and blocks affected files that require external content filters or other unverified transformations. Use the fresh snapshot after commit for the next round.
