# Phase 1 Qualification Matrix — LLM-Bridge PR #10

**Qualification result: PASS on Ubuntu and Windows for the Phase 1 code/test HEAD.** This matrix distinguishes qualification of the tested code from the subsequent documentation-only matrix commit.

## Source identity

- Repository: \`rezahh107/LLM-Bridge\`
- Branch: \`feat/v0.4.5-hybrid-candidate-lifecycle\`
- Base: \`main\` at \`78cf41866b11bb9d18804b8e66c988fcbd6241a5\`
- Qualified code/test HEAD: \`54011956e22d85eb45196b9068508aa7c05a81be\`
- Product version: **0.4.4** (no v0.4.5 release is claimed).

## Phase 1 gate matrix

| Gate | Source implementation | Regression / qualification coverage | Evidence | Status |
|---|---|---|---|---|
| WP-A — Git Runtime | Controlled Runtime and environment/config policy; typed repository context; Attribute/path preflight; OperationRecord; Non-Sync Snapshot/Mission/Apply integration; Git 2.40.0+; Mission/Apply main/master guard; \`release-read\` in release builder. | Runtime, Bridge, release and Sync regression suite; 2.39 rejection / 2.40 acceptance; version mirrors and version-document admission tests; Mission branch refusal tests. | Runs #137 and #138, both platforms. | **PASS** |
| WP-A — Handoff / release-read | \`git_runtime.py\` included in Handoff/operational contents; \`scripts/release_package.py\` uses scoped Runtime profile \`release-read\`. | Handoff/package fixtures and \`test_release_package_uses_only_the_scoped_runtime_profile\`. | Runs #137 and #138, both platforms. | **PASS** |
| WP-E — filesystem foundation | Hardened source primitives for mount boundaries, object identity, UPG/ACL, rename/create races and handle/FD release. | Linux-specific race/mount/UPG/ACL/FD tests; Windows native-handle and NTFS Junction tests. | Runs #137 and #138, both platforms. | **PASS — foundation only** |
| WP-H — Mission registry foundation | Writer-serialized open/replay, in-lease durable transition, two-Actor contention and explicit \`OWNER_OWNED\` replay event. | Registry open/lease/replay tests, including deterministic multiprocess actor test. | Runs #137 and #138, both platforms. | **PASS — foundation only** |
| Protocol / Sync boundary | Protocol 3 and approved Sync trust boundary preserved; no Sync Runtime migration. | Existing Sync regression suite. | Runs #137 and #138, both platforms. | **PASS** |
| Product wiring of E/H | No production connection for \`filesystem.py\` or \`candidate_registry.py\`; neither enters the operational ZIP. | Scope review and operational manifest inspection. | Source manifest / diff review. | **INTENTIONALLY NOT IN SCOPE** |
| v0.4.5 release | No 0.4.5 tag, release, or publication in this PR; version remains 0.4.4. | Six-source version check, including CHANGELOG and RELEASE_NOTES. | Runs #137 and #138, both platforms. | **PASS — version gate only** |

## Exact CI results

| Run | Platform | Python | Tests | Result |
|---|---|---|---:|---|
| [#137 push](https://github.com/rezahh107/LLM-Bridge/actions/runs/51564118159) | Ubuntu | CPython 3.12.16 | 167 | \`OK (skipped=8)\` |
| [#137 push](https://github.com/rezahh107/LLM-Bridge/actions/runs/51564118159) | Windows | CPython 3.12.16 | 167 | \`OK (skipped=11)\` |
| [#138 pull_request](https://github.com/rezahh107/LLM-Bridge/actions/runs/51564127728) | Ubuntu | CPython 3.12.16 | 167 | \`OK (skipped=8)\` |
| [#138 pull_request](https://github.com/rezahh107/LLM-Bridge/actions/runs/51564127728) | Windows | CPython 3.12.16 | 167 | \`OK (skipped=11)\` |

Windows skips are platform-specific: Linux-only filesystem tests and POSIX executable-mode behavior. The two NTFS Junction tests are **not skipped**: each executes and passes, with \`mklink /J\` return code 0 and empty stderr. The Windows native-handle release test also executes and passes.

## Work Packages deferred to Phase 2

| Work package | Status | Traceability disposition |
|---|---|---|
| B | DEFERRED | Next PR; no completion claim in PR #10 |
| C | DEFERRED | Next PR; the main/master refusal is a temporary guard, not final Candidate routing |
| D | DEFERRED | Next PR; no completion claim in PR #10 |
| F | DEFERRED | Next PR; no completion claim in PR #10 |
| G | DEFERRED | Next PR; no completion claim in PR #10 |
| I | DEFERRED | Next PR; no completion claim in PR #10 |
| J | DEFERRED | Next PR; no completion claim in PR #10 |

No implementation or qualification completion is claimed for these packages.

## Qualification boundaries

- E/H are source foundations only. They are not invoked by production Snapshot/Mission/Apply paths and are not in the operational ZIP.
- Mission Candidate and Patch Candidate state machines remain separate.
- Protocol 3, Sync trust boundary, and the A-2 Sync exception remain unchanged.
- Passing CI does not establish Explorer-based Owner acceptance or v0.4.5 release publication.
- No Merge, Tag, Release, or publication has been performed.

**Overall:** Phase 1 packages A + E + H are CI-qualified on Ubuntu and Windows. Product wiring of E/H and all packages B, C, D, F, G, I, J are deferred.
