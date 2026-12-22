# Design Closure — Hybrid Candidate Lifecycle

**Status:** Approved; architecture frozen.  
**Full source:** [Verbatim Design Closure](../source-records/design-closure-hybrid-candidate-lifecycle.md)

The accepted design closes three essential issues: source identity must not follow mutable branch state; Patch Candidate must be an independent, recoverable Repository; and handoff must define a point after which Bridge loses destructive control.

Normative direction:
- Immutable Source Pin + self-contained Source Bundle.
- Mission Candidate remains the existing Linked Worktree model; no fundamental redesign.
- Patch Candidate is initialized independently from the verified Bundle, not cloned with shared object dependencies.
- Complete Git Metadata / Working Tree verification.
- Atomic same-volume directory activation with no-replace semantics.
- Recovery must be evidence-based; ambiguous ownership/data is preserved, not guessed.
- Source identity is exact Commit OID + Tree OID; branch name is provenance only.

This document is a summary index. The complete source is retained verbatim.
