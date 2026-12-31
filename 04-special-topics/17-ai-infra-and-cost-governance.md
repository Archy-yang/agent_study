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

### 把同一个工具提议接到两种模型协议

网关收到 worker 的 `inspect_config(resource="worker/retry.conf")` 提议。内部记录保留供应商、尝试 ID、上游调用 ID、工具名和结构化参数。工具结果仍由 Harness 决定是否产生。两种协议需要各自的适配器：

| 环节 | OpenAI Responses | Anthropic Messages（`anthropic-version: 2023-06-01`） |
| --- | --- | --- |
| 工具定义 | `type: function`，用 `parameters` 声明 Schema | 用 `input_schema` 声明 Schema |
| 完整提议 | `output` 的 `function_call` 条目提供 `call_id` 和 JSON 字符串 `arguments`。条目 ID 用于关联流事件，`call_id` 用于回填 | 在 `stop_reason: tool_use` 的消息中读取 `tool_use` 内容块，取块 ID 和对象 `input` |
| 流式组装 | 按 `output_index` 或条目 ID 聚合，一个条目的参数分片结束后暂存，确认响应正常完成才交付 | 按内容块 `index` 聚合 `input_json_delta`，等块结束、消息完整且确认 `tool_use` 后交付 |
| 回填工具结果 | 用 `function_call_output` 和原 `call_id` | 在用户消息的 `tool_result` 块中放原 `tool_use_id`，保留对应的 assistant 工具消息 |
| 用量 | `input_tokens` 已含 `input_tokens_details.cached_tokens`，入账前拆成普通输入和缓存读取 | 普通 `input_tokens`、`cache_read_input_tokens`、`cache_creation_input_tokens` 分开记账 |

流断开时，先记录尝试及已收到的证据。半段 JSON 要留在适配器内，不能执行。客户端主动取消时应停止读取并记录取消，能否取消上游计算由路由能力决定。资格判断也应区分参数错误、限流和瞬时网络错误。例如固定输入不合法应先修请求，限流则按延迟预算决定等待或回退。若已经交付工具提议，用执行端的状态与回执判断能否继续，第 3 节的账本仍记录每次真实模型尝试。第 6 节练习验证两种**已结束响应**的提议归一化与结果回填。 [OpenAI Function Calling](https://developers.openai.com/api/docs/guides/function-calling) · [OpenAI Responses 对象](https://developers.openai.com/api/reference/resources/responses/methods/retrieve) · [Anthropic Messages 流式事件](https://platform.claude.com/docs/en/build-with-claude/streaming) · [Anthropic 工具结果](https://platform.claude.com/docs/en/agents-and-tools/tool-use/implement-tool-use) · [Anthropic Prompt Caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)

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

基础尝试账本接收**最终累计快照**，相同快照幂等，冲突进入人工或上游核验。下节在它前面归并增量，在它后面生成租户入账流水。第 16 章的槽位预留随任务终态结算，本章每条真实消费可以在终态后补记。 [16 Agent Platform Engineering](16-agent-platform-engineering.md#2-从接单到调度先留位置再运行)

### 同一笔消费如何跨账期、退款和对账

还是 `team-a / worker-fix` 的三次模型尝试。教学例按租户 **UTC 自然月**结算，金额统一为 USD。每次尝试用发生时间和租户时区确定服务账期，保留发起时的价目。用量到达时间决定是否要补账，和付给供应商的账单月份也可能不同。

- **关账前**，已确认的用量按服务账期入账。关账时保存金额和待核尝试清单。6 月的两个 Beta 尝试合计 **0.00905**，主路 Alpha 超时，仍在待核清单中。
- **关账后**，迟到的 Alpha 正向调整入 7 月，记录原服务账期为 6 月，保留原价目和原尝试。这样可以重算 6 月实际成本，也可以复现此前签发的 6 月账单。
- **退款**作为有独立调整 ID 的负向流水，引用原扣款。假设供应商给 Beta 回退请求退款 **0.00100**，平台按约定原额返还租户，记入 7 月，同时关联 6 月消费。Token 用量和原始毛费用仍可审计。平台自担的补偿、供应商折扣和租户退款应按合同分别处理。

| 重放顺序 | 收到的记录 | 对账本的影响 |
| --- | --- | --- |
| 1 · 6 月关账 | Beta 两笔最终快照，Alpha 待核 | 6 月签发金额 **0.00905**，保留 1 笔待核 |
| 2 · 7 月先到序号 2 | Alpha 增量 `(400, 300, 200, 40)`，重投一次 | 按原请求和序号去重，缺序号 1，暂不入账 |
| 3 · 收齐序号 1 | Alpha 增量 `(1000, 500, 0, 80)`，供应商最终快照确认共 2 段和总量 `(1400, 800, 200, 120)` | 归并成 Alpha 唯一的最终用量，正向调整 **+0.00884**。最终快照重放不会再加一遍 |
| 4 · 收到退款 | Beta 回退请求的贷项 `credit-7`，重投一次 | 按供应商账务范围与调整 ID 去重，只记 **−0.00100** |
| 5 · 对供应商账单 | 各供应商提供 6 月消费明细，Beta 另提供 7 月贷项、指回 6 月消费 | 已匹配明细的净成本 **0.01689**，等于 6 月已签发 **0.00905** 加 7 月净调整 **0.00784** |

增量必须有稳定事件身份。本例供应商约定每次尝试从 1 开始连续编号，最终快照给出末序号和累计 Token，用来确认没有缺段。对于只发累计快照的接口，按版本覆盖投影或计算差额；不要把累计值当增量相加。对序号或调整 ID 相同而金额不同的记录保留冲突并核验。生产实现应把去重、账本写入和确认边界一起提交，避免进程在三者之间崩溃造成漏记。

对账时先按供应商、账户、币种和账单覆盖范围对齐，再逐行核对请求用量或贷项 ID 与金额。练习把两家账单以及 Beta 贷项中属于本任务的行归到同一个服务账期再比对。只在供应商账单出现的记录先列为未分配，账本有记录而账单没有的列为待供应商确认，已匹配但金额不同的逐笔查价目、分桶或调整。只有账户总额时只能核对总额，无法证明任务归属。税、汇率、阶梯折扣和供应商级分摊在独立科目核对。确认差额之后再入调整流水，不能把整张供应商账单再计一遍。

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

### KV Cache 分块怎么算

假设服务 worker 排障请求的模型有 32 层、每层 8 个 KV 头、每头 128 维，KV 使用 BF16。每个 Token 的逻辑 KV 容量是 `2 × 32 × 8 × 128 × 2 = 131072` 字节，即 **128 KiB**。实验设每块 16 个 Token，因此每块 **2 MiB**。输入 1001 Token、为输出预留 256 Token，需要向上取整到 **79 块、158 MiB**，尾块空 7 个位置。这里用最大输出做准入预留，实际分配可以随生成增加。

PagedAttention 用块表把一条序列的逻辑块映射到物理 KV 块，物理块可分散放置，无需为每条序列预找一段连续大区间。尾块舍入仍会占用空间。两条等长请求若无共享，需要 158 块、316 MiB。若同模型实例、同缓存作用域且实际命中同样的 512 Token 完整前缀，32 个块可共享，合计 **126 块、252 MiB**。未确认命中前按无共享做准入，避免把缓存命中当保证。 [PagedAttention 论文](https://arxiv.org/abs/2309.06180) · [vLLM 前缀缓存设计](https://docs.vllm.ai/en/latest/design/prefix_caching/)

### 从显存水位算到副本数

假设每个副本实际可用 **8 GiB 的 KV 池**，已扣除权重及运行缓冲，即 4096 块。将课堂准入上限定为 80%，向下取整是 3276 块，按每条 79 块可预留 **41 条并发请求**。第 42 条使预留数升到 3318 块，应排队或限流。生产系统须结合请求长度、输出预算、等待最久的请求、KV 抢占和尾延迟调门槛，不能把 41 条并发当成每秒吞吐。

再假设压测在相同流量构成下测出每个副本 **6 请求/秒**仍符合延迟目标，扩容计划只用该吞吐的 75%。18 请求/秒需要 `ceil(18 / 4.5) = 4` 个副本。若当前仅有 2 个副本、积压 48 条、扩容预热 20 秒，预热期净增 `(18 - 12) × 20 = 120` 条。4 个副本就绪后，净排空速率为 `24 - 18 = 6` 条/秒，理想情况下还要 **28 秒**追平。若交互请求此时已超出排队目标，先限制新增长输入或延后批量请求，不能只等副本就绪。实际观察完成速率和最老排队时长，队列持续低水位后再缩容并排空旧实例。

### 动态限流何时收紧和恢复

同一个模型副本接收两类 worker 请求。交互请求诊断单个 worker，批量请求汇总多次离线诊断。练习沿用 4096 块的 KV 池，两类请求都预留 79 块。每 5 秒读取一次当前 KV 预留块数与等待最久的交互请求年龄，队列为空时记 0。把相邻采样组成观察窗口，让瞬时流量和持续拥塞产生不同决策。

| 规则 | 触发条件 | 执行动作 |
| --- | --- | --- |
| 高水位 | KV 预留达到 75% **或**最老交互请求已等 2 秒，连续 2 次采样满足 | 收紧，只给交互请求分配新额度，批量请求返回延后信号 |
| 低水位 | KV 预留降到 60% 或更低，**且**最老交互请求等了 1 秒或更短，连续 3 次采样满足 | 恢复批量准入 |
| 硬上限 | 本次请求预留后会超过 3276 块 | 立即延后该请求，无需等待观察窗口，交互请求也受约束 |

高、低水位之间保留当前模式，未满足该档条件时把相应连续计数清零。不同的进入和退出阈值形成滞回区间，即使指标在 75% 附近来回越线，也不会立刻恢复批量流量。再用较长的恢复窗口确认压力确实消退。收紧只改变新请求的准入，已在执行的请求继续运行。生产准入需要用最新容量原子预留，指标缺失时不能把空值当低水位。

下表重放同一段压力记录。每次采样后，以相同顺序提交一条交互请求和一条批量请求。本轮已接受的预留会计入下一条请求的检查。下一次采样使用预先记录的压力快照，方便复现转换过程。

| 时间 | KV 已预留块数 | 最老交互请求 | 模式与准入结果 |
| ---: | ---: | ---: | --- |
| 10 秒 | 3100 | 0.9 秒 | 首次越过高水位，两条都准入 |
| 15 秒 | 3010 | 1.1 秒 | 回到中间区间，清零高水位计数，两条都准入 |
| 20 秒 | 3100 | 1.2 秒 | 再次越过 KV 高水位，两条都准入 |
| 25 秒 | 3000 | 2.1 秒 | 第二次连续高水位，本次由排队时间触发。交互准入，批量延后 |
| 35、40 秒 | 2400、2500 | 0.7、0.9 秒 | 先有一次低水位，随后 KV 回到中间区间，仍只接交互 |
| 45、50、55 秒 | 2400、2300、2200 | 0.9、0.8、0.8 秒 | 三次都满足低水位，55 秒恢复批量准入 |
| 60 秒 | 3240 | 0.9 秒 | 仍为正常模式，但 3240 + 79 超出硬上限，两条都延后 |

这些数值是课堂配置。用实际流量回放校准时，对照交互排队延迟、KV 抢占和批量延后时长。若长期只接交互，应从配额或调度上处理批量积压。

### 同一批 worker 请求怎样放到 GPU 上

沿用同一组 worker 排障请求。每条输入 1001 Token，最多再预留 256 Token，按 79 个逻辑 KV 块算。回放目标为 **18 请求/秒**，按整组 **40 条在途请求**留足 KV 空间。所有候选使用同一个模型、相同精度、同一批请求及相同的延迟目标。课堂假设有四张 24 GiB 卡，模型权重 12 GiB，每卡运行缓冲 4 GiB。

先看**每卡能不能装下**。单卡扣除权重和缓冲后剩 8 GiB 作为 KV 池，沿用 80% 准入上限可预留 41 条请求。四个独立副本各自复制 12 GiB 权重，请求只去其中一个副本。满载前提是路由能把 KV 预留和流量均匀分摊。两卡张量并行（TP=2）共同处理一条请求。在本算例中，权重均分为每卡 6 GiB，8 个 KV 头也各分 4 个，运行缓冲仍各留 4 GiB。于是每卡剩 14 GiB KV，每个逻辑块在每卡占 1 MiB。按两张卡中更紧的一张计算，一组可预留 145 条请求。真实实现可能复制部分权重、KV 头或工作缓冲，需核对逐卡峰值。 [vLLM 并行部署](https://docs.vllm.ai/en/latest/serving/parallelism_scaling/)

再看**在延迟目标内能完成多少请求**。假设同一回放测得单卡副本为 6 请求/秒、同节点 NVLink 的 TP=2 为 14、仅经 PCIe 的 TP=2 为 8。这三项是练习给定值，容量计划沿用 75% 的吞吐预算。卡间链路不会改变本算例里的理论 KV 空间，但 TP 要在推理过程中同步和交换中间结果，慢链路会吃掉吞吐及延迟预算。

| 放置方案 | 每卡 KV 池 | 整组 KV 准入量 | 计划吞吐（请求/秒） | 是否满足此工单 |
| --- | ---: | ---: | ---: | --- |
| 单卡，一个完整副本 | 8 GiB | 41 | 4.5 | 显存够，吞吐不够 |
| 四卡，四个独立副本 | 各 8 GiB | 164 | 18 | 满足，依赖路由均衡 |
| 两卡，一个 NVLink TP=2 组 | 各 14 GiB | 145 | 10.5 | KV 余量更大，吞吐仍不足 |
| 四卡，两组 TP=2，一组走 NVLink、一组走 PCIe | 各 14 GiB | 290 | 16.5 | 吞吐不足 |
| 四卡，两组 TP=2，两组都走 NVLink | 各 14 GiB | 290 | 21 | 若有两对可用快链路，则满足 |

假设现场只有 `GPU 0–1` 能通过 NVLink 组成一对，`GPU 2–3` 只能通过 PCIe。这个工单可选四个单卡副本。若换成两对 NVLink，相同四张卡就可以考虑两组 TP=2。若模型连权重和运行缓冲都放不进单卡，增加完整副本也无法启动，应先找能装下单个模型的卡型或满足拓扑要求的多卡组。

做实际放置时，先读取节点和 GPU 拓扑，将一组 TP 的设备一次性分配；分不出符合要求的卡组就排队或选另一条已验证路线。同节点也可能有不同的 PCIe 互联路径。可以用 `nvidia-smi topo -m` 查看实际路径，再用 NCCL 集合通信测试和同一批 worker 请求验证逐卡峰值、吞吐、尾延迟及路由倾斜。 [NVIDIA NCCL 拓扑与性能排查](https://docs.nvidia.com/deeplearning/nccl/user-guide/docs/troubleshooting/performance_and_tuning.html)

## 6. 手写路由与尝试级用量账本

先手算第 3 节的费用，再写三个查找：用任务 ID 列尝试、用上游请求身份查尝试、用价格快照算本次尝试的费用。接着模拟主模型超时、备用模型成功、下一调用生成报告。把主模型的用量留待最后送达，再将备用用量送两次，核对任务总额。

保存下面的代码为 `gateway_cost_lab.py`，用 Python 3.10 或更新版本运行 `python3 gateway_cost_lab.py --demo`。运行 `python3 gateway_cost_lab.py` 执行验收。本实验使用串行的本地模型替身、模拟用量和教学价格，按最终快照核算。整数 Token 和 `Decimal` 费率让计算结果可重现。模型预算在示例中简化为最大尝试次数，持久化、流传输和真实账单处理需要在生产适配层补齐。

再运行 `python3 gateway_cost_lab.py --protocol-capacity`，看两种协议如何得到相同工具动作、各自怎样回填原调用 ID，并核对每请求块数、并发、副本数与排空时间。本地使用响应夹具和假设的吞吐，练习不实际请求模型或分配 GPU。

运行 `python3 gateway_cost_lab.py --dynamic-limit` 重放动态限流。先手推 25 秒为什么会收紧、40 秒为什么还不能恢复，再核对 55 秒和 60 秒的准入记录。

运行 `python3 gateway_cost_lab.py --gpu-placement` 对照放置候选。先算每卡能留下多少 KV，再筛掉整组 KV 预留量或计划吞吐不足的方案。代码使用给定的拓扑与吞吐夹具，不分配 GPU。

本节末尾的 `platform_billing_lab.py` 接续尝试账本，用同一组 worker 记录重放租户月结与供应商对账。

```python
from dataclasses import dataclass, replace
from decimal import Decimal
import json
from math import ceil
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
        return self.record_final_usage(provider_key, usage)

    def record_final_usage(self, provider_key, usage):
        attempt_id = self.request_index[provider_key]
        row = self.attempts[attempt_id]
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


@dataclass(frozen=True)
class ToolProposal:
    provider_call_id: str
    name: str
    arguments: dict


OPENAI_RESPONSE = {
    "status": "completed",
    "output": [{"type": "function_call", "call_id": "call_worker", "name": "inspect_config",
                "arguments": '{"resource": "worker/retry.conf"}'}],
    "usage": {"input_tokens": 1001, "input_tokens_details": {"cached_tokens": 512},
              "output_tokens": 42},
}
ANTHROPIC_MESSAGE = {
    "stop_reason": "tool_use",
    "content": [{"type": "tool_use", "id": "toolu_worker", "name": "inspect_config",
                 "input": {"resource": "worker/retry.conf"}}],
    "usage": {"input_tokens": 489, "cache_read_input_tokens": 512, "output_tokens": 42},
}


def adapt_tool_response(provider, response):
    if provider == "openai" and response.get("status") == "completed":
        usage = response["usage"]
        proposals = tuple(
            ToolProposal(item["call_id"], item["name"], json.loads(item["arguments"]))
            for item in response["output"] if item["type"] == "function_call"
            and item.get("status", "completed") == "completed"
        )
        cached = usage.get("input_tokens_details", {}).get("cached_tokens", 0)
        counters = Usage(usage["input_tokens"] - cached, cached, 0, usage["output_tokens"])
    elif provider == "anthropic" and response.get("stop_reason") == "tool_use":
        usage = response["usage"]
        proposals = tuple(
            ToolProposal(item["id"], item["name"], item["input"])
            for item in response["content"] if item["type"] == "tool_use"
        )
        counters = Usage(usage["input_tokens"], usage.get("cache_read_input_tokens", 0),
                         usage.get("cache_creation_input_tokens", 0), usage["output_tokens"])
    else:
        raise ValueError("expected a complete tool response for a supported provider")

    if not proposals or any(not isinstance(proposal.arguments, dict) for proposal in proposals):
        raise ValueError("expected at least one tool proposal with object arguments")
    return proposals, counters


def tool_result_payload(provider, proposal, result_text):
    if provider == "openai":
        return {"type": "function_call_output", "call_id": proposal.provider_call_id,
                "output": result_text}
    if provider == "anthropic":
        return {"role": "user", "content": [{"type": "tool_result",
                "tool_use_id": proposal.provider_call_id, "content": result_text}]}
    raise ValueError("unsupported provider")


def worker_capacity():
    bytes_per_token = 2 * 32 * 8 * 128 * 2
    block_tokens = 16
    block_bytes = block_tokens * bytes_per_token
    blocks_per_request = ceil((1001 + 256) / block_tokens)
    shared_blocks = 512 // block_tokens
    pool_blocks = (8 * 1024**3) // block_bytes
    admitted_blocks = pool_blocks * 80 // 100
    arrival_rate, slo_rate = 18, 6
    replicas = ceil(arrival_rate / (slo_rate * 0.75))
    queued_after_warmup = 48 + (arrival_rate - 2 * slo_rate) * 20
    return {
        "block_bytes": block_bytes,
        "blocks_per_request": blocks_per_request,
        "unused_token_slots": blocks_per_request * block_tokens - (1001 + 256),
        "blocks_for_shared_pair": 2 * blocks_per_request - shared_blocks,
        "pool_blocks": pool_blocks,
        "admitted_blocks": admitted_blocks,
        "max_concurrent": admitted_blocks // blocks_per_request,
        "replicas": replicas,
        "queued_after_warmup": queued_after_warmup,
        "drain_seconds": queued_after_warmup / (replicas * slo_rate - arrival_rate),
    }


def protocol_capacity_demo():
    for provider, response in (("openai", OPENAI_RESPONSE), ("anthropic", ANTHROPIC_MESSAGE)):
        (proposal,), counters = adapt_tool_response(provider, response)
        print(provider, proposal, counters)
        # Illustrate the payload after the Harness has returned a tool result.
        print("tool result:", tool_result_payload(provider, proposal, "max_attempts=4"))
    print("Worker capacity:", worker_capacity())


# End-of-period samples at 5-second intervals: reserved KV blocks, queue age in ms.
WORKER_PRESSURE = (
    (2800, 800), (3100, 900), (3010, 1100), (3100, 1200),
    (3000, 2100), (2900, 1100), (2400, 700), (2500, 900),
    (2400, 900), (2300, 800), (2200, 800), (3240, 900),
)


def replay_worker_admission(samples):
    limits = worker_capacity()
    pool = limits["pool_blocks"]
    cap = limits["admitted_blocks"]
    request_blocks = limits["blocks_per_request"]
    high_samples = low_samples = 0
    tight = False

    for tick, (reserved, oldest_ms) in enumerate(samples, 1):
        high = reserved * 100 >= pool * 75 or oldest_ms >= 2000
        low = reserved * 100 <= pool * 60 and oldest_ms <= 1000
        high_samples = high_samples + 1 if high else 0
        low_samples = low_samples + 1 if low else 0
        previous = tight
        if high_samples >= 2:
            tight = True
        elif low_samples >= 3:
            tight = False

        interactive = reserved + request_blocks <= cap
        reserved_after_interactive = reserved + request_blocks * int(interactive)
        batch = not tight and reserved_after_interactive + request_blocks <= cap
        yield {
            "second": tick * 5, "kv": reserved, "queue_ms": oldest_ms,
            "high_samples": high_samples, "low_samples": low_samples,
            "mode": "tight" if tight else "normal", "changed": previous != tight,
            "interactive": "admit" if interactive else "defer",
            "batch": "admit" if batch else "defer",
        }


def gpu_kv_gib_per_card(weights_gib, cards_per_group):
    # Shard the weights evenly and reserve 4 GiB of scratch per 24 GiB card.
    return 24 - 4 - weights_gib / cards_per_group


def worker_gpu_placements(*, available_nvlink_pairs=1):
    worker = worker_capacity()
    gib = 1024**3
    # Each row specifies disjoint groups; the PCIe pair is assumed available.
    candidates = (
        ("single", 1, 0, (6,)),
        ("four replicas", 1, 0, (6, 6, 6, 6)),
        ("one TP2 / NVLink", 2, 1, (14,)),
        ("two TP2 / NVLink + PCIe", 2, 1, (14, 8)),
        ("two TP2 / NVLink + NVLink", 2, 2, (14, 14)),
    )
    for name, cards_per_group, required_pairs, measured_rates in candidates:
        kv_gib_per_card = gpu_kv_gib_per_card(12, cards_per_group)
        bytes_per_block_per_card = worker["block_bytes"] // cards_per_group
        pool = int(kv_gib_per_card * gib) // bytes_per_block_per_card
        slots_per_group = (pool * 80 // 100) // worker["blocks_per_request"]
        slots = slots_per_group * len(measured_rates)
        planned_rate = sum(measured_rates) * 0.75
        meets_load = slots >= 40 and planned_rate >= 18
        topology_available = available_nvlink_pairs >= required_pairs
        yield {
            "placement": name, "cards": cards_per_group * len(measured_rates),
            "kv_gib_per_card": kv_gib_per_card, "slots": slots,
            "planned_rps": planned_rate, "meets_load": meets_load,
            "topology_available": topology_available,
            "placeable": meets_load and topology_available,
        }


class GatewayCostTests(unittest.TestCase):
    def test_gpu_placement_compares_memory_and_topology_at_equal_load(self):
        placements = {row["placement"]: row for row in worker_gpu_placements()}
        self.assertEqual(
            [(row["kv_gib_per_card"], row["slots"], row["planned_rps"], row["meets_load"])
             for row in placements.values()],
            [(8, 41, 4.5, False), (8, 164, 18, True), (14, 145, 10.5, False),
             (14, 290, 16.5, False), (14, 290, 21, True)],
        )
        self.assertEqual([name for name, row in placements.items() if row["placeable"]],
                         ["four replicas"])
        alternate = [row["placement"] for row in worker_gpu_placements(available_nvlink_pairs=2)
                     if row["placeable"]]
        self.assertEqual(alternate, ["four replicas", "two TP2 / NVLink + NVLink"])

    def test_multiple_replicas_cannot_fit_weights_that_exceed_one_card(self):
        self.assertLess(gpu_kv_gib_per_card(28, cards_per_group=1), 0)
        self.assertEqual(gpu_kv_gib_per_card(28, cards_per_group=2), 6)

    def test_pressure_replay_tightens_and_recovers_only_after_full_windows(self):
        events = {event["second"]: event for event in replay_worker_admission(WORKER_PRESSURE)}
        self.assertEqual(
            [(second, event["mode"]) for second, event in events.items() if event["changed"]],
            [(25, "tight"), (55, "normal")],
        )
        for second in (15, 40):
            self.assertEqual((events[second]["high_samples"], events[second]["low_samples"]), (0, 0))
        for second in (25, 40, 50):
            self.assertEqual((events[second]["interactive"], events[second]["batch"]),
                             ("admit", "defer"))
        self.assertEqual(events[55]["batch"], "admit")
        self.assertEqual((events[60]["mode"], events[60]["interactive"], events[60]["batch"]),
                         ("normal", "defer", "defer"))

    def test_recovery_requires_both_signals_and_admission_counts_both_requests(self):
        samples = [(2800, 2000)] * 2 + [(2400, 1100)] * 3
        self.assertEqual(list(replay_worker_admission(samples))[-1]["mode"], "tight")
        event, = replay_worker_admission([(3170, 0)])
        self.assertEqual((event["interactive"], event["batch"]), ("admit", "defer"))

    def test_protocols_agree_on_action_and_counters_but_keep_their_call_ids(self):
        (openai,), openai_usage = adapt_tool_response("openai", OPENAI_RESPONSE)
        (anthropic,), anthropic_usage = adapt_tool_response("anthropic", ANTHROPIC_MESSAGE)
        self.assertEqual(openai_usage, anthropic_usage)
        self.assertEqual(openai_usage, Usage(489, 512, 0, 42))
        self.assertEqual((openai.name, openai.arguments), (anthropic.name, anthropic.arguments))
        self.assertEqual(tool_result_payload("openai", openai, "4")["call_id"], "call_worker")
        self.assertEqual(tool_result_payload("anthropic", anthropic, "4")["content"][0]["tool_use_id"],
                         "toolu_worker")

    def test_incomplete_or_invalid_proposals_cannot_be_dispatched(self):
        with self.assertRaises(ValueError):
            adapt_tool_response("openai", {"status": "incomplete"})
        with self.assertRaises(ValueError):
            adapt_tool_response("anthropic", {**ANTHROPIC_MESSAGE, "stop_reason": "max_tokens"})
        invalid = {**OPENAI_RESPONSE["output"][0], "arguments": "[]"}
        with self.assertRaises(ValueError):
            adapt_tool_response("openai", {**OPENAI_RESPONSE, "output": [invalid]})

    def test_block_rounding_and_capacity_reserve_headroom(self):
        expected = {
            "block_bytes": 2 * 1024**2, "blocks_per_request": 79, "unused_token_slots": 7,
            "blocks_for_shared_pair": 126, "pool_blocks": 4096,
            "admitted_blocks": 3276, "max_concurrent": 41,
            "replicas": 4, "queued_after_warmup": 168, "drain_seconds": 28,
        }
        self.assertEqual(worker_capacity(), expected)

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
    elif sys.argv[1:] == ["--protocol-capacity"]:
        protocol_capacity_demo()
    elif sys.argv[1:] == ["--dynamic-limit"]:
        for event in replay_worker_admission(WORKER_PRESSURE):
            print(event)
    elif sys.argv[1:] == ["--gpu-placement"]:
        for placement in worker_gpu_placements():
            print(placement)
    else:
        unittest.main(verbosity=2)
```

演示的验收点是：任务完成后主模型仍待核，已知费用 0.00905；上游最终用量抵达、备用用量又重投一次后，任务总计 0.01789，三次尝试均已核对。回退改变实际使用的模型与尝试标识，原任务与原逻辑调用标识可以持续关联。

### 本地重放一次租户结算

将下方代码另存为 `platform_billing_lab.py`，与 `gateway_cost_lab.py` 放在同一目录。运行 `python3 platform_billing_lab.py --demo` 查看两期金额和账单差额，运行 `python3 platform_billing_lab.py` 验收。程序使用归一化的 Token 和供应商账单夹具。对账只出差异，不生成扣款。

```python
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import sys
import unittest

from gateway_cost_lab import ALPHA_KEY, BETA_KEY, Ledger, Usage, worker_run


REPORT_KEY = ("beta", "team-account", "req-2")
JUNE, JULY = "2026-06", "2026-07"
SERVED = datetime(2026, 6, 30, 23, 59, tzinfo=timezone.utc)
LATE = datetime(2026, 7, 1, 8, tzinfo=timezone.utc)
ALPHA_FIRST = Usage(1000, 500, 0, 80)
ALPHA_SECOND = Usage(400, 300, 200, 40)
ALPHA_TOTAL = Usage(1400, 800, 200, 120)


@dataclass(frozen=True)
class StatementLine:
    request: tuple[str, str, str]
    amount: Decimal
    credit_id: str | None = None
    currency: str = "USD"

    @property
    def key(self):
        provider, account, request_id = self.request
        source = ("credit", self.credit_id) if self.credit_id else ("usage", request_id)
        return (provider, account, self.currency, *source)


@dataclass(frozen=True)
class Posting:
    line: StatementLine
    service_month: str
    posting_month: str


class TenantBilling:
    def __init__(self, ledger, tenant, service_times, billing_zone=timezone.utc):
        self.ledger = ledger
        self.tenant = tenant
        self.service_times = service_times
        self.billing_zone = billing_zone
        self.delta_events = {}
        self.postings = {}
        self.closed = {}
        for request in service_times:
            self.attempt(request)

    def month(self, timestamp):
        if timestamp.utcoffset() is None:
            raise ValueError("billing timestamps must include a time zone")
        return timestamp.astimezone(self.billing_zone).strftime("%Y-%m")

    def attempt(self, request):
        row = self.ledger.attempts[self.ledger.request_index[request]]
        if row.call.tenant != self.tenant:
            raise ValueError("attempt belongs to another tenant")
        return row

    def net(self, month):
        return sum((p.line.amount for p in self.postings.values() if p.posting_month == month),
                   Decimal("0"))

    def close(self, month):
        pending = tuple(
            request for request, served in self.service_times.items()
            if self.month(served) == month
            and StatementLine(request, Decimal("0")).key not in self.postings
        )
        return self.closed.setdefault(month, (self.net(month), pending))

    def _post(self, line, service_month, posting_month):
        previous = self.postings.get(line.key)
        if previous is not None:
            if (previous.line, previous.service_month) != (line, service_month):
                raise ValueError("conflicting posting")
            return "duplicate"
        if posting_month in self.closed:
            raise ValueError("posting month is closed")
        self.postings[line.key] = Posting(line, service_month, posting_month)
        return "posted"

    def post_usage(self, request, received_at):
        row = self.attempt(request)
        if row.usage is None:
            return "pending"
        return self._charge(request, row.usage, received_at)

    def _charge(self, request, usage, received_at):
        row = self.attempt(request)
        service_month = self.month(self.service_times[request])
        posting_month = self.month(received_at) if service_month in self.closed else service_month
        return self._post(StatementLine(request, row.model.price.cost(usage)),
                          service_month, posting_month)

    def add_delta(self, request, sequence, usage):
        row = self.attempt(request)
        if sequence < 1:
            raise ValueError("sequence starts at 1")
        events = self.delta_events.setdefault(request, {})
        if sequence in events:
            if events[sequence] != usage:
                raise ValueError("conflicting usage event")
            return "duplicate"
        if row.usage is not None:
            raise ValueError("unexpected delta after final usage")
        events[sequence] = usage
        return "recorded"

    def settle_deltas(self, request, last_sequence, confirmed_usage, received_at):
        row = self.attempt(request)
        events = self.delta_events.get(request, {})
        expected = set(range(1, last_sequence + 1))
        if last_sequence < 1 or events.keys() - expected:
            raise ValueError("invalid final sequence")
        if expected - events.keys():
            return "pending"
        total = Usage(*(sum(getattr(event, field) for event in events.values())
                        for field in ("ordinary", "cache_read", "cache_write", "output")))
        if total != confirmed_usage or (row.usage is not None and row.usage != total):
            raise ValueError("conflicting final usage")
        status = self._charge(request, total, received_at)
        self.ledger.record_final_usage(request, total)
        return status

    def post_credit(self, request, credit_id, amount, approved_at):
        self.attempt(request)
        if not credit_id or amount <= 0:
            raise ValueError("credit requires an ID and a positive refund amount")
        original = self.postings[StatementLine(request, Decimal("0")).key]
        line = StatementLine(request, -amount, credit_id)
        refunded = -sum(p.line.amount for key, p in self.postings.items()
                        if key != line.key and p.line.request == request and p.line.credit_id)
        if amount + refunded > original.line.amount:
            raise ValueError("credit exceeds original charge")
        return self._post(line, original.service_month, self.month(approved_at))

    def reconcile(self, service_month, supplier_lines):
        expected = {key: post.line for key, post in self.postings.items()
                    if post.service_month == service_month}
        actual = {}
        for line in supplier_lines:
            if line.key in actual and actual[line.key] != line:
                raise ValueError("conflicting supplier line")
            actual[line.key] = line
        differences = {}
        for rows, sign in ((actual, 1), (expected, -1)):
            for key, line in rows.items():
                scope = key[:3]
                differences[scope] = differences.get(scope, Decimal("0")) + sign * line.amount
        return {
            "matched": sum(expected[key] == actual[key] for key in expected.keys() & actual.keys()),
            "unallocated": sorted(actual.keys() - expected.keys()),
            "missing_on_statement": sorted(expected.keys() - actual.keys()),
            "mismatched": sorted(key for key in expected.keys() & actual.keys()
                                 if expected[key] != actual[key]),
            "supplier_minus_ledger_by_scope": {scope: gap for scope, gap in differences.items() if gap},
        }


SUPPLIER_LINES = (
    StatementLine(ALPHA_KEY, Decimal("0.00884")),
    StatementLine(BETA_KEY, Decimal("0.00578")),
    StatementLine(REPORT_KEY, Decimal("0.00327")),
    StatementLine(BETA_KEY, Decimal("-0.00100"), "credit-7"),
)


def worker_billing():
    ledger = Ledger()
    worker_run(ledger)
    billing = TenantBilling(ledger, "team-a", {key: SERVED for key in (ALPHA_KEY, BETA_KEY, REPORT_KEY)})
    for request in (ALPHA_KEY, BETA_KEY, REPORT_KEY):
        billing.post_usage(request, SERVED)
    billing.close(JUNE)
    return billing


def replay_late_records(billing):
    added = billing.add_delta(ALPHA_KEY, 2, ALPHA_SECOND)
    repeated = billing.add_delta(ALPHA_KEY, 2, ALPHA_SECOND)
    gap = billing.settle_deltas(ALPHA_KEY, 2, ALPHA_TOTAL, LATE)
    billing.add_delta(ALPHA_KEY, 1, ALPHA_FIRST)
    settled = billing.settle_deltas(ALPHA_KEY, 2, ALPHA_TOTAL, LATE)
    final_retry = billing.settle_deltas(ALPHA_KEY, 2, ALPHA_TOTAL, LATE)
    credit = billing.post_credit(BETA_KEY, "credit-7", Decimal("0.00100"), LATE)
    credit_retry = billing.post_credit(BETA_KEY, "credit-7", Decimal("0.00100"), LATE)
    return added, repeated, gap, settled, final_retry, credit, credit_retry


class PlatformBillingTests(unittest.TestCase):
    def test_late_usage_and_credit_update_july_without_rewriting_june(self):
        billing = worker_billing()
        june_invoice = billing.closed[JUNE]
        self.assertEqual(june_invoice, (Decimal("0.00905"), (ALPHA_KEY,)))
        self.assertEqual(replay_late_records(billing),
                         ("recorded", "duplicate", "pending", "posted", "duplicate",
                          "posted", "duplicate"))
        self.assertEqual(billing.close(JUNE), june_invoice)
        self.assertEqual((billing.net(JUNE), billing.net(JULY)),
                         (Decimal("0.00905"), Decimal("0.00784")))
        self.assertEqual(billing.ledger.task_total("team-a", "worker-fix")["known_cost"],
                         Decimal("0.01789"))
        self.assertEqual({post.service_month for post in billing.postings.values()}, {JUNE})

    def test_missing_segment_or_conflicting_final_cannot_charge(self):
        billing = worker_billing()
        billing.add_delta(ALPHA_KEY, 2, ALPHA_SECOND)
        self.assertEqual(billing.settle_deltas(ALPHA_KEY, 2, ALPHA_TOTAL, LATE), "pending")
        self.assertEqual(billing.net(JULY), 0)
        billing.add_delta(ALPHA_KEY, 1, ALPHA_FIRST)
        with self.assertRaisesRegex(ValueError, "conflicting usage event"):
            billing.add_delta(ALPHA_KEY, 1, ALPHA_SECOND)
        with self.assertRaisesRegex(ValueError, "conflicting final usage"):
            billing.settle_deltas(ALPHA_KEY, 2, ALPHA_SECOND, LATE)
        self.assertEqual(billing.net(JULY), 0)
        self.assertEqual(billing.ledger.task_total("team-a", "worker-fix")["pending"], 1)

    def test_statement_replay_is_read_only_and_reports_each_kind_of_difference(self):
        billing = worker_billing()
        replay_late_records(billing)
        clean = {"matched": 4, "unallocated": [], "missing_on_statement": [], "mismatched": [],
                 "supplier_minus_ledger_by_scope": {}}
        self.assertEqual(billing.reconcile(JUNE, SUPPLIER_LINES + (SUPPLIER_LINES[0],)), clean)
        unknown = StatementLine(("alpha", "team-account", "req-unmatched"), Decimal("0.00050"))
        wrong_amount = StatementLine(BETA_KEY, Decimal("0.00600"))
        self.assertEqual(billing.reconcile(JUNE, (SUPPLIER_LINES[0], wrong_amount,
                                                  SUPPLIER_LINES[3], unknown)),
                         {"matched": 2, "unallocated": [unknown.key],
                          "missing_on_statement": [SUPPLIER_LINES[2].key],
                          "mismatched": [wrong_amount.key],
                          "supplier_minus_ledger_by_scope": {
                              ("alpha", "team-account", "USD"): Decimal("0.00050"),
                              ("beta", "team-account", "USD"): Decimal("-0.00305"),
                          }})
        self.assertEqual(billing.net(JUNE) + billing.net(JULY), Decimal("0.01689"))

    def test_conflicting_or_excess_credit_cannot_change_net_charge(self):
        billing = worker_billing()
        replay_late_records(billing)
        with self.assertRaisesRegex(ValueError, "conflicting posting"):
            billing.post_credit(BETA_KEY, "credit-7", Decimal("0.00110"), LATE)
        with self.assertRaisesRegex(ValueError, "credit exceeds"):
            billing.post_credit(BETA_KEY, "credit-8", Decimal("0.00578"), LATE)
        self.assertEqual(billing.net(JULY), Decimal("0.00784"))


def demo():
    billing = worker_billing()
    print("June invoice (net, pending):", billing.closed[JUNE])
    print("Late usage and credit:", replay_late_records(billing))
    print("July adjustments:", billing.net(JULY))
    print("Reconciled net against June service:", billing.net(JUNE) + billing.net(JULY))
    print("Supplier reconciliation:", billing.reconcile(JUNE, SUPPLIER_LINES))
    unmatched = StatementLine(("alpha", "team-account", "req-unmatched"), Decimal("0.00050"))
    print("With an unallocated supplier line:", billing.reconcile(JUNE, SUPPLIER_LINES + (unmatched,)))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
```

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
