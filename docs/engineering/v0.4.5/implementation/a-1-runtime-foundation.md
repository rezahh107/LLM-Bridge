# Mission A / A-1 — Controlled Git Runtime Foundation

**Repository:** `rezahh107/LLM-Bridge`  
**Source baseline:** `78cf41866b11bb9d18804b8e66c988fcbd6241a5`  
**Implementation branch:** `feat/v0.4.5-hybrid-candidate-lifecycle`  
**Protocol:** 3 (unchanged)  
**Scope:** A-1 only. Bridge call-site migration is A-2.

## 1. Delivered boundary

`git_runtime.py` is a functional, Bridge-independent Git execution layer. It selects Git, builds a controlled environment, validates a registered profile, audits effective configuration under the same environment and overrides, starts the real Git subprocess, captures process identity, evaluates declared postconditions and returns an operation record.

`bridge.py` remains unchanged. Existing callers continue using the existing `git()` wrapper until A-2. No Candidate lifecycle, Mission B, Candidate state machine, packaging, or GUI behavior is implemented here.

## 2. Interfaces

- `GitRuntime(...)`: selected executable, inherited environment source and environment policy.
- `GitRuntime.execute(...)`: one real Git operation and its evidence.
- `GitRuntime.inspect_effective_configuration(...)`: read-only config audit under the same execution environment.
- `EnvironmentPolicy`: immutable allowlist and stable policy ID.
- `OperationProfile`: allowed command set, timeout, metadata effects, command-scope defaults and SSH environment admission.
- `ConfigOverride`: validated command-scope setting with mandatory provenance.
- `RepositoryEnvironment`: explicit `GIT_INDEX_FILE` / `GIT_OBJECT_DIRECTORY` routing only; inherited routing is never copied and alternate object directories are not admitted.
- `ExpectedPostcondition`: `exit_code`, `path_exists`, `file_sha256`, or `stdout_sha256`.
- `ExecutionResult` / `OperationRecord`: process output and operation, process, environment, configuration and postcondition evidence.

Registered profiles: `read-only`, `sync-fetch`, `sync-fast-forward`, `version-probe`. Unregistered profile objects/names are rejected. `git config` is limited to read-only query forms in the read-only profile.

## 3. Environment and configuration policy

The child environment is constructed from an explicit allowlist; inherited `GIT_*` variables are not copied. This removes repository routing and config injection, including `GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR`, `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_CONFIG`, `GIT_CONFIG_PARAMETERS`, `GIT_CONFIG_COUNT`, and all indexed `GIT_CONFIG_KEY_*` / `GIT_CONFIG_VALUE_*`.

Runtime-owned settings are applied after filtering: `GIT_OPTIONAL_LOCKS=0`, `GIT_TERMINAL_PROMPT=0`, `GCM_INTERACTIVE=never`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=os.devnull`, `GIT_EDITOR=:`, and `GIT_SEQUENCE_EDITOR=:`. The editor commands are shell built-ins, not PATH-resolved executables.

Git 2.36.0 or newer is required by Contract Errata §3.3 because older Git versions can interpret boolean `core.fsmonitor` values as hook names. The Runtime version guard now enforces 2.36.0. This source correction is not yet qualified under Python 3.12 or Linux/Windows CI.

Only explicit `RepositoryEnvironment` values may set `GIT_INDEX_FILE` or `GIT_OBJECT_DIRECTORY`; the paths are validated and recorded. `GIT_ALTERNATE_OBJECT_DIRECTORIES` is not supported.

The effective config audit runs `git config --null --show-origin --show-scope --list` using the selected executable, same child environment, working directory and command-scope overrides. Sensitive config values are represented by SHA-256 digests.

## 4. SSH and Signature Trust analysis

### Baseline facts

Baseline `bridge.py:197–216` copies nearly all of `os.environ`, removes a named set of Git routing variables and `GIT_CONFIG_COUNT` / `GIT_CONFIG_PARAMETERS`, then invokes Git with `-C <repo>` and `-c core.fsmonitor=false`. It has no dedicated SSH trust policy and no filtered Global/System Git config layer.

The baseline default SSH transport can therefore be affected by:

- `PATH` and the selected SSH executable;
- `HOME` / `USERPROFILE`, `.ssh/config`, known-hosts and key files;
- `SSH_AUTH_SOCK` / `SSH_AGENT_PID`;
- `GIT_SSH`, `GIT_SSH_COMMAND`, `GIT_SSH_VARIANT`, `PLINK_PROTOCOL`;
- repository, Global or System Git config such as `core.sshCommand`.

Baseline `tests/test_sync.py::test_signature_policy_unchanged_failure` sets repository-local `merge.verifySignatures=true` and expects Sync to reject the update while preserving the checkout. Local repository config remains active under A-1; a Runtime test verifies that effective entry. Other local GPG/signature config also remains visible to Git.

### A-1 preservation mechanism

- Preserve `HOME`, `USERPROFILE`, `PATH`, SSH config files and agent environment where relevant.
- The `sync-fetch` profile explicitly admits the SSH variables in `EnvironmentPolicy.ssh_allowlist`; operation records contain their names and value digests.
- Do not suppress Local Repository configuration; audit its effective values and origins.
- Require provenance for every explicit command-scope override and include it in the operation record.

### Exact unresolved interaction for A-2

Global/System isolation necessarily removes behavior supplied only by those scopes. Examples include Global/System `core.sshCommand`, SSH-related Git config, `merge.verifySignatures` and GPG trust settings. The repository baseline does not declare which such values are intended trusted inputs; baseline tests prove only the repository-local signature case. A-1 therefore does not invent an allowlist or copy arbitrary Global/System config.

Before Sync call-site migration in A-2, identify actual Global/System trust inputs in the deployment environment and preserve only explicitly authorized values through a filtered, provenance-bearing trust layer that retains their original precedence. A command-scope override is not automatically equivalent to a Global setting because it may override Local config. If the trust layer cannot be derived from accepted policy and actual inputs, Sync integration remains blocked rather than silently changing SSH or signature behavior.

No live user-machine SSH config or keys were accessed, and no remote SSH authentication was performed.

## 5. Operation record

The record contains operation ID, profile and environment policy IDs, Git executable/version, sanitized ordered arguments plus full argument digest, working directory, UTC timestamps, PID/platform/native process identity where available, environment names/value digests, explicit repository routing, override provenance, effective config scope/origin, intended metadata effects, expected and observed postconditions, and exit code. Failed Git commands raise `GitRuntimeError` carrying the operation record.

## 6. Tests and limits

`tests/test_git_runtime.py` uses disposable real Git repositories created and inspected through direct `subprocess` calls as an independent fixture/oracle path; expected repository state is not established by GitRuntime.

A-1 does not implement process-tree containment, Windows Job Objects, external Hook/Filter/Diff/Merge/Remote Helper enforcement, complete Git metadata inventory, Bridge call-site migration, operational ZIP changes or platform qualification. Timeout currently terminates and waits for the root Git process; it does not prove descendant-process containment.

The project requires Python `>=3.12,<3.13`. Results under another interpreter are development smoke evidence only, not project qualification.
