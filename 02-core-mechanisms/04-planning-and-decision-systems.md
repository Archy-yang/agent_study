# 04 Planning 与决策系统

[Agent Engineering Knowledge System V1.0 · 总纲](../agent-engineering-knowledge-system.md#04-planning-与决策系统) · [01 Agent 基础理论](../01-first-agent/01-agent-fundamentals.md) · [02 Agent Loop](../01-first-agent/02-agent-loop.md)

本章继续修复 Go 队列 worker。「一次任务最多执行 3 次，包含首次执行。持续失败时现在会执行 4 次。请修复并验证。」我们保留上一章的边界错误作为基线，再加入一个变体：循环已经是严格小于，真正导致四次执行的是有效配置把总尝试次数设成了 4。

两种情况的外部症状一样。Agent 要先规划怎样区分它们，拿到证据后决定修改哪一处，再由 Harness 核验操作和完成条件。

## 接续实验

用 02 的 `mini_harness.py` 接着写。在 [实践任务](#09-实践任务) 中先手推一次重规划，再实现两个 worker 变体，让 Planner 根据 `inspect` 的结果选择修复位置。完成后运行 `python3 planning_worker.py`，再运行本章给出的 6 项验收测试。

对照 [02 的首次运行](../01-first-agent/02-agent-loop.md#从一轮循环开始) 看两条结果。`boundary` 复现第 02 章的循环错误，沿 V1 修复。`config` 在调用 `c2` 时发现边界已经正确，于是用 V2 检查并修复配置。验收还会覆盖权限拒绝、定位证据版本不一致、写前版本变化和修改后验证失败。

两章使用同一份 Harness，可以独立运行。接下来可以沿 [学习路线](../README.md#学习路线) 扩展工具和评测，也可以直接做 [14 毕业实验](../04-special-topics/14-coding-agent-engineering.md#毕业实验)，把相同的重试验收条件带进真实 Go 仓库。

## 01 概念与定义

### 4.1 用户意图识别

「看看为什么多执行一次」要求分析和解释。「修复并验证」要求交付变更和验证结果。如果用户只要求给方案，Agent 可以读代码并解释应如何验证，变更留待授权执行。这里的意图判断会改变交付物和允许的行动。

「重试 3 次」有歧义，可能指首次执行之后再试 3 次，也可能指总共执行 3 次。先用用户原话、配置说明和已有测试交叉验证。仍有冲突且会影响兼容性时，记录冲突并请用户决定。本案例已经明确包含首次执行。

### 4.2 目标理解与约束提取

| 字段 | 案例中的含义 |
| --- | --- |
| 目标 | 持续失败时，任务总共最多执行 3 次 |
| 必须保持的行为 | 第二次成功时立即返回，第三次成功仍可返回成功 |
| 允许的修改 | 只修改授权范围内且经证据确认的重试逻辑或配置 |
| 待验证的假设 | 循环上界错了一位，或运行时加载了总尝试次数为 4 的配置 |
| 完成证据 | 定向用例、包级回归和变更范围检查均基于最终版本 |

目标和权限应进入运行时的任务契约，假设进入计划。重规划可以替换假设、步骤和依赖，扩大授权或变更目标需要有新的用户输入或既定授权。

## 02 产生背景

02 的 Agent Loop 已能执行模型提议并反馈结果。加入计划后，Harness 可以记录为什么要做这一步、哪些步骤依赖它、验收还缺什么。这样即使第一次怀疑错了，也能保留已经核实的证据，更新后续工作。

本案可以先定下「复现 → 定位 → 修改 → 验证」，再决定定位和修改采用哪条路线。针对固定且熟悉的修复，一张四项任务表就够用。只有分支依赖、交接或并行执行成为实际需求时，才需要把计划建成更完整的数据结构。

## 03 基础原理

### 4.3 任务拆解

以能验证的中间结果拆步骤。一个任务步骤可以对应多轮模型调用和多个工具动作。

| 步骤 | 目标 | 完成证据 |
| --- | --- | --- |
| 复现 | 确认错误能在受控样例中出现 | 持续失败时记录 4 次，其他两个成功用例单独记录 |
| 定位 | 区分循环边界和有效配置 | 实际循环条件与加载后的配置值 |
| 修改 | 修正确认的原因 | 变更记录指向授权对象，有新的工作区版本 |
| 验证 | 确认修改满足要求 | 当前版本的验证结果和变更范围记录 |

### 4.4 动态规划与静态规划

| 方式 | 谁决定后续步骤 | 案例与取舍 |
| --- | --- | --- |
| 静态计划 | 运行前确定顺序和已知分支 | 如果故障来源都已知，可以按检查表定位。行为可预测，新增故障类型需要更新检查表 |
| 动态计划 | 基于新证据替换、插入或调整后续步骤 | 发现循环边界正常，暂停原先拟议的代码修改，插入有效配置检查。需要记录触发原因及限制变更范围 |
| 混合计划 | 程序保留关键阶段和必经检查，Planner 选择实现路径 | 本章固定复现和验收，允许在边界与配置方案间切换 |

在更开放的任务中，Planner 可以由模型生成候选计划。程序仍可固定验收门槛、依赖规则和允许的动作。有关预先编排与动态决策的架构区别，见 [Building effective AI agents](https://www.anthropic.com/research/building-effective-agents)。

## 04 核心数据模型

### 4.6 Task List 与 Todo List

Todo List 可以用来向用户展示进度，例如「已复现，正在核对配置」。当系统要根据计划调度工具时，Task List 还需要可验证的字段。

| 字段 | 用途 |
| --- | --- |
| `goal_id`、`plan_version` | 关联同一目标的不同计划版本 |
| `step_id`、`depends_on` | 标识步骤和前置依赖 |
| `status` | 例如 `pending`、`running`、`done`、`blocked`、`superseded` |
| `expected_evidence`、`evidence_ref` | 表达完成条件，关联真实工具结果及版本 |
| `change_reason` | 记录为何跳过、插入或替换步骤 |

实践只维护顺序队列、已完成步骤及计划版本。旧计划中的「修改循环边界」被替换后，应保留为何撤下的记录。旧步骤完成过也不等于它的证据永远有效，尤其当工作区或输入发生变化时。

### 4.7 任务依赖关系与 DAG

依赖边表示后续动作需要前置结果。若循环检查与有效配置检查访问同一个只读快照，两者可独立完成，再合并证据选择修改目标。验证依赖修改后的版本，不能和对应写操作同时运行。

```mermaid
flowchart TD
    A["复现错误"] --> B["读循环条件"]
    A --> C["读有效配置"]
    B --> D["判断原因"]
    C --> D
    D --> E["修改授权目标"]
    E --> F["验证当前版本"]
```

这是定位阶段的依赖图。为了省一次检查，也可以先读循环，只有循环符合预期时再加入配置步骤。本章代码使用后一种策略。接收模型生成的 DAG 时，运行时要拒绝未知依赖、重复步骤 ID 和环，并根据资源冲突限制并行。

## 05 技术实现方案

### 4.5 Planning Mode

Planning Mode 可以把「阅读、澄清、提出方案」做成与执行分离的阶段。这个阶段展示假设、预计修改范围、验证命令和需要用户决定的事项。切换到执行阶段后，工具仍按当前权限校验。即使计划里写了修改某个文件，这段计划也不会给工具增加权限。

还可以在普通执行模式中维护内部计划，让 Loop 用它跟踪进度。用户不一定要先看到一份方案。决定是否进入规划模式，主要看任务是否有必须前置澄清的范围、接口或风险。

### 4.8 行动选择与工具路由

| 当前情况 | Planner 的提议 | Harness 的检查 |
| --- | --- | --- |
| 尚无运行证据 | 选择 `verify` 复现 | 只运行登记过的检查 |
| 发现 4 次，原因未明 | 选择 `inspect` 查看循环 | 返回真实工作区版本和循环信息 |
| 循环正确，尚缺配置证据 | 选择 `inspect_config` | 只读取有效配置样例 |
| 某个原因得到证实 | 选择对应的 `edit` 或 `edit_config` | 检查授权、动作类型和当前工作区 |
| 刚完成修改 | 重新执行 `verify` | 让结果对应修改后的版本 |

Planner 可以用固定规则、一个模型调用或两者组合来决策。适配器暴露结构化动作，不需要让模型自行拼接任意命令。工具注册、权限校验和执行始终由 Harness 控制。

### 4.9 执行结果判断

| 观察 | 判断 | 下一步 |
| --- | --- | --- |
| `verify` 正常返回，持续失败执行 4 次 | 检查执行成功，任务仍需修复 | 进入定位 |
| `inspect` 显示严格小于 | 循环上界假设缺少支持 | 查有效配置 |
| `inspect_config` 显示总尝试次数为 4 | 得到配置方向的证据 | 尝试授权范围内的配置修改 |
| 工具拒绝修改 | 缺少本次操作许可 | 记录阻塞，保留证据 |
| 测试启动失败 | 未得到业务结论 | 判断环境是否可恢复 |
| 检查通过但版本已变 | 证据过期 | 对当前版本再验证 |

### 4.10 Replanning

重规划时，把四项信息写清楚：触发它的观测、失效的假设、保留的证据、替换的后续步骤。

| 计划版本 | 新证据或变化 | 保留 | 后续动作 |
| --- | --- | --- | --- |
| V1 | 基于持续失败时 4 次，优先排查边界 | 复现结果 | 检查循环 → 条件满足时改边界 → 验证 |
| V2 | 循环已经使用严格小于 | 复现和循环检查记录 | 查有效配置 → 若配置为 4，改配置 → 验证 |

如果配置也符合 3 次要求，当前计划不能解释复现结果。实际系统可继续调查重投和配置加载链路。练习工具只涵盖这两个原因，遇到第三种情况就应报告证据不足。重规划消耗同一次运行的预算，可以限制次数并禁止在证据没变时来回切换。

**修改后验证失败的决策轨迹**

| 步骤 | 观测 | 决策 |
| --- | --- | --- |
| V2 定位 | 版本 0 的配置为 4，循环边界正确 | 按版本 0 的配置证据提交 `edit_config` |
| 应用修改 | 版本 1 的配置变为 3 | 在版本 1 运行三个重试检查 |
| 验证失败 | 测试正常执行，第二次成功用例期望 `(2, True)`，实际是 `(3, True)` | 次数上限和提前退出是两个行为。保留配置修改与失败证据，下一次定位应检查成功分支为何没有及时返回 |
| 本次退出 | 练习工具只支持边界和配置修改，缺少确认和修复成功分支的操作 | 最终报告 `post-edit checks did not pass`。实际项目可把「检查成功分支 → 授权修改 → 重跑三个检查」加入后续计划 |

### 4.11 Reflection 与错误修正

Reflection 是重新检查已有判断的过程，Replanning 是将检查结果落实到后续步骤的变更。例如看到 `i < maxAttempts` 后，复盘「我把 4 次执行归因于循环上界，这个归因尚不成立」。重规划则实际撤下边界修改，增加读取有效配置。记录可验证的判断摘要和依据已经足够。格式错误这类局部问题可以修正后继续当前步骤，没必要每次都重写计划。

同一条 `c2` 观测是「循环已经使用严格小于」。用它对照几种决策方式。

| 决策方式 | 如何处理同一条观测 |
| --- | --- |
| 固定分支工作流 | 预先规定「循环正确就查配置」，执行时进入对应分支。 |
| [ReAct](../01-first-agent/01-agent-fundamentals.md#17-react) | 根据刚收到的观测选择下一步 `inspect_config`，拿到结果再决定接下来做什么。 |
| Plan-and-Execute 中的重规划 | 把剩余计划里的 `edit → verify` 替换成「查配置 → 条件满足时改配置 → 验证」，升到 V2，并记录触发调用 `c2`。 |
| Reflection | 回看「多尝试一次就是循环边界有误」这个归因，指出 `c2` 推翻了它，并留下待验证的配置假设。 |

四种方式在这个例子里都可能导向读配置。区别在于分支何时确定、是否维护可修订的后续计划，以及是否显式复核先前的判断。一个 Planner 也可以先复盘再改计划，并在执行每一步时根据工具反馈决定下一次调用。

## 06 产品与源码分析

这里只记录官方资料描述的用户入口和行为。调研源码时固定版本、配置和会话模式，再追踪计划展示、工具授权和执行状态如何衔接。

| 产品 | 官方资料中的规划入口 | 可复测的问题 | 依据 |
| --- | --- | --- | --- |
| Claude Code | Plan Mode 可以先阅读代码并提出计划，供用户查看后再执行 | 用同一 worker 任务分别提出「只给计划」与「执行修复」，观察何时产生编辑操作 | [Claude Code common workflows](https://code.claude.com/docs/en/common-workflows#plan-before-editing) |
| OpenCode | 官方文档列出内置 `plan` Agent，说明它用于探索和规划，普通项目文件编辑受限，Shell 也受权限控制 | 固定版本和配置，核验切换 Agent 后普通工作区文件、计划文件和 Shell 的授权差异 | [OpenCode Agents](https://opencode.ai/docs/agents/) |
| Codex | 官方文章描述原生 Plan Mode 并给出 `/plan` 入口，适合在修改前确认分解后的步骤 | 观察打开规划模式与普通任务中维护计划时，用户看到的交互和工具执行时机 | [Run long horizon tasks with Codex](https://developers.openai.com/blog/run-long-horizon-tasks-with-codex) |

## 07 工程设计

Planner 读取 02 的 `history`，用新观测更新计划后返回下一次 `Call` 或提出 `Finish`。它可以作为 `model(history)` 的实现插入现有 Agent Loop。Loop 继续负责工具调度、去重、预算、取消和最终验证。真实模型可以提出候选计划，示例先用规则 Planner 验证这个接口和两条路径。

这个练习用一个工作区版本标识整份快照。Planner 先记下复现结果的版本，再要求循环检查和有效配置检查都来自该版本。若 `c2` 在版本 0 确认循环正确，`c3` 却在版本 1 读到配置为 4，版本 0 的循环条件已经不能作为版本 1 修改配置的依据。示例会在写入前停止并报告版本变化。继续调查时，应先在新版本重新复现，再核对定位证据。

当定位证据来自同一个版本时，Planner 用这个共同版本填写写调用的 `expected_revision`。通过写权限检查后，执行器仍要在写入前比较它与当前版本。如果版本已变，拒绝本次写入并返回当前版本。对于真实仓库或配置服务，版本比较和写入应处于同一个加锁临界区，或使用存储提供的条件更新。修改后的验证则应使用新版本的证据。

```mermaid
flowchart TD
    A["目标和约束"] --> B["Planner 读取新证据"]
    E["工具反馈"] --> B
    B --> C["提议动作或结束"]
    C --> D["Harness 校验并执行"]
    D --> E
    D -->|"结束提议"| F["核对当前版本的验收证据"]
```

### 4.12 Stop Decision 与任务完成判断

Planner 提出停止，可能是准备交付，也可能是权限不足或现有证据无法解释故障。任务状态由 Harness 判定。`succeeded` 要求当前版本的独立验收证据。练习在普通完成提议之外增加一个可选的 `failure_reason` 字段，由规则 Planner 根据工具结果填入。Harness 已收到明确失败原因时，用它生成最终报告。普通完成提议仍走独立验收，用户取消和预算用尽仍由 Loop 处理。

### 4.13 模型决策与程序化决策的边界

| 事项 | 可交给模型或 Planner | 由程序保证 |
| --- | --- | --- |
| 理解目标 | 提取用户意图、提出假设 | 按当前授权应用任务约束 |
| 拆解计划 | 提出步骤和依赖，说明重规划原因 | 检查依赖结构和动作是否可执行 |
| 选择动作 | 建议读循环还是先查配置 | 校验工具、参数、权限和预算 |
| 成功判断 | 汇报证据，发出结束提议 | 检查验收项、工作区版本和最终状态 |
| 范围变化 | 建议扩大排查范围或请求批准 | 获得授权后才能扩大实际执行范围 |

## 08 异常与边界

| 场景 | 怎么处理 |
| --- | --- |
| 同一轮产生两个互斥的修改动作 | 暂停写入，先用只读检查收集能区分原因的证据 |
| 定位证据来自不同快照 | Planner 停在定位阶段。在当前版本重新复现和检查，再决定是否写入 |
| 定位证据一致，但拟写入前快照又变了 | 执行器拒绝旧版本写入。重新读取受影响的输入，再校验尚未执行的步骤 |
| 权限拒绝 | 保存拒绝结果，说明需要什么授权，避免换工具继续同一动作 |
| 已完成修改，验证失败 | 保留已做变更和失败结果，针对具体失败用例决定补查或回退 |
| 重规划没有带来新证据 | 同一运行保留步数、时间和无进展限制，避免计划反复切换 |
| 测试通过但关键用例未执行 | 仍缺验收证据。检查实际运行的用例和版本 |

## 09 实践任务

### 先手推一轮重规划

假设原定计划是「复现 → 检查循环 → 条件满足时改循环 → 验证」。现在收到两条结果：

- `c1` 的 `verify` 在工作区版本 0 复现了持续失败时执行 4 次。
- `c2` 的 `inspect` 在同一版本读到 `i < maxAttempts`。

先在纸上写出四项：失效的假设、应保留的证据、要撤下和插入的步骤、允许写入的前置条件。然后设想 `c3` 返回「有效配置为 4」，分别判断它在工作区版本 0 和版本 1 返回时，你会怎样决定。

<details>
<summary>对照答案</summary>

「循环边界多算了一次」在版本 0 被 `c2` 排除。保留 `c1@0` 的复现和 `c2@0` 的循环检查，撤下原定的边界修改，插入 `inspect_config`。只有配置确实为 4、定位证据版本一致、当前仍有写权限，且执行写入时工作区版本未变，才可以提交配置修改。若 `c3` 来自版本 1，先停下来重新复现和定位。配置修改成功后，重新验证修改产生的新版本。

把 V2 的当前步骤、`c1@0` 和 `c2@0` 的引用，以及撤下边界修改的原因标出来。第 05 章会用这些材料练习 [组装下一轮模型输入](05-context-engineering.md#2-把工具结果送进下一轮)。

</details>

追踪 `run_plan` 可以看到 Planner 如何接入 [02 的 Harness](../01-first-agent/02-agent-loop.md#09-实践任务)。`workspace_factory` 注入两种 worker 样例。`completion_validator` 在当前版本验收之外，还要求 Planner 完成计划步骤。若起始样例已经正常，Planner 通过 `Finish.failure_reason` 报告未复现。授权、预算和调用去重仍由同一个 Harness 处理。

如需手动调试，将 02 的示例保存为 `mini_harness.py`，将下方代码保存为同目录的 `planning_worker.py`，再运行 `python3 planning_worker.py`。这里用 Python 模拟 Go 重试逻辑与配置。

```python
from dataclasses import dataclass
from functools import partial

from mini_harness import Call, Finish, Observation, Workspace, completion_check, run


@dataclass(frozen=True)
class PlannedCall(Call):
    expected_revision: int | None = None


class WorkerWorkspace(Workspace):
    def __init__(self, allow_edit, scenario):
        super().__init__(allow_edit)
        self.inclusive_bound = scenario == "boundary"
        self.max_attempts = 4 if scenario == "config" else 3

    def run_worker(self, succeeds_on):
        limit = self.max_attempts + int(self.inclusive_bound)
        for attempt in range(1, limit + 1):
            if attempt == succeeds_on:
                return attempt, True
        return limit, False

    def execute(self, call):
        if call.action == "inspect":
            operator = "<=" if self.inclusive_bound else "<"
            return Observation(call.id, self.revision, True, f"i {operator} maxAttempts")

        if call.action == "inspect_config":
            return Observation(
                call.id, self.revision, True,
                f"max_attempts={self.max_attempts}",
            )

        if call.action in ("edit", "edit_config"):
            if not self.allow_edit:
                return Observation(call.id, self.revision, False, "edit denied")
            if not isinstance(call, PlannedCall) or call.expected_revision is None:
                return Observation(call.id, self.revision, False, "missing write revision")
            if call.expected_revision != self.revision:
                return Observation(
                    call.id, self.revision, False, "workspace revision changed before write"
                )

        if call.action == "edit_config":
            if self.max_attempts != 3:
                self.max_attempts = 3
                self.revision += 1
            return Observation(call.id, self.revision, True, "max_attempts=3")

        return super().execute(call)


class Planner:
    def __init__(self):
        self.version = 1
        self.pending = ["verify", "inspect", "edit", "verify"]
        self.completed = []
        self.changes = []
        self.in_flight = None
        self.next_call_id = 1
        self.stop = None
        self.ready_to_verify = False
        self.baseline_revision = None

    def observe(self, call, observation):
        if not isinstance(observation, Observation) or observation.call_id != call.id:
            return "missing observation for current plan step"
        if not observation.ok:
            return observation.detail

        if (
            call.action in ("inspect", "inspect_config")
            and observation.revision != self.baseline_revision
        ):
            return "workspace revision changed during diagnosis"

        if call.action == "verify" and not self.completed:
            if not observation.checks or observation.checks[0] != (4, False):
                return "baseline did not reproduce four failed attempts"
            self.baseline_revision = observation.revision
        elif call.action == "inspect":
            if observation.detail == "i < maxAttempts":
                self.version += 1
                self.changes.append((self.version, call.id, "strict bound; inspect config"))
                self.pending = ["inspect_config", "edit_config", "verify"]
            elif observation.detail != "i <= maxAttempts":
                return "loop bound is outside the supported cases"
        elif call.action == "inspect_config" and observation.detail != "max_attempts=4":
            return "effective config does not explain the reproduction"
        elif call.action == "verify" and not observation.passed:
            return "post-edit checks did not pass"

        self.completed.append((call.action, call.id, observation.revision))
        return None

    def __call__(self, history):
        if self.stop is not None:
            return Finish(self.stop, failure_reason=self.stop)

        if self.in_flight is not None:
            self.stop = self.observe(self.in_flight, history[-1])
            self.in_flight = None
            if self.stop is not None:
                return Finish(self.stop, failure_reason=self.stop)

        if not self.pending:
            self.ready_to_verify = True
            return Finish("planned checks finished; request completion review")

        action = self.pending.pop(0)
        expected_revision = self.baseline_revision if action in ("edit", "edit_config") else None
        self.in_flight = PlannedCall(f"c{self.next_call_id}", action, expected_revision)
        self.next_call_id += 1
        return self.in_flight


def run_plan(factory, *, allow_edit=True):
    planner = Planner()

    def validate(observation, revision):
        return planner.ready_to_verify and completion_check(observation, revision)

    outcome = run(
        planner, workspace_factory=factory, completion_validator=validate,
        allow_edit=allow_edit, max_steps=8,
    )
    return planner, outcome


def exercise(scenario, *, allow_edit=True):
    return run_plan(partial(WorkerWorkspace, scenario=scenario), allow_edit=allow_edit)


if __name__ == "__main__":
    for scenario in ("boundary", "config"):
        planner, outcome = exercise(scenario)
        print(f"{scenario}: plan v{planner.version}; {outcome.report}")
        for version, call_id, reason in planner.changes:
            print(f"  v{version}, evidence {call_id}: {reason}")
```

预期 `boundary` 在 V1 结束。`config` 升到 V2，并记录触发重规划的调用 `c2`。两条路径均用当前版本的验收结果成功结束。这里的规则 Planner 只认识两个有意设计的原因，便于把可重复的决策及其证据核对清楚。

## 10 评测与验证

| 实验 | 预期 |
| --- | --- |
| 循环边界错误 | `verify → inspect → edit → verify`。计划保持 V1，当前版本验收通过 |
| 有效配置错误 | `verify → inspect → inspect_config → edit_config → verify`。升到 V2，撤下边界修改，最终验收通过 |
| V2 处于只读模式 | 调用 `exercise("config", allow_edit=False)`。配置编辑被拒绝，工作区仍是版本 0，报告 `edit denied` |
| 定位证据跨版本 | 读取配置前把循环改回包含上界，并递增版本。循环检查来自版本 0，配置检查来自版本 1，Planner 报告 `workspace revision changed during diagnosis`，配置保持为 4 |
| 定位证据过期 | 定位后、写入前把配置从 4 改成 5，同时递增版本。原计划仍携带版本 0，写入被拒绝，配置保留为 5 |
| 复现结果变化 | 让初始样例从一开始就正常。Planner 记录无法复现，无写入，不报告已修复 |
| 配置证据变化 | 让 `inspect_config` 报告 3，但初始检查仍能复现 4 次。Planner 应结束调查并指出证据不足，配置不被修改 |
| 修改后测试失败 | 模拟第二次成功时仍执行第三次。保留版本 1 和失败观测，最终报告 `post-edit checks did not pass` |

将以下断言保存为 `test_planning_worker.py`，在三个练习文件所在目录运行 `python3 -m unittest -v test_planning_worker`。

```python
import unittest

from mini_harness import Call, Observation
from planning_worker import WorkerWorkspace, exercise, run_plan


def actions(outcome):
    return [item.action for item in outcome.history if isinstance(item, Call)]


class ChangedBetweenReads(WorkerWorkspace):
    def __init__(self, allow_edit):
        super().__init__(allow_edit, "config")

    def execute(self, call):
        if call.action == "inspect_config":
            self.inclusive_bound = True
            self.revision += 1
        return super().execute(call)


class ChangedBeforeWrite(WorkerWorkspace):
    def __init__(self, allow_edit):
        super().__init__(allow_edit, "config")

    def execute(self, call):
        if call.action == "edit_config":
            self.max_attempts = 5
            self.revision += 1
        return super().execute(call)


class VerificationRegression(WorkerWorkspace):
    def __init__(self, allow_edit):
        super().__init__(allow_edit, "config")

    def run_worker(self, succeeds_on):
        if self.revision == 1 and succeeds_on == 2:
            return 3, True
        return super().run_worker(succeeds_on)


class PlanningTests(unittest.TestCase):
    def test_boundary_stays_on_plan_v1(self):
        planner, outcome = exercise("boundary")
        self.assertEqual(planner.version, 1)
        self.assertEqual(actions(outcome), ["verify", "inspect", "edit", "verify"])
        self.assertEqual(outcome.status, "succeeded")

    def test_config_replan_replaces_boundary_edit(self):
        planner, outcome = exercise("config")
        self.assertEqual(planner.version, 2)
        self.assertEqual(planner.changes[0][1], "c2")
        self.assertEqual(
            actions(outcome), ["verify", "inspect", "inspect_config", "edit_config", "verify"]
        )
        self.assertEqual(outcome.status, "succeeded")

    def test_read_only_preserves_failure_reason(self):
        _, outcome = exercise("config", allow_edit=False)
        self.assertEqual(outcome.status, "failed")
        self.assertEqual(outcome.reason, "edit denied")
        self.assertIn("edit denied; workspace revision 0", outcome.report)

    def test_mixed_revision_evidence_stops_before_write(self):
        workspace = ChangedBetweenReads(allow_edit=True)
        _, outcome = run_plan(lambda _: workspace)
        observations = [item for item in outcome.history if isinstance(item, Observation)]
        self.assertEqual([(item.call_id, item.revision) for item in observations],
                         [("c1", 0), ("c2", 0), ("c3", 1)])
        self.assertEqual(actions(outcome), ["verify", "inspect", "inspect_config"])
        self.assertEqual(outcome.status, "failed")
        self.assertEqual(outcome.reason, "workspace revision changed during diagnosis")
        self.assertIn(outcome.reason, outcome.report)
        self.assertEqual((workspace.revision, workspace.max_attempts), (1, 4))

    def test_stale_plan_does_not_overwrite_new_config(self):
        workspace = ChangedBeforeWrite(allow_edit=True)
        _, outcome = run_plan(lambda _: workspace)
        edit = next(item for item in outcome.history if isinstance(item, Call)
                    and item.action == "edit_config")
        self.assertEqual(edit.expected_revision, 0)
        self.assertEqual(outcome.status, "failed")
        self.assertEqual(outcome.reason, "workspace revision changed before write")
        self.assertIn(outcome.reason, outcome.report)
        self.assertEqual((workspace.revision, workspace.max_attempts), (1, 5))

    def test_failed_verification_preserves_evidence(self):
        _, outcome = run_plan(VerificationRegression)
        observations = [item for item in outcome.history if isinstance(item, Observation)]
        latest = observations[-1]
        self.assertEqual(latest.revision, 1)
        self.assertTrue(latest.ok)
        self.assertFalse(latest.passed)
        self.assertEqual(latest.checks[1], (3, True))
        self.assertEqual(outcome.status, "failed")
        self.assertEqual(outcome.reason, "post-edit checks did not pass")
        self.assertIn(outcome.reason, outcome.report)
```

评估 Planner 可以比较修复成功率、错误修改次数、重规划次数与模型步数。对照方案使用同一初始仓库、预算和验收规则，例如分别比较「只按边界修复的固定计划」和「按反馈分支的计划」。计划列表写得完整只是可读性，是否基于新证据选择了有效动作才是能力。

## 11 面试题与追问

| 问题 | 答题要点 | 追问 |
| --- | --- | --- |
| 如何把用户请求变成 Agent 计划？ | 明确目标、约束、假设和验收，再拆为有输出证据的步骤 | 「重试 3 次」的定义不清楚怎么办？ |
| 工具失败一定要重规划吗？ | 区分参数错误、暂时故障、权限拒绝和假设被推翻 | 哪一种值得保留当前计划后重试？ |
| 计划中的步骤能直接执行吗？ | 运行时仍检查依赖、授权和资源边界 | 计划批准后，用户收紧权限怎么办？ |
| DAG 怎么支持动态变化？ | 保留有效证据，替换受影响的未执行节点，重新校验依赖 | 在途工具结果晚到时如何归入正确版本？ |
| 计划全部完成就能报告成功吗？ | 还需核对实际验收证据与当前环境版本 | 某项测试通过后又修改了文件，如何处理？ |

## 12 参考资料与后续学习

- 预定工作流和动态任务拆分。[Anthropic · Building effective AI agents](https://www.anthropic.com/research/building-effective-agents)
- 工具调用、结果关联和生命周期。[02 Agent Loop](../01-first-agent/02-agent-loop.md)
- 规划模式的产品资料见本章第 06 节。后续进入 [05 Context Engineering](../agent-engineering-knowledge-system.md#05-context-engineering)，决定向模型保留哪些计划、证据和工作区版本。
