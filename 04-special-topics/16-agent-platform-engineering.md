# 16 Agent Platform Engineering

[知识体系总纲](../agent-engineering-knowledge-system.md#16-agent-platform-engineering) · [09 Agent Runtime 与任务生命周期](../03-reliable-agents/09-agent-runtime-and-lifecycle.md) · [17 AI Infra 与成本治理](17-ai-infra-and-cost-governance.md)

第 14 章中，一个 Agent 在自己的 Git worktree 内修复 Go worker，最终以集成版本的测试作为交付证据。现在把这个能力托管给多个团队。团队 A 的两个请求同时到达，却只剩一个任务槽位；拿到槽位的执行器随后失联，接手者已经跑起来，旧执行器却又发回「修复成功」。

平台要回答两个问题：**槽位当时留给了哪个任务？现在谁有权提交它的结果？** 前者靠原子预留，后者靠执行租约及其代次。本文沿着一次 worker 修复讲清整条链路，最后用本地并发与故障注入验证这两个边界。

## 1. 控制面决定怎样运行，执行面落实运行

| 层 | 主要职责 | worker 修复场景 |
| --- | --- | --- |
| 控制面 | 管理身份与策略、Agent 版本、准入、任务队列、调度、租约和结果结算 | 核对团队 A 的权限，给任务留一个槽位，绑定构建版本，分配当前执行代次 |
| 执行面 | 根据已发出的运行契约准备环境，运行 Harness、工具与模型，记录结果与证据 | 在带租约的 worktree 中改 worker、运行 Go 测试、上传候选 diff 和受检版本 |
| Agent Runtime / Harness | 在一次执行中处理计划、权限检查、动作、恢复及验收 | Planner 选择修复路径，测试证明候选版本是否满足重试要求 |

控制面决定谁能接任务、能使用哪个环境和预算。执行器按分配执行，租户和权限从可信接口取得。结果应等控制面确认它属于当前运行，再成为任务终态。一个执行器在自己的目录里测绿，既不等于已经发布，也不等于提交会被平台接受。 [08 Harness Engineering](../02-core-mechanisms/08-harness-engineering.md) · [14 Coding Agent 的集成验收](14-coding-agent-engineering.md)

### 把上线版本和任务执行分开

Agent Registry 可以记录 Agent 版本、构建镜像、所有者、工具接口、支持的环境及默认策略。一次任务提交需要固定 Agent 版本、仓库、基础 commit、工作区权限和一份策略版本。Registry 灰度发布时，新任务可以选用新版本；在途任务需要继续使用旧快照，或按明确迁移规则重新校验。对长会话而言，Session 可以跨多次执行存在，但每次领取仍有自己的租约、环境与可核验证据。

服务接口接收 API 请求或受信事件，返回 `task_id` 与受理状态。查询和订阅返回任务进度，产物取用也受租户权限限制。受理说明任务已经登记并获得此处定义的预约资源，随后还要等待执行池有合适的执行环境。 [13 的 Server 与客户端边界](../03-reliable-agents/13-agent-protocols-and-sdk.md)

## 2. 从接单到调度，先留位置再运行

一次提交可以经过这五步：

| 步骤 | 控制面处理 | 要留下的事实 |
| --- | --- | --- |
| 1. 准入 | 从认证上下文取租户，核对任务范围与 Agent 版本，按「租户 + 客户端提交键」查重 | 是否属于已受理的同一请求 |
| 2. 预留 | 检查租户和全局上限，将预留、任务记录和提交键一起写入 | 任务已占一个可结算的逻辑槽位 |
| 3. 排队与匹配 | 按优先级与公平策略选任务，过滤不满足资源、地域、工具链、数据规则的执行池 | 选中执行池，未开始的任务可解释为何排队 |
| 4. 领取 | 原子地将任务交给一个执行器，发放租约和本代工作区 | 执行器身份、代次、租约期限和所需能力 |
| 5. 对账与结算 | 接收符合当前代次的结果，按用量去重记账，再释放预留 | 最终结果、结算记录和释放事实 |

调度过滤先处理硬约束。例如 worker 任务指定 Go 工具链、至少一段磁盘空间并只允许访问开发仓库。符合条件的执行池再按等待时间、公平性或本地缓存排序。资源规格决定执行池选择；排队优先级不应扩大任务权限。Kubernetes 的过滤与打分是资源调度的参考，Agent 平台还要处理模型、工具、权限和任务结果。 [Kubernetes Scheduler](https://kubernetes.io/docs/concepts/scheduling-eviction/kube-scheduler/)

### 为什么配额检查和写任务要一起提交

团队 A 只有 1 个槽位。请求一和请求二并发读取「已预留 0」，接着各写各的任务，就会出现两个都受理的结果。必须在同一个事务或等价的原子更新里完成 **查幂等键 → 比较上限 → 增加预留 → 建立任务及提交键**。后到请求看到的应该是已占用的事实。键已存在时要先识别同一请求，这样即使槽位已经满了，同一个请求重发仍能查到原任务。用同一个键换仓库或基础版本，应返回冲突。

本章练习将排队中和运行中的任务都算作**逻辑槽位**。实际系统可分层管理队列长度、运行并发、单仓库写并发、模型服务并发和消费额度。调用模型前的额度预约也可以是金额或 token，结束时按实际用量对账；完成重试只能释放一次预留。费用计入应区分任务终态结算与已经发生的提供商消耗。旧执行尝试的晚到结果可以被拒绝，其真实模型费用仍需按外部用量记录单独对账。 [17 AI Infra 与成本治理](17-ai-infra-and-cost-governance.md)

## 3. 把租户与工作区边界落到执行面

| 隔离面 | 分配时确定什么 | worker 案例 |
| --- | --- | --- |
| 身份和任务存储 | 可信租户、执行器主体、资源许可 | 即使知道团队 B 的 task ID，团队 A 的执行器也不能领取或读它的任务 |
| 代码和工件 | 仓库、基础 commit、工作区 ID 和持久产物目的地 | `tenant-a/task-1/g1` 与 `tenant-a/task-1/g2` 使用不同的写入空间，已验收产物才进入可交付位置 |
| 网络与凭据 | 可访问服务、短期凭据与出网限制 | 允许拿授权仓库和测试服务；回收执行环境时撤销临时凭据 |
| 缓存、日志与检索 | 是否可共享、缓存键、数据访问和留存规则 | 公共依赖缓存可只读共享，私有索引、日志和 Memory 需要租户及版本边界 |
| 资源 | 队列、CPU、内存、磁盘、GPU 和模型预算 | 阻止一个团队耗尽共享容量；为可能未停止的旧运行保留实际资源占用的观测 |

一个 Git worktree 解决同一个仓库里工作目录与暂存区的分离。多租户平台还要落实进程、文件、网络、身份和存储层的隔离。教学代码只按租户选择任务并给不同代次分配不同的工作区标识，不创建实际容器或目录。参见 [14 的 worktree 隔离](14-coding-agent-engineering.md#worktree-隔离什么) 与 [10 的沙箱](../03-reliable-agents/10-agent-safety-permissions-and-reliability.md#4-沙箱限制工具进程实际能做什么)。

### 集中服务也要传递运行范围

控制面可以集中管理 Skills、MCP Server、插件与 Memory 服务的版本和访问策略。一次运行只拿本任务授权的能力和记忆。分发时绑定版本与来源，允许的动作仍由执行器校验。替换模型或走备用模型时，网关应重新检查租户的数据流向规则、可用预算和模型能力，并记录实际路由及用量。部署了共享服务，并不会把原先隔离的私有数据变成全局上下文。 [06 的多层记忆](../02-core-mechanisms/06-memory-engineering.md#多层记忆如何落地) · [07 Skills 与知识工程](../02-core-mechanisms/07-skills-and-knowledge-engineering.md)

## 4. 执行器失联时，回收的是执行资格

### 先区分三种身份

| 标识 | 生命周期 | 故障后怎样变化 |
| --- | --- | --- |
| `task_id` | 同一次修复任务 | 执行器交替时保持不变，关联原来的配额预留和业务目标 |
| `executor_id + generation` | 一次有时限的领取 | 续期保持原代次；重派给下一执行器时增加代次 |
| `operation_id` | 一次具体外部副作用 | 由 Runtime 用于回执查询和幂等；接手者先找旧操作，再决定恢复或重跑 |

示例中，第 1 代执行器领取后停止心跳。控制面用自己的时钟判定到期。到期时旧执行资格已经失效，即使回收扫描尚未执行，迟到的续期和结果也应被拒绝。具体顺序可以是：

1. 回收扫描将到期的 `running` 任务移到 `reconciling`。任务的原槽位仍在预留状态。
2. 检查旧执行的副作用。例如第 1 代可能已经写过配置但未返回回执，按操作 ID 查询执行端，并处理终止或隔离旧运行。详情见 [09 的崩溃恢复](../03-reliable-agents/09-agent-runtime-and-lifecycle.md#从两个存储节点看同一次写入)。
3. 对账确认可继续后，提交带旧代次的恢复记录。它只有在任务仍处于该代次的对账状态时才能回队。
4. 第 2 代执行器原子领取同一个任务，获得新的工作区与租约。第 1 代后来返回时，控制面用当前任务、身份、代次和期限做条件校验。
5. 当前代次结算时一次性保存终态及结算回执并释放逻辑槽位。重放完全相同的结算返回既有结论，金额或结果变化则报冲突。

续期应检查当前持有者、代次与旧期限。普通心跳可以带进度，从运行状态更新截止时间；过期后由控制面决定恢复，旧节点不能靠迟到的续期重新取得位置。Kubernetes Lease 对象可用作心跳和领导者协调的参考，任务的业务状态与副作用仍需自己的协议。 [Kubernetes Leases](https://kubernetes.io/docs/concepts/architecture/leases/)

### 结果入口的拒绝和工作区写入的隔离各有作用

控制面挡住旧执行器上报，只能保护任务状态、结果与账本。租约到期时旧进程可能仍在运行，甚至还有访问共享存储的凭据。要保护共享状态，需要在**真正执行写入或发布的服务**校验当前代次或者拒绝旧版本、有界租约与资源身份，也可以给不同代次独立的写空间，让过期工作区无法发布产物。这种在副作用边界拒绝旧持有者的约束常称为 fencing。

故障回收不会凭空产生物理资源。旧 sandbox 未退出、GPU 尚未释放、远端写操作未确定时，要单独追踪这些占用，再选择等待、隔离或停止。练习只保留一个逻辑任务槽位并用代次隔离结果，旧执行面已经查证可安全继续是回队的前置条件。它不用于证明实际工作区或计费服务已隔离。

## 5. 平台如何长时间可用、可观测

执行池扩容时结合排队时间、实际吞吐、冷热启动与硬配额；达到模型服务容量时，仅增加执行进程可能反而增大积压。缩容先停止新领取并排空、迁移或按策略暂停在途任务。不要基于掉线这一项指标直接释放物理资源或重做外部写入。

进入多副本以后，准入、租约和结算需要可信的共享事务或条件更新，不能依靠某个进程内的锁。任务记录、预留账本和待调度意图应有可靠的提交边界，以便重启后重建调度；队列允许重投时，领取仍走状态与代次校验。控制面暂不可用时，应明确在途执行到何处可以继续、需要何时暂停，以及允许哪些本地保存。需要新授权、续期或对外发布的动作应等待恢复或遵守既定的安全失败策略。 [etcd 的并发接口参考](https://etcd.io/docs/v3.6/dev-guide/api_concurrency_reference_v3/)

排障时区分「提交被拒绝」「已占槽但还在排队」「已分配但执行环境启动失败」「执行结束但结果被拒绝」「业务验收通过」。可以跟踪配额被占比例、排队时长、领取延迟、续期错误、待对账数量、旧结果拒绝和结算差值。日志里保留任务、租户、工作区与租约代次以便查证，聚合指标则用可控的标签。 [11 Agent Evaluation 与 Observability](../03-reliable-agents/11-agent-evaluation-and-observability.md)

## 6. 本地演练并发预留和故障接管

先手推两个时刻。团队 A 只有 1 个槽位，两个不同请求同时提交。第一个获得槽位的任务在第 0 秒由执行器 A1 领取，租约在第 5 秒到期。第 5 秒回收后，任务仍占着原槽位。对账结束，第 2 代如何取得同一任务？如果 A1 和 A2 先后提交成功结果，哪条可以进入终态？

将代码保存为 `platform_admission_lab.py`，使用 Python 3.10 或更新版本：

- `python3 platform_admission_lab.py --demo` 演示两个线程争一个槽位，随后回收租约、跳到第 2 代、拒绝旧结果和单次结算。
- `python3 platform_admission_lab.py` 运行验收测试。

锁只覆盖单进程控制面状态。示例的时间由测试作为控制面时钟传入，`Executor` 代表已认证主体，工作区标识只用于展示租户、任务和代次的边界。`requeue_after_reconciliation` 由可信对账流程调用；代码不模拟真实副作用、外部计费或存储 fencing。

```python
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
```

检查演示里的三条记录：`reconciling` 时仍预留 1 个槽位；第 2 代领取后 `task_id` 相同、工作区标识改变，旧执行器返回 `stale lease`；当前执行器结算一次，重发得到 `already settled`，预留最终为 0。生产环境复用这组行为时，应再测控制面重启、执行器分区和实际工作区的旧代次写入，分别验证账本、租约与副作用的边界。
