from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from candidate_registry import (
    CandidateRegistry,
    CandidateRegistryError,
    InvalidTransition,
    PatchCandidateState,
    RegistryCorrupt,
    RegistryConflict,
    RegistryRecoveryRequired,
)
from filesystem import SafeDirectory


class PatchCandidateRegistryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.store = self.base / "patch-state"
        self.store.mkdir()
        self.bundle_parent = self.base / "source-bundles"
        self.bundle_parent.mkdir()
        self.bundle_path = self.bundle_parent / "source.bundle"
        self.bundle_bytes = b"independent-source-bundle-fixture\n"
        self.bundle_path.write_bytes(self.bundle_bytes)
        self.bundle_parent_identity, self.bundle_identity = self.identities(
            self.bundle_parent, self.bundle_path.name
        )
        self.candidate_parent = self.base / "patch-candidates"
        self.candidate_parent.mkdir()
        with SafeDirectory.open(self.candidate_parent) as parent:
            self.candidate_parent_identity = parent.identity
        self.candidate_id = "patch-001"
        self.candidate_path = self.candidate_parent / self.candidate_id
        self.ready_path = self.candidate_parent / "ready-patch-001"
        self.registry = CandidateRegistry.create_patch(
            self.store, self.candidate_id, self.bundle_evidence()
        )
        self.addCleanup(self.registry.close)

    def identities(self, parent_path: Path, filename: str):
        with SafeDirectory.open(parent_path) as parent:
            parent_identity = parent.identity
            with parent.open_file(filename) as file:
                file_identity = file.identity
        return parent_identity, file_identity

    def bundle_evidence(self):
        return {
            "bundle_path": str(self.bundle_path),
            "bundle_parent_path": str(self.bundle_parent),
            "bundle_parent_identity": self.bundle_parent_identity.to_dict(),
            "bundle_identity": self.bundle_identity.to_dict(),
            "bundle_sha256": hashlib.sha256(self.bundle_bytes).hexdigest(),
            "source_repository_identity": {
                "repository_id": "source-fixture",
                "git_common_dir": str(self.base / "source-repository" / ".git"),
            },
            "source_commit_oid": "a" * 40,
            "source_tree_oid": "b" * 40,
            "object_format": "sha1",
            "object_closure_verified": True,
        }

    def candidate_parent_data(self):
        return {
            "candidate_path": str(self.candidate_path),
            "candidate_parent_path": str(self.candidate_parent),
            "candidate_parent_directory_identity": self.candidate_parent_identity.to_dict(),
        }

    def identity(self, path: Path):
        with SafeDirectory.open(path) as directory:
            return directory.identity

    def file_identity(self, parent: Path, name: str):
        with SafeDirectory.open(parent) as directory:
            with directory.open_file(name) as file:
                return file.identity

    def allocate_and_clone(self):
        allocation = {
            **self.candidate_parent_data(),
            "allocation_intent_durable": True,
            "candidate_slot_absent": True,
        }
        allocated = self.registry.transition(
            PatchCandidateState.ALLOCATING,
            event="ALLOCATION_INTENT_DURABLE",
            data=allocation,
        )
        self.assertEqual(allocated.state, PatchCandidateState.ALLOCATING)
        self.candidate_path.mkdir()
        candidate_identity = self.identity(self.candidate_path)
        cloning = self.registry.transition(
            PatchCandidateState.CLONING,
            event="CLONE_INTENT_DURABLE",
            data={
                "clone_intent_durable": True,
                "candidate_directory_identity": candidate_identity.to_dict(),
            },
        )
        self.assertEqual(cloning.state, PatchCandidateState.CLONING)
        return candidate_identity

    def import_repository(self):
        candidate_identity = self.allocate_and_clone()
        git_dir = self.candidate_path / ".git"
        git_dir.mkdir()
        objects = git_dir / "objects"
        objects.mkdir()
        index = git_dir / "index"
        index.write_bytes(b"empty-index-fixture")
        git_identity = self.identity(git_dir)
        object_identity = self.identity(objects)
        index_identity = self.file_identity(git_dir, "index")
        cloned = self.registry.transition(
            PatchCandidateState.CLONED_UNVERIFIED,
            event="BUNDLE_IMPORT_COMPLETED",
            data={
                "repository_import_completed": True,
                "common_directory_is_independent": True,
                "object_database_is_independent": True,
                "no_object_alternates": True,
                "no_shared_worktree_registration": True,
                "candidate_directory_identity": candidate_identity.to_dict(),
                "git_directory_identity": git_identity.to_dict(),
                "common_directory_identity": git_identity.to_dict(),
                "object_database_identity": object_identity.to_dict(),
                "index_identity": index_identity.to_dict(),
            },
        )
        self.assertEqual(cloned.state, PatchCandidateState.CLONED_UNVERIFIED)
        return candidate_identity

    def qualify_baseline_and_branch(self):
        self.import_repository()
        baseline = self.registry.transition(
            PatchCandidateState.BASELINE_VERIFIED,
            event="BASELINE_INDEPENDENTLY_VERIFIED",
            data={
                "baseline_verified": True,
                "object_closure_verified": True,
                "git_metadata_independence_verified": True,
                "alternates_absent": True,
                "shared_common_directory_absent": True,
                "baseline_commit_oid": "a" * 40,
                "baseline_tree_oid": "b" * 40,
                "baseline_metadata_sha256": "1" * 64,
                "baseline_object_closure_sha256": "2" * 64,
            },
        )
        self.assertEqual(baseline.state, PatchCandidateState.BASELINE_VERIFIED)
        self.assertTrue(self.registry.assert_patch_git_mutation_allowed().git_mutation_permitted)
        branch = self.registry.transition(
            PatchCandidateState.BRANCH_READY,
            event="LOCAL_CANDIDATE_BRANCH_CREATED",
            data={
                "branch_created": True,
                "tracking_branch_absent": True,
                "upstream_absent": True,
                "candidate_branch": "bridge/patch-candidate/patch-001",
                "head_oid": "a" * 40,
            },
        )
        self.assertEqual(branch.state, PatchCandidateState.BRANCH_READY)

    def test_initial_patch_registry_is_distinct_and_bundle_is_handle_verified(self):
        snapshot = self.registry.current()
        self.assertEqual(snapshot.lifecycle, "patch")
        self.assertEqual(snapshot.state, PatchCandidateState.BUNDLE_PERSISTED)
        self.assertFalse(snapshot.cleanup_prohibited)
        with self.assertRaises(InvalidTransition):
            self.registry.assert_patch_git_mutation_allowed()
        with CandidateRegistry.open_patch(self.store, self.candidate_id) as reopened:
            self.assertEqual(reopened.current().state, PatchCandidateState.BUNDLE_PERSISTED)
        with self.assertRaises(RegistryCorrupt):
            CandidateRegistry.open_mission(self.store, self.candidate_id)

    def test_create_patch_rejects_bundle_digest_mismatch_before_registry_creation(self):
        evidence = self.bundle_evidence()
        evidence["bundle_sha256"] = "0" * 64
        with self.assertRaisesRegex(CandidateRegistryError, "digest"):
            CandidateRegistry.create_patch(self.store, "patch-bad", evidence)
        self.assertFalse((self.store / "patch-bad").exists())

    def test_recovery_rejects_replaced_source_bundle_without_cleanup(self):
        registry_path = self.store / self.candidate_id
        self.registry.close()
        moved = self.base / "bundle-original"
        os.rename(self.bundle_path, moved)
        self.bundle_path.write_bytes(self.bundle_bytes)
        with self.assertRaises(RegistryRecoveryRequired):
            CandidateRegistry.open_patch(self.store, self.candidate_id)
        self.assertTrue(moved.is_file())
        self.assertTrue((registry_path / "record-00000000000000000000.json").is_file())

    def test_patch_state_machine_requires_baseline_verification_before_branch(self):
        self.assertEqual(self.registry.current().state, PatchCandidateState.BUNDLE_PERSISTED)
        with self.assertRaises(InvalidTransition):
            self.registry.transition(
                PatchCandidateState.BRANCH_READY,
                event="SKIP_BASELINE",
                data={
                    "branch_created": True,
                    "tracking_branch_absent": True,
                    "upstream_absent": True,
                    "candidate_branch": "bridge/patch-candidate/patch-001",
                    "head_oid": "a" * 40,
                },
            )
        self.allocate_and_clone()
        self.assertEqual(self.registry.current().state, PatchCandidateState.CLONING)
        self.import_after_already_cloned_is_not_permitted()

    def import_after_already_cloned_is_not_permitted(self):
        # The preceding test deliberately leaves the registry at CLONING.
        with self.assertRaises(InvalidTransition):
            self.registry.transition(
                PatchCandidateState.BRANCH_READY,
                event="SKIP_CLONED_UNVERIFIED_AND_BASELINE",
                data={},
            )

    def test_patch_registry_replays_hash_chain_and_cannot_be_opened_as_mission(self):
        self.qualify_baseline_and_branch()
        self.registry.close()
        with CandidateRegistry.open_patch(self.store, self.candidate_id) as reopened:
            history = reopened.history()
            self.assertEqual(
                [item.state for item in history],
                [
                    PatchCandidateState.BUNDLE_PERSISTED,
                    PatchCandidateState.ALLOCATING,
                    PatchCandidateState.CLONING,
                    PatchCandidateState.CLONED_UNVERIFIED,
                    PatchCandidateState.BASELINE_VERIFIED,
                    PatchCandidateState.BRANCH_READY,
                ],
            )
            self.assertTrue(all(item.lifecycle == "patch" for item in history))
        with self.assertRaises(RegistryConflict):
            CandidateRegistry.create(self.store, self.candidate_id)

    def test_patch_registry_requires_exact_candidate_branch_and_no_upstream(self):
        self.import_repository()
        self.registry.transition(
            PatchCandidateState.BASELINE_VERIFIED,
            event="BASELINE_INDEPENDENTLY_VERIFIED",
            data={
                "baseline_verified": True,
                "object_closure_verified": True,
                "git_metadata_independence_verified": True,
                "alternates_absent": True,
                "shared_common_directory_absent": True,
                "baseline_commit_oid": "a" * 40,
                "baseline_tree_oid": "b" * 40,
                "baseline_metadata_sha256": "1" * 64,
                "baseline_object_closure_sha256": "2" * 64,
            },
        )
        invalid_branch = {
            "branch_created": True,
            "tracking_branch_absent": True,
            "upstream_absent": True,
            "candidate_branch": "bridge/patch-candidate/other-id",
            "head_oid": "a" * 40,
        }
        with self.assertRaisesRegex(CandidateRegistryError, "exact Candidate ID"):
            self.registry.transition(
                PatchCandidateState.BRANCH_READY,
                event="LOCAL_CANDIDATE_BRANCH_CREATED",
                data=invalid_branch,
            )
        self.assertEqual(self.registry.current().state, PatchCandidateState.BASELINE_VERIFIED)
        invalid_remote = {
            "branch_created": True,
            "tracking_branch_absent": True,
            "upstream_absent": True,
            "candidate_branch": "bridge/patch-candidate/patch-001",
            "head_oid": "a" * 40,
            "canonical_remote": "https://user:secret@example.invalid/repo.git",
        }
        with self.assertRaisesRegex(CandidateRegistryError, "credential-bearing"):
            self.registry.transition(
                PatchCandidateState.BRANCH_READY,
                event="LOCAL_CANDIDATE_BRANCH_CREATED",
                data=invalid_remote,
            )
        self.assertEqual(self.registry.current().state, PatchCandidateState.BASELINE_VERIFIED)

    def test_patch_handoff_rename_itself_transfers_ownership(self):
        self.qualify_baseline_and_branch()
        self.registry.transition(
            PatchCandidateState.TRANSFORMING,
            event="TRANSFORM_INTENT_DURABLE",
            data={"transform_intent_durable": True},
        )
        self.registry.transition(
            PatchCandidateState.TRANSFORMED,
            event="TRANSFORM_COMPLETED",
            data={
                "transform_completed": True,
                "expected_tree_oid": "c" * 40,
                "expected_worktree_manifest_sha256": "3" * 64,
                "patch_manifest_sha256": "4" * 64,
            },
        )
        marker_parent = self.candidate_path / ".git" / "bridge-meta" / "patch-candidate"
        marker_parent.mkdir(parents=True)
        marker = marker_parent / "handoff-marker.v1.json"
        marker.write_bytes(b'{"schema":1,"candidate_id":"patch-001"}')
        marker_identity = self.file_identity(marker_parent, marker.name)
        self.registry.transition(
            PatchCandidateState.VERIFYING,
            event="MARKER_DURABLE",
            data={
                "marker_durable": True,
                "marker_relative_path": ".git/bridge-meta/patch-candidate/handoff-marker.v1.json",
                "marker_identity": marker_identity.to_dict(),
                "marker_sha256": hashlib.sha256(marker.read_bytes()).hexdigest(),
            },
        )
        self.registry.transition(
            PatchCandidateState.READY_STAGED,
            event="STAGING_VERIFICATION_PASSED",
            data={
                "expected_tree_verified": True,
                "working_tree_bytes_verified": True,
                "metadata_inventory_verified": True,
                "configuration_verified": True,
                "verification_attestation_sha256": "5" * 64,
                "working_tree_manifest_sha256": "6" * 64,
                "metadata_inventory_sha256": "7" * 64,
            },
        )
        staging_identity = self.identity(self.candidate_path)
        handoff_data = {
            "handoff_intent_durable": True,
            "same_volume_activation": True,
            "handoff_token": "handoff-token-001",
            "staging_path": str(self.candidate_path),
            "ready_path": str(self.ready_path),
            "staging_directory_identity": staging_identity.to_dict(),
            "staging_parent_directory_identity": self.candidate_parent_identity.to_dict(),
            "ready_parent_directory_identity": self.candidate_parent_identity.to_dict(),
        }
        self.registry.transition(
            PatchCandidateState.HANDOFF_PENDING,
            event="HANDOFF_INTENT_DURABLE",
            data=handoff_data,
        )
        with SafeDirectory.open(self.candidate_parent) as source_parent, \
             SafeDirectory.open(self.candidate_parent) as ready_parent, \
             source_parent.open_directory(self.candidate_id, for_rename=True) as staging:
            renamed_identity = source_parent.rename_directory_no_replace(
                staging, ready_parent, "ready-patch-001"
            )
        self.assertTrue(renamed_identity.same_object(staging_identity))
        owner = self.registry.transition(
            PatchCandidateState.OWNER_OWNED,
            event="ACTIVATION_RENAME_SUCCEEDED",
            data={
                "activation_rename_succeeded": True,
                "ready_directory_identity": renamed_identity.to_dict(),
            },
        )
        self.assertEqual(owner.state, PatchCandidateState.OWNER_OWNED)
        self.assertTrue(owner.cleanup_prohibited)
        self.assertFalse(owner.git_mutation_permitted)
        self.assertEqual(owner.data["ready_path"], str(self.ready_path))
        with self.assertRaises(InvalidTransition):
            self.registry.transition(
                PatchCandidateState.QUARANTINED,
                event="AUTOMATIC_ROLLBACK",
                data={"reason": "must remain owner owned"},
            )

