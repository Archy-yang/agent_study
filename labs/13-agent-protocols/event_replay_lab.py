from dataclasses import dataclass, replace
import sys
import unittest


TASK = "fix-worker"
CALL = "c4"
APPROVAL = "approve-c4"
OPERATION = "edit-worker-1"


class ProtocolError(ValueError):
    pass


class SnapshotRequired(ProtocolError):
    pass


@dataclass(frozen=True)
class ApprovalRequest:
    id: str
    resource: str
    expected_revision: int
    max_attempts: int
    expires_at: int


@dataclass(frozen=True)
class Event:
    task_id: str
    epoch: int
    seq: int
    kind: str
    call_id: str | None = None
    approval: ApprovalRequest | None = None
    operation_id: str | None = None
    revision: int | None = None
    passed: bool | None = None
    decision: str | None = None
    schema_version: int = 1


@dataclass(frozen=True)
class Projection:
    status: str = "queued"
    tool_status: str = "none"
    pending_approval: ApprovalRequest | None = None
    revision: int = 0
    verified_revision: int | None = None


def project(view, event):
    if event.kind == "task.started":
        return replace(view, status="running")
    if event.kind == "tool.requested":
        return replace(view, tool_status="requested")
    if event.kind == "approval.requested":
        if event.approval is None:
            raise ProtocolError("missing approval request")
        return replace(view, status="waiting_approval", pending_approval=event.approval)
    if event.kind == "approval.resolved":
        return replace(view, status="running", pending_approval=None)
    if event.kind == "tool.started":
        return replace(view, tool_status="running")
    if event.kind == "tool.finished":
        return replace(view, tool_status="finished", revision=event.revision)
    if event.kind == "verification.finished":
        return replace(view, verified_revision=event.revision if event.passed else None)
    if event.kind == "tool.denied":
        return replace(view, tool_status="denied", revision=event.revision)
    if event.kind == "task.blocked":
        return replace(view, status="blocked")
    if event.kind == "task.completed":
        return replace(view, status="succeeded")
    raise ProtocolError(f"unknown state event: {event.kind}")


@dataclass(frozen=True)
class Batch:
    task_id: str
    epoch: int
    watermark: int
    events: tuple[Event, ...]


@dataclass(frozen=True)
class Snapshot:
    task_id: str
    epoch: int
    watermark: int
    view: Projection


class Client:
    def __init__(self, task_id=TASK, epoch=1):
        self.task_id = task_id
        self.epoch = epoch
        self.cursor = 0
        self.view = Projection()

    def apply(self, batch):
        if (batch.task_id, batch.epoch) != (self.task_id, self.epoch):
            raise ProtocolError("wrong batch stream")
        if batch.watermark < self.cursor:
            raise ProtocolError("stale watermark")

        by_seq = {}
        for event in batch.events:
            if (event.task_id, event.epoch) != (self.task_id, self.epoch):
                raise ProtocolError("wrong event stream")
            if event.seq <= self.cursor:
                continue
            if event.seq > batch.watermark or event.schema_version != 1:
                raise ProtocolError("event outside batch or unsupported schema")
            if event.seq in by_seq and by_seq[event.seq] != event:
                raise ProtocolError(f"conflict at {event.seq}")
            by_seq[event.seq] = event

        view = self.view
        cursor = self.cursor
        for seq in sorted(by_seq):
            if seq != cursor + 1:
                raise ProtocolError(f"gap: expected {cursor + 1}")
            view = project(view, by_seq[seq])
            cursor = seq
        if cursor != batch.watermark:
            raise ProtocolError("incomplete replay")
        self.view, self.cursor = view, cursor

    def catch_up(self, server):
        try:
            batch = server.replay(self.cursor)
        except SnapshotRequired:
            self.install(server.snapshot())
            batch = server.replay(self.cursor)
        self.apply(batch)

    def install(self, snapshot):
        if (snapshot.task_id, snapshot.epoch) != (self.task_id, self.epoch):
            raise ProtocolError("wrong snapshot stream")
        if snapshot.watermark < self.cursor:
            raise ProtocolError("stale snapshot")
        self.view, self.cursor = snapshot.view, snapshot.watermark


@dataclass(frozen=True)
class ApprovalCommand:
    command_id: str
    approval_id: str = APPROVAL
    decision: str = "allow"
    expected_revision: int = 0


@dataclass(frozen=True)
class ApprovalReceipt:
    approval_id: str
    decision: str
    seq: int


class WorkerCore:
    def __init__(self):
        self.revision = 0
        self.max_attempts = 4
        self.writes = 0
        self.receipts = {}

    def write(self, operation_id, expected_revision, value):
        intent = (expected_revision, value)
        if operation_id in self.receipts:
            original_intent, result_revision = self.receipts[operation_id]
            if original_intent != intent:
                raise ProtocolError("conflicting operation")
            return result_revision
        if self.revision != expected_revision:
            raise ProtocolError("stale workspace")
        self.max_attempts = value
        self.revision += 1
        self.writes += 1
        self.receipts[operation_id] = (intent, self.revision)
        return self.revision

    def verify(self):
        attempts = self.max_attempts
        observed = tuple(
            (n, True) if n is not None and n <= attempts else (attempts, False)
            for n in (None, 2, 3)
        )
        return observed == ((3, False), (2, True), (3, True))


class Server:
    def __init__(self):
        self.core = WorkerCore()
        self.log = []
        self.seq = 0
        self.view = Projection()
        self.commands = {}
        self.approval = None
        self.request = ApprovalRequest(APPROVAL, "worker-dev/max_attempts", 0, 3, expires_at=100)
        self.write_allowed = True
        self.emit("task.started")
        self.emit("tool.requested", call_id=CALL)
        self.emit("approval.requested", call_id=CALL, approval=self.request)

    def emit(self, kind, **fields):
        event = Event(TASK, 1, self.seq + 1, kind, **fields)
        self.view = project(self.view, event)
        self.log.append(event)
        self.seq = event.seq

    def answer(self, actor, command, *, now):
        if actor != "reviewer":
            raise PermissionError("approval actor is not authorized")
        if (
            not command.command_id or command.approval_id != self.request.id
            or command.decision not in {"allow", "deny"}
        ):
            raise ProtocolError("invalid approval command")

        key = (actor, command.command_id)
        if key in self.commands:
            previous, receipt = self.commands[key]
            if previous != command:
                raise ProtocolError("command ID reused with different input")
            return receipt

        if self.approval is not None:
            if (
                command.decision != self.approval.decision
                or command.expected_revision != self.request.expected_revision
            ):
                raise ProtocolError("approval already resolved differently")
            self.commands[key] = (command, self.approval)
            return self.approval

        if (
            command.expected_revision != self.request.expected_revision
            or self.core.revision != self.request.expected_revision
            or now >= self.request.expires_at
        ):
            raise ProtocolError("approval expired or target changed")

        self.emit("approval.resolved", approval=self.request, decision=command.decision)
        self.approval = ApprovalReceipt(self.request.id, command.decision, self.seq)
        self.commands[key] = (command, self.approval)
        return self.approval

    def advance(self, *, now):
        if self.view.status != "running" or self.approval is None:
            return
        if (
            self.approval.decision != "allow" or not self.write_allowed
            or self.core.revision != self.request.expected_revision or now >= self.request.expires_at
        ):
            self.emit("tool.denied", call_id=CALL, revision=self.core.revision)
            self.emit("task.blocked")
            return

        self.emit("tool.started", call_id=CALL, operation_id=OPERATION)
        revision = self.core.write(OPERATION, self.request.expected_revision, self.request.max_attempts)
        self.emit("tool.finished", call_id=CALL, operation_id=OPERATION, revision=revision)
        passed = self.core.verify()
        self.emit("verification.finished", revision=revision, passed=passed)
        self.emit("task.completed" if passed else "task.blocked")

    def replay(self, cursor):
        floor = self.log[0].seq - 1 if self.log else self.seq
        if cursor < floor:
            raise SnapshotRequired("cursor older than retained events")
        return Batch(TASK, 1, self.seq, tuple(e for e in self.log if e.seq > cursor))

    def snapshot(self):
        return Snapshot(TASK, 1, self.seq, self.view)

    def compact(self):
        self.log.clear()


def demo():
    server, client = Server(), Client()
    client.catch_up(server)
    print(f"Before disconnect: cursor={client.cursor}, approval={client.view.pending_approval.id}")
    approval = ApprovalCommand("decision-1")
    server.answer("reviewer", approval, now=90)  # The reply is lost.
    server.advance(now=91)
    recovered = server.replay(client.cursor)
    print("Replayed:", [(e.seq, e.kind) for e in recovered.events])
    client.apply(recovered)
    receipt = server.answer("reviewer", approval, now=92)
    server.advance(now=92)
    print(f"Same decision receipt: seq={receipt.seq}")
    print(f"After reconnect: cursor={client.cursor}, status={client.view.status}, "
          f"verified revision={client.view.verified_revision}, writes={server.core.writes}")


class ReplayTests(unittest.TestCase):
    def waiting_client(self):
        server, client = Server(), Client()
        client.catch_up(server)
        return server, client

    def completed_batch(self, server, client):
        server.answer("reviewer", ApprovalCommand("decision-1"), now=90)
        server.advance(now=91)
        return server.replay(client.cursor)

    def test_lost_reply_and_duplicate_decisions_do_not_repeat_write(self):
        server, client = self.waiting_client()
        command = ApprovalCommand("decision-1")
        original = server.answer("reviewer", command, now=90)
        self.assertEqual(server.core.writes, 0)
        server.advance(now=91)
        client.catch_up(server)
        self.assertEqual(server.answer("reviewer", command, now=92), original)
        self.assertEqual(server.answer("reviewer", replace(command, command_id="second-click"), now=92),
                         original)
        with self.assertRaisesRegex(ProtocolError, "different input"):
            server.answer("reviewer", replace(command, decision="deny"), now=92)
        with self.assertRaisesRegex(ProtocolError, "resolved differently"):
            server.answer("reviewer", replace(command, command_id="different", decision="deny"), now=92)
        server.advance(now=93)
        self.assertEqual((client.cursor, client.view.status, server.core.writes), (8, "succeeded", 1))

    def test_worker_operation_can_be_retried_with_same_identity(self):
        server, client = self.waiting_client()
        self.completed_batch(server, client)
        self.assertEqual(server.core.write(OPERATION, expected_revision=0, value=3), 1)
        self.assertEqual(server.core.writes, 1)

    def test_current_permission_is_checked_after_approval(self):
        server, client = self.waiting_client()
        server.answer("reviewer", ApprovalCommand("decision-1"), now=90)
        server.write_allowed = False
        server.advance(now=91)
        client.catch_up(server)
        self.assertEqual((client.view.status, client.view.tool_status, server.core.writes),
                         ("blocked", "denied", 0))

    def test_wrong_actor_or_expired_approval_does_not_advance_task(self):
        server, client = self.waiting_client()
        command = ApprovalCommand("decision-1")
        with self.assertRaises(PermissionError):
            server.answer("viewer", command, now=90)
        with self.assertRaisesRegex(ProtocolError, "expired"):
            server.answer("reviewer", command, now=100)
        self.assertEqual((server.seq, client.view.pending_approval.id, server.core.writes),
                         (3, APPROVAL, 0))

    def test_approval_can_expire_before_execution(self):
        server, client = self.waiting_client()
        server.answer("reviewer", ApprovalCommand("decision-1"), now=90)
        server.advance(now=100)
        client.catch_up(server)
        self.assertEqual((client.view.status, server.core.writes), ("blocked", 0))

    def test_reordered_duplicate_events_apply_once(self):
        server, client = self.waiting_client()
        batch = self.completed_batch(server, client)
        repeated = tuple(reversed(batch.events)) + (batch.events[-1],)
        client.apply(replace(batch, events=repeated))
        client.apply(batch)
        self.assertEqual(client.view, server.snapshot().view)
        self.assertEqual(client.cursor, 8)

    def test_gap_missing_tail_and_conflict_leave_projection_unchanged(self):
        server, client = self.waiting_client()
        batch = self.completed_batch(server, client)
        original = client.view
        conflict = replace(batch.events[0], decision="deny")
        for payload, message in (
            (batch.events[1:], "gap"),
            (batch.events[:-1], "incomplete"),
            (batch.events + (conflict,), "conflict"),
            (batch.events[:-1] + (replace(batch.events[-1], epoch=2),), "wrong event stream"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ProtocolError, message):
                    client.apply(replace(batch, events=payload))
                self.assertEqual((client.cursor, client.view), (3, original))
        client.apply(batch)
        self.assertEqual(client.cursor, 8)

    def test_tool_finished_is_not_terminal_task_state(self):
        server, client = self.waiting_client()
        batch = self.completed_batch(server, client)
        client.apply(replace(batch, watermark=6, events=batch.events[:3]))
        self.assertEqual((client.view.tool_status, client.view.status), ("finished", "running"))
        self.assertEqual(batch.events[2].operation_id, OPERATION)
        client.catch_up(server)
        self.assertEqual((client.view.status, client.view.verified_revision), ("succeeded", 1))

    def test_snapshot_restores_the_waiting_approval_card(self):
        server, client = Server(), Client()
        server.compact()
        client.catch_up(server)
        self.assertEqual((client.cursor, client.view.status), (3, "waiting_approval"))
        self.assertEqual(client.view.pending_approval,
                         ApprovalRequest(APPROVAL, "worker-dev/max_attempts", 0, 3, 100))

    def test_compaction_uses_snapshot_then_replays_new_events(self):
        server, client = self.waiting_client()
        server.answer("reviewer", ApprovalCommand("decision-1"), now=90)
        server.compact()
        with self.assertRaises(SnapshotRequired):
            server.replay(client.cursor)
        client.catch_up(server)
        self.assertEqual((client.cursor, client.view.pending_approval, server.core.writes),
                         (4, None, 0))
        server.advance(now=91)
        client.catch_up(server)
        self.assertEqual((client.cursor, client.view.status, server.core.writes), (8, "succeeded", 1))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
