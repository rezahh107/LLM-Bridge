# Native Main Support Candidate Evolution

Historical candidate packages were source-transform candidates and audit subjects—not the approved v0.4.4 application baseline and not automatically valid v0.4.5 implementation inputs. Their exact audit and correction records are retained in `source-records/`.

## v0.1.0 — Initial Native Main Support candidate

The initial design added native main/master support through an isolated Candidate Linked Worktree while preserving ordinary-branch Direct Apply and Protocol 3. The independent audit verdict was **INSUFFICIENT EVIDENCE**: Candidate helper tests passed (11 real-Git tests), but full transformed Bridge integration, Python 3.12, Windows and GitHub Desktop behavior were not demonstrated. Two reproducible issues were reported: Candidate sidecar retry collision (FND-01) and configured `core.fsmonitor` execution during installer preflight (FND-02).

## v0.2.0 — Sidecar and Git execution corrections

The audit found FND-01 and FND-02 corrected in the inspected package and focused tests (15/15 for Candidate Worktree suite). A new Medium issue, FND-04, was reproduced: sequential source-transform replacements were not crash-transactional; hard process interruption could leave a partially transformed checkout without restartable recovery. Exact-baseline integration, Python 3.12 and Windows/GitHub Desktop remained unqualified.

## v0.3.0 — Transaction/recovery hardening attempt

The engineering correction introduced a durable transaction journal, original-file backups, process lock and restartable recovery. The independent audit judged FND-04 only partially resolved and identified FND-05 through FND-09 in transaction metadata, user-change ownership, filesystem path containment, final verification/commit and external Git coordination. These are historical audit findings; the later FND-10–FND-14 audit supersedes earlier descriptions where applicable.

## v0.4.0 — Transaction safety candidate and independent audit

The v0.4.0 candidate advanced transaction and recovery behavior, but independent adversarial probes reproduced five material issues:
- FND-10: file/inode identity reuse can misclassify a replacement as transaction-owned.
- FND-11: recovery race can overwrite or delete user changes between ownership check and mutation.
- FND-12: parent-directory swap/path-based operations can escape the intended repository boundary.
- FND-13: destination mutation after final verification but before COMMITTED can yield false success.
- FND-14: external Git branch switch can occur after final state guard and before commit completion.

The audit did not accept v0.4.0 as v0.4.5. The final v0.4.5 mission explicitly requires these findings to be individually dispositioned with implementation and reproducible evidence. Candidate reports do not establish their resolution.

## Current implementation baseline

The only approved source baseline for v0.4.5 is the exact repository commit `78cf41866b11bb9d18804b8e66c988fcbd6241a5` (v0.4.4). Historical candidate ZIPs are retained solely to explain design evolution, defect discovery and prior correction attempts.


## Binary candidate package availability

The accessible Library search surfaced audit reports, correction missions and checksum files for the v0.1.0–v0.4.0 candidate packages, but did not surface the candidate ZIP binaries themselves. The available checksum records are preserved under `source-records/`; the ZIP payloads are not represented as recovered or inspected. If those original archives are needed for package-level reproduction, they must be supplied separately.
