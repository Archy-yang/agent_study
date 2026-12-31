# 02 Agent Loop

[Agent Engineering Knowledge System V1.0 · 总纲](../agent-engineering-knowledge-system.md#02-agent-loop) · [01 Agent 基础理论](01-agent-fundamentals.md)

本章继续修复 Go 队列 worker 的重试边界。任务最多执行 3 次，包含首次执行。持续失败时，原代码会执行 4 次。修复后，第二次成功必须立即结束，第三次成功也必须能正常返回。

学完本章，你应该能跟着一条执行轨迹解释每次模型调用的输入从哪里来，判断工具什么时候可以执行，并实现一个能在验收通过、预算耗尽或用户取消时结束的 Mini Agent Harness。

## 从一轮循环开始

第 01 章手推了两轮反馈。本节把它写成程序，再逐步加上循环和验收。用 Python 3.10 或更新版本，把下方三个代码块按顺序追加到同一个 `agent_loop_steps.py`。每完成一个检查点，就运行一次 `python3 agent_loop_steps.py`，看到对应的检查点通过后再往下写。

### 检查点 1 · 手写两轮

从任务文本开始，让假模型提出 `c1 verify`。执行检查后，把 `Call` 和 `Observation` 一起追加到历史，再把这份历史交还给模型。这里 `ok=True` 表示工具拿到了结果，`passed=False` 表示 worker 行为没有通过验收。

```py
from dataclasses import dataclass


GOAL = "修复 worker，整次执行最多尝试 3 次。"
EXPECTED = ((3, False), (2, True), (3, True))


@dataclass(frozen=True)
class Call:
    id: str
    action: str


@dataclass(frozen=True)
class Observation:
    call_id: str
    revision: int
    ok: bool
    detail: str
    checks: tuple = ()
    passed: bool = False


def verify_result(call_id, revision, limit):
    checks = tuple(
        (attempt, True) if attempt is not None and attempt <= limit else (limit, False)
        for attempt in (None, 2, 3)
    )
    return Observation(call_id, revision, True, "retry checks", checks, checks == EXPECTED)


def first_two_calls(history):
    previous = history[-1]
    if isinstance(previous, str):
        return Call("c1", "verify")
    if previous.call_id == "c1" and previous.ok and previous.checks[:1] == ((4, False),):
        return Call("c2", "inspect")
    raise ValueError("the fixture needs a reproduced failure")


history = [GOAL]
first_call = first_two_calls(tuple(history))
assert first_call == Call("c1", "verify")
observation = verify_result(first_call.id, revision=0, limit=4)
assert observation.call_id == first_call.id
assert (observation.ok, observation.passed, observation.checks[0]) == (True, False, (4, False))
history.extend((first_call, observation))
assert first_two_calls(tuple(history)) == Call("c2", "inspect")
print("Checkpoint 1: verification feedback leads to inspect")
```

### 检查点 2 · 把手动的往返写成循环

给假模型补上查看、修改和复测的分支，再让 `while` 统一处理「提出动作 → 执行 → 回填结果」。工作区从版本 0 开始，修改后进入版本 1。这里用 `Finish` 让循环交还控制，练习先返回历史，供下一步判断是否能交付。

```py
@dataclass(frozen=True)
class Finish:
    summary: str


class PracticeWorkspace:
    def __init__(self):
        self.revision = 0
        self.limit = 4

    def execute(self, call):
        if call.action == "verify":
            return verify_result(call.id, self.revision, self.limit)
        if call.action == "inspect":
            operator = "<=" if self.limit == 4 else "<"
            return Observation(call.id, self.revision, True, f"i {operator} maxAttempts")
        if call.action == "edit" and self.limit == 4:
            self.limit = 3
            self.revision += 1
            return Observation(call.id, self.revision, True, "bound is now strict")
        raise ValueError("unexpected action in practice workspace")


def practice_model(history):
    previous = history[-1]
    if isinstance(previous, str) or previous.call_id == "c1":
        return first_two_calls(history)
    if previous.call_id == "c2" and previous.detail == "i <= maxAttempts":
        return Call("c3", "edit")
    if previous.call_id == "c3":
        return Call("c4", "verify")
    return Finish("review the run")


def record_until_finish(model, workspace):
    history = [GOAL]
    while True:
        proposal = model(tuple(history))
        history.append(proposal)
        if isinstance(proposal, Finish):
            return tuple(history)
        history.append(workspace.execute(proposal))


workspace = PracticeWorkspace()
history = record_until_finish(practice_model, workspace)
assert [item.action for item in history if isinstance(item, Call)] == [
    "verify", "inspect", "edit", "verify",
]
observations = [item for item in history if isinstance(item, Observation)]
assert [(item.call_id, item.revision) for item in observations] == [
    ("c1", 0), ("c2", 0), ("c3", 1), ("c4", 1),
]
assert observations[-1].checks == EXPECTED
assert isinstance(history[-1], Finish)
print("Checkpoint 2: the loop records the repair and its verification")
```

这个循环只用给定的假模型，它会发出 `Finish`。接入外部模型前，再按本章后半部分加入预算和退出保护。

### 检查点 3 · 让验收决定能不能交付

从轨迹里按 `call_id` 找到最后一次 `verify` 的观测。它需要正常执行、三项检查达到预期，并且观测版本等于工作区当前版本。即使收到了 `Finish`，缺少任一项都要返回失败。完整实现会在可以补证时将缺口反馈给模型，这里先练习最小的终态判断。

```py
def last_verification(history):
    verify_ids = {
        item.id for item in history if isinstance(item, Call) and item.action == "verify"
    }
    return next(
        (item for item in reversed(history)
         if isinstance(item, Observation) and item.call_id in verify_ids),
        None,
    )


def completion_check(observation, revision):
    return (
        observation is not None and observation.ok and observation.passed
        and observation.checks == EXPECTED and observation.revision == revision
    )


def finish_status(history, workspace):
    if completion_check(last_verification(history), workspace.revision):
        return "succeeded", "verified current revision"
    return "failed", "verification missing"


assert finish_status(history, workspace) == ("succeeded", "verified current revision")

fresh_workspace = PracticeWorkspace()
early = record_until_finish(lambda _: Finish("done"), fresh_workspace)
assert finish_status(early, fresh_workspace) == ("failed", "verification missing")

workspace.revision += 1  # Simulate another change after verification.
assert last_verification(history).revision == 1
assert finish_status(history, workspace) == ("failed", "verification missing")
print("Checkpoint 3: only passing evidence for the current revision can finish the task")
```

三步通过后，再读本章的权限、预算、取消和重复调用处理，并对照 [实践任务](#09-实践任务) 的完整示例。第 04 章会复用完整实现里的 `mini_harness.py`，在此基础上换一条诊断与修复路径。

## 01 概念与定义

### 2.1 Agent Loop 的基本结构

Agent Loop 是一套重复推进任务的控制逻辑。每轮收集当前输入，调用模型，解释提议，再决定执行工具、结束、等待用户还是退出。执行了工具，就把请求和真实结果写入记录，供下一轮使用。

| 一轮中的动作 | 谁负责 | 本案例中的例子 |
| --- | --- | --- |
| 构建输入 | Harness | 放入修复目标、允许操作、工具结果和缺失的验收证据 |
| 提议下一步 | 模型 | 根据「实际执行 4 次」的反馈，读取循环条件 |
| 检查并执行 | Harness 与工具 | 校验读取或修改是否获准，只分发已登记的操作 |
| 生成反馈 | 工具与运行时 | 返回实际调用次数、成功状态和工作区版本 |
| 决定结束 | 运行时 | 模型提出完成后，核验测试结果是否对应当前版本 |

## 02 产生背景

一次模型调用可以提出把 `i <= maxAttempts` 改成 `i < maxAttempts`。要确认这一修改匹配用户的要求，还需要从环境取得证据。持续失败用例检查次数上限，第二次成功用例检查提前退出，第三次成功用例检查最后一次仍能成功。任一结果与预期不符，下一轮就有理由继续调查。

这里有两个独立的循环。Go worker 的重试循环统计一个队列任务被执行几次。Agent Loop 的步数则统计模型被调用几次。一次修复可以消耗 5 个模型步骤，同时在每个测试用例中让 worker 分别调用 2 次或 3 次。

## 03 基础原理

```mermaid
flowchart TD
    A["接收用户任务"] --> B["检查预算与取消"]
    B -->|"继续"| C["构建输入并请求模型"]
    B -->|"触发退出"| I["记录终止原因"]
    C -->|"工具请求"| D["检查调用并分发"]
    D --> E["记录调用与结果"]
    E --> B
    C -->|"完成提议"| F["核对当前版本的证据"]
    F -->|"已达标"| G["完成"]
    F -->|"还可补证"| B
    C -->|"等待用户"| H["暂停并保存待办"]
```

本章练习中，Go 循环从 0 计数，`i <= 3` 会经过 0、1、2、3 四次。模型看到的 `verify` 结果由受限工具根据样例实际运行得出。模型的答复可以解释结果，运行时再依据结构化观测记录验收状态。

| 模型步骤 | 提议 | 运行时写入的反馈 |
| --- | --- | --- |
| S1 | `c1`，执行重试检查 | 修复前版本 0，持续失败时调用 4 次 |
| S2 | `c2`，查看重试条件 | 版本 0，循环条件为 `i <= maxAttempts` |
| S3 | `c3`，应用预置的边界修改 | 版本 1，已换成严格小于 |
| S4 | `c4`，重新执行重试检查 | 版本 1，持续失败调用 3 次，第二次成功调用 2 次，第三次成功调用 3 次 |
| S5 | 提议结束 | 当前版本为 1，S4 验收证据有效，运行时记录成功 |

## 04 核心数据模型

### 2.2 Message 与 Conversation

`Message` 表示带角色和内容的交流单元。用户消息表达任务，助手消息报告进展或解释结果。工具调用及工具结果可以表现为独立的结构化项目。适配器负责把内部记录转换为所用模型协议的消息或项目。

`Conversation` 是按顺序组成的交互历史。本章以完整历史作为最小输入。随着历史增长，可以通过 Context Builder 挑选与当前任务相关的记录，再转换为模型输入。裁剪时需要维护调用和结果的关联，例如保留某次测试结果时，要同时保留解释该结果所需的工具请求与版本信息。

### 2.3 Session、Turn、Step、Item

| 层级 | 本章含义 | 案例 |
| --- | --- | --- |
| Session | 可跨多次用户交互保留的会话容器 | 同一个项目的修复会话 |
| Turn | 从用户提交任务到运行时交还控制的一次交互 | 「修复 worker 重试次数」到修复报告 |
| Step | 本章定义为一次模型请求，以及其输出的处理和工具反馈 | S4 产生检查请求并记录结果 |
| Item | 可独立标识或记录的交互单元 | 用户消息、工具调用、工具结果、最终消息 |

不同产品的命名和边界可能有差异。对日志而言，`session_id`、`turn_id`、`step_index` 和 `item_id` 可以帮助定位事件。`call_id` 用于配对工具调用和结果，有些供应商的协议同时提供输出项目 ID 和工具调用 ID，适配器应分别保留含义。

## 05 技术实现方案

### 2.4 模型请求与响应处理

把任务、指令、对话记录、可用工具描述和本轮输出预算交给 Model Adapter。适配器处理供应商协议，再把结果归一成工具调用、普通答复、完成提议或失败。运行时检查响应形状、工具名和参数，并在调度时应用当前授权。模型输出了可解析的 JSON，仍需要做业务校验。

模型请求失败时记录失败类型和剩余预算。对限流或暂时性连接错误，可以在预算内使用有限退避。若上一轮已分发工具，需要先核对工具结果，再决定是否重试模型请求。重发模型请求和重跑工具调用是两个操作。

### 2.5 Streaming Response 解析

| 收到的事件 | 处理方式 |
| --- | --- |
| 文本增量 | 更新界面，最终按响应边界整理为助手消息 |
| 工具参数增量 | 按响应中的输出项目 ID 聚合，等待完整参数 |
| 工具参数与调用完成 | 解析完整参数，保留协议要求的调用 ID，然后做参数和权限检查 |
| 响应失败或提前断开 | 把未提交的调用视为不完整，保留错误信息 |
| 响应完成 | 提交本轮已完整的输出，进入下一阶段 |

下面以 Responses API 的事件语义追踪一次 `workspace.verify` 调用。示例省略了与这次调用无关的字段。适配器在整条响应成功结束后才提交调用，Python 练习则直接接收适配器应产出的完整 `Call`。参见 [Responses streaming events](https://developers.openai.com/api/reference/resources/responses/streaming-events)。

| 顺序 | 事件或动作 | 适配器与运行时如何处理 |
| --- | --- | --- |
| 1 | `response.output_item.added`，函数名为 `workspace`，项目 ID 为 `fc_verify_1`，调用 ID 为 `call_verify_1` | 建立参数缓冲。`item_id` 用于归集这个响应里的分片，`call_id` 用于配对后续工具结果 |
| 2 | 两个 `response.function_call_arguments.delta` 都属于 `fc_verify_1`，数据依次为 `{"action":` 和 `"verify"}` | 将两段拼成 `{"action":"verify"}`。此时尚未执行工具 |
| 3 | `response.function_call_arguments.done` 提供完整参数，随后 `response.output_item.done` 确认最终调用项 | 保留最终调用项及其 ID。校验参数能解析，操作名符合工具定义 |
| 4 | `response.completed` | 把调用交给运行时。运行时检查预算、授权和重复 ID，登记 `call_verify_1` 后执行检查 |
| 5 | 工具返回版本 0，持续失败用例实际执行 4 次 | 记录 `ok=true`、`passed=false`。为 `call_verify_1` 生成 `function_call_output` |
| 6 | 发起下一轮模型请求 | 保留此前上下文，把完整调用和调用结果一并提供。模型据此可以请求查看循环边界 |

如果在第 2 步断流，丢弃不完整参数。如果第 3 步已经收到完整调用，但在第 4 步前断流，这个适配器仍不会调度。若实现允许提前调度，则需要把已执行或结果未知的操作留在运行记录里，恢复时先核对，再决定是否重试。

这里采用由客户端携带历史的方式。下面是下一轮 `input` 中承接工具反馈的两个项目。`output` 是序列化后的字符串。

```json
[
  {
    "type": "function_call",
    "id": "fc_verify_1",
    "call_id": "call_verify_1",
    "name": "workspace",
    "arguments": "{\"action\":\"verify\"}"
  },
  {
    "type": "function_call_output",
    "call_id": "call_verify_1",
    "output": "{\"revision\":0,\"ok\":true,\"passed\":false,\"expected_attempts\":3,\"actual_attempts\":4}"
  }
]
```

### 2.6 Tool Call 与 Tool Result 关联

在执行前登记 `call_id`，在返回时用同一 ID 记录结果。参数无效、权限拒绝、执行失败也应有相应结果，便于模型决定是否纠正参数或改走其他路径。已经登记过的调用 ID 遇到重放时，应复用确定的结果或拒绝重复执行。若执行状态未知，先查环境或操作记录。

工具的执行结果可以包含两层信息。例如 `verify` 正常运行说明工具执行成功，而报告发现 `attempts=4` 表示业务验收未通过。这两个状态在本章样例里分别记为 `ok` 和 `passed`。

### 2.7 串行与并行工具执行

本章按读条件、应用修改、复测的依赖关系串行执行。读取两个互不依赖的固定文件，或针对同一只读快照执行互不影响的检查，可以按限额并发。修改工作区与读取修改结果之间需要等待，两个写操作也要按资源边界串行或隔离。

接到一批调用时，先根据依赖和资源冲突调度。等该批可执行调用都有结果，再按调用 ID 和协议要求的顺序组成下一轮输入。完成先后顺序可以单独记录，用于追踪性能和取消。

### 2.8 工具执行结果反馈

给模型的反馈要具体到下一步可用。例如「持续失败用例期望 3 次，实际 4 次，版本 0」可以指向边界检查。「测试运行失败」还要区分断言失败和测试进程无法启动，两者分别指向业务修复和环境排查。较长输出可单独存放，模型输入保留必要字段、精简摘要和证据引用。结果来自环境，内部权限规则仍适用。

## 06 产品与源码分析

下表采用官方工程文章和官方架构说明。本章没有固定版本跑源码调用链，产品实现层面的结论以选定版本的实读和运行记录为准。

| 产品 | 公开材料展示的执行路径 | 固定版本后如何核对 | 依据 |
| --- | --- | --- | --- |
| Codex | 工程文章展示模型生成工具请求，CLI 执行并把工具结果加入下一轮模型输入。文章也区分了供界面显示的流事件和供后续请求使用的项目 | 发起「读取重试逻辑」的任务，关联一次工具请求、结果和后续模型请求。再观察主动取消时 UI 和运行时如何交还控制 | [Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/) |
| DeepSeek Harness（dsh） | 仓库架构说明把模型适配器、工具注册、会话日志和 Agent Loop 都作为 Cordis 插件组合 | 固定本地版本、tag 或 commit 与实际 profile，从 Headless 入口追踪 Loop 使用的模型服务、工具调度和会话记录。用成功与拒绝的工具调用各走一遍 | [DeepSeek Harness Architecture](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.md) |

## 07 工程设计

V0.1 只需一个 Model Adapter 接口、一个 Agent Loop、一个受限的 `workspace` 工具和一项完成检查。原型把会话记录存在内存，用单调递增的版本号关联编辑和验证。切到实际仓库后，可以把版本号替换为隔离工作区快照的标识，或跟踪受测文件和测试输入的版本。

| 接口 | 输入 | 输出 |
| --- | --- | --- |
| `model(history)` | 已记录的任务、提议和观察 | `Call` 或 `Finish` |
| `workspace.execute(call)` | 已登记的调用及固定操作名 | 带调用 ID 和当前版本的 `Observation` |
| `completion_check` | 当前版本、结构化验证结果 | 是否有足够证据报告完成 |
| `run(...)` | 任务配置、模型函数、步数和中断信号 | 运行状态、退出原因、最终报告和完整执行记录 |

### 2.9 循环终止条件

验收满足时以 `succeeded` 结束。模型的 `Finish.summary` 作为提议留在执行记录中。运行时根据终态和证据生成面向用户的报告，避免把模型的提议直接当成结论。模型提议完成而证据缺失时，可以把缺失项作为新的反馈。有外部输入依赖时进入 `waiting_for_input`，由用户确认后再推进。模型错误、协议冲突和预算耗尽等终止原因应分别记录。用户主动取消则返回 `cancelled`，保留已经执行的操作和已知证据。

### 2.11 执行预算控制

| 预算 | 扣减时机 | 用途 |
| --- | --- | --- |
| 模型步数 | 发起一次推理时 | 约束 Agent Loop 的总轮次 |
| 工具调用数 | 调用分发前 | 约束批量调用或高代价工具 |
| 时间 | 按整体 deadline 计算 | 限制模型推理、工具执行与等待的合计用时 |
| Token 或费用 | 请求前检查额度，响应后按实际用量记账 | 避免长历史和重复推理持续抬升成本 |

原型检查步数及步骤边界处的时间。真正接入远程模型和外部进程时，把剩余超时向下传递，取消或收尾后的进程状态也要纳入记录。每次重试都消费同一份剩余预算。

### 2.12 执行过程中用户介入

- **补充要求**。例如「只改 worker 文件」。在安全边界将新指令写入会话，用最新的约束构建下一轮输入。已经运行的动作要保留记录，待执行的调用需要重新校验。
- **授权审批**。需要额外授权时暂停，记录待批准的动作、范围和版本。恢复时重新检查参数和授权范围，再决定是否执行。
- **取消**。取消信号先阻止继续调度，再发给当前模型请求或工具。请求被中断时可能表现为连接异常。运行时在归类异常前先读取消信号，再检查整体截止时间，最后才把剩余情形归为请求失败。已经发生的变更可以照实汇报。如果工具结果未知，恢复前核对环境。

## 08 异常与边界

### 2.10 无限循环与重复执行检测

| 问题 | 判定方式 | 处理 |
| --- | --- | --- |
| 同一个调用重放 | 同一运行中出现相同 `call_id` | 已有明确结果时可复用。示例选择报协议错误，避免二次执行 |
| 模型反复做同一件事 | 调用 ID 在变化，但工具、规范化参数、版本和结果长期一致 | 计数连续无进展轮次，引入新的核验条件或按阈值退出 |
| 工具超时，结果未知 | 已登记调用，缺少可靠的终态 | 检查工作区或工具侧记录，再决定补记或重试 |
| 验收证据过期 | 最后一次编辑后的版本与测试记录不一致 | 清除完成资格，对当前版本复测 |
| 响应被截断 | 流提前结束，缺少完整调用 | 记录模型响应错误，丢弃不完整提议 |

示例连续三次收到等价的工具观测时，以 `no progress` 结束。它比较动作、工作区版本和结果，跳过每次都变化的调用 ID。当前预置动作没有额外参数，扩展工具后应将规范化参数也纳入比较。同一种 `verify` 调用在版本 0 和版本 1 分别发生是预期行为。交替重复的动作仍受总步数约束。生产系统可再结合 `operation_id` 或幂等键保护恢复时的副作用。

## 09 实践任务

前三个检查点跑通后，再把运行时保护加到主线。先在分发处限制编辑权限，再检查步数、截止时间与取消，最后区分重复调用和反复无进展。完整实现把这些判断放在同一个循环里，可用第 10 节的验收表逐项核对。

将下方完整示例另存为 `mini_harness.py`，运行 `python3 mini_harness.py --trace`。后续章节使用这里的 `Call`、`Observation`、`Finish` 和 `run` 接口。第 04 章通过 `workspace_factory` 接入工作区变体，再通过 `completion_validator` 增加规划的验收条件。[14 的毕业实验](../04-special-topics/14-coding-agent-engineering.md#毕业实验) 会在真实 Go 仓库里检查同样的重试行为。

```python
from dataclasses import dataclass
import sys
from time import monotonic


@dataclass(frozen=True)
class Call:
    id: str
    action: str


@dataclass(frozen=True)
class Finish:
    summary: str
    failure_reason: str | None = None


@dataclass(frozen=True)
class Observation:
    call_id: str
    revision: int
    ok: bool
    detail: str
    checks: tuple = ()
    passed: bool = False


@dataclass(frozen=True)
class RunResult:
    status: str
    reason: str
    report: str
    history: tuple


class Workspace:
    def __init__(self, allow_edit):
        self.allow_edit = allow_edit
        self.revision = 0
        self.inclusive_bound = True

    def run_worker(self, succeeds_on):
        limit = 4 if self.inclusive_bound else 3
        for attempt in range(1, limit + 1):
            if attempt == succeeds_on:
                return attempt, True
        return limit, False

    def execute(self, call):
        if call.action == "inspect":
            operator = "<=" if self.inclusive_bound else "<"
            detail = f"i {operator} maxAttempts; maxAttempts=3"
            return Observation(call.id, self.revision, True, detail)

        if call.action == "edit":
            if not self.allow_edit:
                return Observation(call.id, self.revision, False, "edit denied")
            if self.inclusive_bound:
                self.inclusive_bound = False
                self.revision += 1
            return Observation(call.id, self.revision, True, "bound is now strict")

        if call.action == "verify":
            checks = (
                self.run_worker(None),
                self.run_worker(2),
                self.run_worker(3),
            )
            passed = checks == ((3, False), (2, True), (3, True))
            return Observation(
                call.id, self.revision, True, "retry checks", checks, passed
            )

        return Observation(call.id, self.revision, False, "unknown workspace action")


def fake_model(history):
    previous = history[-1]

    if previous == "Verification required for the current revision.":
        return Finish("verification unavailable")
    if isinstance(previous, str):
        return Call("c1", "verify")
    if not previous.ok:
        return Finish(previous.detail)
    if previous.call_id == "c1":
        if previous.checks[0] == (4, False):
            return Call("c2", "inspect")
        return Finish("baseline did not reproduce four attempts")
    if previous.call_id == "c2" and "<=" in previous.detail:
        return Call("c3", "edit")
    if previous.call_id == "c3":
        return Call("c4", "verify")
    return Finish("inspected retry boundary and checked outcomes")


def completion_check(observation, revision):
    return (
        observation is not None
        and observation.ok
        and observation.passed
        and observation.revision == revision
    )


def run(
    model, *, allow_edit=True, max_steps=6, timeout=2.0, cancelled=lambda: False,
    workspace_factory=Workspace, completion_validator=completion_check,
):
    workspace = workspace_factory(allow_edit)
    history = ["Fix the worker to allow at most three total attempts."]
    deadline = monotonic() + timeout
    seen_call_ids = set()
    evidence = None
    previous_outcome = None
    same_outcome_count = 0

    def result(status, reason):
        if status == "succeeded":
            report = (
                f"succeeded: retry checks passed at revision {workspace.revision}. "
                "Persistent failure stops after three attempts; "
                "success on attempt two or three stops immediately."
            )
        else:
            report = f"{status}: {reason}; workspace revision {workspace.revision}."
        return RunResult(status, reason, report, tuple(history))

    def interrupted_result():
        if cancelled():
            return result("cancelled", "user requested cancellation")
        if monotonic() >= deadline:
            return result("failed", "deadline")
        return None

    for _ in range(max_steps):
        interruption = interrupted_result()
        if interruption:
            return interruption

        try:
            proposal = model(tuple(history))
        except (TimeoutError, ConnectionError) as error:
            interruption = interrupted_result()
            if interruption:
                return interruption
            return result("failed", f"model request failed: {type(error).__name__}")
        interruption = interrupted_result()
        if interruption:
            return interruption
        history.append(proposal)

        if isinstance(proposal, Finish):
            if proposal.failure_reason is not None:
                return result("failed", proposal.failure_reason)
            if completion_validator(evidence, workspace.revision):
                return result("succeeded", "verified current revision")
            if history[-2] == "Verification required for the current revision.":
                return result("failed", "verification missing")
            history.append("Verification required for the current revision.")
            continue

        if not isinstance(proposal, Call) or not proposal.id:
            return result("failed", "invalid model response")
        if proposal.id in seen_call_ids:
            return result("failed", "duplicate call id")
        seen_call_ids.add(proposal.id)

        observed = workspace.execute(proposal)
        history.append(observed)
        if proposal.action == "verify":
            evidence = observed

        interruption = interrupted_result()
        if interruption:
            return interruption

        outcome = (
            proposal.action, observed.revision, observed.ok, observed.detail,
            observed.checks, observed.passed,
        )
        same_outcome_count = same_outcome_count + 1 if outcome == previous_outcome else 1
        previous_outcome = outcome
        if same_outcome_count >= 3:
            return result("failed", "no progress")

    return result("failed", "step budget exhausted")


if __name__ == "__main__":
    outcome = run(fake_model)
    if "--trace" in sys.argv[1:]:
        print("Execution trace:")
        for item in outcome.history:
            print(item)
        print("Final report:")
    print(outcome.report)
    sys.exit(0 if outcome.status == "succeeded" else 1)
```

在 `--trace` 输出里，第一次 `verify` 应得到 `((4, False), (2, True), (3, True))`，修复后的 `verify` 应得到 `((3, False), (2, True), (3, True))`。最终报告应以 `succeeded: retry checks passed at revision 1.` 开头。这里的三个检查用来证明练习状态正确。接入真实仓库后，还要运行实际 Go 用例和包级测试。

## 10 评测与验证

用假模型把输入和提议固定下来，先验证 Harness 的行为。接真实模型后，再用同一初始版本重复运行，记录通过率、误报成功次数、模型步数、工具调用数和耗时。

| 实验 | 如何触发 | 通过条件 |
| --- | --- | --- |
| 正常修复 | 调用 `run(fake_model)` | 修复前持续失败 4 次。修复后分别通过持续失败、第二次成功和第三次成功三种情况 |
| 提前声称完成 | 模型始终返回 `Finish` | 运行失败，记录缺少当前版本的验收结果 |
| 完成提议与证据冲突 | 编辑并验证通过后，让模型返回 `Finish("还需要授权，任务未完成")` | 状态和最终报告均显示修复已验证。模型原文可在执行记录中找到 |
| 只读执行 | `run(fake_model, allow_edit=False)` | 工具拒绝编辑，版本仍为 0 |
| 调用重复 | 模型连续返回同一个 `Call ID` | 只执行一次工具，第二次返回协议错误 |
| 无进展循环 | 模型连续返回 `Call("c1", "inspect")`、`Call("c2", "inspect")`、`Call("c3", "inspect")` | 三次读取均得到版本 0 和同一条件，在第 3 步报告 `no progress`。正常修复中的两次 `verify` 仍按各自版本记录 |
| 步数不足 | `run(fake_model, max_steps=4)` | 保留四次观测，记录步数用完 |
| 用户取消 | 使信号在编辑之后、下一轮模型提议产生时置位 | 已有编辑如实留在历史中，后续验证不执行 |
| 取消与连接异常同时出现 | 模型请求内部先置位取消信号，再抛出 `ConnectionError` | 状态和最终报告均为 `cancelled`。另测一次只有连接异常时返回 `failed` |
| 测试早于编辑 | 给 `completion_check` 传入已通过的旧版本结果和新的版本号 | 当前版本的验收返回 `False` |

主动做一次反例实验：把 `run_worker` 改成成功以后仍继续调用，确认「第二次成功且总调用数为 2」这条断言能抓住回归。处理失败样例时，也要确认 `ok=True, passed=False` 能回到模型输入。

## 11 面试题与追问

| 问题 | 答题要点 | 追问 |
| --- | --- | --- |
| 一个 Turn 为什么可以有多个 Step？ | 工具反馈可能改变后续决策，一次用户请求可以触发多轮模型推理 | 下一轮应该看到哪些记录？ |
| 为什么工具参数流到一半就不能执行？ | 要等调用完整并检查参数和授权。中途断流会留下不完整提议 | 如果工具已运行后流才断，如何确认副作用？ |
| 模型要求同时运行三个工具，怎么决定并行？ | 判断数据依赖、写入范围和资源冲突，限制并发并保留调用配对 | 两个检查都读工作区，但同时有修改请求怎么办？ |
| 怎么区分重试与死循环？ | 用调用 ID 保护执行重放，再用版本、结果和新证据评估进展 | 如何避免把修改后的正常复测当成重复？ |
| 用户取消后如何处理已改的文件？ | 停止新动作并保留环境变更记录，恢复前核对实际状态 | 什么时候可以恢复原运行，什么时候应该开启新一轮？ |

## 12 参考资料与后续学习

- 模型请求、工具反馈和流事件的整体路径。[OpenAI · Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/)
- 完整响应与增量事件的字段契约。[OpenAI · Responses streaming events](https://developers.openai.com/api/reference/resources/responses/streaming-events)
- 插件如何组织模型、工具、会话日志与执行循环。[DeepSeek Harness Architecture](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.md)

能用假模型跑通本章，再进入 [04 Planning 与决策系统](../agent-engineering-knowledge-system.md#04-planning-与决策系统)，讨论模型为什么选择某一步。需要接入更一般的工具时看 [03 Tool Engineering 与 MCP](../agent-engineering-knowledge-system.md#03-tool-engineering-与-mcp)，需要把会话暂停和恢复变成独立能力时看 [09 Agent Runtime 与任务生命周期](../agent-engineering-knowledge-system.md#09-agent-runtime-与任务生命周期)。
