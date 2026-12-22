# Qualification Matrix

**Current stage:** Documentation workspace only. No application implementation or runtime qualification was performed by this transfer.

| Gate / evidence | Requirement | Current evidence | Status |
|---|---|---|---|
| Exact Git baseline | Commit and root tree match approved values | GitHub Connector readback of commit, tree, pyproject version, Protocol 3 source guidance | VERIFIED REMOTELY |
| Implementation Complete | All modules/lifecycles/recovery implemented; regression suite passes | No v0.4.5 application code changed in this commit | NOT STARTED |
| Python 3.12 | Run project suite on supported Python 3.12 | Not executed in this transfer | NOT RUN |
| Linux qualification | Real filesystem descriptor-relative/no-replace operations and process drain | Not executed in this transfer | NOT RUN |
| Windows runtime | Native Windows APIs, Job Object, process tree, recovery | No Windows runtime available/used in this transfer | NOT RUN |
| NTFS | Positive runtime identification and real NTFS/reparse/ADS tests | Not executed | NOT RUN |
| GitHub Desktop | Real installed app/CLI handoff, open repository, local commit, no push | Not executed | NOT RUN |
| Protocol 3 | Existing valid snapshots/missions and round-trip regressions | No runtime tests in this transfer | NOT RUN |
| FND-10 | File identity reuse regression | Audit reproduction exists; no v0.4.5 fix/test evidence | OPEN |
| FND-11 | Recovery race and user-edit preservation | Audit reproduction exists; no v0.4.5 fix/test evidence | OPEN |
| FND-12 | Parent path swap containment | Audit reproduction exists; no v0.4.5 fix/test evidence | OPEN |
| FND-13 | Final attestation/false success | Audit reproduction exists; no v0.4.5 fix/test evidence | OPEN |
| FND-14 | External Git switch race | Audit reproduction exists; no v0.4.5 fix/test evidence | OPEN |
| Release Ready | Implementation + qualification + version mirrors + reproducible package/checksum/CI | Not attempted | NOT READY |

## Three independent completion gates

1. **IMPLEMENTATION COMPLETE** — authorized modules/state machines/recovery exist; existing tests preserved; new regression suite passes on available development environment; no critical defect hidden by skipped tests.
2. **QUALIFICATION COMPLETE** — Python 3.12, Linux, Windows/NTFS, Job Objects/process tree, real GitHub Desktop, local commit, exact-baseline end-to-end Mission Apply, Protocol 3, and all mandatory acceptance evidence complete; FND-10–FND-14 individually dispositioned.
3. **RELEASE READY** — prior two gates plus correct v0.4.5 version mirrors, reproducible operational package build, archive/source/checksum verification, CI evidence and Owner-facing workflow review.

Release Ready is not Release Published. Manual publication remains the only release boundary.
