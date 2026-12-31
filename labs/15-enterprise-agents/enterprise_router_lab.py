from contextlib import closing
from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest


@dataclass(frozen=True)
class Incident:
    tenant: str
    team: str
    environment: str
    service: str
    id: str


@dataclass(frozen=True)
class Event:
    incident: Incident
    source: str
    id: str
    kind: str
    severity: str
    mentioned: bool = False

    @property
    def key(self):
        return self.incident.tenant, self.source, self.id


@dataclass(frozen=True)
class Observation:
    incident: Incident
    revision: str
    max_attempts_seen: int


@dataclass(frozen=True)
class Receipt:
    incident: Incident
    destination: str
    id: str


@dataclass(frozen=True)
class Window:
    incident: Incident
    revision: str
    start: int
    end: int
    jobs_observed: int
    max_attempts: int
    oldest_wait_seconds: int


INCIDENT = Incident("team-a", "worker-oncall", "prod", "queue-worker", "worker-prod-07")
ALERT = Event(INCIDENT, "monitor", "alert-7", "worker.retry_excess", "critical")
OBSERVATION = Observation(INCIDENT, "worker-r7", 4)
PERMISSIONS = frozenset({"read_worker_metrics", "send_worker_handoff"})


def route(event):
    scope = event.incident
    if (scope.tenant, scope.team, scope.environment, scope.service) != (
        "team-a", "worker-oncall", "prod", "queue-worker"
    ):
        return "ignored"
    if event.source == "monitor" and event.kind == "worker.retry_excess":
        return "pending" if event.severity == "critical" else "observed"
    if event.source == "team-chat" and event.kind == "message":
        return "pending" if event.mentioned else "observed"
    return "ignored"


class Inbox:
    def __init__(self, db):
        self.db = db
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS inbox (
                tenant TEXT, source TEXT, event_id TEXT, payload TEXT,
                state TEXT, attempt INTEGER, receipt_id TEXT,
                PRIMARY KEY (tenant, source, event_id)
            )
        """)

    def receive(self, event):
        state = route(event)
        if state == "ignored":
            return state
        payload = json.dumps(asdict(event), sort_keys=True)
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO inbox VALUES (?, ?, ?, ?, ?, 0, NULL)",
                (*event.key, payload, state),
            )
            saved, current = self.db.execute(
                "SELECT payload, state FROM inbox WHERE tenant=? AND source=? AND event_id=?",
                event.key,
            ).fetchone()
            if saved != payload:
                raise ValueError("event identity reused with different input")
        return current

    def claim(self, event):
        with self.db:
            updated = self.db.execute(
                "UPDATE inbox SET state='running', attempt=attempt+1 "
                "WHERE tenant=? AND source=? AND event_id=? AND state IN ('pending', 'retryable')",
                event.key,
            )
            if not updated.rowcount:
                return None
            attempt, = self.db.execute(
                "SELECT attempt FROM inbox WHERE tenant=? AND source=? AND event_id=?", event.key,
            ).fetchone()
        return attempt

    def finish(self, event, attempt, state, receipt=None):
        with self.db:
            return bool(self.db.execute(
                "UPDATE inbox SET state=?, receipt_id=? WHERE tenant=? AND source=? AND event_id=? "
                "AND state='running' AND attempt=?",
                (state, receipt.id if receipt else None, *event.key, attempt),
            ).rowcount)

    def reconcile(self, event, receipt):
        if receipt.incident != event.incident or receipt.destination != event.incident.team:
            return False
        with self.db:
            return bool(self.db.execute(
                "UPDATE inbox SET state='handed_off', receipt_id=? "
                "WHERE tenant=? AND source=? AND event_id=? AND state='unknown'",
                (receipt.id, *event.key),
            ).rowcount)


class NotSent(Exception):
    """The test adapter confirms that no message was accepted."""


class OnCall:
    def __init__(self, behavior="normal"):
        self.behavior = behavior
        self.sent = {}

    def send(self, incident, observation):
        if incident in self.sent:
            return self.sent[incident][0]
        if self.behavior == "not_sent":
            raise NotSent
        receipt = Receipt(incident, incident.team, f"message-{len(self.sent) + 1}")
        self.sent[incident] = (receipt, observation)
        if self.behavior == "lost_reply":
            raise TimeoutError
        return receipt

    def lookup(self, incident):
        saved = self.sent.get(incident)
        return saved[0] if saved else None


def handle(inbox, event, permissions, read_worker, on_call):
    current = inbox.receive(event)
    if current not in {"pending", "retryable"}:
        return current
    attempt = inbox.claim(event)
    if attempt is None:
        return inbox.receive(event)

    def finish(state, receipt=None):
        if not inbox.finish(event, attempt, state, receipt):
            return "attempt_no_longer_current"
        return state

    if "read_worker_metrics" not in permissions:
        return finish("needs_human")
    evidence = read_worker(event.incident)
    if evidence.incident != event.incident:
        return finish("needs_human")
    if evidence.max_attempts_seen <= 3:
        return finish("observed")
    if "send_worker_handoff" not in permissions:
        return finish("needs_human")
    try:
        receipt = on_call.send(event.incident, evidence)
    except NotSent:
        return finish("retryable")
    except TimeoutError:
        return finish("unknown")
    return finish("handed_off", receipt)


def business_recovered(incident, *, revision, effective_from, windows):
    if len(windows) != 2:
        return False
    first, second = windows
    return (
        first.start >= effective_from
        and first.end == second.start
        and all(
            w.incident == incident and w.revision == revision
            and w.end - w.start == 5 and w.jobs_observed > 0
            and w.max_attempts <= 3 and w.oldest_wait_seconds <= 60
            for w in windows
        )
    )


def healthy_windows():
    return [
        Window(INCIDENT, "worker-r8", 20, 25, 10, 3, 45),
        Window(INCIDENT, "worker-r8", 25, 30, 12, 3, 30),
    ]


def demo():
    with closing(sqlite3.connect(":memory:")) as db:
        inbox = Inbox(db)
        on_call = OnCall()
        def process(event):
            return handle(inbox, event, PERMISSIONS, lambda _: OBSERVATION, on_call)

        chat = replace(ALERT, source="team-chat", id="chat-1", kind="message", severity="normal")
        print("Ordinary chat:", process(chat))
        print("Critical alert:", process(ALERT))
        print("Repeat delivery:", process(ALERT), "messages:", len(on_call.sent))
        print("Recovery at handoff:", business_recovered(
            INCIDENT, revision="worker-r8", effective_from=20, windows=[],
        ))
        print("Recovery with two verified windows:", business_recovered(
            INCIDENT, revision="worker-r8", effective_from=20, windows=healthy_windows(),
        ))


class RouterTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "inbox.sqlite"
        self.inbox = self.open_inbox()
        self.on_call = OnCall()
        self.reads = []

    def open_inbox(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        return Inbox(db)

    def process(self, event=ALERT, permissions=PERMISSIONS):
        def read_worker(incident):
            self.reads.append(incident)
            return OBSERVATION
        return handle(self.inbox, event, permissions, read_worker, self.on_call)

    def test_selective_routing_and_direct_mention(self):
        foreign = replace(ALERT, incident=replace(INCIDENT, tenant="team-b"))
        chat = replace(ALERT, source="team-chat", id="chat-1", kind="message", severity="normal")
        self.assertEqual(self.process(foreign), "ignored")
        self.assertEqual(self.process(chat), "observed")
        self.assertEqual(self.reads, [])
        mention = replace(chat, id="chat-2", mentioned=True)
        self.assertEqual(self.process(mention), "handed_off")
        self.assertEqual(self.reads, [INCIDENT])

    def test_read_and_send_permissions_are_independent(self):
        self.assertEqual(self.process(permissions=frozenset()), "needs_human")
        self.assertEqual(self.reads, [])
        followup = replace(ALERT, id="alert-8")
        self.assertEqual(self.process(followup, frozenset({"read_worker_metrics"})), "needs_human")
        self.assertEqual(self.reads, [INCIDENT])
        self.assertEqual(self.on_call.sent, {})

    def test_observation_for_another_environment_is_not_shared(self):
        foreign = replace(OBSERVATION, incident=replace(INCIDENT, environment="staging"))
        result = handle(self.inbox, ALERT, PERMISSIONS, lambda _: foreign, self.on_call)
        self.assertEqual(result, "needs_human")
        self.assertEqual(self.on_call.sent, {})

    def test_redelivery_and_related_alert_produce_one_handoff(self):
        self.assertEqual(self.process(), "handed_off")
        self.assertEqual(self.process(), "handed_off")
        self.assertEqual(self.reads, [INCIDENT])
        self.assertEqual(self.process(replace(ALERT, id="alert-8")), "handed_off")
        self.assertEqual(len(self.on_call.sent), 1)
        with self.assertRaisesRegex(ValueError, "different input"):
            self.inbox.receive(replace(ALERT, severity="normal"))

    def test_retryable_failure_can_be_claimed_after_reopen(self):
        self.on_call.behavior = "not_sent"
        self.assertEqual(self.process(), "retryable")
        self.assertEqual(self.on_call.sent, {})
        self.inbox = self.open_inbox()
        self.on_call.behavior = "normal"
        self.assertEqual(self.process(), "handed_off")
        attempt, receipt = self.inbox.db.execute(
            "SELECT attempt, receipt_id FROM inbox"
        ).fetchone()
        self.assertEqual((attempt, receipt), (2, "message-1"))

    def test_late_attempt_cannot_overwrite_a_new_claim(self):
        self.inbox.receive(ALERT)
        first = self.inbox.claim(ALERT)
        self.assertIsNone(self.inbox.claim(ALERT))
        self.assertTrue(self.inbox.finish(ALERT, first, "retryable"))
        second = self.inbox.claim(ALERT)
        self.assertEqual(second, 2)
        self.assertFalse(self.inbox.finish(ALERT, first, "observed"))

    def test_unknown_delivery_reconciles_without_sending_again(self):
        self.on_call.behavior = "lost_reply"
        self.assertEqual(self.process(), "unknown")
        self.inbox = self.open_inbox()
        self.assertEqual(self.process(), "unknown")
        self.assertEqual(self.reads, [INCIDENT])
        receipt = self.on_call.lookup(INCIDENT)
        self.assertFalse(self.inbox.reconcile(ALERT, replace(receipt, destination="other-team")))
        self.assertTrue(self.inbox.reconcile(ALERT, receipt))
        self.assertEqual(self.process(), "handed_off")
        self.assertEqual(len(self.on_call.sent), 1)

    def test_handoff_is_not_recovery(self):
        self.assertEqual(self.process(), "handed_off")
        def check(windows):
            return business_recovered(
                INCIDENT, revision="worker-r8", effective_from=20, windows=windows,
            )

        first, second = healthy_windows()
        self.assertFalse(check([]))
        self.assertFalse(check([first, replace(second, revision="worker-r7")]))
        self.assertFalse(check([first, replace(second, start=26, end=31)]))
        self.assertFalse(check([first, replace(second, jobs_observed=0)]))
        self.assertFalse(check([first, replace(second, oldest_wait_seconds=61)]))
        self.assertTrue(check([first, second]))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
