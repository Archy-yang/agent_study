from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import sys
import unittest

from gateway_cost_lab import ALPHA_KEY, BETA_KEY, Ledger, Usage, worker_run


REPORT_KEY = ("beta", "team-account", "req-2")
JUNE, JULY = "2026-06", "2026-07"
SERVED = datetime(2026, 6, 30, 23, 59, tzinfo=timezone.utc)
LATE = datetime(2026, 7, 1, 8, tzinfo=timezone.utc)
ALPHA_FIRST = Usage(1000, 500, 0, 80)
ALPHA_SECOND = Usage(400, 300, 200, 40)
ALPHA_TOTAL = Usage(1400, 800, 200, 120)


@dataclass(frozen=True)
class StatementLine:
    request: tuple[str, str, str]
    amount: Decimal
    credit_id: str | None = None
    currency: str = "USD"

    @property
    def key(self):
        provider, account, request_id = self.request
        source = ("credit", self.credit_id) if self.credit_id else ("usage", request_id)
        return (provider, account, self.currency, *source)


@dataclass(frozen=True)
class Posting:
    line: StatementLine
    service_month: str
    posting_month: str


class TenantBilling:
    def __init__(self, ledger, tenant, service_times, billing_zone=timezone.utc):
        self.ledger = ledger
        self.tenant = tenant
        self.service_times = service_times
        self.billing_zone = billing_zone
        self.delta_events = {}
        self.postings = {}
        self.closed = {}
        for request in service_times:
            self.attempt(request)

    def month(self, timestamp):
        if timestamp.utcoffset() is None:
            raise ValueError("billing timestamps must include a time zone")
        return timestamp.astimezone(self.billing_zone).strftime("%Y-%m")

    def attempt(self, request):
        row = self.ledger.attempts[self.ledger.request_index[request]]
        if row.call.tenant != self.tenant:
            raise ValueError("attempt belongs to another tenant")
        return row

    def net(self, month):
        return sum((p.line.amount for p in self.postings.values() if p.posting_month == month),
                   Decimal("0"))

    def close(self, month):
        pending = tuple(
            request for request, served in self.service_times.items()
            if self.month(served) == month
            and StatementLine(request, Decimal("0")).key not in self.postings
        )
        return self.closed.setdefault(month, (self.net(month), pending))

    def _post(self, line, service_month, posting_month):
        previous = self.postings.get(line.key)
        if previous is not None:
            if (previous.line, previous.service_month) != (line, service_month):
                raise ValueError("conflicting posting")
            return "duplicate"
        if posting_month in self.closed:
            raise ValueError("posting month is closed")
        self.postings[line.key] = Posting(line, service_month, posting_month)
        return "posted"

    def post_usage(self, request, received_at):
        row = self.attempt(request)
        if row.usage is None:
            return "pending"
        return self._charge(request, row.usage, received_at)

    def _charge(self, request, usage, received_at):
        row = self.attempt(request)
        service_month = self.month(self.service_times[request])
        posting_month = self.month(received_at) if service_month in self.closed else service_month
        return self._post(StatementLine(request, row.model.price.cost(usage)),
                          service_month, posting_month)

    def add_delta(self, request, sequence, usage):
        row = self.attempt(request)
        if sequence < 1:
            raise ValueError("sequence starts at 1")
        events = self.delta_events.setdefault(request, {})
        if sequence in events:
            if events[sequence] != usage:
                raise ValueError("conflicting usage event")
            return "duplicate"
        if row.usage is not None:
            raise ValueError("unexpected delta after final usage")
        events[sequence] = usage
        return "recorded"

    def settle_deltas(self, request, last_sequence, confirmed_usage, received_at):
        row = self.attempt(request)
        events = self.delta_events.get(request, {})
        expected = set(range(1, last_sequence + 1))
        if last_sequence < 1 or events.keys() - expected:
            raise ValueError("invalid final sequence")
        if expected - events.keys():
            return "pending"
        total = Usage(*(sum(getattr(event, field) for event in events.values())
                        for field in ("ordinary", "cache_read", "cache_write", "output")))
        if total != confirmed_usage or (row.usage is not None and row.usage != total):
            raise ValueError("conflicting final usage")
        status = self._charge(request, total, received_at)
        self.ledger.record_final_usage(request, total)
        return status

    def post_credit(self, request, credit_id, amount, approved_at):
        self.attempt(request)
        if not credit_id or amount <= 0:
            raise ValueError("credit requires an ID and a positive refund amount")
        original = self.postings[StatementLine(request, Decimal("0")).key]
        line = StatementLine(request, -amount, credit_id)
        refunded = -sum(p.line.amount for key, p in self.postings.items()
                        if key != line.key and p.line.request == request and p.line.credit_id)
        if amount + refunded > original.line.amount:
            raise ValueError("credit exceeds original charge")
        return self._post(line, original.service_month, self.month(approved_at))

    def reconcile(self, service_month, supplier_lines):
        expected = {key: post.line for key, post in self.postings.items()
                    if post.service_month == service_month}
        actual = {}
        for line in supplier_lines:
            if line.key in actual and actual[line.key] != line:
                raise ValueError("conflicting supplier line")
            actual[line.key] = line
        differences = {}
        for rows, sign in ((actual, 1), (expected, -1)):
            for key, line in rows.items():
                scope = key[:3]
                differences[scope] = differences.get(scope, Decimal("0")) + sign * line.amount
        return {
            "matched": sum(expected[key] == actual[key] for key in expected.keys() & actual.keys()),
            "unallocated": sorted(actual.keys() - expected.keys()),
            "missing_on_statement": sorted(expected.keys() - actual.keys()),
            "mismatched": sorted(key for key in expected.keys() & actual.keys()
                                 if expected[key] != actual[key]),
            "supplier_minus_ledger_by_scope": {scope: gap for scope, gap in differences.items() if gap},
        }


SUPPLIER_LINES = (
    StatementLine(ALPHA_KEY, Decimal("0.00884")),
    StatementLine(BETA_KEY, Decimal("0.00578")),
    StatementLine(REPORT_KEY, Decimal("0.00327")),
    StatementLine(BETA_KEY, Decimal("-0.00100"), "credit-7"),
)


def worker_billing():
    ledger = Ledger()
    worker_run(ledger)
    billing = TenantBilling(ledger, "team-a", {key: SERVED for key in (ALPHA_KEY, BETA_KEY, REPORT_KEY)})
    for request in (ALPHA_KEY, BETA_KEY, REPORT_KEY):
        billing.post_usage(request, SERVED)
    billing.close(JUNE)
    return billing


def replay_late_records(billing):
    added = billing.add_delta(ALPHA_KEY, 2, ALPHA_SECOND)
    repeated = billing.add_delta(ALPHA_KEY, 2, ALPHA_SECOND)
    gap = billing.settle_deltas(ALPHA_KEY, 2, ALPHA_TOTAL, LATE)
    billing.add_delta(ALPHA_KEY, 1, ALPHA_FIRST)
    settled = billing.settle_deltas(ALPHA_KEY, 2, ALPHA_TOTAL, LATE)
    final_retry = billing.settle_deltas(ALPHA_KEY, 2, ALPHA_TOTAL, LATE)
    credit = billing.post_credit(BETA_KEY, "credit-7", Decimal("0.00100"), LATE)
    credit_retry = billing.post_credit(BETA_KEY, "credit-7", Decimal("0.00100"), LATE)
    return added, repeated, gap, settled, final_retry, credit, credit_retry


class PlatformBillingTests(unittest.TestCase):
    def test_late_usage_and_credit_update_july_without_rewriting_june(self):
        billing = worker_billing()
        june_invoice = billing.closed[JUNE]
        self.assertEqual(june_invoice, (Decimal("0.00905"), (ALPHA_KEY,)))
        self.assertEqual(replay_late_records(billing),
                         ("recorded", "duplicate", "pending", "posted", "duplicate",
                          "posted", "duplicate"))
        self.assertEqual(billing.close(JUNE), june_invoice)
        self.assertEqual((billing.net(JUNE), billing.net(JULY)),
                         (Decimal("0.00905"), Decimal("0.00784")))
        self.assertEqual(billing.ledger.task_total("team-a", "worker-fix")["known_cost"],
                         Decimal("0.01789"))
        self.assertEqual({post.service_month for post in billing.postings.values()}, {JUNE})

    def test_missing_segment_or_conflicting_final_cannot_charge(self):
        billing = worker_billing()
        billing.add_delta(ALPHA_KEY, 2, ALPHA_SECOND)
        self.assertEqual(billing.settle_deltas(ALPHA_KEY, 2, ALPHA_TOTAL, LATE), "pending")
        self.assertEqual(billing.net(JULY), 0)
        billing.add_delta(ALPHA_KEY, 1, ALPHA_FIRST)
        with self.assertRaisesRegex(ValueError, "conflicting usage event"):
            billing.add_delta(ALPHA_KEY, 1, ALPHA_SECOND)
        with self.assertRaisesRegex(ValueError, "conflicting final usage"):
            billing.settle_deltas(ALPHA_KEY, 2, ALPHA_SECOND, LATE)
        self.assertEqual(billing.net(JULY), 0)
        self.assertEqual(billing.ledger.task_total("team-a", "worker-fix")["pending"], 1)

    def test_statement_replay_is_read_only_and_reports_each_kind_of_difference(self):
        billing = worker_billing()
        replay_late_records(billing)
        clean = {"matched": 4, "unallocated": [], "missing_on_statement": [], "mismatched": [],
                 "supplier_minus_ledger_by_scope": {}}
        self.assertEqual(billing.reconcile(JUNE, SUPPLIER_LINES + (SUPPLIER_LINES[0],)), clean)
        unknown = StatementLine(("alpha", "team-account", "req-unmatched"), Decimal("0.00050"))
        wrong_amount = StatementLine(BETA_KEY, Decimal("0.00600"))
        self.assertEqual(billing.reconcile(JUNE, (SUPPLIER_LINES[0], wrong_amount,
                                                  SUPPLIER_LINES[3], unknown)),
                         {"matched": 2, "unallocated": [unknown.key],
                          "missing_on_statement": [SUPPLIER_LINES[2].key],
                          "mismatched": [wrong_amount.key],
                          "supplier_minus_ledger_by_scope": {
                              ("alpha", "team-account", "USD"): Decimal("0.00050"),
                              ("beta", "team-account", "USD"): Decimal("-0.00305"),
                          }})
        self.assertEqual(billing.net(JUNE) + billing.net(JULY), Decimal("0.01689"))

    def test_conflicting_or_excess_credit_cannot_change_net_charge(self):
        billing = worker_billing()
        replay_late_records(billing)
        with self.assertRaisesRegex(ValueError, "conflicting posting"):
            billing.post_credit(BETA_KEY, "credit-7", Decimal("0.00110"), LATE)
        with self.assertRaisesRegex(ValueError, "credit exceeds"):
            billing.post_credit(BETA_KEY, "credit-8", Decimal("0.00578"), LATE)
        self.assertEqual(billing.net(JULY), Decimal("0.00784"))


def demo():
    billing = worker_billing()
    print("June invoice (net, pending):", billing.closed[JUNE])
    print("Late usage and credit:", replay_late_records(billing))
    print("July adjustments:", billing.net(JULY))
    print("Reconciled net against June service:", billing.net(JUNE) + billing.net(JULY))
    print("Supplier reconciliation:", billing.reconcile(JUNE, SUPPLIER_LINES))
    unmatched = StatementLine(("alpha", "team-account", "req-unmatched"), Decimal("0.00050"))
    print("With an unallocated supplier line:", billing.reconcile(JUNE, SUPPLIER_LINES + (unmatched,)))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
