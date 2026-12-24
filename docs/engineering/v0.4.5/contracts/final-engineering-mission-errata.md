# Final Engineering Mission Errata — Handoff Ownership and Mission Registration States

**Status:** Accepted; mandatory part of the v0.4.5 Engineering Mission.  
**Full source:** [Verbatim final Mission Errata](../source-records/final-engineering-mission-errata-handoff-ownership-registration-states.md)

The latest errata state that successful Patch Candidate directory Rename is the ownership boundary. Post-Activation Verification and Handoff Receipt persistence do not postpone this boundary. Once Rename succeeds, Bridge must not delete, rollback, restore, recreate or overwrite that Repository. Any later verification/receipt uncertainty must be reported and preserved non-destructively.

The errata also refine Mission Candidate registration states. Durable registration and the cleanup prohibition must be persisted before the first operation that may mutate Git. From the REGISTERING boundary onward, automatic Candidate discard is prohibited. Do not reinterpret the older Mission text in a way that delays ownership transfer until receipt completion.
