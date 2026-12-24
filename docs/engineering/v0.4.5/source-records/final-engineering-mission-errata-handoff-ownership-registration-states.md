این سه اصلاحیه پذیرفته و به مأموریت اضافه می‌شوند. اصلاح مهم این است که **مرز انتقال مالکیت Patch Candidate خودِ موفقیت Rename است، نه تکمیل Post-Activation Verification یا ثبت Receipt.**

متن زیر به‌عنوان الحاقیهٔ الزام‌آور Engineering Mission اعمال می‌شود و در موارد تعارض، بر متن قبلی مأموریت اولویت دارد.

# ENGINEERING MISSION ERRATA

## Handoff Ownership Boundary and Mission Registration States

**Applies to:** LLM-Bridge v0.4.5 Engineering Mission\
**Baseline:** `78cf41866b11bb9d18804b8e66c988fcbd6241a5`\
**Protocol:** 3\
**Classification:** Mandatory Contract Correction

This Errata corrects three implementation-contract ambiguities in the issued Engineering Mission.

It does not authorize architectural redesign, scope expansion, or changes to Product Behavior.

All previously accepted architecture and contracts remain binding.

---

# 1. CRITICAL CORRECTION — PATCH CANDIDATE OWNERSHIP BOUNDARY

This section supersedes any conflicting wording in Engineering Mission Sections 8, 9, 10, and 16.

## 1.1 Normative Ownership Rule

**Successful no-replace activation transfers ownership to the Owner immediately.**

The successful atomic directory rename from Staging to Ready is the ownership-transfer event.

Post-Activation Verification and Handoff Receipt registration are mandatory verification and evidence operations. Neither is a prerequisite for recognizing ownership after a confirmed successful Rename.

The required sequence is:

1. Complete pre-activation verification.
2. Persist Handoff Intent and Marker evidence.
3. Execute the native same-volume no-replace directory rename.
4. Immediately recognize Owner Ownership when successful Rename is confirmed.
5. Persist the Owner Ownership event and attempt Handoff Receipt registration.
6. Perform independent Post-Activation Verification.
7. Report the resulting ownership and integrity status.
8. Attempt GitHub Desktop launch only when the handoff integrity checks permit normal launch.

The ownership transfer must not be delayed until step 6 or step 7.

## 1.2 Mandatory State Mapping

| Condition                                                                           | Required state                    |
| ----------------------------------------------------------------------------------- | --------------------------------- |
| Rename has not occurred                                                             | `HANDOFF_PENDING`                 |
| Rename succeeds and Post-Activation checks and Receipt registration succeed         | `OWNER_OWNED`                     |
| Rename succeeds but any Post-Activation check fails                                 | `OWNER_OWNED` + `REVIEW_REQUIRED` |
| Rename succeeds but Handoff Receipt registration fails                              | `OWNER_OWNED` + `REVIEW_REQUIRED` |
| Rename succeeds but both Post-Activation verification and Receipt registration fail | `OWNER_OWNED` + `REVIEW_REQUIRED` |
| Rename outcome cannot be established                                                | `HANDOFF_UNKNOWN`                 |

`REVIEW_REQUIRED` in this context is an integrity condition associated with an already Owner-owned Repository. It does not revoke ownership or authorize Bridge repair.

## 1.3 Mandatory Post-Rename Preservation

After successful Rename, Bridge MUST NOT automatically:

- Roll back the directory rename.
- Delete the Ready Repository.
- Recreate the Staging Repository.
- Recreate or replace the Ready Repository.
- Restore Candidate files from backups.
- Overwrite Candidate content.
- Reset HEAD, Index, Branches or Git Metadata.
- Move the Repository to another location as an automatic recovery action.
- Attempt a destructive cleanup to make verification pass.

These prohibitions apply even when:

- Directory identity verification fails.
- Git Metadata verification fails.
- Expected Tree verification fails.
- Working Tree byte verification fails.
- Handoff Receipt registration fails.
- Bridge crashes before the final status is durably recorded.

## 1.4 Ownership Record and Handoff Receipt

The implementation must distinguish the ownership event from the Handoff Receipt.

**Ownership Event**

A durable Bridge Journal event recording that a successful activation transferred control to the Owner.

It must be attempted immediately after successful Rename and before optional launch operations.

**Handoff Receipt**

Mandatory evidence containing the accepted Candidate identity, Handoff Token, Directory Identity, Expected Tree digest, Working Tree digest, Metadata digest and verification outcome.

Receipt registration may fail. That failure must not reverse or defer ownership.

If ownership-event persistence also fails, the running process must still treat the Repository as Owner-owned and preserve it. Recovery must reconstruct ownership from the durable Handoff Intent, Marker, Directory Identity and Ready-path evidence where those records are sufficient.

## 1.5 Recovery After Successful Rename

| Recovery evidence                                                                                             | Required behavior                                                               |
| ------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Rename success recorded; Ready Directory Identity and Marker match                                            | Reconstruct `OWNER_OWNED`.                                                      |
| Rename success recorded; Post-Activation checks failed                                                        | `OWNER_OWNED` + `REVIEW_REQUIRED`; preserve exact path and failure details.     |
| Rename success inferred from matching Handoff Intent, Marker and original Staging Directory Identity at Ready | Reconstruct `OWNER_OWNED`; do not require a pre-existing Receipt.               |
| Ready exists but its identity cannot be established                                                           | Do not mutate it; `HANDOFF_UNKNOWN` or `QUARANTINED` according to the evidence. |
| Staging absent and Ready exists with matching activation evidence                                             | Treat the Ready Repository as Owner-owned.                                      |
| Rename outcome is genuinely ambiguous and no sufficient evidence exists                                       | `HANDOFF_UNKNOWN`; preserve all observed data.                                  |

The recovery report must include:

- Exact Ready Repository path, if known.
- Candidate ID and Handoff Token, if recoverable.
- Whether Rename success was directly recorded or reconstructed.
- Which Post-Activation checks passed or failed.
- Whether Receipt registration succeeded.
- Why the Repository requires review.

A Receipt must never be fabricated to conceal a failed verification or missing evidence.

## 1.6 Regression Requirements

At minimum:

- Successful Rename followed by successful verification.
- Successful Rename followed by Expected Tree mismatch.
- Successful Rename followed by Working Tree byte mismatch.
- Successful Rename followed by Git Metadata mismatch.
- Successful Rename followed by Receipt write failure.
- Successful Rename followed by simultaneous verification and Receipt failure.
- Process termination immediately after Rename.
- Process termination before ownership-event persistence.
- Process termination before Receipt persistence.
- Restart with Ready present, Staging absent and Receipt absent.
- Owner deletion after successful Handoff.
- Verification failure followed by an attempt to invoke destructive Recovery.

Every post-Rename test must assert that Bridge does not delete, recreate, restore, overwrite or roll back the Candidate.

---

# 2. MISSION CANDIDATE — CREATING BOUNDARY

This section supplements Engineering Mission Section 7.

## 2.1 Definition

`CREATING` is strictly a pre-registration preparation state.

It does not mean that Git Candidate creation or Worktree registration has started.

During `CREATING`, Bridge may perform:

- Input and Source validation.
- Source Commit and Tree identification.
- Candidate ID generation.
- Candidate branch-name calculation.
- Candidate path calculation.
- Filesystem capability checks.
- Git executable discovery.
- Controlled Git Environment preparation.
- Read-only Git inspections.
- Initial Source and Repository identity snapshots.
- Preparation of Bridge-owned operation metadata outside Git's administrative structures.

During `CREATING`, Bridge MUST NOT perform any Git mutation.

Examples of prohibited operations include:

- Branch creation.
- Reference updates.
- `git worktree add`.
- `git update-ref` that creates or changes a reference.
- Git Configuration changes.
- Index mutations.
- Worktree administrative registration.
- Object Database mutations associated with Candidate creation.
- Any other Git command capable of changing Git References, Objects, Indexes or administrative state.

The Candidate Worktree must not be created during `CREATING`.

## 2.2 Durable REGISTERING Boundary

Before the first possible Git mutation, Bridge MUST:

1. Complete all required pre-registration checks.
2. Confirm that the Candidate Branch Reference does not already exist.
3. Confirm that no conflicting Worktree registration exists.
4. Confirm that the Candidate path does not already belong to another Repository.
5. Record Source Repository, Common Directory, Commit and Tree identities.
6. Record Candidate ID, Branch Name and intended Candidate Path.
7. Record the expected Git and Worktree registration postconditions.
8. Record the relevant path and Parent Directory identities.
9. Persist the initial Git Metadata and Worktree registration snapshots.
10. Persist the durable `REGISTERING` Intent.
11. Persist `cleanup_prohibited=true`.
12. Verify that the Journal write and durable publication succeeded.

Only after all these steps have completed and the durable `REGISTERING` evidence has been verified may the first Git-mutating operation execute.

The first possible Git mutation, including Branch creation or `git worktree add`, MUST occur after this boundary.

A failed or uncertain Journal publication must prevent the Git mutation from starting.

## 2.3 Ownership Interpretation

`cleanup_prohibited=true` is a protection rule, not proof that Git mutations have already occurred.

It establishes that all subsequent effects must be treated as potentially persistent and must not be automatically discarded.

Once `REGISTERING` is durable:

- Automatic Candidate discard is prohibited.
- Partial Git registration must be preserved if ownership is uncertain.
- Restart must inspect actual Branch and Worktree state.
- A command failure must not be interpreted as proof that Git made no changes.
- Recovery must not assume that an interrupted `git worktree add` left no effects.

The first possible Git mutation is permitted only after the complete durable registration boundary.

## 2.4 Regression Requirements

Test that:

1. Every Git-mutating command is blocked while the Candidate is in `CREATING`.
2. Crash during `CREATING` leaves no Branch or Worktree registration created by Bridge.
3. Failure to persist `REGISTERING` prevents `git worktree add`.
4. Failure to persist any mandatory ownership evidence prevents Git mutation.
5. A successful durable `REGISTERING` record precedes every Git-mutating subprocess.
6. Crash immediately after `REGISTERING` but before the first Git mutation is recoverable without Candidate cleanup.
7. Crash during Branch creation or `git worktree add` preserves partial effects.
8. No automatic Candidate Discard occurs from `REGISTERING` onward.

---

# 3. MISSION CANDIDATE — STATE REGISTRY COMPATIBILITY

This section supplements Engineering Mission Section 7.

## 3.1 Canonical Lifecycle Preservation

The following remain the canonical Mission Candidate lifecycle and ownership/recovery states:

- `REGISTERING`
- `REGISTERED`
- `APPLYING`
- `READY_FOR_OWNER_REVIEW`
- `OWNER_OWNED`
- `REVIEW_REQUIRED`
- `CLEANUP_PENDING`

Their previously approved meanings and recovery rules remain unchanged.

No new canonical Mission Candidate lifecycle is introduced by this Errata.

## 3.2 Auxiliary Pre-Registration Operational States

The following identifiers are auxiliary operational states, not additions or replacements to the canonical registration and ownership lifecycle:

| Identifier        | Classification                     | Meaning                                                                                      |
| ----------------- | ---------------------------------- | -------------------------------------------------------------------------------------------- |
| `REQUESTED`       | Auxiliary pre-registration         | A request to create a Mission Candidate has been accepted for preparation.                   |
| `CREATING`        | Auxiliary pre-registration         | Read-only checks and Bridge-owned preparation are in progress. No Git mutation is permitted. |
| `CREATION_FAILED` | Auxiliary pre-registration outcome | Preparation failed before durable `REGISTERING`; no Git mutation could have occurred.        |

These states do not weaken the protection boundary established by `REGISTERING`.

## 3.3 Allowed State Progression

```
REQUESTED
    ↓
CREATING
    ├── preparation succeeds
    │       ↓
    │   REGISTERING
    │       ↓
    │   REGISTERED
    │       ↓
    │   APPLYING
    │       ↓
    │   READY_FOR_OWNER_REVIEW
    │       ↓
    │   OWNER_OWNED
    │
    └── preparation fails before REGISTERING
            ↓
       CREATION_FAILED
```

Exceptional canonical outcomes remain:

- `REVIEW_REQUIRED`
- `CLEANUP_PENDING`

An operational failure after the durable `REGISTERING` boundary MUST NOT be reclassified as `CREATION_FAILED`.

It must follow the approved registration Recovery rules and be classified as `REVIEW_REQUIRED` whenever complete ownership and registration cannot be established.

## 3.4 Auxiliary State Recovery

| State             | Recovery behavior                                                                                                                                                                       |
| ----------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `REQUESTED`       | Resume pre-registration preparation. No Git mutation may have occurred.                                                                                                                 |
| `CREATING`        | Recheck prepared paths and identities. Continue only if all preconditions remain valid.                                                                                                 |
| `CREATION_FAILED` | Terminal outcome for that pre-registration attempt. A new attempt requires a fresh preparation and Candidate identity. No Git cleanup is needed because no Git mutation was authorized. |

If durable evidence indicates that any Git mutation might have occurred, Recovery must not use an auxiliary pre-registration outcome. It must preserve the evidence and enter the canonical `REGISTERING` recovery path.

---

# 4. Mission Precedence and Acceptance

This Errata takes precedence over conflicting wording in the previously issued Engineering Mission.

The following are explicitly confirmed:

- Hybrid Architecture remains unchanged.
- Patch Candidate remains an independent Standalone Repository.
- Mission Candidate remains an existing Repository Linked Worktree.
- Protocol 3 remains unchanged.
- Product Behavior remains unchanged.
- Existing Candidate state semantics remain unchanged.
- No new Candidate cleanup permission is granted.
- No post-Handoff destructive operation is authorized.

SCE must incorporate this Errata in the implementation and test traceability matrix.

The implementation is not accepted unless the ownership-transfer and registration-boundary regression tests pass.

---

# FINAL STATUS

**ERRATA ACCEPTED AS MANDATORY IMPLEMENTATION CONTRACT**

The three corrections are:

1. Ownership transfers on confirmed successful no-replace activation, irrespective of subsequent Verification or Receipt failure.
2. `CREATING` is strictly pre-registration; no Git mutation may occur before durable `REGISTERING` and all mandatory ownership evidence.
3. `REQUESTED`, `CREATING` and `CREATION_FAILED` are auxiliary pre-registration operational states; the approved canonical Mission Candidate lifecycle remains unchanged.

All other Engineering Mission requirements remain in force.

## **جمع‌بندی اثر اصلاحیه**

| موضوع                             | تصمیم نهایی                                    |
| --------------------------------- | ---------------------------------------------- |
| انتقال مالکیت Patch Candidate     | دقیقاً در لحظهٔ Rename موفق                    |
| شکست Post-Activation Verification | مالکیت حفظ می‌شود؛ `REVIEW_REQUIRED`           |
| شکست ثبت Receipt                  | مالکیت حفظ می‌شود؛ `REVIEW_REQUIRED`           |
| Rename نامشخص                     | `HANDOFF_UNKNOWN`                              |
| `CREATING`                        | فقط آماده‌سازی پیش از Registration             |
| اولین Git Mutation                | فقط بعد از `REGISTERING` پایدار و شواهد مالکیت |
| `REQUESTED` و `CREATION_FAILED`   | وضعیت‌های Auxiliary                            |
| Stateهای Canonical Mission        | بدون تغییر                                     |

**این Errata برای SCE الزام‌آور است.** مأموریت اجرایی قبلی با همین سه اصلاحیه ادامه پیدا می‌کند؛ نه معماری تغییر کرده، نه دامنهٔ مأموریت گسترش یافته و نه در این پاسخ هیچ تغییری در Repository یا Artifactهای پروژه انجام شده است.