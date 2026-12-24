# Accepted Implementation Clarifications

These clarifications complete implementation semantics without reopening the Hybrid Architecture.

## Marker and canonical state registry

The Handoff Marker is a regular file in the Patch Candidate Git Metadata namespace:
`.git/bridge-meta/patch-candidate/handoff-marker.v1.json`. It is not Working Tree content, but it is explicitly inventoried and integrity-checked. Patch Candidate state progression preserves `CLONED_UNVERIFIED` before `BASELINE_VERIFIED`; these states are not synonyms.

## Git Metadata Inventory

Inventory is complete and phase-aware, not a static filename allowlist. Entries record category, ownership, object type, file/volume identity, size/digest, semantic validation, lifecycle state, operation ID and permitted mutation scope. Git-generated files are not automatically accepted. After handoff, ordinary Owner Git activity must not trigger destructive Bridge recovery.

## Expected Tree and verification isolation

Verification uses an isolated Temporary Index and Temporary Object Database. Candidate index, primary ODB, refs/reflogs and configuration remain unchanged during VERIFYING. Independently validate Expected Tree OID/object closure and materialized Working Tree bytes; inventory the verification ODB separately. Uncertain/interrupted verification gets a new ID and clean workspace.

## Windows Job Object

ACL/SID controls security identity, not one specific process. Use a single operational non-inheritable Job handle, no duplicate distribution, suspended root process creation and assignment through `PROC_THREAD_ATTRIBUTE_JOB_LIST`. Completion requires root exit, closed launch gate, verified Job identity/policy, `ActiveProcesses == 0`, no uncontained descendants and durable drain evidence. `TerminateJobObject` success alone is insufficient.

**Full source records:** [Marker/state](../source-records/final-marker-integrity-canonical-state-registry.md), [Metadata policy](../source-records/final-git-metadata-inventory-policy.md), [Expected Tree/process](../source-records/expected-tree-metadata-integrity-process-completion.md), [Windows Job Object](../source-records/final-windows-job-object-handle-exclusivity.md).
