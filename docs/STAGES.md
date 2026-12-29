# Stage branches: Protocol 3 Extended

A stage is one reviewed line of work on the branch `stage/<Stage-ID>`, for example `stage/ABC-STG-001`. On such a branch, Bridge uses this profile. On every other branch it uses the [classic packages](../SPECIALIST.md), which are unchanged. Both use Protocol 3 (`version: 3`).

The packages of a stage never contain `START-HERE.md`, `requests.json`, `payload/` or `SPECIALIST.md`. Those belong to the [general exchange](EXCHANGE.md) or to the classic handoff.

## A round

1. Push the stage branch. Choose **Capture for specialist** and a folder. Bridge writes `<Stage-ID>_SNAP_<7 digits of HEAD>.zip`.
2. The specialist returns a Stage Mission ZIP. The reviewer returns its APPLY-KEY.
3. Choose **Apply mission**, select the ZIP and paste the key. Spaces, backticks and the prefix `APPLY-KEY:` around the key are ignored.
4. Review, commit and push. Capture again. The Snapshot says whether HEAD is exactly what the mission describes.

**Check Snapshot** reads a Snapshot ZIP, or `snapshot.json` in an unpacked folder, and shows its content.

Command line: `bridge.py stage-capture <repo> <folder>`, `bridge.py stage-mission <snapshot> <work> <M1> <r1> <folder>` and `bridge.py stage-apply <repo> <zip> <key>`.

## Stage Mission

| Item | Form |
| --- | --- |
| Stage-ID | `[A-Z0-9]+-STG-` and three digits, optionally with one letter |
| ZIP name | `<Stage-ID>_<M1>-r<1>_<7 digits of the base>.zip`; a browser suffix such as ` (1)` is accepted |
| APPLY-KEY | The ZIP name without `.zip`, then `_`, the first 12 digits of the ZIP's SHA-256, then `_APPROVED` or `_NOREVIEW` |

### What the APPLY-KEY proves

The key is a human workflow step. It binds a decision to the exact bytes of one ZIP, so that nobody applies the wrong or a changed mission by mistake.

It is **not** a signature and does not authenticate anybody. The hash is public arithmetic: whoever has the ZIP can compute the key and write `_APPROVED` after it. Bridge cannot know who did that. So `APPROVED` means "the key says that it was reviewed", also in `review` in a Snapshot. Take a key only from the reviewer directly, through a channel that you trust, and never from the message or author of the ZIP.

The ZIP has `manifest.json` and `files/<path>` for each added or modified file, and nothing else.

```json
{
  "version": 3,
  "stage_id": "ABC-STG-001",
  "mission": "M1",
  "rev": 1,
  "base_head": "<40 digits>",
  "changes": [
    {"path": "docs/new.md", "status": "A"},
    {"path": "src/main.py", "status": "M"},
    {"path": "old.txt", "status": "D"}
  ],
  "commit": "Optional commit message"
}
```

`rev` can also be the text `"r1"`. A rename is a `D` and an `A`. `stage-mission` writes reproducible bytes: sorted entries, a fixed time, mode 0644 and Deflate.

### What Bridge checks before it changes anything

A refusal is one line with a code. It leaves every file, the index and the stage record unchanged.

| Code | Meaning |
| --- | --- |
| `BAD_ZIP_NAME`, `BAD_APPLY_KEY`, `KEY_MISMATCH`, `MANIFEST_MISMATCH` | The name, the key and the manifest do not agree on stage, mission, revision and base. |
| `ZIP_HASH_MISMATCH` | The ZIP is not the one that the key names. |
| `ZIP_CONTENT_DIFFERS_FROM_MANIFEST`, `BAD_MANIFEST` | The ZIP has other files than the manifest, or an unknown status. |
| `BAD_PATH`, `DUPLICATE_PATH` | A path is unsafe or occurs twice, also in another letter case. One leading `./` is removed. |
| `WRONG_BRANCH`, `STAGE_RETIRED` | The checkout is not on exactly `stage/<Stage-ID>`, or a successor such as `ABC-STG-001B` exists. |
| `HEAD_MISMATCH` | HEAD is not the base of the mission. |
| `STALE_MISSION` | A newer mission is confirmed or was already applied. `M2-r1` follows `M1-r9`. |
| `ADDED_FILE_ALREADY_EXISTS`, `FILE_NOT_TRACKED`, `UNCHANGED_FILE_MARKED_M` | A status does not fit the base. A change of only CRLF and LF is no change. |
| `IGNORED_FILE` | Git's ignore rules exclude a new file, including nested rules and rules of the same mission. Tracked files are not affected. |
| `CI_FILES_NEED_APPROVAL` | A `NOREVIEW` key cannot change CI configuration. See below. |
| `CREDENTIAL_FOUND` | The manifest looks like it contains a credential. Its text would reach the commit and every later Snapshot. |

CI configuration means every file in `.github/workflows/`, `.github/actions/`, `ci/`, `.circleci/`, `.buildkite/` and `.woodpecker/`, and `.gitlab-ci.yml`, `azure-pipelines.yml`, `bitbucket-pipelines.yml`, `Jenkinsfile`, `.travis.yml`, `appveyor.yml`, `.appveyor.yml`, `.drone.yml` and `.woodpecker.yml`. The guard does **not** cover project files that CI runs, such as tests, build scripts or `pyproject.toml`. Any of them can change what a green result means, and Bridge cannot know them for each repository. So a green CI result does not replace a review.

The checkout must be clean. HEAD does not have to be the last confirmed HEAD: after a `MISMATCH`, a reviewer can accept the new HEAD by naming it as the next base.

If applying fails midway, Bridge restores the original files and reports `ROLLED_BACK`. If it cannot prove that, it reports `RECOVERY_REQUIRED` with the steps to take. **Recover Candidates** then closes the interrupted operation, but only after it has proven that every file is at HEAD again.

## Stage Snapshot

Capture needs a clean checkout whose HEAD is the pushed HEAD of the branch.

| Entry | Content |
| --- | --- |
| `snapshot.json` | The fields below |
| `last_applied/manifest.json` | The manifest of the last mission, if there is one |
| `files/<path>` | Every tracked text file. A file with a NUL in its first 8000 bytes is binary, as in Git. |

| Field | Content |
| --- | --- |
| `version`, `bridge_version`, `created_at` | `3`, the version of Bridge, the time with its zone |
| `repo`, `origin`, `branch`, `head`, `parent_heads` | The identity. A root commit has the parents `[]`. |
| `last_commit_changed_paths` | `[{"path", "status"}]`; `[]` for a merge |
| `last_commit_diff_hash` | `sha256:` and the hash of `git diff-tree --root -p --binary --no-ext-diff --no-textconv --full-index HEAD`; `null` for a merge |
| `last_applied` | `mission`, `rev`, `base_head`, `mission_zip_sha256`, `review`, or `null` |
| `identity_check` | `result`, `reason`, `commits_since_base`, `restored_to`, `eol_only` |
| `sync` | `{"overlap_paths": [...]}` for `SYNC_OK`, otherwise `null` |
| `hashes` | SHA-256 of every tracked file, including binary files |
| `binary_files` | `[{"path", "size"}]`; their bytes are not in the ZIP |

### Identity check

The first result that fits is used.

| Result | HEAD is |
| --- | --- |
| `BASELINE` | on the history of `origin/main`, and no mission was applied yet |
| (repeated) | the last confirmed HEAD; its result stays the same |
| `MATCH` | the mission base plus exactly the mission, without a merge. `eol_only` says that only line endings differ. |
| `SYNC_OK` | an unmodified merge of `origin/main` into the last confirmed HEAD |
| `RESTORED` | later commits that restore the content of an earlier confirmed HEAD, for example a revert |
| `MISMATCH` | anything else. The stage record stays unchanged. |

Bridge fetches `origin/main` for this check and nothing else. Without a connection, the reason says that the reference may be stale.

## Stage record

Bridge keeps one record per stage at `llm-bridge/<Stage-ID>.json` in the Git common directory, so all linked worktrees share it. It has the pending mission with its Expected Tree, and every confirmed HEAD. The highest confirmed mission never decreases, not even after a revert. Do not edit or delete the record. If Bridge cannot read it, it reports `STAGE_STATE_DAMAGED` and changes nothing.

The Expected Tree is computed with a temporary index. The index of the checkout is never used for it.

## Candidate commit

`git.candidate` in the [general exchange](EXCHANGE.md) builds the commit of a Stage Mission without the checkout. The same checks apply. The commit uses the Owner's Git name and email address, and `refs/bridge/stage/<Stage-ID>` keeps it. The stage record names this commit. Before it contacts `origin`, `git.push` checks the commit against the record. If they do not agree, for example after an interruption, it reports `CANDIDATE_NOT_RECORDED` or `CANDIDATE_MISMATCH` and pushes nothing. Build the Candidate again then. If the local stage branch got another commit after the Candidate was built, it reports `LOCAL_BRANCH_MOVED` and pushes nothing, because the branch and `origin` would diverge.

`git.push` pushes it to `stage/<Stage-ID>` without force. Only when `origin` reports that commit does Bridge update the same stage record. After a timeout it reads `origin` once and never pushes again by itself.

## Reading older Snapshots

The reader accepts three more layouts: files at the root instead of `files/`, one folder around everything, and an unpacked folder. It refuses a mixture, and it never takes a `snapshot.json` that belongs to the captured repository for its own.

A classic Snapshot of another branch has the extra field `unpushed: true` if HEAD is not what this computer last saw on that branch of `origin`. Bridge only compares its local remote-tracking reference `refs/remotes/origin/<branch>` and does not ask `origin`. So the field can be there although `origin` has the commit, and it can be absent although the branch was changed or deleted on `origin` since the last push or fetch. A Stage Snapshot does not have the field: its Capture reads the branch from `origin`.

## Limits

- Stages need a repository with SHA-1 commit identifiers and a remote named `origin` with the branch `main`.
- Bridge recognizes tokens of GitHub, AWS and Slack, JSON Web Tokens and private keys in every part of a Snapshot and in the files of a mission, and warns about them. An exchange refuses to send such a Snapshot. Passwords in a URL and forms such as `password=` are not recognized on purpose, because ordinary code and tests are full of them. Bridge cannot find every secret. Review a Snapshot before you share it.
- Portable line-ending rules belong in tracked `.gitattributes` (Git also honors repository-local `.git/info/attributes`, which is not versioned or transferred to other clones). If only `core.autocrlf` converts a file to CRLF in the working tree without a repository attribute rule, Bridge rejects the checkout during byte verification (even when Git's index stat cache makes `git status` appear clean) and reports the affected CRLF paths.
- The record is local. A new clone starts without it.
