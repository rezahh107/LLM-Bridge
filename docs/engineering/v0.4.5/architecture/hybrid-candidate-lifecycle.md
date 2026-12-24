# Approved Hybrid Candidate Lifecycle

**Authority:** Design Closure and accepted Contract Errata, superseded only by later accepted clarifications/errata where they explicitly refine a contract.  
**Architecture status:** Approved and frozen. This document records; it does not redesign.

## Mission Candidate — Linked Worktree

1. The existing Protocol 3 Mission Apply flow inspects the selected branch.
2. Exactly main/master (case-insensitive) routes automatically to Mission Candidate.
3. Ordinary named branches preserve existing Direct Apply behavior.
4. Candidate branch is created automatically as `bridge/mission-candidate/<candidate-id>`; create-only semantics apply.
5. Candidate Worktree derives from the exact source Commit OID, not a mutable branch name.
6. Resolve and validate the Worktree root, .git pointer, per-worktree Git Directory, Common Directory, registration, HEAD, branch ref, index and filesystem inventory.
7. Before the first operation that may mutate Git, durably persist `REGISTERING`, the expected identity and `cleanup_prohibited=true`.
8. From REGISTERING onward, automatic Candidate discard is prohibited. Ambiguous outcomes become REVIEW_REQUIRED / CLEANUP_PENDING; preserve user data and partial registrations.
9. Explicit Open Candidate folder is the Mission Candidate Owner-handoff event: persist OWNER_OWNED before attempting the folder opener. Launch failure does not reverse ownership.

## Patch Candidate — Standalone Repository

1. Begin only from the exact qualified, durable, independently verified Source Bundle.
2. Initialize an independent Repository; no shared Worktree registration, Common Directory, Object Database, alternates, refs, index or config.
3. Create `bridge/patch-candidate/<candidate-id>` automatically; no tracking branch/upstream.
4. Remote is optional. Reject/omit local, relative, UNC, file://, credential-bearing, ambiguous, unsafe push, and untrusted-helper destinations. No valid remote means local review and local commits remain available.
5. Build in same-volume staging, verify repository identity, metadata, Expected Tree and Working Tree bytes, persist marker and handoff intent, then use native no-replace directory rename.
6. **Latest accepted mission errata:** successful Rename itself is the Patch Candidate ownership boundary. Bridge must not delete, rollback, restore, recreate or overwrite the handed-off Repository from that point onward, even if post-activation verification or receipt persistence subsequently fails. Record uncertainty and preserve the directory; never reverse ownership by destructive recovery.
7. Attempt to open through the actual GitHub Desktop CLI only after successful handoff, when discoverable. Launch failure does not invalidate ownership.

## Independent state machines

The Mission Candidate and Patch Candidate lifecycles are not interchangeable. Their state registries, recovery evidence, handoff boundaries and ownership semantics must remain distinct. Shared helpers are acceptable only when they preserve these distinctions.

## Source identity and pin/bundle

Source identity is the exact Commit OID plus Tree OID, object format and repository identity, with branch/ref retained only as provenance. A branch switch after Snapshot does not retarget the Candidate. The approved Source Pin uses conditional create/delete semantics; the self-contained Bundle must be independently imported/verified in an empty Repository and durably persisted before Patch Candidate work depends on it. Dirty/unsupported source states stop qualification; never stash/reset/clean the Owner's source automatically.
