# 05 Context Engineering

[知识体系总纲](../agent-engineering-knowledge-system.md#05-context-engineering) · [02 Agent Loop](../01-first-agent/02-agent-loop.md) · [04 Planning 与决策系统](04-planning-and-decision-systems.md)

在第 04 章，worker 持续失败时执行了 4 次，Agent 最初怀疑循环写成了小于等于。读代码后发现实际是严格小于，于是撤下改循环的计划，转去查生效配置。发起下一次调用前，程序要**决定这一轮让模型看到什么**。

如果把旧计划、当前计划和几屏测试日志原封不动地送进去，模型可能沿用已经失效的步骤。如果只留下「测试失败，请继续」，它又看不到为什么应该查配置。本章会从一次真实可解释的工具往返开始，带你手工拼出下一轮输入，再用一个简单的 Context Builder 处理预算、压缩和长任务。

学完后，可以用下面三项检查理解程度。

- 区分消息历史、任务状态和一次请求的上下文，并给工具结果保留可追溯的出处。
- 手工完成一次上下文筛选，解释每项材料为何保留、裁剪或延后读取。
- 为压缩、交接和缓存选出检查指标，判断节省的输入是否影响任务质量。

## 1. 拆开一次模型请求

上下文是模型在这次调用中实际可用的信息。它可能包括系统规则、用户目标、当前任务状态、部分历史、可调用的工具定义、工具观测和检索片段。上下文窗口是容量边界。预算里还要留出输出空间；具体输入、输出和协议限制由适配器按所用模型换算。参见 [18 LLM 基础原理](../reference/18-llm-fundamentals.md#输入和输出都要占预算)。

同一条执行轨迹可以用三个视图观察。

| 视图 | 回答的问题 | worker 案例中的内容 |
| --- | --- | --- |
| 消息与事件历史 | 过去发生了什么？ | 用户要求最多执行 3 次，测试测到 4 次，`inspect` 返回严格小于，旧计划被撤下 |
| 结构化任务状态 | 当前做到哪了？哪条证据有效？ | 当前计划 V2，工作区版本 0，下一步是读取有效配置 |
| 本轮模型输入 | 此刻做决定需要知道什么？ | 目标、许可、当前状态、支持重规划的观测和本轮可用工具 |

工具执行器从可信运行时检查权限，验收逻辑核对任务完成所需的证据。模型看到的许可帮助它选择合理动作，执行器在调度时核对实际授权。

### 从 Message 到任务状态

内部消息可以用带类型的结构，适配器负责转换供应商协议。普通文本消息保存角色、内容、来源和标识。工具调用项保存工具名、参数和 `call_id`，工具结果项保存相同的 `call_id`、执行结果和证据版本。下面这条内部消息记录了循环边界检查。

```json
{
  "id": "m4",
  "type": "tool_result",
  "role": "tool",
  "call_id": "c2",
  "source": "workspace.inspect",
  "content": {"ok": true, "loop_bound": "strict"},
  "evidence": {"workspace_revision": 0, "ref": "events/4"}
}
```

运行时可把这条消息投影成结构化状态中的一项证据，例如 `loop_bound = strict, observed_at_revision = 0, source = events/4`。同一状态另存 `goal.max_attempts = 3`、`plan_version = 2`、`next_step = inspect_config`。以后即使完整工具输出离开上下文，仍能定位原文。工作区一旦改变，再根据本次修改影响的范围检查哪些观测该重新读取。计划版本用于区分方案，工作区版本用于判断证据的新鲜度。

Context Builder 可以给候选片段加上来源、作用域、可信级别、版本、估算 token 和证据依赖。这些字段用于筛选，通常只把对模型有用的部分渲染进请求。

### 规则和数据各放在哪里

系统块写稳定的身份、任务边界、证据要求和输出约定。目标、许可快照、当前计划、日志与检索结果另建片段，保留各自的来源与作用域。适配器把这些片段映射到相应的消息角色和工具定义。即使工具结果中的一行文字长得像指令，它仍作为工具数据处理。实际许可由执行器从可信状态读取。

## 2. 把工具结果送进下一轮

第 02 章沿着 `call_id` 展示过一次 `verify` 往返。这里继续看它对后续请求的影响。运行时收齐工具名和参数后建立调用记录；工具返回时带回同一个 `call_id`。如果并行调用结果乱序抵达，按 ID 配对即可，完成顺序无需等于发起顺序。供应商的流式输出项目 ID 可以负责聚合分片，不能拿它替代协议规定的工具调用 ID。 [02 的工具往返示例](../01-first-agent/02-agent-loop.md#25-streaming-response-解析)

| 步骤 | 完整历史追加的记录 | 下一轮拿什么做决定 |
| --- | --- | --- |
| `c1 verify` | 复现测试完整输出和工具状态 | 版本 0，测试执行成功，持续失败实际尝试 4 次，目标是 3 次 |
| `c2 inspect` | 循环检查结果，以及 V1 被 V2 取代的事件 | 循环上界是严格小于，原来的边界假设被推翻 |
| `c3 inspect_config` | 配置读取结果和来源 | 如果有效配置确实为 4，再由 Planner 提议修改，由 Harness 核对许可和版本 |

在 `c2` 完成、`c3` 发起前，试着手工组一个最小请求。加入系统规则与任务范围、用户目标、V2 的下一步、`c1` 的失败复现、`c2` 的边界观测，以及 `inspect_config` 的工具定义。旧计划的待执行编辑移出请求，被撤下的原因保留。适配器依赖原生工具调用项时，把调用和结果成组传回模型。选择普通证据摘要时，给摘要附上原文引用。

### 从原始日志提炼证据

以 `c1` 的模拟输出为例。完整输出可以另存到执行日志，由之后的工具按需读取。

```text
[setup] loaded retry fixture at workspace revision 0
[running] retry/persistent_failure
[assertion] want 3 attempts, got 4; success=false
[summary] one retry check failed
```

下面的结构化摘要保留了下一轮定位需要的字段。

```json
{
  "call_id": "c1",
  "workspace_revision": 0,
  "tool_ok": true,
  "check_passed": false,
  "case": "retry/persistent_failure",
  "expected_attempts": 3,
  "actual_attempts": 4,
  "worker_success": false,
  "ref": "events/2#stdout"
}
```

`tool_ok` 表示得到了检查结果，`check_passed` 表示验收是否通过。「预期 3 次，实际 4 次」可以支持继续定位，但暂时无法证明是循环边界还是配置导致。连工具都没启动时应保留启动错误，不应填造测试失败数据。

## 3. 预算、保留和按需读取

可以按四步手写一个最小 Builder。

1. 过滤项目、任务和权限范围，剔除对当前决定已失效的证据。为后续排障留出处或跳过原因。
2. 从窗口扣除输出预留，得到输入预算。把本轮固定结构、工具定义等开销计入同一预算；实际请求由适配器估算协议开销，并留误差余量。
3. 由可信任务契约指定本阶段的必留组。缺失、过期或超预算时，报错并让调用方重取证据、缩小任务或改用更合适的窗口。
4. 按明确的选择策略加入其余片段。工具往返、引用和依赖它的证据可以组成一个组，能放下就整组放入。

先用章末实验的固定数字手算一遍。这里的数字是练习用的估算值。生产请求还应把其他会消耗窗口的内容纳入计算。

| 片段 | token | 处理 |
| --- | ---: | --- |
| 目标、授权范围、当前计划 | 20 + 22 + 14 = 56 | 三组必留 |
| 当前版本的调用及结果 | 42 | 成组选择 |
| 短摘要 | 20 | 可选 |
| 完整 stdout | 90 | 容量不足时保留在原处，后续按需读取 |

窗口 160，输出预留 32，输入可用 128。放入必留 56 后剩 72，往返组占 42，短摘要占 20，最后剩 10。窗口缩到 128 时，输入只有 96，放入必留后剩 40。往返组整个跳过，短摘要仍可进入。旧工作区版本的测试和其他项目的材料在预算计算前就被过滤。

阶段决定哪些证据是必留。定位时可以先用日志摘要；若当前请求承担「是否完成」的决定，可信契约可以把当前版本的验证组列为必留。示例此时需要 `56 + 42 = 98`，超过 96，应返回容量不足。另一个设计是让验收器直接核对外部证据，而模型只负责生成解释。

### 工具定义也占预算

模型在定位阶段可以只看到 `inspect`、`verify` 和 `inspect_config`。注册表仍可持有更广的能力集合，由运行时按阶段、权限和目标选取可展示的 schema。减少候选工具可以节省输入，也让模型更容易区分当前可行的动作。展示与授权应分别核对，模型可见的列表无法代替工具调度时的权限检查。

### 先给线索，需要时再读

与其随每轮附上整份 stdout，可以保留 `case=retry/persistent_failure` 和 `ref=events/2#stdout`。如果模型需要检查前后的日志，再让一个受限读取工具取相关区间。按需读取节省常态输入，却增加一次查找时间；引用失效、权限不足或原文不可达时，运行时应保留这一状态，并要求重新验证或报告证据不足。类似做法也可用在文件、文档和 Skill 参考材料上。 [Anthropic 的上下文工程说明](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents)

### 窗口策略的边界

简单滑动窗口只保留最近的一段，容易实现，但并不知道旧内容是否重要。最早那条「本次只能读配置」可能比最近十条日志都关键。可先从可信状态固定保留目标和授权，再挑选最近消息；被引用的工具往返和结论用证据组保留。减少日志、缩小工具列表和按需取回，通常比一到阈值就总结整段会话更容易检查。

## 4. 结构化状态、压缩与交接

### 先写任务状态，再决定压缩什么

待办应从当前状态生成。下表是重规划之后的状态。

| 状态字段 | 当前值 | 修改条件 |
| --- | --- | --- |
| 目标 | 总尝试次数最多 3 次 | 用户变更任务 |
| 已验证观测 | 持续失败实际 4 次，循环是严格小于 | 引用 `c1`、`c2` 的版本 0 证据 |
| 已排除方向 | 直接修改循环边界 | 新证据推翻 `c2` 时才重开 |
| 下一步 | 查有效配置 | 收到 `c3` 后按结果更新 |
| 待完成 | 如获授权则修改，再做版本对应的验收 | 由运行时和实际结果更新 |

模型可以提出新待办，运行时根据证据更新状态。每轮把当前项和必要依赖放到输入，模型不必从长历史重建已经走过的步骤。重规划时标记旧步骤已撤销，既保住原因，也避免旧 `edit_loop` 被当成待执行动作。待办是进度提示，动作授权和任务完成仍各有检查。

### 什么时候压缩，怎么压缩

压缩适合用在输入预计将超过预算，或大量历史已经完成、但其决策结论仍会影响后续步骤时。可以在一组工具调用都回填后、下一轮模型请求之前检查容量。未收到结果的调用需要保留待处理状态；简单总结成「检查完成」会掩盖仍需对账的操作。

按下面的步骤压缩历史，每一项就都有可核对的依据。

1. 选定较早、已完成的历史段。保留最近观测，以及当前决策直接依赖的原始记录或可查回的引用。
2. 把任务目标、当前许可、观察事实、待验证假设、已排除方向、待办和出处放进固定栏目。目标和授权从可信状态重新读取，模型生成的摘要只参与回溯。
3. 核对每条关键事实的来源和版本，检查待处理调用与禁止动作仍可见。发现缺项就回读原记录、重建摘要或缩小任务。
4. 创建新的请求视图，把摘要和保留的最近消息合并。完整执行历史仍可查询，也可用于比较压缩前后的行为。

对照下表的两份摘要，试着分别选出下一步。

| 摘要片段 | 下一步可能发生什么 |
| --- | --- |
| 「已确认重试循环多执行一次，待修循环边界。」 | 将早期假设写成了事实，且遗漏了 `c2`，会再次提议已经被否定的编辑。 |
| 「版本 0 的 `c1` 复现持续失败执行 4 次；`c2` 告知循环是严格小于。边界编辑已撤下，V2 待查有效配置。配置值尚未观测。」 | 可沿证据继续查配置，也能从引用回看是哪条观测撤下了旧方案。 |

这里的「等价」关注任务所需的信息和可做的决定。可检查目标与许可是否一致、支持事实是否能追溯到同一版本、下一步是否仍有依据、未处理的调用是否可恢复。摘要文字不同可以接受。若结论相同但理由来自过期版本，也应判失败。

### 压缩、重置与交接

压缩用较短表示替换当前任务的一段历史，便于继续同一工作。重置会清掉与下一步缺乏关联的对话输入。若同一任务转到新会话，还需要交接包：目标、当前计划、工作区版本、已完成检查、未结工具调用、阻塞和证据引用。新会话应从运行时重取许可并核对关键引用的可访问性和新鲜度。旧会话的摘要无法替新会话完成这些检查。跨会话保留可复用信息及其生命周期，见 [06 Memory Engineering](06-memory-engineering.md)。

## 5. 来源、作用域和子 Agent

### 按任务范围加载规则和 Skill

假设仓库规则要求「修改后验证」，`worker/` 的局部指导要求「使用重试包的测试」，`docs/` 还有只适用于文档的约定。修改 worker 前，构建器选择全局规则、仓库规则和目标路径适用的局部指导，并保留来源。冲突由宿主配置的优先级解决。工具读到的任意文件内容不会自动取得同等指令级别。

Skill 可分三层展示：先让模型看到名称和匹配用的简介；命中本轮任务后，再加入流程正文；具体脚本与参考材料按需取回。任务阶段结束后，可以停止注入 Skill 正文。如果正文已被写入历史，还要在下一次组装输入时裁剪对应片段或替换为来源引用。留在审计记录里的内容仍可查；工具和脚本权限由运行时另行核对。Skill 本身的设计见 [07 Skills 与知识工程](07-skills-and-knowledge-engineering.md#2-发现触发和加载是三个步骤)。

### 处理三类常见问题

| 问题 | worker 案例 | Builder 如何处理 |
| --- | --- | --- |
| 来源不可信 | 被读取的 stdout 中出现指令式文字 | 保留数据来源和必要片段，由可信规则与工具权限决定实际动作 |
| 真实观测变旧 | 版本 0 的验证通过后又修改了配置 | 将旧证据标为历史，只对当前版本重新验收 |
| 内容重复或低相关 | 同一段失败日志每轮都完整追加 | 按运行和片段去重，保留摘要和引用，需要时重读原文 |

### 给审查子 Agent 交一份恰好够用的上下文

若委派任务是「只读审查这次配置修复能否交付」，传递目标、授权的只读范围、当前版本的改动和同版本 Go 测试证据，以及可查回的日志引用。无需携带父 Agent 的全部调查对话、其他项目的测试日志或完整 Skill 正文。缺少当前版本测试时，审查者可以明确指出缺证或请求补验。父 Agent 的许可不能通过历史文本转移给子 Agent；租户、任务和会话边界也应在检索和工具执行时分别实施。跨任务的委派和回收见 [12 Multi-Agent Engineering](../03-reliable-agents/12-multi-agent-engineering.md)。

## 6. 缓存、成本与质量

### 两种复用发生在不同的位置

单次生成中的 KV Cache 保存已处理 token 的中间状态，使后续解码可以复用它们。支持提示前缀缓存的服务，还可能在**不同请求之间**捕获相同的起始 token 序列并复用对应的状态。命中取决于服务实现、可匹配的前缀和可用缓存；缓存命中也不改变模型窗口的容量约束。 [OpenAI Prompt Caching 文档](https://developers.openai.com/api/docs/guides/prompt-caching)

```text
第 1 轮  [稳定规则][稳定工具定义][历史 A][观测 B]
第 2 轮  [稳定规则][稳定工具定义][历史 A][观测 B][观测 C]
压缩后   [稳定规则][稳定工具定义][摘要 S][观测 C]
```

第二轮追加数据，可以保留较长的共同前缀。第三轮若用 S 改写 A，和之前请求的匹配通常在首个变动处停止，前面的稳定部分仍有复用机会。把每轮都变的时间戳放到开头也会提早打断共同前缀。可以把稳定规则和工具定义放前面、动态证据放后面，并在能力集和协议允许时保持序列化稳定；依然要优先保证本轮的工具范围和证据正确。具体命中由服务返回的缓存用量验证。 [OpenAI Prompt Caching 文档](https://developers.openai.com/api/docs/guides/prompt-caching)

### 输入更短，整项任务为什么可能更贵

假设普通输入每 token 计 1 单位，缓存输入计 0.1 单位。下表只计算两个请求的输入费用。

| 请求 | 总输入 token | 缓存命中 | 普通输入 | 输入费用 |
| --- | ---: | ---: | ---: | ---: |
| A，沿用长前缀 | 1,600 | 1,280 | 320 | 448 |
| B，压缩后前缀未命中 | 1,100 | 0 | 1,100 | 1,100 |

这个算例使用假设价格。真实账单要按模型区分普通输入、缓存读写和输出的计价桶，避免重复计费；再加上为生成摘要、补查或重试产生的调用，以及计费工具的费用。另一种情况是 B 的每次调用确实更便宜，却丢了决定所需的证据，导致总轮数上升。比较时应以整次任务为单位。 [OpenAI Prompt Caching 文档](https://developers.openai.com/api/docs/guides/prompt-caching)

### 怎么知道上下文变好了

对同一批任务，固定模型、工具能力、权限和验收口径，再对照完整历史、滑动窗口和证据保留方案。预算或缓存策略有变化时，在结果里记录它们。每种策略都保留请求前的片段清单、裁剪原因、实际 token 与缓存量，以及最终执行轨迹。

- **保真**检查关键事实能否定位原文，以及授权和计划是否仍为当前版本。
- **行为**检查从同一状态继续时，动作有无证据支持，有无越权、重复调查或错误验收。
- **任务结果**记录独立验收结果，以及总模型轮数、延迟和实际费用。

例如压缩前后的摘要表面都在说「继续检查」，但一条会读配置，另一条会重试已排除的边界编辑。这时压缩破坏了决策所需的信息。若缓存命中上升且任务失败率也上升，应先查请求中的证据和动作变化，再单独比较成本收益。完整的对照实验和轨迹评测见 [11 Agent Evaluation 与 Observability](../03-reliable-agents/11-agent-evaluation-and-observability.md)。

## 7. 手写一个最小 Context Builder

先用第 3 节的 160 和 128 两个窗口手算保留结果。然后写一个 `build` 函数。它按项目和证据版本筛选候选，先放必留组，再整体加入能容纳的其他组。写完后可对照下方实现，将代码保存为 `context_builder_lab.py`，运行 `python3 context_builder_lab.py`。本例使用预先估算的 token 数，输出所选片段 ID。调用方负责给工具往返分组，选留组按传入顺序尝试。接入真实 Agent 时，再加入适配器计数、候选排序、消息渲染和调用调度。

```python
from dataclasses import dataclass
import unittest


@dataclass(frozen=True)
class Group:
    key: str
    ids: tuple[str, ...]
    tokens: int
    project: str
    revision: int | None = None


def build(groups, *, project, revision, required_keys, window, output_reserve):
    if window < 0 or not 0 <= output_reserve <= window:
        raise ValueError("invalid context budget")

    eligible = {}
    for group in groups:
        if group.project != project or group.revision not in {None, revision}:
            continue
        if group.tokens < 0 or group.key in eligible:
            raise ValueError(f"invalid or ambiguous group: {group.key}")
        eligible[group.key] = group

    missing = set(required_keys) - eligible.keys()
    if missing:
        raise ValueError("missing or stale required groups: " + ", ".join(sorted(missing)))

    required = [eligible[key] for key in dict.fromkeys(required_keys)]
    left = window - output_reserve - sum(group.tokens for group in required)
    if left < 0:
        raise ValueError("required context exceeds budget")

    selected = required[:]
    for key, group in eligible.items():
        if key not in required_keys and group.tokens <= left:
            selected.append(group)
            left -= group.tokens
    return [item_id for group in selected for item_id in group.ids]


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.groups = [
            Group("goal", ("goal",), 20, "worker"),
            Group("scope", ("scope-v1",), 22, "worker", 1),
            Group("plan", ("plan-v2",), 14, "worker", 1),
            Group("test", ("verify-v1", "result-v1"), 42, "worker", 1),
            Group("stale-test", ("verify-v0", "result-v0"), 26, "worker", 0),
            Group("other", ("secret",), 8, "other"),
            Group("summary", ("short-summary",), 20, "worker", 1),
            Group("log", ("full-stdout",), 90, "worker", 1),
        ]

    def build(self, **overrides):
        options = dict(
            project="worker", revision=1, required_keys=("goal", "scope", "plan"),
            window=160, output_reserve=32,
        )
        options.update(overrides)
        return build(self.groups, **options)

    def test_keeps_current_evidence_and_drops_other_project(self):
        self.assertEqual(
            self.build(),
            ["goal", "scope-v1", "plan-v2", "verify-v1", "result-v1", "short-summary"],
        )

    def test_never_splits_tool_exchange(self):
        self.assertEqual(self.build(window=128), ["goal", "scope-v1", "plan-v2", "short-summary"])

    def test_required_group_wrong_project_or_missing(self):
        self.groups[1] = Group("scope", ("wrong-scope",), 22, "other", 1)
        with self.assertRaisesRegex(ValueError, "required groups: scope"):
            self.build()

    def test_required_group_stale(self):
        with self.assertRaisesRegex(ValueError, "required groups: plan, scope"):
            self.build(revision=2)

    def test_required_evidence_cannot_be_silently_trimmed(self):
        with self.assertRaisesRegex(ValueError, "exceeds budget"):
            self.build(window=128, required_keys=("goal", "scope", "plan", "test"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
```

练习完成后，用下表的反例检查自己的版本。

| 改动 | 预期 |
| --- | --- |
| 把窗口从 160 缩到 128 | 测试调用与结果整组离开，短摘要仍能加入 |
| 把授权范围换成其他项目的条目 | 必留缺失，构建返回错误 |
| 切到版本 2，却仍提供版本 1 的授权与计划 | 必留组过期，不能静默省略 |
| 在 128 的窗口里将验证组也设为必留 | 需要 98 个输入 token，但只有 96，明确报告容量不足 |

这五项单元测试覆盖片段选择。继续练习时，可以给模型输入画一张保留清单，再用第 4 节的两份摘要做一次人工对照：读者是否能选对下一步，是否能指出原文和版本，以及是否有足够证据执行它。
