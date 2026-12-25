# Contract Source Map and Precedence

This is an index and interpretation guide. The complete recovered source texts are preserved verbatim in `../source-records/`.

| Contract / record | Authority/status | Implementation consequence |
|---|---|---|
| Design Closure — Hybrid Candidate Lifecycle | Approved architecture/design closure | Freeze the Hybrid lifecycle; source identity uses exact Commit+Tree; immutable Source Pin/Bundle; independent Patch Repository; defined handoff boundary. |
| Contract Errata — Final Hybrid Lifecycle Closure | Accepted errata | Normative Patch Candidate recovery evidence, Mission Candidate external-modification guard, activation requirements and regression criteria; does not redesign lifecycle. |
| Final Errata — Marker Integrity and Canonical State Registry | Accepted final clarification | Marker is Git Metadata (not Working Tree) at `.git/bridge-meta/patch-candidate/handoff-marker.v1.json`; marker remains in complete inventory; `CLONED_UNVERIFIED` precedes retained `BASELINE_VERIFIED`. |
| Final Implementation Clarification — Git Metadata Inventory Policy | Accepted implementation policy | Complete phase-aware inventory with ownership, origin, lifecycle and permitted mutation; no blanket Git-generated/Bridge-owned exclusions; distinguish pre-handoff integrity, Bridge recovery, and post-handoff Owner activity. |
| Expected Tree / Metadata Integrity / Process Completion clarification | Accepted implementation clarification | Temporary Index and isolated Temporary ODB; Candidate primary ODB/index/refs/config unchanged during VERIFYING; independently verify Expected Tree, object closure and Working Tree bytes; process-tree drain precedes reconciliation. |
| Final Narrow Clarification — Windows Job Object Handle Exclusivity | Accepted implementation policy | ACL/SID does not prove per-process exclusivity; use one operational non-inheritable Job handle, no duplication/inheritance, suspended process creation and assignment through PROC_THREAD_ATTRIBUTE_JOB_LIST; prove full process-tree drain. |
| Final Engineering Mission Errata — Handoff Ownership Boundary and Mission Registration States | Accepted mandatory Mission Errata; latest precedence | Patch handoff ownership transfers at successful Rename; Mission Candidate registration states/guards are refined; no destructive post-rename recovery. |
| v0.4.5 Engineering Mission | Authorized implementation mission | Execute work packages, dependencies, prohibitions, regression requirements and independent completion gates exactly as recorded. |

| Owner Decision — A-2 Sync Trust Boundary | Accepted Owner implementation clarification (2026-12-22) | Strict isolation applies to Patch/Mission and non-Sync operations; existing Sync retains Fetch and SSH/signature behavior under controlled trust inputs. Fetch/Merge migration remains blocked pending trust inventory and compatibility evidence. |

| A-2 Independent Non-Sync Call-Site Mapping | Source analysis at `64af3324ebfc1134f6f7ec131ee581a9da0b8faf`; no code/test changes | Non-Sync call sites, profiles, config/environment, postconditions, A-1 blockers, exact test plan and per-item execution limits. Sync migration remains blocked. |

## Precedence

1. Current actual platform/security constraints and approved Owner rights remain binding.
2. Approved Owner product decisions and frozen Hybrid Architecture.
3. Accepted final clarifications and errata, with later accepted text prevailing on explicit conflicts.
4. Complete approved v0.4.5 Engineering Mission, including all accepted errata.
5. Earlier design proposals, candidate package claims and audit recommendations are historical evidence only unless incorporated into an accepted contract.

## Missing source artifact

A separate standalone artifact named **Final Contract Clarification** was not found in the accessible supplied records. The recovered Design Closure, Contract Errata and later accepted clarifications are preserved, but this index does not invent or reconstruct the missing standalone document. Its single status record is [final-contract-clarifications.md](final-contract-clarifications.md): **NOT RECOVERED**, a known gap that does not block the implementation. The Handoff Receipt follows the Final Engineering Mission Errata §1.1 and §1.4, not this artifact.
