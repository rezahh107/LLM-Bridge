# Approved Owner Product Decisions

These are binding Owner decisions, not proposals:

1. Owner does not manually create or switch branches to use Bridge Candidate workflows.
2. Mission Apply on main/master automatically uses Mission Candidate.
3. Ordinary named branches retain existing Direct Apply behavior.
4. Patch Candidate is a standalone independent Repository.
5. Mission Protocol 3 remains unchanged.
6. No automatic push, PR creation, merge, tag, release, or publication.
7. Remote configuration is optional.
8. Invalid or local remotes must not prevent local Candidate creation, review, or local commits.
9. After successful Patch Candidate handoff, Bridge cannot delete, rollback, restore, recreate, or overwrite the handed-off Repository.
10. After successful Patch Candidate handoff, attempt GitHub Desktop opening only when its actual CLI is available; launch failure does not invalidate ownership.

## Clarification on handoff

The latest accepted Engineering Mission Errata defines successful Patch Candidate directory Rename as the ownership boundary—not the later completion of Post-Activation Verification or Receipt persistence. This is a narrow lifecycle/ownership correction; it does not redesign the approved Hybrid Architecture.

## Explicitly not authorized by these decisions

Automatic publishing, guessed remotes, resetting branches/source, deleting ambiguous metadata, recreating Owner-removed Candidates, or using destructive rollback after ownership transfer.
