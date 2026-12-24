# A-1 Runtime Foundation

**Status: IMPLEMENTED. Execution evidence is in the [qualification matrix](../verification/qualification-matrix.md).**

This record describes the first A-1 implementation on `feat/v0.4.5-hybrid-candidate-lifecycle`. Its `NOT RUN` entries belong to that snapshot. Process-tree containment, which it lists as outside its scope, was added later in `linux_runtime.py` and `windows_runtime.py`.

## Implemented source controls

### Git executable and process environment

- The Runtime rejects Git versions below **2.40.0** (required by the `git check-attr --source=` Sync preflight contract).
- Non-Sync Runtime operations receive a private per-Runtime `HOME`, `USERPROFILE`, `XDG_CONFIG_HOME`, and temporary directory.
- Child `PATH` is rebuilt from the selected Git executable directory, trusted adjacent Git-for-Windows runtime binaries when present, and Windows `System32`; the caller's general PATH is not inherited for these operations.
- Windows `HOMEDRIVE` and `HOMEPATH` are aligned with the controlled home.
- The process environment is assembled from an explicit allowlist. Repository-routing and Git configuration injection variables are not inherited. `GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR`, and `GIT_INDEX_FILE` are not accepted from the parent environment.
- `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL` points to the null device, terminal prompting is disabled, GCM interaction is disabled, and editor variables are noninteractive.
- The effective environment evidence stores hashes of the values actually passed to the child, including controlled overrides.
- The existing `sync-fetch` profile retains its selected HOME/PATH and SSH trust inputs. No Sync call site was migrated.

### Effective configuration and execution restrictions

- Each non-Sync operation audits configuration using the same child environment and `git config --no-includes --show-origin --show-scope --list`.
- Include and conditional-include directives are detected without loading their target files.
- Non-Sync repository configuration is rejected for external filters, external diff/text conversion commands, merge drivers, credential helpers, SSH command/askpass, hooks paths, external attributes files, worktree redirection, URL rewriting, protocol helper permissions, and remote helper selection.
- Runtime-owned command-scope overrides are authoritative over caller overrides:
  - empty private `core.hooksPath`
  - `core.attributesFile` set to the null device
  - `core.autocrlf=false`
  - `core.eol=lf`
  - `core.safecrlf=true`
  - `core.untrackedCache=false`
  - `core.fsmonitor=false`
  - noninteractive editors
  - `--no-pager`
- A caller cannot replace the Runtime-owned safety values with a later command-scope override.

### Attributes and driver preflight

Path-based hashing is constrained to the exact read-only `hash-object --stdin-paths` form or the exact `object-write` form and performs a `check-attr` preflight before hashing. Preflight paths must be normalized repository-relative paths; absolute, drive-qualified, backslash, empty, dot, and parent-traversal components are rejected. The preflight accepts only the explicitly supported `text`, `eol`, and `export-subst` attributes and rejects active `filter`, `working-tree-encoding`, `ident`, legacy `crlf`, `diff`, and `merge` attributes.

The Runtime exposes typed attribute preflight for planned worktrees. Apply builds a temporary attribute-only worktree from the planned `.gitattributes` files and checks the expected file set before creating the recovery slot or mutating repository files. Snapshot/Apply tracked-file status and byte verification also perform attribute checks.

### Operation profiles and repository context

- `read-only`: bounded read/status/inspection operations.
- `temporary-init`: exact `git init --quiet --template=` only, on an existing empty directory, with a postcondition that the temporary `.git` directory exists.
- `object-write`: exact `git hash-object -w --stdin-paths` only, with an explicit existing empty object directory that is separate from the repository. The repository index is not redirected.
- `sync-fetch` and `sync-fast-forward`: existing profiles retained; no Sync Fetch/Merge migration was performed.
- `GitRepositoryContext` provides validated absolute Git-dir and Worktree paths. Untrusted `-C`, `--git-dir`, and `--work-tree` arguments are rejected; typed context is used for the Mission worktree ignore/attribute checks.

### OperationRecord

Runtime executions retain records in `GitRuntime.operation_records`. The record includes profile and environment policy IDs, effective configuration, child environment keys and value digests, repository environment/context, redacted arguments and argument digest, process identity when a process started, start/finish times, exit status, failure kind, spawn error type, stderr digest, expected postconditions, observed postcondition results, root-process reaping state, and pipe-drain state.

Spawn failure, non-zero exit, timeout, configuration-audit failure, configuration-policy rejection, and postcondition failure are represented distinctly. A timeout kills the root process and bounds pipe draining; the record does **not** claim descendant/process-tree containment. Windows Job Object/process-tree completion remains a separate Mission I responsibility.

## Remaining A-1 gaps and boundaries

- No `release-read` profile has been implemented. `scripts/release_package.py` still performs its own direct Git reads; see the A-2 mapping.
- Process-tree containment and Windows Job Object ownership are not implemented by this Runtime change.
- The source changes have not been executed on the required Python 3.12 environment, Linux, Windows, or NTFS.
- Runtime tests and Bridge integration tests were added but have **NOT RUN**.
- Effective-config and attribute policies are source-level implementation, not a claim of runtime qualification.

## Test evidence

Added/updated tests in `tests/test_git_runtime.py` cover:

- Git 2.39 rejection and Git 2.40 acceptance.
- Controlled HOME/XDG/TMP/PATH and effective environment evidence.
- Preservation of the existing Sync Fetch HOME/PATH/SSH selection.
- Include non-loading and forbidden filter/driver/credential/SSH/remote-helper configuration.
- Runtime-owned config override precedence and no-pager/hooks/attributes settings.
- Accepted and rejected Git Attributes, including absolute/traversal path rejection and non-preflighted hash-object forms.
- Temporary init empty-directory/template constraints and exclusion of inherited `GIT_TEMPLATE_DIR`.
- Explicit object-write ODB isolation.
- Typed Git-dir/Worktree context.
- Spawn failure, non-zero exit, timeout, process identity, postconditions, and retained OperationRecords.

Added/updated Bridge coverage verifies planned external attributes are rejected before Apply mutates repository files.

**Execution status: NOT RUN.** The current environment has Python 3.13.5 only, no Python 3.12 interpreter, and no local repository checkout. No CI workflow run was triggered.

Required focused commands:

```bash
uv run --locked python -m unittest discover -s tests -p 'test_git_runtime.py' -v
uv run --locked python -m unittest discover -s tests -p 'test_bridge.py' -v
uv run --locked python -m unittest discover -s tests -p 'test_sync.py' -v
uv run --locked python -m unittest discover -s tests -v
```

A-1 remains **PARTIAL / NOT QUALIFIED** until those tests and required platform checks are executed against an exact verified checkout.
