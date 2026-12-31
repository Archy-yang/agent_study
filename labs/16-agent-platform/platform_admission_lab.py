from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from threading import Barrier, Lock
import sys
import unittest


@dataclass(frozen=True)
class Spec:
    repo: str
    base_commit: str
    agent_version: str
    policy_version: int


@dataclass(frozen=True)
class Executor:
    tenant: str
    id: str


@dataclass(frozen=True)
class Lease:
    task_id: str
    owner: Executor
    generation: int
    workspace: str


@dataclass(frozen=True)
class Task:
    tenant: str
    spec: Spec
    state: str = "queued"
    generation: int = 0
    lease: Lease | None = None
    expires_at: int | None = None
    receipt: tuple[str, int] | None = None


class ControlPlane:
    def __init__(self, limits, *, global_limit, ttl=5):
        self._limits = dict(limits)
        self._global_limit = global_limit
        self._ttl = ttl
        self._tasks = {}
        self._keys = {}
        self._reserved = dict.fromkeys(limits, 0)
        self._lock = Lock()

    def submit(self, tenant, key, spec):
        with self._lock:
            scoped_key = (tenant, key)
            if scoped_key in self._keys:
                task_id = self._keys[scoped_key]
                if self._tasks[task_id].spec != spec:
                    raise ValueError("idempotency key conflict")
                return task_id
            if tenant not in self._limits:
                return None
            if (
                self._reserved[tenant] >= self._limits[tenant]
                or sum(self._reserved.values()) >= self._global_limit
            ):
                return None
            task_id = f"task-{len(self._tasks) + 1}"
            self._reserved[tenant] += 1
            self._tasks[task_id] = Task(tenant, spec)
            self._keys[scoped_key] = task_id
            return task_id

    def _task_for(self, tenant, task_id):
        task = self._tasks.get(task_id)
        if task is None or task.tenant != tenant:
            raise PermissionError("task is not visible to this tenant")
        return task

    def inspect(self, tenant, task_id):
        with self._lock:
            return self._task_for(tenant, task_id)

    def reserved(self, tenant):
        with self._lock:
            return self._reserved[tenant]

    def claim(self, executor, *, now):
        with self._lock:
            for task_id, task in self._tasks.items():
                if task.tenant != executor.tenant or task.state != "queued":
                    continue
                generation = task.generation + 1
                lease = Lease(task_id, executor, generation, f"{task.tenant}/{task_id}/g{generation}")
                self._tasks[task_id] = replace(
                    task, state="running", generation=generation, lease=lease,
                    expires_at=now + self._ttl,
                )
                return lease
            return None

    def _matches_owner(self, task, executor, lease):
        return executor == lease.owner and task.lease == lease

    def renew(self, executor, lease, *, now):
        with self._lock:
            task = self._task_for(executor.tenant, lease.task_id)
            if (
                not self._matches_owner(task, executor, lease)
                or task.state != "running" or now >= task.expires_at
            ):
                return False
            self._tasks[lease.task_id] = replace(
                task, expires_at=max(task.expires_at, now + self._ttl),
            )
            return True

    def reap(self, *, now):
        expired = []
        with self._lock:
            for task_id, task in self._tasks.items():
                if task.state == "running" and now >= task.expires_at:
                    self._tasks[task_id] = replace(task, state="reconciling")
                    expired.append(task.lease)
        return tuple(expired)

    def requeue_after_reconciliation(self, expired_lease):
        with self._lock:
            task = self._task_for(expired_lease.owner.tenant, expired_lease.task_id)
            if task.state != "reconciling" or task.lease != expired_lease:
                return False
            self._tasks[expired_lease.task_id] = replace(
                task, state="queued", lease=None, expires_at=None,
            )
            return True

    def settle(self, executor, lease, *, result, charge, now):
        with self._lock:
            task = self._task_for(executor.tenant, lease.task_id)
            if not self._matches_owner(task, executor, lease):
                return "stale lease"
            if type(charge) is not int or charge < 0:
                raise ValueError("invalid charge")
            if task.state == "settled":
                return "already settled" if task.receipt == (result, charge) else "settlement conflict"
            if task.state != "running" or now >= task.expires_at:
                return "stale lease"
            self._tasks[lease.task_id] = replace(task, state="settled", receipt=(result, charge))
            self._reserved[task.tenant] -= 1
            return "settled"


SPEC = Spec("worker", "base-01", "worker-repair@4", 7)
A1 = Executor("team-a", "executor-a1")
A2 = Executor("team-a", "executor-a2")
B1 = Executor("team-b", "executor-b1")


def race(action, candidates):
    gate = Barrier(len(candidates))

    def start(candidate):
        gate.wait(timeout=5)
        return action(candidate)

    with ThreadPoolExecutor(max_workers=len(candidates)) as pool:
        return list(pool.map(start, candidates))


def demo():
    plane = ControlPlane({"team-a": 1}, global_limit=1)
    submissions = race(lambda key: plane.submit("team-a", key, SPEC), ["first", "second"])
    print("Concurrent submissions admitted:", sum(task_id is not None for task_id in submissions))
    task_id = next(task_id for task_id in submissions if task_id is not None)
    old = plane.claim(A1, now=0)
    print("First lease:", old)
    expired, = plane.reap(now=5)
    print("After expiry:", plane.inspect("team-a", task_id).state,
          "reserved:", plane.reserved("team-a"))
    plane.requeue_after_reconciliation(expired)
    current = plane.claim(A2, now=6)
    print("New lease:", current)
    print("Late result:", plane.settle(A1, old, result="verified", charge=9, now=7))
    print("Current result:", plane.settle(A2, current, result="verified", charge=3, now=7))
    print("Duplicate result:", plane.settle(A2, current, result="verified", charge=3, now=8))
    print("Recorded:", plane.inspect("team-a", task_id).receipt,
          "reserved:", plane.reserved("team-a"))


class PlatformTests(unittest.TestCase):
    def test_concurrent_submissions_reserve_only_one_tenant_slot(self):
        plane = ControlPlane({"team-a": 1, "team-b": 1}, global_limit=2)
        tasks = race(lambda key: plane.submit("team-a", key, SPEC), ["a", "b"])
        self.assertEqual(sum(task_id is not None for task_id in tasks), 1)
        self.assertEqual(plane.reserved("team-a"), 1)
        self.assertIsNotNone(plane.submit("team-b", "a", SPEC))

    def test_concurrent_replay_reserves_once_and_changed_spec_conflicts(self):
        plane = ControlPlane({"team-a": 1}, global_limit=1)
        first, replay = race(lambda key: plane.submit("team-a", key, SPEC), ["same", "same"])
        self.assertIsNotNone(first)
        self.assertEqual(first, replay)
        self.assertEqual(plane.reserved("team-a"), 1)
        with self.assertRaisesRegex(ValueError, "idempotency key conflict"):
            plane.submit("team-a", "same", replace(SPEC, base_commit="base-02"))
        self.assertEqual(plane.inspect("team-a", first).spec, SPEC)

    def test_global_limit_applies_across_tenants(self):
        plane = ControlPlane({"team-a": 1, "team-b": 1}, global_limit=1)
        tasks = race(lambda tenant: plane.submit(tenant, "same", SPEC), ["team-a", "team-b"])
        self.assertEqual(sum(task_id is not None for task_id in tasks), 1)
        self.assertEqual(plane.reserved("team-a") + plane.reserved("team-b"), 1)

    def test_tenant_and_executor_identity_boundaries(self):
        plane = ControlPlane({"team-a": 1, "team-b": 1}, global_limit=2)
        task_id = plane.submit("team-a", "a", SPEC)
        self.assertIsNone(plane.claim(B1, now=0))
        with self.assertRaises(PermissionError):
            plane.inspect("team-b", task_id)
        lease = plane.claim(A1, now=0)
        with self.assertRaises(PermissionError):
            plane.settle(B1, lease, result="verified", charge=1, now=1)
        self.assertFalse(plane.renew(A2, lease, now=1))
        self.assertEqual(plane.settle(A2, lease, result="verified", charge=1, now=1),
                         "stale lease")

    def test_two_executors_cannot_claim_the_same_queued_task(self):
        plane = ControlPlane({"team-a": 1}, global_limit=1)
        plane.submit("team-a", "repair", SPEC)
        leases = race(lambda executor: plane.claim(executor, now=0), [A1, A2])
        self.assertEqual(sum(lease is not None for lease in leases), 1)

    def test_renewal_extends_current_lease_but_cannot_revive_expired_one(self):
        plane = ControlPlane({"team-a": 1}, global_limit=1)
        task_id = plane.submit("team-a", "repair", SPEC)
        lease = plane.claim(A1, now=0)
        self.assertTrue(plane.renew(A1, lease, now=3))
        self.assertTrue(plane.renew(A1, lease, now=2))
        self.assertEqual(plane.inspect("team-a", task_id).expires_at, 8)
        self.assertEqual(plane.reap(now=5), ())
        self.assertFalse(plane.renew(A1, lease, now=8))
        self.assertEqual(plane.settle(A1, lease, result="verified", charge=9, now=8),
                         "stale lease")
        self.assertEqual(plane.reap(now=8), (lease,))

    def test_reclaim_keeps_reservation_and_rejects_old_executor(self):
        plane = ControlPlane({"team-a": 1}, global_limit=1)
        task_id = plane.submit("team-a", "repair", SPEC)
        old = plane.claim(A1, now=0)
        self.assertEqual(plane.reap(now=5), (old,))
        self.assertEqual(plane.inspect("team-a", task_id).state, "reconciling")
        self.assertIsNone(plane.submit("team-a", "new", SPEC))
        self.assertIsNone(plane.claim(A2, now=5))

        self.assertTrue(plane.requeue_after_reconciliation(old))
        active = plane.claim(A2, now=6)
        self.assertEqual((active.task_id, active.generation), (task_id, 2))
        self.assertNotEqual(active.workspace, old.workspace)
        self.assertEqual(plane.reserved("team-a"), 1)
        self.assertEqual(plane.settle(A1, old, result="verified", charge=9, now=7),
                         "stale lease")
        self.assertIsNone(plane.inspect("team-a", task_id).receipt)
        self.assertEqual(plane.settle(A2, active, result="verified", charge=3, now=7), "settled")
        self.assertEqual(plane.settle(A2, active, result="verified", charge=3, now=20),
                         "already settled")
        self.assertEqual(plane.settle(A2, active, result="verified", charge=9, now=20),
                         "settlement conflict")
        self.assertEqual(plane.inspect("team-a", task_id).receipt, ("verified", 3))
        self.assertEqual(plane.reserved("team-a"), 0)
        self.assertIsNotNone(plane.submit("team-a", "new", SPEC))
        self.assertEqual(plane.settle(A2, active, result="verified", charge=3, now=21),
                         "already settled")
        self.assertEqual(plane.reserved("team-a"), 1)

    def test_late_reconciliation_cannot_requeue_a_later_generation(self):
        plane = ControlPlane({"team-a": 1}, global_limit=1)
        plane.submit("team-a", "repair", SPEC)
        old = plane.claim(A1, now=0)
        plane.reap(now=5)
        self.assertTrue(plane.requeue_after_reconciliation(old))
        active = plane.claim(A2, now=6)
        self.assertEqual(plane.reap(now=11), (active,))
        self.assertFalse(plane.requeue_after_reconciliation(old))
        self.assertTrue(plane.requeue_after_reconciliation(active))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
