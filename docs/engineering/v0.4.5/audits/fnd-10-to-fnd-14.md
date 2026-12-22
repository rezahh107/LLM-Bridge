# Mandatory Audit Findings — FND-10 through FND-14

**Status at workspace creation:** OPEN / NOT DISPOSITIONED BY v0.4.5 IMPLEMENTATION EVIDENCE.  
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

## Provenance

Source: `LLM-Bridge-Native-Main-Support-v0.4.0-INDEPENDENT-AUDIT.md` and its reproduced adversarial scenarios. The v0.4.5 Engineering Mission repeats FND-10–FND-14 as mandatory evidence-based dispositions.
