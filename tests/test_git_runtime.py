"""A-1 tests use real disposable Git repositories and independent subprocess oracles."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from candidate_fixtures import QUIET
from git_runtime import (
    ConfigOverride, DirectProcessSupervisor, EnvironmentPolicy, ExpectedPostcondition, GitRepositoryContext,
    GitRuntime, GitRuntimeError, PROFILES, RepositoryEnvironment, build_environment,
)

GIT = shutil.which("git")


def oracle(cwd, *args):
    cmd = [GIT or "git", *QUIET]
    if cwd is not None:
        cmd += ["-C", str(cwd)]
    cmd += list(args)
    return subprocess.run(cmd, cwd=cwd, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True).stdout.strip()


class GitRuntimeTests(unittest.TestCase):
    def setUp(self):
        if not GIT:
            self.skipTest("Real Git is required.")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        oracle(None, "init", "--quiet", str(self.repo))
        oracle(self.repo, "config", "user.name", "Runtime Fixture")
        oracle(self.repo, "config", "user.email", "runtime@example.invalid")
        (self.repo / "tracked.txt").write_bytes(b"fixture\n")
        oracle(self.repo, "add", "tracked.txt")
        oracle(self.repo, "commit", "--quiet", "-m", "fixture")

    def runtime(self, env=None):
        runtime = GitRuntime(executable=GIT, environment_source=env or dict(os.environ))
        self.addCleanup(runtime.close)
        return runtime

    def test_allowlist_drops_unapproved_and_repository_routing_variables(self):
        source = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.root),
                  "GIT_DIR": str(self.root / "evil.git"), "GIT_WORK_TREE": str(self.root / "evil"),
                  "GIT_INDEX_FILE": str(self.root / "evil-index"), "AWS_SECRET_ACCESS_KEY": "secret",
                  "SSH_AUTH_SOCK": "/tmp/agent.sock"}
        env, provenance = build_environment(source, PROFILES["read-only"])
        self.assertIn("PATH", env)
        self.assertIn("HOME", env)
        self.assertNotIn("GIT_DIR", env)
        self.assertNotIn("GIT_WORK_TREE", env)
        self.assertNotIn("GIT_INDEX_FILE", env)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
        self.assertNotIn("SSH_AUTH_SOCK", env)
        self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(env["GIT_ATTR_NOSYSTEM"], "1")
        self.assertIn("PATH", provenance)
        self.assertEqual(provenance["GIT_ATTR_NOSYSTEM"], hashlib.sha256(b"1").hexdigest())

    def test_system_gitattributes_isolation_is_enabled_and_recorded(self):
        source = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.root),
                  "GIT_ATTR_NOSYSTEM": "0"}
        for profile_name in ("read-only", "sync-fetch"):
            with self.subTest(profile=profile_name):
                env, provenance = build_environment(source, PROFILES[profile_name])
                self.assertEqual(env["GIT_ATTR_NOSYSTEM"], "1")
                self.assertEqual(provenance["GIT_ATTR_NOSYSTEM"], hashlib.sha256(b"1").hexdigest())
        record = self.runtime(source).execute(("rev-parse", "HEAD"), cwd=self.repo).record
        self.assertIn("GIT_ATTR_NOSYSTEM", record.environment_keys)
        self.assertEqual(
            dict(record.environment_value_digests)["GIT_ATTR_NOSYSTEM"],
            hashlib.sha256(b"1").hexdigest(),
        )

    def test_hostile_user_gitattributes_cannot_leak_into_runtime_hashing(self):
        host_home = self.root / "host-home"
        host_xdg = self.root / "host-xdg"
        for attr_file in (host_xdg / "git/attributes", host_home / ".config/git/attributes"):
            attr_file.parent.mkdir(parents=True, exist_ok=True)
            attr_file.write_text("* text=auto eol=lf\n", encoding="utf-8")
        crlf_bytes = b"fixture\r\n"
        (self.repo / "tracked.txt").write_bytes(crlf_bytes)
        lf_oid = hashlib.sha1(b"blob 8\0fixture\n").hexdigest()
        crlf_oid = hashlib.sha1(f"blob {len(crlf_bytes)}\0".encode() + crlf_bytes).hexdigest()
        raw_env = dict(os.environ, HOME=str(host_home), XDG_CONFIG_HOME=str(host_xdg),
                       GIT_ATTR_NOSYSTEM="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        raw_attr = subprocess.run(
            [GIT, "-C", str(self.repo), "check-attr", "text", "--", "tracked.txt"],
            env=raw_env, check=True, stdout=subprocess.PIPE, text=True,
        ).stdout.strip()
        self.assertEqual(raw_attr, "tracked.txt: text: auto")
        raw_hash = subprocess.run(
            [GIT, "-C", str(self.repo), "-c", "core.autocrlf=false", "hash-object", "--stdin-paths"],
            env=raw_env, input=b"tracked.txt\n", check=True, stdout=subprocess.PIPE,
        ).stdout.decode().strip()
        self.assertEqual(raw_hash, lf_oid)

        runtime = self.runtime(raw_env)
        checked = runtime.execute(("check-attr", "text", "--", "tracked.txt"), cwd=self.repo)
        self.assertEqual(checked.stdout.decode().strip(), "tracked.txt: text: unspecified")
        self.assertEqual(
            dict(checked.record.environment_value_digests)["GIT_ATTR_NOSYSTEM"],
            hashlib.sha256(b"1").hexdigest(),
        )
        self.assertTrue(any(
            entry.key.lower() == "core.attributesfile" and entry.value == os.devnull
            and entry.scope == "command"
            for entry in checked.record.effective_configuration
        ))
        hashed = runtime.execute(("hash-object", "--stdin-paths"), cwd=self.repo,
                                 input_data=b"tracked.txt\n")
        self.assertEqual(hashed.stdout.decode().strip(), crlf_oid)

    def test_runtime_uses_private_home_xdg_temp_and_executable_only_path(self):
        source = dict(os.environ, HOME=str(self.root / "host-home"),
                      USERPROFILE=str(self.root / "host-profile"),
                      XDG_CONFIG_HOME=str(self.root / "host-xdg"),
                      PATH=os.environ.get("PATH", "") + os.pathsep + str(self.root / "untrusted-bin"))
        runtime = self.runtime(source)
        self.addCleanup(runtime.close)
        env, evidence = runtime._build_environment(PROFILES["read-only"], RepositoryEnvironment())
        self.assertEqual(Path(env["HOME"]), runtime._runtime_home)
        self.assertEqual(Path(env["XDG_CONFIG_HOME"]), runtime._runtime_xdg)
        self.assertEqual(Path(env["TMPDIR"]), runtime._runtime_tmp)
        self.assertNotIn(str(self.root / "host-home"), env["HOME"])
        self.assertNotIn(str(self.root / "host-xdg"), env["XDG_CONFIG_HOME"])
        self.assertEqual(evidence["HOME"], hashlib.sha256(env["HOME"].encode()).hexdigest())
        self.assertEqual(evidence["PATH"], hashlib.sha256(env["PATH"].encode()).hexdigest())
        self.assertEqual(env["PATH"].split(os.pathsep)[0], str(Path(GIT).resolve().parent))
        self.assertNotIn(str(self.root / "untrusted-bin"), env["PATH"])

    def test_sync_fetch_environment_keeps_existing_home_path_and_ssh_selection(self):
        source = dict(os.environ, HOME=str(self.root / "sync-home"),
                      PATH=os.environ.get("PATH", ""), GIT_SSH_COMMAND="ssh -F /owner/config")
        runtime = self.runtime(source)
        self.addCleanup(runtime.close)
        env, _ = runtime._build_environment(PROFILES["sync-fetch"], RepositoryEnvironment())
        self.assertEqual(env["HOME"], source["HOME"])
        self.assertEqual(env["PATH"], source["PATH"])
        self.assertEqual(env["GIT_SSH_COMMAND"], source["GIT_SSH_COMMAND"])
        self.assertNotIn("XDG_CONFIG_HOME", env)

    def test_environment_policy_cannot_admit_routing_or_config_vars(self):
        with self.assertRaises(ValueError):
            EnvironmentPolicy(base_allowlist=("PATH", "GIT_DIR"))
        with self.assertRaises(ValueError):
            EnvironmentPolicy(ssh_allowlist=("GIT_CONFIG_PARAMETERS",))

    def test_injected_repository_routing_cannot_redirect_real_git(self):
        evil = self.root / "evil"
        evil.mkdir()
        oracle(None, "init", "--quiet", str(evil))
        env = dict(os.environ, GIT_DIR=str(evil / ".git"), GIT_WORK_TREE=str(evil))
        result = self.runtime(env).execute(("rev-parse", "--show-toplevel"), cwd=self.repo)
        self.assertEqual(Path(result.stdout.decode().strip()), self.repo)
        self.assertNotEqual(Path(result.stdout.decode().strip()), evil)

    def test_index_and_object_routing_only_enter_when_explicit(self):
        evil_objects = self.root / "evil-objects"
        evil_objects.mkdir()
        good_objects = self.root / "good-objects"
        good_objects.mkdir()
        env = dict(os.environ, GIT_INDEX_FILE=str(self.root / "evil-index"),
                   GIT_OBJECT_DIRECTORY=str(evil_objects),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=str(evil_objects))
        good_index = self.root / "good-index"
        result = self.runtime(env).execute(
            ("rev-parse", "--show-toplevel"), cwd=self.repo,
            repository_environment=RepositoryEnvironment(good_index, good_objects))
        self.assertEqual(Path(result.stdout.decode().strip()), self.repo)
        self.assertEqual(result.record.repository_environment.index_file, good_index)
        self.assertIn("GIT_INDEX_FILE", result.record.environment_keys)
        self.assertIn("GIT_OBJECT_DIRECTORY", result.record.environment_keys)
        self.assertNotIn("GIT_ALTERNATE_OBJECT_DIRECTORIES", result.record.environment_keys)

    def test_git_config_parameters_count_and_indexed_injection_are_removed(self):
        env = dict(os.environ, GIT_CONFIG_PARAMETERS="'user.name=Injected'", GIT_CONFIG_COUNT="2",
                   GIT_CONFIG_KEY_0="user.name", GIT_CONFIG_VALUE_0="Injected",
                   GIT_CONFIG_KEY_1="core.fsmonitor", GIT_CONFIG_VALUE_1="true")
        result = self.runtime(env).execute(("config", "--get", "user.name"), cwd=self.repo,
                                           allowed_exit_codes=(0, 1))
        self.assertNotEqual(result.stdout.decode().strip(), "Injected")
        for key in ("GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
                    "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_CONFIG_KEY_1", "GIT_CONFIG_VALUE_1"):
            self.assertNotIn(key, result.record.environment_keys)

    def test_global_and_system_config_are_isolated(self):
        global_file = self.root / "global.gitconfig"
        system_file = self.root / "system.gitconfig"
        global_file.write_text("[user]\n name = Injected Global\n", encoding="utf-8")
        system_file.write_text("[user]\n email = injected@invalid\n", encoding="utf-8")
        env = dict(os.environ, HOME=str(self.root), GIT_CONFIG_GLOBAL=str(global_file),
                   GIT_CONFIG_SYSTEM=str(system_file), GIT_CONFIG_NOSYSTEM="0")
        result = self.runtime(env).execute(("config", "--get", "user.name"), cwd=self.repo,
                                           allowed_exit_codes=(0, 1))
        self.assertNotEqual(result.stdout.decode().strip(), "Injected Global")
        self.assertFalse(any(x.scope in {"global", "system"} for x in result.record.effective_configuration))

    def test_invalid_and_forged_profiles_are_rejected(self):
        with self.assertRaises(GitRuntimeError):
            self.runtime().execute(("status",), cwd=self.repo, profile="unknown")
        forged = type(PROFILES["read-only"])("read-only", frozenset({"status"}))
        with self.assertRaises(GitRuntimeError):
            self.runtime().execute(("status",), cwd=self.repo, profile=forged)
        with self.assertRaises(GitRuntimeError):
            self.runtime().execute(("merge", "--ff-only", "HEAD"), cwd=self.repo, profile="read-only")

    def test_profiles_reject_mutating_variants_of_read_commands(self):
        runtime = self.runtime()
        for args in (
            ("remote", "set-url", "origin", "https://example.invalid/repo.git"),
            ("symbolic-ref", "HEAD", "refs/heads/redirected"),
            ("hash-object", "-w", "--stdin"),
            ("hash-object", "--stdin"),
            ("rev-parse", "--config-env", "x"),
        ):
            with self.subTest(args=args):
                with self.assertRaises(GitRuntimeError):
                    runtime.execute(args, cwd=self.repo, profile="read-only")
        with self.assertRaises(GitRuntimeError):
            runtime.execute(("merge", "HEAD"), cwd=self.repo, profile="sync-fast-forward")

    def test_explicit_command_scope_override_is_effective_and_traceable(self):
        override = ConfigOverride("demo.runtime-scope", "approved", "A-1 test authorization")
        result = self.runtime().execute(("config", "--get", "demo.runtime-scope"), cwd=self.repo,
                                        overrides=(override,))
        self.assertEqual(result.stdout.decode().strip(), "approved")
        entries = [x for x in result.record.effective_configuration if x.key == "demo.runtime-scope"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].scope, "command")
        matching = [item for item in result.record.command_scope_overrides if item.key == override.key]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0].source, override.source)

    def test_runtime_invariants_override_caller_values(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        result = runtime.execute(("status",), cwd=self.repo,
                                 overrides=(ConfigOverride("core.fsmonitor", "true", "untrusted caller"),
                                            ConfigOverride("core.autocrlf", "true", "untrusted caller"),
                                            ConfigOverride("core.untrackedCache", "true", "untrusted caller")))
        values = {(entry.key.lower(), entry.scope): entry.value
                  for entry in result.record.effective_configuration}
        self.assertEqual(values[("core.fsmonitor", "command")], "false")
        self.assertEqual(values[("core.autocrlf", "command")], "false")
        self.assertEqual(values[("core.untrackedcache", "command")], "false")

    def test_real_git_execution_and_effective_configuration_evidence(self):
        result = self.runtime().execute(("status", "--porcelain=v1"), cwd=self.repo,
            expected_postconditions=(ExpectedPostcondition("exit_code", "process", 0),))
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.record.exit_code, 0)
        self.assertTrue(any(x.key == "core.fsmonitor" and x.value == "false" and x.scope == "command"
                            for x in result.record.effective_configuration))
        self.assertTrue(any(x.key == "user.name" and x.value == "Runtime Fixture" and x.scope == "local"
                            for x in result.record.effective_configuration))

    def test_path_hashing_rejects_absolute_and_traversal_paths(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        newline = bytes((10,))
        backslash = bytes((92,))
        paths = (b"../outside.txt" + newline, b"/tmp/outside.txt" + newline,
                 b"C:/outside.txt" + newline, b"folder" + backslash + b"outside.txt" + newline)
        for path in paths:
            with self.subTest(path=path):
                with self.assertRaisesRegex(GitRuntimeError, "normalized repository-relative"):
                    runtime.execute(("hash-object", "--stdin-paths"), cwd=self.repo, input_data=path)

    def test_path_hashing_accepts_only_supported_text_attributes(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        (self.repo / ".gitattributes").write_text("*.txt text eol=lf export-subst\n", encoding="utf-8")
        result = runtime.execute(("hash-object", "--stdin-paths"), cwd=self.repo,
                                 input_data=b"tracked.txt\n")
        self.assertRegex(result.stdout.decode().strip(), r"^[0-9a-f]+$")

    def test_path_hashing_rejects_external_and_unsupported_attributes(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        cases = ("filter=hostile", "working-tree-encoding=UTF-16", "ident",
                 "diff=hostile", "merge=hostile", "crlf")
        for attribute in cases:
            with self.subTest(attribute=attribute):
                (self.repo / ".gitattributes").write_text(f"*.txt {attribute}\n", encoding="utf-8")
                with self.assertRaisesRegex(GitRuntimeError, "Unsupported Git Attributes"):
                    runtime.execute(("hash-object", "--stdin-paths"), cwd=self.repo,
                                    input_data=b"tracked.txt\n")

    def test_temporary_init_profile_requires_empty_target_and_no_template(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        template = self.root / "hostile-template"
        (template / "hooks").mkdir(parents=True)
        (template / "hooks" / "post-checkout").write_text("sentinel", encoding="utf-8")
        runtime.source["GIT_TEMPLATE_DIR"] = str(template)
        target = self.root / "temporary-repository"
        target.mkdir()
        result = runtime.execute(("init", "--quiet", "--template="), cwd=target,
                                 profile="temporary-init")
        self.assertEqual(result.record.profile_id, PROFILES["temporary-init"].policy_id)
        self.assertTrue((target / ".git" / "HEAD").is_file())
        self.assertNotIn("GIT_TEMPLATE_DIR", result.record.environment_keys)
        self.assertFalse((target / ".git" / "hooks" / "post-checkout").exists())
        occupied = self.root / "occupied"
        occupied.mkdir()
        (occupied / "keep.txt").write_text("preserve", encoding="utf-8")
        with self.assertRaisesRegex(GitRuntimeError, "empty directory"):
            runtime.execute(("init", "--quiet", "--template="), cwd=occupied,
                            profile="temporary-init")
        self.assertEqual((occupied / "keep.txt").read_text(encoding="utf-8"), "preserve")
        with self.assertRaises(GitRuntimeError):
            runtime.execute(("init", "--quiet"), cwd=self.root / "another",
                            profile="temporary-init")

    def test_object_write_profile_writes_only_to_explicit_empty_odb(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        source = self.repo / "new-object.txt"
        source.write_bytes(b"new object payload\n")
        odb = self.root / "temporary-odb"
        odb.mkdir()
        expected = oracle(self.repo, "hash-object", str(source))
        result = runtime.execute(("hash-object", "-w", "--stdin-paths"), cwd=self.repo,
                                 profile="object-write", input_data=b"new-object.txt\n",
                                 repository_environment=RepositoryEnvironment(object_directory=odb))
        self.assertEqual(result.stdout.decode().strip(), expected)
        object_path = odb / expected[:2] / expected[2:]
        self.assertTrue(object_path.is_file())
        self.assertFalse((self.repo / ".git" / "objects" / expected[:2] / expected[2:]).exists())
        self.assertEqual(result.record.repository_environment.object_directory, odb)
        safecrlf = [entry for entry in result.record.effective_configuration
                    if entry.key.lower() == "core.safecrlf" and entry.scope == "command"]
        self.assertEqual(len(safecrlf), 1)
        self.assertEqual(safecrlf[0].value, "false")
        source = [item.source for item in result.record.command_scope_overrides
                  if item.key.lower() == "core.safecrlf"]
        self.assertEqual(source, ["Bridge isolated object-write canonicalization"])

    def test_object_write_computes_eol_canonical_oid_only_in_temporary_odb(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        source = self.repo / "newline.txt"
        source.write_bytes(b"line one\nline two\n")
        (self.repo / ".gitattributes").write_text("newline.txt text eol=crlf\n", encoding="utf-8")
        odb = self.root / "eol-temporary-odb"
        odb.mkdir()
        expected = oracle(self.repo, "hash-object", str(source))
        result = runtime.execute(
            ("hash-object", "-w", "--stdin-paths"), cwd=self.repo,
            profile="object-write", input_data=b"newline.txt\n",
            repository_environment=RepositoryEnvironment(object_directory=odb),
        )
        actual = result.stdout.decode().strip()
        self.assertEqual(actual, expected)
        self.assertTrue((odb / actual[:2] / actual[2:]).is_file())
        self.assertFalse((self.repo / ".git" / "objects" / actual[:2] / actual[2:]).exists())
        safecrlf = [entry for entry in result.record.effective_configuration
                    if entry.key.lower() == "core.safecrlf" and entry.scope == "command"]
        self.assertEqual([entry.value for entry in safecrlf], ["false"])
        source = [item.source for item in result.record.command_scope_overrides
                  if item.key.lower() == "core.safecrlf"]
        self.assertEqual(source, ["Bridge isolated object-write canonicalization"])

    def test_typed_git_dir_worktree_context_is_required_and_recorded(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        work = self.root / "separate-worktree"
        work.mkdir()
        (work / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
        context = GitRepositoryContext(self.repo / ".git", work)
        result = runtime.execute(("check-ignore", "--no-index", "-z", "--stdin"),
                                 cwd=self.repo, input_data=b"blocked.tmp\0",
                                 allowed_exit_codes=(0, 1),
                                 overrides=(ConfigOverride("core.excludesFile", os.devnull, "Bridge ignore isolation"),
                                            ConfigOverride("core.ignoreCase", "false", "Bridge ignore semantics")),
                                 repository_context=context)
        self.assertEqual(result.stdout, b"blocked.tmp\0")
        self.assertEqual(result.record.repository_context, context.validated())
        with self.assertRaisesRegex(GitRuntimeError, "typed Runtime arguments"):
            runtime.execute(("check-ignore", "--git-dir=" + str(self.repo / ".git"),
                             "--work-tree=" + str(work), "--stdin"), cwd=self.repo)

    def test_non_sync_config_audit_rejects_include_without_loading_it(self):
        external = self.root / "included.gitconfig"
        external.write_text("[broken\\n", encoding="utf-8")
        oracle(self.repo, "config", "--add", "include.path", str(external))
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        with self.assertRaisesRegex(GitRuntimeError, "Forbidden repository Git configuration"):
            runtime.execute(("status",), cwd=self.repo)

    def test_non_sync_config_audit_rejects_external_filters_and_drivers(self):
        cases = (
            ("filter.hostile.clean", "touch /tmp/bridge-filter-sentinel"),
            ("diff.hostile.textconv", "touch /tmp/bridge-diff-sentinel"),
            ("merge.hostile.driver", "touch /tmp/bridge-merge-sentinel"),
            ("core.attributesFile", str(self.root / "hostile-attributes")),
            ("core.worktree", str(self.repo)),
            ("core.hooksPath", str(self.root / "hostile-hooks")),
            ("core.sshCommand", "ssh -F /tmp/hostile-ssh-config"),
            ("credential.helper", "store"),
            ("remote.hostile.vcs", "custom"),
            ("protocol.ext.allow", "always"),
        )
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        for key, value in cases:
            with self.subTest(key=key):
                oracle(self.repo, "config", key, value)
                with self.assertRaisesRegex(GitRuntimeError, "Forbidden repository Git configuration"):
                    runtime.execute(("status",), cwd=self.repo)
                oracle(self.repo, "config", "--unset-all", key)

    def test_non_sync_commands_force_safe_attributes_and_no_pager(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        result = runtime.execute(("status", "--porcelain=v1"), cwd=self.repo)
        entries = result.record.effective_configuration
        self.assertTrue(any(x.key.lower() == "core.attributesfile" and x.value == os.devnull
                            and x.scope == "command" for x in entries))
        self.assertTrue(any(x.key.lower() == "core.hookspath" and x.value == str(runtime._runtime_hooks)
                            and x.scope == "command" for x in entries))
        self.assertEqual(result.record.arguments[1], "--no-pager")

    def test_effective_config_redacts_embedded_url_credentials(self):
        oracle(self.repo, "remote", "add", "origin", "https://user:secret@example.invalid/repo.git")
        entries = self.runtime().inspect_effective_configuration(cwd=self.repo)
        remote_url = [x for x in entries if x.key == "remote.origin.url"]
        self.assertEqual(len(remote_url), 1)
        self.assertTrue(remote_url[0].redacted)
        self.assertNotIn("secret@", remote_url[0].value)
        self.assertEqual(len(remote_url[0].value_sha256), 64)

    def test_local_signature_verification_configuration_remains_effective(self):
        oracle(self.repo, "config", "merge.verifySignatures", "true")
        entries = self.runtime().inspect_effective_configuration(cwd=self.repo, profile="sync-fast-forward")
        signature = [x for x in entries if x.key.lower() == "merge.verifysignatures"]
        self.assertEqual(len(signature), 1)
        self.assertEqual(signature[0].scope, "local")
        self.assertEqual(signature[0].value, "true")

    def test_ssh_environment_is_admitted_only_for_network_profile_and_recorded(self):
        env = dict(os.environ, SSH_AUTH_SOCK="/tmp/agent.sock",
                   GIT_SSH_COMMAND="ssh -F /trusted/config")
        read, _ = build_environment(env, PROFILES["read-only"])
        network, _ = build_environment(env, PROFILES["sync-fetch"])
        self.assertNotIn("SSH_AUTH_SOCK", read)
        self.assertNotIn("GIT_SSH_COMMAND", read)
        self.assertEqual(network["GIT_SSH_COMMAND"], "ssh -F /trusted/config")
        record = self.runtime(env).execute(("rev-parse", "HEAD"), cwd=self.repo,
                                           profile="sync-fetch").record
        self.assertIn("GIT_SSH_COMMAND", record.environment_keys)
        self.assertIn("GIT_SSH_COMMAND", dict(record.environment_value_digests))

    def test_process_identity_and_operation_record_consistency(self):
        result = self.runtime().execute(("rev-parse", "HEAD"), cwd=self.repo)
        r = result.record
        self.assertTrue(r.operation_id)
        self.assertEqual(r.profile_id, PROFILES["read-only"].policy_id)
        self.assertTrue(r.environment_policy_id.startswith("env-v1-"))
        self.assertGreater(r.process_identity.pid, 0)
        self.assertEqual(r.process_identity.started_at_utc, r.started_at_utc)
        self.assertTrue(r.process_identity.native_identity_source)
        if sys.platform.startswith("linux"):
            self.assertIsNotNone(r.process_identity.native_creation_identity)
            self.assertEqual(r.process_identity.native_identity_source, "linux-proc-starttime-ticks")
        self.assertEqual(r.arguments[-2:], ("rev-parse", "HEAD"))
        self.assertEqual(len(r.argument_sha256), 64)
        self.assertRegex(r.git_version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(result.stdout.decode().strip(), oracle(self.repo, "rev-parse", "HEAD"))

    def test_expected_postconditions_are_represented_and_evaluated(self):
        target = self.root / "expected.txt"
        target.write_bytes(b"expected\n")
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        conditions = (ExpectedPostcondition("exit_code", "process", 0),
                      ExpectedPostcondition("path_exists", str(target), True),
                      ExpectedPostcondition("file_sha256", str(target), digest))
        result = self.runtime().execute(("rev-parse", "--show-toplevel"), cwd=self.repo,
                                        expected_postconditions=conditions)
        self.assertEqual(result.record.expected_postconditions, conditions)
        self.assertEqual(len(result.record.postcondition_results), 3)
        self.assertTrue(all(x.satisfied for x in result.record.postcondition_results))

    def test_spawn_failure_retains_complete_operation_record(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        runtime.executable = str(self.root / "missing-git-executable")
        with self.assertRaises(GitRuntimeError) as caught:
            runtime.execute(("status",), cwd=self.repo,
                            expected_postconditions=(ExpectedPostcondition("exit_code", "process", 0),))
        record = caught.exception.record
        self.assertIsNotNone(record)
        self.assertEqual(record.failure_kind, "spawn")
        self.assertEqual(record.spawn_error_type, "FileNotFoundError")
        self.assertIsNone(record.process_identity)
        self.assertIsNone(record.exit_code)
        self.assertEqual(len(record.stderr_sha256), 64)
        self.assertEqual(len(record.expected_postconditions), 1)
        self.assertFalse(record.postcondition_results[0].satisfied)
        self.assertIn(record, runtime.operation_records)
        self.assertIsNone(record.root_process_reaped)
        self.assertIsNone(record.pipe_drain_complete)

    def test_timeout_failure_is_attached_to_operation_record(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        original = GitRuntime._spawn

        def delayed(argv, *, cwd, env, input_data, timeout):
            if argv[-1] == "status":
                return original([sys.executable, "-c", "import time; time.sleep(1)"],
                                cwd=cwd, env=env, input_data=input_data, timeout=0.01)
            return original(argv, cwd=cwd, env=env, input_data=input_data, timeout=timeout)

        with patch.object(GitRuntime, "_spawn", side_effect=delayed):
            with self.assertRaises(GitRuntimeError) as caught:
                runtime.execute(("status",), cwd=self.repo,
                                expected_postconditions=(ExpectedPostcondition("exit_code", "process", 0),))
        record = caught.exception.record
        self.assertIsNotNone(record)
        self.assertEqual(record.failure_kind, "timeout")
        self.assertIsNotNone(record.process_identity)
        self.assertIsNotNone(record.exit_code)
        self.assertEqual(len(record.stderr_sha256), 64)
        self.assertFalse(record.postcondition_results[0].satisfied)
        self.assertIn(record, runtime.operation_records)
        self.assertTrue(record.root_process_reaped)
        self.assertTrue(record.pipe_drain_complete)

    def test_spawn_timeout_captures_root_process_identity_and_stderr(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        result = runtime._spawn([sys.executable, "-c", "import time; time.sleep(1)"],
                                cwd=self.root, env=os.environ, input_data=None, timeout=0.01)
        self.assertEqual(result.failure_kind, "timeout")
        self.assertIsNotNone(result.process_identity)
        self.assertGreater(result.process_identity.pid, 0)
        self.assertIsNotNone(result.exit_code)
        self.assertIsInstance(result.stderr, bytes)

    def test_failed_command_retains_operation_record(self):
        with self.assertRaises(GitRuntimeError) as caught:
            self.runtime().execute(("rev-parse", "--verify", "refs/heads/not-here"), cwd=self.repo)
        self.assertIsNotNone(caught.exception.record)
        self.assertNotEqual(caught.exception.record.exit_code, 0)
        self.assertTrue(caught.exception.record.operation_id)


    def test_release_read_profile_requires_explicit_context_and_exact_read_forms(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        self.assertIn("release-read", PROFILES)
        context = GitRepositoryContext(self.repo / ".git", self.repo)
        head = oracle(self.repo, "rev-parse", "HEAD")
        result = runtime.execute(
            ("rev-parse", "--verify", "HEAD"), cwd=self.repo,
            profile="release-read", repository_context=context,
        )
        self.assertEqual(result.stdout.decode("ascii").strip(), head)
        tree = runtime.execute(
            ("ls-tree", "-z", head, "--", "tracked.txt"), cwd=self.repo,
            profile="release-read", repository_context=context,
        )
        fields, _ = tree.stdout.split(bytes((0,)), 1)[0].split(bytes((9,)), 1)
        blob_oid = fields.split()[2].decode("ascii")
        blob = runtime.execute(
            ("cat-file", "blob", blob_oid), cwd=self.repo,
            profile="release-read", repository_context=context,
        )
        self.assertEqual(blob.stdout, (self.repo / "tracked.txt").read_bytes())
        self.assertTrue(all(record.profile_id == "git-operation-release-read-v1"
                            for record in runtime.operation_records))
        self.assertTrue(all(record.repository_context is not None
                            and record.repository_context.work_tree == self.repo
                            for record in runtime.operation_records))
        self.assertTrue(all(record.effective_configuration for record in runtime.operation_records))

        with self.assertRaises(GitRuntimeError):
            runtime.execute(("rev-parse", "--show-toplevel"), cwd=self.repo,
                            profile="release-read", repository_context=context)
        with self.assertRaises(GitRuntimeError):
            runtime.execute(("cat-file", "--filters", "blob", blob_oid), cwd=self.repo,
                            profile="release-read", repository_context=context)
        with self.assertRaises(GitRuntimeError):
            runtime.execute(("cat-file", "blob", blob_oid[:8]), cwd=self.repo,
                            profile="release-read", repository_context=context)
        with self.assertRaises(GitRuntimeError):
            runtime.execute(("rev-parse", "--verify", "HEAD"), cwd=self.repo,
                            profile="release-read")
        with self.assertRaises(GitRuntimeError):
            runtime.execute(("update-ref", "refs/heads/unsafe", head), cwd=self.repo,
                            profile="release-read", repository_context=context)

    def test_linked_worktree_pointer_resolves_and_object_write_stays_in_temp_odb(self):
        runtime = self.runtime()
        self.addCleanup(runtime.close)
        work = self.root / "linked-worktree"
        oracle(self.repo, "worktree", "add", "--quiet", "-b", "runtime-candidate", str(work), "HEAD")
        marker = work / ".git"
        self.assertTrue(marker.is_file())
        initial_git_dir = Path(oracle(work, "rev-parse", "--absolute-git-dir")).resolve()
        backlink = initial_git_dir / "gitdir"
        backlink.write_text(os.path.relpath(marker, initial_git_dir), encoding="utf-8")
        context = GitRepositoryContext.from_worktree(work)
        self.assertNotEqual(context.git_dir, marker)
        self.assertEqual(context.work_tree, work)
        resolved = oracle(work, "rev-parse", "--absolute-git-dir")
        self.assertEqual(str(context.git_dir), str(Path(resolved).resolve()))
        (work / "linked.txt").write_bytes(b"linked worktree object\n")
        odb = self.root / "linked-odb"
        odb.mkdir()
        result = runtime.execute(
            ("hash-object", "-w", "--stdin-paths"), cwd=work,
            profile="object-write", input_data=b"linked.txt\n",
            repository_environment=RepositoryEnvironment(object_directory=odb),
        )
        oid = result.stdout.decode("ascii").strip()
        self.assertTrue((odb / oid[:2] / oid[2:]).is_file())
        self.assertFalse((context.git_dir / "objects" / oid[:2] / oid[2:]).exists())

    def test_git_239_is_rejected_by_contract_minimum(self):
        probe = type("Probe", (), {
            "returncode": 0,
            "stdout": b"git version 2.39.5",
            "stderr": b"",
        })()
        with patch("git_runtime.subprocess.run", return_value=probe):
            with self.assertRaisesRegex(GitRuntimeError, "Git 2.40.0"):
                GitRuntime(executable=GIT, environment_source={"PATH": os.environ.get("PATH", "")})

    def test_git_235_is_rejected_by_contract_minimum(self):
        probe = type("Probe", (), {
            "returncode": 0,
            "stdout": b"git version 2.35.2",
            "stderr": b"",
        })()
        with patch("git_runtime.subprocess.run", return_value=probe):
            with self.assertRaisesRegex(GitRuntimeError, "Git 2.40.0"):
                GitRuntime(executable=GIT, environment_source={"PATH": os.environ.get("PATH", "")})

    def test_git_240_is_accepted_by_contract_minimum(self):
        probe = type("Probe", (), {
            "returncode": 0,
            "stdout": b"git version 2.40.0",
            "stderr": b"",
        })()
        with patch("git_runtime.subprocess.run", return_value=probe):
            runtime = GitRuntime(executable=GIT, environment_source={"PATH": os.environ.get("PATH", "")})
        self.addCleanup(runtime.close)
        self.assertEqual(runtime.git_version, "2.40.0")


    def test_read_only_config_queries_accept_only_complete_known_forms(self):
        runtime = self.runtime()
        for args in (
            ("config", "--get", "user.name"),
            ("config", "--get-all", "--local", "user.name"),
            ("config", "--get-regexp", "--null", "--no-includes", r"^user\."),
            ("config", "--list", "--null", "--show-origin", "--show-scope"),
        ):
            with self.subTest(accepted=args):
                self.assertTrue(runtime.execute(args, cwd=self.repo).stdout)

    def test_read_only_config_queries_reject_adversarial_trailing_arguments(self):
        runtime = self.runtime()
        config = self.repo / ".git" / "config"
        before = config.read_bytes()
        outside = self.root / "outside.config"
        for args in (
            ("config",), ("config", "user.name", "changed"),
            ("config", "--get"), ("config", "--list", "user.name"),
            ("config", "--get", "user.name", "value-pattern"),
            ("config", "--get", "user.name", "--unset"),
            ("config", "--get", "--unset", "user.name"),
            ("config", "--get", "--add", "user.name"),
            ("config", "--list", "--edit"), ("config", "--list", "-e"),
            ("config", "--list", "--file=" + str(outside)),
            ("config", "--list", "-f", str(outside)),
            ("config", "--list", "--blob=HEAD:config"),
            ("config", "--list", "--global"), ("config", "--list", "--system"),
            ("config", "--list", "--includes"),
            ("config", "--list", "--null", "--null"),
            ("config", "--get", "user.name", "--null"),
            ("config", "--get", "--default=x", "user.name"),
            ("config", "--get", "user"), ("config", "--get", "user.na me"),
            ("config", "--get-regexp", ""), ("config", "--get-regexp", "a\nb"),
        ):
            with self.subTest(rejected=args):
                with patch.object(GitRuntime, "_spawn", side_effect=AssertionError("Git must not start")):
                    with self.assertRaises(GitRuntimeError):
                        runtime.execute(args, cwd=self.repo)
        self.assertEqual(config.read_bytes(), before)

    def test_repository_fsmonitor_is_rejected_and_never_executed(self):
        sentinel = self.root / "fsmonitor-ran"
        hook = self.root / "monitor.sh"
        hook.write_text(f"#!/bin/sh\ntouch '{sentinel}'\n", encoding="utf-8")
        hook.chmod(0o755)
        runtime = self.runtime()
        for value in (str(hook), "true", "false"):
            with self.subTest(value=value):
                oracle(self.repo, "config", "core.fsmonitor", value)
                with self.assertRaisesRegex(GitRuntimeError, "core.fsmonitor") as caught:
                    runtime.execute(("status",), cwd=self.repo)
                self.assertEqual(caught.exception.record.failure_kind, "config-policy")
                self.assertNotIn(str(hook), str(caught.exception))
        self.assertFalse(sentinel.exists())
        oracle(self.repo, "config", "--unset-all", "core.fsmonitor")
        self.assertEqual(runtime.execute(("status", "--porcelain"), cwd=self.repo).stdout, b"")

    def test_sync_profiles_keep_accepting_a_repository_fsmonitor_setting(self):
        oracle(self.repo, "config", "core.fsmonitor", "true")
        entries = self.runtime().inspect_effective_configuration(cwd=self.repo, profile="sync-fetch")
        self.assertTrue(any(e.key == "core.fsmonitor" and e.scope == "local" for e in entries))

    def test_injected_supervisor_receives_every_operation_and_its_evidence_is_kept(self):
        calls = []

        class Recording:
            name = "recording"

            def run(self, argv, *, cwd, env, input_data, timeout, observer=None):
                calls.append((tuple(argv), timeout))
                return DirectProcessSupervisor().run(
                    argv, cwd=cwd, env=env, input_data=input_data, timeout=timeout)

        with GitRuntime(executable=GIT, environment_source=dict(os.environ),
                        process_supervisor=Recording()) as runtime:
            result = runtime.execute(("rev-parse", "HEAD"), cwd=self.repo, timeout_seconds=7)
        self.assertEqual([argv[-1] for argv, _ in calls], ["--list", "HEAD"])
        self.assertEqual({timeout for _, timeout in calls}, {7})
        self.assertEqual(result.record.supervisor, "direct-root-process-v1")
        self.assertIsNone(result.record.process_tree_drained)
        self.assertEqual(result.record.containment_records, ())

    def test_explicit_timeout_is_bounded_by_the_profile_and_validated(self):
        runtime = self.runtime()
        seen = []
        original = GitRuntime._spawn

        def observe(argv, *, cwd, env, input_data, timeout):
            seen.append(timeout)
            return original(argv, cwd=cwd, env=env, input_data=input_data, timeout=timeout)

        with patch.object(GitRuntime, "_spawn", side_effect=observe):
            runtime.execute(("rev-parse", "HEAD"), cwd=self.repo, timeout_seconds=100_000)
        self.assertEqual(set(seen), {PROFILES["read-only"].timeout_seconds})
        for invalid in (0, -1, float("nan"), float("inf"), "5", True):
            with self.subTest(timeout=invalid), self.assertRaises(GitRuntimeError):
                runtime.execute(("rev-parse", "HEAD"), cwd=self.repo, timeout_seconds=invalid)
        with self.assertRaisesRegex(GitRuntimeError, "containment profile"):
            runtime.execute(("rev-parse", "HEAD"), cwd=self.repo, lifecycle_observer=lambda *_: None)


class CandidateProfileTests(unittest.TestCase):
    """The Candidate profiles accept only their exact argument forms."""

    setUp = GitRuntimeTests.setUp  # The same small repository fixture.

    def rejected(self, runtime, profile, *args, **options):
        before = {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}
        with self.assertRaises(GitRuntimeError):
            runtime.execute(args, cwd=self.repo, profile=profile, **options)
        self.assertEqual({p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}, before)

    def test_other_references_paths_and_options_are_refused_before_launch(self):
        head = oracle(self.repo, "rev-parse", "HEAD").strip()
        zero, pin = "0" * 40, "refs/bridge/pins/abc"
        absolute = str(self.root / "new")
        with GitRuntime() as runtime:
            for profile, args in (
                ("source-pin", ("update-ref", "--no-deref", "refs/heads/main", head, zero)),
                ("source-pin", ("update-ref", "--no-deref", pin + "/../../heads/x", head, zero)),
                ("source-pin", ("update-ref", "--no-deref", pin, head)),
                ("source-pin", ("update-ref", "--no-deref", pin, head, head)),
                ("source-pin", ("update-ref", "--no-deref", "-d", pin)),
                ("source-pin", ("update-ref", "--no-deref", "-d", pin, zero)),
                ("source-bundle", ("bundle", "create", "--quiet", "relative.bundle", pin)),
                ("source-bundle", ("bundle", "create", "--quiet", absolute, "--all")),
                ("candidate-import", ("fetch", "--quiet", "origin")),
                ("candidate-import", (
                    "fetch", "--quiet", "--no-write-fetch-head", "--no-tags", "--no-auto-maintenance",
                    "--no-recurse-submodules", "--no-show-forced-updates", "https://example.invalid/x",
                    f"{pin}:{pin}")),
                ("candidate-branch", ("config", "--local", "core.hooksPath", "x")),
                ("candidate-branch", ("checkout-index", "--all", "--index", "--quiet", "--force")),
                ("worktree-registration", ("worktree", "add", "--quiet", "-B",
                                           "bridge/mission-candidate/abc", absolute, head)),
                ("worktree-registration", ("worktree", "add", "--quiet", "-b", "main", absolute, head)),
                ("worktree-registration", ("worktree", "add", "--quiet", "-b",
                                           "bridge/mission-candidate/abc", absolute, "main")),
                ("worktree-registration", ("worktree", "remove", absolute)),
                ("worktree-registration", ("worktree", "prune")),
                ("verify-read", ("fsck", "--lost-found")),
                ("verify-tree", ("read-tree", head)),
            ):
                with self.subTest(profile=profile, args=args):
                    self.rejected(runtime, profile, *args)

    def test_branch_transaction_accepts_only_create_and_exact_pin_delete(self):
        head = oracle(self.repo, "rev-parse", "HEAD").strip()
        args = ("update-ref", "--no-deref", "--stdin", "-z")
        create = f"create refs/heads/bridge/patch-candidate/abc\0{head}\0".encode()
        with GitRuntime() as runtime:
            for data in (None, b"", create + b"option no-deref\0", create + create,
                         create.replace(b"create", b"update"), b"delete refs/heads/main\0" + head.encode() + b"\0",
                         create.replace(b"bridge/patch-candidate/abc", b"main")):
                with self.subTest(data):
                    self.rejected(runtime, "candidate-branch", *args, input_data=data)
            result = runtime.execute(args, cwd=self.repo, profile="candidate-branch", input_data=create)
            self.assertTrue(result.record.process_tree_drained)
        self.assertEqual(oracle(self.repo, "rev-parse", "refs/heads/bridge/patch-candidate/abc").strip(), head)

    def test_stage_profiles_accept_only_their_documented_forms(self):
        head = oracle(self.repo, "rev-parse", "HEAD").strip()
        tree = oracle(self.repo, "rev-parse", "HEAD^{tree}").strip()
        absolute, stage = str(self.root / "new.bundle"), "refs/bridge/stage/ABC-STG-001"
        objects = self.root / "objects"
        objects.mkdir()
        merge = RepositoryEnvironment(None, objects, self.repo / ".git/objects")
        context = GitRepositoryContext(self.repo / ".git", self.repo)
        index = RepositoryEnvironment(index_file=self.root / "index")
        search = ("log", "--max-count=1", "--format=%h", "--no-show-signature", "--no-ext-diff", "--no-textconv",
                  "--text", "--root", "--diff-merges=separate", "--no-patch", "--extended-regexp")
        with GitRuntime() as runtime:
            for profile, args, options in (
                ("stage-read", ("rev-parse", "HEAD"), {}),
                ("stage-read", ("rev-parse", "--verify", "--quiet", "refs/tags/x"), {}),
                ("stage-read", ("rev-parse", "--verify", "--quiet", "--all"), {}),
                ("stage-read", ("merge-base", "--all", head, head), {}),
                ("stage-read", ("rev-list", "--count", "main..HEAD"), {}),
                ("stage-read", ("diff", "--name-status", "--no-renames", "-z", "--output=x", head, head), {}),
                ("stage-read", ("diff", "--ext-diff", head, head), {}),
                ("stage-read", ("diff-tree", "--root", "-p", "--binary", "--textconv", "--full-index", head), {}),
                ("stage-read", ("log", "-z", "--max-count=5", "--no-show-signature", "--format=%x00", head), {}),
                ("stage-read", ("log", "-z", "--max-count=100", "--no-show-signature",
                                "--format=%H%x1f%P%x1f%cI%x1f%s", head), {}),
                ("stage-read", ("update-ref", stage, head), {}),
                ("stage-merge", ("merge-tree", "--write-tree", head, head), {}),
                ("stage-merge", ("merge-tree", "--write-tree", "main", head), {"repository_environment": merge}),
                ("stage-merge", ("merge-tree", "--write-tree", "--stdin"), {"repository_environment": merge}),
                ("stage-merge", ("merge-tree", "--write-tree", head, head), {
                    "repository_environment": RepositoryEnvironment(None, objects)}),
                ("stage-tree", ("read-tree", head), {}),
                ("stage-tree", ("read-tree", head), {"repository_context": context}),
                ("stage-tree", ("read-tree", head), {"repository_context": context,
                 "repository_environment": RepositoryEnvironment(index_file=self.repo / ".git/index")}),
                ("stage-tree", ("read-tree", "-u", "--reset", head), {
                    "repository_context": context, "repository_environment": index}),
                ("stage-tree", ("add", "-A"), {"repository_context": context, "repository_environment": index}),
                ("stage-commit", ("commit-tree", tree, "-p", "HEAD", "-F", "-"), {"input_data": b"x"}),
                ("stage-commit", ("commit-tree", tree, "-F", "-"), {"input_data": b"x"}),
                ("stage-commit", ("commit-tree", "-S", tree, "-p", head, "-F", "-"), {"input_data": b"x"}),
                ("stage-commit", ("update-ref", "--no-deref", "refs/heads/main", head), {}),
                ("stage-commit", ("update-ref", "--no-deref", "refs/heads/stage/ABC-STG-001", head), {}),
                ("stage-commit", ("update-ref", "--no-deref", stage + "/../../heads/x", head), {}),
                ("stage-commit", ("update-ref", "--no-deref", "-d", stage), {}),
                ("stage-commit", ("update-ref", stage, head), {}),
                ("stage-bundle", ("bundle", "create", "--quiet", "relative.bundle", "HEAD"), {}),
                ("stage-bundle", ("bundle", "create", "--quiet", absolute, "--all"), {}),
                ("stage-bundle", ("bundle", "create", "--quiet", absolute, "HEAD", "^main"), {}),
                ("stage-bundle", ("bundle", "unbundle", absolute), {}),
                ("stage-bundle", (*search, "--output=x", head), {}),
                ("stage-bundle", (*search, "-Gx", "--all"), {}),
                ("stage-bundle", (*search[:-2], "--extended-regexp", "-Gx", head), {}),
            ):
                with self.subTest(profile=profile, args=args):
                    self.rejected(runtime, profile, *args, **options)
            self.assertFalse((self.root / "new.bundle").exists())
            self.assertEqual(list(objects.iterdir()), [])

            def run(profile, *args, **options):
                return runtime.execute(args, cwd=self.repo, profile=profile, **options).stdout.decode().strip()

            owner = (self.repo / ".git/index").read_bytes()
            routed = {"repository_context": context, "repository_environment": index}
            run("stage-tree", "read-tree", head, **routed)
            self.assertEqual(run("stage-tree", "write-tree", **routed), tree)
            self.assertEqual((self.repo / ".git/index").read_bytes(), owner)
            self.assertEqual(run("stage-merge", "merge-tree", "--write-tree", head, head,
                                 repository_environment=merge), tree)
            commit = run("stage-commit", "commit-tree", tree, "-p", head, "-F", "-", input_data=b"one\n",
                         overrides=(ConfigOverride("user.name", "Owner", "test"),
                                    ConfigOverride("user.email", "owner@example.invalid", "test")))
            run("stage-commit", "update-ref", "--no-deref", stage, commit)
            self.assertEqual(oracle(self.repo, "rev-parse", stage, stage + "^").split(), [commit, head])
            self.assertEqual(run("stage-read", "rev-parse", "--verify", "--quiet", stage), commit)
            for pattern, found in (("-Gfix[t]ure", True), ("--grep=fix(ture)", True), ("-Gnothing", False)):
                self.assertEqual(bool(run("stage-bundle", *search, pattern, head)), found, pattern)
            run("stage-bundle", "bundle", "create", "--quiet", absolute, "HEAD")
        self.assertIn(head, oracle(self.repo, "bundle", "list-heads", absolute))

    def test_a_failed_stage_command_changes_no_reference(self):
        head = oracle(self.repo, "rev-parse", "HEAD").strip()
        missing, stage = "0" * 39 + "1", "refs/bridge/stage/ABC-STG-001"
        absolute = str(self.root / "new.bundle")
        with GitRuntime() as runtime:
            for profile, args, options in (
                    ("stage-commit", ("commit-tree", missing, "-p", head, "-F", "-"), {"input_data": b"x"}),
                    ("stage-commit", ("update-ref", "--no-deref", stage, missing), {}),
                    ("stage-bundle", ("bundle", "create", "--quiet", absolute, "HEAD", "^" + head), {})):
                with self.subTest(args=args):
                    self.rejected(runtime, profile, *args, **options)
        self.assertEqual(list(self.root.glob("new.bundle*")), [])

    def test_init_needs_an_empty_directory(self):
        args = ("init", "--quiet", "--template=", "--object-format=sha1",
                "--initial-branch=bridge/patch-candidate/abc")
        with GitRuntime() as runtime:
            self.rejected(runtime, "candidate-init", *args)


if __name__ == "__main__":
    unittest.main()
