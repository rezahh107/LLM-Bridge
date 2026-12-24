from __future__ import annotations

import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import threading
import unittest

import candidate_registry as registry_module
from unittest.mock import patch

from candidate_registry import (
    CandidateRegistry,
    CandidateState,
    LOCK_CONTENT,
    InvalidTransition,
    RegistryBusy,
    RegistryConflict,
    RegistryCorrupt,
    RegistryRecoveryRequired,
)
from filesystem import FilesystemIdentityError, FilesystemIntegrityError, SafeDirectory


def registering_data(candidate_path: Path, candidate_identity, parent_identity, worktree_identity):
    return {
        "source_repository_identity": {
            "git_common_dir": "/source/.git",
            "repository_id": "source-fixture",
            "object_format": "sha1",
        },
        "source_commit_oid": "a" * 40,
        "source_tree_oid": "b" * 40,
        "candidate_branch": "bridge/mission-candidate/candidate-001",
        "candidate_path": str(candidate_path),
        "candidate_path_identity": candidate_identity.to_dict(),
        "parent_directory_identity": parent_identity.to_dict(),
        "expected_worktree_identity": worktree_identity.to_dict(),
        "git_metadata_snapshot": {"head": "a" * 40, "branch_reference_absent": True},
        "worktree_registration_snapshot": {"registration_absent": True},
        "expected_postconditions": {"head": "a" * 40, "worktree": "registered"},
        "branch_reference_absent": True,
        "worktree_registration_absent": True,
        "candidate_path_available": True,
    }


def _hold_writer_lock_in_process(
    store_path: str,
    candidate_id: str,
    acquired_event,
    release_event,
    result_queue,
):
    registry = None
    try:
        registry = CandidateRegistry.open(store_path, candidate_id)
        with registry._writer_guard():
            acquired_event.set()
            if not release_event.wait(timeout=20):
                raise TimeoutError("Timed out while holding the Candidate registry writer lock.")
        result_queue.put(("holder", "released"))
    except BaseException as error:
        result_queue.put(("holder", "error", f"{type(error).__name__}: {error}"))
    finally:
        if registry is not None:
            registry.close()


def _attempt_registry_write_in_process(
    store_path: str,
    candidate_id: str,
    result_queue,
):
    registry = None
    try:
        try:
            registry = CandidateRegistry.open(store_path, candidate_id)
        except RegistryBusy:
            result_queue.put(("contender", "busy"))
            return
        try:
            snapshot = registry.transition(
                CandidateState.CREATING,
                event="PROCESS_CONTENTION_PROBE",
                data={"writer": "independent-process"},
                expected_sequence=0,
            )
        except RegistryBusy:
            result_queue.put(("contender", "busy"))
        except BaseException as error:
            result_queue.put(("contender", "error", f"{type(error).__name__}: {error}"))
        else:
            result_queue.put(("contender", "acquired", snapshot.sequence))
    except BaseException as error:
        result_queue.put(("contender", "error", f"{type(error).__name__}: {error}"))
    finally:
        if registry is not None:
            registry.close()


def _attempt_review_required_during_git_lease(
    store_path: str,
    candidate_id: str,
    expected_sequence: int,
    registry_ready_event,
    lease_started_event,
    release_event,
    result_queue,
):
    registry = None
    try:
        registry = CandidateRegistry.open(store_path, candidate_id)
        registry_ready_event.set()
        if not lease_started_event.wait(timeout=20):
            raise TimeoutError("Timed out waiting for Actor A to start the Git mutation lease.")
        try:
            registry.transition(
                CandidateState.REVIEW_REQUIRED,
                event="REVIEW_REQUIRED_CONCURRENT_WITH_GIT",
                expected_sequence=expected_sequence,
                expected_state=CandidateState.REGISTERING,
            )
        except RegistryBusy:
            result_queue.put(("actor-b", "blocked-by-git-lease"))
        else:
            result_queue.put(("actor-b", "unexpected-transition-during-git-lease"))
            return
        if not release_event.wait(timeout=20):
            raise TimeoutError("Timed out waiting for Actor A to finish the Git mutation.")
        snapshot = registry.transition(
            CandidateState.REVIEW_REQUIRED,
            event="REVIEW_REQUIRED_AFTER_GIT",
            expected_sequence=expected_sequence + 1,
            expected_state=CandidateState.REGISTERED,
        )
        result_queue.put(("actor-b", "review-required", snapshot.sequence))
    except BaseException as error:
        result_queue.put(("actor-b", "error", f"{type(error).__name__}: {error}"))
    finally:
        if registry is not None:
            registry.close()


class CandidateRegistryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.store = self.base / "bridge-state"
        self.store.mkdir()
        self.candidate_path = self.base / "candidate-worktree"
        self.candidate_path.mkdir()
        with SafeDirectory.open(self.base) as parent:
            self.parent_identity = parent.identity
        with SafeDirectory.open(self.candidate_path) as candidate:
            self.candidate_identity = candidate.identity
        self.worktree_identity = self.candidate_identity

    def create(self, candidate_id="candidate-001"):
        registry = CandidateRegistry.create(
            self.store, candidate_id,
            request={"mission_id": "mission-fixture", "source_branch": "main"},
        )
        self.addCleanup(registry.close)
        return registry

    def registering(self):
        return registering_data(
            self.candidate_path,
            self.candidate_identity,
            self.parent_identity,
            self.worktree_identity,
        )

    def test_writer_guard_keeps_lock_bytes_readable_on_a_second_handle(self):
        registry = self.create()
        with registry.directory.open_file("writer.lock") as before:
            initial_size = before.identity.size
            self.assertEqual(before.read_all(max_bytes=256), LOCK_CONTENT)
        self.assertEqual(initial_size, len(LOCK_CONTENT))

        # The same read path used by _read_records must work while the exclusive
        # writer lock is held. The coordination range is deliberately beyond EOF.
        with registry._writer_guard():
            with registry.directory.open_file("writer.lock") as second_handle:
                self.assertEqual(second_handle.read_all(max_bytes=256), LOCK_CONTENT)
                self.assertEqual(second_handle.identity.size, initial_size)
            records = registry._read_records()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, CandidateState.REQUESTED)

        with registry.directory.open_file("writer.lock") as after:
            self.assertEqual(after.identity.size, initial_size)
            self.assertEqual(after.read_all(max_bytes=256), LOCK_CONTENT)

    def test_initial_request_is_durable_but_git_mutation_is_blocked(self):
        registry = self.create()
        snapshot = registry.current()
        self.assertEqual(snapshot.state, CandidateState.REQUESTED)
        self.assertFalse(snapshot.cleanup_prohibited)
        self.assertEqual(snapshot.sequence, 0)
        with self.assertRaises(InvalidTransition):
            with registry.assert_git_mutation_allowed():
                self.fail("A REQUESTED Candidate must not yield a Git mutation lease.")

    def test_pre_registration_state_flow_and_failure_outcome(self):
        registry = self.create()
        creating = registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        self.assertEqual(creating.state, CandidateState.CREATING)
        self.assertFalse(creating.cleanup_prohibited)
        failed = registry.transition(
            CandidateState.CREATION_FAILED,
            event="PREPARATION_FAILED",
            data={"reason": "filesystem preflight failed", "git_mutation_possible": False},
        )
        self.assertEqual(failed.state, CandidateState.CREATION_FAILED)
        self.assertFalse(failed.cleanup_prohibited)
        with self.assertRaises(InvalidTransition):
            registry.transition(CandidateState.CREATING, event="RETRY")

    def test_creation_failed_requires_explicit_no_git_mutation_evidence(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        with self.assertRaises(InvalidTransition):
            registry.transition(
                CandidateState.CREATION_FAILED,
                event="PREPARATION_FAILED",
                data={"reason": "unknown"},
            )
        self.assertEqual(registry.current().state, CandidateState.CREATING)

    def test_registering_is_durable_boundary_and_cleanup_is_monotonic(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        registering = registry.transition(
            CandidateState.REGISTERING,
            event="REGISTERING_INTENT_DURABLE",
            data=self.registering(),
            expected_sequence=1,
            expected_state=CandidateState.CREATING,
        )
        self.assertTrue(registering.cleanup_prohibited)
        with registry.assert_git_mutation_allowed() as lease:
            self.assertTrue(lease.git_mutation_permitted)
            self.assertEqual(lease.state, CandidateState.REGISTERING)
        registered = registry.transition(CandidateState.REGISTERED, event="WORKTREE_REGISTERED")
        self.assertTrue(registered.cleanup_prohibited)
        with registry.assert_git_mutation_allowed() as lease:
            self.assertTrue(lease.cleanup_prohibited)
            self.assertEqual(lease.state, CandidateState.REGISTERED)

    def test_registering_missing_required_evidence_is_rejected_before_publication(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        data = self.registering()
        del data["parent_directory_identity"]
        with self.assertRaisesRegex(Exception, "missing mandatory evidence"):
            registry.transition(CandidateState.REGISTERING, event="REGISTERING", data=data)
        self.assertEqual(registry.current().state, CandidateState.CREATING)
        self.assertFalse(any(path.name.startswith(".pending-") for path in
                             (self.store / "candidate-001").iterdir()))

    def test_registering_requires_absence_checks_and_real_directory_identities(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        data = self.registering()
        data["branch_reference_absent"] = False
        with self.assertRaisesRegex(Exception, "branch_reference_absent"):
            registry.transition(CandidateState.REGISTERING, event="REGISTERING", data=data)

    def test_crash_during_record_publication_is_preserved_for_recovery(self):
        registry = self.create()
        def crash(stage):
            if stage == "after_file_flush":
                raise RuntimeError("simulated crash")
        with self.assertRaises(RuntimeError):
            registry.transition(
                CandidateState.CREATING, event="PREPARATION_STARTED",
                fault_hook=crash,
            )
        with self.assertRaises(RegistryRecoveryRequired):
            registry.recover()
        pending = [name for name in (self.store / "candidate-001").iterdir()
                   if name.name.startswith(".pending-")]
        self.assertEqual(len(pending), 1)
        self.assertTrue(pending[0].is_file())

    def test_restart_reconstructs_registering_without_cleanup(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        registry.transition(
            CandidateState.REGISTERING,
            event="REGISTERING_INTENT_DURABLE",
            data=self.registering(),
        )
        registry.close()
        with CandidateRegistry.open(self.store, "candidate-001") as reopened:
            snapshot = reopened.recover()
            self.assertEqual(snapshot.state, CandidateState.REGISTERING)
            self.assertTrue(snapshot.cleanup_prohibited)
            with reopened.assert_git_mutation_allowed() as lease:
                self.assertTrue(lease.git_mutation_permitted)
                self.assertEqual(lease.state, CandidateState.REGISTERING)
            self.assertEqual(len(reopened.history()), 3)

    def test_hash_chain_detects_external_record_edit_and_preserves_it(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        path = self.store / "candidate-001" / "record-00000000000000000001.json"
        content = json.loads(path.read_text(encoding="utf-8"))
        content["data"] = {"externally_edited": True}
        path.write_text(json.dumps(content, sort_keys=True, separators=(",", ":")), encoding="utf-8")
        with self.assertRaises(RegistryCorrupt):
            registry.recover()
        self.assertTrue(path.exists())

    def test_fnd10_record_replacement_with_same_bytes_is_not_same_generation(self):
        registry = self.create()
        path = self.store / "candidate-001" / "record-00000000000000000000.json"
        original = path.read_bytes()
        with SafeDirectory.open(path.parent) as directory:
            with directory.open_file(path.name) as record:
                original_identity = record.identity
        path.unlink()
        path.write_bytes(original)
        with SafeDirectory.open(path.parent) as directory:
            with directory.open_file(path.name) as replacement:
                self.assertFalse(original_identity.same_object(replacement.identity))
        with self.assertRaises(RegistryCorrupt):
            registry.recover()

    def test_fnd12_registry_directory_path_swap_does_not_redirect_pinned_handle(self):
        registry = self.create()
        original = self.store / "candidate-001"
        moved = self.store / "moved-candidate"
        outside = self.base / "outside"
        outside.mkdir()
        os.rename(original, moved)
        try:
            os.symlink(outside, original, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            os.rename(moved, original)
            self.skipTest(f"Directory symlinks are unavailable: {error}")
        # The registry uses its already-open directory capability and does not
        # follow the replacement symlink. Reopening by path must fail closed.
        with self.assertRaises((FilesystemIdentityError, FilesystemIntegrityError)):
            CandidateRegistry.open(self.store, "candidate-001")
        snapshot = registry.current()
        self.assertEqual(snapshot.state, CandidateState.REQUESTED)
        self.assertFalse((outside / "record-00000000000000000000.json").exists())

    def test_registering_rejects_nonempty_candidate_path_without_mutating_it(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        original = self.candidate_path / "pre-existing-user-data.txt"
        original.write_bytes(b"preserve")
        with self.assertRaisesRegex(Exception, "empty Bridge-prepared directory"):
            registry.transition(
                CandidateState.REGISTERING,
                event="REGISTERING_INTENT_DURABLE",
                data=self.registering(),
            )
        self.assertEqual(registry.current().state, CandidateState.CREATING)
        self.assertEqual(original.read_bytes(), b"preserve")
        self.assertFalse(any(path.name.startswith(".pending-") for path in
                             (self.store / "candidate-001").iterdir()))

    def test_registering_rejects_parent_identity_mismatch(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        data = self.registering()
        data["parent_directory_identity"] = self.candidate_identity.to_dict()
        with self.assertRaisesRegex(Exception, "parent directory identity"):
            registry.transition(
                CandidateState.REGISTERING,
                event="REGISTERING_INTENT_DURABLE",
                data=data,
            )
        self.assertEqual(registry.current().state, CandidateState.CREATING)

    def test_registering_requires_branch_name_to_match_candidate_id(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        data = self.registering()
        data["candidate_branch"] = "bridge/mission-candidate/some-other-id"
        with self.assertRaisesRegex(Exception, "exact Candidate ID"):
            registry.transition(
                CandidateState.REGISTERING,
                event="REGISTERING_INTENT_DURABLE",
                data=data,
            )
        self.assertEqual(registry.current().state, CandidateState.CREATING)

    def test_requested_cannot_skip_creating_to_creation_failed(self):
        registry = self.create()
        with self.assertRaises(InvalidTransition):
            registry.transition(
                CandidateState.CREATION_FAILED,
                event="PREPARATION_FAILED",
                data={"reason": "preflight", "git_mutation_possible": False},
            )
        self.assertEqual(registry.current().state, CandidateState.REQUESTED)

    def test_ready_for_owner_review_blocks_further_bridge_git_mutation(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        registry.transition(
            CandidateState.REGISTERING,
            event="REGISTERING_INTENT_DURABLE",
            data=self.registering(),
        )
        registry.transition(CandidateState.REGISTERED, event="WORKTREE_REGISTERED")
        registry.transition(CandidateState.APPLYING, event="APPLY_STARTED")
        ready = registry.transition(
            CandidateState.READY_FOR_OWNER_REVIEW,
            event="CANDIDATE_READY",
        )
        self.assertTrue(ready.cleanup_prohibited)
        self.assertFalse(ready.git_mutation_permitted)
        with self.assertRaises(InvalidTransition):
            with registry.assert_git_mutation_allowed():
                self.fail("READY_FOR_OWNER_REVIEW must not yield a Git mutation lease.")

    def test_owner_owned_requires_the_explicit_open_candidate_event(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        registry.transition(
            CandidateState.REGISTERING,
            event="REGISTERING_INTENT_DURABLE",
            data=self.registering(),
        )
        registry.transition(CandidateState.REGISTERED, event="WORKTREE_REGISTERED")
        registry.transition(CandidateState.APPLYING, event="APPLY_STARTED")
        registry.transition(CandidateState.READY_FOR_OWNER_REVIEW, event="CANDIDATE_READY")
        with self.assertRaisesRegex(InvalidTransition, "explicit Open Candidate action"):
            registry.transition(CandidateState.OWNER_OWNED, event="AUTOMATIC_HANDOFF")
        self.assertEqual(registry.current().state, CandidateState.READY_FOR_OWNER_REVIEW)

    def test_replay_rejects_owner_owned_without_explicit_open_event(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        registry.transition(
            CandidateState.REGISTERING, event="REGISTERING_INTENT_DURABLE", data=self.registering()
        )
        registry.transition(CandidateState.REGISTERED, event="WORKTREE_REGISTERED")
        registry.transition(CandidateState.APPLYING, event="APPLY_STARTED")
        registry.transition(CandidateState.READY_FOR_OWNER_REVIEW, event="CANDIDATE_READY")
        registry.transition(CandidateState.OWNER_OWNED, event="OWNER_OPENED_CANDIDATE")
        path = self.store / "candidate-001" / "record-00000000000000000006.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["event"] = "AUTOMATIC_HANDOFF"
        record["record_sha256"] = registry_module._record_digest(record)
        with self.assertRaisesRegex(RegistryCorrupt, "OWNER_OPENED_CANDIDATE"):
            registry._validate_record(
                record, sequence=6, previous_sha=record["previous_record_sha256"],
                previous_state=CandidateState.READY_FOR_OWNER_REVIEW,
            )

    def test_candidate_id_is_portable_for_git_and_windows_filesystems(self):
        for invalid in ("UPPERCASE", "a..b", "candidate.lock", "CON", "bad@{id"):
            with self.subTest(candidate_id=invalid):
                with self.assertRaises(Exception):
                    CandidateRegistry.create(self.store, invalid)

    def test_owner_owned_is_terminal_for_automatic_registry_transitions(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        registry.transition(CandidateState.REGISTERING, event="REGISTERING", data=self.registering())
        registry.transition(CandidateState.REGISTERED, event="REGISTERED")
        registry.transition(CandidateState.APPLYING, event="APPLYING")
        registry.transition(CandidateState.READY_FOR_OWNER_REVIEW, event="READY")
        owner = registry.transition(CandidateState.OWNER_OWNED, event="OWNER_OPENED_CANDIDATE")
        self.assertTrue(owner.cleanup_prohibited)
        with self.assertRaises(InvalidTransition):
            registry.transition(CandidateState.REVIEW_REQUIRED, event="AUTOMATIC_REVIEW")
        with self.assertRaises(InvalidTransition):
            registry.transition(CandidateState.CLEANUP_PENDING, event="AUTOMATIC_CLEANUP")

    def test_two_writers_cannot_commit_the_same_expected_sequence(self):
        registry = self.create()
        errors = []
        completed = []
        barrier = threading.Barrier(2)

        def writer(label):
            barrier.wait()
            try:
                completed.append(registry.transition(
                    CandidateState.CREATING,
                    event="PREPARATION_STARTED",
                    data={"writer": label},
                    expected_sequence=0,
                ).sequence)
            except (RegistryBusy, RegistryConflict) as error:
                errors.append(type(error).__name__)

        first = threading.Thread(target=writer, args=("one",))
        second = threading.Thread(target=writer, args=("two",))
        first.start()
        second.start()
        first.join()
        second.join()
        self.assertEqual(len(completed), 1)
        self.assertEqual(len(errors), 1)
        self.assertEqual(registry.current().sequence, 1)

    def test_writer_guard_excludes_an_independent_process(self):
        registry = self.create()
        context = multiprocessing.get_context("spawn")
        acquired_event = context.Event()
        release_event = context.Event()
        results = context.Queue()
        holder = context.Process(
            target=_hold_writer_lock_in_process,
            args=(
                str(self.store),
                "candidate-001",
                acquired_event,
                release_event,
                results,
            ),
        )
        contender = context.Process(
            target=_attempt_registry_write_in_process,
            args=(str(self.store), "candidate-001", results),
        )
        contender_started = False
        try:
            holder.start()
            self.assertTrue(
                acquired_event.wait(timeout=20),
                "The independent holder process did not acquire the writer lock.",
            )
            contender.start()
            contender_started = True
            contender_result = results.get(timeout=20)
        finally:
            release_event.set()
            holder.join(timeout=20)
            if holder.is_alive():
                holder.terminate()
                holder.join(timeout=5)
            if contender_started:
                contender.join(timeout=20)
                if contender.is_alive():
                    contender.terminate()
                    contender.join(timeout=5)

        holder_result = results.get(timeout=5) if holder.exitcode == 0 else None
        results.close()
        results.join_thread()

        self.assertEqual(holder.exitcode, 0, "The lock-holder process failed.")
        self.assertEqual(contender.exitcode, 0, "The contender process failed.")
        self.assertEqual(holder_result, ("holder", "released"))
        self.assertEqual(contender_result, ("contender", "busy"))
        self.assertEqual(registry.current().sequence, 0)

        committed = registry.transition(
            CandidateState.CREATING,
            event="PROCESS_LOCK_RELEASED",
            expected_sequence=0,
        )
        self.assertEqual(committed.sequence, 1)

    def test_open_reports_registry_busy_while_writer_transaction_is_active(self):
        registry = self.create()
        context = multiprocessing.get_context("spawn")
        acquired = context.Event()
        release = context.Event()
        results = context.Queue()
        actor = context.Process(
            target=_hold_writer_lock_in_process,
            args=(str(self.store), "candidate-001", acquired, release, results),
        )
        actor.start()
        try:
            self.assertTrue(acquired.wait(timeout=20), "Actor A did not acquire the writer lock.")
            with self.assertRaises(RegistryBusy):
                CandidateRegistry.open(self.store, "candidate-001")
        finally:
            release.set()
            actor.join(timeout=20)
            if actor.is_alive():
                actor.terminate()
                actor.join(timeout=5)
        self.assertEqual(actor.exitcode, 0)
        self.assertEqual(results.get(timeout=5), ("holder", "released"))

    def test_open_reports_busy_during_initial_record_publication(self):
        entered = threading.Event()
        release = threading.Event()
        result = {}
        original = CandidateRegistry._append_record

        def pause_initial_record(registry, **kwargs):
            if kwargs.get("sequence") == 0:
                entered.set()
                if not release.wait(timeout=20):
                    raise TimeoutError("Timed out holding initial record publication.")
            return original(registry, **kwargs)

        def create_registry():
            registry = None
            try:
                registry = CandidateRegistry.create(
                    self.store, "candidate-create-race",
                    request={"mission_id": "create-race"},
                )
                registry.close()
                result["created"] = True
            except BaseException as error:
                result["error"] = error
            finally:
                if registry is not None:
                    registry.close()

        with patch.object(CandidateRegistry, "_append_record", pause_initial_record):
            creator = threading.Thread(target=create_registry)
            creator.start()
            self.assertTrue(entered.wait(timeout=20), "Creator did not enter initial record publication.")
            try:
                with self.assertRaises(RegistryBusy):
                    CandidateRegistry.open(self.store, "candidate-create-race")
            finally:
                release.set()
                creator.join(timeout=20)
        self.assertFalse(creator.is_alive())
        self.assertTrue(result.get("created"), repr(result.get("error")))

    def test_review_required_transition_cannot_cross_a_git_mutation_lease(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        registering = registry.transition(
            CandidateState.REGISTERING,
            event="REGISTERING_INTENT_DURABLE",
            data=self.registering(),
            expected_sequence=1,
            expected_state=CandidateState.CREATING,
        )
        self.assertEqual(registering.sequence, 2)

        context = multiprocessing.get_context("spawn")
        registry_ready = context.Event()
        lease_started = context.Event()
        release_lease = context.Event()
        results = context.Queue()
        actor_b = context.Process(
            target=_attempt_review_required_during_git_lease,
            args=(
                str(self.store), "candidate-001", registering.sequence,
                registry_ready, lease_started, release_lease, results,
            ),
        )
        actor_b.start()
        self.assertTrue(registry_ready.wait(timeout=20), "Actor B did not open the registry before the lease.")
        mutation_effect = []
        effect_marker = self.candidate_path / "simulated-git-mutation.bin"
        try:
            with registry.assert_git_mutation_allowed() as lease:
                self.assertEqual(lease.state, CandidateState.REGISTERING)
                lease_started.set()
                blocked = results.get(timeout=20)
                self.assertEqual(blocked, ("actor-b", "blocked-by-git-lease"))
                self.assertFalse(effect_marker.exists())
                effect_marker.write_bytes(b"git-effect-completed-under-lease")
                mutation_effect.append(("git-effect-completed", lease.sequence))
                registered = registry.transition(
                    CandidateState.REGISTERED,
                    event="WORKTREE_REGISTERED",
                    expected_sequence=registering.sequence,
                    expected_state=CandidateState.REGISTERING,
                )
                self.assertEqual(registered.sequence, registering.sequence + 1)
        finally:
            release_lease.set()
            actor_b.join(timeout=20)
            if actor_b.is_alive():
                actor_b.terminate()
                actor_b.join(timeout=5)

        committed = results.get(timeout=5) if actor_b.exitcode == 0 else None
        results.close()
        results.join_thread()
        self.assertEqual(actor_b.exitcode, 0, "Actor B did not complete cleanly.")
        self.assertEqual(mutation_effect, [("git-effect-completed", registering.sequence)])
        self.assertEqual(effect_marker.read_bytes(), b"git-effect-completed-under-lease")
        self.assertEqual(committed, ("actor-b", "review-required", registering.sequence + 2))
        self.assertEqual(registry.current().state, CandidateState.REVIEW_REQUIRED)

    def test_unknown_registry_artifact_is_not_deleted(self):
        registry = self.create()
        evidence = self.store / "candidate-001" / "unknown.bin"
        evidence.write_bytes(b"preserve")
        with self.assertRaises(RegistryRecoveryRequired):
            registry.recover()
        self.assertEqual(evidence.read_bytes(), b"preserve")

    def test_fnd11_recovery_rejects_candidate_path_replacement_without_cleanup(self):
        registry = self.create()
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        registry.transition(
            CandidateState.REGISTERING,
            event="REGISTERING_INTENT_DURABLE",
            data=self.registering(),
        )
        moved = self.base / "candidate-moved"
        os.rename(self.candidate_path, moved)
        self.candidate_path.mkdir()
        replacement_data = self.candidate_path / "owner-data.txt"
        replacement_data.write_bytes(b"replacement-owner-data")

        with self.assertRaises(RegistryRecoveryRequired):
            registry.recover()
        self.assertTrue(moved.is_dir())
        self.assertTrue((self.store / "candidate-001" /
                         "record-00000000000000000000.json").is_file())
        self.assertEqual(replacement_data.read_bytes(), b"replacement-owner-data")

    def test_fnd11_reopen_rejects_parent_directory_replacement_without_cleanup(self):
        parent_path = self.base / "owner-parent"
        parent_path.mkdir()
        candidate_path = parent_path / "candidate-worktree"
        candidate_path.mkdir()
        with SafeDirectory.open(parent_path) as parent:
            parent_identity = parent.identity
        with SafeDirectory.open(candidate_path) as candidate:
            candidate_identity = candidate.identity
        data = registering_data(
            candidate_path, candidate_identity, parent_identity, candidate_identity,
        )
        data["candidate_branch"] = "bridge/mission-candidate/parent-swap"

        registry = self.create("parent-swap")
        registry.transition(CandidateState.CREATING, event="PREPARATION_STARTED")
        registry.transition(
            CandidateState.REGISTERING,
            event="REGISTERING_INTENT_DURABLE",
            data=data,
        )
        registry.close()

        moved_parent = self.base / "owner-parent-moved"
        os.rename(parent_path, moved_parent)
        parent_path.mkdir()
        replacement_candidate = parent_path / "candidate-worktree"
        replacement_candidate.mkdir()
        sentinel = replacement_candidate / "owner-data.txt"
        sentinel.write_bytes(b"do-not-delete")

        with self.assertRaises(RegistryRecoveryRequired):
            CandidateRegistry.open(self.store, "parent-swap")
        self.assertTrue((moved_parent / "candidate-worktree").is_dir())
        self.assertEqual(sentinel.read_bytes(), b"do-not-delete")


if __name__ == "__main__":
    unittest.main()
