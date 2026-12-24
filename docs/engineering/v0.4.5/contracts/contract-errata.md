# Contract Errata — Final Hybrid Lifecycle Closure

**Status:** Accepted; architecture unchanged.  
**Full source:** [Verbatim Contract Errata](../source-records/contract-errata-final-hybrid-lifecycle.md)

The accepted errata make the closed design executable and testable. They define Patch Candidate recovery evidence (Handoff Intent, Marker and Receipt), Mission Candidate external-modification guards, filesystem activation preconditions, state reconstruction and quarantine behavior, and regression criteria across the Patch Candidate (PC-R*), Mission Candidate (MC-R*) and Handoff (HO-R*) scenarios.

The errata explicitly avoid treating a path name, journal, marker, inode or file ID alone as proof of ownership. Uncertain states preserve data and stop automation. No Copy/Delete fallback is allowed for activation where native no-replace rename is required.

Later accepted marker/state, metadata, Expected Tree, Windows Job Object and final Mission Errata refine specific details and take precedence on explicit conflicts.
