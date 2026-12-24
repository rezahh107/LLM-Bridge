# Implementation Status — LLM-Bridge Phase 1 Infrastructure

**Status: PHASE 1 SOURCE IMPLEMENTATION AND LINUX/WINDOWS CI QUALIFICATION COMPLETE. PR #10 is a merge candidate, not merged.**

This record separates source implementation, executed tests, product-path integration, package contents, and release readiness. It reflects the Phase 1 decision for PR #10: harden **Work Packages A + E + H**; defer **B, C, D, F, G, I, J** to the next PR.

## 1. Repository and version identity

- Repository: \`rezahh107/LLM-Bridge\`
- Branch: \`feat/v0.4.5-hybrid-candidate-lifecycle\`
- Base branch: \`main\`
- Base SHA: \`78cf41866b11bb9d18804b8e66c988fcbd6241a5\`
- Code/test HEAD qualified by the current CI runs: \`54011956e22d85eb45196b9068508aa7c05a81be\`
- Project version remains **0.4.4**. The \`pyproject.toml\`, \`uv.lock\`, \`bridge.py\`, and \`README.md\` mirrors agree.
- \`CHANGELOG.md\` and \`RELEASE_NOTES.md\` already identify **0.4.4**. The release \`check-version\` gate now checks both documents against the selected committed project version.
- This PR does not create, tag, or publish v0.4.5. The later B–J PR owns completion and release of v0.4.5.

## 2. Phase 1 scope and implementation

| Work package | Phase 1 result | Product / operational ZIP boundary |
|---|---|---|
| **A — Runtime and Non-Sync integration** | Implemented and integrated. Controlled Git Runtime, typed repository context, environment/configuration restrictions, Attribute/path preflight, OperationRecord, Snapshot/Mission/Apply routing, and scoped \`release-read\` for the release builder. Git floor is 2.40.0+. Mission generation and Apply both reject \`main\` and \`master\` as a temporary guard pending WP-C. Handoff guidance names \`git_runtime.py\`. | \`git_runtime.py\` is included where required by Handoff and operational packaging. |
| **E — Filesystem foundation hardening** | Hardened source primitives and regression coverage for mount traversal, overlayfs identity separation, UPG/ACL admission, rename/create races, and handle/FD closure. Linux-specific semantics are tested on Ubuntu; Windows-native handle and Junction paths are tested on Windows. | \`filesystem.py\` is **not connected to the production Snapshot/Mission/Apply path and is not added to the operational ZIP** by this PR. |
| **H — Mission registry foundation hardening** | Hardened source registry serialization, open/replay locking, same-lease post-effect transition, two-Actor contention behavior, and explicit \`OWNER_OWNED\` event validation. | \`candidate_registry.py\` is **not connected to the production Mission/Apply path and is not added to the operational ZIP** by this PR. |

The filesystem and registry work in E/H is infrastructure foundation only. Its presence in the repository and passing regression tests do not imply that the Owner-facing product invokes those modules.

## 3. Release-read and version-gate truth

NS-09 is migrated: \`scripts/release_package.py\` routes Git \`rev-parse\`, \`ls-tree\`, and \`cat-file\` reads through \`GitRuntime.execute(profile="release-read")\`. The release regression \`test_release_package_uses_only_the_scoped_runtime_profile\` verifies the profile and repository context. The former \`NOT MIGRATED\` label is incorrect and has been removed from the traceability matrix.

The release version check now validates all six version-bearing sources:
\`pyproject.toml\`, \`uv.lock\`, \`bridge.py\`, \`README.md\`, \`CHANGELOG.md\`, and \`RELEASE_NOTES.md\`.
The two version documents are read for validation but are **not added** to the operational ZIP manifest by this change.

## 4. CI qualification evidence

The following runs target the code/test HEAD above; the matrix update is documentation-only.

| Trigger | Ubuntu | Windows |
|---|---|---|
| Push — [Run #137](https://github.com/rezahh107/LLM-Bridge/actions/runs/51564118159) | 167 tests; PASS | 167 tests; PASS |
| Pull request — [Run #138](https://github.com/rezahh107/LLM-Bridge/actions/runs/51564127728) | 167 tests; PASS | 167 tests; PASS |

- Ubuntu uses CPython 3.12.16 and reports \`OK (skipped=8)\`.
- Windows uses CPython 3.12.16 and reports \`OK (skipped=11)\`. These are platform-specific skips (Linux-only filesystem cases and POSIX executable-mode behavior), not hidden Junction skips.
- The Windows NTFS Junction tests execute and pass. Both \`mklink /J\` calls return code 0 and report an empty stderr.
- The Windows native-handle authentication-failure regression executes and passes.
- The exact job logs and test counts are the evidence; a source diff or a test file alone is not qualification.

## 5. Phase 2 — explicitly deferred

The next PR owns **Work Packages B, C, D, F, G, I, and J**, including their implementation, product wiring, qualification, and the actual v0.4.5 release path. In particular, this Phase 1 PR does not implement WP-C's final lifecycle routing; the \`main\`/\`master\` rejection is a temporary guard, not an implementation of the deferred Candidate routing model.

No Job Object/process-tree containment claim is made by this Phase 1 record unless and until its dedicated deferred work package is implemented and qualified.

## 6. Preserved boundaries and merge readiness

- Protocol 3 is unchanged.
- The Sync trust boundary and the approved A-2 Sync exception are unchanged; Sync Fetch/Merge was not migrated.
- Mission Candidate and Patch Candidate remain separate state machines.
- E/H modules are not wired into the production path or operational ZIP.
- Project version remains 0.4.4; no v0.4.5 tag or release is made in this PR.
- No changes to \`main\`, no Merge, Tag, Release, or publication have been performed.

**Phase 1 classification:** A + E + H hardened and CI-qualified; PR #10 is eligible to leave Draft after the final documentation commit and its CI pass. B, C, D, F, G, I, J remain Phase 2.
