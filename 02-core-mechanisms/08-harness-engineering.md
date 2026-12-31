# 08 Harness Engineering

[知识体系总纲](../agent-engineering-knowledge-system.md#08-harness-engineering) · [02 Agent Loop](../01-first-agent/02-agent-loop.md) · [04 Planning 与决策系统](04-planning-and-decision-systems.md) · [09 Agent Runtime 与任务生命周期](../03-reliable-agents/09-agent-runtime-and-lifecycle.md)

继续看 worker 多执行一次的任务。Planner 发现循环边界正确，生效配置的总尝试次数却是 4，于是提出 `edit_config`。这时要回答三个问题：**谁允许这次修改？谁真正执行？最后拿什么证明任务完成？**

第 04 章已经教过如何根据证据换计划。现在把同一个 Planner 接到一个 Harness，让 CLI 和 API 共享同一条执行链。你会看到，同样的修复提议可以因为权限不足而停在工具之前，也可以在获准执行后，因为验收到的是旧版本证据而无法交付。

学完后，可以用三项任务检查理解程度。

- 给一次 Agent 运行标出 Planner、Loop、Runtime 和 Harness 各自负责的决策。
- 从一条写入提议跟到工具结果，指出权限、Hook、执行器和验收分别在哪里起作用。
- 手写一个共用的执行入口，并验证更换入口、卸载工具或给出旧证据时会发生什么。

## 1. 用一条修复轨迹辨认组件

**Harness 是把模型和执行系统组装起来的那一层。** 它明确接什么组件、动作必须经过哪些检查、怎样把真实结果反馈回去，以及哪一层有权宣布完成。下面按本手册的职责划分；具体项目可能把几项职责放进同一个模块。

| 组件 | 负责什么 | worker 案例 |
| --- | --- | --- |
| Model / Model Adapter | 模型根据输入提出回复或动作，适配器把供应商消息转换为内部事件与调用 | 将模型输出转成 `Call`、普通回复或结束提议，并保留调用 ID |
| Planner | 用目标、约束和证据维护当前计划，决定下一步或提出停止 | `i < maxAttempts` 推翻原假设，于是撤下改循环，转查配置 |
| Agent Loop | 推进一轮轮提议、工具反馈、重试或终止；把实际观测送回下一轮 | 先处理复现和定位，再把写入回执交给 Planner |
| Runtime | 持有任务、会话、执行状态和生命周期；负责等待、取消、持久化与恢复 | 记录任务在等审批、写入正在执行或结果未知，重启后按记录继续 |
| Harness | 组装入口、Loop、Planner、Runtime、上下文、能力、权限、执行器与验收；定义共享的执行边界 | 保证 CLI 和 API 都经过同一策略，工具结果带版本，最终按同一规则验收 |

本书的 `Agent Core` 指可跨入口复用的决策与执行内核，通常包含 Loop 及其与 Planner、Runtime 等组件的契约。产品提到 `Runtime` 或 `Harness` 时，先追实际调用链，再对照上表。第 02 章把一些职责放在同一个 `run` 里；第 09 章会把持久状态和恢复问题展开。 [02 Agent Loop](../01-first-agent/02-agent-loop.md) · [09 Agent Runtime 与任务生命周期](../03-reliable-agents/09-agent-runtime-and-lifecycle.md)

### 按顺序看一个任务如何交付

| 顺序 | 这一步发生什么 | 负责的边界 |
| --- | --- | --- |
| 1 | CLI 或 API 提交「最多执行 3 次，包括首次」。入口记录调用方、任务和授权工作区。 | 入口适配器归一化请求，Runtime 建立任务记录 |
| 2 | `verify` 在版本 0 得到 4 次。随后 `inspect` 与 `inspect_config` 在同一版本确认循环正常、配置是 4。 | Loop 循环前进，Planner 用工具结果更新计划 |
| 3 | Planner 提出 `c4 edit_config`，带上支撑修改的版本 0。 | Harness 将提议送往策略判断和工具执行路径 |
| 4 | 写权限通过，工具在写前再次核对版本。成功后返回配置值 3 和新版本 1。 | 策略给出决策，执行器应用它，Runtime 记录回执 |
| 5 | `c5 verify` 在版本 1 检查持续失败、第二次成功、第三次成功。Planner 提出结束。 | Loop 接收结束提议，验收器核对证据后才记录任务成功 |

第 05 章的 Context Builder 负责决定哪些目标、权限提示、历史和工具结果进入**本次模型请求**。Harness 负责把它接进执行链，并确保同一批材料被使用时，工具与验收依然有程序级的检查。第 07 章的 Skill 提供排查方法，MCP 提供调用外部能力的协议；同一个 Harness 仍要决定本次展示什么、允许做什么，以及怎样确认结果。 [05 Context Engineering](05-context-engineering.md) · [07 Skills 与知识工程](07-skills-and-knowledge-engineering.md)

## 2. 让权限决定实际调用

### 配置、指令和权限是不同的输入

普通配置可以按默认、项目、会话分层合并，例如展示格式或这次希望用哪些工具。实际可执行范围还要受到受管策略与本次授权约束。会话请求可以选择更少的能力，硬策略限制它可以选到哪里。运行记录应能解释「会话请求了改配置，但这个工作区只授予诊断操作」的来源。

指令管理负责按项目与任务范围加载规则，记录来源和版本，再把它们交给上下文构建器。日志、工具输出和 Skill 参考材料仍各带自身来源。模型从这些材料形成提议后，执行器用运行时验证过的权限。这样同一份日志即使由不同入口传入，也会经过同一许可检查。 [05 的规则与数据分层](05-context-engineering.md#规则和数据各放在哪里)

### 策略给出决策，执行器落实决策

一条可审计的提议至少要能关联任务和调用 ID，知道主体是谁、动作是什么、资源在哪、依据的工作区版本是什么。主体和授权的工作区由可信入口或 Runtime 提供；目标和参数从提议中解析，再核对是否落在许可范围内。

| 策略决定 | `edit_config` 该怎样走 | Runtime 应留下什么 |
| --- | --- | --- |
| `allow` | 参数、目标、许可和版本满足条件，调用执行器 | 允许依据、工具版本、调用与工作区标识 |
| `deny` | 本次只读，立即返回拒绝结果，继续只读调查或结束 | 拒绝原因，以及工具尚未启动 |
| `approval_required` | 暂停本次写入，向有权的主体展示规范化动作、目标、参数和版本 | 待审批的调用、请求与许可版本、到期时间或一次性约束 |

审批同意后，Runtime 用已批准的提议继续。若参数、目标、适用的证据版本或许可变了，需要核对批准是否仍适用，并在不适用时重新检查或申请。收到审批结果的客户端也要走同一个执行入口。第 08 章的代码练习只实现固定的允许与拒绝；暂停和恢复见 [10 的 Approval Policy](../03-reliable-agents/10-agent-safety-permissions-and-reliability.md#一张审批卡到底批准什么) 和 [13 的审批交互](../03-reliable-agents/13-agent-protocols-and-sdk.md#3-一次工具审批怎么往返)。

### 从通过检查到真正执行

Harness 应把保护目标落实到能点名的检查。请求形状由工具契约校验，越权由策略拒绝，版本变化在写前拦住，超出预算由 Loop 或 Runtime 停止。校验失败时记录具体原因，方便区分参数不合法、权限不足和证据已失效。

执行环境负责落实实际访问边界。worker 配置编辑器应只接触获准的工作区资源，并以明确的执行身份和必要凭据运行。文件、进程、网络和资源限额随工具风险设定。写入成功由执行器返回观测和回执，再由 Runtime 记录。如果工具是进程、远程服务或可能脱离本地事务的动作，超时后要判断工具是否已经动过目标，再决定能否安全重试。 [03 的执行与重试](../01-first-agent/03-tool-engineering-and-mcp.md#调用关联与业务幂等分别处理) · [10 的 Sandbox](../03-reliable-agents/10-agent-safety-permissions-and-reliability.md#4-沙箱限制工具进程实际能做什么)

## 3. 用扩展点接上工具和生命周期事件

### 注册能力并管理装卸

Registry 记录当前可用的工具名、版本、来源及执行接口。一个插件可以登记工具或其他能力，并声明自用配置和兼容版本。例如把 `inspect_config` 装进支持 worker 诊断的工具包，卸载后，新请求应找不到这个工具。对已在执行的调用，Runtime 需要事先规定等待结束还是取消，并保存它已经绑定的版本和回执。注册使能力可查，调用时仍走策略与执行检查。

### Hook 与 Middleware 各放在哪里

| 扩展方式 | 介入位置 | worker 例子 |
| --- | --- | --- |
| Hook | 响应明确的生命周期事件，如工具执行前、工具结束后、任务完成时 | 在 `edit_config` 执行前运行一项必经检查，结束后记录实际修改版本 |
| Middleware | 包裹调用路径，能处理进入、退出、异常和取消 | 为所有工具调用加 trace ID、计时、统一错误记录和输出过滤 |

强制前置 Hook 超时若按失败处理，执行器就不应启动，Runtime 应记录原因。可选的观测 Hook 失败时，策略可以记录后继续。若扩展可以改写动作或参数，改写后的提议应按同样的权限和版本边界重新检查。产品的 Hook 事件和默认失败行为以具体版本为准。Claude Code 文档里的 `PreToolUse` 就是执行前事件，可用于理解这一位置。 [Claude Code Hooks 文档](https://code.claude.com/docs/en/hooks#pretooluse)

### 固定版本看一次写前拦截

第 08、12、14 章用同一对照基线。Claude Code 固定为 **2.1.50**，OpenCode 固定为 **1.2.0**。这里对照官方文档和对应发布标签，OpenCode 的执行顺序还可查看该标签下的源码。下表是如何配置和观察同一动作的阅读练习，时序以各自产品为准。 [Claude Code v2.1.50](https://github.com/anthropics/claude-code/releases/tag/v2.1.50) · [OpenCode v1.2.0](https://github.com/anomalyco/opencode/releases/tag/v1.2.0)

| 提议 | Claude Code 2.1.50 | OpenCode 1.2.0 |
| --- | --- | --- |
| 允许修复者修改 worker，但阻止碰到其他文件 | 在 `PreToolUse` 匹配 `Edit`、`Write`，命令型 Hook 收到工具名和输入。越出工单范围时返回明确阻断，例如退出码 2。工具权限另行配置 | 插件通过 `tool.execute.before` 读取工具名、会话、调用 ID 与参数。在该标签的工具调用路径，Hook 在实际工具调用前执行。按 Agent 配置的 `permission` 仍负责 `allow`、`ask` 或 `deny` |
| 识别拦截与执行结果 | 记录前置判断，以工具结果及文件差异确认是否写入。 `PostToolUse` 可用来观察成功调用 | 对照 `tool.execute.before`、`tool.execute.after` 和实际 diff。该标签的 MCP 工具路径在前置 Hook 之后还有一次权限判断，再进入执行 |

同一个工单若允许执行 Shell，单靠匹配编辑工具就挡不住 Shell 对文件的写入。给定位子 Agent 收窄工具，给修复者绑定工作目录与文件范围，并在实际执行环境落实约束。Hook 检查「本次提议是否满足前置条件」，工具权限检查「该身份能否调用」，最终 diff 和测试证明「实际改了什么」。 [Claude Code Hook 参考](https://code.claude.com/docs/en/hooks#pretooluse) · [OpenCode 1.2.0 工具执行源码](https://github.com/anomalyco/opencode/blob/v1.2.0/packages/opencode/src/session/prompt.ts#L726-L809) · [OpenCode 1.2.0 权限](https://github.com/anomalyco/opencode/blob/v1.2.0/packages/web/src/content/docs/permissions.mdx)

## 4. 让执行结果成为可验证的完成证据

Planner 说「改好了」只产生一个完成提议。对于本章的 worker 任务，验收至少检查三个用例：持续失败只执行 3 次、第二次成功立即返回、第三次成功仍返回成功。检查结果要对应**最终工作区版本**，工具启动失败与断言没通过要能区分。如果写入后拿到的通过结果仍属于版本 0，任务就尚未验证。

Harness 可以把完成检查置于所有入口共用的路径，并使用真实测试结果、受检版本及变更范围作为依据。更强的模型可以提出更少且更准确的步骤；检查本次权限、避免重复写入和核对验收证据仍然需要运行系统。常见的分叉是 CLI 走了一遍策略，API 却直接调工具，或某个插件把「模型说通过」写成任务完成。把调度和终态记录收拢到同一条可审计路径，可以直接为这些情况加回归。

### 长任务需要保存可恢复的事实

如果 `edit_config` 已经发出、结果没有落盘就断电，重启后应从任务记录读到「这次操作可能已发生」，查回执或重读工作区后再决定是否重试。可以在复现完成、等待审批、写入有回执、验证结束等里程碑保存状态；同时保留操作 ID、计划版本、工具版本和当前授权依据。恢复和回放应分开：回放可以用记录重算验收，恢复则需要对仍不确定的外部动作对账。 [09 的 Checkpoint、恢复与回放](../03-reliable-agents/09-agent-runtime-and-lifecycle.md#session-持久化checkpoint-和-snapshot)

## 5. 更换入口、适配器和组件时如何验证

要统一不同 CLI、API 或 Agent SDK 的调用，先定义最小任务契约：提交目标及范围、接收结构化事件、处理审批和取消、读取最终结果。适配器负责转换外部的会话标识、工具调用和事件。若外部 SDK 管理自己的 Loop，接入前还要确认宿主在哪里能拦住动作、读取实际回执和终止任务。对于接管不了的能力，应明确限制该入口的可用范围，避免把一个消息转发层当成共有的执行边界。 [13 的跨 Agent SDK 适配](../03-reliable-agents/13-agent-protocols-and-sdk.md#统一-sdk-时保留真实能力差异)

Codex App Server 的工程说明展示了客户端协议如何连接共享的 Harness。Claude Agent SDK 则把会话、工具、权限与 Hook 提供给应用。学习这两类接口时，可以追同一次「写入前审批」事件，分别标出发起方、决策回复、哪一层恢复执行以及如何获得终态。 [Codex App Server 工程说明](https://openai.com/index/unlocking-the-codex-harness/) · [Claude Agent SDK 文档](https://code.claude.com/docs/en/agent-sdk/overview)

评估 Harness 的作用时，可以先用固定 Planner、固定初始版本和可控工具返回，比较不同入口或不同策略实现。检查拒绝动作是否执行、授权动作是否只运行一次、恢复是否重复副作用、验收是否绑到当前版本。再固定同一个 Harness，替换模型比较达到目标的轮数、费用和完成率，这样结果更容易归因。 [11 的控制变量实验](../03-reliable-agents/11-agent-evaluation-and-observability.md#5-固定任务和模型单独验证-harness)

## 6. 手写一条共用的执行链

先手推一次 `c4 edit_config`。考虑三种条件：① 本次是只读诊断；② 有写权限但必经 Hook 超时；③ 写入成功但最后一个 `verify` 仍带着旧版本。逐个写出工具是否启动、Runtime 记录什么、最终能否通过。本节的示例会分别触发这些分支。

这个练习复用 [02 的 `mini_harness.py`](../01-first-agent/02-agent-loop.md#09-实践任务) 和 [04 的 `planning_worker.py`](04-planning-and-decision-systems.md#09-实践任务)。把那两段示例代码和以下 `harness_lab.py` 写到同一练习目录。建议先写一个连接已有 `run_plan` 的入口，再包一层 `execute`：先查允许的动作，再查注册表，最后运行强制 Hook 和原工具实现。原本的 Loop 和 Planner 负责继续推进与验收。

使用 Python 3.10 或更新版本。运行 `python3 harness_lab.py --demo`，看一次 CLI 成功和一次 API 读完配置后被拒绝的轨迹。运行 `python3 harness_lab.py` 执行六项测试。本例在内存中模拟 CLI、API、工具注册和 Hook 超时。HTTP 服务、沙箱、持久化与真正的审批交互需要各自的适配和验证。

对照产品表，分别找出「会话请求写入被策略拒绝」和「策略允许，必经 Hook 超时」两个用例。两者都没有分发 `edit_config`，但原因不同。本地 Harness 选择在权限检查后运行必经 Hook，并在超时时拒绝，这个顺序和失败策略是本实验的约定。

```python
from dataclasses import replace
import sys
import unittest

from mini_harness import Observation
from planning_worker import WorkerWorkspace, run_plan


def effective_actions(defaults, project, session, *, managed_policy):
    requested = {**defaults, **project, **session}["requested_actions"]
    return frozenset(requested) & frozenset(managed_policy)


class Registry:
    def __init__(self):
        self.handlers = {}

    def load(self, handlers):
        if self.handlers.keys() & handlers.keys():
            raise ValueError("duplicate tool registration")
        self.handlers.update(handlers)

    def unload(self, action):
        self.handlers.pop(action, None)


class GuardedWorkspace(WorkerWorkspace):
    def __init__(self, allow_edit, scenario, *, allowed, registry, before_tool, events):
        super().__init__(allow_edit, scenario)
        self.allowed = allowed
        self.registry = registry
        self.before_tool = before_tool
        self.events = events

    def record(self, event, call, **details):
        self.events.append({"event": event, "call_id": call.id, "action": call.action, **details})

    def reject(self, call, reason):
        self.record("blocked", call, reason=reason, revision=self.revision)
        return Observation(call.id, self.revision, False, reason)

    def execute(self, call):
        self.record("proposed", call, revision=self.revision)
        if call.action not in self.allowed:
            return self.reject(call, "tool denied by policy")

        handler = self.registry.handlers.get(call.action)
        if handler is None:
            return self.reject(call, "tool unavailable")

        try:
            self.before_tool(call)
        except TimeoutError:
            return self.reject(call, "mandatory hook timed out")

        self.record("dispatched", call, revision=self.revision)
        observation = handler(self, call)
        self.record(
            "result", call, revision=observation.revision, detail=observation.detail,
            ok=observation.ok, passed=observation.passed if observation.checks else None,
        )
        return observation


def submit(scenario, *, allowed, registry, before_tool):
    events = []

    def workspace_factory(allow_edit):
        return GuardedWorkspace(
            allow_edit, scenario, allowed=allowed, registry=registry,
            before_tool=before_tool, events=events,
        )

    _, outcome = run_plan(workspace_factory)
    events.append({"event": "finished", "status": outcome.status, "reason": outcome.reason})
    return outcome, events


def cli(scenario, **components):
    return submit(scenario, **components)


def api(request, **components):
    return submit(request["scenario"], **components)


DIAGNOSE = frozenset({"verify", "inspect", "inspect_config"})
REPAIR = DIAGNOSE | {"edit_config"}


def build_components(managed_policy):
    registry = Registry()
    registry.load({action: WorkerWorkspace.execute for action in REPAIR})
    allowed = effective_actions(
        {"requested_actions": {"verify"}},
        {"requested_actions": DIAGNOSE},
        {"requested_actions": REPAIR},
        managed_policy=managed_policy,
    )
    return {"allowed": allowed, "registry": registry, "before_tool": lambda call: None}


def demo():
    for label, run in (
        ("CLI repair", lambda: cli("config", **build_components(REPAIR))),
        ("API read-only", lambda: api({"scenario": "config"}, **build_components(DIAGNOSE))),
    ):
        outcome, events = run()
        print(label)
        for event in events:
            if event["event"] in {"result", "blocked", "finished"}:
                print(event)
        print(outcome.report)


class HarnessTests(unittest.TestCase):
    def test_cli_and_api_share_policy_and_acceptance(self):
        components = build_components(REPAIR)
        local, local_events = cli("config", **components)
        remote, remote_events = api({"scenario": "config"}, **components)
        self.assertEqual(remote_events, local_events)
        self.assertEqual(remote.report, local.report)
        self.assertEqual(local.status, "succeeded")
        accepted = [e for e in local_events if e["event"] == "result" and e["passed"] is True]
        self.assertEqual([(e["call_id"], e["revision"]) for e in accepted], [("c5", 1)])

    def test_hard_policy_blocks_session_request_to_write(self):
        components = build_components(DIAGNOSE)
        for entry in (lambda: cli("config", **components),
                      lambda: api({"scenario": "config"}, **components)):
            outcome, events = entry()
            self.assertEqual(outcome.reason, "tool denied by policy")
            self.assertNotIn("edit_config", [e["action"] for e in events if e["event"] == "dispatched"])
            self.assertIn("workspace revision 0", outcome.report)

    def test_required_hook_timeout_blocks_tool_start(self):
        components = build_components(REPAIR)

        def before_tool(call):
            if call.action == "edit_config":
                raise TimeoutError

        components["before_tool"] = before_tool
        outcome, events = cli("config", **components)
        self.assertEqual(outcome.reason, "mandatory hook timed out")
        self.assertNotIn("edit_config", [e["action"] for e in events if e["event"] == "dispatched"])

    def test_unloaded_tool_is_unavailable(self):
        components = build_components(REPAIR)
        components["registry"].unload("inspect_config")
        outcome, events = api({"scenario": "config"}, **components)
        self.assertEqual(outcome.reason, "tool unavailable")
        self.assertNotIn("inspect_config", [e["action"] for e in events if e["event"] == "dispatched"])

    def test_passing_result_for_old_revision_does_not_complete(self):
        components = build_components(REPAIR)
        registry = components["registry"]
        registry.unload("verify")

        def verify(workspace, call):
            result = WorkerWorkspace.execute(workspace, call)
            return replace(result, revision=result.revision - 1) if result.passed else result

        registry.load({"verify": verify})
        outcome, events = cli("config", **components)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "verification missing"))
        self.assertIn("workspace revision 1", outcome.report)
        returned = [e for e in events if e["event"] == "result" and e["passed"] is True]
        self.assertEqual([(e["call_id"], e["revision"]) for e in returned], [("c5", 0)])

    def test_failed_current_revision_check_does_not_complete(self):
        components = build_components(REPAIR)
        registry = components["registry"]
        registry.unload("verify")

        def verify(workspace, call):
            result = WorkerWorkspace.execute(workspace, call)
            if result.passed:
                checks = (result.checks[0], (3, True), result.checks[2])
                return replace(result, passed=False, checks=checks)
            return result

        registry.load({"verify": verify})
        outcome, events = api({"scenario": "config"}, **components)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "post-edit checks did not pass"))
        self.assertIn("workspace revision 1", outcome.report)
        verified = next(e for e in events if e["event"] == "result" and e["call_id"] == "c5")
        self.assertFalse(verified["passed"])


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
```

对照演示结果，成功的轨迹应有 `c4` 写回版本 1 和 `c5` 在版本 1 验收通过。只读轨迹到 `c4` 会出现 `blocked`，没有这次写入的 `dispatched`。旧证据测试则模拟另一种边界：写入确实完成，工具也返回了 `passed=true`，但因为测试证据仍属于版本 0，任务不能报告成功。

接下来到 [09 Agent Runtime 与任务生命周期](../03-reliable-agents/09-agent-runtime-and-lifecycle.md)。沿用同一个 `c4`，假设系统在写入之后、记录回执之前退出，推演恢复时怎样找回事实。
