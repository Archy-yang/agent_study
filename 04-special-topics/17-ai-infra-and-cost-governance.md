# 17 AI Infra 与成本治理

[知识体系总纲](../agent-engineering-knowledge-system.md#17-ai-infra-与成本治理) · [16 Agent Platform](16-agent-platform-engineering.md) · [11 评测与可观测性](../03-reliable-agents/11-agent-evaluation-and-observability.md) · [18 LLM 基础原理](../reference/18-llm-fundamentals.md)

worker 的日志显示持续失败时执行了 4 次。Agent 要请模型判断下一步该读循环边界还是有效配置。主模型在返回可用提议之前超时，网关改用备用模型，得到 `inspect_config`。工具查完配置，Agent 又调用模型生成一份诊断报告。与此同时，主模型的用量记录在任务完成后才送达，备用模型的用量消息还发生了一次重投。

本章围绕这条链路解决两件事：**什么情况下能回退到另一模型，以及一次任务的完整费用怎样算**。把费用只记在成功返回的模型上会漏掉前一次尝试；按用量事件条数累加，又会让重投变成重复费用。

## 1. 模型网关在 Agent 与推理服务之间做什么

| 组件 | 职责 | worker 案例 |
| --- | --- | --- |
| Agent Harness | 构建上下文、执行授权工具、判断任务是否完成 | 决定传哪些日志，核验 `inspect_config` 的权限，按真实结果验收 |
| 模型网关 | 识别租户与预算，选择路由，发起每次尝试，记录错误和用量 | 为一次诊断调用登记主模型与备用模型的请求，并把它们归到同一任务 |
| Provider Adapter | 将消息、工具定义、结构化输出、流式事件、错误和用量映射成内部字段，保留必要的原始信息 | 将模型提议转成 Harness 能理解的调用，并保留供应商请求 ID 与原始用量口径 |
| Provider 或自建推理服务 | 运行模型并返回结果、流式内容和可获得的用量 | 返回配置检查提议，或在处理一部分输入输出后超时 |

统一 API 可以约定 `generate`、流式事件、结束原因与错误分类。每种模型支持的工具能力、Schema 子集、上下文限制、取消行为和用量字段应单独声明。不能无损映射的特性应明确标出。例如，适配器若发现目标模型无法返回任务要求的工具参数，网关应在发送前排除它。模型生成了一条工具提议，并不意味着网关可以替 Harness 运行它。 [03 Tool Engineering 与 MCP](../01-first-agent/03-tool-engineering-and-mcp.md)

## 2. 先筛路由，再决定能否回退

### 用硬条件筛选，再比较可行候选

这次诊断的日志只能发往允许区域，模型必须支持结构化工具调用，且上下文和输出窗口能够容纳当前请求。选型时先核对 Project/租户的供应商许可、数据边界、模型能力和上线版本，再在可行候选中比较质量、剩余时延、健康状态和任务预算。

| 候选 | 观察 | 网关决定 |
| --- | --- | --- |
| 主模型 | 合规，支持工具调用，优先级最高 | 先尝试，把本次供应商请求绑定到任务 |
| 备用模型 | 同样合规，支持所需工具契约 | 主路超时且仍满足回退条件时尝试 |
| 价格很低的外区模型 | 数据边界不匹配 | 筛除 |
| 本区文本模型 | 能输出报告，但当前轮要求结构化工具调用 | 当前轮筛除，可在获准的报告阶段单独考虑 |

能力清单要按具体模型版本和路由更新，通过小样本验证工具协议、上下文与结构化输出。不要根据模型商品名推断某个地域或版本也满足能力要求。

### 回退前确认失败发生在哪一步

| 观察 | 能否考虑回退 |
| --- | --- |
| 主路超时、过载或暂时不可用，且未向工具执行器提交动作 | 有剩余时间和预算时，从次选路由发起新的模型尝试。旧尝试的用量仍要保留或等待对账。 |
| 参数不合法、没有许可或数据区域不合规 | 先修复输入或停在策略边界。换模型无法补足权限与数据要求。 |
| 输出已发送给用户一部分，但尚未执行工具 | 结束或标记中断的旧输出，再开启新结果。上层需要区分两次流，不能把它们拼成一个完整答案。 |
| 工具写入已经提交，或者提交结果未知 | 先让 Runtime 按操作 ID 核对回执与资源状态。不能把整轮当作没执行，再让另一个模型重跑写动作。 |
| 模型成功返回，但结论未通过 worker 的真实验收 | 由任务逻辑重新诊断或停止。接口成功率与业务完成率分别记录。 |

回退前要从任务总时限中扣掉已等待的时间，评估剩余预算和候选健康。供应商超时并不证明没有生成或处理 token；可以不再采用它的输出，但需要继续对账。若需要对同一次外部 API 请求做幂等重试，还需确认该 API 实际支持的标识和语义。换供应商的一次新尝试，会有新的账本条目。 [09 的外部副作用与重复执行控制](../03-reliable-agents/09-agent-runtime-and-lifecycle.md#没查到回执时哪些证据够用)

### 控制的是整项任务，不是一条最便宜的请求

将可稳定验证的提取或报告格式化交给轻量模型，把需要解释冲突证据、决定下一步工具的阶段交给更合适的模型。阶段模型不同，但数据边界和业务验收仍共用。任务 Token 预算需覆盖初次推理、补查、重试与回退。可以先预留输出与候选回退的额度，再按实际用量对账。通过裁剪无关日志、合并必要观测和稳定前缀减少重复输入，不能裁掉定位失败所需的条件。 [05 Context Engineering 的预算](../02-core-mechanisms/05-context-engineering.md#3-预算保留和按需读取)

## 3. 从每次模型尝试核算任务费用

### 一次任务包含多轮逻辑调用，每轮可能有多次尝试

| ID 层级 | 用途 | 本例 |
| --- | --- | --- |
| `tenant / task_id / run_id` | 在租户内归集整项任务，同时保留每次运行和恢复的边界 | `team-a / worker-fix / run-1` |
| `call_id` | 标识一次逻辑模型调用 | `diagnose` 提议工具，`report` 生成诊断报告 |
| `attempt_id` | 标识网关每次实际向某个模型发起的供应商尝试 | `a1` 主路、`a2` 回退、`a3` 报告 |
| `provider / billing_scope / provider_request_id` | 关联供应商最终用量；命名空间以供应商实际保证的唯一性为准 | Alpha 的 `req-1` 与 Beta 的 `req-1` 是两次独立尝试 |

网关在发请求前登记任务与尝试，绑定发起当时的模型、价目版本与计费口径。收到上游 ID 后记录回查映射。调用终态可以是 `timeout` 或 `ok`，用量状态仍可为 `pending`。流式响应、回调或账单核对后来产生的最终记录，按上游命名空间关联到原尝试。如果超时发生在收到上游 ID 之前，先保留本地尝试和可归因的请求标识。暂时无法匹配的用量留待对账，任务结束也不能把这笔待核用量改成零。

### 先把 Token 变成互斥的计价桶

实际供应商 API 的字段经常语义不同。OpenAI 的文档展示过 `input_tokens` 为总输入，缓存读、缓存写是它的子集。Claude 的文档示例把普通输入、缓存读和缓存创建作为分开的字段，需要相加才是总输入。实际适配按端点、模型与版本核对，必要时保留缓存写入的生命周期分桶。输出也要按供应商的总量或子项定义核算；例如推理 token 若已在输出总数中，不应另加一次。 [OpenAI Prompt Caching](https://developers.openai.com/api/docs/guides/prompt-caching) · [Claude Prompt Caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)

下面的模拟用量已经分为四个互斥桶。每百万 Token 价格是教学假设，Alpha 的普通输入、缓存读、缓存写、输出费率分别为 4、1、5、12，Beta 分别为 2、0.5、2.5、8。金额按每次尝试的价目计算，汇总前不把很小的金额四舍五入到分。

| 尝试 | 调用结果 | 普通输入 | 缓存读 | 缓存写 | 输出 | 费用 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `a1` · Alpha 诊断 | 超时，用量稍后到达 | 1,400 | 800 | 200 | 120 | 0.00884 |
| `a2` · Beta 回退 | 返回检查配置的提议 | 2,000 | 500 | 100 | 160 | 0.00578 |
| `a3` · Beta 报告 | 完成诊断报告 | 1,100 | 700 | 0 | 90 | 0.00327 |
| **同一任务合计** | **两次逻辑调用、三次尝试** | **4,500** | **2,000** | **300** | **370** | **0.01789** |

总输入是 6,800，已含缓存读和缓存写。Alpha 用量未到达前，只能报告「已知费用为 0.00905，另有 1 次尝试待核」，不能把待核填成零耗用。Alpha 的确认用量到账后，任务金额才从暂计的 0.00905 更新为 0.01789。各桶仍要保留，才能核对缓存命中以及费用为何变化。

### 防漏记与防重记在同一张账本上处理

| 情况 | 记账规则 |
| --- | --- |
| 用户或模型重启后，同一任务有新的 `run_id` | 保留按运行看明细的能力，同时按租户与 `task_id` 汇总 |
| 一次逻辑调用发生回退 | 每个上游尝试单独登记；报告只看成功结果时也要包含此前失败尝试的确认费用 |
| 最终用量经流、回调或对账重复出现 | 使用稳定上游身份查同一个尝试，只应用一次相同的最终用量快照 |
| 同一上游请求收到不同的最终计量 | 标记冲突供核验。已记记录与修正应有清晰的版本或调整流水，避免直接累计两份全量 |
| 供应商发送的是增量或累计中间值 | 先确认事件语义，增量按事件身份去重后累加；累计值按快照更新。需要分清最终记录与中间记录 |
| 只有账户总账，缺单请求关联 | 总账仍可对账，无法证实的任务归属留在未分配明细，不能编造请求级费用 |

本章账本只接收**最终累计快照**，相同快照幂等，冲突进入人工或上游核验，未覆盖供应商增量和退款调整。第 16 章的槽位预留随任务终态结算，本章每条真实消费可以在终态后补记；它们分别回答资源是否占用和费用是否已经发生。 [16 Agent Platform Engineering](16-agent-platform-engineering.md#2-从接单到调度先留位置再运行)

## 4. 让质量、延迟和成本在同一张表里可比

先用同一组 worker 诊断任务判断方案是否满足业务质量和 SLO。例如配置根因是否识别正确、工具是否越权、最终版本是否通过验收、P95 端到端延迟和失败率是否达标。然后比较每项合格交付的费用。用「任务总费用 ÷ 合格交付数」时，费用分子包含失败尝试和未交付任务的消耗；若没有合格交付，单位费用应记为不可定义，另报总花费和失败原因。

| 可选调整 | 可能的收益 | 需要检查的反面 |
| --- | --- | --- |
| 只为开放诊断使用强模型，其余由轻模型处理 | 固定流程的请求成本降低 | 轻模型有无漏掉关键证据，是否因此频繁二次提问 |
| 主路健康下降时回退 | 保更多任务有结果 | 双方都可能产生费用，任务尾延迟受到等待和重试影响 |
| 缩短输入或复用稳定前缀 | 减少首 Token 延迟或普通输入费用 | 被删证据是否影响工具选择，实际缓存命中是否改善 |
| 提高执行并发以提高利用率 | 可能提升吞吐 | 排队、显存压力和限流是否拖慢高优先级任务 |

模型请求可以按租户、模型、优先级、并发、请求率和 Token 预算限流。流式传输遇到慢客户端时，用有界缓冲与背压，资源保护策略需要区分可重新生成的展示增量和不能丢的工具/状态记录。服务拥塞时，用排队年龄、等待请求、KV 内存使用、被抢占请求及超时率决定是否收紧并发。动态限流要区分交互与批处理预算，并对阈值抖动留缓冲。

延迟测量同时记录排队、首 Token 延迟（TTFT）、输出 Token 间隔或平均 TPOT、端到端时间、吞吐和失败率。回退时把两次尝试与中间等待计入任务的端到端时间，不能用备用模型单次延迟代替。TTFT 和 TPOT 的起止口径按采集端和推理服务版本核对。第 11 章的 Trace 可以用同一个任务 ID 把这些区间与输出质量、缓存命中和计费桶对起来。 [vLLM Metrics](https://docs.vllm.ai/en/latest/design/metrics/) · [11 Agent Evaluation 与 Observability](../03-reliable-agents/11-agent-evaluation-and-observability.md#4-让-trace-支持排障成本分析和回放)

## 5. 自建推理时再看 GPU 和服务瓶颈

vLLM 是自建推理服务的一种实现。以自回归生成看，Prefill 处理输入并产生初始状态，Decode 继续生成输出。Continuous Batching 在调度过程中动态加入和移出序列，减少短请求完成后等待整批结束的浪费。把 Prefill 和 Decode 分开部署，可以按不同负载分别调度，代价包括传输 KV 状态、跨节点排队以及部署复杂度。长上下文与短交互如何共享资源，要用该部署版本的真实指标验证。 [vLLM 指标与推理阶段说明](https://docs.vllm.ai/en/latest/design/metrics/) · [DistServe 的 Prefill／Decode 分离实验](https://arxiv.org/abs/2401.09670)

KV Cache 保存已经处理过的 token 的 Key/Value。估算单序列逻辑大小时，可用 `2 × 层数 × token 数 × 每层 KV head 数 × head 维度 × 每元素字节数`；其中 2 代表 Key 和 Value。实际显存受精度、并发、分片、块分配、共享前缀和实现影响。前缀缓存可以跨符合条件的请求复用 Prefill 的 KV 计算，不能直接消除后续 Decode 的生成工作。回退到另一模型或实例后，以它实际返回的用量为准，不把原路由的缓存命中沿用给新路由。 [18 的 Prefill、Decode 与 KV Cache](../reference/18-llm-fundamentals.md#同一个请求里首个输出与后续输出的工作不同) · [vLLM Automatic Prefix Caching](https://docs.vllm.ai/en/latest/features/automatic_prefix_caching/)

GPU 调度同时考虑显存、算力、支持的精度、卡型与跨卡通信拓扑，任务可能先卡在 CPU 预处理、I/O 或排队。申请到 GPU 不代表 GPU 已成为瓶颈。扩缩容前要看最老等待请求、到达速率、完成吞吐、显存压力、启动和预热时间。扩容前先检查容量短板在哪；缩容时停止给候选实例派新工作，等在途任务和检查点处理完成。用每个通过验收的任务或每有效小时音频为分母，比只看资源繁忙度更接近工程目标。

## 6. 手写路由与尝试级用量账本

先手算第 3 节的费用，再写三个查找：用任务 ID 列尝试、用上游请求身份查尝试、用价格快照算本次尝试的费用。接着模拟主模型超时、备用模型成功、下一调用生成报告。把主模型的用量留待最后送达，再将备用用量送两次，核对任务总额。

保存下面的代码为 `gateway_cost_lab.py`，用 Python 3.10 或更新版本运行 `python3 gateway_cost_lab.py --demo`。运行 `python3 gateway_cost_lab.py` 执行验收。本实验使用串行的本地模型替身、模拟用量和教学价格，按最终快照核算。整数 Token 和 `Decimal` 费率让计算结果可重现。模型预算在示例中简化为最大尝试次数，持久化、流传输和真实账单处理需要在生产适配层补齐。

```python
from dataclasses import dataclass, replace
from decimal import Decimal
import sys
import unittest


@dataclass(frozen=True)
class Usage:
    ordinary: int
    cache_read: int
    cache_write: int
    output: int

    def __post_init__(self):
        if any(type(value) is not int or value < 0
               for value in (self.ordinary, self.cache_read, self.cache_write, self.output)):
            raise ValueError("invalid token counters")


@dataclass(frozen=True)
class Price:
    version: str
    ordinary: Decimal
    cache_read: Decimal
    cache_write: Decimal
    output: Decimal

    def cost(self, usage):
        subtotal = (usage.ordinary * self.ordinary + usage.cache_read * self.cache_read
                    + usage.cache_write * self.cache_write + usage.output * self.output)
        return subtotal / Decimal(1_000_000)


@dataclass(frozen=True)
class Model:
    name: str
    provider: str
    billing_scope: str
    region: str
    supports_tools: bool
    input_includes_cache: bool
    price: Price


@dataclass(frozen=True)
class Call:
    tenant: str
    task_id: str
    run_id: str
    call_id: str
    region: str
    needs_tools: bool = True


@dataclass(frozen=True)
class Reply:
    request_id: str
    status: str
    raw_usage: dict | None = None
    action_committed: bool = False


@dataclass(frozen=True)
class Attempt:
    call: Call
    model: Model
    status: str = "started"
    provider_key: tuple[str, str, str] | None = None
    usage: Usage | None = None


class Ledger:
    def __init__(self):
        self.attempts = {}
        self.request_index = {}

    def begin(self, call, model):
        attempt_id = f"a{len(self.attempts) + 1}"
        self.attempts[attempt_id] = Attempt(call, model)
        return attempt_id

    def finish(self, attempt_id, reply):
        row = self.attempts[attempt_id]
        key = (row.model.provider, row.model.billing_scope, reply.request_id)
        owner = self.request_index.get(key)
        if owner is not None and owner != attempt_id:
            raise ValueError("upstream request already bound to another attempt")
        if row.provider_key is not None and (row.provider_key, row.status) != (key, reply.status):
            raise ValueError("attempt already finished with different metadata")
        self.attempts[attempt_id] = replace(row, status=reply.status, provider_key=key)
        self.request_index[key] = attempt_id
        return key

    def record_usage(self, provider_key, raw):
        attempt_id = self.request_index.get(provider_key)
        if attempt_id is None:
            raise ValueError("usage has no matched attempt")
        row = self.attempts[attempt_id]
        usage = Usage(raw["input"], raw["cache_read"], raw["cache_write"], raw["output"])
        if row.model.input_includes_cache:
            usage = replace(usage, ordinary=usage.ordinary - usage.cache_read - usage.cache_write)
        if row.usage is not None:
            if row.usage == usage:
                return "duplicate"
            raise ValueError("conflicting final usage")
        self.attempts[attempt_id] = replace(row, usage=usage)
        return "recorded"

    def task_total(self, tenant, task_id):
        rows = [row for row in self.attempts.values()
                if (row.call.tenant, row.call.task_id) == (tenant, task_id)]
        known = [row for row in rows if row.usage is not None]
        ordinary = sum(row.usage.ordinary for row in known)
        cache_read = sum(row.usage.cache_read for row in known)
        cache_write = sum(row.usage.cache_write for row in known)
        return {
            "attempts": len(rows),
            "pending": len(rows) - len(known),
            "input": ordinary + cache_read + cache_write,
            "ordinary": ordinary,
            "cache_read": cache_read,
            "cache_write": cache_write,
            "output": sum(row.usage.output for row in known),
            "known_cost": sum((row.model.price.cost(row.usage) for row in known), Decimal(0)),
        }


def invoke(call, routes, send, ledger, *, max_attempts=2):
    if max_attempts < 1:
        raise ValueError("attempt budget exhausted")
    eligible = [model for model in routes if model.region == call.region
                and (model.supports_tools or not call.needs_tools)]
    if not eligible:
        raise ValueError("no eligible route")

    for model in eligible[:max_attempts]:
        attempt_id = ledger.begin(call, model)
        reply = send(model, call)
        key = ledger.finish(attempt_id, reply)
        if reply.raw_usage is not None:
            ledger.record_usage(key, reply.raw_usage)
        if reply.status != "retryable_timeout" or reply.action_committed:
            return reply
    return reply


ALPHA = Model("alpha-main", "alpha", "team-account", "local-region", True, True,
              Price("alpha-v1", Decimal("4"), Decimal("1"), Decimal("5"), Decimal("12")))
BETA = Model("beta-backup", "beta", "team-account", "local-region", True, False,
             Price("beta-v1", Decimal("2"), Decimal("0.5"), Decimal("2.5"), Decimal("8")))
DIAGNOSE = Call("team-a", "worker-fix", "run-1", "diagnose", "local-region")
REPORT = replace(DIAGNOSE, call_id="report", needs_tools=False)

ALPHA_KEY = ("alpha", "team-account", "req-1")
BETA_KEY = ("beta", "team-account", "req-1")
ALPHA_LATE = {"input": 2400, "cache_read": 800, "cache_write": 200, "output": 120}
BETA_DIAGNOSE = {"input": 2000, "cache_read": 500, "cache_write": 100, "output": 160}
BETA_REPORT = {"input": 1100, "cache_read": 700, "cache_write": 0, "output": 90}


def scripted_provider(model, call):
    if model == ALPHA:
        return Reply("req-1", "retryable_timeout")
    if call.call_id == "diagnose":
        return Reply("req-1", "ok", BETA_DIAGNOSE)
    return Reply("req-2", "ok", BETA_REPORT)


def worker_run(ledger):
    diagnosis = invoke(DIAGNOSE, (ALPHA, BETA), scripted_provider, ledger)
    if diagnosis.status == "ok":
        invoke(REPORT, (BETA,), scripted_provider, ledger)
    return diagnosis


def demo():
    ledger = Ledger()
    worker_run(ledger)
    print("Before late usage:", ledger.task_total("team-a", "worker-fix"))
    ledger.record_usage(ALPHA_KEY, ALPHA_LATE)
    print("Repeated backup usage:", ledger.record_usage(BETA_KEY, BETA_DIAGNOSE))
    for attempt_id, attempt in ledger.attempts.items():
        print(attempt_id, attempt.call.call_id, attempt.model.name, attempt.status,
              attempt.usage, attempt.model.price.cost(attempt.usage))
    print("After reconciliation:", ledger.task_total("team-a", "worker-fix"))


class GatewayCostTests(unittest.TestCase):
    def test_fallback_and_report_aggregate_under_one_task(self):
        ledger = Ledger()
        self.assertEqual(worker_run(ledger).status, "ok")
        self.assertEqual([a.call.call_id for a in ledger.attempts.values()],
                         ["diagnose", "diagnose", "report"])
        ledger.record_usage(ALPHA_KEY, ALPHA_LATE)
        self.assertEqual(ledger.task_total("team-a", "worker-fix"), {
            "attempts": 3, "pending": 0, "input": 6800, "ordinary": 4500,
            "cache_read": 2000, "cache_write": 300, "output": 370,
            "known_cost": Decimal("0.01789"),
        })

    def test_late_and_duplicate_usage_do_not_turn_pending_into_zero_or_double_charge(self):
        ledger = Ledger()
        worker_run(ledger)
        before = ledger.task_total("team-a", "worker-fix")
        self.assertEqual((before["pending"], before["known_cost"]), (1, Decimal("0.00905")))
        self.assertEqual(ledger.record_usage(ALPHA_KEY, ALPHA_LATE), "recorded")
        settled = ledger.task_total("team-a", "worker-fix")
        self.assertEqual(ledger.record_usage(ALPHA_KEY, ALPHA_LATE), "duplicate")
        self.assertEqual(ledger.record_usage(BETA_KEY, BETA_DIAGNOSE), "duplicate")
        self.assertEqual(ledger.task_total("team-a", "worker-fix"), settled)

    def test_conflicting_unmatched_and_invalid_usage_do_not_change_totals(self):
        ledger = Ledger()
        worker_run(ledger)
        before = ledger.task_total("team-a", "worker-fix")
        with self.assertRaisesRegex(ValueError, "conflicting final usage"):
            ledger.record_usage(BETA_KEY, dict(BETA_DIAGNOSE, output=999))
        with self.assertRaisesRegex(ValueError, "no matched attempt"):
            ledger.record_usage(("beta", "other-account", "req-1"), BETA_DIAGNOSE)
        with self.assertRaisesRegex(ValueError, "invalid token counters"):
            ledger.record_usage(ALPHA_KEY, dict(ALPHA_LATE, input=5))
        with self.assertRaisesRegex(ValueError, "invalid token counters"):
            ledger.record_usage(ALPHA_KEY, dict(ALPHA_LATE, input=True, cache_read=0, cache_write=0))
        self.assertEqual(ledger.task_total("team-a", "worker-fix"), before)

    def test_upstream_identity_cannot_bind_twice_within_provider_scope(self):
        ledger = Ledger()
        worker_run(ledger)
        self.assertIn(ALPHA_KEY, ledger.request_index)
        self.assertIn(BETA_KEY, ledger.request_index)
        duplicate = ledger.begin(replace(DIAGNOSE, run_id="run-2"), BETA)
        with self.assertRaisesRegex(ValueError, "already bound"):
            ledger.finish(duplicate, Reply("req-1", "ok", BETA_DIAGNOSE))

    def test_only_eligible_routes_within_the_attempt_budget_are_used(self):
        ledger = Ledger()
        outside = replace(BETA, region="other-region")
        text_only = replace(BETA, supports_tools=False)
        result = invoke(DIAGNOSE, (outside, text_only, ALPHA, BETA),
                        scripted_provider, ledger, max_attempts=1)
        self.assertEqual(result.status, "retryable_timeout")
        self.assertEqual([a.model.name for a in ledger.attempts.values()], [ALPHA.name])

    def test_policy_denial_or_committed_action_does_not_fallback(self):
        for reply in (Reply("req-1", "policy_denied"),
                      Reply("req-1", "retryable_timeout", action_committed=True)):
            with self.subTest(reply=reply):
                ledger = Ledger()
                invoke(DIAGNOSE, (ALPHA, BETA), lambda _model, _call: reply, ledger)
                self.assertEqual(len(ledger.attempts), 1)

    def test_late_usage_uses_the_original_price_snapshot(self):
        ledger = Ledger()
        original = ledger.begin(DIAGNOSE, ALPHA)
        ledger.finish(original, Reply("req-1", "retryable_timeout"))
        revised = replace(ALPHA, price=replace(ALPHA.price, version="alpha-v2", ordinary=Decimal("8")))
        second = ledger.begin(replace(DIAGNOSE, run_id="run-2"), revised)
        new_key = ledger.finish(second, Reply("req-2", "ok"))
        ledger.record_usage(ALPHA_KEY, ALPHA_LATE)
        ledger.record_usage(new_key, ALPHA_LATE)
        self.assertEqual(ledger.attempts[original].model.price.cost(ledger.attempts[original].usage),
                         Decimal("0.00884"))
        self.assertEqual(ledger.task_total("team-a", "worker-fix")["known_cost"], Decimal("0.02328"))
        self.assertEqual(ledger.task_total("team-b", "worker-fix")["attempts"], 0)


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
```

演示的验收点是：任务完成后主模型仍待核，已知费用 0.00905；上游最终用量抵达、备用用量又重投一次后，任务总计 0.01789，三次尝试均已核对。回退改变实际使用的模型与尝试标识，原任务与原逻辑调用标识可以持续关联。

## 7. 选读练习 · ASR 队列的容量与单位成本

同样的计量思路也能用于语音 worker。假设 worker 正在处理一批音频，要比较两档并发配置。原始记录应区分入队、开始、结束（写回完成）和终止状态。端到端耗时从入队算起，实时率（RTF）可按处理耗时除以音频时长计算。单位成本用有效完成的音频时长做分母；失败任务消耗的 GPU 资源仍影响总成本。

保留以下 ASR CSV 练习供容量专题复用。保存为 `infra_bench_lab.py`，运行 `python3 infra_bench_lab.py` 跑验收；有合适的离线任务文件时，可用：

```bash
python3 infra_bench_lab.py --csv tasks.csv --window-seconds 600 --gpu-hours 0.166667 --gpu-hourly-price 2.0
```

CSV 表头为 `queued_at,start_at,end_at,audio_seconds,status`，前三项是同一观测窗口内的秒数。示例处理窗口中已经开始并终止的任务。窗口末仍排队或在途的任务数量和年龄需要单独记录，分析时一起看。

```python
import argparse
import csv
from math import ceil
from statistics import median
import sys
import unittest


def report(rows, *, window_seconds, gpu_hours, gpu_hourly_price):
    if not rows or window_seconds <= 0 or gpu_hours < 0 or gpu_hourly_price < 0:
        raise ValueError("invalid measurement window")
    for row in rows:
        if not 0 <= row["queued_at"] <= row["start_at"] <= row["end_at"] <= window_seconds:
            raise ValueError("timestamps must be in the same measurement window")
        if row["audio_seconds"] <= 0 or row["status"] not in {"ok", "failed", "timeout"}:
            raise ValueError("invalid task row")

    completed_latencies = sorted(
        row["end_at"] - row["queued_at"] for row in rows if row["status"] == "ok"
    )
    queue_wait = [row["start_at"] - row["queued_at"] for row in rows]
    audio_seconds = sum(row["audio_seconds"] for row in rows if row["status"] == "ok")
    completed_audio_hours = audio_seconds / 3600
    return {
        "submitted": len(rows),
        "completed": len(completed_latencies),
        "timeouts": sum(row["status"] == "timeout" for row in rows),
        "p95_completed_seconds": (
            completed_latencies[ceil(0.95 * len(completed_latencies)) - 1]
            if completed_latencies else None
        ),
        "p50_queue_seconds": median(queue_wait),
        "audio_seconds_per_second": audio_seconds / window_seconds,
        "gpu_cost_per_audio_hour": (
            gpu_hours * gpu_hourly_price / completed_audio_hours
            if completed_audio_hours else None
        ),
    }


def load_csv(path):
    with open(path, newline="", encoding="utf-8") as source:
        return [
            dict(status=row["status"], **{
                field: float(row[field])
                for field in ("queued_at", "start_at", "end_at", "audio_seconds")
            })
            for row in csv.DictReader(source)
        ]


class BenchmarkTests(unittest.TestCase):
    def test_failed_work_is_not_credited_as_audio_throughput(self):
        rows = [
            dict(status="ok", queued_at=0, start_at=1, end_at=4, audio_seconds=60),
            dict(status="ok", queued_at=1, start_at=4, end_at=8, audio_seconds=120),
            dict(status="timeout", queued_at=2, start_at=4, end_at=10, audio_seconds=200),
        ]
        actual = report(rows, window_seconds=10, gpu_hours=0.05, gpu_hourly_price=4)
        self.assertEqual((actual["submitted"], actual["completed"], actual["timeouts"]), (3, 2, 1))
        self.assertEqual(actual["p50_queue_seconds"], 2)
        self.assertEqual(actual["p95_completed_seconds"], 7)
        self.assertEqual(actual["audio_seconds_per_second"], 18)
        self.assertAlmostEqual(actual["gpu_cost_per_audio_hour"], 4)

    def test_all_failed_has_no_success_latency_or_unit_cost(self):
        row = dict(status="failed", queued_at=0, start_at=1, end_at=2, audio_seconds=60)
        actual = report([row], window_seconds=10, gpu_hours=0.05, gpu_hourly_price=4)
        self.assertIsNone(actual["p95_completed_seconds"])
        self.assertIsNone(actual["gpu_cost_per_audio_hour"])
        self.assertEqual(actual["audio_seconds_per_second"], 0)


if __name__ == "__main__":
    if "--csv" in sys.argv:
        parser = argparse.ArgumentParser()
        parser.add_argument("--csv", required=True)
        parser.add_argument("--window-seconds", type=float, required=True)
        parser.add_argument("--gpu-hours", type=float, required=True)
        parser.add_argument("--gpu-hourly-price", type=float, required=True)
        args = parser.parse_args()
        print(report(load_csv(args.csv), window_seconds=args.window_seconds,
                     gpu_hours=args.gpu_hours, gpu_hourly_price=args.gpu_hourly_price))
    else:
        unittest.main(verbosity=2)
```

做并发对照时，用相同音频分布和相同到达序列，先预热再采样。观察提交、完成、超时、端到端尾延迟、队列年龄、有效音频吞吐与 GPU 成本。没有实际压测样本或真实资源费率时，这个练习只验证计算和报告口径。
