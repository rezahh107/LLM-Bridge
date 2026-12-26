# General exchange

A specialist can ask for a short list of named operations. The request is an `Exchange.zip` or one JSON text that you paste. It is data: there are no shell commands, scripts, free URLs or headers.

Choose **Run Exchange**, paste the text or choose the ZIP. Bridge asks separately about every step that commits, pushes or writes to GitHub. Its window shows what the step changes and every argument in full, and names values that will only come from an earlier step. Then it saves the answer as a new ZIP outside the repository.

Command line: `bridge.py exchange <request.zip or request.json> <folder> --repo <repo> --allow <step>`. `--allow` gives the permission in advance, without a window. The exit code is 0 only if every step succeeded and the answer was saved, otherwise 6.

## Request

```json
{
  "schema": "llm-bridge-exchange/1",
  "exchange_id": "X-17",
  "stage_id": "ABC-STG-001",
  "mission_id": "M2",
  "rev": 1,
  "payload": {"notes.txt": {"text": "or use base64"}},
  "requests": [
    {"id": "status", "op": "git.inspect", "args": {"what": "status"}},
    {"id": "ci", "op": "github.observe", "args": {"commit": {"$ref": "status.output.head"}}}
  ]
}
```

In a ZIP, `manifest.json` has the fields before `payload`, `requests.json` has the list, and files are in `payload/`. In pasted JSON, each payload file has exactly one of `text` and `base64`. Fields that are absent appear as `MISSING` in the answer.

A step can use the output of an earlier step with `{"$ref": "step.output.name"}`, or wait for it with `"needs": ["step"]`. A request has at most 32 steps. Bridge checks the whole request before the first step runs.

## Operations

| Operation | Arguments | Result |
| --- | --- | --- |
| `bridge.describe` | | Version, operations, limits, state of the GitHub CLI |
| `context.capture` | | The Snapshot of the repository in `payload/` |
| `git.inspect` | `what`: `status`, `log` (`count`, `to`), `changes` (`from`, `to`), `commit` (`to`) | State, history, changed paths, or one patch in `payload/` |
| `git.bundle` | `since` (optional) | A Git bundle of the committed history |
| `git.candidate` * | `mission` (a file in `payload/`), `key` | One [Candidate commit](STAGES.md#candidate-commit) |
| `git.push` * | `stage_id`, `source`: `candidate` (default) or `branch` | The commit that `origin` reports afterwards |
| `github.read` | `what`: `repository`, `branch`, `commit`, `pull_request`, `pull_requests`, `protection`; `name` | What GitHub reports now |
| `github.download` | `run_id` | The validated [CI result](CI.md) of one run |
| `github.write` * | `what`: `pull_request`; `stage_id`, `title`, `body`, `base` | A Draft pull request, read back from GitHub |
| `github.observe` | `commit`; `what`: `ci_result` (default), `runs`, `checks`; `branch` | CI evidence of one commit |
| `github.manual` | `action`: `merge`, `release`, `protection`, `delete_branch`, `sign_in` | The step that only you take |

\* Needs your permission each time.

`pushed` in the status and `unpushed` in a classic Snapshot come from the local reference of `origin`. They are no live check. `git.push` and `github.read` ask.

## Answer

The ZIP has `manifest.json`, `requests.json`, `results.json`, `START-HERE.md` and `payload/`. Each step has one status:

| Status | Meaning |
| --- | --- |
| `OK` | Done and confirmed |
| `FAILED` | Not done. The error says why. |
| `SKIPPED` | Not run, because a step that it needs did not succeed |
| `NOT_AUTHORIZED` | Not run, because you did not allow it |
| `UNKNOWN` | An effect could not be read back. Look at `origin` or GitHub before any retry. |
| `OWNER_ACTION` | Only you can take this step |

The whole exchange is `OK` only if every step is. Otherwise it is `PARTIAL`, `FAILED` or `OWNER_ACTION`. A failed step does not stop steps that do not need it.

The complete ZIP appears in one step, or not at all. If it cannot be saved, for example on a full disk, Bridge shows every result instead, because the steps have already run.

Lines in reports that start with `TO:`, `PACKET:` or an `@name` are quoted with `> `, so that a pasted report addresses nobody.

## GitHub

Bridge uses the [GitHub CLI](https://cli.github.com) with your own sign-in. Install it and run `gh auth login` once. The other functions of Bridge do not need it. Bridge never sees or stores a token.

If your plan does not support Draft pull requests, and GitHub says exactly that, Bridge creates a normal pull request with the title prefix `WIP:` and tells you. The permission window says so before you decide. Any other refusal is reported as such. Branch protection is `unknown` if your account may not read it.

An open pull request counts as existing only if it joins the same two branches. If GitHub does not answer a request, Bridge looks for a new pull request, also a closed one, and never sends the request again. If it finds none, the status is `UNKNOWN`, because the request may still arrive.

Lists are read completely. If a list has 1000 entries or more, the step fails instead of showing a part.

## Limits

- No part of an answer may look like it contains a common credential, otherwise its step fails. This includes the metadata of a Snapshot, and every commit message and earlier version of a file in a bundle. Bridge cannot recognize every secret.
- Bridge never merges, tags, releases, deletes a branch or changes settings.
