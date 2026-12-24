# Phase 1 Traceability Matrix — LLM-Bridge PR #10

This matrix records requirements, implementation locations, test evidence, and execution status. A test reference is not treated as passing evidence unless a completed CI run is cited.

## Version and release admission

| Requirement | Source implementation | Regression evidence | Execution |
|---|---|---|---|
| Product version remains 0.4.4 | \`pyproject.toml\`, \`uv.lock\`, \`bridge.py:VERSION\`, \`README.md\` | \`tests/test_release.py::test_current_v044_version_mirrors_are_converged\` | PASS — #137/#138 |
| Changelog version mirrors project version | \`scripts/release_package.py::check_version\` validates first \`## [x.y.z]\` heading in \`CHANGELOG.md\` | \`tests/test_release.py::test_check_version_rejects_misaligned_version_documents\` | PASS — #137/#138 |
| Release notes version mirrors project version | \`scripts/release_package.py::check_version\` validates \`# LLM Bridge vx.y.z\` in \`RELEASE_NOTES.md\` | Same misalignment regression, separately mutates RELEASE_NOTES | PASS — #137/#138 |
| Operational ZIP manifest remains bounded | \`CONTENTS\` unchanged; \`CHANGELOG.md\` and \`RELEASE_NOTES.md\` are read separately via \`VERSION_DOCUMENTS\`, not added to ZIP members | Release archive contents/byte qualification | PASS — #137/#138 |
| Git minimum for Runtime and Sync preflight | \`git_runtime.py\`: Git 2.40.0+ | \`test_git_239_is_rejected_by_contract_minimum\`, \`test_git_240_is_accepted_by_contract_minimum\` | PASS — #137/#138 |

## WP-A — Runtime and Non-Sync integration

| Requirement / call site | Source implementation | Test evidence | Execution |
|---|---|---|---|
| Controlled Runtime, environment and effective configuration | \`git_runtime.py\`: \`GitRuntime\`, \`EnvironmentPolicy\`, operation profiles, config restrictions | Environment/config/OperationRecord cases in \`tests/test_git_runtime.py\` | PASS — #137/#138 |
| Snapshot identity, status and index bytes | \`bridge.py\`: \`git_state\`, \`verify_index_bytes\`, Snapshot CLI/GUI injection | Bridge and Runtime tests | PASS — #137/#138 |
| Mission temporary repository and ignore checks | \`bridge.py::mission\`, \`temporary-init\`, typed Git-dir/Worktree context | Mission and typed-context regression | PASS — #137/#138 |
| Mission rejects protected branches | \`bridge.py::mission\` rejects \`main\` and \`master\` | \`test_mission_generation_rejects_main_snapshot\`, \`test_mission_generation_rejects_master_snapshot\` | PASS — #137/#138 |
| Apply rejects protected branches | \`bridge.py::apply\` rejects \`main\` and \`master\` | \`test_main_master_protection_and_self_apply\` | PASS — #137/#138 |
| Owner GUI instruction aligns with guard | \`app.py\` explicitly says not \`main\` or \`master\` | Source review plus Bridge tests | PASS — #137/#138 |
| Capture/Handoff contains Runtime adapter | \`bridge.py::capture_handoff\`, \`app.py\`, \`SPECIALIST.md\` | Handoff archive member/byte checks | PASS — #137/#138 |
| Release-package Git tree/blob reads | \`scripts/release_package.py::runtime_git\` uses \`GitRuntime.execute(profile="release-read")\` for \`rev-parse\`, \`ls-tree\`, and \`cat-file\` | \`tests/test_release.py::test_release_package_uses_only_the_scoped_runtime_profile\` verifies profile ID and repository context | PASS — #137/#138; **MIGRATED** |

## WP-E — Filesystem foundation (not product-wired)

| Requirement | Source implementation | Test evidence | Execution |
|---|---|---|---|
| Handle-relative path/mount boundary and object identity safeguards | \`filesystem.py\` | Linux absolute mount traversal, child mount rejection, overlayfs identity distinction | PASS — Ubuntu #137/#138 |
| Exclusive directory creation / UPG / ACL policy | \`filesystem.py\` | Group-write, private-group, other-write, extended ACL and race regressions | PASS — Ubuntu #137/#138 |
| Rename substitution and descriptor release | \`filesystem.py\` | Linux source-swap/FD closure tests; Windows native-handle authentication failure test | PASS — Ubuntu/Windows #137/#138 |
| NTFS Junction handling | \`filesystem.py\` | \`test_windows_junction_is_rejected_as_a_reparse_component\`; \`test_windows_parent_junction_swap_keeps_mutation_on_pinned_directory\` | PASS — Windows #137/#138; both executed, \`mklink /J\` return code 0, stderr empty |

**Boundary:** WP-E is a hardened repository foundation only. \`filesystem.py\` is not imported into the production Snapshot/Mission/Apply path and is not part of the operational ZIP.

## WP-H — Mission registry foundation (not product-wired)

| Requirement | Source implementation | Test evidence | Execution |
|---|---|---|---|
| Open/replay serialized against writers | \`candidate_registry.py::CandidateRegistry.open\` and writer guard | Busy-during-writer and busy-during-initial-record-publication tests | PASS — #137/#138 |
| Git effect and durable transition share lease | \`assert_git_mutation_allowed()\` and in-lease \`transition()\` | \`test_review_required_transition_cannot_cross_a_git_mutation_lease\` (two actors) | PASS — #137/#138 |
| OWNER_OWNED event integrity | \`_validate_record()\` requires \`OWNER_OPENED_CANDIDATE\` | \`test_replay_rejects_owner_owned_without_explicit_open_event\` | PASS — #137/#138 |

**Boundary:** WP-H is a hardened Mission registry foundation only. \`candidate_registry.py\` is not connected to production Mission/Apply lifecycle paths and is not part of the operational ZIP. It does not implement or reuse the Patch Candidate state machine.

## Phase 2 work packages — deferred

| Work package | Status | Traceability disposition |
|---|---|---|
| B | DEFERRED | Next PR; no completion claim in PR #10 |
| C | DEFERRED | Next PR; the main/master refusal is a temporary guard, not final Candidate routing |
| D | DEFERRED | Next PR; no completion claim in PR #10 |
| F | DEFERRED | Next PR; no completion claim in PR #10 |
| G | DEFERRED | Next PR; no completion claim in PR #10 |
| I | DEFERRED | Next PR; no completion claim in PR #10 |
| J | DEFERRED | Next PR; no completion claim in PR #10 |

## CI execution reference

- Push run #137: Ubuntu + Windows, CPython 3.12.16, 167 tests per platform; Ubuntu \`OK (skipped=8)\`, Windows \`OK (skipped=11)\`.
- Pull-request run #138: Ubuntu + Windows, CPython 3.12.16, 167 tests per platform; Ubuntu \`OK (skipped=8)\`, Windows \`OK (skipped=11)\`.
- [Run #137](https://github.com/rezahh107/LLM-Bridge/actions/runs/51564118159) · [Run #138](https://github.com/rezahh107/LLM-Bridge/actions/runs/51564127728).

## Preserved boundaries

- Protocol 3 is unchanged.
- Sync callers retain the approved Sync trust boundary and A-2 exception; no Sync Fetch/Merge migration.
- Mission Candidate and Patch Candidate remain separate state machines.
- E/H source foundations are not product-wired and are excluded from the operational ZIP.
- No Merge, Tag, Release, or publication is claimed.
