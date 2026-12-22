# A-2 Independent Work — Non-Sync Git Call-Site and Runtime Mapping

**Repository:** rezahh107/LLM-Bridge  
**Branch:** feat/v0.4.5-hybrid-candidate-lifecycle  
**Inspected HEAD:** 64af3324ebfc1134f6f7ec131ee581a9da0b8faf  
**Approved baseline:** 78cf41866b11bb9d18804b8e66c988fcbd6241a5  
**Protocol:** 3, unchanged  
**Classification:** Read-only source analysis; no application source or test changes in this work package.

## 1. Scope and evidence boundary

This mapping implements the Owner's A-2 Independent Work Package boundary:

- Non-Sync Bridge operations are eligible for explicit Runtime integration.
- Existing Sync call sites and their current git() execution route remain unchanged.
- Fetch and Merge Runtime migration remain blocked pending actual Owner-environment trust-input identification and compatibility evidence.
- Credential Helper, interactive prompting and other credential-acquisition mechanisms remain unresolved and unauthorized by implication.
- Push, publication, PR, merge/release workflows, Protocol 3 and the approved Hybrid Candidate Lifecycle are unchanged.

The repository was inspected through the GitHub Connector at the exact HEAD above. The recursive tree was complete (truncated=false, 84 entries). Relevant source, tests, Mission records, Contract Errata, A-1 Runtime record, and workflow definitions were read.

The execution container contains the supplied SCE engineering guides but does not contain a repository checkout, .git directory, pyproject.toml, or LLM-Bridge ZIP. Runtime observed in the container: Python 3.13.5, Git 2.47.3, uv 0.10.0. The project contract requires Python >=3.12,<3.13. No project test was run. The GitHub Actions API returned no push or pull_request workflow run for this exact HEAD. This document therefore records source-derived mapping, not runtime qualification.

## 2. Non-Sync call-site inventory

### 2.1 Production Bridge paths

| ID | Source locus / caller | Git command(s) | Purpose and current behavior | Proposed Runtime Profile | Current dependency / blocker |
|---|---|---|---|---|---|
| NS-01 | bridge.py:269–289, git_state(); called by snapshot() and apply() | rev-parse --show-toplevel; remote get-url origin; rev-parse HEAD; symbolic-ref --short HEAD; ls-files -v -z; ls-files --stage -z; conditional status --porcelain=v1 -z --untracked-files=all --ignore-submodules=none | Establish repository root, Protocol 3 identity, branch/HEAD, supported index flags/stages and clean state. Shared helper: Sync also calls it. | read-only | A-1 profile supports these commands. Migration must be opt-in at the helper boundary so Sync callers continue using the existing git() path. Runtime config policy and facade error compatibility remain prerequisites. |
| NS-02 | bridge.py:324, verify_index_bytes(); called by snapshot() and apply() | hash-object --stdin-paths | Re-hash tracked working-tree bytes through Git's clean conversion rules and compare exact OIDs with index entries. Shared helper: Sync also calls it. | read-only | Profile permits read-only hash-object. Must preflight all relevant Attributes and effective config before execution so no external clean filter can run. Runtime must be passed explicitly to non-Sync calls; Sync default remains unchanged. |
| NS-03 | bridge.py:235–245, ignored(); called by Mission generation and Apply | check-ignore --no-index -z --stdin; in Work mode also --git-dir, --work-tree, core.excludesFile, core.ignoreCase | Evaluate ignore rules against the selected repository and, for Mission, the Work tree. Exit codes 0 and 1 are expected outcomes. | read-only plus explicit repository-context support | A-1 execute() validates args[0] as the command, so leading Git global options are rejected. It also rejects raw -c; provenance-bearing ConfigOverride must be used. A typed, validated Git-directory/Worktree context (or equivalent safe global-option API) is missing. |
| NS-04 | bridge.py:658, mission() | init --quiet --template= | Initialize a disposable temporary repository used only to evaluate ignore rules against Mission Work. | New temporary-init | A-1 has no init profile. Profile must restrict command/arguments, require a newly created disposable directory, disable templates, and assert initialization effects remain confined to that directory. |
| NS-05 | bridge.py:874, git_attributes(); used by Apply | check-attr -z --stdin <attribute> (currently used for filter) | Inspect effective per-path Git Attributes before/after applying a Mission. | read-only | A-1 supports check-attr. Apply needs a complete preflight for the accepted attribute policy, not only the current filter lookup. It must reject filter, ident, working-tree-encoding and other unsupported external behavior while preserving explicitly supported text/eol behavior. |
| NS-06 | bridge.py:902, verify_commit_effect() | hash-object -w --stdin-paths, with explicit temporary GIT_OBJECT_DIRECTORY | Ask Git to compute clean-converted blob OIDs while writing only into a disposable ODB; real index and primary object store must remain unchanged. | New object-write | A-1 read-only rejects -w; no narrow object-write profile exists. A-1 supports explicit RepositoryEnvironment.object_directory, but profile/validator must permit only this exact write form and reject alternates or primary-ODB routing. |
| NS-07 | bridge.py:904, verify_commit_effect() | rev-parse --show-object-format | Determine repository object hash algorithm for independent blob-OID calculation. | read-only | A-1 supports rev-parse; assert supported algorithm and use it consistently with the selected repository. |
| NS-08 | bridge.py:1006, Apply final verification | ls-files --others --exclude-standard -z | Verify that the exact set of new untracked paths equals the Mission additions after Apply. | read-only | A-1 profile supports ls-files; expected postcondition is exact set equality, not merely successful exit. |
| NS-09 | scripts/release_package.py:18–59 | rev-parse --verify HEAD; ls-tree -z <commit> -- <CONTENTS>; cat-file blob <oid> | Resolve exact checked-out commit, enumerate only approved release members, and read exact committed blob bytes for deterministic packaging. | Narrow release-read (or read-only with a distinct caller contract) | Direct Git subprocess bypasses A-1. The source script can be migrated independently once checkout/test execution exists. The operational ZIP and capture_handoff() must also include git_runtime.py if Bridge imports it; this packaging dependency belongs to Mission K/A-4 and is not silently included in this A-2 scope. |

### 2.2 Shared helper isolation boundary

The following existing helpers are shared by Sync and non-Sync paths:

- git_state() is called by snapshot(), apply(), and sync_repository().
- verify_index_bytes() is called by Snapshot, Apply and Sync.

Replacing the implementation of the global git() wrapper would migrate Sync accidentally. The safe integration shape is explicit Runtime injection at the non-Sync entry points and optional Runtime parameters on shared helpers. When no Runtime is supplied, Sync retains the current implementation. Do not change sync_hooks(), sync_attributes(), sync_repository(), or the Fetch/Merge call sequence in this package.

### 2.3 Non-production Git usage

| Path | Treatment |
|---|---|
| tests/test_git_runtime.py | Keep direct Git fixture/oracle calls independent of GitRuntime. |
| tests/test_bridge.py | Keep direct Git fixture creation and independent state oracle. Exercise the public Bridge path for behavior under test. |
| tests/test_sync.py | Keep direct Git fixture/oracle operations; Sync implementation remains unchanged. |
| tests/test_release.py | Keep independent fixture Git and exact blob oracle; exercise the release script through its real entry point. |
| tests/qualify_operation.py | Keep direct Git fixture/state oracle; it validates actual operational behavior. |
| tests/qualify_delivery.py | Keep direct ls-tree/cat-file oracle independent of the packaging implementation. |
| tests/qualify_desktop_git.py | Fixture setup currently uses bridge.git() for init/config/remote/add/commit, which are not appropriate production profiles. Move fixture setup to independent direct Git; use Bridge Runtime only for actual Desktop Git discovery/Bridge behavior under qualification. Do not widen production profiles merely to serve fixture setup. |
| .github/workflows/verify.yml, release.yml | Workflow/release-control Git commands are CI/release orchestration, not Bridge subprocess call sites. No workflow or publication behavior change is authorized here. |

## 3. Runtime Profile and execution contract

### 3.1 Existing A-1 profiles

| Profile | Existing command family | A-2 non-Sync use |
|---|---|---|
| read-only | rev-parse, remote get-url, symbolic-ref --short HEAD, ls-files, status, check-ignore, check-attr, hash-object (without -w), config, ls-tree, cat-file, rev-list, etc. | NS-01, NS-02, NS-03, NS-05, NS-07, NS-08; NS-09 only if a distinct release contract is not needed. |
| version-probe | --version / version | Runtime initialization only. |
| sync-fetch, sync-fast-forward | Network Fetch and fast-forward Merge command families | Not used or changed by this work package. |

### 3.2 Required narrow additions

| Profile/API | Allowed operation | Required guard |
|---|---|---|
| temporary-init | Only git init --quiet --template= | Require an existing empty disposable temp directory; no user repository path; no custom template; postcondition that Git metadata is created in the intended temp root only. |
| object-write | Only git hash-object -w --stdin-paths | Require explicit existing temporary ODB; reject inherited GIT_OBJECT_DIRECTORY and all alternates; reject other write commands/flags; verify each returned OID and object existence independently; assert the repository's primary ODB and index are unchanged. |
| release-read | rev-parse --verify, ls-tree, cat-file blob | Read-only, exact commit pinned by caller, approved CONTENTS allowlist, exact path/mode/type/OID checks, and byte-for-byte independent oracle. |
| Git global-option context | Only required --git-dir and --work-tree values for NS-03 | Typed/validated context, path containment and identity checks; do not permit arbitrary global options or raw -c strings. |

A profile is not an authorization to pass arbitrary arguments. Command validation must constrain argument forms, flags, target paths, repository context, and permitted metadata effects.

## 4. Environment policy for non-Sync operations

The non-Sync policy must follow Contract Errata §3.2–3.5 and must not inherit Sync SSH allowances.

| Input | Non-Sync policy |
|---|---|
| Parent Environment | Construct a new child mapping from a reviewed allowlist. Never pass os.environ wholesale. |
| Repository-routing variables | Drop inherited GIT_DIR, GIT_WORK_TREE, GIT_COMMON_DIR, GIT_INDEX_FILE, GIT_OBJECT_DIRECTORY, GIT_ALTERNATE_OBJECT_DIRECTORIES, GIT_NAMESPACE, GIT_PREFIX, GIT_CONFIG*, quarantine/graft/shallow and other Git control variables. Only explicit, recorded RepositoryEnvironment values may add narrowly required routing. |
| Global/System configuration | Suppress both scopes. Use a controlled empty global config and disable System config. Do not restore arbitrary parent Global/System config. |
| HOME / XDG | Use a temporary controlled home and temporary XDG_CONFIG_HOME; do not expose the Owner's SSH directory or user-level attributes/config to non-Sync Git. Ensure cleanup is bound to operation lifetime. |
| PATH | Replace inherited unrestricted PATH with a minimal trusted path appropriate to the platform and the explicitly selected Git executable. Do not rely on PATH for arbitrary helpers. |
| SSH / prompt / credentials | No SSH environment variables, GIT_SSH*, SSH_AUTH_SOCK, askpass, prompt, credential helper or network capability in non-Sync profiles. |
| Trace/config injection | Drop GIT_TRACE*, GIT_CONFIG_PARAMETERS, GIT_CONFIG_COUNT, indexed GIT_CONFIG_KEY_* / GIT_CONFIG_VALUE_*, and all unreviewed environment overrides. |
| Process controls | GIT_TERMINAL_PROMPT=0, GCM_INTERACTIVE=never, editor/sequence editor disabled, no pager, no inherited external diff/helper variables. |
| Runtime-owned routing | GIT_INDEX_FILE and GIT_OBJECT_DIRECTORY may be added only by explicit typed values and only for the profile that needs them. Never admit alternates. |

### 4.1 Required command-scope configuration

The A-1 profile currently applies core.fsmonitor=false, core.editor=: and sequence.editor=:. The non-Sync Contract Errata additionally require explicit, provenance-bearing command-scope settings:

- core.hooksPath: dedicated empty directory.
- core.fsmonitor=false.
- core.attributesFile: dedicated empty attributes file.
- core.autocrlf=false.
- core.eol: explicit platform/contract value.
- core.safecrlf=true.
- core.untrackedCache=false.
- --no-pager on applicable commands.
- Prompt/editor disabled.

Use ConfigOverride objects with provenance; never embed raw -c arguments in command arrays. For NS-03, the existing core.excludesFile and core.ignoreCase overrides must also be represented as explicit records.

The exact core.eol value and trusted PATH construction are platform-dependent implementation decisions to be derived from existing supported checkout behavior and verified on Linux and Windows; they are not grounds to change Protocol 3.

### 4.2 Effective configuration and Attributes enforcement

A-1 records effective configuration scope/origin, but the inspected implementation does not itself enforce the full Contract Errata deny policy. Before a non-Sync command that could read or write working-tree content:

1. Audit effective configuration with the same environment, repository context and overrides as the actual command.
2. Reject forbidden Local/Worktree includes and conditional includes; inspect actual source/origin, not only the final value.
3. Reject external clean/smudge/process filters, external diff/textconv drivers, custom merge drivers, remote helpers, core.worktree redirection, and prohibited credential/prompt configuration.
4. Use the dedicated empty global attributes file.
5. Inspect effective per-path Attributes. Reject filter, ident, working-tree-encoding and unsupported external behavior. Preserve only explicitly supported internal text/eol behavior.
6. Revalidate critical repository identity and relevant policy after any operation that could change metadata.

This preflight is especially important before NS-02 and NS-06: hash-object can invoke clean filters. The current Snapshot path calls verify_index_bytes() without first applying the full strict Attributes policy.

## 5. Postconditions and failure/process behavior

| Operation | Required postconditions | Failure behavior / evidence |
|---|---|---|
| NS-01 repository identity | Resolved top-level path equals selected repository; Protocol 3 repo/origin/HEAD/branch are exact; index entries and supported flags parse completely; clean state is empty when requested. | Reject before mutation. Preserve current user-facing rejection semantics and include operation ID/record where available. |
| NS-02 index byte verification | Returned OID sequence has same length/order as index entries and exactly equals expected staged OIDs. No index, HEAD, refs or primary ODB change. | Filter/config errors remain distinguishable; do not turn a Git failure into a false mismatch. |
| NS-03 ignore evaluation | Exit 0 means matched paths; exit 1 means no matches; stdout is NUL-parsed and exact path set is returned. Selected Git dir and Worktree are the intended temporary repository and Mission Work. | Treat only 0/1 as expected; other exits are errors. Never accept arbitrary directory context. |
| NS-04 temporary init | Successful init creates expected metadata under disposable temp root; no template content or external path is used. | Temp directory cleanup on every exit; preserve original failure if cleanup also fails. |
| NS-05 Attributes | NUL output is complete triplets; each requested path/attribute has one result; unsupported effective attributes are rejected before content hashing. | Preserve exact attribute/path in safe diagnostic; never execute external filter/driver. |
| NS-06 temporary ODB write | Each output OID matches independent Git blob computation under repository object format; all objects exist in designated temporary ODB; primary ODB, index, HEAD and working-tree bytes remain unchanged. | On failure, preserve process record/stderr digest and clean only the owned temporary ODB. Do not claim isolation from a mere returned OID. |
| NS-07 object format | Supported algorithm is returned and matches repository's actual format. | Reject unknown format; do not silently assume SHA-1. |
| NS-08 untracked inventory | Exact NUL-decoded set equals Mission additions; no other repository metadata changes. | Reject mismatch; preserve path-safe diagnostics. |
| NS-09 release read | Checked-out HEAD equals exact requested commit; ls-tree entries exactly match approved regular-file members; cat-file bytes equal independent blob oracle. | No checkout/ref/index writes; deterministic failure on missing, non-blob, wrong-mode or unexpected member. |

### 5.1 Runtime error/process contract gaps

The current A-1 implementation already returns an OperationRecord for completed Git commands and attaches it to non-zero-exit GitRuntimeError. However, inspection found these limits:

- Spawn failure occurs before an operation record exists.
- Timeout kills and waits for the root Git process only; no process-tree completion guarantee exists.
- Timeout errors do not carry a completed operation record.
- Non-zero-exit errors do not expose captured stderr as a structured field, while the existing Bridge wrapper maps specific stderr classes (filter, line-ending, fetch) to user-facing rejection messages.
- The current Runtime audit captures effective config but does not enforce all forbidden config/Attributes cases itself.
- Runtime version floor is 2.32.0, while Contract Errata requires Git >=2.36.0.
- Environment preserves parent HOME/USERPROFILE and PATH; Contract Errata requires temporary HOME/XDG and a restricted trusted PATH.
- Runtime currently has no temporary-init or object-write profile.

A-2 integration must preserve the current public Bridge contract: stdout bytes, accepted exit-code handling, input bytes, 120-second legacy timeout where applicable, Rejected boundary and specific diagnostic classes. Do not discard stderr or operation evidence. Full descendant-process containment is a separate Mission I dependency and must not be claimed by A-2.

## 6. A-1 dependency and blocker matrix

| Dependency | Required for | Current finding | Disposition |
|---|---|---|---|
| A-1 read-only profile | NS-01/02/03/05/07/08 | Exists and has relevant command names. Argument validator does not support leading global Git options for NS-03. | Partial prerequisite; API/context gap remains. |
| A-1 effective config audit | All non-Sync calls | Audit exists and records scope/origin, but full deny-policy enforcement and complete include/Attributes checks are not established. | Incomplete prerequisite. |
| A-1 environment isolation | All non-Sync calls | Allowlist exists, but HOME/XDG/PATH and required command-scope controls do not yet conform to Contract Errata. | Incomplete prerequisite. |
| Git minimum version | All Runtime operations | Runtime accepts 2.32.0; Errata requires >=2.36.0. | Direct A-1 conformance gap; correct before integration. |
| temporary-init profile | NS-04 | Missing. | New narrow profile required. |
| object-write profile | NS-06 | Missing; current validator rejects hash-object -w. | New narrow profile required. |
| Typed Git dir/Worktree context | NS-03 | Missing; arbitrary leading options rejected. | New API prerequisite. |
| Facade error preservation | All migrated calls | Runtime does not expose stderr on failure or record on spawn/timeout. | Extend error contract before Bridge integration. |
| Process-tree containment | Potential external child processes | A-1 only kills root process; Mission I owns full process-tree completion. | Do not claim full process containment; strict config/attribute prevention still required. |
| Operational package dependency | Bridge Snapshot/Apply after import | capture_handoff() packages bridge.py and SPECIALIST.md, not git_runtime.py; release CONTENTS also omits it. | Mission K/A-4 packaging prerequisite; no silent packaging change in this work package. |
| Local checkout + supported interpreter | Source implementation and tests | No checkout/ZIP in execution container; Python 3.13.5 observed, project requires 3.12.x. | Blocks actual source edits and local test execution in this environment. |
| Exact-HEAD CI | Regression proof | No push or pull_request run found for inspected HEAD. | Not available as current evidence. |

## 7. Regression plan and exact commands

The following are required after a supported checkout and Python 3.12 environment are available. These commands are planned, not executed in this work package.

Focused commands:

    uv run --locked python -m unittest discover -s tests -p 'test_git_runtime.py' -v
    uv run --locked python -m unittest discover -s tests -p 'test_bridge.py' -v
    uv run --locked python -m unittest discover -s tests -p 'test_release.py' -v
    uv run --locked python -m unittest discover -s tests -p 'test_sync.py' -v

Full repository command (AGENTS.md):

    uv run --locked python -m unittest discover -s tests -v

### Required new focused regression groups

1. Facade/call-site routing: non-Sync Snapshot/Apply paths use Runtime; Sync shared-helper calls remain on existing route; public stdout/error/allowed-exit behavior is preserved.
2. Environment injection: reject inherited repository routing, alternate ODB, config injection, trace, askpass, SSH and credential variables for non-Sync profiles.
3. HOME/XDG/PATH: temporary controlled home/config, no user Global/System config or user attributes, minimal trusted PATH.
4. Config/Attributes: include/includeIf, filter clean/smudge/process, diff.external/textconv, merge driver, core.worktree, unsupported attributes, global attributes; supported text/eol positive controls.
5. External execution sentinels: hook, fsmonitor, pager, filter, diff and merge helper sentinels prove they are not launched.
6. NS-03 context: exact --git-dir/--work-tree scope, ignore exit 0/1, NUL paths, hostile path and wrong-repository negative controls.
7. NS-04 temporary init: empty temp root positive case, pre-existing data rejection, --template= enforcement, no mutation outside root.
8. NS-06 temporary ODB: object written only to designated ODB; primary ODB/index/HEAD unchanged; alternate ODB injection rejected; independent OID verification.
9. NS-09 release read: exact commit, exact approved file set, exact blob bytes, wrong commit/mode/type/missing path negative controls.
10. Failure/process behavior: spawn failure, non-zero exit with stderr classification, timeout, operation record, temp cleanup, and no false success.
11. Regression preservation: existing Sync tests run unchanged and pass; Protocol 3 round trips remain unchanged.

Tests must use disposable real Git repositories and independent direct-Git oracles. Do not route fixture setup or the independent oracle through the Runtime being tested.

## 8. Per-item execution status

| Item | Can be completed from current connector/source evidence? | Local implementation/test status | Reason |
|---|---|---|---|
| Non-Sync production call-site inventory | Yes | Completed as source analysis | Exact source lines and shared Sync boundaries inspected. |
| Runtime Profile/environment/config/postcondition mapping | Yes | Completed as source analysis | A-1 profile definitions and Contract Errata compared. |
| A-1 dependency/blocker analysis | Yes | Completed as source analysis | Missing profiles, API gaps and contract mismatches identified. |
| Bridge non-Sync code integration | No, not in this execution environment | Not started | No source checkout/ZIP; operational packaging prerequisite also unresolved. |
| Runtime profile implementation | No, not in this execution environment | Not started | Source edits and real subprocess regression cannot be executed/reviewed locally. |
| Focused Python tests | No | Not run | No repository tests on disk; Python 3.13.5 is outside project range 3.12.x. |
| Exact-HEAD GitHub Actions tests | No observed run | Not run | Workflow API returned no push/PR run for this HEAD; no workflow trigger or PR was authorized/created. |
| Sync call-site migration | Explicitly blocked | Not started | Actual Owner trust inputs and compatibility evidence are absent. |
| Credential Helper / interactive acquisition | Explicitly unresolved | Not started | No evidence or separate Owner decision authorizes use. |

## 9. Deferred Sync work and Owner-environment evidence

Keep the following work separate from this non-Sync package:

- Existing Sync git_state() and verify_index_bytes() callers remain unchanged.
- sync_hooks(), sync_attributes(), sync_repository(), Fetch and fast-forward Merge remain on the current execution path.
- Fetch and Merge Runtime migration require actual inventory and compatibility demonstration for SSH executable selection, SSH config, host-key verification, identity/key files, SSH agent, environment variables, Global/System Git settings and signature-verification settings.
- Credential Helper, askpass, terminal prompting, GCM and other credential acquisition are not authorized by Fetch permission alone.
- Push remains prohibited.
- No SSH, credential, or signature-verification preservation claim is made from repository-local tests or static inspection.

Owner-environment evidence must be collected through an explicitly authorized, privacy-safe process. At minimum it must establish which actual inputs are in use, their provenance and precedence, whether credentials are acquired interactively or through helpers, the effective SSH command/agent/host-key behavior, and the effective signature policy/trust material. Secrets and private key contents must not be copied into repository logs or reports. After inputs are identified, a bounded compatibility test must demonstrate existing Sync behavior without passing the complete parent Environment or arbitrary Global Git Configuration.

## 10. Current conclusion

**A-2 non-Sync analysis: COMPLETE.**  
**A-2 non-Sync implementation: NOT STARTED / BLOCKED BY EXECUTION-ENVIRONMENT AND PREREQUISITES.**  
**A-2 focused regression: NOT RUN.**  
**Sync Fetch/Merge migration: BLOCKED BY OWNER-ENVIRONMENT TRUST EVIDENCE.**

The next useful implementation environment is an exact checkout of this branch at the inspected HEAD plus project-supported Python 3.12.x. Before Bridge call-site integration, resolve the A-1 conformance gaps and the git_runtime.py operational-package dependency. This is not a request to change the frozen architecture, Protocol 3, Sync trust boundary, or publication workflow.


## 11. Complete Python-source scan and call-site boundary confirmation

A complete recursive Git tree scan at the inspected HEAD returned 86 entries (not truncated), including all 11 Python files. Each Python file was fetched and scanned for subprocess creation and Bridge `git()` calls. This closes the earlier inventory against omitted Python modules at this HEAD.

### Production call-site results

- `bridge.py` is the only production module that owns the general Bridge `git()` façade and its product Git call sites.
- `git_executable()` is the executable-selection dependency of the current façade. It selects PATH Git and, on Windows, the GitHub Desktop bundled Git fallback. For migrated non-Sync calls, the A-1 Runtime's executable selection must own this choice; the legacy selection path must remain available to untouched Sync callers until Sync migration is separately authorized and qualified.
- `git_state()` is shared by Snapshot, Apply and Sync. Runtime routing must be explicit at each caller; a global replacement of `git()` or an implicit default Runtime would alter Sync.
- `verify_index_bytes()` is shared by Snapshot, Apply and Sync. It requires the same explicit caller-level routing split.
- `ignored()` is used by Mission generation with a temporary repository and by Apply with the actual repository. The Mission Work mode needs the typed Git-directory/Worktree context described under NS-03.
- `git_attributes()` is an Apply-side helper used by `verify_commit_effect()`; it is distinct from `sync_attributes()`, which must remain unchanged.
- `sync_hooks()`, `sync_attributes()`, `sync_repository()`, and the Sync-only `for-each-ref`, Fetch, Merge and `write-tree` checks remain on the existing route.
- `scripts/release_package.py` remains the only additional production Python module with direct Git subprocess calls outside the Bridge façade: `rev-parse --verify HEAD`, `ls-tree`, and `cat-file blob`. It is the NS-09 migration target.

### Runtime-internal and non-Git subprocesses

- `git_runtime.py` creates subprocesses for its own Git version probe and the actual Runtime execution. These are the Runtime implementation, not bypass call sites.
- `app.py` launches `xdg-open`; it is not a Git operation and is outside this migration.
- No other production Python module contains direct Git subprocess creation at this HEAD.

### Test and qualification boundaries confirmed

- `tests/test_bridge.py`, `tests/test_sync.py`, `tests/test_release.py`, `tests/test_git_runtime.py`, and `tests/qualify_operation.py` use direct Git for disposable fixtures and/or independent state oracles. Keep these independent of the Runtime under test.
- `tests/qualify_delivery.py` reads the committed Git tree and blobs independently to verify packaging. Keep it independent.
- `tests/qualify_desktop_git.py` calls `bridge.git()` for both fixture setup (`init/config/remote/add/commit`) and behavior checks (`show`). The fixture setup should use direct Git rather than expanding production Runtime profiles for test-only commands. The actual executable-selection/Bridge behavior must be tested through the intended Runtime boundary, not by treating the fixture setup as product behavior.

### Contract-source artifact status

The repository contains `contracts/final-contract-clarifications.md`, but its content is explicitly a **gap record** stating that the standalone original artifact was not recovered. It is not the missing clarification itself and contributes no reconstructed normative content. The accepted Owner Decision — A-2 Sync Trust Boundary remains the controlling clarification for the Sync/non-Sync scope split; the source artifact gap remains recorded without blocking independent non-Sync analysis.

This scan is source inspection only. It does not qualify subprocess behavior or substitute for the focused tests listed above.
