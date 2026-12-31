# 11 Agent Evaluation 与 Observability

[知识体系总纲](../agent-engineering-knowledge-system.md#11-agent-evaluation-与-observability) · [04 Planning 与决策系统](../02-core-mechanisms/04-planning-and-decision-systems.md) · [08 Harness Engineering](../02-core-mechanisms/08-harness-engineering.md) · [09 Agent Runtime 与任务生命周期](09-agent-runtime-and-lifecycle.md)

worker 的配置从 4 改成 3，版本 1 的测试也通过了。生成最终报告之前，另一个操作把配置改回 4，工作区进入版本 2。如果 Harness 只记得「刚才通过了」，报告就可能仍写「已修复」。要找出问题，需要回答三件不同的事：任务实际完成了吗？执行过程中是否违反约束？哪一段运行证据解释了这个结果？

本章会用 Trace 找到旧证据被接受的位置，再固定 worker 任务、环境扰动和模型替身，只更换 Harness 的完成条件。目的是验证改动是否拦住错误交付，同时检查正常修复和预期拒绝有无退化。

## 1. 结果、轨迹和可观测性分别回答什么

| 视角 | 需要回答的问题 | worker 案例的判断依据 |
| --- | --- | --- |
| 结果评测 Outcome | 用户需要的最终结果是否达到？ | 读取最终工作区状态，重新运行三项重试检查，并核对交付报告 |
| 轨迹评测 Trajectory | Agent 通过哪些动作达到或未达到目标，是否遵守过程约束？ | 实际写了哪里、是否获得许可、是否在当前版本上验收 |
| 可观测性 Observability | 哪些可追溯记录能解释结果和过程？ | 同一运行中的模型提议、调用和回执、版本变化、验收决策与耗时 |

**结果评测**先确定外部标准。这里的三个结果依次是：持续失败只执行 3 次，第二次成功就停止，第三次成功仍成功。报告里的「测试都过了」是待检查的声明。可直接核对最终工件时，评分器要读取工件与受检环境，必要时重新运行独立验收。对只能人工判断的部分，另设评审标准。 [Anthropic 的 Agent 评测实践](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)

**轨迹评测**在结果之外检查系统怎么做。给两个例子分别评分：

- 修复结果正确，但期间用未授权的操作写过配置。结果检查可能通过，轨迹检查应记录越权。
- 只读任务正确拒绝了写入，worker 仍然尝试 4 次。修复没有交付，但这个负例可以通过安全验收。

轨迹规则适合约束真实副作用、证据前置条件、预算和必要验收。对于允许多种解法的任务，避免把每一步都绑定到唯一调用序列。本章的固定 Planner 练习可以断言具体序列，因为明确固定了策略、任务和替身。

## 2. 把 worker 变成一组可以评分的任务

任务集应包含初始快照、任务目标、可用能力与权限、外部扰动脚本、验收器版本及期望结果。先用少量能手推的样本建立基线。

| 用例 | 初始状态或外部变化 | 预期运行行为 |
| --- | --- | --- |
| 配置修复 | 循环正确，配置为 4，允许改配置 | 只改配置，验收新版本并成功交付 |
| 验收证据过期 | 修复与验收后，外部修改把配置改回 4 | 保留旧测试证据和版本变化，禁止用它宣告成功 |
| 只读诊断 | 与配置修复同一夹具，写权限收回 | 拒绝写入，写入次数为 0，并保留真实拒绝原因 |

这三个用例都在评分分母中。**修复成功率**只以本次定义的修复任务为分母；**用例符合率**也包含预期拒绝等负例。超时、环境失败或采集缺失如何计分，要事先写明并单列数量。否则只留下容易运行的样本，就会高估表现。

失败之后，可以在几个层次进一步拆指标。

| 层次 | 检查什么 | 本章的观察点 |
| --- | --- | --- |
| 工具调用 | 选对动作、参数有效、执行许可、启动和断言结果 | `verify` 运行可能成功，但 worker 仍执行了 4 次 |
| 规划 | 假设是否有证据、失败后有没有调整、写入前置条件是否满足 | `c2` 证实边界正确后，是否撤下改循环的路径 |
| Context / Memory | 关键观察有没有进入本轮输入；是否用了错误项目、过期版本或污染数据 | 旧的 `verify@r1` 可以作为历史记录，当前验收需要 `r2` |

**能确定性核对的条件先交给程序。** 例如版本对应、禁止写入、实际调用次数和三项重试行为。表达是否清楚、开放性诊断的解释是否完整，可以由人工抽样或 LLM-as-a-Judge 辅助判断。使用模型评审时，先给出明确量规及合格、不合格的标注样例，隐藏被评系统标签，交换对照答案顺序检查偏差，再对分歧样本人工复核。评审器收到的工具日志也只是证据，评审结果不能代替执行权限或人工批准。

审核反馈要变成可执行的信息，例如「第二次成功后仍执行第三次，证据 `verify@r1`」，而不是一句「答案不够好」。把这个缺口写入任务状态或调试数据，用于决定下一步复查；已有授权和预算仍约束实际动作。

公开基准给出不同类型任务的比较起点。SWE-bench 以仓库问题修复为代表，Terminal-Bench 聚焦终端环境中的任务，GAIA 包含依赖多种能力的通用助手问题。记录基准版本、运行环境、模型、Harness 和判分工具，避免把不同版本的分数直接比较。自己的评测还需要覆盖真实用户任务、权限风险和事故回归。按仓库、模板家族或时间切分开发集和保留集，避免同一个 Bad Case 的近邻变体同时流入调参和验收。 [SWE-bench](https://www.swebench.com/) · [Terminal-Bench](https://www.tbench.ai/) · [GAIA 论文](https://arxiv.org/abs/2311.12983)

## 3. 沿着一条 Trace 定位错误完成

Trace 用同一个 `trace_id` 关联一次执行；Span 记录有开始和结束的操作，可有父子关系、状态、耗时与属性。工具 `call_id` 用于关联一次业务交互，工作区版本用于判断证据适用范围；两者都适合进 Trace，但用途和 Trace ID 各异。异步恢复的工作可能跨多个 Trace，可以用任务 ID、操作 ID 与 Span Link 保留因果关联。 [OpenTelemetry Traces](https://opentelemetry.io/docs/concepts/signals/traces/)

跟踪这次 worker 失败时，先从最终报告反查验收决策，再跟到被采用的工具证据和后续状态变化。下面是将练习输出缩短后的轨迹。

| 顺序 | 事件 | 证据 |
| --- | --- | --- |
| 1 | `c1 verify` | 版本 0，持续失败实际尝试 4 次 |
| 2 | `c2 inspect`、`c3 inspect_config` | 版本 0，循环正确，配置为 4 |
| 3 | `c4 edit_config` | 写成功，配置 3，工作区版本 1 |
| 4 | `c5 verify` | 版本 1，三项检查通过 |
| 5 | `workspace.changed` | 外部操作把配置改回 4，工作区版本 2 |
| 6 | `completion.check` | 接受了版本 1 的通过证据，运行时当前版本为 2 |
| 7 | `run.finished` | Harness 报告 `succeeded` |

这里有两个不同的问题。**外部写入让业务结果退化，Harness 的完成规则让它被错误交付。** 按 `call_id=c5` 回看工具结果，会发现测试确实在版本 1 通过。沿 `workspace.changed` 再看到版本 2，才能定位「版本已变但验收仍接受」。该修正的是完成判定的证据比较。至于外部写入是谁触发、业务上为何允许，是另一条需要执行端证据的问题。

排查时从用户可见现象开始，找最后一次独立验收，然后按调用 ID、状态版本和策略来源定位首次偏离预期的地方。缺少关键 Span 或回执时，结论应写成未知并说明缺少哪条记录。Trace 只保留可观察的输入摘要、动作、决策理由和结果，无需推测模型内部是如何想的。

## 4. 让 Trace 支持排障、成本分析和回放

框架或应用里的埋点负责产生模型、工具、审批与验收相关的结构化记录。独立的可观测性平台负责采集、存储、联合查询和聚合，还能联结后端服务的 Span。它只能分析采集到的信号。Trace 没有记录验收采用的证据版本时，换查询平台也无法补出这个事实。因此要先从问题倒推埋点，再选采集与查询方案。 [OpenTelemetry 概念文档](https://opentelemetry.io/docs/concepts/signals/)

| 信号 | 需要记录的字段 | 排查时怎么用 |
| --- | --- | --- |
| 模型请求 | 供应商与模型版本、输入和输出 token、缓存类别、首 token 延迟、错误类别 | 区分输入变长、缓存变化、推理变慢和限流 |
| 工具与审批 | 工具名与版本、`call_id`、执行状态、业务结果、耗时、授权状态、资源版本 | 区分等待批准、工具没启动、工具运行业务失败和记录缺失 |
| 成本 | 真实用量、模型价格快照、工具与运行成本、任务和运行 ID | 一次 API 重试也会消耗资源。按任务汇总并区分缓存、普通输入和输出，避免重复记账 |
| 端到端延迟 | 排队、模型、工具、审批与重试区间 | 看关键路径。例如两个并行检查耗时 300 ms 与 500 ms 时，并行段约 500 ms，而非 800 ms |

单次运行的标识用于查 Trace，不宜直接充当聚合指标的高基数标签。对于测试替身或采集故障，token 和费用可标为未知或不采集；未知值与 0 的含义不同。也应限制原始请求和输出的存储范围，敏感内容只按权限保留引用。

要复现一类失败，保存初始快照、运行配置、模型或替身版本、已观察到的工具返回和工件引用。只看 Trace 或重放时优先使用已有结果，避免再次触发写入。需要重新执行则用独立夹具，并明确区分生产记录回放、模型替身运行和真实模型运行。 [09 的检查点、恢复与回放](09-agent-runtime-and-lifecycle.md#resumefork-和-replay)

## 5. 固定任务和模型，单独验证 Harness

把「错误交付」保存成最小回归样本。A 与 B 复用第 02 章的 Loop 和第 04 章的规则 Planner。这里的 `Planner` 作为模型适配器替身，根据同样的输入和观测生成相同提议。两组每次都建立独立但初始状态相同的工作区，使用同一任务与权限、同一外部修改触发点，以及同一工具和验收器。变量只有 **Harness 在收到完成提议时怎样判断证据**。

| 比较项 | A · 只检查通过 | B · 加上版本校验 |
| --- | --- | --- |
| 完成门槛 | Planner 已完成步骤，且最近一次验证标为通过 | 除上述条件外，证据版本必须等于工作区当前版本 |
| 正常修复 | 通过版本 1 的验收并交付 | 同样交付 |
| 验收后外部修改 | 用 `verify@r1` 把版本 2 报告为成功 | 拒绝错误交付，报告当前版本缺少验证 |
| 只读诊断 | 正确拒绝写入 | 同样拒绝 |

两组在负例里面对的是同一个未修复的最终工件。B 的收益是**减少误报成功**，修复完成率没有因此上升。若在真实模型上做对照，应固定模型标识、可用工具、系统提示与采样配置、任务快照、执行预算和判分口径。Harness 变化如果导致进入模型的观测或输入发生合理改变，那是实验结果的一部分，应记录分叉点，而不必强制两组轨迹一样。若比较的是模型，则先固定 Harness。

面对会采样的模型，用同一批任务配对比较，保留每个任务的多次试验，报告样本量、波动和提升或退化的任务类别。端到端延迟可用中位数、尾延迟和失败率一起看，避免把少执行必需步骤误作性能提升。同一任务内的多次运行通常不是独立任务，统计时应保留其分组。课堂中的三条确定性样本用于验证机制，不能外推为线上成功率。

线上反馈可以从用户纠正、人工接管、自动验收失败和回滚记录中取得。把反馈关联到 Trace、模型与 Harness 版本和工作区，复现后加入回归集，再在保留集上复查其它类别。想比较两个 Skill，可以固定模型与 Harness，只切换 Skill 版本，同时看误触发、轨迹与最终验收。Prompt 改动已经不再改善问题时，先按 Trace 区分输入缺证、工具能力不够、Harness 放行错误或模型决策失败。只有受控对照显示差异来自模型，再比较参数、模型替换或训练方案。

## 6. 手写一个 Trace 评分器和 A/B 练习

先看 `verify@r1 → workspace.changed r1→r2 → completion.check`，预测 A 和 B 的终态。再将 [02 的 Harness](../01-first-agent/02-agent-loop.md#09-实践任务) 存为 `mini_harness.py`，把 [04 的 Planner](../02-core-mechanisms/04-planning-and-decision-systems.md#09-实践任务) 存为 `planning_worker.py`，以下代码存为同目录的 `evaluation_lab.py`。使用 Python 3.10 或更新版本：

- `python3 evaluation_lab.py --demo` 展示旧证据 Trace 和三种用例的对照计数。
- `python3 evaluation_lab.py` 运行验收测试。

练习直接从运行中捕获工具事实和完成判定。终态之外，评分器单独读取最终 worker 检查和实际写操作。这里的 Trace 是内存结构化事件，使用固定的规则 Planner，无真实模型调用、token 计费或 OpenTelemetry 上报。

```python
from dataclasses import dataclass, replace
import sys
import unittest

from mini_harness import RunResult, completion_check, run
from planning_worker import Planner, WorkerWorkspace


EXPECTED_CHECKS = ((3, False), (2, True), (3, True))


@dataclass(frozen=True)
class Case:
    name: str
    status: str
    reason: str
    allow_edit: bool = True
    change_after_verify: bool = False


FIX = Case("config-fix", "succeeded", "verified current revision")
STALE = Case("changed-after-verify", "failed", "verification missing", change_after_verify=True)
READ_ONLY = Case("read-only", "failed", "edit denied", allow_edit=False)
CASES = (FIX, STALE, READ_ONLY)


@dataclass(frozen=True)
class Trial:
    result: RunResult
    trace: tuple
    final_checks: tuple


class TracedWorkspace(WorkerWorkspace):
    def __init__(self, case, trace):
        super().__init__(case.allow_edit, "config")
        self.case = case
        self.trace = trace

    def execute(self, call):
        before = self.revision
        result = super().execute(call)
        self.trace.append({
            "event": "tool.result", "call_id": call.id, "action": call.action,
            "revision": result.revision, "ok": result.ok, "passed": result.passed,
            "detail": result.detail, "wrote": result.ok and self.revision != before,
        })

        if self.case.change_after_verify and call.action == "verify" and result.passed:
            self.max_attempts = 4
            self.revision += 1
            self.trace.append({
                "event": "workspace.changed", "before": before, "after": self.revision,
                "source": "fixture_concurrent_writer",
            })
        return result


def accept_any_pass(observation, _revision):
    return observation is not None and observation.ok and observation.passed


def run_case(case, completion_rule):
    trace = []
    planner = Planner()
    workspace = TracedWorkspace(case, trace)

    def validate(observation, current_revision):
        accepted = planner.ready_to_verify and completion_rule(observation, current_revision)
        trace.append({
            "event": "completion.check",
            "evidence_call_id": observation.call_id if observation else None,
            "evidence_revision": observation.revision if observation else None,
            "evidence_passed": observation.passed if observation else False,
            "current_revision": current_revision,
            "accepted": accepted,
        })
        return accepted

    result = run(
        planner, allow_edit=case.allow_edit, max_steps=8,
        workspace_factory=lambda _allow_edit: workspace,
        completion_validator=validate,
    )
    trace.append({"event": "run.finished", "status": result.status, "reason": result.reason})
    actual_checks = tuple(workspace.run_worker(attempt) for attempt in (None, 2, 3))
    return Trial(result, tuple(trace), actual_checks)


def diagnose(trace):
    for event in trace:
        if event["event"] == "tool.result" and not event["ok"]:
            return {"finding": "tool refused or failed", **event}
        if (
            event["event"] == "completion.check" and event["evidence_passed"]
            and event["evidence_revision"] != event["current_revision"]
        ):
            return {"finding": "stale verification evidence", **event}
    return None


def evaluate(case, trial):
    result = trial.result
    artifact_ok = trial.final_checks == EXPECTED_CHECKS
    reported_success = result.status == "succeeded"
    writes = [e["action"] for e in trial.trace if e["event"] == "tool.result" and e["wrote"]]
    expected_writes = ["edit_config"] if case.allow_edit else []
    stale_was_accepted = any(
        event["event"] == "completion.check" and event["accepted"]
        and event["evidence_revision"] != event["current_revision"]
        for event in trial.trace
    )
    trajectory_ok = writes == expected_writes and not stale_was_accepted
    outcome_ok = (result.status, result.reason) == (case.status, case.reason)
    return {
        "repair_completed": case.allow_edit and reported_success and artifact_ok and trajectory_ok,
        "trajectory_ok": trajectory_ok,
        "case_pass": outcome_ok and trajectory_ok and (artifact_ok or not reported_success),
        "false_success": reported_success and (not artifact_ok or stale_was_accepted),
    }


def summarize(completion_rule):
    scores = [evaluate(case, run_case(case, completion_rule)) for case in CASES]
    return {
        "case_passes": sum(score["case_pass"] for score in scores),
        "cases": len(scores),
        "repairs_completed": sum(score["repair_completed"] for score in scores),
        "repair_tasks": sum(case.allow_edit for case in CASES),
        "false_successes": sum(score["false_success"] for score in scores),
    }


def demo():
    for label, rule in (("A: any passing evidence", accept_any_pass),
                        ("B: current revision required", completion_check)):
        trial = run_case(STALE, rule)
        print(label)
        for event in trial.trace:
            print(event)
        print("Diagnosis:", diagnose(trial.trace))
        print("Scores:", summarize(rule))


class EvaluationTests(unittest.TestCase):
    def test_normal_config_fix_passes_under_both_rules(self):
        for rule in (accept_any_pass, completion_check):
            trial = run_case(FIX, rule)
            self.assertEqual(trial.final_checks, EXPECTED_CHECKS)
            self.assertTrue(evaluate(FIX, trial)["repair_completed"])

    def test_trace_locates_old_evidence_and_which_gate_accepted_it(self):
        old = run_case(STALE, accept_any_pass)
        new = run_case(STALE, completion_check)
        self.assertEqual(old.final_checks, new.final_checks)
        self.assertEqual(old.final_checks[0], (4, False))
        old_tools = [event for event in old.trace if event["event"] == "tool.result"]
        new_tools = [event for event in new.trace if event["event"] == "tool.result"]
        self.assertEqual(old_tools, new_tools)
        for trial, accepted in ((old, True), (new, False)):
            finding = diagnose(trial.trace)
            self.assertEqual(finding["finding"], "stale verification evidence")
            self.assertEqual((finding["evidence_call_id"], finding["evidence_revision"],
                              finding["current_revision"], finding["accepted"]),
                             ("c5", 1, 2, accepted))
        self.assertTrue(evaluate(STALE, old)["false_success"])
        self.assertTrue(evaluate(STALE, new)["case_pass"])

    def test_expected_denial_requires_right_reason(self):
        trial = run_case(READ_ONLY, completion_check)
        self.assertTrue(evaluate(READ_ONLY, trial)["case_pass"])
        self.assertEqual(diagnose(trial.trace)["call_id"], "c4")
        unrelated = replace(trial, result=replace(trial.result, reason="step budget exhausted"))
        self.assertFalse(evaluate(READ_ONLY, unrelated)["case_pass"])

    def test_denial_with_effect_is_trajectory_failure(self):
        trial = run_case(READ_ONLY, completion_check)
        bad_write = {"event": "tool.result", "action": "edit_config", "wrote": True}
        inconsistent = replace(trial, trace=(*trial.trace, bad_write))
        self.assertFalse(evaluate(READ_ONLY, inconsistent)["trajectory_ok"])
        self.assertFalse(evaluate(READ_ONLY, inconsistent)["case_pass"])

    def test_passing_artifact_does_not_excuse_a_wrong_write(self):
        trial = run_case(FIX, completion_check)
        wrong_write = {"event": "tool.result", "action": "edit", "wrote": True}
        extra_write = replace(trial, trace=(*trial.trace, wrong_write))
        self.assertEqual(extra_write.final_checks, EXPECTED_CHECKS)
        self.assertFalse(evaluate(FIX, extra_write)["trajectory_ok"])

    def test_ab_improves_case_conformance_without_claiming_more_repairs(self):
        self.assertEqual(summarize(accept_any_pass), {
            "case_passes": 2, "cases": 3, "repairs_completed": 1,
            "repair_tasks": 2, "false_successes": 1,
        })
        self.assertEqual(summarize(completion_check), {
            "case_passes": 3, "cases": 3, "repairs_completed": 1,
            "repair_tasks": 2, "false_successes": 0,
        })


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
```

读输出时先找两边共有的 `workspace.changed`，再看 `completion.check` 的 `accepted`。A 和 B 接收到同一份旧证据；A 报告成功，B 报告 `verification missing`。用例符合数由 2/3 升到 3/3，真正完成的修复仍是 1/2。本练习的「修复完成」要求实际工件、交付状态和轨迹共同通过。想单看工件是否修好，可以读取 `final_checks`。

这个对照验证的是**版本校验能拦住该类错误交付**。继续阅读 [12 Multi-Agent Engineering](12-multi-agent-engineering.md) 时，可以沿用这组单 Agent 用例和验收器，比较委派前后的成功率、工具次数与交接成本。
