# Offline specialist workflow

You need Python 3.12+ and Git in your sandbox. Use the supplied stable `bridge.py` beside the Snapshot ZIP. The original GitHub repository is unnecessary. The snapshot can contain private information. Keep it and generated missions inside the authorized exchange.

1. Unpack into a fresh directory. This checks archive paths, metadata and the complete byte inventory.

   ```sh
   python bridge.py unpack snapshot.zip work
   ```

2. Start with `work/AGENTS.md` and `work/README.md` when present. Follow the repository's verification instructions, edit files directly in `work`, and preserve the original ZIP. The Owner provides the intended change and any current decisions separately.
3. Generate a mission in a directory outside `work`.

   ```sh
   python bridge.py mission snapshot.zip work "Fix the documented workflow" mission.zip
   ```

4. Review the added, modified, deleted and skipped paths. Return `mission.zip` and your engineering/test results. `next-base.zip` predicts the exact file bytes after apply. Begin the next round from a fresh captured snapshot after the Owner commits.

## Protocol 3

A Snapshot is a ZIP with UTF-8 `snapshot.json` and regular files at `files/<repo-relative path>`. The JSON has `version: 3`, `repo` (checkout folder name), `origin`, `head` (full commit OID), `branch` and `hashes` (the complete path-to-SHA-256 mapping).

A Mission is a ZIP with UTF-8 `manifest.json` and payloads under `files/`. The JSON has the same version and identity fields, a nonempty `commit` message, `base` (equal to the entire Snapshot hash map), and a nonempty `changes` array. The engine accepts the UTF-8 BOM used by v0.4.

| Change | Fields beyond `path` and `op` | Payload |
| --- | --- | --- |
| `A` | `new_sha256` | New bytes |
| `M` | `sha256`, `new_sha256` | New bytes |
| `D` | `sha256` | None |

Hash exact bytes, including CRLF and binary data. The generator ignores new repository-ignored files and new cache files, while comparing every existing tracked file. Additions in a cache-like directory that already contains tracked files are eligible unless ignored. Use a dedicated branch and ordinary relative file paths compatible with Windows. Split case-only renames and file/directory changes into separately captured rounds with an intermediate path. File permissions are outside Protocol 3. Invoke new scripts through their interpreter when executable mode matters.

Git clean filters and checkout attributes can affect bytes after commit or checkout. Use a fresh snapshot for the next round and investigate any difference before generating another mission.
