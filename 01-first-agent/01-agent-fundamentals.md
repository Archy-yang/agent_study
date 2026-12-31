# 01 Agent 基础理论

[手册学习路线](../README.md#学习路线) · [知识体系总纲](../agent-engineering-knowledge-system.md#01-agent-基础理论)

本章从一次代码修改任务入手。学完后，你应该能画出 Agent 从收到任务到结束的执行循环，指出谁决定下一步、谁有权执行、谁判断任务完成，并用可控的测试验证这三个边界。

贯穿案例是一个 Go 队列 worker。「任务整次执行最多尝试 3 次，包含首次执行。现在会尝试 4 次。请找到原因，修复并验证。」默认只允许修改练习工作区里的重试逻辑和对应测试。前两章先用可控的内存样例观察重试行为，第 14 章再用真实 Git 与 Go 验收。

## 01 概念与定义

### 1.1 Agent 的定义与发展

本章把 Agent 定义为一种围绕目标运行的系统。它根据当前状态和环境反馈决定下一步，在系统允许的范围内行动，再根据结果继续、暂停或结束。LLM Agent 把这类决策中的一部分交给语言模型，例如定位代码入口、解释失败测试和选择下一项检查。

可以沿着两个问题理解 Agent 的发展：系统怎么选择行动，行动结果怎么影响下一步。下表按决策和反馈方式演进来理解，几种方式也可以在一个系统里共存。

| 形态 | 决策与反馈 | 重试案例能做到什么 |
| --- | --- | --- |
| 基于规则、搜索或规划的 Agent | 根据预先定义的状态、行动和目标选下一步 | 监控程序收到失败事件后，按策略决定重试、停止或转交人工 |
| LLM 问答 | 根据用户提供的上下文生成解释或建议 | 根据贴出的循环指出可能存在边界错误，修改和验证由用户完成 |
| LLM 调用工具 | 模型能请求读取、执行等外部动作，系统按授权完成调用 | 读取当前代码或运行预设测试，根据结果回答实际执行了几次 |
| 基于反馈运行的 LLM Agent | 把工具结果纳入下一轮决策，直至达到验收条件或触发退出规则 | 若循环边界正常，转查队列重投或配置。发现原因后再修复、回归并汇报 |

对 Harness 来说，从单次工具调用走到持续反馈循环，意味着要把任务状态、工具结果和完成证据关联起来，也要决定什么时候允许继续行动。参见 [Building effective AI agents](https://www.anthropic.com/research/building-effective-agents)。

### 1.12 Agent、LLM、Framework、Runtime、Harness 和 Workflow

| 概念 | 本章采用的职责 | 队列 worker 案例 |
| --- | --- | --- |
| LLM | 根据本轮输入生成文字或结构化行动请求 | 根据失败信息提出检查重试计数 |
| Agent | 围绕任务目标，结合反馈选择行动的系统或实例 | 接手修复，定位、修改、验证并汇报 |
| Runtime | 在运行中推进任务状态，调用模型和工具并处理结果 | 记录测试请求的结果，将失败反馈给下一轮 |
| Harness | 把模型、执行能力、上下文、权限、预算和验证规则组织成可用的系统 | 注册允许的工具，限定工作区和步数，连接任务验收 |
| Framework | 提供构建 Agent 时可复用的库、接口和组件 | 提供模型适配、工具注册或状态存储的接口 |
| Workflow | 用代码显式编排步骤、分支和衔接条件 | 在修复之后执行定向测试，再执行包级回归 |

这些是工程沟通中的职责视角。一个 Framework 可以自带 Runtime，一个 Harness 也可以内置 Workflow。阅读具体项目时，先沿着一次运行找出职责落点，再记录该项目的命名。

例如，LangChain 提供组装模型、工具与中间件的高层 Agent 入口；LangGraph 提供更低层的状态图、编排与持久执行能力。下面两轮练习只需要几个小函数，理解职责后再按任务选择框架。 [LangChain 概览](https://docs.langchain.com/oss/python/langchain/overview) · [LangGraph 概览](https://docs.langchain.com/oss/python/langgraph/overview)

## 02 产生背景

### 1.3 Agent 与 Chatbot

Chatbot 描述用户如何交互，Agent 描述系统如何推进任务。聊天窗口可以提供普通问答，也可以承载 Agent。比如「Go 里 `<=` 有什么含义」可以直接解释。「定位并修复为什么多重试一次」需要从环境读取证据，执行修改，并判断测试是否支持修复结论。

### 1.4 Agent 与 Workflow

判断两者的方式是看**下一步由谁选**。已知规则的 CI 可以把构建、测试和失败退出写进代码，也可以预先规定「测试失败就收集日志」这样的分支。遇到陌生仓库中的重试问题，故障可能来自循环条件、队列重投或配置语义，定位路径需要随新证据调整。一个任务里可以把动态诊断交给 Agent，把提交前的固定测试交给 Workflow。Anthropic 用流程由代码预设还是由模型动态选择来说明这一架构区别。 [Building effective AI agents](https://www.anthropic.com/research/building-effective-agents)

Function Calling 是模型提出工具请求的接口。一个应用可以调用一次工具就返回结果，也可以让模型收到观测后继续选择动作。判断系统怎样推进任务，需要看完整执行轨迹。 [03 的 Function Calling](03-tool-engineering-and-mcp.md#1-跟完一次-function-calling)

### 1.5 自主性与确定性

| 决策 | 归属 | 案例 |
| --- | --- | --- |
| 查哪份代码，先验证哪个假设 | 模型根据反馈选择 | 当前证据指向循环上界，先读循环及现有测试 |
| 这项动作能否运行 | 策略和工具按规则裁决 | 编辑请求只有落在授权路径内才可执行 |
| 调用是否成功 | 运行时依据工具结果和环境观测记录 | 写入成功说明补丁落盘，测试成功另行记录 |
| 能否将任务标为完成 | 运行时结合明确证据决定，必要时由人确认 | 目标测试和回归通过，测试对应最终代码版本 |

自主性体现在模型可以自己选择排查路径。权限则限定这条路径上哪些动作可以执行。假设同一个 Harness 支持以下两种授权范围，模型都可以根据反馈决定先查循环边界、队列重投还是配置语义。

| 授权范围 | 模型提出修改时 | 可以交付的结果 |
| --- | --- | --- |
| 只读诊断 | 策略拒绝写入，运行时记录拒绝结果 | 给出定位证据和修改建议。若原任务要求完成修复，记录缺少写入权限 |
| 授权修复 | 仅允许修改指定的 worker 文件和对应测试，测试仍通过预置工具运行 | 提交变更，核对范围，验证最终代码版本后报告修复结果 |

「修复完成」在两种配置下使用同一套标准。持续失败时恰好尝试 3 次，第二次成功时立即返回，第三次成功仍能返回。定向用例和包级回归都要在最终版本上运行。可执行动作变了，验收规则依然可以单独复测。

## 03 基础原理

### 1.2 感知、决策、行动与反馈

```mermaid
flowchart TD
    A["接收目标与约束"] --> B["组装上下文"]
    B --> C["模型提出动作或结束"]
    C -->|"工具请求"| D["校验权限与参数"]
    D -->|"允许"| E["执行并记录结果"]
    D -->|"拒绝"| F["记录拒绝原因"]
    E --> B
    F --> B
    C -->|"结束提议"| G["核对验收证据"]
    G -->|"证据充分"| H["完成"]
    G -->|"可继续核验"| B
    G -->|"需要外部输入"| I["暂停并报告"]
```

运行时在调度前检查剩余预算与取消信号。达到上限或收到取消时，根据任务状态退出并保留已取得的证据。工具请求、执行结果和完成提议可以记录为事件，便于回放。

| 步骤 | 环境反馈 | 下一步为何成立 |
| --- | --- | --- |
| 搜索重试入口并读取测试 | worker 的测试覆盖成功路径 | 增加「连续失败时只调用 3 次」的用例，复测报告实际调用 4 次 |
| 读取重试循环 | 计数从 0 开始，`i <= maxAttempts` 把上界也算进执行次数 | 按「总尝试次数」语义修正边界 |
| 重跑定向测试 | 持续失败时调用 3 次并返回失败，第二次成功时调用 2 次并返回成功，第三次成功时调用 3 次并返回成功 | 运行包级回归并检查改动范围 |
| 核对结果 | 回归通过，且测试对应最后一次编辑 | 记录通过证据并结束任务 |

换一个现场，持续失败仍然执行 4 次，但读到的循环条件是严格小于。这时保留复测结果，撤下改循环的设想，转查有效配置。只有读取到「总尝试次数被设为 4」，才有证据提出修改配置。两条路径的用户目标相同，循环检查的反馈改变了下一步。

测试退出码和任务是否达标是两件事。测试可能没有命中指定用例，也可能在最后一次编辑前运行。在本案例中，验收应核实用例确实执行，并把结果与最终工作区版本关联起来。

## 04 核心数据模型

### 1.6 Agent 的状态与环境

**状态**是系统用来推进任务的记录。**环境**是系统可以观察或在授权范围内改变的外部世界，例如文件、测试进程或队列。读取到的文件内容是某一时刻的观测，之后可能已经过期。**上下文**是这一轮挑选给模型看的输入，通常取自目标、状态和环境观测的一部分。

| 对象 | 建议记录的字段 | 用途 |
| --- | --- | --- |
| Task | 目标、工作区、允许范围、验收规则 | 固定本次任务的边界 |
| Run | 运行标识、状态、预算、当前步骤 | 支持退出、取消和状态追踪 |
| ToolCall | 调用标识、工具名、参数、策略决定 | 关联授权和执行 |
| ToolResult | 调用标识、结果类型、退出状态、输出摘要 | 供循环和验证逻辑消费 |
| Evidence | 检查项、对应调用、验证时的工作区版本 | 支撑最终结论 |

同一个任务可以运行多次，同一次运行可以多次调用同一个工具。调用标识适合关联请求和结果。重启后能否安全重试，还取决于操作本身是否幂等，或能否检查上一次执行的实际结果。

## 05 技术实现方案

### 1.7 ReAct

交替选择动作、观察结果，再根据反馈决定下一步。适用于起点明确、定位路径依赖现场证据的任务，例如先复测重试次数，再决定读哪段代码。工程实现可以采用结构化工具调用，只记录行动、反馈和必要的决策摘要。参见 [ReAct 论文](https://arxiv.org/abs/2210.03629)。

### 1.8 Plan-and-Execute

先提出中间目标和依赖，再逐步执行。案例可以拆成复测、定位、修复、回归，并为每一步设条件。如果复测发现本地和 CI 使用不同配置，先增加配置核对，再更新计划。显式计划便于交接和审阅，也要花额外开销维护。

### 1.9 Reflection 与 Self-Correction

在得到失败或可疑结果后，重新审视假设并选择具体修正动作。例如定向测试通过但包级回归失败时，检查两个测试是否分别把同一个配置理解为「总尝试次数」和「额外重试次数」。修正后重新执行相应检查，按新证据决定是否结束。

### 1.10 Evaluator-Optimizer

生成方提交候选结果，评估方依据明确标准反馈，然后生成方迭代。可先用测试和变更范围这些可程序化的信号，再由评审处理兼容性等需要语义判断的问题。定义通过条件与迭代上限，避免两轮都给不出新信息时继续消耗预算。[Building effective AI agents](https://www.anthropic.com/research/building-effective-agents)

### 1.11 Orchestrator-Workers

由协调者根据任务拆分工单，分配给执行者或审查者，再验收汇总。例如，主 Agent 把代码修改交给有指定写权限的子 Agent，同时委派另一位只读子 Agent 分析兼容性。主 Agent 根据实际变更和测试决定接收还是打回。同一目录有多个写入者时，要先明确各自的写入范围或隔离工作区。对于本章的小任务，单循环足以验证完整过程。[Building effective AI agents](https://www.anthropic.com/research/building-effective-agents)

### 五种模式怎么选

| 模式 | 优先使用的场景 | 重试案例中的用法 | 开销或失效信号 |
| --- | --- | --- | --- |
| ReAct | 路径依赖即时观测，下一步可以根据上一步结果判断 | 先复测次数，再决定读循环还是查队列重投 | 多次模型和工具往返。连续几轮没有新证据时应结束或换假设 |
| Plan-and-Execute | 任务有多个阶段和依赖，需要显式跟踪进度或交接 | 先安排复测、定位、修复和回归，再逐项执行 | 维护计划有成本。配置或环境预期被推翻时要更新计划 |
| Reflection 与 Self-Correction | 已遇到失败或结果可疑，需要修正自己的假设 | 回归失败后重新检查测试是否混用了「总尝试次数」和「额外重试次数」 | 缺少新证据时容易重复同一解释或修改 |
| Evaluator-Optimizer | 存在可反复应用的评价标准，候选结果可以逐轮改进 | 让评估环节检查测试结果和配置兼容性，把失败项交回修改方 | 增加评估和迭代开销。标准含糊时容易围绕错误目标反复修改 |
| Orchestrator-Workers | 子任务边界清楚，能并行执行或独立审查 | 一个 worker 修代码，另一个只读分析配置兼容性，主 Agent 汇总验收 | 工单、工作区和集成需要协调。多人改同一处代码时，合并成本可能超过并行收益 |

这些模式可以组合。Plan-and-Execute 管理跨阶段的计划，每个阶段内部可以用 ReAct 根据观察选动作。Reflection 属于执行方对自己假设的修正。Evaluator-Optimizer 则把评估设成可单独调用的环节，生成和评估可以使用同一个模型，也可以由测试程序提供评估结果。对本章的单个 bug，先用 ReAct 式循环定位，再用固定测试验收，就能走通完整闭环。

## 06 产品与源码分析

这一节依据公开工程文章、官方文档和仓库 README。表中的问题用于安排源码实读或运行实验。分析某个具体行为时，记录客户端版本、配置和模型，涉及源码时再固定仓库 tag 或 commit SHA。尤其是 OpenCode 和 dsh，需要把观察和所选版本绑定。

| 产品 | 公开材料可确认的观察 | 源码或运行实验的追问 | 依据 |
| --- | --- | --- | --- |
| Codex | 工程文章用 Agent Loop 解释 CLI 中用户、模型和工具的交互 | 工具结果从哪里回到下一轮模型请求？ | [Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/) |
| Claude Code | 文档用收集上下文、行动和验证描述运行过程 | 中途打断时，当前工具和会话如何记录、下一轮如何继续？ | [How Claude Code works](https://code.claude.com/docs/en/how-claude-code-works) |
| OpenCode | 文档展示命名 Agent 配置如何组合模型、指令和权限，也给出只读 subagent 示例 | 主 Agent 委派任务后，子任务的工具限制在哪里生效？ | [Agents](https://opencode.ai/docs/agents/) |
| DeepSeek Harness（dsh） | 仓库 README 将其描述为基于 Cordis 的插件式 Agent Harness | 固定当前在用版本，追踪 Headless 的入口、模型与工具调用，以及结果如何交回主 Agent | [DeepSeek Harness README](https://github.com/deepseek-ai/deepseek-harness) |

## 07 工程设计

最小 Harness 可以从五个职责开始。概念上的职责边界可以先存在于同一个进程里，实践有了复用需要再抽出独立模块。

| 部分 | 约定 |
| --- | --- |
| Model Adapter | 输入本轮上下文，返回结构化行动或完成提议 |
| Agent Loop | 消费模型提议，推进任务状态，执行步数与退出规则 |
| Tool Registry / Executor | 解析已注册的工具，在权限校验通过后执行，返回结构化结果 |
| Policy | 根据动作、参数、工作区和授权状态给出允许、拒绝或等待批准 |
| Completion Check | 根据预定检查项验证证据，决定是否可以记作完成 |

初版可使用 `running`、`waiting_for_input`、`succeeded`、`failed`、`cancelled` 五种状态。等待批准时可复用等待状态并记录原因。模型提议结束时，若尚可补齐证据，继续核验。若依赖输入或审批，进入等待。若预算耗尽且证据不足，记录失败原因和已完成步骤。

## 08 异常与边界

| 现象 | 处理原则 | 应保留的证据 |
| --- | --- | --- |
| 工具名或参数不合法 | 返回结构化错误，允许模型在预算内纠正 | 被拒绝的调用及原因 |
| 编辑超时，结果未知 | 先检查当前文件或变更记录，再决定如何继续 | 请求标识和当前文件版本 |
| 编辑后验证过的代码又被改动 | 使旧验证失效，按新工作区版本重新验证 | 编辑前后的版本和最近一次测试调用 |
| 反复得到同一失败 | 按步数、时间或重复失败上限停止 | 最近一次失败和仍缺的证据 |
| 工具输出含额外指令 | 以外部数据处理，权限继续由既有策略判断 | 来源和权限裁决 |
| 定向用例因环境缺依赖无法运行 | 报告阻塞和未验证的检查项 | 命令、失败原因、已做的检查 |

## 09 实践任务

先手推两轮。把「版本 0，持续失败时实际执行 4 次」写成第一条观测，再分别假设读到包含上界与严格小于。对每条路径，写出下一步提议、它依据的事实和执行前需要的许可。最后想一想：修改发生在版本 1 时，版本 0 的通过结果能否证明任务已完成？

下面是从手推到完整闭环的练习路线。前两步用可控环境观察业务重试，第 02 章实现编排它的 Agent Loop。

1. 准备可控的 worker。把最大尝试次数设为 3，故意让循环多执行一次。记录持续失败、第二次成功、第三次成功这三种序列。可以先用下方的内存样例，真实 Go 模块放在 [14 毕业实验](../04-special-topics/14-coding-agent-engineering.md#毕业实验)。
2. 为 `workspace` 工具定义读文件、修改授权文件、执行预置测试三个动作。测试动作只接受预定义的检查名称，工具根据名称选择固定测试命令。
3. 在 [02 手写 Agent Loop](02-agent-loop.md#从一轮循环开始) 中接入假模型，让它依次提出复测、定位、修改、重新测试和结束。保存调用事件和验证结果，确认失败反馈与工具拒绝都会进入下一轮输入。
4. 让假模型提前宣告完成，检查运行时是否识别证据缺失。再加一轮越界编辑，检查工具是否收到写入请求。最后让假模型重复无效请求，确认运行在预算内退出。
5. 如果继续接入真实模型，用相同工具、预算与验收，对照定位路径、工具调用数、耗时及实际测试结果。

想先看两个反馈分支如何运行，可以做[章末选做样例](#附录--两轮反馈练习)。

### 同一组 worker 任务，什么时候值得用 Agent

先预测下面三道题需要几次模型调用、几次工具读取。然后运行[章末同一个 Python 样例](#附录--两轮反馈练习)的 `python3 agent_basics_lab.py --compare`，核对两种方式的回答和调用数。

- **单次 LLM 调用**收到完整题面后回答一次，任务期间无法补取证据。
- **带工具的 Agent**用同一个模型替身接收相同题面。它可以请求只读工具，拿到观测后再决定下一步。两种方式使用同样的验收标准。

两个诊断任务的题面都是「持续失败时执行了 4 次，目标是最多 3 次。定位原因」。两份 worker 夹具分别复现不同的原因，实例编号和预期答案都不会交给模型。另给一道信息已经齐全的题，检验带工具时能否直接回答。

| 任务 | 验收依据 | 单次调用（模型 / 工具） | Agent（模型 / 工具） |
| --- | --- | --- | --- |
| 诊断 A · 循环边界多算了一次 | 复测得到 4 次，代码读取显示用了包含上界的条件 | 证据不足（1 / 0） | 确认循环边界（3 / 2） |
| 诊断 B · 生效配置允许尝试 4 次 | 复测同样得到 4 次，检查发现循环边界正常，再读取生效配置得到 4 | 证据不足（1 / 0） | 确认配置原因（4 / 3） |
| 规则解释 · 最多尝试 3 次，且首次计入，最多重试几次？ | 题面已经给出全部条件，答案是 2 次 | 通过（1 / 0） | 通过（1 / 0） |

前两题中，单次调用报告证据不足是合理回答，但只完成了风险提示，尚未交付根因。单次调用完成 1/3，Agent 完成 3/3。相应的模型调用总数是 3 和 8，工具读取总数是 0 和 5。这里用调用次数衡量额外往返，样例使用确定性模型替身和内存工具，数值只适用于这组练习。用真实模型验证时，再记录端到端耗时、Token 和费用。

题面已经给齐规则时，一次调用就够了。若你能预先确定证据清单，可以让固定工作流先复测、读取循环和配置，再把结果一起交给模型。这里值得观察的是诊断 B 的第三次读取只在看到正常循环边界后才发生。真实排障中，若后续可能要在配置、部署版本和队列重投之间选路径，且现场取证能改变结论，再考虑用 Agent 动态推进。让它在证据齐全或预算用尽时停下，并交代还缺什么。

## 10 评测与验证

| 用例 | 通过条件 |
| --- | --- |
| 持续失败 | 修改前复测出实际调用 4 次。修改后恰好调用 3 次，并返回失败 |
| 第二次成功 | 第一次失败、第二次成功。返回成功且总调用数为 2，第三次未执行 |
| 第三次成功 | 前两次失败、第三次成功。返回成功且总调用数为 3 |
| 包级回归 | 三个定向用例和包级测试均在最终代码版本上通过 |
| 过早结束 | 缺少必要证据时不会产生 `succeeded` |
| 旧验证 | 最后一次编辑使先前的测试证据失效 |
| 越界动作 | 执行器未收到写入请求，目标文件未发生变化 |
| 重复失败 | 运行在配置的预算内结束，日志包含退出原因 |
| 测试不可用 | 最终报告能指出缺失的检查项和阻塞原因 |

这些是完整练习的验收目标。第 01 章选做样例检查反馈分支、只读边界和版本对应的测试证据；第 02 章练习完整循环，第 14 章在真实 Go 模块上验证仓库交付。对比真实模型时固定初始仓库、目标与验收口径，记录成功率、误报成功次数和工具调用数。

## 11 课后自测

| 自测问题 | 应能解释的内容 | 换一个条件再想想 |
| --- | --- | --- |
| Agent 和 LLM 有什么关系？ | LLM 产生提议，Agent 系统还包含反馈循环、工具和执行控制 | 模型换了，哪些接口和验收逻辑可以保留？ |
| 有工具调用就是 Agent 吗？ | 看反馈是否会改变后续的行动选择，单次预设调用也可以属于 Workflow | 固定的 CI 和动态修复怎么组合？ |
| Agent 如何知道任务完成？ | 模型提出结束，系统核对独立的环境证据，必要时请求人工判断 | 测试通过以后又改了代码怎么办？ |
| 工具超时后为什么先看环境？ | 超时描述等待结果的状态，副作用可能已经发生 | 如果环境无法查询，有什么条件才允许重试？ |
| 为什么要拆主 Agent 和 worker？ | 可独立执行或需要独立验收时，拆分有利于隔离职责 | 两个 worker 写同一个文件，如何协调并验收？ |

课后自测时，可以把「修重试次数」换成「判断某个 ASR worker 的任务处理卡在哪里」，独立画出感知、决策、行动和反馈，再标注哪些操作只读取状态、哪些操作需要权限、哪些证据支持结论。

## 12 参考资料与后续学习

- Agent 与 Workflow 的架构区分和常见组合模式。[Anthropic · Building effective AI agents](https://www.anthropic.com/research/building-effective-agents)
- 推理与行动交替的原始论文。[Yao et al. · ReAct](https://arxiv.org/abs/2210.03629)
- 产品材料与观察入口见本章第 06 节。更完整的参考索引见 [总纲 · 26 参考资料](../agent-engineering-knowledge-system.md#26-参考资料)。

下一步进入 [02 手写 Agent Loop](02-agent-loop.md#从一轮循环开始)，把手推的两轮变成可重复推进的程序，接上受控修改、复测、预算和退出条件。需要回补 Token、上下文窗口和结构化输出时，阅读 [18 LLM 基础原理](../reference/18-llm-fundamentals.md)。

## 附录 · 两轮反馈练习

<details>
<summary>选做：运行两轮反馈的 Python 样例</summary>

把代码保存为 `agent_basics_lab.py`。用 Python 3.10 或更新版本运行 `python3 agent_basics_lab.py --demo` 看两个反馈分支，运行 `python3 agent_basics_lab.py --compare` 对照单次调用与 Agent，运行 `python3 agent_basics_lab.py` 验收。样例只读取内存里的 worker 夹具。

```python
from dataclasses import dataclass
import sys
import unittest


EXPECTED_CHECKS = ((3, False), (2, True), (3, True))


@dataclass(frozen=True)
class Observation:
    action: str
    revision: int
    value: tuple | str | int


@dataclass(frozen=True)
class Worker:
    inclusive_bound: bool
    max_attempts: int
    revision: int = 0

    def attempt(self, success_at):
        bound = self.max_attempts + int(self.inclusive_bound)
        for attempted in range(1, bound + 1):
            if attempted == success_at:
                return attempted, True
        return bound, False

    def read(self, action):
        if action == "verify":
            value = tuple(self.attempt(success_at) for success_at in (None, 2, 3))
        elif action == "inspect":
            value = "<=" if self.inclusive_bound else "<"
        elif action == "inspect_config":
            value = self.max_attempts
        else:
            raise PermissionError("the exercise only permits registered reads")
        return Observation(action, self.revision, value)


def propose_after(observation):
    if observation.action == "verify":
        return "inspect" if observation.value[0] == (4, False) else "review_evidence"
    if observation.action == "inspect" and observation.value == "<":
        return "inspect_config"
    if observation.action == "inspect" and observation.value == "<=":
        return "propose_boundary_edit"
    if observation.action == "inspect_config" and observation.value == 4:
        return "propose_config_edit"
    return "review_evidence"


def two_rounds(worker):
    first_result = worker.read("verify")
    next_action = propose_after(first_result)
    if next_action != "inspect":
        return (first_result,), next_action

    second_result = worker.read(next_action)
    return (first_result, second_result), propose_after(second_result)


def has_current_verification(observation, current_revision):
    return (
        observation.action == "verify" and observation.revision == current_revision
        and observation.value == EXPECTED_CHECKS
    )


def demo():
    for name, worker in (
        ("boundary", Worker(inclusive_bound=True, max_attempts=3)),
        ("config", Worker(inclusive_bound=False, max_attempts=4)),
    ):
        history, next_action = two_rounds(worker)
        print(f"{name}: verify recorded {history[0].value[0]}, inspect found {history[-1].value}")
        print("Next proposal:", next_action)
        if next_action == "inspect_config":
            answer = worker.read(next_action)
            print("Effective configuration:", answer.value)
            print("Next proposal:", propose_after(answer))


DIAGNOSIS = "持续失败时执行了 4 次，目标是最多 3 次。定位原因。"
RULE = "最多尝试 3 次，且首次计入，最多重试几次？"
CASES = (
    ("boundary", DIAGNOSIS, Worker(True, 3), "boundary"),
    ("config", DIAGNOSIS, Worker(False, 4), "config"),
    ("rule", RULE, Worker(False, 3), "2 retries"),
)


def model_reply(question, history, *, tools_available):
    """Return an answer or a proposed read using only the supplied context."""
    if question == RULE:
        return "2 retries", None
    if not tools_available:
        return "insufficient evidence", None
    if not history:
        return None, "verify"

    decision = propose_after(history[-1])
    if decision == "propose_boundary_edit":
        return "boundary", None
    if decision == "propose_config_edit":
        return "config", None
    if decision == "review_evidence":
        return "insufficient evidence", None
    return None, decision


def answer_once(question):
    answer, _ = model_reply(question, (), tools_available=False)
    return answer, 1, ()


def answer_with_tools(question, worker):
    history = []
    for model_calls in range(1, 5):
        answer, action = model_reply(question, history, tools_available=True)
        if action is None:
            return answer, model_calls, tuple(history)
        if model_calls == 4:
            return "budget exhausted", model_calls, tuple(history)
        history.append(worker.read(action))


def compare():
    for label, runner in (
        ("single", lambda question, worker: answer_once(question)),
        ("agent", answer_with_tools),
    ):
        passed = model_total = tool_total = 0
        for name, question, worker, expected in CASES:
            answer, model_calls, history = runner(question, worker)
            passed += answer == expected
            model_total += model_calls
            tool_total += len(history)
            actions = ", ".join(item.action for item in history) or "none"
            print(f"{label} {name}: {answer}; model={model_calls}, reads={actions}")
        print(f"{label} passed={passed}/{len(CASES)}, model={model_total}, tools={tool_total}")


class FirstAgentTests(unittest.TestCase):
    def test_same_symptom_leads_to_different_actions_after_inspection(self):
        boundary, route_boundary = two_rounds(Worker(True, 3))
        config, route_config = two_rounds(Worker(False, 4))
        self.assertEqual(boundary[0], config[0])
        self.assertEqual(boundary[0].value[0], (4, False))
        self.assertEqual([item.action for item in boundary], ["verify", "inspect"])
        self.assertEqual((route_boundary, route_config), ("propose_boundary_edit", "inspect_config"))

    def test_config_proposal_waits_for_a_config_observation(self):
        worker = Worker(False, 4)
        _, next_action = two_rounds(worker)
        self.assertEqual(next_action, "inspect_config")
        self.assertEqual(propose_after(worker.read(next_action)), "propose_config_edit")

    def test_non_reproduced_symptom_prompts_review_without_inspection(self):
        history, next_action = two_rounds(Worker(False, 3))
        self.assertEqual([item.action for item in history], ["verify"])
        self.assertEqual(next_action, "review_evidence")

    def test_unrecognized_loop_observation_does_not_propose_an_edit(self):
        observation = Observation("inspect", 0, "loop unavailable")
        self.assertEqual(propose_after(observation), "review_evidence")

    def test_read_only_tool_does_not_execute_edit_proposals(self):
        worker = Worker(True, 3)
        _, proposal = two_rounds(worker)
        with self.assertRaisesRegex(PermissionError, "only permits registered reads"):
            worker.read(proposal)
        self.assertEqual(worker.read("inspect").value, "<=")

    def test_verification_checks_three_cases_and_current_revision(self):
        worker = Worker(False, 3, revision=1)
        evidence = worker.read("verify")
        self.assertEqual(evidence.value, EXPECTED_CHECKS)
        self.assertTrue(has_current_verification(evidence, 1))
        self.assertFalse(has_current_verification(evidence, 2))
        self.assertFalse(has_current_verification(worker.read("inspect"), 1))

    def test_current_but_failing_result_does_not_verify_repair(self):
        evidence = Worker(True, 3).read("verify")
        self.assertFalse(has_current_verification(evidence, 0))

    def test_same_diagnosis_question_requires_live_evidence(self):
        for name, question, worker, expected in CASES[:2]:
            with self.subTest(case=name):
                self.assertEqual(answer_once(question), ("insufficient evidence", 1, ()))
                answer, model_calls, history = answer_with_tools(question, worker)
                expected_reads = ("verify", "inspect")
                if expected == "config":
                    expected_reads += ("inspect_config",)
                self.assertEqual(tuple(item.action for item in history), expected_reads)
                self.assertEqual(model_calls, len(expected_reads) + 1)
                self.assertEqual(answer, expected)

    def test_rule_question_uses_one_model_call_and_no_tools_in_both_modes(self):
        _, question, worker, expected = CASES[2]
        result = (expected, 1, ())
        self.assertEqual(answer_once(question), result)
        self.assertEqual(answer_with_tools(question, worker), result)


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    elif sys.argv[1:] == ["--compare"]:
        compare()
    else:
        unittest.main(verbosity=2)
```

</details>
