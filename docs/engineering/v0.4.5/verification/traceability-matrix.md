# Requirements Traceability Matrix

| Requirement family | Authoritative source | Implementation locus / expected evidence |
|---|---|---|
| Frozen Hybrid architecture and product decisions | Design Closure; approved product decisions | `mission_candidate.py`, `patch_candidate.py`; routing and lifecycle integration tests |
| Git runtime/config isolation | Engineering Mission, Mission A | `git_runtime.py`; actual subprocess effective-config tests, sentinel hooks/fsmonitor/filters/drivers |
| Source Snapshot, pin, bundle | Design Closure; Mission B | `source_snapshot.py`; exact Commit+Tree, dirty-state, conditional pin, independent bundle import/closure and durable digest tests |
| Mission Candidate registration and recovery | Mission C; final Mission Errata | `candidate_registry.py`, `mission_candidate.py`; crash-point, external Git drift, no-discard-from-REGISTERING tests |
| Patch Candidate standalone repository and handoff | Design Closure; Contract Errata; final Mission Errata | `patch_candidate.py`, filesystem layer; standalone identity, same-volume no-replace rename, ownership transfer at Rename, post-handoff non-destruction tests |
| Canonical state registry and marker | Marker/Registry final errata | `candidate_registry.py`, `patch_candidate.py`; legal transitions, marker location/schema/digest and consistency/recovery tests |
| Git Metadata Inventory | Final Git Metadata Inventory Policy | `git_metadata.py`; complete phase-aware inventory, operation profile and before/after reconciliation tests |
| Expected Tree and Temporary ODB | Expected Tree/Metadata Integrity clarification; Mission G | `verification.py`; isolated index/ODB, candidate metadata unchanged, deterministic tree/object closure and working-byte comparison |
| Linux filesystem containment | Contract Errata; Mission H | `linux_runtime.py`; descriptor-relative/no-follow/no-replace tests, real race injection |
| Windows filesystem/NTFS | Contract Errata; Mission H | `windows_runtime.py`; real CreateFileW/handle/reparse/ADS/rename tests on positively identified NTFS |
| Windows Job Object and process completion | Final Job Object clarification; Mission I | `windows_runtime.py`, `git_runtime.py`; exclusive handle model, suspended launch, job membership and ActiveProcesses==0 drain evidence |
| UI/product workflow and Desktop | Owner decisions; Mission J | `app.py`, qualification scripts; real GUI path and local commit, launch failure preserves ownership |
| Packaging/version/Protocol 3 | Mission K and L; baseline release conventions | runtime manifest/package tests; exact source bytes, version mirrors, Protocol 3 regression |
| FND-10–FND-14 | v0.4.0 independent audit; Mission §18 | Individual implementation and adversarial regression evidence, not design-only claims |

This matrix maps the accepted requirements to intended implementation owners and proof. It does not claim those modules or tests have already been implemented.
