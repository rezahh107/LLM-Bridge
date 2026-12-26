# v0.4.5 Traceability Matrix

Each row links a requirement to its code and to the tests that execute it. Whether those tests passed on Ubuntu and Windows, and for which commit, is only in the [qualification matrix](qualification-matrix.md). A listed test is not a passing test.

`T:` means `tests/test_<name>.py`, and `Q:` means `tests/qualify_<name>.py`.

## Runtime (A)

| Requirement | Source | Checks |
| --- | --- | --- |
| Git 2.40.0 minimum; controlled environment, configuration and attributes | `git_runtime.py` | T: git_runtime |
| Exact command forms per profile, Candidate profiles included | `git_runtime.py` | T: git_runtime (`CandidateProfileTests`) |
| Operation records with ordered process evidence | `git_runtime.py`, `linux_runtime.py`, `windows_runtime.py` | T: git_runtime, linux_process, windows_process |

## Call sites (A-2)

| Call site | Runtime route | Checks |
| --- | --- | --- |
| NS-01 to NS-08: Snapshot, Mission and Apply | `read-only`, `temporary-init`, `object-write` | T: bridge; Q: operation |
| NS-09: release package tree and blob reads | `release-read` | T: release (`test_release_package_uses_only_the_scoped_runtime_profile`); Q: delivery as the independent oracle |
| Sync | Approved route with the repository lock and Git 2.40.0 | T: sync, coordination (`LinuxSyncTracking`, `SyncGitVersion`); Q: operation `--gui` |

## Coordination and recovery

| Requirement | Source | Checks |
| --- | --- | --- |
| One changing operation per repository, shared by linked worktrees; a second one is busy | `bridge.mutation_lock` | T: coordination (`RepositoryLock`) |
| No new operation while a process of the previous one can still write | `bridge.MutationLock.settle`, `linux_runtime.py`, `windows_runtime.classify_job` | T: coordination (`ProcessDeath`, `LinuxSyncTracking`), windows_process (`RecoveryTable`, `test_a_living_descendant_is_never_reported_as_ended`) |
| Source pins are created, settled and removed under the lock; only proven orphans are removed | `source_snapshot.py` | T: source_snapshot, coordination (`PinRecovery`) |
| Identity check, lock, reference inspection and Git change use one recorded repository; a replacement at its path is never read as absence and never changed | `source_snapshot.hold_repository`, `git_runtime.PinnedGitDirectory`, `mission_candidate.recover` | T: repository_identity |
| Each part is recovered on its own; an incomplete run is reported | `bridge.recover_candidates` | T: coordination (`RecoveryIsolation`) |
| A mission is read once; the checked bytes are the hashed, stored and applied bytes in both lifecycles | `bridge.package_bytes`, `mission_candidate.py`, `patch_candidate.py` | T: mission_candidate, patch_candidate (`test_a_mission_swapped_after_validation_has_no_effect`, `test_a_stored_mission_swapped_after_its_check_is_not_applied`) |
| One window; it does not close during an operation | `app.acquire_instance`, `app.App.close` | T: coordination (`InterfaceProcess`), bridge (Tk tests) |

## Source (B)

| Requirement | Source | Checks |
| --- | --- | --- |
| Complete dirty-state detection; ignored files are reported | `source_snapshot.qualify_source` | T: source_snapshot; Q: operation |
| Pin and bundle rebuild the exact history alone | `source_snapshot.create_snapshot` | T: source_snapshot |
| Each interruption is reconciled without a guess | `source_snapshot`, `journal_store` | T: source_snapshot, journal_store; Q: candidate_lifecycles |

## Mission Candidate (C)

| Requirement | Source | Checks |
| --- | --- | --- |
| `main` and `master` in any case give a Candidate; other branches keep Direct Apply | `bridge.apply` | T: mission_candidate (`Routing`); Q: operation, candidate_lifecycles |
| No file transaction runs in a protected checkout | `bridge.require_mutable_checkout` in `apply_changes` | T: mission_candidate (`test_transaction_itself_refuses_a_protected_checkout`, `test_switch_to_main_during_direct_apply_is_stopped_before_the_first_write`) |
| Durable `REGISTERING` before the first Git change; no automatic cleanup after it | `mission_candidate.py`, `candidate_registry.py` | T: mission_candidate (`Recovery`), candidate_registry; Q: candidate_lifecycles |
| A dead preparation, a pending cleanup and a removed folder do not leave recovery incomplete for ever | `mission_candidate.recover`, `candidate_registry.CandidateRemoved`, `bridge.retire_recovery` | T: mission_candidate (`Recovery`) |
| Bounded Git-mutation leases with truthful outcomes | `candidate_registry.py` | T: candidate_registry |
| Ownership is durable before the folder opens | `mission_candidate.open_candidate` | T: mission_candidate (`Handoff`) |

## Patch Candidate (D, E)

| Requirement | Source | Checks |
| --- | --- | --- |
| Standalone repository from the verified bundle; exact baseline and local commit | `patch_candidate.py` | T: patch_candidate (`Lifecycle`); Q: candidate_lifecycles, desktop_git |
| Canonical states and transitions only | `patch_candidate.TRANSITIONS` | T: patch_candidate (`test_registry_is_exactly_the_canonical_one`) |
| Marker integrity; a marker implies no state | `patch_candidate.py` | T: patch_candidate |
| No-replace activation, receipt with its contract content, then a second verification | `patch_candidate.py`, `filesystem.py` | T: patch_candidate (`Handoff`), filesystem; Q: candidate_lifecycles |
| Only a handed-off Candidate is a source or offers a commit | `patch_candidate.CONSUMABLE`, `require_consumable` | T: patch_candidate (`Consumption`) |
| A background fetch is not Owner activity | `patch_candidate.py` | T: patch_candidate (`OwnerActivity`) |
| Remote only from a usable origin; no guess and no credentials | `patch_candidate.py`, `bridge.py` | T: patch_candidate (`Remotes`) |
| Real GitHub Desktop: command line, recognition in its window, commit; a failed launch keeps the handoff | `patch_candidate.find_desktop`, `launch_desktop` | T: patch_candidate; Q: github_desktop |

## Verification and platform (F to I)

| Requirement | Source | Checks |
| --- | --- | --- |
| Every Git metadata entry is classified by phase; unknown is drift | `git_metadata.py` | T: git_metadata |
| Expected Tree independent of the Candidate's index and objects; the declared changes are exact | `verification.py` | T: verification, compared with plain Git |
| Handle-relative access, no-replace publication, durable storage only | `filesystem.py` | T: filesystem; Q: windows_ntfs |
| Every publication, removal and cleanup stays inside the checked directory | `bridge.pinned`, `save_file`, `remove_entry`, `new_archive`, `retire_recovery` | T: findings (`ParentSwap`), containment |
| Candidate state only on a local disk | `filesystem._win_require_local_drive` | T: filesystem (scripted drive types; the real drive in the Windows job) |
| Linux process tree drained before completion | `linux_runtime.py` | T: linux_process |
| Windows Job Object: security, limits, handle policy, membership, drain and recovery | `windows_runtime.py` | T: windows_process; Q: windows_ntfs |

## Interface, delivery and findings (J to L)

| Requirement | Source | Checks |
| --- | --- | --- |
| Owner interface for both Candidates and recovery | `app.py` | T: bridge (Tk tests); Q: operation `--gui` |
| The package has every imported module and nothing else | `scripts/release_package.py` | T: release (`test_package_has_every_imported_module_and_nothing_private`); Q: delivery |
| The Handoff has only what the specialist needs | `bridge.capture_handoff` | T: bridge; Q: operation, candidate_lifecycles |
| Protocol 3 stays valid | `bridge.py`, `SPECIALIST.md` | T: bridge; Q: operation, candidate_lifecycles |
| One mission on the exact approved baseline | — | Q: candidate_lifecycles `--reference` |
| No unexpected skip | `tests/run_suite.py` | Runs in both CI jobs |
| FND-10 to FND-14 | [Dispositions](../audits/fnd-10-to-fnd-14.md) | T: findings and the tests named there |
