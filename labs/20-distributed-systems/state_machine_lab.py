from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest


TERMINAL = {"succeeded", "failed", "cancelled"}


@dataclass(frozen=True)
class Edit:
    task_id: str
    operation_id: str
    expected_revision: int
    max_attempts: int


@dataclass(frozen=True)
class Delivery:
    tag: int
    edit: Edit


EDIT = Edit("task-1", "edit-1", expected_revision=0, max_attempts=3)


class Store:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def prepare(self, edit, *, current_revision=0):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE task (
                    id TEXT PRIMARY KEY, operation_id TEXT NOT NULL UNIQUE,
                    expected_revision INTEGER NOT NULL, requested_attempts INTEGER NOT NULL,
                    state TEXT NOT NULL, owner TEXT
                );
                CREATE TABLE config (
                    id INTEGER PRIMARY KEY CHECK (id=1),
                    revision INTEGER NOT NULL, max_attempts INTEGER NOT NULL
                );
                CREATE TABLE receipt (operation_id TEXT PRIMARY KEY, revision INTEGER NOT NULL);
                CREATE TABLE outbox (task_id TEXT PRIMARY KEY, event TEXT NOT NULL);
            """)
            with db:
                db.execute("INSERT INTO config VALUES (1, ?, 4)", (current_revision,))
                db.execute("INSERT INTO task VALUES (?, ?, ?, ?, 'queued', NULL)",
                           (edit.task_id, edit.operation_id, edit.expected_revision, edit.max_attempts))

    @staticmethod
    def task_for(db, edit):
        row = db.execute(
            "SELECT operation_id, expected_revision, requested_attempts, state, owner "
            "FROM task WHERE id=?", (edit.task_id,),
        ).fetchone()
        if row is None or row[:3] != (edit.operation_id, edit.expected_revision, edit.max_attempts):
            raise ValueError("delivery conflicts with registered intent")
        return row[3], row[4]

    def claim(self, edit, worker):
        with self.transaction() as db:
            state, _ = self.task_for(db, edit)
            if state != "queued":
                return state
            db.execute("UPDATE task SET state='running', owner=? WHERE id=?", (worker, edit.task_id))
            return "claimed"

    @staticmethod
    def terminal(db, task_id, state):
        db.execute("UPDATE task SET state=? WHERE id=?", (state, task_id))
        db.execute("INSERT INTO outbox VALUES (?, ?)", (task_id, f"task.{state}"))
        return state

    def complete(self, edit, worker):
        with self.transaction() as db:
            state, owner = self.task_for(db, edit)
            if state in TERMINAL:
                return state
            if state != "running" or owner != worker:
                raise ValueError("no active claim for this worker")

            updated = db.execute(
                "UPDATE config SET max_attempts=?, revision=revision+1 WHERE id=1 AND revision=?",
                (edit.max_attempts, edit.expected_revision),
            )
            if updated.rowcount != 1:
                return self.terminal(db, edit.task_id, "failed")
            db.execute("INSERT INTO receipt VALUES (?, ?)",
                       (edit.operation_id, edit.expected_revision + 1))
            return self.terminal(db, edit.task_id, "succeeded")

    def cancel(self, edit):
        with self.transaction() as db:
            state, _ = self.task_for(db, edit)
            if state in TERMINAL:
                return state
            return self.terminal(db, edit.task_id, "cancelled")

    def snapshot(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("""
                SELECT state, config.max_attempts, config.revision,
                       (SELECT count(*) FROM receipt), (SELECT event FROM outbox)
                FROM task CROSS JOIN config
            """).fetchone()


class Queue:
    def __init__(self, edit):
        self.edit = edit
        self.tag = 0
        self.acknowledged = False
        self.drop_next_ack = False

    def deliver(self):
        if self.acknowledged:
            raise RuntimeError("message already acknowledged")
        self.tag += 1
        return Delivery(self.tag, self.edit)

    def ack(self, delivery):
        if delivery.tag != self.tag:
            raise ValueError("ACK must use the current delivery tag")
        if self.drop_next_ack:
            self.drop_next_ack = False
            return
        self.acknowledged = True


def consume(store, queue, delivery, worker):
    state = store.claim(delivery.edit, worker)
    if state == "claimed":
        state = store.complete(delivery.edit, worker)
    if state in TERMINAL:
        queue.ack(delivery)
    return state


def demo():
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "worker.sqlite"
        store = Store(path)
        store.prepare(EDIT)
        queue = Queue(EDIT)
        first = queue.deliver()
        queue.drop_next_ack = True
        print("First delivery:", first.tag, consume(store, queue, first, "w1"))
        print("ACK received:", queue.acknowledged, "stored:", store.snapshot())
        retry = queue.deliver()
        print("Redelivery:", retry.tag, consume(Store(path), queue, retry, "w2"))
        print("ACK received:", queue.acknowledged, "stored:", store.snapshot())

        for first_action in ("cancel", "complete"):
            branch = Store(Path(tmp) / f"{first_action}.sqlite")
            branch.prepare(EDIT)
            branch.claim(EDIT, "w1")
            if first_action == "cancel":
                branch.cancel(EDIT)
                branch.complete(EDIT, "w1")
            else:
                branch.complete(EDIT, "w1")
                branch.cancel(EDIT)
            print(f"{first_action} first:", branch.snapshot())


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "worker.sqlite")
        self.store.prepare(EDIT)
        self.queue = Queue(EDIT)

    def test_queued_task_cannot_finish_without_a_claim(self):
        with self.assertRaisesRegex(ValueError, "no active claim"):
            self.store.complete(EDIT, "w1")
        self.assertEqual(self.store.snapshot(), ("queued", 4, 0, 0, None))

    def test_repeat_delivery_during_active_claim_does_not_ack_or_write(self):
        first = self.queue.deliver()
        self.assertEqual(self.store.claim(first.edit, "w1"), "claimed")
        repeat = self.queue.deliver()
        self.assertEqual(consume(self.store, self.queue, repeat, "w2"), "running")
        self.assertFalse(self.queue.acknowledged)
        with self.assertRaisesRegex(ValueError, "no active claim"):
            self.store.complete(EDIT, "w2")
        self.assertEqual(self.store.snapshot(), ("running", 4, 0, 0, None))

    def test_lost_ack_then_redelivery_reuses_committed_result(self):
        self.queue.drop_next_ack = True
        original = self.queue.deliver()
        self.assertEqual(consume(self.store, self.queue, original, "w1"), "succeeded")
        self.assertFalse(self.queue.acknowledged)
        redelivery = self.queue.deliver()
        self.assertNotEqual(redelivery.tag, original.tag)
        self.assertEqual(consume(Store(self.store.path), self.queue, redelivery, "w2"), "succeeded")
        self.assertTrue(self.queue.acknowledged)
        self.assertEqual(self.store.snapshot(), ("succeeded", 3, 1, 1, "task.succeeded"))

    def test_failed_terminal_event_write_rolls_back_config_and_receipt(self):
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute("""
                CREATE TRIGGER reject_outbox BEFORE INSERT ON outbox
                BEGIN SELECT RAISE(ABORT, 'outbox unavailable'); END
            """)
        delivery = self.queue.deliver()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "outbox unavailable"):
            consume(self.store, self.queue, delivery, "w1")
        self.assertFalse(self.queue.acknowledged)
        self.assertEqual(self.store.snapshot(), ("running", 4, 0, 0, None))

    def test_same_operation_id_with_changed_arguments_is_rejected(self):
        self.assertEqual(consume(self.store, self.queue, self.queue.deliver(), "w1"), "succeeded")
        conflicting = Queue(replace(EDIT, max_attempts=5))
        with self.assertRaisesRegex(ValueError, "conflicts"):
            consume(self.store, conflicting, conflicting.deliver(), "w2")
        self.assertFalse(conflicting.acknowledged)
        self.assertEqual(self.store.snapshot(), ("succeeded", 3, 1, 1, "task.succeeded"))

    def test_cancel_then_finish_preserves_configuration(self):
        self.store.claim(EDIT, "w1")
        self.assertEqual(self.store.cancel(EDIT), "cancelled")
        self.assertEqual(self.store.complete(EDIT, "w1"), "cancelled")
        self.assertEqual(self.store.snapshot(), ("cancelled", 4, 0, 0, "task.cancelled"))

    def test_finish_then_cancel_preserves_committed_result(self):
        self.store.claim(EDIT, "w1")
        self.assertEqual(self.store.complete(EDIT, "w1"), "succeeded")
        self.assertEqual(self.store.cancel(EDIT), "succeeded")
        self.assertEqual(self.store.snapshot(), ("succeeded", 3, 1, 1, "task.succeeded"))

    def test_cancel_and_finish_race_across_independent_connections(self):
        self.store.claim(EDIT, "w1")
        gate = Barrier(2)

        def compete(action):
            gate.wait(timeout=5)
            return action()

        actions = (lambda: self.store.cancel(EDIT), lambda: self.store.complete(EDIT, "w1"))
        with ThreadPoolExecutor(max_workers=2) as workers:
            first, second = workers.map(compete, actions)
        expected = {
            "cancelled": ("cancelled", 4, 0, 0, "task.cancelled"),
            "succeeded": ("succeeded", 3, 1, 1, "task.succeeded"),
        }
        self.assertEqual(first, second)
        self.assertEqual(self.store.snapshot(), expected[first])

    def test_stale_workspace_fails_without_effect(self):
        store = Store(self.store.path.with_name("stale.sqlite"))
        store.prepare(EDIT, current_revision=1)
        self.assertEqual(consume(store, self.queue, self.queue.deliver(), "w1"), "failed")
        self.assertTrue(self.queue.acknowledged)
        self.assertEqual(store.snapshot(), ("failed", 4, 1, 0, "task.failed"))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
