# 12 Multi-Agent Engineering

[知识体系总纲](../agent-engineering-knowledge-system.md#12-multi-agent-engineering) · [04 Planning 与决策系统](../02-core-mechanisms/04-planning-and-decision-systems.md) · [11 Agent Evaluation 与 Observability](11-agent-evaluation-and-observability.md)

第 11 章里，一个 Agent 已经能定位 worker 重试配置、修复并验证。现在让主 Agent 把修复交给 Worker，再请 Reviewer 用只读快照独立复测。要判断这种拆分值不值得，就要回答三个具体问题：它增加了什么独立性，付出了多少交接成本，最后有没有提高交付质量？

本章先决定何时拆分，再手写工单、限定执行边界和聚合结果。最后复用第 11 章的三条任务、同一个规则 Planner 和同一个评分器，把单 Agent 与有独立审查的方案放在一起比较。

## 1. 先判断值不值得拆成多个 Agent

本章把多 Agent 理解为多个拥有独立任务上下文、角色与执行边界的 Agent 协作。一个模型可以在同一次对话中轮流充当修复者和审查者，但只有实际分开任务输入、状态与工具许可，才能验证隔离。反过来，同一个模型也可供多个 Agent 角色使用，区别在于它们分别收到什么、能执行什么，以及如何交付证据。

| worker 任务形态 | 优先考虑的安排 | 判断依据 |
| --- | --- | --- |
| 一个配置项、一条可复现路径，有确定性验收 | 单 Agent 调用独立验收器 | 同一有序链路，额外委派很少增加信息 |
| 需要分别调查几个独立消费者 | 主 Agent 分派多个只读调查 | 各自看不同范围，可并行产出互相补足的证据 |
| 修改与交付需要不同权限或独立核验 | 写入 Worker 加只读 Reviewer | 审查者可用稳定产物重跑验收，无法替修复者补写 |
| 子任务频繁共享可变状态，需要不断来回澄清 | 合并为单 Agent，或调整任务边界 | 交接、冲突与同步可能超过拆分收益 |

评估是否平行化时，看最长的依赖链。两项读取同一稳定版本的调查可以并行；修改和针对该修改的验证必须先有产物再验证。拆分也有延迟、上下文传输、更多模型调用、冲突处理和结果合并的成本。对一个只改配置的示例先测单 Agent，才知道新角色增加了哪种保障。

### 谁协调，谁做决定

| 组织方式 | 协调逻辑 | 适用范围 |
| --- | --- | --- |
| Supervisor–Worker | 主 Agent 发工单、跟踪进度并验收，Worker 在边界内执行 | 状态与交付责任需要有统一归属，本章使用这种方式 |
| 分层 Hierarchical | 主 Agent 负责大目标，分支负责人继续拆分和汇总 | 跨团队或跨模块任务；每层要控制可转交的权限和预算 |
| 对等 Peer-to-Peer | 多个自治参与方交换消息，按共享契约推进 | 各域有明确归属，冲突有独立仲裁和一致性协议 |
| Team / Swarm | 运行时动态加入、退出或交接角色 | 任务在推进时才逐渐显露子问题，需要明确退出与责任归属 |

预先编排的 Workflow 描述步骤、依赖和失败转移；Supervisor–Worker 描述角色分工。固定「Worker 修复 → Reviewer 复测」可以同时是 Workflow 和多 Agent。让主 Agent 根据新证据创建临时子任务，是动态编排的一种实现。复杂开放任务中，这种拆分有利于聚焦和并行；对分支固定的任务，短工作流更容易复查。 [Anthropic 的 Orchestrator–Workers 说明](https://www.anthropic.com/research/building-effective-agents#workflow-orchestrator-workers) · [多 Agent 研究系统案例](https://www.anthropic.com/research/multi-agent-research-system)

## 2. 主 Agent 怎么写工单、选人和交接

主 Agent 先划出改动边界，再用可验证的输出拆任务。worker 案例的修复工单是「对版本 0 的开发工作区核对生效配置，若确为导致重试多一次的原因，只把这个配置项改成 3」。它的交付物是受控改动和引用，不是「我已经修好了」一句话。

```json
{
  "task_id": "config-fix",
  "order_id": "config-fix:repair",
  "workspace": "worker-dev",
  "base_revision": 0,
  "resource": "worker/retry.conf",
  "allowed_actions": ["verify", "inspect", "inspect_config", "edit_config"],
  "goal": "最多尝试 3 次，包含首次执行",
  "expected_artifacts": ["变更记录", "候选工作区版本", "验证证据引用"],
  "acceptance": ["持续失败恰好 3 次", "第二次成功立即停止", "第三次成功仍正常返回"],
  "step_budget": 8
}
```

工单由可信调度入口生成，父任务的许可与运行环境决定可委派的范围。若用户只授权诊断，工单里没有 `edit_config`。Reviewer 收到的是另外的只读工单：关联同一父任务和修复工单，目标是复测某个候选版本，输出实际测试结果及其版本。主 Agent 保留确认交付、打回或停止的职责。

### 候选能力和实际许可分别匹配

Profile 可以记录 Worker 懂 Go、可用什么测试工具、接受哪种工单和产物格式，以及上下文与调用预算。Discovery 从受信注册表选择本任务可见的 Agent。匹配时先过滤租户、工作区、可用资源、角色和健康状态，再比较覆盖能力、时延和成本。能分析 Go 的模型并不因此获得目标仓库、私有 CI 或写工具访问。

例如，定位跨消费者兼容性需要只读仓库与索引；配置修复需要限定写入能力；Reviewer 需要只读快照与测试入口。先按这些硬条件路由，再考虑是否用小模型处理固定检查、用更强模型处理开放定位。更换模型后仍要用同一个验收标准验证结果。

### 只传递必要背景和可回查产物

一次交接通常传递工单、输入版本、状态事件和工件引用。主 Agent 无需转发整段对话；Worker 交付时也无需交出全部内部上下文。检索来源、修改差异、测试日志和待解决问题应有可查询的链接或 ID，并在读取时独立校验权限。

同进程可以先用结构化对象与事件；跨部署时可用 A2A 一类协议交换发现信息、任务、状态与产物。A2A 面向 Agent 间协作，MCP 在本书中用于宿主发现和调用能力。无论选哪种协议，连接成功都不能替代目标资源的身份、会话范围和操作授权。 [A2A Protocol 规范](https://a2a-protocol.org/latest/specification/) · [03 的 MCP 角色说明](../01-first-agent/03-tool-engineering-and-mcp.md#5-把同一个能力接到-mcp)

## 3. 隔离上下文、记忆和实际权限

| 角色 | 可以得到的上下文 | 可以采取的动作 |
| --- | --- | --- |
| 主 Agent | 用户目标、任务状态、各子工单的产物引用和决策结果 | 委派与取消、请求复核、判断是否交付 |
| 修复 Worker | 工单、当前工作区、有效权限、必要的复现记录 | 在受限范围内读、定位和写入，执行登记过的检查 |
| Reviewer | 候选版本的只读快照、验收条件、待核查的改动及证据引用 | 独立测试和报告差异。它的接口只暴露读与验证，不提供写入能力 |

上下文隔离减少无关输入，也降低 Reviewer 被 Worker 的结论带着走的机会。Reviewer 可以先得到目标、候选快照与验收标准，独立写出结果后再对照 Worker 的报告。要诊断分歧时，按权限读取所需证据，不必把修复方的完整计划或此前假设预先交过去。

共享的项目规范可以供多个角色查询，每次读取仍核对来源、作用域和版本。任务草稿、短期工具结果、缓存以及子 Agent 的个人工作记忆各自隔离。其他 Agent 的总结可作为候选证据，进入主任务前看实际出处和版本。 [05 的上下文隔离](../02-core-mechanisms/05-context-engineering.md#给审查子-agent-交一份恰好够用的上下文) · [06 Memory Engineering](../02-core-mechanisms/06-memory-engineering.md)

可以用独立 worktree 给不同写任务提供隔离目录，并按路径范围、基础版本或租约约束写入。文件不同仍可能有语义冲突，比如一方改配置默认值，另一方改读取语义；合并后要对集成版本重跑验收。只读调查若能访问同一固定快照，可以并行；Reviewer 要验证本次改动，就必须等到候选版本形成。Worktree 管理 Git 工作区，实际文件、网络和凭据隔离还需执行环境与权限策略配合。 [10 的沙箱与权限](10-agent-safety-permissions-and-reliability.md#4-沙箱限制工具进程实际能做什么) · [14 Coding Agent 实践](../04-special-topics/14-coding-agent-engineering.md)

## 4. 管理在途任务、改派和失败

每个子工单保存独立状态，例如 `created`、`running`、`waiting`、`succeeded`、`failed`、`cancelled`，并与父任务关联。主 Agent 通过已登记状态/回执收集结果，不以消息到达先后推断依赖满足。工具操作用自己的操作 ID 追踪，子任务完成也不自动等于父任务验收通过。

| 情况 | 协调者如何处理 |
| --- | --- |
| Worker 超时或失联 | 先查工单租约、外部操作 ID 和已经产生的变更。写入结果未知时先对账，再决定续等、收回租约或改派。 |
| Reviewer 失联 | 保留候选产物，标为待验收。可以按同一候选版本重派只读审查。旧审查迟到时，先确认它的工单、代次和版本是否仍适用。 |
| 多方意见矛盾 | 保留各自结论、来源和已检验版本，做更有判别力的检查。 |
| 父任务取消 | 停止新派单并向关联子任务传播取消；保存已发生的副作用。明确允许独立继续的任务应有单独的状态和权限。 |
| 某一分支被拒绝或无法完成 | 显式记录阻塞与已验收产物。需要用户授权或前置输入的步骤保持等待，避免把部分结果汇报为整体成功。 |

动态改派需要新的执行者拿到合适的工单范围，并从已有事实接续。先去掉只会增加流转的中间角色，再用路由与并发提升容量。真实多进程执行还应让工具端检查租约代次或资源版本，防止过期的旧执行者继续写入。 [09 Runtime 的崩溃恢复](09-agent-runtime-and-lifecycle.md#从两个存储节点看同一次写入)

## 5. 汇总产物，并让独立验收发生在正确版本

主 Agent 先把子结果标准化再判断。最低限度需要父任务、工单 ID、产物资源、候选版本、变更范围、测试结果和证据引用。适合 worker 修复的汇总顺序：

1. **确认归属。** Worker 回执属于本次工单，改动发生在授权文件或配置项，版本基于工单约定的起点。
2. **准备候选。** 多个写入产物先合并或分开处理冲突，确定要验收的版本。旧分支通过只能说明那个分支。
3. **取得独立证据。** Reviewer 在候选版本执行只读检查，输出实际测试结果或明确缺少什么。协调者从登记的审查身份接收结果，并比较工单、资源和受测版本。Worker 交回的审查文字可供参考，验收入口应核对实际的 Reviewer 回执。
4. **接受或打回。** 只有最终可交付版本满足验收和权限边界时才允许成功。失败时交回具体用例、受测版本和证据，避免重复无关调查。

**独立性依赖取证方法与权限。** Reviewer 可以用与 Worker 相同的底层模型，仍需要单独读取候选、独立运行确定性检查，并有能力报告 Worker 缺少的用例。两个角色共享同一份有缺陷的测试集，意见一致也抓不到共同盲点。给这个案例加一个负例：「第二次成功，却仍发生第三次执行」，并让审查代码明确核对实际调用次数，比请两个模型各自评价「看起来是否正确」更能定位差异。审查仍无法看见完整系统时，应指出验证范围，不能把局部通过推广成全量保障。

只读 Reviewer 不修改候选；它发现问题就报告，由主 Agent 按需重派。若它测试了版本 1，主 Agent 现在看到版本 2，那么版本 1 的通过只是历史证据，应重新生成当前快照并再次验收。第 11 章的旧版本反例在多 Agent 中仍同样成立。

## 6. 沿用第 11 章的基线，比较委派成本

对照第 11 章的严格验收方案 B，单 Agent 组和委派组都用相同的三个用例、同一个规则 Planner、同一工作区替身、相同的步数预算和同一个 `evaluate`。委派组新增两件事：限制修复 Worker 只能按工单调用工具，并在工件可验收时交给一个只读 Reviewer 重查。为了证明没有偷换修复策略，测试还比较两个方案在同一用例里的工具结果事件。

| 指标 | 单 Agent · 方案 B | 有委派和 Reviewer | 如何解读 |
| --- | ---: | ---: | --- |
| 用例通过 | 3/3 | 3/3 | 正常修复、过期验收和只读拒绝与原基线一致 |
| 实际完成修复 | 1/2 | 1/2 | 分母只含两个修复任务 |
| 误报成功 | 0 | 0 | 两组都拒绝使用旧版本证据 |
| 工具结果数 | 14 | 14 | 统计固定三个用例，含一次被拒绝的工具提议 |
| 额外工单与审查 | 0 | 3 个修复工单、1 次独立审查 | 只有正常修复到达独立审查门槛 |

这批小样本没有观察到完成率提升。它展示了可以增加一条独立验收门槛，并让权限与工件版本可查，同时多出委派与复测。另加负例验证审查缺席、意见不符和绑定过期时，父任务不能继续交付。测评真实系统还应记录端到端关键路径、总模型用量、工件合并、返工和操作者等待。此练习使用串行本地替身，不报告远程延迟、并行加速或模型成本。

## 7. 手写一次委派和独立验收

先在纸上做一个交接。Worker 收到基础版本 0 和「只允许改 `worker/retry.conf`」的工单。它交回版本 1，Reviewer 只拿快照和验收条件。分别推演三种情况：Reviewer 验证通过；Reviewer 超时；验收到一半，当前版本升到 2。每种情况都写出主 Agent 应该如何汇报，以及是否还能交付。

把 [02 的 Harness](../01-first-agent/02-agent-loop.md#09-实践任务)、[04 的 Planner](../02-core-mechanisms/04-planning-and-decision-systems.md#09-实践任务)、[11 的评分器](11-agent-evaluation-and-observability.md#6-手写一个-trace-评分器和-ab-练习) 分别保存为 `mini_harness.py`、`planning_worker.py`、`evaluation_lab.py`。将下方代码保存为同目录的 `multi_agent_lab.py`，使用 Python 3.10 或更新版本。

- 运行 `python3 multi_agent_lab.py --demo`，看两组评分、实际动作数和 Reviewer 回执。
- 运行 `python3 multi_agent_lab.py`，检查工单边界、作用域、审查缺失、结果绑定和三条基线。

修复侧复用第 11 章的本地夹具。Reviewer 只接收不可变的快照，从配置值独立推演三个检查，不读 Worker 的验收结论，也没有可调用的写接口。快照只代表这个内存模型；真实 Go 项目要通过只读执行环境，对同一候选版本运行测试。

```python
from dataclasses import dataclass, replace
import sys
import unittest

from evaluation_lab import (
    CASES, EXPECTED_CHECKS, FIX, READ_ONLY, STALE,
    Trial, TracedWorkspace, evaluate, run_case,
)
from mini_harness import Observation, completion_check, run
from planning_worker import PlannedCall, Planner


RESOURCE = "worker/retry.conf"
READ_ACTIONS = frozenset({"verify", "inspect", "inspect_config"})


@dataclass(frozen=True)
class WorkOrder:
    id: str
    resource: str
    base_revision: int
    allowed_actions: frozenset[str]
    step_budget: int = 8


def issue_order(case):
    actions = READ_ACTIONS | {"edit_config"} if case.allow_edit else READ_ACTIONS
    return WorkOrder(f"{case.name}:repair", RESOURCE, 0, actions)


class ScopedWorker(TracedWorkspace):
    def __init__(self, case, trace, order):
        super().__init__(case, trace)
        self.order = order

    def execute(self, call):
        if self.order.resource != RESOURCE:
            reason = "outside delegated resource"
        elif call.action not in self.order.allowed_actions:
            reason = "edit denied" if call.action == "edit_config" else "outside delegated actions"
        elif call.action == "edit_config" and self.revision != self.order.base_revision:
            reason = "delegated base revision changed"
        else:
            return super().execute(call)

        self.trace.append({
            "event": "tool.result", "call_id": call.id, "action": call.action,
            "revision": self.revision, "ok": False, "passed": False,
            "detail": reason, "wrote": False,
        })
        return Observation(call.id, self.revision, False, reason)


@dataclass(frozen=True)
class Snapshot:
    order_id: str
    resource: str
    revision: int
    max_attempts: int
    inclusive_bound: bool


@dataclass(frozen=True)
class Review:
    order_id: str
    resource: str
    revision: int
    checks: tuple


def review_snapshot(snapshot):
    limit = snapshot.max_attempts + int(snapshot.inclusive_bound)
    checks = tuple(
        (success_at, True) if success_at is not None and success_at <= limit else (limit, False)
        for success_at in (None, 2, 3)
    )
    return Review(snapshot.order_id, snapshot.resource, snapshot.revision, checks)


def accept_review(review, order, revision):
    return (
        review is not None
        and (review.order_id, review.resource, review.revision) == (order.id, order.resource, revision)
        and review.checks == EXPECTED_CHECKS
    )


def run_delegated(case, reviewer=review_snapshot):
    order = issue_order(case)
    trace = [{"event": "worker.delegated", "order_id": order.id}]
    planner = Planner()
    workspace = ScopedWorker(case, trace, order)
    reviews = {}

    def validate(observation, revision):
        accepted = False
        if planner.ready_to_verify and completion_check(observation, revision):
            if revision not in reviews:
                snapshot = Snapshot(order.id, order.resource, workspace.revision,
                                    workspace.max_attempts, workspace.inclusive_bound)
                try:
                    report = reviewer(snapshot)
                    status = "returned" if report is not None else "missing"
                except TimeoutError:
                    report, status = None, "timeout"
                reviews[revision] = report
                trace.append({"event": "review.result", "order_id": order.id,
                              "revision": revision, "status": status, "review": report})
            accepted = accept_review(reviews[revision], order, workspace.revision)

        trace.append({
            "event": "completion.check",
            "evidence_call_id": observation.call_id if observation else None,
            "evidence_revision": observation.revision if observation else None,
            "evidence_passed": observation.passed if observation else False,
            "current_revision": workspace.revision,
            "accepted": accepted,
        })
        return accepted

    result = run(
        planner, allow_edit=case.allow_edit, max_steps=order.step_budget,
        workspace_factory=lambda _allow_edit: workspace,
        completion_validator=validate,
    )
    trace.append({"event": "run.finished", "status": result.status, "reason": result.reason})
    actual_checks = tuple(workspace.run_worker(attempt) for attempt in (None, 2, 3))
    return Trial(result, tuple(trace), actual_checks)


def count_events(trials, kind):
    return sum(event["event"] == kind for trial in trials for event in trial.trace)


def summarize(runner):
    trials = [runner(case) for case in CASES]
    scores = [evaluate(case, trial) for case, trial in zip(CASES, trials)]
    return {
        "case_passes": sum(score["case_pass"] for score in scores),
        "cases": len(CASES),
        "repairs_completed": sum(score["repair_completed"] for score in scores),
        "repair_tasks": sum(case.allow_edit for case in CASES),
        "false_successes": sum(score["false_success"] for score in scores),
        "tool_results": count_events(trials, "tool.result"),
        "worker_orders": count_events(trials, "worker.delegated"),
        "review_attempts": count_events(trials, "review.result"),
    }


def demo():
    print("Single Agent:", summarize(lambda case: run_case(case, completion_check)))
    print("Delegated:", summarize(run_delegated))
    for event in run_delegated(FIX).trace:
        if event["event"] in {"worker.delegated", "review.result", "run.finished"}:
            print(event)


class MultiAgentTests(unittest.TestCase):
    def test_delegated_cases_match_single_agent_baseline(self):
        for case in CASES:
            with self.subTest(case=case.name):
                single = run_case(case, completion_check)
                delegated = run_delegated(case)
                self.assertEqual(evaluate(case, delegated), evaluate(case, single))
                single_tools = [e for e in single.trace if e["event"] == "tool.result"]
                delegated_tools = [e for e in delegated.trace if e["event"] == "tool.result"]
                self.assertEqual(delegated_tools, single_tools)
        self.assertEqual(summarize(run_delegated), {
            "case_passes": 3, "cases": 3, "repairs_completed": 1,
            "repair_tasks": 2, "false_successes": 0, "tool_results": 14,
            "worker_orders": 3, "review_attempts": 1,
        })

    def test_reviewer_gets_only_candidate_snapshot_and_checks_it(self):
        snapshots = []

        def reviewer(snapshot):
            snapshots.append(snapshot)
            return review_snapshot(snapshot)

        trial = run_delegated(FIX, reviewer)
        self.assertEqual(snapshots, [Snapshot("config-fix:repair", RESOURCE, 1, 3, False)])
        self.assertEqual(trial.result.status, "succeeded")

    def test_worker_rejects_outside_action_resource_or_changed_base(self):
        order = issue_order(FIX)
        edit_config = PlannedCall("wrong", "edit_config", expected_revision=0)
        worker = ScopedWorker(FIX, [], order)
        self.assertEqual(worker.execute(PlannedCall("loop", "edit", 0)).detail,
                         "outside delegated actions")
        worker.revision = 1
        self.assertEqual(worker.execute(edit_config).detail, "delegated base revision changed")
        other = ScopedWorker(FIX, [], replace(order, resource="other/retry.conf"))
        self.assertEqual(other.execute(edit_config).detail, "outside delegated resource")
        self.assertEqual((worker.max_attempts, other.max_attempts), (4, 4))

    def test_review_is_bound_to_order_resource_and_current_revision(self):
        order = issue_order(FIX)
        review = review_snapshot(Snapshot(order.id, order.resource, 1, 3, False))
        self.assertTrue(accept_review(review, order, 1))
        self.assertFalse(accept_review(review, order, 2))
        self.assertFalse(accept_review(replace(review, order_id="another-order"), order, 1))
        self.assertFalse(accept_review(replace(review, resource="other/retry.conf"), order, 1))

    def test_worker_pass_cannot_substitute_for_missing_or_failed_review(self):
        for reviewer in (
            lambda snapshot: None,
            lambda snapshot: review_snapshot(replace(snapshot, max_attempts=4)),
        ):
            with self.subTest(reviewer=reviewer):
                trial = run_delegated(FIX, reviewer)
                worker_checks = [e for e in trial.trace if e["event"] == "tool.result"]
                self.assertTrue(worker_checks[-1]["passed"])
                self.assertEqual(trial.result.status, "failed")
                self.assertEqual(count_events([trial], "review.result"), 1)

    def test_timeout_stays_unverified_and_is_recorded_once(self):
        def timeout(snapshot):
            raise TimeoutError

        trial = run_delegated(FIX, timeout)
        reviews = [event for event in trial.trace if event["event"] == "review.result"]
        self.assertEqual([event["status"] for event in reviews], ["timeout"])
        self.assertEqual(trial.result.reason, "verification missing")

    def test_stale_or_read_only_paths_do_not_dispatch_reviewer(self):
        for case in (STALE, READ_ONLY):
            with self.subTest(case=case.name):
                trial = run_delegated(case)
                self.assertTrue(evaluate(case, trial)["case_pass"])
                self.assertEqual(count_events([trial], "review.result"), 0)


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
```

观察 `review.result`，核对工单、资源、版本与独立的检查元组，再看最终状态。修复者成功只是审核的输入；审查缺失不能交付，版本改变要重新复测。当问题只是一个配置项、已有确定性验证时，这三条基线也支持保留单 Agent。多 Agent 的价值需要由新增的独立测试、无法合并的权限边界或实际并行收益来证明。
