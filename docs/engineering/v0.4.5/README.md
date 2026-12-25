# LLM-Bridge v0.4.5 Engineering Record

**Status:** Implemented. See the [implementation status](implementation/implementation-status.md) and the [qualification matrix](verification/qualification-matrix.md) for the evidence and its limits.  
**Repository:** `rezahh107/LLM-Bridge`  
**Approved baseline:** `78cf41866b11bb9d18804b8e66c988fcbd6241a5`  
**Baseline root tree:** `1972065bfbc2d7508744a21e8f5d470d626d6056`  
**Source / target:** v0.4.4 → v0.4.5  
**Protocol:** 3 (frozen)

## Authority and scope

This workspace records the previously approved Hybrid Candidate Lifecycle and its accepted implementation contracts. It does not redesign the architecture, change Protocol 3, or authorize publication. The exact v0.4.5 Engineering Mission and accepted errata are preserved verbatim under [source-records](source-records/).

Precedence for implementation: approved Owner decisions and frozen architecture; accepted final clarifications/errata; the approved Engineering Mission; then historical proposals and candidate reports. Where older wording conflicts with later accepted errata, the later accepted source governs. Historical candidate packages are evidence only, not implementation baselines.

## Approved architecture

- **Mission Candidate:** the existing source Repository's Linked Worktree lifecycle. Mission Apply on main/master routes automatically to this Candidate; ordinary named branches retain Direct Apply. Persist the `REGISTERING` intent and cleanup prohibition before the first possible Git mutation.
- **Patch Candidate:** an independent Standalone Repository, initialized from the exact verified Source Bundle. It supports local review and commits without requiring a valid remote; it never guesses a publishing destination.
- The two Candidate lifecycles remain independent state machines. Shared low-level primitives do not merge their ownership, recovery, or terminal-state semantics.

## Key Owner decisions

No manual branch creation/switching; Protocol 3 unchanged; no automatic push, PR, merge, tag, release, or publication; remote optional; invalid/local remotes do not block local review; successful Patch Candidate handoff transfers ownership and prohibits Bridge destructive cleanup/recreation; GitHub Desktop launch is attempted only when its real CLI is available and launch failure does not reverse ownership.

## Document map

- [Hybrid lifecycle](architecture/hybrid-candidate-lifecycle.md)
- [Approved product decisions](architecture/approved-product-decisions.md)
- [Contract/source map](contracts/contract-source-map.md)
- [Candidate evolution](history/candidate-evolution.md)
- [Decision log](history/decision-log.md)
- [FND-10–FND-14](audits/fnd-10-to-fnd-14.md)
- [Qualification matrix](verification/qualification-matrix.md)
- [Traceability matrix](verification/traceability-matrix.md)
- [Implementation status](implementation/implementation-status.md)
- [Verbatim source records](source-records/README.md)

## Evidence discipline

Design acceptance is not implementation. Source inspection is not test execution. A test being present is not a passing test. Linux evidence is not Windows/NTFS qualification. GitHub Desktop bundled Git discovery is not actual Desktop application qualification. Implementation Complete, Qualification Complete, and Release Ready are separate gates. Only the qualification matrix asserts a gate.

## Source artifact gap

A standalone source artifact explicitly titled **Final Contract Clarification** was not located in the supplied project records available during this transfer. Related accepted provisions are preserved in Design Closure and subsequent Contract Errata, but this missing standalone artifact is not reconstructed or represented as recovered. Its status is **NOT RECOVERED**: see its [status record](contracts/final-contract-clarifications.md) and the [contract source map](contracts/contract-source-map.md).
