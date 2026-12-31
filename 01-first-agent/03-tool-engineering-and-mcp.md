# 03 Tool Engineering 与 MCP

[知识体系总纲](../agent-engineering-knowledge-system.md#03-tool-engineering-与-mcp) · [02 Agent Loop](02-agent-loop.md) · [07 Skills 与知识工程](../02-core-mechanisms/07-skills-and-knowledge-engineering.md)

第 02 章的 Agent 能提出 `verify`，由程序运行检查，再根据结果决定下一步。现在把它变成一个有明确契约的工具。目标是让模型可以说「检查持续失败时最多尝试几次」，而程序能确定运行哪个检查、当前用户能否运行，以及结果是否足以支撑结论。

本章先手写一个进程内工具。跑通 `模型提议 → 工具执行 → 结果回填` 后，再看把同一个 `verify_worker` 接到 MCP 上时，宿主、客户端和服务端各要承担什么职责。第一次读到第 4 节，就已完成本地工具的最小闭环。

## 1. 跟完一次 Function Calling

应用在模型请求中提供用户任务、最近观测和这一轮允许展示的工具描述。模型根据这些输入选择直接回答、提出一个工具调用，或者为当前问题提出多个调用。在常见的自动选择模式下，模型会根据描述和上下文预测适合的工具名与参数；某些 API 也允许应用要求使用工具或指定工具。真正调用函数的是应用的运行时。 [OpenAI Function Calling 指南](https://developers.openai.com/api/docs/guides/function-calling)

| 步骤 | 动作 | worker 案例 |
| --- | --- | --- |
| 1. 描述能力 | 应用把可用工具和输入约束交给模型 | 提供 `verify_worker`，支持 `retry-limit` 与 `early-stop` |
| 2. 提出调用 | 模型输出工具名和参数，适配器保留调用 ID | `c1` 请求检查 `retry-limit` |
| 3. 判断能否执行 | 运行时查注册表，核对参数和当前任务许可 | 参数是登记过的检查名，而且在本次允许范围内 |
| 4. 执行并回填 | 受控入口运行检查，带同一个调用 ID 返回实际结果 | 检查正常运行，版本 0 的持续失败用例尝试了 4 次 |
| 5. 再决策 | 模型从历史看到调用和返回，选择下一步 | 用失败证据解释为什么应查看循环边界或配置 |

下面是适配器归一化后的提议。具体 API 可能把参数编码为 JSON 字符串，也可能把它作为对象交给客户端。流式返回时，先收齐参数并确认调用完成，再执行。完整的分片与回填过程见 [02 Agent Loop](02-agent-loop.md#25-streaming-response-解析)。

```json
{
  "call_id": "c1",
  "name": "verify_worker",
  "arguments": {"check": "retry-limit"}
}
```

## 2. 定义、注册和选择工具

### 把输入收窄到业务动作

给模型的是检查名称和可选项，执行器持有「检查名 → 已登记实现」的映射。这样，模型可以决定查哪个行为，运行时可以把同一个检查映射到固定函数或固定测试命令。下面是本章的工具定义，以 MCP 常用的 `inputSchema` 字段呈现；模型 API 的适配器可以把它转换为对应的参数定义。

```json
{
  "name": "verify_worker",
  "description": "运行预设的 worker 重试检查。retry-limit 检查总尝试次数上限；early-stop 检查成功后是否立即停止。",
  "inputSchema": {
    "type": "object",
    "properties": {
      "check": {"type": "string", "enum": ["retry-limit", "early-stop"]}
    },
    "required": ["check"],
    "additionalProperties": false
  }
}
```

JSON Schema 能约束字段、类型、枚举和对象形状，例如拒绝 `{"check":["retry-limit"]}`。支持结构化输出的 API 可以在生成时约束形状，减少后置修复；启用哪些约束，要看模型及 API 支持的 Schema 子集。应用仍负责独立校验和处理拒绝、不完整输出，以及所有影响实际操作的业务条件。格式正确的 `{"check":"early-stop"}`，在只允许 `retry-limit` 的任务中仍然会被拒绝。 [OpenAI 的严格模式说明](https://developers.openai.com/api/docs/guides/function-calling#strict-mode)

把三道检查分别放在适当的位置：

1. **形状**检查输入是否为对象，必填字段是否齐全、类型是否正确、枚举值是否合法。
2. **业务语义**检查目标当前是否存在，版本和步骤的前置条件是否满足。比如写配置需要确认工作区仍是定位时看到的版本。
3. **执行许可**检查用户身份、任务范围及动作授权。工具 schema 中的字段不能替代运行时赋予的身份和权限。

### 注册表把名字连到实现

一个实用的注册项可以包含名称、说明、输入和输出契约、处理函数、能力版本、风险分类及适用范围。宿主会记录选中的具体实现和版本，以便诊断或复现。模型只接触需要理解的名称和契约；处理函数、凭据、后端地址由程序掌管。

### 发现回答“能看到什么”

发现工具时，按用户、项目、工作区和阶段筛掉超出范围的能力。假如当前步骤是复现问题，可以展示 `verify_worker`；在取得配置观测和写入许可之前，先不把配置修改列为可选动作。发现得到的工具列表仍可能在本轮执行前发生变化，分发端应再核对实际许可。多个服务提供同名工具时，宿主用自己认可的服务标识进行区分，避免按名字误路由。

### 选择回答“现在该用哪一个”

模型能在候选工具中根据目标和当前证据作出选择。描述写出使用时机、输入语义和返回内容，会减少相似工具之间的误选。对于强约束流程，程序也可以直接决定哪些动作必须发生。例如交付前必须运行指定验证，这个条件应由验收逻辑检查。

如果模型在「测次数上限」时选了 `early-stop`，先区分它是**合法但目标错误**，还是**阶段上根本不允许**。前者可把结果标为当前问题的证据不足，下一轮只显示更合适的检查；后者应直接拒绝执行。已经有副作用的误调用要保留记录，再核对实际状态和恢复方式。

工具很多时，先按身份和范围过滤，再按任务阶段、名称、描述或检索结果缩小候选集。可先提供简短目录，命中后再加载完整 schema。发现缓存要随许可和能力版本失效。小候选集节省 token，但也可能漏掉真正需要的能力，评测时应同时看误选和漏选。 [05 Context Engineering 的工具预算](../02-core-mechanisms/05-context-engineering.md#工具定义也占预算)

## 3. 执行、失败和重试

### 返回执行状态和业务结果

worker 用例成功运行，但断言没通过时，结果仍是一个有效的工具观测。本章把是否取得检查结果和断言是否通过分开：

```json
{
  "call_id": "c1",
  "tool_ok": true,
  "passed": false,
  "workspace_revision": 0,
  "expected_attempts": 3,
  "actual_attempts": 4,
  "evidence_ref": "run-18/verify-1"
}
```

工具契约可以约定结果状态、版本、摘要、关键观测和原始证据引用。生产中，模型看到的错误信息应简明、可操作，原始堆栈和长日志放在受控记录里。收到旧工作区版本的结果时，它可用于分析过程；当前完成判定需要查验适用版本的证据。

### 让失败指向下一步

| 观察 | 本轮可以怎么处理 |
| --- | --- |
| 输入形状或参数值错误 | 回填具体字段、允许值和失败原因。模型若修正参数，应提出新的调用 ID。 |
| 未授权或阶段不允许 | 记录拒绝。改走已经授权的读操作，或等待所需的用户决策。 |
| 检查确定尚未启动，问题是暂时性的 | 由运行时结合预算决定是否退避后再发起一次调用。 |
| 检查跑完但断言失败 | 使用失败证据定位或重规划。重复同一次检查前，先判断是否出现了新证据或状态变化。 |
| 写请求超时，结果未知 | 先查询操作记录、回执或目标版本，再决定后续动作。 |

错误里可以提供建议，但重试次数、超时、取消信号和副作用边界仍由执行器管理。给模型「请再试」的提示，只解决下一轮提议；它不保证重试安全。

### 有依赖的工具要等证据

不同资源上的独立只读检查可以并行。当前 worker 的修复有明确的因果顺序：`verify(版本 0) → inspect → 授权后的 edit → verify(版本 1)`。修改依赖定位证据，复测依赖新版本。即使模型在一次响应里同时提出编辑和验证，运行时也要等待写入结果，再安排验证。并行工具的结果可能乱序，按 `call_id` 关联，而不是按返回次序配对。

先标注工具会改变什么，再决定是否可以并行、取消或自动重试。读配置主要改变请求和审计记录；测试可能写临时产物或消耗共享资源；改配置则改变后续任务看到的真实状态。同一资源上的写操作应通过版本检查、串行队列或资源事务约束，并明确谁来处理执行到一半时的状态。取消等待响应也可能与工具端实际取消是两件事。

### 调用关联与业务幂等分别处理

| 标识 | 用途 |
| --- | --- |
| Agent `call_id` | 把模型发出的一条调用和它收到的结果配对 |
| MCP 的 JSON-RPC `id` | 把一次协议请求和对应响应配对 |
| 业务 `operation_id` 或幂等键 | 让执行端在进程重启或网络重试后识别同一逻辑操作 |

同 ID、同一已完成请求的回放可以复用记录；同 ID 变更工具名或参数应拒绝。对外部写操作，即使生成了新的 Agent 调用 ID，逻辑动作仍可能和上一条相同。只有执行端按约定识别同一业务操作，或能够查得上次结果，重试才有依据。实际并发系统还要原子登记进行中的请求、提交终态，并绑定身份、目标和参数。后续恢复见 [09 Runtime 与任务生命周期](../03-reliable-agents/09-agent-runtime-and-lifecycle.md)。

## 4. 手写一个本地工具闭环

先写一个 `verify_worker`，让它按固定名称调用预设检查。给它一个测试替身：`retry-limit` 执行成功但断言失败，`early-stop` 模拟检查未启动。再补上参数校验、许可检查和结果登记。建议按这个顺序观察：

1. 工具列表只展示本次允许的检查，模型提议 `retry-limit` 后收到 `tool_ok=true`、`passed=false`。
2. 把这个结果和调用一起交回下一轮，模拟模型根据失败证据提议 `inspect`。
3. 试着传数组、陌生检查名或未授权的合法检查，确认处理函数没被调用。
4. 重放同一个调用，确认记录中的结果被复用；保留 ID 但换参数，确认返回冲突。

写完后可对照下方参考实现。保存为 `tool_registry_lab.py`，运行 `python3 tool_registry_lab.py`。它为一个固定工作区版本、一次固定许可的运行维护内存调用记录。没有任何可运行的检查时，发现阶段省略工具定义。工具校验只实现上面那个窄 schema，测试替身和下一轮提议也都是确定性的。

```python
import json
import unittest


class CheckUnavailable(Exception):
    """The runner confirmed that the check could not start."""


class VerifyRegistry:
    def __init__(self, checks, *, allowed_checks, workspace_revision):
        self.checks = dict(checks)
        self.allowed_checks = frozenset(allowed_checks)
        self.workspace_revision = workspace_revision
        self.records = {}

    def describe(self):
        available_checks = sorted(self.allowed_checks & self.checks.keys())
        if not available_checks:
            return None
        return {
            "name": "verify_worker",
            "description": "Run a registered worker retry check.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "check": {
                        "type": "string",
                        "enum": available_checks,
                    },
                },
                "required": ["check"],
                "additionalProperties": False,
            },
        }

    def dispatch(self, call_id, name, arguments):
        if not isinstance(call_id, str) or not call_id:
            return {"ok": False, "reason": "invalid_call_id"}

        # The adapter has already decoded a JSON request.
        signature = json.dumps([name, arguments], sort_keys=True)
        if call_id in self.records:
            previous, result = self.records[call_id]
            if signature != previous:
                return {"call_id": call_id, "ok": False, "reason": "call_id_conflict"}
            return result.copy()

        result = self._execute(name, arguments)
        result["call_id"] = call_id
        self.records[call_id] = (signature, result)
        return result.copy()

    def _execute(self, name, arguments):
        if name != "verify_worker":
            return {"ok": False, "reason": "unknown_tool"}
        if not isinstance(arguments, dict) or arguments.keys() != {"check"}:
            return {"ok": False, "reason": "invalid_arguments"}

        check = arguments["check"]
        if not isinstance(check, str):
            return {"ok": False, "reason": "invalid_check_type"}
        if check not in self.checks:
            return {"ok": False, "reason": "unsupported_check"}
        if check not in self.allowed_checks:
            return {"ok": False, "reason": "not_authorized"}

        try:
            passed = self.checks[check]()
        except CheckUnavailable:
            return {"ok": False, "reason": "check_could_not_start"}
        return {"ok": True, "passed": passed, "workspace_revision": self.workspace_revision}


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.invocations = []

        def retry_limit():
            self.invocations.append("retry-limit")
            return False

        def early_stop():
            raise CheckUnavailable("test runner unavailable")

        self.checks = {"retry-limit": retry_limit, "early-stop": early_stop}
        self.registry = VerifyRegistry(
            self.checks, allowed_checks=self.checks, workspace_revision=0
        )

    def test_tool_result_guides_the_next_step(self):
        call = {"call_id": "c1", "name": "verify_worker", "arguments": {"check": "retry-limit"}}
        result = self.registry.dispatch(**call)
        history = [call, result]

        def propose_next_action(items):
            observed = items[-1]
            if observed["call_id"] == items[-2]["call_id"] and observed["ok"] and not observed["passed"]:
                return "inspect"
            return "review_result"

        self.assertEqual(history[-1], {
            "call_id": "c1", "ok": True, "passed": False, "workspace_revision": 0
        })
        self.assertEqual(propose_next_action(history), "inspect")

    def test_discovery_and_dispatch_respect_run_scope(self):
        restricted = VerifyRegistry(
            self.checks, allowed_checks={"early-stop"}, workspace_revision=0
        )
        self.assertEqual(restricted.describe()["inputSchema"]["properties"]["check"]["enum"],
                         ["early-stop"])
        result = restricted.dispatch("c1", "verify_worker", {"check": "retry-limit"})
        self.assertEqual(result["reason"], "not_authorized")
        self.assertEqual(self.invocations, [])

    def test_discovery_omits_tools_with_no_allowed_checks(self):
        restricted = VerifyRegistry(self.checks, allowed_checks=(), workspace_revision=0)
        self.assertIsNone(restricted.describe())

    def test_malformed_parameter_never_runs_check(self):
        for call_id, arguments, reason in [
            ("c1", ["retry-limit"], "invalid_arguments"),
            ("c2", {"check": ["retry-limit"]}, "invalid_check_type"),
            ("c3", {"check": "retry-limit", "extra": True}, "invalid_arguments"),
        ]:
            with self.subTest(call_id=call_id):
                result = self.registry.dispatch(call_id, "verify_worker", arguments)
                self.assertEqual(result["reason"], reason)
        self.assertEqual(self.invocations, [])

    def test_unknown_tool_never_runs_check(self):
        result = self.registry.dispatch("c1", "unregistered_tool", {"check": "retry-limit"})
        self.assertEqual(result["reason"], "unknown_tool")
        self.assertEqual(self.invocations, [])

    def test_rejected_request_replays_and_correction_needs_new_id(self):
        bad = {"check": "other"}
        good = {"check": "retry-limit"}
        first = self.registry.dispatch("c1", "verify_worker", bad)
        self.assertEqual(first["reason"], "unsupported_check")
        self.assertEqual(self.registry.dispatch("c1", "verify_worker", bad), first)
        self.assertEqual(self.registry.dispatch("c1", "verify_worker", good)["reason"],
                         "call_id_conflict")
        self.assertEqual(self.invocations, [])
        self.assertTrue(self.registry.dispatch("c2", "verify_worker", good)["ok"])

    def test_same_call_replays_without_executing_again(self):
        args = {"check": "retry-limit"}
        first = self.registry.dispatch("c1", "verify_worker", args)
        self.assertEqual(self.registry.dispatch("c1", "verify_worker", args), first)
        self.assertEqual(self.invocations, ["retry-limit"])

    def test_start_failure_has_no_business_result(self):
        result = self.registry.dispatch("c1", "verify_worker", {"check": "early-stop"})
        self.assertEqual(result["reason"], "check_could_not_start")
        self.assertNotIn("passed", result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
```

练习里的 `ok` 对应第 3 节示例的 `tool_ok`。修改完成后，可以把返回值送回第 02 章的循环，按相同的 `call_id` 追加到历史。若要在生产中跨任务保存调用记录，除了调用 ID，还需绑定请求主体和作用域；在返回旧记录前也要确认读取权限。此练习不跨用户、工作区版本或进程共享记录。

## 5. 把同一个能力接到 MCP

本地做法把 `verify_worker` 注册到当前进程。现在假设有多个宿主都要使用 worker 检查服务。MCP 是客户端与能力提供方之间的接口协议，约定能力发现、请求、响应和传输等行为。模型仍可以通过 Function Calling 提出调用，宿主决定把这项调用路由到本地函数还是 MCP Client。宿主也可以由用户界面或程序直接调用 MCP 工具。 [MCP 架构说明](https://modelcontextprotocol.io/docs/2026-07-28/learn/architecture)

| 角色 | 在同一个例子里做什么 |
| --- | --- |
| Host | 承接用户任务，管理多个客户端，选择给模型展示哪些工具，并在发起前核对用户和任务许可 |
| Client | 负责与一个 Server 通信，发现能力，发送请求，并将协议结果交回 Host |
| Server | 提供工具等能力，验证请求和目标权限，调用实际检查实现并包装结果 |

本章的安全边界分两处。Host 的授权约束「这个 Agent 在本任务能做什么」，Server 的业务授权约束「这个调用主体能访问哪个实际资源」。成功连接或发现工具只说明协议一部分正常。读取、写入和跨项目访问各有权限，Server 要按其可信身份与业务范围检查。

| MCP 能力 | worker 例子 | 应如何理解 |
| --- | --- | --- |
| Tools | `verify_worker` | 运行一个动作，返回结构化观测 |
| Resources | 可读取的重试规范或已有报告 | 向宿主提供可选的上下文数据，是否进入模型由宿主决定 |
| Prompts | 「排查 worker 重试」的交互模板 | 可由宿主向用户提供的复用入口，并按参数生成消息 |

### 先识别版本，再沿一次请求读下去

MCP 的接入顺序取决于版本。`2026-07-28` 版在每次请求中声明协议版本与客户端能力，客户端可先用 `server/discover` 查询 Server 支持的版本与能力。`2025-11-25` 版采用 `initialize` 和 `notifications/initialized`，之后再进行工具发现和调用。SDK 或宿主支持哪一种，需要用实际请求核对。 [逐请求版本规范](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning) · [旧版生命周期规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)

以 `2026-07-28` 版为例，按下面三步看同一个调用。

1. Client 确认版本与 `tools` 能力，通过 `tools/list` 取得名称与 `inputSchema`。Host 把符合任务范围的工具定义转换成模型可读的格式。
2. 模型提出 Agent 调用 `c1` 后，Host 核对权限并安排分发。Client 用另一枚协议标识 `21` 调用 `tools/call`，在本地记录 `c1 ↔ 21`。
3. Server 返回 `21` 的结果。Client 配对响应，Host 再转换成带 `c1` 的工具结果交给 Loop。若丢失响应，要按实际操作类别查询或重试，不能凭协议 ID 推断业务没有执行。

这是第 2 步的 JSON-RPC 请求体。HTTP 绑定还需要满足该版本的请求头要求。

```json
{
  "jsonrpc": "2.0",
  "id": 21,
  "method": "tools/call",
  "params": {
    "name": "verify_worker",
    "arguments": {"check": "retry-limit"},
    "_meta": {
      "io.modelcontextprotocol/protocolVersion": "2026-07-28",
      "io.modelcontextprotocol/clientInfo": {"name": "worker-study", "version": "1.0"},
      "io.modelcontextprotocol/clientCapabilities": {}
    }
  }
}
```

同一个用例可能得到以下响应。本工具将「测试跑完，断言失败」作为已完成的业务观测返回，因此 `isError` 为 `false`，`passed` 为 `false`。若检查无法启动，可以用 `isError` 为 `true` 的工具执行错误。未知工具或格式错误的 RPC，则按协议错误处理。`resultType` 表示协议结果的形态，也独立于业务是否通过。 [MCP Tools 规范](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)

```json
{
  "jsonrpc": "2.0",
  "id": 21,
  "result": {
    "resultType": "complete",
    "isError": false,
    "content": [{"type": "text", "text": "retry-limit failed: expected 3 attempts, observed 4."}],
    "structuredContent": {
      "passed": false,
      "workspace_revision": 0,
      "expected_attempts": 3,
      "actual_attempts": 4
    }
  }
}
```

### 传输怎么选，授权放在哪里

- **stdio** 适合宿主启动本地子进程，通过标准输入输出交换协议消息。程序日志放在 stderr，stdout 保持为协议消息流。工具进程可访问哪些文件、网络和凭据，取决于实际启动环境与隔离设置。 [MCP 传输概览](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports)
- **Streamable HTTP** 适合独立服务。对上面的调用，`2026-07-28` 版 HTTP 绑定要求携带 `MCP-Protocol-Version: 2026-07-28`、`Mcp-Method: tools/call` 和 `Mcp-Name: verify_worker`，以及文档要求的内容协商头。客户端凭适当的认证材料调用，服务端还需按主体、范围和资源检查实际业务权限。 [Streamable HTTP 规范](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)

连接重启后，根据所用协议版本恢复通信和能力发现。业务任务进度与写入回执由应用保存，能力列表缓存不能当作当前授权。`2026-07-28` 版协议按请求携带版本和能力；若工具需要跨请求关联业务对象，应使用服务端定义的明确标识。 [MCP 基础协议](https://modelcontextprotocol.io/specification/2026-07-28/basic/index)

## 6. 把已有系统封装成可复用的工具

假设 worker 系统已有一个读取当前重试配置的业务接口，想让多个 Agent 使用它。先从一个边界清楚的只读工具开始：

1. **选择稳定的业务动作。** 例如 `get_worker_retry_policy`，明确输入标识、作用域、返回配置及证据版本。复用已有服务的权限和业务逻辑。
2. **写一层能力适配器。** 将协议中的工具名称与参数映射到已有接口，把鉴权主体交给业务层，区分无记录、无权限、依赖失败和正常返回。响应保留版本与出处，模型不用从大段日志猜值。
3. **接入宿主验证一轮。** 按所选版本确认发现与调用，测试正常结果、错误输入、作用域拒绝和超时。如果增加写能力，再为写入设计确认、版本和业务幂等，而不是直接复用只读重试规则。
4. **用同一个场景比较本地与 MCP。** 两条路径应给出相同的业务结论，协议路径额外带来连接、权限传递和部署维护。用证据决定是否值得把能力对外发布。

| 方式 | 何时适用 | 在 worker 案例里可以怎样组合 |
| --- | --- | --- |
| 进程内工具 | 一个应用拥有执行环境，契约可同仓维护 | 本章的 `verify_worker` 直接调用注册函数 |
| CLI | 已有可独立运行的命令，需要人或脚本复用 | 工具适配器按固定参数运行 worker 测试命令，解析其退出状态 |
| MCP | 同一能力需要被多个宿主发现和调用 | Server 暴露配置查询，Host 保留本任务的工具选择与许可 |
| Skill | 多轮工作需要复用排查经验、步骤和参考资料 | 排查 Skill 指导先复现、再定位、最后验收，可使用本地工具或 MCP 工具 |

Skill 对应的是可复用任务方法，可能只提供指导，也可能依次使用多个工具。一个完整的管理流程包括按项目和权限查找候选 Skill、先暴露简介、命中后加载正文和按需引用、对脚本另外授权、记录版本并测试该加载与不该加载的情形。工具执行仍走 Host 或 Harness 的调度。第 07 章会继续展开 Skill 的组织与生命周期。 [07 Skills 与知识工程](../02-core-mechanisms/07-skills-and-knowledge-engineering.md#1-把可复用的工作方法写出来)

## 7. 用结果验证工具设计

把同一组任务用在本地实现和 MCP 适配器上。先核对它们都能复现 worker 的失败证据，再按下表检查程序行为。节省了调用次数也要看最后有没有完成用户目标。

| 检查项 | 通过条件 |
| --- | --- |
| 选择和参数 | 用对检查名，字段合规，语义与任务一致 |
| 看见与执行 | 工具发现按本次范围过滤，即使收到直接调用也会核对许可 |
| 错误恢复 | 畸形请求未运行；修正参数后按新 ID 执行；已完成的回放不重复运行 |
| 结果质量 | 未启动、断言失败、结果未知可区分；有版本和可追溯证据 |
| 多步行为 | 先定位再编辑，拿到新版本后验证，最终以真实结果验收 |
| MCP 接入 | 确认所用版本、发现结果、调用配对、错误转换和端到端权限；另记网络延迟或重连开销 |

本章的 Python 练习验证本地契约。MCP 部分提供可手工追踪的协议示例，真实接入应选定 Server、Client 和协议版本，补跑上表的端到端检查。

进入 [04 Planning 与决策系统](../02-core-mechanisms/04-planning-and-decision-systems.md#接续实验) 时，使用 [02 的完整 Harness](02-agent-loop.md#09-实践任务) 保存的 `mini_harness.py`。04 沿用 02 的 `verify` 和 `inspect`，再注入 `inspect_config`、`edit_config`，让 Planner 根据工作区观测换一条修复路径。本章的 `verify_worker` 在 `tool_registry_lab.py` 中单独练习；以后接入这种通用工具接口时，可以把它的结果适配成 Loop 使用的 `Observation`。
