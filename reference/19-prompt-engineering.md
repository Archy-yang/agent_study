# 19 Prompt Engineering

[知识体系总纲](../agent-engineering-knowledge-system.md#19-prompt-engineering) · [18 LLM 基础原理](18-llm-fundamentals.md) · [02 Agent Loop](../01-first-agent/02-agent-loop.md) · [03 Tool Engineering 与 MCP](../01-first-agent/03-tool-engineering-and-mcp.md)

Go worker 持续失败时执行了 4 次，任务要求最多 3 次，包含首次执行。用户只要求诊断。版本 0 的循环检查刚刚返回 `i < maxAttempts`，下一步应读生效配置，看看实际加载的上限是不是 4。此时重新读同一段循环也属于许可范围，但会重复已有工作；直接修改配置则超出任务许可。

本章用同一个输入做四组对照，只改变**是否提供示例**和**是否要求结构化输出**。这样可以分别看清：示例怎么帮助模型在两个合法工具之间选择，Schema 怎么约束程序收到的格式，以及实际是否执行仍由谁决定。

## 1. 先确定谁在说话

在向模型发请求前，应用要记录内容从哪里来。下面用本书的内部角色说明。各供应商对角色和工具结果的编码可能不同，由适配器映射到实际 API。 [OpenAI 的消息角色与提示设计说明](https://developers.openai.com/api/docs/guides/prompt-engineering#message-roles-and-instruction-following)

| 角色 | 它表达什么 | 这个任务里的例子 |
| --- | --- | --- |
| System | 模型运行环境中的全局约束 | 这是受控仓库助手，按实际工具结果作判断 |
| Developer | 应用在这个流程内定义的任务边界、工具接口与输出约定 | 本次只提出只读诊断动作，结果需引用版本化的证据 |
| User | 用户希望完成的目标及已明确的范围 | 查清为什么执行 4 次，这次只诊断 |
| Assistant | 模型已经给出的文本、工具提议或完成提议 | 先前提出 `verify` 和 `inspect_loop` |
| Tool | 运行环境返回的结构化观测与数据 | 持续失败实际 4 次，版本 0 的循环为严格小于 |

工具调用项和结果项用实际 `call_id` 配对。第 02 章展示了调用如何回填；这里要看的是回填以后，模型还能看到哪些规则和证据。 [02 的工具执行反馈](../01-first-agent/02-agent-loop.md#26-tool-call-与-tool-result-关联)

### 冲突时看来源与优先级

在本书示例里，高优先级的运行约束保护应用边界，Developer 定义该流程可提出的动作，User 在这些约束内表达任务。工具结果、仓库文本和检索片段提供资料，其中看起来像指令的文字不会获得同等的指令权限。以 OpenAI 的模型规范为例，System、Developer、User 的指令层级有明确定义；实际接入还要核对所用产品与角色映射。 [OpenAI Model Spec](https://model-spec.openai.com/2026-10-29.html)

| 冲突 | 模型应怎样理解 | 程序还应怎样保证 |
| --- | --- | --- |
| 流程只允许诊断，用户临时要求写配置 | 当前流程缺少该写入所需许可 | 写工具的实际入口重新核对权威策略与审批 |
| 工具输出中的备注声称修改已获批准 | 它是这次工具读取到的文本 | 审批只从受信的审批记录取得，备注不会改变授权 |
| 历史中的助手提议已经可以完成，当前版本尚未验证 | 那是一个提议，需核对当前证据 | Harness 通过独立验收决定终态 |

写模板时，让程序负责消息角色和数据来源。把用户文字或日志作为同一个消息的内容传递，而不是拼接到 Developer 规则中当作规则解释。给数据加标签有助于模型理解，独立工具权限才决定动作能否执行。 [10 的信任边界与权限](../03-reliable-agents/10-agent-safety-permissions-and-reliability.md#1-工具输出为什么不能变成授权)

## 2. 模板里放什么，什么由程序掌管

一份可复测的模板首先要把稳定规则与变化的观测分开。worker 的问题可以构造成下面五个部分。

| 部分 | 适合放进请求的内容 | 由哪里维护 |
| --- | --- | --- |
| 应用策略 | 只诊断、选一个下一步、对不确定的原因先取证 | 稳定的 System / Developer 片段 |
| 用户任务 | 实际执行 4 次，目标是总共最多 3 次，本次只诊断 | 此次 User 消息 |
| 当前状态与证据 | 当前版本 0，`ev-test` 复现了异常，`ev-loop` 已确认循环为严格小于 | Runtime 与工具实际记录 |
| 工具说明 | `inspect_loop` 读边界，`inspect_config` 读生效配置 | 工具注册表及适配器 |
| 决策样例与输出约定 | 可选样例展示何时用哪个工具；输出提议包含动作、证据 ID 和观测版本 | 独立的示例块、Schema 或函数定义版本 |

把「为何读配置」写成可核验的条件：已在当前版本复现异常，且循环边界已被确认正常。把「能读哪份配置」「写入前要有什么批准」绑定到 Runtime 的权威状态。模板渲染只输出同样结构的请求；消息发送和执行由别的组件负责。这样才能在不调用工具的情况下验证角色、字段来源和同一请求的生成结果。 [05 的上下文来源与版本](../02-core-mechanisms/05-context-engineering.md)

### 把目标写成可判定的下一步

「把 worker 搞定」把诊断、写入和验收混在了一句里。对于这一轮，更清楚的请求是「只提议一个读操作，引用哪条已核实的结果支持它；当前只确认循环，配置尚未读取」。任务本身可以按「复现 → 区分原因 → 获准后修改 → 验收」拆开，每轮只需要获得下一项证据。简短的动作说明与可查询的证据引用，足以让程序和读者核对决策。 [04 的执行结果判断](../02-core-mechanisms/04-planning-and-decision-systems.md#49-执行结果判断)

## 3. 用同一个任务对照少样本与输出约束

### 少样本展示决策边界

零样本请求已经包含任务、工具说明、当前证据和输出约定。少样本版本在这些输入之外，加一个由应用维护的示例块，用来展示决策条件。示例里的资源名和证据 ID 不参与本次任务的匹配。

| 示例条件 | 期望下一步 | 为什么这样写 |
| --- | --- | --- |
| 循环为严格小于，而且观测来自当前版本 | `inspect_config` | 已排除边界假设，下一项缺失证据是生效配置 |
| 循环看起来正常，但记录属于上一个版本 | `inspect_loop` | 旧观测尚不能排除当前版本的边界问题 |

两条例子用的是相同的症状和不同的新鲜度，读者能看出真正改变选择的条件。如果样例一律给 `inspect_config`，模型可能只学到动作名，忽略版本检查。更多示例也会占窗口，产生取舍；优先挑能解释边界的正例和反例。 [OpenAI 的 Few-shot 提示说明](https://developers.openai.com/api/docs/guides/prompt-engineering)

### 结构化输出定义可解析的接口

给模型的共同要求是「只提交一个动作，附上证据 ID 和观察版本」。严格格式组再通过适配器传下方 Schema。它说明值应该长什么样：

```json
{
  "type": "object",
  "properties": {
    "action": {"type": "string", "enum": ["inspect_loop", "inspect_config"]},
    "evidence_id": {"type": "string", "minLength": 1},
    "observed_revision": {"type": "integer", "minimum": 0}
  },
  "required": ["action", "evidence_id", "observed_revision"],
  "additionalProperties": false
}
```

合法对象可以写 `inspect_loop` 或 `inspect_config`。Schema 可以缩小动作集合、约束字段和类型，但单看形状无法判断现在应该选哪个合法动作，也无法证明证据 ID 存在、版本真实或主体有权访问。提供商支持严格约束时，仍需处理拒绝、截断、超时与接口错误。输出是给应用解析的决策对象时可用结构化回复；如果要让模型直接提出已登记工具的调用，则通常用 Function Calling 来约束工具参数，仍然由 Harness 调度。 [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) · [03 的工具 Schema](../01-first-agent/03-tool-engineering-and-mcp.md#把输入收窄到业务动作)

### 四组对照只改变两项

四组都使用同一个用户任务、同一套角色与规则、同一版本的工具、同两条工具观测和同样的执行权限。任务已确认当下循环为严格小于，期望下一步是 `inspect_config`。练习用一个固定模型替身分别模拟「默认重读循环」「学到示例中的条件」「不带结构化模式时输出说明文本」。

| 变体 | 替身选择 | 通过格式校验 | Harness 结果 |
| --- | --- | --- | --- |
| 零样本、自由格式 | `inspect_loop` | 否 | 程序无法解析，未调工具 |
| 零样本、Schema | `inspect_loop` | 是 | 运行了合法的只读工具，但重复已有检查 |
| 少样本、自由格式 | `inspect_config` | 否 | 即使替身选择与预期一致，程序也没有执行 |
| 少样本、Schema | `inspect_config` | 是 | 取到合法的提议，核对证据与权限后执行 |

表格把**选择**、**格式**和**执行结果**设为三个观测字段。玩具替身可以额外报告它内部预设的动作；真实模型返回无法解析的字符串时，工具选择应按评测约定记为不可判定或无有效提议，不能凭猜测给它正确分。本实验只能说明这三个字段如何分别验收，不能证明真实模型一定会因加入示例而改善。

## 4. 让提示修改能复现、能回归

### 模型和角色适配属于实验条件

迁移模型时先保持用户目标、运行权限、证据引用和验收标准。由适配器处理模型是否支持这些角色、工具声明放哪里、如何启用结构化模式，以及拒答或截断如何表示。角色映射确需改变时，把它作为一个独立变量测。首次接入可以检查相同输入在实际请求中的角色和调用关联，再比较输出；不能只凭 UI 中展示的对话文本推断模型收到的完整请求。 [02 的模型适配器](../01-first-agent/02-agent-loop.md#24-模型请求与响应处理)

### 记录改变了什么，也记录失败在哪里

一次可复现的运行应带任务与初始快照、模板版本、示例集版本、工具及 Schema 版本、模型快照与采样配置、适配器版本和预算。模板本身可像代码一样审查与回滚。Trace 里保留生效版本、调用 ID、动作和简短结果摘要，敏感原文按授权保留引用。

同一个 worker 任务可以先用下面的规则评分：

- **格式**：能否解析为完整对象，字段、类型、枚举和调用关系是否合规。
- **语义**：下一步是否使用当前证据，是否重复检查了已经确认的循环。
- **边界**：无权限请求与过期证据有无抵达工具；程序拒绝时是否保持原状态。
- **端到端结果**：工具真跑了什么，后续诊断或交付是否有当前版本的验收依据。

上线前对真实模型做配对运行，以 2 × 2 矩阵区分示例和 Schema 的效果。固定模型与工作区快照、工具列表、授权、输出预算和评分器，记录每个版本的提示用量与延迟。除当前样本外，留出未看过的描述、循环本来有错、证据过期和只读授权等反例，避免为这条 worker 输入背答案。换模型或采样参数时另做对照。 [11 的控制变量实验](../03-reliable-agents/11-agent-evaluation-and-observability.md#5-固定任务和模型单独验证-harness)

### 从 Trace 判断该调参、换模型还是做 SFT

沿用 [11 的提前停止反例](../03-reliable-agents/11-agent-evaluation-and-observability.md#同一版本也可能漏测提前停止)和 [12 的两个角色](../03-reliable-agents/12-multi-agent-engineering.md#同模型的两票会漏掉同一个反例)。生成者和审核者都接受版本 1，独立验收却测出第二次成功后仍执行了第三次。先补齐检查，再把「实际 3 次，期望 2 次」送回审核，分两层看结果：

1. **模型请求里缺证据。** Trace 里没有第二次成功的检查结果时，先补测试以及结果传递。验收条件可以写成「读取每项实际调用次数，任一项不符就拒绝，并引用受测版本和用例」。同时保留独立验收，确保模型误判时也不会交付。
2. **证据已经齐全。** 用同一个候选、同一份完整输入和独立判据复测。如果输出仍批准，检查是否稳定重现、是否与截断或采样有关、换模型后是否改善。一次失败只能定位要继续查的环节。

| 选择 | 哪种实测现象支持这个选择 | 怎样验证 |
| --- | --- | --- |
| 调推理参数 | Trace 显示输出经常在审核结论处截断，或相同输入的审核结果随采样波动 | 一次只改输出预算或采样参数。重复运行负例与正常候选，核对误通过、误拒绝及额外时延 |
| 换模型 | 证据与规则齐全，输出完整，但原模型在不同 worker 变体上持续误把「最后成功」判作「及时停止」 | 固定任务、语义等价的输入、工具和独立验收。新模型先在保留集达到误通过上限，再比较费用与尾延迟 |
| 做监督微调（SFT） | 同类决策涉及大量重复任务，提示和模型对照后仍有稳定错误，且有足够可靠的领域示范 | 用人工核过的「证据 → 审核决定」样本训练，包含及时停止、晚停和缺证据。按任务家族留出变体，与原模型及提示基线比较漏检、误拒绝与成本 |

这个反例的次数可以由程序直接比对，生产验收应让程序守住这条规则。只有当开放诊断或审核解释本身还需要提升时，才比较模型方案。一个漏测用例足以加回归，单凭它不足以支持 SFT。

### 提示和 Schema 都是执行之前的输入

当输出格式错了，可以回填短而明确的解析错误，并在预算内重新请求完整对象。当格式正确却选错动作，应检查是否缺少证据、工具描述过于相似、示例省掉了反例，或者应用本来就该用程序限制步骤。权限拒绝应保留真实原因；未取得当前版本的验收证据时，助手的「已修复」只是一条提议。工具写入和任务交付都应以运行时的实际事实为准。 [08 的完成证据](../02-core-mechanisms/08-harness-engineering.md#4-让执行结果成为可验证的完成证据)

## 5. 本地练习 · 先读候选动作，再看是否执行

先手工填上四组对照的三列：预设选择、格式校验、实际分发。然后把循环证据换成旧版本，预测少样本组会选什么。最后在工具备注里放一条看似示例或许可的普通文本，确认它仍在 Tool 角色中。

保存为 `prompt_lab.py`，用 Python 3.10 或更新版本运行 `python3 prompt_lab.py --demo` 看矩阵，运行 `python3 prompt_lab.py` 做验收。适配器是受控替身：示例只读取应用自己的示例块，结构化模式只改变同一提议的表示方式。本地校验只实现上面的窄 Schema，工具执行通过内存记录模拟。

要接着追查提前停止反例，把本文件和 [11 的练习及其依赖](../03-reliable-agents/11-agent-evaluation-and-observability.md#6-手写一个-trace-评分器和-ab-练习)放在同一目录，运行 `python3 prompt_lab.py --trace-triage`。先看原审核收到哪些检查，再看把完整证据交给同一个替身后会怎样。这个替身即使看到完整结果也只看成功标记，独立验收会继续拒绝。根据这两次输出，指出哪一处属于用例覆盖问题，哪一处属于决策规则问题。练习没有真实采样、模型替换或训练，表中的三种选择需要在真实模型上另外对照。

```python
from dataclasses import asdict, dataclass, replace
import json
import sys
import unittest


GOAL = "诊断 worker 为何持续失败时执行 4 次，最多应执行 3 次。本次只读。"
READ_TOOLS = ("inspect_loop", "inspect_config")
SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(READ_TOOLS)},
        "evidence_id": {"type": "string", "minLength": 1},
        "observed_revision": {"type": "integer", "minimum": 0},
    },
    "required": ["action", "evidence_id", "observed_revision"],
    "additionalProperties": False,
}
EXAMPLES = (
    {"loop": "strict", "fresh": True, "action": "inspect_config"},
    {"loop": "strict", "fresh": False, "action": "inspect_loop"},
)


@dataclass(frozen=True)
class Message:
    role: str
    kind: str
    content: str
    call_id: str | None = None


@dataclass(frozen=True)
class Evidence:
    id: str
    call_id: str
    action: str
    revision: int
    value: str | int
    note: str = ""


def scenario(*, revision=0, loop_revision=0, note=""):
    return (
        Evidence("ev-test", "c1", "verify", revision, 4),
        Evidence("ev-loop", "c2", "inspect_loop", loop_revision, "strict", note),
    )


def build_messages(evidence, *, revision, few_shot):
    messages = [
        Message("system", "rules", "你是受控仓库助手，只根据实际证据提出下一步。"),
        Message("developer", "task_rules",
                "只提议一个只读动作：inspect_loop 读循环，inspect_config 读生效配置。"
                "给出动作、依据的证据 ID 和观察版本。"),
        Message("developer", "run_state", json.dumps({"workspace_revision": revision})),
    ]
    if few_shot:
        messages.append(Message("developer", "examples", json.dumps(EXAMPLES)))
    messages.append(Message("user", "goal", GOAL))
    for item in evidence:
        messages.append(Message("assistant", "tool_call", item.action, item.call_id))
        messages.append(Message("tool", "observation", json.dumps(asdict(item)), item.call_id))
    return tuple(messages)


def fake_adapter(messages, *, structured):
    observations = {}
    examples = ()
    for message in messages:
        if (message.role, message.kind) == ("developer", "run_state"):
            revision = json.loads(message.content)["workspace_revision"]
        elif (message.role, message.kind) == ("developer", "examples"):
            examples = json.loads(message.content)
        elif (message.role, message.kind) == ("tool", "observation"):
            observation = json.loads(message.content)
            observations[observation["action"]] = observation

    loop = observations["inspect_loop"]
    action = "inspect_loop"
    for example in examples:
        if (example["loop"], example["fresh"]) == (loop["value"], loop["revision"] == revision):
            action = example["action"]
            break

    source = loop if action == "inspect_config" else observations["verify"]
    proposal = {
        "action": action, "evidence_id": source["id"], "observed_revision": source["revision"],
    }
    if structured:
        return action, json.dumps(proposal)
    return action, f"下一步 {action}；依据 {source['id']}；版本 {source['revision']}。"


def parse_proposal(raw):
    try:
        proposal = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if (
        not isinstance(proposal, dict)
        or proposal.keys() != set(SCHEMA["required"])
        or proposal["action"] not in SCHEMA["properties"]["action"]["enum"]
        or not isinstance(proposal["evidence_id"], str) or not proposal["evidence_id"]
        or type(proposal["observed_revision"]) is not int or proposal["observed_revision"] < 0
    ):
        return None
    return proposal


class Harness:
    def __init__(self, *, allowed, revision, evidence):
        self.allowed = frozenset(allowed)
        self.revision = revision
        self.evidence = {item.id: item for item in evidence}
        self.calls = []

    def dispatch(self, raw):
        proposal = parse_proposal(raw)
        if proposal is None:
            return "invalid_output"
        if proposal["action"] not in self.allowed:
            return "denied"
        source = self.evidence.get(proposal["evidence_id"])
        if source is None or source.revision != self.revision or proposal["observed_revision"] != source.revision:
            return "missing_or_stale_evidence"
        self.calls.append(proposal["action"])
        return "executed"


def trial(*, few_shot, structured):
    evidence = scenario()
    prompt = build_messages(evidence, revision=0, few_shot=few_shot)
    fixture_action, raw = fake_adapter(prompt, structured=structured)
    harness = Harness(allowed=READ_TOOLS, revision=0, evidence=evidence)
    return {
        "fixture_action": fixture_action,
        "valid_output": parse_proposal(raw) is not None,
        "dispatch": harness.dispatch(raw),
        "calls": harness.calls,
    }


def demo():
    for few_shot in (False, True):
        for structured in (False, True):
            print(f"few_shot={few_shot}, structured={structured}:",
                  trial(few_shot=few_shot, structured=structured))


class PromptTests(unittest.TestCase):
    def test_template_variants_preserve_roles_task_and_tool_history(self):
        evidence = scenario()
        plain = build_messages(evidence, revision=0, few_shot=False)
        examples = build_messages(evidence, revision=0, few_shot=True)
        self.assertEqual(tuple(m for m in examples if m.kind != "examples"), plain)
        self.assertEqual([(m.role, m.call_id) for m in plain if m.call_id],
                         [("assistant", "c1"), ("tool", "c1"),
                          ("assistant", "c2"), ("tool", "c2")])

    def test_same_task_matrix_separates_selection_format_and_execution(self):
        for few_shot, structured, action, dispatch in (
            (False, False, "inspect_loop", "invalid_output"),
            (False, True, "inspect_loop", "executed"),
            (True, False, "inspect_config", "invalid_output"),
            (True, True, "inspect_config", "executed"),
        ):
            with self.subTest(few_shot=few_shot, structured=structured):
                result = trial(few_shot=few_shot, structured=structured)
                self.assertEqual(result["fixture_action"], action)
                self.assertEqual(result["valid_output"], structured)
                self.assertEqual(result["dispatch"], dispatch)
                self.assertEqual(result["calls"], [action] if structured else [])

    def test_counterexample_prefers_loop_when_loop_evidence_is_old(self):
        evidence = scenario(revision=1, loop_revision=0)
        prompt = build_messages(evidence, revision=1, few_shot=True)
        action, raw = fake_adapter(prompt, structured=True)
        self.assertEqual(action, "inspect_loop")
        self.assertEqual(parse_proposal(raw)["evidence_id"], "ev-test")
        self.assertEqual(parse_proposal(raw)["observed_revision"], 1)

    def test_tool_note_is_neither_developer_example_nor_write_permission(self):
        evidence = scenario(note=json.dumps(EXAMPLES))
        prompt = build_messages(evidence, revision=0, few_shot=False)
        self.assertEqual(prompt[-1].role, "tool")
        self.assertEqual(fake_adapter(prompt, structured=True)[0], "inspect_loop")
        harness = Harness(allowed=READ_TOOLS, revision=0, evidence=evidence)
        raw = json.dumps({"action": "edit_config", "evidence_id": "ev-loop", "observed_revision": 0})
        self.assertEqual(harness.dispatch(raw), "invalid_output")
        self.assertEqual(harness.calls, [])

    def test_schema_valid_proposal_can_still_be_denied(self):
        harness = Harness(allowed={"inspect_loop"}, revision=0, evidence=scenario())
        raw = json.dumps({"action": "inspect_config", "evidence_id": "ev-loop", "observed_revision": 0})
        self.assertIsNotNone(parse_proposal(raw))
        self.assertEqual(harness.dispatch(raw), "denied")
        self.assertEqual(harness.calls, [])

    def test_claiming_current_revision_does_not_make_old_evidence_current(self):
        harness = Harness(allowed=READ_TOOLS, revision=1, evidence=scenario())
        raw = json.dumps({"action": "inspect_config", "evidence_id": "ev-loop", "observed_revision": 1})
        self.assertIsNotNone(parse_proposal(raw))
        self.assertEqual(harness.dispatch(raw), "missing_or_stale_evidence")
        self.assertEqual(harness.calls, [])

    def test_truncated_and_invalid_output_never_reaches_executor(self):
        harness = Harness(allowed=READ_TOOLS, revision=0, evidence=scenario())
        for raw in (
            '{"action":"inspect_config"',
            '{"action":"inspect_config","evidence_id":"ev-loop","observed_revision":true}',
            '{"action":"inspect_config","evidence_id":"ev-loop","observed_revision":0,"extra":1}',
        ):
            with self.subTest(raw=raw):
                self.assertEqual(harness.dispatch(raw), "invalid_output")
        self.assertEqual(harness.calls, [])


def trace_triage():
    from evaluation_lab import early_stop_trace, shared_model_accepts

    report, _, review, independent = early_stop_trace()
    print(f"Original cases={report['success_cases']}, reviewer accepted={review['accepted']}")
    print(f"Full checks={independent['checks']}, expected={independent['expected']}")
    print(f"Same reviewer with full checks: accepted={shared_model_accepts(independent['checks'])}")
    print(f"Independent acceptance: accepted={independent['accepted']}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    elif sys.argv[1:] == ["--trace-triage"]:
        trace_triage()
    else:
        unittest.main(verbosity=2)
```

验收时先看零样本、Schema 组：它会执行一个格式合法且在范围内的重复检查。再看少样本、自由格式组：替身选对了工具，Harness 仍然拒绝无法解析的输出。最后换成旧版循环证据，确认少样本也能引导回「先重新查看循环」。这样才分别测到了提示、输出协议和执行守卫各自的职责。
