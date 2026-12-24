# v0.4.5 Runtime and Non-Sync Traceability Matrix

This matrix records source implementation and test ownership for the A-1/A-2 work. A test reference means the test was authored or updated; it does not mean the test was executed.

## A-1 Runtime requirements

| Requirement | Source implementation | Test evidence authored | Execution status |
|---|---|---|---|
| Git minimum 2.36.0 | `git_runtime.py` version guard | `tests/test_git_runtime.py`: 2.35 rejected / 2.36 accepted | NOT RUN |
| Controlled HOME, USERPROFILE, XDG_CONFIG_HOME, TMP and PATH | `EnvironmentPolicy`, `build_environment()`, `GitRuntime._controlled_path()` | Runtime environment allowlist and effective-value hash assertions | NOT RUN |
| Repository-routing variable isolation | Explicit process environment; typed `RepositoryEnvironment` and `GitRepositoryContext`; rejects caller `-C`, `--git-dir`, `--work-tree` | Environment isolation and typed-context tests | NOT RUN |
| Effective config audit / Include deny | `git config --no-includes --show-origin --show-scope --list`; `_FORBIDDEN_NON_SYNC_CONFIG` | Include target intentionally malformed; forbidden config tests | NOT RUN |
| External filters / diff / merge / credential / SSH / remote helper restrictions | Config deny policy; Runtime-owned command overrides | Forbidden filter, driver, helper, credential, SSH and hooks config tests | NOT RUN |
| Attribute policy | `preflight_attributes()`, `_preflight_attributes()`; accepted `text/eol/export-subst`; rejects active external/unsupported attributes and non-normalized/absolute/traversal paths | Accepted/rejected Attribute and path-normalization tests | NOT RUN |
| Temporary init | `temporary-init` exact command and empty target; init postcondition | Empty target, template hook exclusion and invalid command tests | NOT RUN |
| Isolated object write | `object-write` exact command and explicit empty separate ODB | Object write ODB isolation test | NOT RUN |
| Process record | `OperationRecord`, `SpawnResult`, `GitRuntime.operation_records` | Spawn failure, non-zero, timeout, identity, postcondition and drain assertions | NOT RUN |
| Timeout boundary | Root-process kill and bounded pipe drain; no process-tree claim | Timeout operation record tests | NOT RUN |

## A-2 Non-Sync call sites

| Requirement / call site | Source implementation | Test evidence authored | Execution status |
|---|---|---|---|
| Snapshot identity/status | `git_state(..., runtime=...)`; CLI/GUI Runtime injection | Bridge CLI flow | NOT RUN |
| Snapshot index byte verification | `verify_index_bytes(..., runtime=...)`; Runtime Attribute preflight | Runtime hash/Attribute tests; Bridge flow | NOT RUN |
| Mission temporary repository | `temporary-init` profile | Runtime init test; Bridge CLI flow | NOT RUN |
| Mission ignore checks | `ignored(..., runtime=...)` and typed Git-dir/Worktree context | Runtime context test; Bridge CLI flow | NOT RUN |
| Apply identity/status/index/ignore/untracked checks | Explicit Runtime on shared helpers and untracked query | Bridge CLI flow and Apply tests | NOT RUN |
| Apply planned Attributes | Expected Attribute-only temporary Worktree preflight before recovery/mutation | Planned filter rejection before repository mutation | NOT RUN |
| Apply commit-effect verification | `object-write` into explicit temporary ODB; object format through read-only profile | Runtime object-write test; Bridge integration | NOT RUN |
| Release-package tree/blob reads | `scripts/release_package.py` remains direct Git | Existing release/delivery qualification remains independent | NOT MIGRATED |
| Sync preservation | Sync callers omit Runtime; legacy Git route retained | Existing `tests/test_sync.py` | NOT RUN |

## A-4 packaging dependency

| Delivery path | Source change | Test/qualification reference | Execution status |
|---|---|---|---|
| Capture/Handoff archive | Includes `git_runtime.py` beside `bridge.py` | `tests/test_bridge.py` archive member and byte checks | NOT RUN |
| Operational release archive | `git_runtime.py` added to `scripts/release_package.py` `CONTENTS` | `tests/test_release.py` | NOT RUN |
| Delivery qualification manifest | Runtime required by `tests/qualify_delivery.py` | Delivery qualification script | NOT RUN |
| GUI Capture/Apply | Explicit Runtime context; Handoff status text names Runtime | GUI Bridge tests | NOT RUN |

## Independent evidence boundaries

- Fixture construction and direct-Git oracles in tests remain independent of Runtime execution.
- `tests/qualify_delivery.py` may use direct Git to inspect package contents; it is an independent qualification path and must not be routed through the product Runtime.
- Sync call sites remain on the existing path.
- Source inclusion and test authoring do not prove package generation, runtime conformance, or end-user success.

**Current evidence level: source implementation + authored tests; execution and qualification NOT RUN.**
