# Mandatory Audit Findings — FND-10 through FND-14

**Status:** individually dispositioned below. The first table keeps the original requirements.  
The v0.4.0 independent audit reproduced these defects. Accepted design mitigations do not resolve them; implementation and relevant tests must demonstrate closure.

| Finding | Reproduced failure | Required implementation/test evidence |
|---|---|---|
| FND-10 — inode/file identity reuse | After unlink/recreate, a reused inode/file identity can cause a distinct file to be treated as transaction-owned. | Deterministic replacement tests on supported filesystems; distinguish continuity/ownership from content and reusable identity; preserve ambiguous data. |
| FND-11 — recovery race and user edits | A user change can occur between ownership validation and restore/replace/unlink; recovery may overwrite or delete independent edits. | Handle-pinned or conditional mutation; concurrent-writer adversarial tests at the exact check/mutation boundary; fail closed when ownership is uncertain. |
| FND-12 — parent-directory swap/path containment | Replacing a validated parent with a symlink/junction/reparse point can redirect path-based mutation outside the intended repository. | Descriptor/handle-relative traversal and no-follow semantics for all stage/replace/restore/delete/cleanup paths; POSIX race tests and real Windows NTFS junction/reparse tests. |
| FND-13 — post-verification destination mutation | Destination can change after final verification but before COMMITTED, allowing false success/exit code zero. | Commit/attestation tied to final verified bytes; injected mutation after verifier and before terminal persistence; CLI must not report success when final state is unverified. |
| FND-14 — external Git switch before commit completion | External Git/GitHub Desktop can change HEAD after the final state guard but before COMMITTED/backup cleanup because it does not share Bridge's lock. | Revalidation/guard at the final boundary, preserve backups on drift, concurrent real Git switch regression; explicitly state residual race/coordination limits. |

## Required status vocabulary

For each finding independently:
- **RESOLVED:** implementation plus reproducible relevant qualification proves the scoped failure no longer occurs.
- **MITIGATED:** risk reduced, with documented residual limitation.
- **OPEN:** implementation incomplete, failure still reproducible, or decisive evidence missing.

Do not collapse all five findings into one aggregate status. Do not use documentation, source inspection alone, or a proposed safeguard as proof of resolution.

## Dispositions

The v0.4.0 defects were reproduced in a transaction that changed the Owner's checkout on `main` and could later repair it. v0.4.5 has no such transaction. On `main` and `master`, `bridge.require_mutable_checkout` refuses it, and Bridge changes only files that it created in a Candidate. After an interruption, Bridge never deletes or restores a file. It continues from complete evidence or preserves everything for review. **Direct Apply** on other branches keeps its v0.4.4 behaviour by contract, so its remaining limits are listed separately.

All five are recorded as **MITIGATED** and not as RESOLVED, because each one keeps a limit that an application cannot remove while another process of the same user writes to the same files.

### FND-10: a reused file identity is mistaken for ownership — MITIGATED

- **Property:** only an object that Bridge itself created may be treated as its own.
- **Implementation:** `filesystem.FileIdentity` adds the birth time (Linux) or the sequence number of the NTFS file reference (Windows) to the volume and file number. The Source bundle, the Candidate directories, the Git metadata, the marker and the journals are compared by that identity as well as by content. A mismatch stops as review or quarantine, and nothing is deleted.
- **Evidence:** `test_filesystem` (`test_fnd10_recreated_file_has_a_distinct_generation`), `test_git_metadata` (`test_same_bytes_in_a_new_file_are_not_the_same_entry`), `test_patch_candidate` (`test_same_bytes_in_a_replaced_index_are_drift`, `test_replaced_staging_directory_is_detected_by_identity`, `test_marker_edit_replacement_and_removal_are_quarantined`), `test_source_snapshot` (`test_changed_or_replaced_bundle_is_not_trusted`).
- **Limit:** the immediate rollback of Direct Apply compares content and mode, not identity. A foreign file with exactly the same bytes that replaces a new file within that moment is treated as Bridge's own.
- **Further action:** none for Candidates. Changing Direct Apply needs an Owner decision.

### FND-11: a user edit between the check and the change — MITIGATED

- **Property:** an independent edit is never overwritten or deleted.
- **Implementation:** a Candidate is a separate directory, so the Owner's files are never the target. Any change to the Owner's repository or to the Candidate stops the lifecycle. After handoff, Bridge only reads.
- **Evidence:** `test_findings.ConcurrentActors.test_concurrent_file_writer_never_loses_an_edit` starts a real second process at each of eight boundaries of both lifecycles. It replaces files in the Owner's checkout without pause. Every last edit survives, and a finished Candidate always has the exact expected bytes.
- **Limit:** Direct Apply checks the content immediately before it replaces or removes a file, but these are two system calls. An edit exactly between them is lost.
- **Further action:** the README asks the Owner to pause editors. A conditional replacement in Direct Apply needs an Owner decision.

### FND-12: a swapped parent directory — MITIGATED

- **Property:** no change leaves the selected directory.
- **Adverse evidence in this version:** a probe reproduced the defect in the shared v0.4.5 transaction. A parent that was swapped for a link after the last check let a *deletion* remove a file with the same name outside the repository. Replacements and additions were already contained, because their staged file stays in the original directory.
- **Implementation:** `bridge.remove_entry` holds every parent directory during a removal, in Direct Apply, its rollback and both Candidates. `bridge.save_file`, `new_archive` and `retire_recovery` hold their directory in the same way, so staging files, incomplete packages and retired backups are also created and removed only there. `filesystem.SafeDirectory` does the same for all durable state.
- **Evidence:** `test_findings.ParentSwap` fails without the fix and passes with it. `test_containment` swaps the parent during a publication, a failed export and the cleanup of a backup. `test_filesystem` has the symlink and NTFS junction swaps of the storage layer.
- **Limit:** the last path component, as in FND-11, and the pre-first-pin interval in the [Linux boundary record](linux-filesystem-race-boundaries.md).
- **Further action:** none.

### FND-13: success after a later change — MITIGATED

- **Property:** success is reported only for a verified final state.
- **Implementation:** `verification.py` computes the Expected Tree from the baseline and the mission in a separate object store. Working-tree bytes, modes, the index and the Git metadata are checked before activation, and again after it. The receipt records only the first check; the second one has its own journal record. A Patch Candidate reports a completed handoff only with both. Otherwise it keeps the Owner's ownership and asks for review.
- **Evidence:** `test_verification`, `test_patch_candidate` (`test_working_tree_byte_change_stops_activation`, `test_post_activation_failure_keeps_ownership_and_requests_review`, `test_receipt_failure_keeps_ownership_and_never_fabricates_one`) and `tests/qualify_candidate_lifecycles.py`, which ends the process at six points of each lifecycle.
- **Limit:** a report describes the moment of its last check. A change after that moment cannot be excluded.
- **Further action:** none.

### FND-14: external Git ignores Bridge's lock — MITIGATED

- **Property:** external Git activity is detected and never destroyed.
- **Implementation:** the `REGISTERING` intent is durable before the first Git change. References, registrations, HEAD, index and configuration are compared before and after. Drift leads to `REVIEW_REQUIRED`. Bridge has no automatic branch, worktree or directory cleanup after that point. A Patch Candidate shares no reference or object with the source.
- **Evidence:** `test_findings.ConcurrentActors.test_concurrent_git_never_loses_a_commit_or_branch` runs real Git commits and branch creation in a second process at the same eight boundaries. No commit or branch is lost, HEAD stays on `main`, and `git fsck --strict` passes. `test_mission_candidate` covers foreign references, registrations and locks.
- **Limit:** Git has no lock that covers a complete worktree registration. Bridge detects a conflict and stops, but it cannot prevent it. External activity therefore often ends in review instead of success.
- **Further action:** none.

## Provenance

Source: `LLM-Bridge-Native-Main-Support-v0.4.0-INDEPENDENT-AUDIT.md` and its reproduced adversarial scenarios. The v0.4.5 Engineering Mission repeats FND-10–FND-14 as mandatory evidence-based dispositions.
