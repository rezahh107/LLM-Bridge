# A-2 Independent Non-Sync Call-Site Mapping

**Status: PARTIAL — Snapshot, Mission, and Apply source paths now receive an explicit Git Runtime. Release-package Git reads remain unmigrated. Runtime and integration tests have NOT RUN.**

## Verified source snapshot

- Repository: `rezahh107/LLM-Bridge`
- Branch: `feat/v0.4.5-hybrid-candidate-lifecycle`
- Source snapshot HEAD: `3493e8bfe92ae678eb341fecc687aa1f2e5d41ac`
- Baseline: `78cf41866b11bb9d18804b8e66c988fcbd6241a5`
- Baseline comparison at that source snapshot: **72 ahead, 0 behind**.
- The A-1/A-2 implementation and test changes are committed on the engineering branch. This mapping is a later documentation update and does not change the source snapshot described above.

## Integration model

`bridge.git()` now accepts an explicit `runtime`, profile, typed repository context, command-scope overrides, object directory, and expected postconditions. With a Runtime supplied, it calls `GitRuntime.execute()`; without one, the existing legacy path remains available for untouched Sync callers and independent test-fixture operations.

Product entry points inject a Runtime explicitly:

- CLI `snapshot`, `handoff`, `mission`, and `apply` use a Runtime context.
- GUI Capture and Apply use a Runtime context.
- Capture/Handoff includes `git_runtime.py` in the operational archive.

The optional Runtime parameter on shared helpers is deliberate. It prevents a global `git()` replacement from migrating Sync call sites or changing the approved Sync trust boundary.

## Non-Sync call-site matrix

| ID | Call site / operation | Runtime route | Source status |
|---|---|---|---|
| NS-01 | `git_state()`: repository identity, origin, branch, HEAD, index, clean status | `read-only`; Snapshot and Apply pass the Runtime explicitly. Tracked Attributes are preflighted before status. | INTEGRATED |
| NS-02 | `verify_index_bytes()`: compare working bytes with index blobs | `read-only` `hash-object --stdin-paths`; Runtime performs Attribute preflight before hashing. | INTEGRATED |
| NS-03 | `ignored()`: current checkout ignore rules | `read-only`; Mission's separate Worktree uses typed `GitRepositoryContext` and explicit ignore overrides. | INTEGRATED |
| NS-04 | Mission temporary repository initialization | `temporary-init`; exact `init --quiet --template=`, empty target directory, and `.git` existence postcondition. | INTEGRATED |
| NS-05 | `git_attributes()` and planned Attribute validation | `read-only` `check-attr`; Apply builds an Attribute-only temporary Worktree from planned `.gitattributes` files and preflights the expected paths before creating recovery state or mutating the repository. | INTEGRATED |
| NS-06 | `verify_commit_effect()`: safe-clean object verification | `object-write`; exact `hash-object -w --stdin-paths` into an explicit, empty, separate temporary ODB. | INTEGRATED |
| NS-07 | Object format detection | `read-only` `rev-parse --show-object-format`. | INTEGRATED |
| NS-08 | Apply untracked-file detection | `read-only` `ls-files --others --exclude-standard -z`. | INTEGRATED |
| NS-09 | `scripts/release_package.py`: `rev-parse`, `ls-tree`, and `cat-file blob` reads | Still uses its existing direct Git subprocess path. No `release-read` profile or explicit Runtime injection has been implemented. | NOT INTEGRATED |

### Shared helper separation

- `git_state()` and `verify_index_bytes()` accept an optional Runtime. Snapshot/Apply pass it; Sync callers do not.
- `ignored()`, `git_attributes()`, and `verify_commit_effect()` accept the Runtime only for their non-Sync callers.
- The legacy `git()` branch remains for Sync and independent test fixtures.
- `sync_attributes()`, Sync Fetch, Sync Fast-forward Merge, credential-helper/GCM behavior, SSH trust inputs, and Protocol 3 were not migrated or changed.
- No global Git wrapper replacement was made.

## A-4 packaging and Handoff dependency

The Runtime dependency is now included before Bridge imports it in the operational delivery paths:

- `capture_handoff()` writes `git_runtime.py` beside `bridge.py` and `SPECIALIST.md`.
- `scripts/release_package.py` includes `git_runtime.py` in the operational `CONTENTS` manifest.
- `tests/test_bridge.py` copies and checks the Runtime in the operational Handoff fixture.
- `tests/test_release.py` includes the Runtime in release fixtures.
- `tests/qualify_delivery.py` requires the Runtime in the operational package.
- GUI success text identifies the Runtime as part of the Handoff.

This resolves the source-level import/package dependency for Bridge Snapshot/Mission/Apply. It does **not** migrate the release builder's own direct Git reads (NS-09), and package qualification has not been run.

## Tests and evidence

Added/updated evidence paths:

- `tests/test_git_runtime.py`: environment isolation, config/Include policy, Attributes, profiles, typed context, object database isolation, OperationRecord failures and postconditions.
- `tests/test_bridge.py`: Runtime-enabled CLI flow, Handoff package contents, and planned external Attribute rejection before Apply mutation.
- `tests/test_release.py` and `tests/qualify_delivery.py`: Runtime included in operational package expectations.

**Tests executed at the current source snapshot: NONE.** No Python 3.12 environment or local checkout is available in this execution environment. No GitHub Actions workflow was triggered.

## Remaining work

1. Obtain the exact branch checkout and Python 3.12.x environment; run focused Runtime, Bridge, Release, Sync, and full-suite tests.
2. Execute Linux and Windows/Git-for-Windows qualification; verify environment and config behavior against real platform installations.
3. Implement and test NS-09 only if it remains in the approved A-2 acceptance scope, using a constrained `release-read` profile without weakening independent qualification or release evidence.
4. Run delivery/package qualification and verify the actual Handoff and release archives.
5. Keep Sync Fetch/Merge migration and credential acquisition deferred until the accepted Owner trust-boundary evidence exists.

A-2 is therefore **PARTIAL / NOT QUALIFIED**. Source integration for Snapshot, Mission, and Apply is present; the remaining release-read route and all runtime qualification evidence are outstanding.
