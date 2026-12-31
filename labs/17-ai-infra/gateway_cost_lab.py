from dataclasses import dataclass, replace
from decimal import Decimal
import json
from math import ceil
import sys
import unittest


@dataclass(frozen=True)
class Usage:
    ordinary: int
    cache_read: int
    cache_write: int
    output: int

    def __post_init__(self):
        if any(type(value) is not int or value < 0
               for value in (self.ordinary, self.cache_read, self.cache_write, self.output)):
            raise ValueError("invalid token counters")


@dataclass(frozen=True)
class Price:
    version: str
    ordinary: Decimal
    cache_read: Decimal
    cache_write: Decimal
    output: Decimal

    def cost(self, usage):
        subtotal = (usage.ordinary * self.ordinary + usage.cache_read * self.cache_read
                    + usage.cache_write * self.cache_write + usage.output * self.output)
        return subtotal / Decimal(1_000_000)


@dataclass(frozen=True)
class Model:
    name: str
    provider: str
    billing_scope: str
    region: str
    supports_tools: bool
    input_includes_cache: bool
    price: Price


@dataclass(frozen=True)
class Call:
    tenant: str
    task_id: str
    run_id: str
    call_id: str
    region: str
    needs_tools: bool = True


@dataclass(frozen=True)
class Reply:
    request_id: str
    status: str
    raw_usage: dict | None = None
    action_committed: bool = False


@dataclass(frozen=True)
class Attempt:
    call: Call
    model: Model
    status: str = "started"
    provider_key: tuple[str, str, str] | None = None
    usage: Usage | None = None


class Ledger:
    def __init__(self):
        self.attempts = {}
        self.request_index = {}

    def begin(self, call, model):
        attempt_id = f"a{len(self.attempts) + 1}"
        self.attempts[attempt_id] = Attempt(call, model)
        return attempt_id

    def finish(self, attempt_id, reply):
        row = self.attempts[attempt_id]
        key = (row.model.provider, row.model.billing_scope, reply.request_id)
        owner = self.request_index.get(key)
        if owner is not None and owner != attempt_id:
            raise ValueError("upstream request already bound to another attempt")
        if row.provider_key is not None and (row.provider_key, row.status) != (key, reply.status):
            raise ValueError("attempt already finished with different metadata")
        self.attempts[attempt_id] = replace(row, status=reply.status, provider_key=key)
        self.request_index[key] = attempt_id
        return key

    def record_usage(self, provider_key, raw):
        attempt_id = self.request_index.get(provider_key)
        if attempt_id is None:
            raise ValueError("usage has no matched attempt")
        row = self.attempts[attempt_id]
        usage = Usage(raw["input"], raw["cache_read"], raw["cache_write"], raw["output"])
        if row.model.input_includes_cache:
            usage = replace(usage, ordinary=usage.ordinary - usage.cache_read - usage.cache_write)
        return self.record_final_usage(provider_key, usage)

    def record_final_usage(self, provider_key, usage):
        attempt_id = self.request_index[provider_key]
        row = self.attempts[attempt_id]
        if row.usage is not None:
            if row.usage == usage:
                return "duplicate"
            raise ValueError("conflicting final usage")
        self.attempts[attempt_id] = replace(row, usage=usage)
        return "recorded"

    def task_total(self, tenant, task_id):
        rows = [row for row in self.attempts.values()
                if (row.call.tenant, row.call.task_id) == (tenant, task_id)]
        known = [row for row in rows if row.usage is not None]
        ordinary = sum(row.usage.ordinary for row in known)
        cache_read = sum(row.usage.cache_read for row in known)
        cache_write = sum(row.usage.cache_write for row in known)
        return {
            "attempts": len(rows),
            "pending": len(rows) - len(known),
            "input": ordinary + cache_read + cache_write,
            "ordinary": ordinary,
            "cache_read": cache_read,
            "cache_write": cache_write,
            "output": sum(row.usage.output for row in known),
            "known_cost": sum((row.model.price.cost(row.usage) for row in known), Decimal(0)),
        }


def invoke(call, routes, send, ledger, *, max_attempts=2):
    if max_attempts < 1:
        raise ValueError("attempt budget exhausted")
    eligible = [model for model in routes if model.region == call.region
                and (model.supports_tools or not call.needs_tools)]
    if not eligible:
        raise ValueError("no eligible route")

    for model in eligible[:max_attempts]:
        attempt_id = ledger.begin(call, model)
        reply = send(model, call)
        key = ledger.finish(attempt_id, reply)
        if reply.raw_usage is not None:
            ledger.record_usage(key, reply.raw_usage)
        if reply.status != "retryable_timeout" or reply.action_committed:
            return reply
    return reply


ALPHA = Model("alpha-main", "alpha", "team-account", "local-region", True, True,
              Price("alpha-v1", Decimal("4"), Decimal("1"), Decimal("5"), Decimal("12")))
BETA = Model("beta-backup", "beta", "team-account", "local-region", True, False,
             Price("beta-v1", Decimal("2"), Decimal("0.5"), Decimal("2.5"), Decimal("8")))
DIAGNOSE = Call("team-a", "worker-fix", "run-1", "diagnose", "local-region")
REPORT = replace(DIAGNOSE, call_id="report", needs_tools=False)

ALPHA_KEY = ("alpha", "team-account", "req-1")
BETA_KEY = ("beta", "team-account", "req-1")
ALPHA_LATE = {"input": 2400, "cache_read": 800, "cache_write": 200, "output": 120}
BETA_DIAGNOSE = {"input": 2000, "cache_read": 500, "cache_write": 100, "output": 160}
BETA_REPORT = {"input": 1100, "cache_read": 700, "cache_write": 0, "output": 90}


def scripted_provider(model, call):
    if model == ALPHA:
        return Reply("req-1", "retryable_timeout")
    if call.call_id == "diagnose":
        return Reply("req-1", "ok", BETA_DIAGNOSE)
    return Reply("req-2", "ok", BETA_REPORT)


def worker_run(ledger):
    diagnosis = invoke(DIAGNOSE, (ALPHA, BETA), scripted_provider, ledger)
    if diagnosis.status == "ok":
        invoke(REPORT, (BETA,), scripted_provider, ledger)
    return diagnosis


def demo():
    ledger = Ledger()
    worker_run(ledger)
    print("Before late usage:", ledger.task_total("team-a", "worker-fix"))
    ledger.record_usage(ALPHA_KEY, ALPHA_LATE)
    print("Repeated backup usage:", ledger.record_usage(BETA_KEY, BETA_DIAGNOSE))
    for attempt_id, attempt in ledger.attempts.items():
        print(attempt_id, attempt.call.call_id, attempt.model.name, attempt.status,
              attempt.usage, attempt.model.price.cost(attempt.usage))
    print("After reconciliation:", ledger.task_total("team-a", "worker-fix"))


@dataclass(frozen=True)
class ToolProposal:
    provider_call_id: str
    name: str
    arguments: dict


OPENAI_RESPONSE = {
    "status": "completed",
    "output": [{"type": "function_call", "call_id": "call_worker", "name": "inspect_config",
                "arguments": '{"resource": "worker/retry.conf"}'}],
    "usage": {"input_tokens": 1001, "input_tokens_details": {"cached_tokens": 512},
              "output_tokens": 42},
}
ANTHROPIC_MESSAGE = {
    "stop_reason": "tool_use",
    "content": [{"type": "tool_use", "id": "toolu_worker", "name": "inspect_config",
                 "input": {"resource": "worker/retry.conf"}}],
    "usage": {"input_tokens": 489, "cache_read_input_tokens": 512, "output_tokens": 42},
}


def adapt_tool_response(provider, response):
    if provider == "openai" and response.get("status") == "completed":
        usage = response["usage"]
        proposals = tuple(
            ToolProposal(item["call_id"], item["name"], json.loads(item["arguments"]))
            for item in response["output"] if item["type"] == "function_call"
            and item.get("status", "completed") == "completed"
        )
        cached = usage.get("input_tokens_details", {}).get("cached_tokens", 0)
        counters = Usage(usage["input_tokens"] - cached, cached, 0, usage["output_tokens"])
    elif provider == "anthropic" and response.get("stop_reason") == "tool_use":
        usage = response["usage"]
        proposals = tuple(
            ToolProposal(item["id"], item["name"], item["input"])
            for item in response["content"] if item["type"] == "tool_use"
        )
        counters = Usage(usage["input_tokens"], usage.get("cache_read_input_tokens", 0),
                         usage.get("cache_creation_input_tokens", 0), usage["output_tokens"])
    else:
        raise ValueError("expected a complete tool response for a supported provider")

    if not proposals or any(not isinstance(proposal.arguments, dict) for proposal in proposals):
        raise ValueError("expected at least one tool proposal with object arguments")
    return proposals, counters


def tool_result_payload(provider, proposal, result_text):
    if provider == "openai":
        return {"type": "function_call_output", "call_id": proposal.provider_call_id,
                "output": result_text}
    if provider == "anthropic":
        return {"role": "user", "content": [{"type": "tool_result",
                "tool_use_id": proposal.provider_call_id, "content": result_text}]}
    raise ValueError("unsupported provider")


def worker_capacity():
    bytes_per_token = 2 * 32 * 8 * 128 * 2
    block_tokens = 16
    block_bytes = block_tokens * bytes_per_token
    blocks_per_request = ceil((1001 + 256) / block_tokens)
    shared_blocks = 512 // block_tokens
    pool_blocks = (8 * 1024**3) // block_bytes
    admitted_blocks = pool_blocks * 80 // 100
    arrival_rate, slo_rate = 18, 6
    replicas = ceil(arrival_rate / (slo_rate * 0.75))
    queued_after_warmup = 48 + (arrival_rate - 2 * slo_rate) * 20
    return {
        "block_bytes": block_bytes,
        "blocks_per_request": blocks_per_request,
        "unused_token_slots": blocks_per_request * block_tokens - (1001 + 256),
        "blocks_for_shared_pair": 2 * blocks_per_request - shared_blocks,
        "pool_blocks": pool_blocks,
        "admitted_blocks": admitted_blocks,
        "max_concurrent": admitted_blocks // blocks_per_request,
        "replicas": replicas,
        "queued_after_warmup": queued_after_warmup,
        "drain_seconds": queued_after_warmup / (replicas * slo_rate - arrival_rate),
    }


def protocol_capacity_demo():
    for provider, response in (("openai", OPENAI_RESPONSE), ("anthropic", ANTHROPIC_MESSAGE)):
        (proposal,), counters = adapt_tool_response(provider, response)
        print(provider, proposal, counters)
        # Illustrate the payload after the Harness has returned a tool result.
        print("tool result:", tool_result_payload(provider, proposal, "max_attempts=4"))
    print("Worker capacity:", worker_capacity())


# End-of-period samples at 5-second intervals: reserved KV blocks, queue age in ms.
WORKER_PRESSURE = (
    (2800, 800), (3100, 900), (3010, 1100), (3100, 1200),
    (3000, 2100), (2900, 1100), (2400, 700), (2500, 900),
    (2400, 900), (2300, 800), (2200, 800), (3240, 900),
)


def replay_worker_admission(samples):
    limits = worker_capacity()
    pool = limits["pool_blocks"]
    cap = limits["admitted_blocks"]
    request_blocks = limits["blocks_per_request"]
    high_samples = low_samples = 0
    tight = False

    for tick, (reserved, oldest_ms) in enumerate(samples, 1):
        high = reserved * 100 >= pool * 75 or oldest_ms >= 2000
        low = reserved * 100 <= pool * 60 and oldest_ms <= 1000
        high_samples = high_samples + 1 if high else 0
        low_samples = low_samples + 1 if low else 0
        previous = tight
        if high_samples >= 2:
            tight = True
        elif low_samples >= 3:
            tight = False

        interactive = reserved + request_blocks <= cap
        reserved_after_interactive = reserved + request_blocks * int(interactive)
        batch = not tight and reserved_after_interactive + request_blocks <= cap
        yield {
            "second": tick * 5, "kv": reserved, "queue_ms": oldest_ms,
            "high_samples": high_samples, "low_samples": low_samples,
            "mode": "tight" if tight else "normal", "changed": previous != tight,
            "interactive": "admit" if interactive else "defer",
            "batch": "admit" if batch else "defer",
        }


def gpu_kv_gib_per_card(weights_gib, cards_per_group):
    # Shard the weights evenly and reserve 4 GiB of scratch per 24 GiB card.
    return 24 - 4 - weights_gib / cards_per_group


def worker_gpu_placements(*, available_nvlink_pairs=1):
    worker = worker_capacity()
    gib = 1024**3
    # Each row specifies disjoint groups; the PCIe pair is assumed available.
    candidates = (
        ("single", 1, 0, (6,)),
        ("four replicas", 1, 0, (6, 6, 6, 6)),
        ("one TP2 / NVLink", 2, 1, (14,)),
        ("two TP2 / NVLink + PCIe", 2, 1, (14, 8)),
        ("two TP2 / NVLink + NVLink", 2, 2, (14, 14)),
    )
    for name, cards_per_group, required_pairs, measured_rates in candidates:
        kv_gib_per_card = gpu_kv_gib_per_card(12, cards_per_group)
        bytes_per_block_per_card = worker["block_bytes"] // cards_per_group
        pool = int(kv_gib_per_card * gib) // bytes_per_block_per_card
        slots_per_group = (pool * 80 // 100) // worker["blocks_per_request"]
        slots = slots_per_group * len(measured_rates)
        planned_rate = sum(measured_rates) * 0.75
        meets_load = slots >= 40 and planned_rate >= 18
        topology_available = available_nvlink_pairs >= required_pairs
        yield {
            "placement": name, "cards": cards_per_group * len(measured_rates),
            "kv_gib_per_card": kv_gib_per_card, "slots": slots,
            "planned_rps": planned_rate, "meets_load": meets_load,
            "topology_available": topology_available,
            "placeable": meets_load and topology_available,
        }


class GatewayCostTests(unittest.TestCase):
    def test_gpu_placement_compares_memory_and_topology_at_equal_load(self):
        placements = {row["placement"]: row for row in worker_gpu_placements()}
        self.assertEqual(
            [(row["kv_gib_per_card"], row["slots"], row["planned_rps"], row["meets_load"])
             for row in placements.values()],
            [(8, 41, 4.5, False), (8, 164, 18, True), (14, 145, 10.5, False),
             (14, 290, 16.5, False), (14, 290, 21, True)],
        )
        self.assertEqual([name for name, row in placements.items() if row["placeable"]],
                         ["four replicas"])
        alternate = [row["placement"] for row in worker_gpu_placements(available_nvlink_pairs=2)
                     if row["placeable"]]
        self.assertEqual(alternate, ["four replicas", "two TP2 / NVLink + NVLink"])

    def test_multiple_replicas_cannot_fit_weights_that_exceed_one_card(self):
        self.assertLess(gpu_kv_gib_per_card(28, cards_per_group=1), 0)
        self.assertEqual(gpu_kv_gib_per_card(28, cards_per_group=2), 6)

    def test_pressure_replay_tightens_and_recovers_only_after_full_windows(self):
        events = {event["second"]: event for event in replay_worker_admission(WORKER_PRESSURE)}
        self.assertEqual(
            [(second, event["mode"]) for second, event in events.items() if event["changed"]],
            [(25, "tight"), (55, "normal")],
        )
        for second in (15, 40):
            self.assertEqual((events[second]["high_samples"], events[second]["low_samples"]), (0, 0))
        for second in (25, 40, 50):
            self.assertEqual((events[second]["interactive"], events[second]["batch"]),
                             ("admit", "defer"))
        self.assertEqual(events[55]["batch"], "admit")
        self.assertEqual((events[60]["mode"], events[60]["interactive"], events[60]["batch"]),
                         ("normal", "defer", "defer"))

    def test_recovery_requires_both_signals_and_admission_counts_both_requests(self):
        samples = [(2800, 2000)] * 2 + [(2400, 1100)] * 3
        self.assertEqual(list(replay_worker_admission(samples))[-1]["mode"], "tight")
        event, = replay_worker_admission([(3170, 0)])
        self.assertEqual((event["interactive"], event["batch"]), ("admit", "defer"))

    def test_protocols_agree_on_action_and_counters_but_keep_their_call_ids(self):
        (openai,), openai_usage = adapt_tool_response("openai", OPENAI_RESPONSE)
        (anthropic,), anthropic_usage = adapt_tool_response("anthropic", ANTHROPIC_MESSAGE)
        self.assertEqual(openai_usage, anthropic_usage)
        self.assertEqual(openai_usage, Usage(489, 512, 0, 42))
        self.assertEqual((openai.name, openai.arguments), (anthropic.name, anthropic.arguments))
        self.assertEqual(tool_result_payload("openai", openai, "4")["call_id"], "call_worker")
        self.assertEqual(tool_result_payload("anthropic", anthropic, "4")["content"][0]["tool_use_id"],
                         "toolu_worker")

    def test_incomplete_or_invalid_proposals_cannot_be_dispatched(self):
        with self.assertRaises(ValueError):
            adapt_tool_response("openai", {"status": "incomplete"})
        with self.assertRaises(ValueError):
            adapt_tool_response("anthropic", {**ANTHROPIC_MESSAGE, "stop_reason": "max_tokens"})
        invalid = {**OPENAI_RESPONSE["output"][0], "arguments": "[]"}
        with self.assertRaises(ValueError):
            adapt_tool_response("openai", {**OPENAI_RESPONSE, "output": [invalid]})

    def test_block_rounding_and_capacity_reserve_headroom(self):
        expected = {
            "block_bytes": 2 * 1024**2, "blocks_per_request": 79, "unused_token_slots": 7,
            "blocks_for_shared_pair": 126, "pool_blocks": 4096,
            "admitted_blocks": 3276, "max_concurrent": 41,
            "replicas": 4, "queued_after_warmup": 168, "drain_seconds": 28,
        }
        self.assertEqual(worker_capacity(), expected)

    def test_fallback_and_report_aggregate_under_one_task(self):
        ledger = Ledger()
        self.assertEqual(worker_run(ledger).status, "ok")
        self.assertEqual([a.call.call_id for a in ledger.attempts.values()],
                         ["diagnose", "diagnose", "report"])
        ledger.record_usage(ALPHA_KEY, ALPHA_LATE)
        self.assertEqual(ledger.task_total("team-a", "worker-fix"), {
            "attempts": 3, "pending": 0, "input": 6800, "ordinary": 4500,
            "cache_read": 2000, "cache_write": 300, "output": 370,
            "known_cost": Decimal("0.01789"),
        })

    def test_late_and_duplicate_usage_do_not_turn_pending_into_zero_or_double_charge(self):
        ledger = Ledger()
        worker_run(ledger)
        before = ledger.task_total("team-a", "worker-fix")
        self.assertEqual((before["pending"], before["known_cost"]), (1, Decimal("0.00905")))
        self.assertEqual(ledger.record_usage(ALPHA_KEY, ALPHA_LATE), "recorded")
        settled = ledger.task_total("team-a", "worker-fix")
        self.assertEqual(ledger.record_usage(ALPHA_KEY, ALPHA_LATE), "duplicate")
        self.assertEqual(ledger.record_usage(BETA_KEY, BETA_DIAGNOSE), "duplicate")
        self.assertEqual(ledger.task_total("team-a", "worker-fix"), settled)

    def test_conflicting_unmatched_and_invalid_usage_do_not_change_totals(self):
        ledger = Ledger()
        worker_run(ledger)
        before = ledger.task_total("team-a", "worker-fix")
        with self.assertRaisesRegex(ValueError, "conflicting final usage"):
            ledger.record_usage(BETA_KEY, dict(BETA_DIAGNOSE, output=999))
        with self.assertRaisesRegex(ValueError, "no matched attempt"):
            ledger.record_usage(("beta", "other-account", "req-1"), BETA_DIAGNOSE)
        with self.assertRaisesRegex(ValueError, "invalid token counters"):
            ledger.record_usage(ALPHA_KEY, dict(ALPHA_LATE, input=5))
        with self.assertRaisesRegex(ValueError, "invalid token counters"):
            ledger.record_usage(ALPHA_KEY, dict(ALPHA_LATE, input=True, cache_read=0, cache_write=0))
        self.assertEqual(ledger.task_total("team-a", "worker-fix"), before)

    def test_upstream_identity_cannot_bind_twice_within_provider_scope(self):
        ledger = Ledger()
        worker_run(ledger)
        self.assertIn(ALPHA_KEY, ledger.request_index)
        self.assertIn(BETA_KEY, ledger.request_index)
        duplicate = ledger.begin(replace(DIAGNOSE, run_id="run-2"), BETA)
        with self.assertRaisesRegex(ValueError, "already bound"):
            ledger.finish(duplicate, Reply("req-1", "ok", BETA_DIAGNOSE))

    def test_only_eligible_routes_within_the_attempt_budget_are_used(self):
        ledger = Ledger()
        outside = replace(BETA, region="other-region")
        text_only = replace(BETA, supports_tools=False)
        result = invoke(DIAGNOSE, (outside, text_only, ALPHA, BETA),
                        scripted_provider, ledger, max_attempts=1)
        self.assertEqual(result.status, "retryable_timeout")
        self.assertEqual([a.model.name for a in ledger.attempts.values()], [ALPHA.name])

    def test_policy_denial_or_committed_action_does_not_fallback(self):
        for reply in (Reply("req-1", "policy_denied"),
                      Reply("req-1", "retryable_timeout", action_committed=True)):
            with self.subTest(reply=reply):
                ledger = Ledger()
                invoke(DIAGNOSE, (ALPHA, BETA), lambda _model, _call: reply, ledger)
                self.assertEqual(len(ledger.attempts), 1)

    def test_late_usage_uses_the_original_price_snapshot(self):
        ledger = Ledger()
        original = ledger.begin(DIAGNOSE, ALPHA)
        ledger.finish(original, Reply("req-1", "retryable_timeout"))
        revised = replace(ALPHA, price=replace(ALPHA.price, version="alpha-v2", ordinary=Decimal("8")))
        second = ledger.begin(replace(DIAGNOSE, run_id="run-2"), revised)
        new_key = ledger.finish(second, Reply("req-2", "ok"))
        ledger.record_usage(ALPHA_KEY, ALPHA_LATE)
        ledger.record_usage(new_key, ALPHA_LATE)
        self.assertEqual(ledger.attempts[original].model.price.cost(ledger.attempts[original].usage),
                         Decimal("0.00884"))
        self.assertEqual(ledger.task_total("team-a", "worker-fix")["known_cost"], Decimal("0.02328"))
        self.assertEqual(ledger.task_total("team-b", "worker-fix")["attempts"], 0)


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    elif sys.argv[1:] == ["--protocol-capacity"]:
        protocol_capacity_demo()
    elif sys.argv[1:] == ["--dynamic-limit"]:
        for event in replay_worker_admission(WORKER_PRESSURE):
            print(event)
    elif sys.argv[1:] == ["--gpu-placement"]:
        for placement in worker_gpu_placements():
            print(placement)
    else:
        unittest.main(verbosity=2)
