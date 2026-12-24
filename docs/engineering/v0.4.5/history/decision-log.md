# Decision Log — LLM-Bridge v0.4.5

| Decision | Status | Provenance | Effect |
|---|---|---|---|
| Hybrid Candidate architecture: Mission Linked Worktree + Patch Standalone Repository | Approved / frozen | Design Closure; Owner decisions | Preserve two independent lifecycles. |
| Exact source identity = Commit OID + Tree OID; ref is provenance only | Accepted contract | Design Closure | Do not retarget after branch movement. |
| Source Pin and independently verified self-contained Bundle | Accepted contract | Design Closure; Engineering Mission | Patch lifecycle depends on durable verified bundle, not mutable source branch. |
| Main/master auto-route; ordinary branches Direct Apply | Approved Owner decision | Design Closure; Mission | No manual branch switching. |
| Protocol 3 unchanged | Approved Owner decision | Owner decisions; Mission | Preserve compatibility. |
| No automatic push/PR/merge/release; remote optional | Approved Owner decision | Owner decisions; Mission | Local review/commit only; no guessed destination. |
| Patch Candidate handoff ownership boundary is successful Rename | Accepted final Mission Errata | Final Engineering Mission Errata | No Bridge destructive operation after Rename. |
| Mission Candidate REGISTERING is durable before first possible Git mutation | Accepted final Mission Errata / Mission | Mission and final errata | Automatic discard prohibited from REGISTERING onward. |
| Marker in dedicated Git Metadata path and remains inventoried | Accepted final clarification | Marker Integrity / State Registry | Marker is not Working Tree content, but integrity-controlled. |
| Complete phase-aware Git Metadata Inventory | Accepted implementation policy | Git Metadata Inventory Policy | No broad exclusion by filename or origin. |
| Expected Tree uses isolated Temporary Index + Temporary ODB | Accepted implementation clarification | Expected Tree / Metadata Integrity clarification | Candidate primary ODB and metadata remain unchanged during VERIFYING. |
| Windows Job Object has one exclusive operational handle, no inheritance/duplication | Accepted implementation clarification | Windows Job Object Handle Exclusivity | ACL/SID alone is not proof of process exclusivity. |
| FND-10 through FND-14 require individual evidence-based disposition | Mandatory Mission requirement | Engineering Mission | No design-only resolution claims. |
