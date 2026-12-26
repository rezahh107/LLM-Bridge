from __future__ import annotations

import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest

from filesystem import SafeDirectory
from journal_store import (
    JournalBusy, JournalCorrupt, JournalConflict, JournalError, JournalRecoveryRequired,
    JournalStore,
)


def _try_append(parent, queue):
    try:
        with SafeDirectory.open(parent) as directory:
            with JournalStore.open(directory, "TEST", "journal-1") as journal:
                journal.append("OTHER", {})
        queue.put("appended")
    except JournalBusy:
        queue.put("busy")


class JournalStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.parent = SafeDirectory.open(self.root)
        self.addCleanup(self.parent.close)

    def create(self):
        journal = JournalStore.create(self.parent, "TEST", "journal-1", "CREATED", {"n": 0})
        self.addCleanup(journal.close)
        return journal

    def reopen(self):
        journal = JournalStore.open(self.parent, "TEST", "journal-1")
        self.addCleanup(journal.close)
        return journal

    def test_records_survive_reopen_in_order(self):
        journal = self.create()
        journal.append("SECOND", {"text": "متن", "nested": [1, None, True]})
        records = self.reopen().records()
        self.assertEqual([(r.sequence, r.kind) for r in records], [(0, "CREATED"), (1, "SECOND")])
        self.assertEqual(records[1].data, {"text": "متن", "nested": [1, None, True]})

    def test_create_is_create_only(self):
        self.create()
        with self.assertRaises(JournalConflict):
            JournalStore.create(self.parent, "TEST", "journal-1", "CREATED", {})

    def test_another_process_is_excluded_for_the_whole_transaction(self):
        journal = self.create()
        context = multiprocessing.get_context("spawn")
        queue = context.Queue()
        with journal.exclusive():
            journal.append("SECOND", {})
            process = context.Process(target=_try_append, args=(str(self.root), queue))
            process.start()
            self.assertEqual(queue.get(timeout=20), "busy")
            process.join(timeout=20)
            journal.append("THIRD", {})
        process = context.Process(target=_try_append, args=(str(self.root), queue))
        process.start()
        self.assertEqual(queue.get(timeout=20), "appended")
        process.join(timeout=20)
        self.assertEqual([r.kind for r in journal.records()], ["CREATED", "SECOND", "THIRD", "OTHER"])

    def test_edit_replacement_gap_and_unknown_artifact_fail_closed_and_are_preserved(self):
        directory = self.root / "journal-1"
        journal = self.create()
        journal.append("SECOND", {"n": 1})
        journal.append("THIRD", {"n": 2})
        second = directory / f"record-{1:020d}.json"
        original = second.read_bytes()

        second.write_bytes(original.replace(b'"n":1', b'"n":9'))
        with self.assertRaises(JournalCorrupt):
            journal.records()
        second.write_bytes(original)
        self.assertEqual(len(journal.records()), 3)

        # Same bytes in a different file are not the recorded generation.
        moved = self.root / "moved"
        second.rename(moved)
        second.write_bytes(original)
        with self.assertRaises(JournalCorrupt):
            journal.records()
        second.unlink()
        with self.assertRaises(JournalCorrupt):
            journal.records()
        moved.rename(second)
        self.assertEqual(len(journal.records()), 3)

        unknown = directory / "unknown.tmp"
        unknown.write_bytes(b"keep")
        with self.assertRaises(JournalRecoveryRequired):
            journal.append("FOURTH", {})
        self.assertEqual(unknown.read_bytes(), b"keep")

    def test_journal_of_another_type_or_identity_is_rejected(self):
        self.create()
        with self.assertRaises(JournalCorrupt):
            JournalStore.open(self.parent, "OTHER", "journal-1")
        os.rename(self.root / "journal-1", self.root / "journal-2")
        with self.assertRaises(JournalCorrupt):
            JournalStore.open(self.parent, "TEST", "journal-2")

    def test_interrupted_publication_is_preserved(self):
        journal = self.create()

        def stop(_point):
            raise OSError("injected crash")

        with self.assertRaises((JournalError, OSError)):
            journal.append("SECOND", {}, fault_hook=stop)
        left = sorted(os.listdir(self.root / "journal-1"))
        self.assertGreater(len(left), 2)
        with self.assertRaises(JournalRecoveryRequired):
            journal.records()
        self.assertEqual(sorted(os.listdir(self.root / "journal-1")), left)

    def test_only_finite_canonical_json_objects_are_recorded(self):
        journal = self.create()
        for kind, data in (("lower", {}), ("GOOD", []), ("GOOD", {"x": float("nan")}),
                           ("GOOD", {"x": b"bytes"}), ("GOOD", {1: "a"})):
            with self.subTest(kind=kind, data=data), self.assertRaises(JournalError):
                journal.append(kind, data)
        self.assertEqual(len(journal.records()), 1)
        json.loads((self.root / "journal-1" / f"record-{0:020d}.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
