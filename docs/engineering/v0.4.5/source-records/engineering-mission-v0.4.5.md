Engineering Mission صادر شد
مجوز Owner مبنای صدور این مأموریت است. Baseline نیز به‌صورت Read-Only با GitHub تطبیق داده شد:
- Repository: rezahh107/LLM-Bridge
- Commit: 78cf41866b11bb9d18804b8e66c988fcbd6241a5
- Root Tree: 1972065bfbc2d7508744a21e8f5d470d626d6056
- Source Version: v0.4.4
- Target Version: v0.4.5
- Mission Protocol: 3
یک نکتهٔ مهم در این ممیزی: Baseline فعلی ماژول مستقل Candidate ندارد؛ هستهٔ اجرایی عمدتاً در bridge.py متمرکز است. بنابراین مأموریت علاوه بر اصلاح نقاط موجود، ایجاد اجزای مستقل موردنیاز را نیز پوشش می‌دهد.

سند زیر مأموریت اجرایی SCE است. صدور آن به معنی اجرای تغییرات در همین پاسخ نیست.
ENGINEERING MISSION
LLM-Bridge v0.4.5 — Hybrid Candidate Lifecycle Implementation
Mission Owner: Project Owner
Engineering Executor: SCE
Repository: rezahh107/LLM-Bridge
Source Baseline: 78cf41866b11bb9d18804b8e66c988fcbd6241a5
Baseline Version: 0.4.4
Target Version: 0.4.5
Mission Protocol: 3
Mission Type: Implementation + Regression + Platform Qualification

1. Mission Authorization and Architectural Freeze
The Owner authorizes implementation of the previously approved Hybrid Candidate Lifecycle.

The architecture and all accepted contract clarifications are frozen.

SCE MUST NOT reopen, replace, simplify, or redesign the approved architecture.

The following contracts are mandatory implementation requirements:
1. Mission Candidate uses the existing Repository's Linked Worktree lifecycle.
2. Patch Candidate uses an independent Standalone Repository.
3. Source Snapshot identity is Commit OID + Tree OID, not a mutable branch name.
4. Source Pin uses conditional reference creation and deletion.
5. Patch Source Bundle must be self-contained, independently verified and durably persisted.
6. Patch Candidate uses the canonical state registry defined in the accepted Errata.
7. Mission Candidate REGISTERING is the boundary before the first possible Git mutation; automatic Candidate discard is prohibited from this point onward.
8. Handoff Marker is stored under the dedicated Git Metadata path:
   .git/bridge-meta/patch-candidate/handoff-marker.v1.json.
9. Git Metadata Inventory is phase-aware and complete. No broad exclusion for Git-generated or Bridge-owned files is permitted.
10. Expected Tree computation uses an isolated Temporary Index and Temporary Object Database.
11. The Candidate Primary Object Database must remain unchanged during VERIFYING.
12. Windows Git Process containment uses the accepted Job Object design with PROC_THREAD_ATTRIBUTE_JOB_LIST.
13. Process completion requires termination of the complete contained Process Tree, not merely exit of the root Git Process.
14. Same-user malicious Process isolation is explicitly outside the accepted Windows Threat Model.
15. Handoff and Owner Ownership are separate from implementation cleanup and Recovery.
The following prior decisions remain binding:
- No automatic Push.
- No automatic PR creation.
- No automatic Merge.
- No automatic Release.
- No guessed publishing destination.
- No automatic destructive operation after successful Patch Candidate Handoff.
- No automatic rollback, restore, overwrite, or recreation of an Owner-owned Repository.

2. Exact Implementation Baseline
SCE MUST obtain the Repository from the exact source commit:

78cf41866b11bb9d18804b8e66c988fcbd6241a5

Reference:
- Exact baseline commit
- Baseline bridge.py
- Baseline app.py
- Baseline tests
- Baseline Verify workflow
The exact recursive source tree was inspected and was not truncated.

The checkout MUST begin at the authorized commit. SCE MUST record:
- git rev-parse HEAD
- git rev-parse HEAD^{tree}
- git status --porcelain=v2 --untracked-files=all --ignored=all
- Git Version
- Python Version
- Operating System and filesystem details
Expected identity:
HEAD = 78cf41866b11bb9d18804b8e66c988fcbd6241a5
TREE = 1972065bfbc2d7508744a21e8f5d470d626d6056
If the baseline does not match, stop. Do not silently substitute another commit, branch, tag, or working tree.

No unrelated source modifications may be incorporated into this mission.

3. Baseline Code Areas and Required Changes
3.1 Existing Runtime
bridge.py
This is the current primary execution module.

The following existing functions require review and implementation changes:
Existing component	Required work
git_executable()	Preserve existing Git discovery; support controlled Git execution and the existing GitHub Desktop Git fallback.
git()	Replace the limited Environment cleanup with the accepted Effective Git Configuration and supervised Process execution policy.
identity()	Preserve Protocol 3 compatibility while supporting absent or unusable Network Remotes.
git_state()	Support regular repositories and validated Linked Worktrees. Resolve Git Directory and Common Directory explicitly.
snapshot()	Implement Source Snapshot identity, qualification and pin/bundle workflow where required.
capture_handoff()	Include every required portable runtime module in the specialist handoff package.
mission()	Remove the main/master prohibition. Work must be possible from any existing named branch.
apply()	Implement automatic protected-branch routing to Mission Candidate; preserve ordinary-branch Direct Apply.
recovery_path()	Resolve the correct per-worktree Git Directory instead of assuming .git is always a directory.
require_ready()	Preserve existing Direct Apply Recovery and integrate the separate Candidate lifecycle checks.
verify_commit_effect()	Preserve current content conversion validation and integrate the independent Expected Tree/Working Tree verification model.
main()	Preserve existing CLI commands and Protocol 3 behavior; add only the necessary explicit Candidate operations.
The existing git() wrapper currently uses:
-c core.fsmonitor=false
This is insufficient for the approved isolation policy.

The implementation must replace it with the complete controlled Environment, Command-Scope Overrides, Effective Configuration audit and Process Supervision contract.
app.py
Required changes:
- Remove user-facing instructions requiring a dedicated branch.
- Permit selection and operation from any existing named branch.
- Preserve the existing Select Repository, Sync, Capture and Apply actions.
- Display Candidate identity, state and local filesystem path where Candidate routing occurs.
- Provide an explicit Open Candidate folder action for Mission Candidate.
- Record OWNER_OWNED durably before attempting to launch the folder opener.
- Never reverse ownership if the folder-opening operation fails.
- Preserve existing worker lifecycle, error display, Copy Result and commit-message behavior.
- Do not silently change Direct Apply behavior on ordinary branches.
The GUI MUST clearly distinguish:
- Direct Apply completed.
- Mission Candidate ready for Owner review.
- Candidate requires review.
- Recovery or cleanup is pending.
- Candidate is Owner-owned.
- Patch Candidate successfully handed off.

4. Required New Runtime Components
The exact baseline contains no standalone Candidate Lifecycle modules.

SCE must add the following components, keeping bridge.py as the stable public façade.
New file	Responsibility
git_runtime.py	Controlled Git executable, Environment, configuration overrides, subprocess invocation and operation records.
candidate_registry.py	Durable state journals, identity records, sequence validation, crash reconstruction and terminal-state enforcement.
filesystem.py	Common path/identity API and platform-neutral filesystem contract.
linux_runtime.py	Linux directory-handle operations, path containment and no-replace activation.
windows_runtime.py	Windows Job Objects, Process containment and Windows filesystem primitives.
source_snapshot.py	Source qualification, pin creation, bundle production, verification and durable persistence.
git_metadata.py	Complete phase-aware Git Metadata Inventory and reconciliation.
verification.py	Temporary Index, isolated Temporary Object Database, Expected Tree and Working Tree verification.
mission_candidate.py	Mission Linked Worktree lifecycle and registration guard.
patch_candidate.py	Patch Standalone Repository lifecycle, verification, activation and Handoff.
The responsibilities may be internally factored further, but no module may silently bypass the shared safety contracts.

Avoid introducing unnecessary third-party dependencies. The current pyproject.toml declares no runtime dependencies. Prefer Python 3.12 standard-library facilities and explicit OS API integration.

If an additional dependency is technically unavoidable, document its purpose, version constraints, security implications and packaging requirements before integrating it.

5. Mission A — Git Runtime and Configuration Isolation
Priority: P0 — foundational dependency

Implement the common Git execution layer before implementing Candidate lifecycles.
Requirements
1. Every Bridge-controlled Git subprocess MUST pass through git_runtime.py.
2. Build the subprocess Environment from an explicit Allowlist.
3. Remove inherited Repository-routing variables and injected Git Configuration variables.
4. Isolate Global and System Git Configuration.
5. Apply explicit Command-Scope overrides.
6. Audit Effective Configuration using the actual subprocess Environment.
7. Enforce the approved Hooks, fsmonitor, Attributes, Filters, Diff, Merge and Remote Helper restrictions.
8. Disable external Prompt and Editor execution during Bridge operations.
9. Use command-specific Operation Profiles.
10. Record arguments, Environment Policy ID, Process Identity, permitted metadata effects and Expected Postconditions.
At minimum, the implementation must handle:
- GIT_DIR
- GIT_WORK_TREE
- GIT_COMMON_DIR
- GIT_INDEX_FILE
- GIT_OBJECT_DIRECTORY
- GIT_ALTERNATE_OBJECT_DIRECTORIES
- GIT_CONFIG_PARAMETERS
- GIT_CONFIG_COUNT
- GIT_CONFIG_KEY_*
- GIT_CONFIG_VALUE_*
- Global and System Configuration
- Includes and Conditional Includes
- core.hooksPath
- core.fsmonitor
- Git Attributes
- Clean/Smudge/Process Filters
- External Diff and Merge Drivers
Repository-level Configuration MUST NOT be treated as neutral merely because the parent Environment is controlled.

Patch Candidate and Mission Candidate must retain their approved isolation differences:
- Patch Candidate: independent Repository Configuration and Object Store.
- Mission Candidate: shared Repository/Common Directory; controlled subprocess operations and external modification guards.
Acceptance
- Effective Configuration observed inside actual Git subprocesses matches the approved Policy.
- Sentinel Hooks, Filters, fsmonitor and external drivers do not execute.
- Invalid or unsupported Configuration is rejected before the affected mutation.
- Existing Sync behavior and its SSH/signature trust model remain intact.
- Tests run using the actual Git executable selected by Bridge.

6. Mission B — Source Snapshot, Pin and Bundle Persistence
Priority: P0

Implement the approved Source Snapshot design in source_snapshot.py.
Required sequence
1. Capture exact Source Commit OID and Tree OID.
2. Record Repository identity, Object Format and source ref provenance.
3. Inspect HEAD, Index, Tracked, Untracked and Ignored state.
4. Reject dirty or unsupported Source states according to the approved policy.
5. Detect unsupported Index flags.
6. Record Source Qualification evidence.
7. Create the temporary pin:
refs/bridge/pins/<snapshot-id>
using conditional create-only reference semantics.
8. Revalidate Source state and exact Commit/Tree identity.
9. Create a self-contained Git Bundle from the pinned Commit.
10. Verify the Bundle independently in an empty Repository.
11. Import and verify Commit, Tree and Object Closure.
12. Persist the Bundle durably using no-replace activation.
13. Verify the persisted Bundle digest.
14. Remove the Source pin only through conditional deletion against the exact recorded OID.
Recovery
Implement the approved Recovery rules for:
- Interrupted pin creation.
- Dirty Source detected after initial qualification.
- Branch movement before qualification completion.
- Bundle creation interruption.
- Partial Bundle persistence.
- Successful persistence followed by interrupted pin deletion.
- Missing or unexpectedly changed pin.
- Conflicting or missing Bundle evidence.
Never use stash, reset, checkout, cleanup or destructive Source repair as an automatic recovery shortcut.

Once BUNDLE_PERSISTED is durable and independently verified, Patch Candidate work must no longer depend on the original Source branch or Repository.

7. Mission C — Mission Candidate Linked Worktree
Priority: P0

Implement in mission_candidate.py.

This lifecycle is not the Patch Candidate lifecycle.
Trigger
The existing Protocol 3 Mission Apply operation must inspect the selected Source branch.
main/master:
    Mission Candidate Linked Worktree

ordinary named branch:
    Existing Direct Apply
Branch classification is case-insensitive for exactly main and master.

The Owner must not create or switch branches manually.
Candidate branch
Create automatically:
bridge/mission-candidate/<candidate-id>
The branch must be create-only. Existing Branch References must never be reset or overwritten.

The Worktree must be created from the exact Source Commit verified for the Mission.
Critical .git requirement
The baseline git_state() and recovery_path() assume .git is a directory.

A Linked Worktree may contain a .git file pointing to its per-worktree Git Directory.

The implementation MUST resolve and verify:
- Worktree root.
- .git pointer.
- Per-worktree Git Directory.
- Common Directory.
- Worktree registration.
- HEAD symbolic ref and OID.
- Branch Reference OID.
- Index fingerprint.
- Tracked file inventory.
- Untracked and ignored inventory.
- Transaction Journal and recovery location.
Never infer Repository identity from the .git pathname alone.
REGISTERING boundary
Before the first operation that may mutate Git:
1. Persist the REGISTERING Intent.
2. Record Branch and Worktree path identity.
3. Persist cleanup_prohibited=true.
4. Record expected Source Commit and Worktree identity.
5. Only then invoke the first Git mutation.
From REGISTERING onward, automatic Candidate discard is prohibited.

This restriction applies even when git worktree add exits abnormally or partially creates Branch/Worktree Metadata.
Required state flow
REQUESTED
    ↓
CREATING
    ↓
REGISTERING
    ↓
REGISTERED
    ↓
APPLYING
    ↓
READY_FOR_OWNER_REVIEW
    ↓
OWNER_OWNED
Exceptional states:
- CREATION_FAILED
- REVIEW_REQUIRED
- CLEANUP_PENDING
READY_FOR_OWNER_REVIEW is not ownership transfer.

The existing GUI's explicit Open Candidate folder action is the Owner Handoff event:
1. Record OWNER_OWNED durably.
2. Preserve the Candidate.
3. Attempt to open it.
4. If opening fails, retain Owner Ownership and display the exact path.
Registration Recovery
Handle all of the following:
- Crash before git worktree add.
- Crash during git worktree add.
- Branch created but Worktree registration incomplete.
- Worktree registered but outcome not persisted.
- External Git/GitHub Desktop activity during registration.
- Candidate path replaced or redirected.
- .git pointer and Worktree registration mismatch.
- Source/Common Directory changed.
- Owner edits Candidate before explicit Handoff.
If ownership cannot be proven, transition to REVIEW_REQUIRED.

Do not delete partial Branches, Worktree registration, Candidate directories or user data automatically.

A narrowly scoped rollback of Bridge-owned Apply changes is allowed only when every affected change is proven to belong to that transaction and no independent external modification exists.

This rollback MUST NOT discard the Candidate.

8. Mission D — Patch Candidate Standalone Repository
Priority: P0

Implement in patch_candidate.py.

Patch Candidate is a separate lifecycle and must not be an implicit fallback for Protocol 3 Mission Apply.

It must use an independent Git Repository with its own:
- .git Directory.
- Common Directory.
- Object Database.
- Index.
- References.
- Configuration.
- Branch.
No shared Worktree registration, Object Alternate or Source Common Directory is permitted.
Branch
Create automatically:
bridge/patch-candidate/<candidate-id>
No manual branch creation or switching is required.

No tracking branch or upstream may be created.
Remote Policy
A valid canonical network Remote is optional.

A Remote may be retained only when its destination is unambiguous and conforms to the accepted HTTPS/SSH policy.

Reject or omit:
- Local paths.
- Relative paths.
- UNC destinations.
- file://.
- Credential-bearing URLs.
- Ambiguous multiple URLs.
- Unsafe push URLs.
- Untrusted Remote Helpers.
If no valid Remote exists:
- Create the Standalone Repository locally.
- Create its Branch.
- Permit review and local commits.
- Do not guess a publication destination.
- Do not attempt Push.
Preserve Protocol 3 compatibility.

The existing origin field remains available in Protocol 3. New snapshots without a usable canonical Network Remote may represent this state with an empty origin value. Existing valid Protocol 3 missions with populated credential-free origin values MUST continue to work.
Handoff
Use the approved staging and Ready paths under the Patch Candidate data root.

Staging and Ready must be on the same Volume.

Activation requires:
- Verified Candidate Directory Identity.
- Verified Git Metadata.
- Expected Tree.
- Working Tree Byte Inventory.
- Durable Marker.
- Durable Handoff Intent.
- Native No-Replace Rename.
After successful Rename, run independent Post-Activation checks and register the Handoff Receipt.

Only then transition to OWNER_OWNED.
Desktop launch
After successful Patch Candidate Handoff:
- Discover the real GitHub Desktop CLI from the actual installation.
- When available, attempt:
github "<absolute-candidate-path>"
- Do not guess an executable path.
- Do not infer successful GUI activation from process creation alone.
- A launch failure must not rollback, invalidate or delete the Candidate.
- The exact local path must remain visible and available.
After Handoff, Bridge MUST NOT automatically delete, rollback, restore, overwrite or recreate the Repository.

9. Mission E — Canonical Patch Candidate State Registry and Recovery
Priority: P0

Implement the accepted registry exactly.

Canonical states:
BUNDLE_PERSISTED
ALLOCATING
CLONING
CLONED_UNVERIFIED
BASELINE_VERIFIED
BRANCH_READY
TRANSFORMING
TRANSFORMED
VERIFYING
READY_STAGED
HANDOFF_PENDING
OWNER_OWNED
OWNER_ACTIVE
OWNER_REMOVED
HANDOFF_UNKNOWN
QUARANTINED
BASELINE_VERIFIED is retained.

CLONED_UNVERIFIED remains the preceding state.

The mandatory transition is:
CLONED_UNVERIFIED
        ↓
BASELINE_VERIFIED
        ↓
BRANCH_READY
Recovery principles
- State is reconstructable only from mutually consistent durable evidence.
- Journal alone does not prove filesystem ownership.
- Marker presence alone does not prove Candidate integrity.
- Directory name alone does not prove Candidate identity.
- File ID/Inode alone does not prove uninterrupted ownership.
- Ambiguous data must be preserved.
- HANDOFF_UNKNOWN and QUARANTINED stop automation.
- OWNER_REMOVED is terminal.
- No automatic Candidate recreation after Owner removal.
- No automatic Rollback/Cleanup after OWNER_OWNED.
The full previously approved Recovery table and all corresponding transitions are acceptance requirements.

10. Mission F — Git Metadata Inventory
Priority: P0

Implement git_metadata.py.

The Inventory must be complete and phase-aware.

It must distinguish:
1. Stable Git Metadata.
2. Git-generated or transaction-temporary Metadata.
3. Bridge-owned Metadata.
Every Entry must carry:
- Relative Path.
- Category.
- Ownership.
- Object Type.
- File Identity.
- Volume Identity.
- Size.
- Digest.
- Semantic Validation.
- Lifecycle State.
- Operation ID, when applicable.
- Permitted Mutation Scope.
Implement explicit rules for:
- HEAD
- config
- index
- index.lock
- config.lock
- packed-refs
- packed-refs.lock
- FETCH_HEAD
- ORIG_HEAD
- logs/
- Loose Objects
- Pack Objects
- Temporary Object/Pack files
- References and Reference Locks
- Merge/Rebase/Cherry-pick Metadata
- Alternate Object Database files
- .git/bridge-meta/patch-candidate/handoff-marker.v1.json
Do not accept a file merely because Git normally creates it.

A temporary file is permitted only while its registered Git Operation is active and the Operation Profile explicitly allows it.

After Process Tree Drain, reconcile all changes against Expected Postconditions.

Any unexpected addition, replacement or removal must stop the Candidate lifecycle.
Post-Handoff
After OWNER_OWNED, ordinary Owner Git activity must not trigger destructive Bridge Recovery or invalidate ownership.

Do not delete Owner-created:
- index.lock
- config.lock
- FETCH_HEAD
- ORIG_HEAD
- Reflogs
- References
- Objects
- Pack files
The Marker remains auditable but its modification after Handoff must not trigger Marker recreation or destructive repair.

11. Mission G — Expected Tree and Verification Object Isolation
Priority: P0

Implement in verification.py.

Use the accepted Isolated Verification Object Database design.
Required architecture
Bridge Private Data
└── verification/
    └── <candidate-id>/
        └── <verification-id>/
            ├── operation.json
            ├── expected-manifest.json
            ├── index
            └── objects/
During VERIFYING:
- Candidate Index remains unchanged.
- Candidate Primary Object Database remains unchanged.
- Candidate References and Reflogs remain unchanged.
- Candidate Configuration remains unchanged.
- Temporary Index and Object Database are independent.
- Candidate ODB is read-only Alternate input.
- Verification-generated Objects are written only to the Temporary Object Database.
Use the approved operation:
1. git read-tree from the verified Baseline Tree into Temporary Index.
2. Hash Expected Output Bytes.
3. Write new Blobs only to Temporary ODB.
4. Apply expected additions, modifications and deletions to Temporary Index.
5. Run git write-tree.
6. Independently verify the Expected Tree OID and Object Closure.
7. Independently materialize and compare the Working Tree Bytes.
8. Persist the Verification Result.
Candidate Metadata Inventory before and after Verification must match.

Verification ODB must have its own complete Inventory.

Crash during Verification must not cause temporary Objects to be copied into Candidate ODB or old Candidate Metadata to be restored from an ambiguous backup.

A new Verification ID and clean Workspace must be used for uncertain or interrupted calculations.

Expected Tree computation must be reproducible from the same Baseline, Manifest, Byte Content, Mode, Attributes/EOL Policy, Git Version and Object Format.

12. Mission H — Filesystem and Platform Safety
Priority: P0

Implement the shared filesystem.py contract and the relevant platform implementations.
Linux
Use:
- Directory-relative operations.
- openat2 where required.
- RESOLVE_BENEATH and RESOLVE_NO_SYMLINKS as applicable.
- renameat2(RENAME_NOREPLACE) for activation.
- File and directory durability operations.
- Process supervision proving all managed descendants have terminated.
If required kernel/filesystem primitives are unsupported, fail closed.

Do not use Copy/Delete as a replacement for atomic activation.
Windows
Use native Windows Handle APIs through the approved Windows Runtime.

Required:
- CreateFileW
- FILE_FLAG_OPEN_REPARSE_POINT
- FILE_FLAG_BACKUP_SEMANTICS
- File/Volume Identity checks
- Reparse Tag Inspection
- FindFirstStreamW / FindNextStreamW
- Handle-relative path validation
- SetFileInformationByHandle
- FILE_RENAME_INFO
- ReplaceIfExists = FALSE
- Same-Volume activation
Reject:
- Unexpected Reparse Points
- Junction/path redirection
- Unsupported Named ADS
- Reserved device names
- Case-only and Unicode path collisions
- Invalid trailing spaces/dots
- Colon/ADS path syntax
- Unsupported Symlinks and Gitlinks
- File/Directory conflicts
No fallback to unsafe path-string operations.

No Cross-Volume Copy/Delete activation.

NTFS must be positively identified at runtime during qualification. Do not assume a Windows CI runner uses NTFS without checking its actual filesystem.

13. Mission I — Windows Job Object and Process Completion
Priority: P0 — Windows Critical

Implement in windows_runtime.py and git_runtime.py.

Use the accepted Job Object policy.
Required Job policy
Per Git Operation:
- Unique unpredictable Local\LLMBridge.Job.<random-id> name.
- Explicit Security Descriptor.
- Current Logon SID ACL.
- JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE.
- No Breakaway.
- Non-Inheritable Job Handle.
- One operational Bridge-owned Job Handle.
- No DuplicateHandle distribution.
- No Job Handle in inherited Git Process Handle List.
- Assignment through PROC_THREAD_ATTRIBUTE_JOB_LIST.
- Root creation suspended.
- Verify Job Membership before Resume.
- Record Process Identity and Creation Time.
Same-user malicious Processes remain explicitly outside the Threat Model. Do not claim ACL-level Process Exclusivity.
Launch and Recovery Records
Implement all accepted operation records:
- JOB_CREATE_INTENT
- JOB_CREATED
- PROCESS_CREATE_INTENT
- ROOT_CREATED_SUSPENDED
- ROOT_RESUME_INTENT
- ROOT_RESUMED
- LAUNCH_GATE_CLOSED
- VERIFY_PROCESS_TREE_DRAINED
Process completion
Post-Operation Reconciliation is permitted only after:
1. Root Process exit has been observed.
2. Root Exit Status is recorded.
3. Launch Gate is closed.
4. Job Identity and Security Policy are verified.
5. QueryInformationJobObject reports ActiveProcesses == 0.
6. No uncontained or Breakaway Child Process exists under the accepted Process Creation Model.
7. The Drain Evidence is durably recorded.
TerminateJobObject success alone is not completion proof.
Crash Recovery
Distinguish:
- Job absent and no process launch could have occurred.
- Job absent after a recorded Root Process creation.
- Job present with active Process descendants.
- Job present with zero active descendants.
- Access Denied.
- Invalid or mismatched Job Identity.
- Unknown launch outcome.
Access Denied is never equivalent to Job Not Found.

Unknown ownership or launch status must not permit Reconciliation.

14. Mission J — UI and Product Behavior
Priority: P1 — depends on lifecycle APIs

Preserve the existing UI and add Candidate awareness.

Mandatory product behavior:
User operation	Required behavior
Start from any existing named branch	Accepted
Capture on main or master	Accepted
Specialist generates Protocol 3 mission from main or master	Accepted
Apply Mission on main or master	Automatically use Mission Candidate
Apply Mission on ordinary branch	Preserve Direct Apply
Patch Candidate creation	Automatically create its own local branch
No usable Remote	Continue local Candidate workflow
Owner opens Mission Candidate folder	Persist Owner Handoff before launch
Patch Candidate Handoff	Automatically attempt GitHub Desktop CLI when available
Desktop launch failure	Preserve ownership and exact Candidate path
Local Owner Commit	Supported
Push/PR/Merge/Release	Never automatic
Do not introduce a new external Mission Protocol.

Do not silently reinterpret an existing valid Protocol 3 Mission.

If no valid canonical Network Remote exists, represent the no-network state through the Protocol 3 origin field as an empty string. Existing valid Protocol 3 snapshots and missions with credential-free populated origin values remain accepted.

Do not convert an invalid/local Remote into a guessed network destination.

15. Mission K — Packaging and Versioning
Priority: P1

Target version is 0.4.5.

Update the version authority and its mirrors:
- pyproject.toml
- uv.lock
- bridge.py version constant
- README.md
- RELEASE_NOTES.md
- CHANGELOG.md
- docs/RELEASE.md
- .github/workflows/release.yml version examples, where appropriate
Preserve:
- Python requirement >=3.12,<3.13.
- Python 3.12 runtime qualification.
- Mission Protocol 3.
- Existing archive format.
- Existing checksum verification.
- Existing manual release publication boundary.
Runtime module packaging
The baseline capture_handoff() currently packages bridge.py and SPECIALIST.md.

After modularization, every module required by the specialist-side CLI must be included in the specialist ZIP.

The operational release package must also contain all runtime modules.

Update:
- capture_handoff() in bridge.py
- scripts/release_package.py CONTENTS
- tests/qualify_delivery.py
Use an explicit runtime module manifest. Do not rely on copying every .py file in the directory.

Package verification must compare the actual archived runtime module bytes with the exact committed source bytes.

Do not modify release publication behavior to publish automatically.

Do not create a tag or GitHub Release.

16. Mission L — Regression and Qualification Tests
Priority: P0

Preserve the existing test suite and add dedicated suites.

Expected new test files:
tests/test_git_runtime.py
tests/test_source_snapshot.py
tests/test_mission_candidate.py
tests/test_patch_candidate.py
tests/test_git_metadata.py
tests/test_verification.py
tests/test_filesystem.py
tests/test_windows_process.py

tests/qualify_candidate_lifecycles.py
tests/qualify_windows_ntfs.py
tests/qualify_github_desktop.py
Existing files requiring extension:
- tests/test_bridge.py
- tests/test_sync.py
- tests/qualify_operation.py
- tests/qualify_desktop_git.py
- tests/qualify_delivery.py
Required regression categories
A. Baseline and Protocol
- Exact baseline identity enforcement.
- Existing valid Protocol 3 snapshots and missions.
- UTF-8 BOM compatibility.
- Binary payloads.
- CRLF/LF handling.
- Existing Snapshot/Unpack/Mission/Apply workflow.
- Two or more consecutive exchange rounds.
- Existing Direct Apply on ordinary branch.
- Existing Sync behavior.
B. Branch Routing
- main Mission Apply automatically creates Mission Candidate.
- master Mission Apply automatically creates Mission Candidate.
- Mixed-case Main/Master classification.
- Ordinary named branch remains Direct Apply.
- No manual branch creation or switching.
- Detached HEAD rejection with explicit reason.
- Existing Branch Reference collisions never get overwritten.
- Exact Source Commit used despite later branch movement.
C. Mission Candidate Registration
Test every failure point around REGISTERING:
- Before first Git Mutation.
- During git worktree add.
- After Branch creation.
- After Worktree registration.
- Before durable REGISTERED.
- After durable REGISTERED.
- External Git activity.
- GitHub Desktop opening/closing Candidate.
- Candidate path replacement.
- .git pointer mismatch.
- Common Directory mismatch.
- Restart and Recovery.
Prove no automatic Candidate Discard from REGISTERING onward.
D. Patch Candidate
- Independent .git Directory.
- Independent Common Directory.
- Independent Object Database.
- No Alternates.
- Automatic local branch.
- No upstream.
- No Remote.
- Valid HTTPS Remote.
- Valid SSH Remote.
- Local Remote.
- Invalid Remote.
- Ambiguous Remote.
- Unsafe push URL.
- Local Commit.
- Review after Handoff.
- GitHub Desktop launch success and failure.
- Owner removal before Desktop launch.
- Recovery for every Canonical state.
- No Candidate recreation after Owner removal.
E. Metadata Integrity
Use real Git subprocesses and actual filesystem state.

Test all approved metadata categories, including:
- index.lock
- config.lock
- packed-refs
- FETCH_HEAD
- ORIG_HEAD
- logs/
- Loose Objects
- Pack Objects
- Temporary Object Files
- References and Ref Locks
- Marker
- Unknown files
- Missing stable files
- Replacement with same content but different File Identity
Verify phase-specific allowances and Post-Handoff Owner activity.
F. Expected Tree
- Temporary Index is independent.
- Temporary ODB is independent.
- read-tree, hash-object and write-tree use the intended paths.
- Candidate ODB remains unchanged.
- Expected Tree is deterministic.
- Object Closure is complete.
- Unknown Verification ODB objects are detected.
- Interrupted Verification recovers without destructive cleanup.
- Post-Activation Expected Tree and Working Tree Bytes are verified separately.
G. Effective Git Configuration
Test malicious/surprising settings at:
- System scope.
- Global scope.
- Local scope.
- Worktree scope.
- Command scope.
- Environment injection.
- Conditional Includes.
- Hooks.
- fsmonitor.
- Filters.
- Diff and Merge Drivers.
- Credential and Remote Helpers.
Observe the configuration inside the actual subprocess.
H. Windows Filesystem
Run on a positively identified NTFS volume.

Test:
- Symlinks.
- Junctions.
- Reparse Points.
- Parent Directory swaps.
- ADS enumeration.
- Zone.Identifier behavior.
- Reserved Windows names.
- Case collisions.
- Unicode collisions.
- Trailing dots/spaces.
- File/Directory conflicts.
- Handle-relative mutation.
- File ID replacement.
- Same-volume No-Replace Rename.
- Existing Destination.
- Crash immediately before and after activation.
- Post-Activation Verification.
- Owner deletion before Desktop launch.
I. Windows Job Objects
Test:
- Job creation.
- DACL.
- Logon SID.
- Job Limits.
- Handle Non-Inheritance.
- No DuplicateHandle.
- Process suspended creation.
- PROC_THREAD_ATTRIBUTE_JOB_LIST.
- Root and descendant membership.
- Breakaway rejection.
- Root exit while Child remains active.
- ActiveProcesses.
- KILL_ON_JOB_CLOSE.
- Bridge Crash at every Journal/API boundary.
- Recovery Not Found versus Access Denied.
- Mismatched Job Identity.
- Drain verification.
- Nested Job limitations.
J. GitHub Desktop
The existing tests/qualify_desktop_git.py qualifies the bundled Desktop Git executable; it does not prove the GitHub Desktop application itself opens and manages the handed-off Repository.

Extend qualification to cover the actual Desktop installation:
1. Identify the real installation and CLI.
2. Open the actual Patch Candidate path through the CLI.
3. Verify that the application starts and recognizes the Repository.
4. Verify the local Branch.
5. Verify Candidate files.
6. Perform a local commit using the supported Desktop workflow or its actual bundled Git.
7. Confirm HEAD, commit content and clean Working Tree.
8. Confirm no Push occurred.
9. Run a fresh Snapshot and verify the committed files.
10. Test launch failure without invalidating Handoff.
A mock executable named github is not proof of GitHub Desktop integration.

17. Mandatory CI and Runtime Qualification
Extend .github/workflows/verify.yml.

Preserve the existing Ubuntu/Windows matrix and exact operational package checks.

Mandatory environment:
- Python 3.12.
- Git Version recorded.
- Windows OS Version recorded.
- Actual filesystem reported.
- NTFS explicitly detected for Windows filesystem qualification.
- GitHub Desktop Version and Package SHA-256 recorded.
- Linux filesystem and kernel capability details recorded where relevant.
The Windows qualification MUST run the Native Windows APIs.

A test that merely mocks CreateFileW, Job Object APIs, Rename or Reparse Point handling does not qualify runtime enforcement.

The Linux qualification MUST execute actual directory-handle and No-Replace filesystem operations.

If a required primitive is unsupported, the implementation must fail closed and record the limitation.

Real GitHub Desktop integration must be distinguished from bundled Git-only testing.

Where an interactive Desktop GUI cannot be qualified in hosted CI, record the separate actual Windows Owner acceptance evidence. Do not report the Desktop integration as fully qualified based only on a Git subprocess test.

18. FND-10 Through FND-14 — Mandatory Evidence-Based Disposition
These findings remain open or mitigated until their relevant implementation and tests have been completed.
Finding	Original issue	Required evidence
FND-10	Inode reuse can misidentify a replacement file as transaction-owned.	Replacement tests using identical content but independent File Identity; recovery must preserve ambiguous data.
FND-11	TOCTOU between final ownership check and filesystem replacement.	Real concurrent writer tests using the selected handle/conditional mutation mechanisms.
FND-12	Parent path replacement via Symlink/Junction/Reparse Point.	Real Linux path-race and Windows NTFS Reparse Point tests, including Parent Handle validation.
FND-13	False successful commit/Handoff after incomplete verification.	Independent Expected Tree, Working Tree Bytes, Git Metadata and post-activation verification evidence, including crash-window tests.
FND-14	External Git can alter shared refs and Worktree state despite Bridge's internal lock.	Concurrent Git/GitHub Desktop tests during Mission registration and operations; no destructive cleanup after drift.
Final status for each finding MUST be one of:
- RESOLVED — implementation and reproducible relevant qualification prove the scoped failure no longer occurs.
- MITIGATED — risk is reduced, but a documented residual limitation remains.
- OPEN — evidence is missing, implementation is incomplete or the failure is still reproducible.
Do not label a finding RESOLVED because documentation or code contains a proposed safeguard.

Do not collapse all five findings into one overall status.

19. Preservation and Non-Regression Requirements
The following behavior must remain intact unless explicitly changed by this mission:
- Protocol 3 parsing and serialization.
- Existing Snapshot/Unpack/Mission workflow.
- Existing Apply behavior on ordinary branches.
- Existing verified rollback behavior for ordinary Direct Apply.
- Existing Sync semantics.
- Existing GitHub Desktop Git discovery.
- Existing file size and archive safety limits.
- Existing output and result diagnostics.
- Existing recovery blocking behavior.
- Existing package checksums and exact-source delivery process.
No broad refactor unrelated to the Candidate implementation is authorized.

All new runtime modules must be represented in packaging manifests and tests.

20. Evidence and Engineering Deliverables
SCE must provide:
A. Implementation Evidence
- Changed-file inventory.
- Commit-by-commit implementation summary.
- Module responsibility map.
- State transition implementation map.
- Recovery implementation map.
- Exact-baseline comparison.
- SHA-256 of produced operational package.
- Confirmation that no unrelated behavior was changed.
B. Reproducible Test Evidence
For every test suite:
- Exact command.
- Exit status.
- Test count.
- Passed/failed/skipped count.
- Failure details.
- Environment.
- Python Version.
- Git Version.
- OS Build.
- Filesystem.
- Relevant Windows API availability.
C. Mandatory Qualification Evidence
- Python 3.12.
- Linux regression.
- Windows runtime.
- NTFS.
- Windows Job Object.
- Windows filesystem APIs.
- ADS and Reparse Points.
- Effective Git Configuration.
- Git Metadata Inventory.
- Expected Tree and Temporary ODB.
- GitHub Desktop.
- Local Commit.
- Exact-baseline Mission Apply.
- Protocol 3 compatibility.
D. Failure and Limitation Report
Explicitly identify:
- Remaining open findings.
- Mitigated findings.
- Platform limitations.
- Unsupported filesystems.
- Unsupported Windows configurations.
- Process containment limitations.
- Concurrent Writer limitations.
- Any test that could not be executed.
An unavailable test is not a passing test.

A mocked platform implementation is not runtime qualification.
A source-level assertion is not evidence of actual OS enforcement.

21. Completion Gates
Three independent completion classifications are required.
Gate 1 — IMPLEMENTATION COMPLETE
Requires:
- All authorized implementation components present.
- Candidate state machines implemented.
- Required recovery paths implemented.
- Existing tests preserved.
- New regression suite passing on the available development environment.
- No known critical defect hidden by broad exception handling or skipped tests.
This gate does not establish Windows or Linux cross-platform qualification.
Gate 2 — QUALIFICATION COMPLETE
Requires:
- Python 3.12 qualification.
- Linux regression.
- Windows runtime qualification.
- Actual NTFS tests.
- Job Object and Process Tree tests.
- Real GitHub Desktop integration.
- Local commit verification.
- Exact-baseline End-to-End Mission Apply.
- All mandatory acceptance criteria supported by reproducible evidence.
- FND-10 through FND-14 individually dispositioned.
If mandatory evidence is missing, Qualification remains incomplete.
Gate 3 — RELEASE READY
Requires:
- Implementation Complete.
- Qualification Complete.
- Correct v0.4.5 version mirrors.
- Reproducible operational package build.
- Archive content verification.
- Exact source identity.
- Checksums.
- CI results for the release candidate commit.
- Documentation and Owner-facing workflow reviewed.
Release Ready is not equivalent to Release Published.

The existing manual publication process remains the only release boundary.

22. Explicit Prohibitions
SCE is not authorized to:
- Push any branch automatically.
- Create a Pull Request automatically.
- Merge any branch.
- Publish a Release.
- Create or move a release tag.
- Guess a Remote or publishing destination.
- Delete or replace an Owner-owned Patch Candidate.
- Recreate an Owner-removed Candidate.
- Automatically discard a Mission Candidate from REGISTERING onward.
- Reset a Branch or Source Repository to simplify Recovery.
- Delete ambiguous Git Metadata.
- Replace unsupported platform primitives with unsafe Copy/Delete fallbacks.
- Declare platform qualification complete without actual runtime evidence.
- Declare FND-10 through FND-14 resolved based only on design or source inspection.

23. Mission Completion Report Format
SCE must return a final report with these sections:
1. Executive Summary
2. Exact Source Baseline and Implemented Revision
3. Changed Files and Module Map
4. Mission Candidate Implementation
5. Patch Candidate Implementation
6. State and Recovery Coverage
7. Git Configuration and Metadata Enforcement
8. Expected Tree and Verification ODB
9. Windows Job Object and Process Completion
10. Linux and Windows Filesystem Qualification
11. GitHub Desktop and Local Commit Evidence
12. Protocol 3 Compatibility
13. Regression Test Results
14. FND-10 through FND-14 Dispositions
15. Unresolved Findings and Limitations
16. Implementation/Qualification/Release Readiness Classification
Every claim must be traceable to source, test output or actual runtime evidence.

24. Final Mission Instruction
Implement the approved Hybrid Candidate Lifecycle on the exact v0.4.4 baseline and target v0.4.5.

Preserve the frozen architecture and Owner decisions.

Prioritize correctness, crash safety, ownership integrity, real Windows behavior and reproducible evidence over implementation speed or apparent test coverage.

Do not claim success beyond the verified evidence.

The mission ends when the implementation and evidence are delivered with truthful completion classifications. Release publication remains a separate explicit Owner decision.




نقاط کنترلی که در اجرای مأموریت نباید از دست بروند
سه مورد از Baseline فعلی اهمیت ویژه دارند:
1. bridge.py:619 در mission() صریحاً main/master را رد می‌کند.
2. bridge.py:921 در apply() نیز همین محدودیت را دارد؛ ضمن اینکه اعمال فعلی مستقیماً روی Repository انتخاب‌شده انجام می‌شود.
3. bridge.py:267 و bridge.py:817 فرض‌هایی دربارهٔ ساختار .git دارند که برای Linked Worktree کافی نیستند.
همچنین tests/qualify_desktop_git.py در Baseline فقط Git همراه GitHub Desktop را آزمایش می‌کند، نه خود Desktop Application را. این فاصله در Mission به‌صورت مستقل پوشش داده شده است.
وضعیت صدور مأموریت
مورد	وضعیت
Authorization مالک	Received
معماری و قراردادها	Frozen
Baseline دقیق	Read-Only Verified
Engineering Mission	Issued
اجرای پیاده‌سازی در این پاسخ	انجام نشده
Push / PR / Merge / Release	انجام نشده
گام اجرایی اکنون با SCE است: شروع از Commit دقیق Baseline، اجرای فازهای وابسته به ترتیب، و ارائهٔ شواهد واقعی برای هر Gate. هیچ‌یک از سه سطح Implementation Complete، Qualification Complete و Release Ready نباید به‌جای دیگری گزارش شود.