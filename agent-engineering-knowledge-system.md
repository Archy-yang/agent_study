# Agent 开发工程师知识体系框架 V1.0

这份总纲面向具有后端开发经验的 Agent 工程师。目标是能独立设计、实现、评测和演进生产级 Agent。用公开面经确定需要准备的追问，用 Codex、Claude Code、OpenCode 和 DeepSeek Harness（dsh）作为工程案例，用 Mini Agent Harness 串联实践。职业方向侧重 Agent Harness 与 Agent Platform，Coding Agent 作为综合实践场景。

第一次学习从 [手册的学习路线](README.md#学习路线) 进入。可以先读 01，再到 02 手写执行循环。

## 00 阅读与维护约定

- 手册包含 20 章、326 个细分知识点。章节按阅读顺序编号，知识点采用 `章.序号`，例如 `5.11 Context Compaction`。
- 通过章节标题链接进入模块，再用知识点编号查阅条目，例如 [05 Context Engineering](#05-context-engineering) 的 `5.11 Context Compaction`。
- 模块的前置编号表示展开学习时所需的基础。阅读顺序见 [README 的学习路线](README.md#学习路线)，各阶段的实践验收见 [22 六阶段学习路线](#22-六阶段学习路线)。第 20 模块的异步、状态机和异常处理可按实践需要提前复习，第 11 模块的基础评测从第一次实践开始。
- 工程设计原则是让模型处理理解、推理和决策，让执行系统承担权限、状态、预算及确定性验证。面试准备围绕机制、取舍、失败场景和可验证结果展开。公开面经为候选人分享与汇总样本，优先级是个人学习投入建议。

| 部分 | 章节 | 学习验收 |
| --- | --- | --- |
| [第一篇 · 手写第一个 Agent](#第一篇--手写第一个-agent) | 01–03 | 手写最小执行循环，并让工具反馈进入下一轮 |
| [第二篇 · 理解核心机制](#第二篇--理解核心机制) | 04–08 | 解释规划、上下文、记忆和 Harness 如何配合 |
| [第三篇 · 让 Agent 可控、可验证](#第三篇--让-agent-可控可验证) | 09–13 | 推演恢复、授权、评测与委派 |
| [第四篇 · 研读应用专题](#第四篇--研读应用专题) | 14–17 | 将 Agent 用于代码、企业场景与平台 |
| [基础参考](#基础参考) | 18–20 | 按需回补模型、提示词和软件工程知识 |

- [21 产品研究矩阵](#21-四款-agent-的产品研究矩阵)
- [22 六阶段学习路线](#22-六阶段学习路线)
- [23 Mini Agent Harness 实践](#23-mini-agent-harness-实践)
- [24 模块展开模板](#24-知识模块展开模板)
- [25 学习优先级](#25-学习优先级)
- [26 参考资料](#26-参考资料)

## 第一篇 · 手写第一个 Agent

### 01 Agent 基础理论

理解 Agent 的决策与执行结构。参见 [R01](#r01--agent-与-workflow)。

- 1.1 Agent 的定义与发展
- 1.2 Agent 的感知、决策、行动与反馈
- 1.3 Agent 与 Chatbot 的区别
- 1.4 Agent 与 Workflow 的区别
- 1.5 Agent 的自主性与确定性
- 1.6 Agent 的状态与环境
- 1.7 ReAct 模式
- 1.8 Plan-and-Execute 模式
- 1.9 Reflection 与 Self-Correction
- 1.10 Evaluator-Optimizer 模式
- 1.11 Orchestrator-Workers 模式
- 1.12 Agent、Framework、Runtime、Harness 的概念边界

### 02 Agent Loop

实现多轮模型推理与工具反馈循环。研究 Codex 与 dsh。参见 [R05](#r05--codex-执行循环)、[R12](#r12--deepseek-harness)。

**前置模块** [01](#01-agent-基础理论)。接入真实模型时可回补 [19](#19-prompt-engineering)。

最小执行路径为用户请求 → 构建上下文 → 模型推理。模型可提交工具调用，执行结果进入下一轮上下文。运行时也可以根据终止条件输出结果或停止执行。

- 2.1 Agent Loop 的基本结构
- 2.2 Message 与 Conversation 数据模型
- 2.3 Session、Turn、Step、Item 的概念
- 2.4 模型请求与响应处理
- 2.5 Streaming Response 解析
- 2.6 Tool Call 与 Tool Result 关联
- 2.7 串行与并行工具执行
- 2.8 工具执行结果反馈
- 2.9 循环终止条件
- 2.10 无限循环与重复执行检测
- 2.11 执行预算控制
- 2.12 执行过程中用户介入

### 03 Tool Engineering 与 MCP

设计可扩展、权限可控的工具执行系统。参见 [R13](#r13--mcp)。

**前置模块** [02](#02-agent-loop)

- 3.1 Function Calling 原理
- 3.2 Tool Schema 设计
- 3.3 Tool Registry
- 3.4 Tool Discovery
- 3.5 Tool Selection
- 3.6 工具参数生成与校验
- 3.7 Tool Result 数据结构
- 3.8 工具错误反馈
- 3.9 工具执行与并发控制
- 3.10 有副作用与无副作用工具
- 3.11 工具调用幂等性
- 3.12 MCP 协议与架构
- 3.13 MCP Client、Host、Server
- 3.14 MCP Tools、Resources、Prompts
- 3.15 MCP Transport 与授权
- 3.16 MCP Server 生命周期
- 3.17 MCP、CLI、原生工具的选型
- 3.18 大规模工具发现与按需加载
- 3.19 工具设计与效果评测

## 第二篇 · 理解核心机制

### 04 Planning 与决策系统

划分模型决策与程序约束。对照 Claude Code Plan Mode、OpenCode Plan Agent 和 Codex 的规划机制。

**前置模块** [02](#02-agent-loop)

- 4.1 用户意图识别
- 4.2 目标理解与约束提取
- 4.3 任务拆解
- 4.4 动态规划与静态规划
- 4.5 Planning Mode
- 4.6 Task List 与 Todo List
- 4.7 任务依赖关系与 DAG
- 4.8 行动选择与工具路由
- 4.9 执行结果判断
- 4.10 Replanning
- 4.11 Reflection 与错误修正
- 4.12 Stop Decision 与任务完成判断
- 4.13 模型决策与程序化决策的边界

### 05 Context Engineering

为每轮推理构建和选择上下文。对照 Codex `AGENTS.md`、Claude Code `CLAUDE.md` 和 `/compact`，以及 Skills 按需加载和子 Agent 上下文隔离。参见 [R02](#r02--上下文工程)、[R07](#r07--codex)、[R08](#r08--claude-code)。

**前置模块** [02](#02-agent-loop)

- 5.1 Context Window 的组成
- 5.2 Context 数据模型
- 5.3 System Prompt 构建
- 5.4 指令文件与作用域
- 5.5 Conversation History 管理
- 5.6 Tool Schema 的上下文开销
- 5.7 工具执行结果的裁剪
- 5.8 动态上下文注入
- 5.9 Just-in-Time Context
- 5.10 Context Budget 管理
- 5.11 Context Compaction
- 5.12 Sliding Window 与历史淘汰
- 5.13 Context Reset 与 Session Handoff
- 5.14 Context Isolation
- 5.15 Context Pollution 与 Context Rot
- 5.16 Prefix Caching 与缓存命中率
- 5.17 上下文质量评测

### 06 Memory Engineering

设计可供后续任务复用的信息及其生命周期。

**前置模块** [05](#05-context-engineering)

| 概念 | 要回答的问题 |
| --- | --- |
| History | 过去发生了什么？ |
| State | 当前任务执行到哪里？ |
| Memory | 哪些信息值得在未来复用？ |
| Knowledge | 有哪些外部知识可查询？ |
| Context | 当前这轮推理需要哪些信息？ |

- 6.1 Context、Memory、State、History 的区别
- 6.2 Working Memory
- 6.3 Episodic Memory（情景记忆）
- 6.4 Semantic Memory（语义记忆）
- 6.5 Procedural Memory（过程记忆）
- 6.6 短期记忆与长期记忆
- 6.7 Memory 提取机制
- 6.8 Memory 存储模型
- 6.9 Memory 检索与召回
- 6.10 Memory 更新、合并与冲突处理
- 6.11 Memory 遗忘与生命周期
- 6.12 用户级、项目级、组织级记忆
- 6.13 Markdown Memory 与向量化 Memory
- 6.14 Memory 的隐私及访问权限
- 6.15 Memory 效果评测

### 07 Skills 与知识工程

复用专业工作方法，并按需获得外部知识。

**前置模块** [05](#05-context-engineering)、[03](#03-tool-engineering-与-mcp)


#### Skills Engineering

- 7.1 Agent Skill 的定义
- 7.2 SKILL.md 及目录结构
- 7.3 Skill Discovery 与 Trigger
- 7.4 Progressive Disclosure（渐进式披露）
- 7.5 Skill 的按需加载
- 7.6 Skill 与 Script、Reference、Asset
- 7.7 Skill 与 Tool、MCP、Hook 的区别
- 7.8 Skill 组合与依赖
- 7.9 Skill Registry 与分发
- 7.10 Skill 版本管理及评测

#### Knowledge Engineering

- 7.11 RAG 基础架构
- 7.12 文档解析与切片
- 7.13 Embedding 与向量检索
- 7.14 BM25、Hybrid Search 与 Rerank
- 7.15 Query Rewrite 与 Query Expansion
- 7.16 Agentic RAG 与 Agentic Search
- 7.17 Graph RAG 与知识图谱
- 7.18 Knowledge Discovery 与按需检索
- 7.19 知识时效性与来源追踪

### 08 Harness Engineering

为执行循环设计配置、扩展点、策略与运行环境。对照 Codex Core/App Server、Claude Code Hooks、OpenCode Plugins 与 dsh 的 Cordis 插件架构。参见 [R06](#r06--codex-app-server)、[R09](#r09--claude-code-扩展)、[R11](#r11--opencode-扩展)、[R12](#r12--deepseek-harness)。

**前置模块** [20](#20-软件与分布式系统基础)、[02](#02-agent-loop)、[03](#03-tool-engineering-与-mcp)

- 8.1 Agent Harness 的定义与职责
- 8.2 Model、Agent Core、Runtime、Harness 分层
- 8.3 Harness 的模块化架构
- 8.4 配置系统与配置优先级
- 8.5 插件机制与扩展点
- 8.6 Hooks 与生命周期事件
- 8.7 Middleware 与执行拦截器
- 8.8 Instruction Management
- 8.9 Policy Engine
- 8.10 Guardrails
- 8.11 Execution Environment
- 8.12 Agent Capability Registry
- 8.13 模型能力与 Harness 能力的边界
- 8.14 Harness 的可替换性与可扩展性
- 8.15 Harness 设计模式与反模式

## 第三篇 · 让 Agent 可控、可验证

### 09 Agent Runtime 与任务生命周期

让任务能够持久化、取消、恢复及后台执行。对照 Codex Thread、Turn、Item，dsh Session Event Log 与 Claude 长任务 Harness。参见 [R03](#r03--长任务运行)、[R06](#r06--codex-app-server)、[R12](#r12--deepseek-harness)。

**前置模块** [20](#20-软件与分布式系统基础)、[02](#02-agent-loop)

实践状态机覆盖创建、运行、暂停、等待审批、重试以及完成、失败和取消。审批通过、暂停恢复和可重试错误对应不同的回到运行状态的条件。

- 9.1 Runtime 执行模型
- 9.2 Session 生命周期
- 9.3 Turn 生命周期
- 9.4 Task 生命周期
- 9.5 状态机设计
- 9.6 Event Model 与 Event Bus
- 9.7 Event Sourcing 与事件持久化
- 9.8 Session Persistence
- 9.9 Checkpoint 与 Snapshot
- 9.10 Resume、Fork、Replay
- 9.11 Cancel、Interrupt 与 Suspend
- 9.12 Timeout 与 Retry
- 9.13 Long-running Agent
- 9.14 Headless Agent
- 9.15 Background Agent
- 9.16 任务优先级与调度
- 9.17 崩溃恢复与异常状态处理
- 9.18 外部副作用与重复执行控制

### 10 Agent 安全、权限与可靠性

明确沙箱、授权策略、模型审核与人工审批各自承担的控制。对照四款产品的执行权限。

**前置模块** [20](#20-软件与分布式系统基础)、[03](#03-tool-engineering-与-mcp)、[09](#09-agent-runtime-与任务生命周期)

- 10.1 Agent 威胁模型
- 10.2 Prompt Injection 与间接注入
- 10.3 数据与指令的信任边界
- 10.4 Tool Permission
- 10.5 文件系统权限
- 10.6 网络访问权限
- 10.7 Sandbox
- 10.8 容器、虚拟机与进程隔离
- 10.9 Human-in-the-Loop
- 10.10 Approval Policy
- 10.11 自动审核机制
- 10.12 最小权限原则
- 10.13 OAuth、Token 与 Credential 管理
- 10.14 多用户与多租户权限隔离
- 10.15 敏感信息保护与数据泄露防护
- 10.16 Skill、MCP 与插件供应链安全
- 10.17 危险操作拦截
- 10.18 Rollback 与补偿机制
- 10.19 操作审计
- 10.20 Agent 执行边界与资源限额

### 11 Agent Evaluation 与 Observability

用可验证的结果、执行轨迹与成本指标定位问题并做回归验证。参见 [R04](#r04--agent-评测)、[R14](#r14--评测基准)。

**前置模块** [02](#02-agent-loop)、[03](#03-tool-engineering-与-mcp)


#### Evaluation

- 11.1 Agent 评测的基本概念
- 11.2 Benchmark 与测试数据集
- 11.3 Task Success Rate
- 11.4 Outcome Evaluation
- 11.5 Trajectory Evaluation
- 11.6 Tool Calling Evaluation
- 11.7 Planning Evaluation
- 11.8 Context 与 Memory Evaluation
- 11.9 LLM-as-a-Judge
- 11.10 确定性验证与人工评测
- 11.11 SWE-bench、Terminal-Bench、GAIA 等基准
- 11.12 多轮运行与统计稳定性
- 11.13 Agent 回归测试
- 11.14 Model 与 Harness 的控制变量实验

#### Observability

- 11.15 Trace 与 Span
- 11.16 Agent 执行链路追踪
- 11.17 模型调用指标
- 11.18 Tool Call 指标
- 11.19 Token 与成本统计
- 11.20 Agent 延迟分析
- 11.21 Bad Case 分类与根因定位
- 11.22 Agent 执行记录与复现
- 11.23 线上用户反馈与持续优化

### 12 Multi-Agent Engineering

设计委派、状态隔离、共享资源管理与结果验收。以 Subagent Dispatch 为实践案例，对照 Claude Code 与 OpenCode 子 Agent。

**前置模块** [04](#04-planning-与决策系统)、[05](#05-context-engineering)、[09](#09-agent-runtime-与任务生命周期)、[10](#10-agent-安全权限与可靠性)

- 12.1 多 Agent 系统基础
- 12.2 Supervisor-Worker 架构
- 12.3 Hierarchical Agent 架构
- 12.4 Peer-to-Peer 架构
- 12.5 Agent Team 与 Swarm
- 12.6 Agent Profile 与角色定义
- 12.7 Agent Discovery
- 12.8 Agent Capability Matching
- 12.9 Task Delegation
- 12.10 Agent Communication
- 12.11 Agent-to-Agent 协议
- 12.12 子 Agent 生命周期
- 12.13 Context 传递与隔离
- 12.14 Memory 共享与隔离
- 12.15 并行任务执行
- 12.16 共享资源与并发冲突
- 12.17 任务结果聚合
- 12.18 交叉验证与结果验收
- 12.19 动态任务分配
- 12.20 Agent 选择与模型选择
- 12.21 多 Agent 成本与协作效率
- 12.22 多 Agent 失败传播与恢复

### 13 Agent 交互协议与 SDK

通过稳定接口向多个客户端提供会话、事件与审批能力。对照 Codex App Server、Claude Agent SDK、OpenCode SDK 与 dsh Headless。

**前置模块** [20](#20-软件与分布式系统基础)、[09](#09-agent-runtime-与任务生命周期)、[10](#10-agent-安全权限与可靠性)

- 13.1 Agent Core 与 Client 分离
- 13.2 Agent SDK 设计
- 13.3 Agent Server 设计
- 13.4 JSON-RPC 双向通信
- 13.5 HTTP API 与 Streaming API
- 13.6 结构化事件协议
- 13.7 Session 与 Thread 管理接口
- 13.8 Turn、Message、Item 数据模型
- 13.9 Tool Call 实时状态传递
- 13.10 Approval Request 与用户交互
- 13.11 用户消息插入与执行中断
- 13.12 客户端断线重连与事件回放
- 13.13 流式输出与背压处理
- 13.14 Headless 执行接口
- 13.15 TUI、GUI、Web 与 IDE 集成
- 13.16 跨 Agent SDK 的统一适配
- 13.17 协议版本管理与兼容性

## 第四篇 · 研读应用专题

### 14 Coding Agent Engineering

把通用执行能力应用到仓库理解、修改、验证和协作。以四款 Agent 为底层案例，以 Orca 为上层工具案例。

**前置模块** [05](#05-context-engineering)、[03](#03-tool-engineering-与-mcp)、[09](#09-agent-runtime-与任务生命周期)、[12](#12-multi-agent-engineering)、[10](#10-agent-安全权限与可靠性)、[11](#11-agent-evaluation-与-observability)

- 14.1 Coding Agent 整体架构
- 14.2 Repository Discovery
- 14.3 Code Search
- 14.4 AST、LSP 与代码语义分析
- 14.5 代码索引与依赖关系图
- 14.6 Repository Context 构建
- 14.7 文件读取、编辑与 Patch
- 14.8 Terminal 与 Shell Execution
- 14.9 Build、Lint、Test 执行
- 14.10 Debugging 与自动修复
- 14.11 Git 操作与 Diff 管理
- 14.12 Git Worktree 与工作空间隔离
- 14.13 多 Agent 并行代码开发
- 14.14 代码审核与验收
- 14.15 需求、设计、开发、测试工作流
- 14.16 长周期软件开发任务
- 14.17 Coding Agent Benchmark
- 14.18 AI-Native Software Engineering

### 15 企业 Agent 与数字员工

将 Agent 接入组织消息与业务系统，设计选择性响应、权限、审批与业务效果评估。

**前置模块** [05](#05-context-engineering)、[03](#03-tool-engineering-与-mcp)、[07](#07-skills-与知识工程)、[09](#09-agent-runtime-与任务生命周期)、[10](#10-agent-安全权限与可靠性)、[11](#11-agent-evaluation-与-observability)、[13](#13-agent-交互协议与-sdk)

- 15.1 企业 Agent 的定位
- 15.2 用户 Agent、团队 Agent、组织 Agent
- 15.3 Agent Identity
- 15.4 Event-driven Agent
- 15.5 感知、事件订阅与消息接收
- 15.6 选择性感知与响应决策
- 15.7 主动 Agent 与被动 Agent
- 15.8 定时任务与条件触发
- 15.9 企业知识库与业务上下文
- 15.10 组织关系与角色权限
- 15.11 企业业务系统集成
- 15.12 跨部门 Agent 协作
- 15.13 业务任务与工作流编排
- 15.14 Agent 长期目标管理
- 15.15 人机协作与审批
- 15.16 业务结果评价
- 15.17 Agent 投入产出与 ROI
- 15.18 企业级治理与审计

### 16 Agent Platform Engineering

将单实例执行能力扩展至可托管、可调度的多租户平台。

**前置模块** [09](#09-agent-runtime-与任务生命周期)、[10](#10-agent-安全权限与可靠性)、[13](#13-agent-交互协议与-sdk)

- 16.1 Agent Platform 整体架构
- 16.2 Control Plane 与 Execution Plane
- 16.3 Agent Registry
- 16.4 Agent 实例与生命周期管理
- 16.5 Agent as a Service
- 16.6 Agent 工作环境分配
- 16.7 Workspace Management
- 16.8 多租户与资源隔离
- 16.9 分布式任务调度
- 16.10 Agent 并发管理
- 16.11 Agent 运行时资源调度
- 16.12 Agent 托管与弹性扩缩容
- 16.13 集中式 Skills、MCP 与插件管理
- 16.14 集中式 Memory 服务
- 16.15 模型服务接入与路由
- 16.16 Agent 服务治理
- 16.17 配额、计费与成本管理
- 16.18 Agent 平台高可用设计

### 17 AI Infra 与成本治理

掌握 Agent 与模型推理基础设施的交叉部分，结合 GPU 流量调度和成本资源平台实践。

**前置模块** [18](#18-llm-基础原理)、[20](#20-软件与分布式系统基础)、[09](#09-agent-runtime-与任务生命周期)

- 17.1 模型 API 协议与适配
- 17.2 Model Provider 抽象
- 17.3 Model Gateway
- 17.4 Model Routing
- 17.5 Model Fallback
- 17.6 模型能力发现与动态选型
- 17.7 请求调度、限流与优先级
- 17.8 模型推理性能指标
- 17.9 vLLM 与推理服务基础
- 17.10 Continuous Batching
- 17.11 Prefix Cache 与 KV Cache 管理
- 17.12 GPU 资源调度
- 17.13 推理服务弹性扩缩容
- 17.14 Agent Token 预算
- 17.15 模型与任务成本归因
- 17.16 质量、成本、延迟的综合优化
- 17.17 多模型混合推理策略

## 基础参考

### 18 LLM 基础原理

理解模型的能力边界与 Agent 表现差异。

- 18.1 Transformer 与 Attention
- 18.2 Token、Tokenizer、Embedding
- 18.3 自回归生成原理
- 18.4 模型训练、SFT、RL 与推理的关系
- 18.5 Reasoning Model 与普通模型
- 18.6 Temperature、Top-P 等采样参数
- 18.7 Context Window 与最大输出长度
- 18.8 Prefill、Decode 与 KV Cache
- 18.9 Structured Output 与约束解码
- 18.10 多模态模型基础
- 18.11 模型幻觉及能力边界

### 19 Prompt Engineering

准确传递目标、约束、背景与验收标准。

**前置模块** [18](#18-llm-基础原理)

- 19.1 System、User、Assistant、Tool 等消息角色
- 19.2 指令层级与优先级
- 19.3 Zero-shot 与 Few-shot
- 19.4 推理引导与任务分解
- 19.5 结构化输出约束
- 19.6 Prompt 模板与动态构建
- 19.7 Prompt 的模块化设计
- 19.8 不同模型的 Prompt 适配
- 19.9 Prompt 版本管理
- 19.10 Prompt 测试与优化
- 19.11 Prompt 的有效性边界

### 20 软件与分布式系统基础

按 Agent 场景补齐后端工程知识。

- 20.1 同步、异步与并发模型
- 20.2 事件驱动架构
- 20.3 有限状态机
- 20.4 进程、线程与协程
- 20.5 消息队列与任务队列
- 20.6 RPC、JSON-RPC、SSE、WebSocket
- 20.7 幂等性与数据一致性
- 20.8 超时、重试、熔断与限流
- 20.9 插件架构与依赖注入
- 20.10 文件系统、进程隔离与容器
- 20.11 认证与授权基础

## 21 四款 Agent 的产品研究矩阵

矩阵列出各产品的研究入口与观察对象。分析具体实现时记录产品版本、源码 commit、文档链接和验证方式。对 Claude Code 的讨论可从官方文档及可复验行为入手。对 OpenCode 和 dsh 的研究尤其需要固定版本，例如通过 dsh 源码确认 TUI、Headless 和插件构建的能力差异。

| 研究方向 | Codex | Claude Code | OpenCode | dsh |
| --- | --- | --- | --- | --- |
| Agent Loop | 重点分析执行循环源码 | 执行行为与工具反馈 | 执行循环源码 | 重点分析执行循环源码 |
| 模型适配 | 请求构建与模型接口 | Claude 模型协同 | 多 Provider 抽象 | Adapter 插件 |
| Context | Prompt 构建与压缩 | 指令文件、上下文管理、压缩 | Compaction | 上下文管理机制 |
| Memory | 项目指令与会话状态的边界 | 记忆机制 | 项目指令 | 会话持久化 |
| Tools | Tool Handler | 内置工具、MCP | 自定义工具 | Tool Registry |
| Skills | Skills 体系 | 加载、作用域和使用时机 | Skills 加载 | Skills 插件 |
| Harness | Core 架构 | Hooks | Plugins | Cordis 插件架构 |
| Runtime | Thread、Turn、Item | Session | Session | Session Event Log |
| Multi-Agent | 子 Agent 调度 | Subagents | Primary Agent / Subagent | 子 Agent 与插件扩展 |
| Security | Sandbox、Approval | Permissions、Hooks | Permission Rules | Sandbox、Approval |
| SDK | App Server | Claude Agent SDK | SDK、Server | Headless、Bundle |
| 产品集成 | CLI、IDE、App | CLI、IDE、SDK | 多端集成 | Web、TUI、Headless |

| 产品 | 优先研究的问题 | 参考入口 |
| --- | --- | --- |
| Codex | 一次 Turn 怎么推进，Core 如何向客户端暴露可取消、可审批的事件？ | [R05](#r05--codex-执行循环)–[R07](#r07--codex) |
| Claude Code | 长会话如何管理上下文，Skills、Hooks、Subagents 各自在哪个执行环节生效？ | [R02](#r02--上下文工程)–[R03](#r03--长任务运行)、[R08](#r08--claude-code)–[R09](#r09--claude-code-扩展) |
| OpenCode | 多模型接入如何抽象，Agent 配置、权限、插件与 SDK 如何组合？ | [R10](#r10--opencode)–[R11](#r11--opencode-扩展) |
| dsh | Cordis 如何组织插件生命周期、事件和会话日志，执行循环、模型适配及工具注册如何替换？ | [R12](#r12--deepseek-harness) |

## 22 六阶段学习路线

展开章节入口见 [README 的学习路线](README.md#学习路线)。下表按能力整理验收目标。完成评测与委派练习后，可以先做第 14 章的 Coding Agent 毕业实验，再按需学习平台和企业场景。

### 各阶段学习与实践验收

| 阶段 | 模块编号 | 学习与实践验收 |
| --- | --- | --- |
| 1. 理解 Agent 本质 | 01–02、04、18–19 | 实现模型调用、工具执行和多轮反馈。用固定任务检查工具结果是否进入下一轮，以及达到轮次或时间预算时能否停止。 |
| 2. 构建 Agent 核心能力 | 03、05–07 | 实现 Context Builder、工具注册、MCP、Skills 和基础记忆。用同一任务比较上下文裁剪前后的结果，并检查错误工具参数的反馈。 |
| 3. 实现生产级 Harness | 08–10、13、20 | 引入插件、持久化、恢复、权限、审批和交互协议。验证任务被取消、客户端断连或进程退出时可得到一致的状态。 |
| 4. 多 Agent 与评测体系 | 11–12 | 引入委派、并行、验收和 Trace。对照单 Agent 基线，测量任务成功率、返工、成本和延迟。 |
| 5. Agent 平台化 | 16–17 | 实现托管、资源调度、租户隔离、模型网关和成本归因。验证预算隔离与按任务归集的成本数据。 |
| 6. 业务场景落地 | 14–15 | 设计 Coding Agent、SRE Agent 或团队数字员工的任务闭环。用仓库验证结果或业务验收标准度量表现。 |

前置关系用于安排学习深度。第一阶段从 [03](#03-tool-engineering-与-mcp) 使用最小工具接口，调用环境应有基础权限约束，并从 [11](#11-agent-evaluation-与-observability) 引入最小任务用例。第二阶段用 [03](#03-tool-engineering-与-mcp) 定义工具输入和结果，再用 [05](#05-context-engineering) 和 [06](#06-memory-engineering) 决定如何保留和复用这些信息，随后进入 [07](#07-skills-与知识工程)。第三阶段用 [08](#08-harness-engineering) 划定 Harness 边界，在需要状态机和持久化时回补 [20](#20-软件与分布式系统基础)，再把 [09](#09-agent-runtime-与任务生命周期) 的状态与事件接入 [10](#10-agent-安全权限与可靠性) 和 [13](#13-agent-交互协议与-sdk)。

## 23 Mini Agent Harness 实践

同一个项目从最小执行循环逐步演进。上层由 CLI、Web / TUI 或 Headless 接入 Agent Server / SDK。Harness 内部包含 Agent Loop、Planner、Context Manager、Memory Manager、Task Runtime、多 Agent 调度、Policy Engine、Hooks / Plugins 与 Evaluation。底层依赖 Model Adapter、Tool Registry 和 State Store，分别连接模型供应商、原生工具 / MCP / CLI、数据库或文件存储。

| 版本 | 建设目标 | 新增能力 | 对应模块 |
| --- | --- | --- | --- |
| V0.1 | Minimal Agent | Model Adapter、Agent Loop | 01–02、04、18–19 |
| V0.2 | Tool Agent | Function Calling、Tool Registry、MCP | 03 |
| V0.3 | Context Agent | History、Context Builder、Compaction | 05 |
| V0.4 | Knowledge Agent | Memory、Skills、RAG | 06–07 |
| V0.5 | Agent Runtime | Session、Event、Persistence、Resume | 09、20 |
| V0.6 | Secure Agent | Sandbox、Permission、Approval | 10 |
| V0.7 | Extensible Harness | Hooks、Plugin、SDK | 08、13 |
| V0.8 | Multi-Agent | Delegation、Scheduling、Communication | 12 |
| V0.9 | Production Agent | Evaluation、Trace、可靠性保障 | 09–11 |
| V1.0 | Agent Platform | 托管、多租户、资源与成本管理 | 16–17 |

V0.1 使用单个受限工具验证循环，V0.2 把原型接口扩展成独立的工具系统。任务用例与基础日志从 V0.1 积累，完整评测与链路追踪在 V0.9 整合。V0.5 的会话恢复实验应验证有副作用的调用会否重复执行。

实践案例可以沿用 Subagent Dispatch。主 Agent 输出范围明确的工单，dsh Headless 在分配的工作区内执行，主 Agent 根据变更、构建、测试及明确的验收条件决定通过或打回。使用 Git Worktree 演示工作目录隔离，并按工作区区分 Graphify 输出，输出目录放在项目路径外。企业 Agent 则可用群消息事件检验路由、选择性响应与推理预算。

## 24 知识模块展开模板

| 编号 | 小节 | 需要回答的问题 |
| --- | --- | --- |
| 01 | 概念与定义 | 是什么，解决哪个问题？ |
| 02 | 产生背景 | 在哪些场景产生需求，缺失时会出现什么问题？ |
| 03 | 基础原理 | 核心运行机制和数据流是什么？ |
| 04 | 核心数据模型 | 需要哪些对象、状态和数据结构？ |
| 05 | 技术实现方案 | 有哪些可行实现，各自的取舍是什么？ |
| 06 | 产品与源码分析 | Codex、Claude Code、OpenCode、dsh 如何处理，证据来自哪里？ |
| 07 | 工程设计 | 模块如何划分，接口和执行边界如何定义？ |
| 08 | 异常与边界 | 会遇到哪些失败、性能瓶颈和安全问题？ |
| 09 | 实践任务 | 如何在 Mini Agent Harness 中验证一个小闭环？ |
| 10 | 评测与验证 | 如何判定实现正确，如何量化收益与回归？ |
| 11 | 面试题与追问 | 如何从概念追问到取舍、故障与验证？ |
| 12 | 参考资料 | 有哪些官方文档、论文、源码和工程文章？ |

## 25 学习优先级

以下是基于面经、Agent 产品工程案例和个人后端及 AI Infra 背景安排的投入顺序。分数只用于规划学习投入。

| 投入 | 领域 |
| --- | --- |
| 5/5 | Agent Loop（02）、Context Engineering（05）、Memory Engineering（06）、Tool Engineering / MCP（03）、Skills Engineering（07）、Harness Engineering（08）、Agent Runtime（09）、Multi-Agent Engineering（12）、Evaluation / Observability（11） |
| 4/5 | Planning 与决策（04）、安全与权限（10）、交互协议与 SDK（13）、Agent Platform（16）、Coding Agent（14）、企业数字员工（15） |
| 3/5 | LLM 基础（18）、Prompt Engineering（19）、RAG 与知识工程（07）、AI Infra（17） |
| 2/5 | 传统软件工程基础（20），结合 Agent 场景查漏补缺 |
| 起点 | Agent 基础理论（01）沿用上一版建议，作为进入 Agent Loop 的先修模块。 |

## 26 参考资料

产品矩阵用于安排研究。章节扩展时再将具体行为绑定到版本、源码或可重复的观察记录。前序公开面经提供考察范围，专题展开时可按候选人原帖、聚合资料与延伸问题标注证据。

### R01 · Agent 与 Workflow

[Anthropic · Building effective AI agents](https://www.anthropic.com/research/building-effective-agents)

### R02 · 上下文工程

[Anthropic · Effective context engineering for AI agents](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents)

### R03 · 长任务运行

[Anthropic · Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)

### R04 · Agent 评测

[Anthropic · Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)

### R05 · Codex 执行循环

[OpenAI · Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/)

### R06 · Codex App Server

[OpenAI · Unlocking the Codex harness](https://openai.com/index/unlocking-the-codex-harness/)

### R07 · Codex

[官方源码](https://github.com/openai/codex) · [官方文档](https://developers.openai.com/codex/)

### R08 · Claude Code

[How Claude Code works](https://code.claude.com/docs/en/how-claude-code-works)

### R09 · Claude Code 扩展

[Hooks reference](https://code.claude.com/docs/en/hooks) · [Claude Code 文档索引](https://code.claude.com/docs/en/overview)

### R10 · OpenCode

[官方源码](https://github.com/anomalyco/opencode) · [官方文档](https://opencode.ai/docs/)

### R11 · OpenCode 扩展

[Agents](https://opencode.ai/docs/agents/) · [Plugins](https://opencode.ai/docs/plugins/) · [SDK](https://opencode.ai/docs/sdk/)

### R12 · DeepSeek Harness

[官方源码与架构入口](https://github.com/deepseek-ai/deepseek-harness) · [开发文档](https://deepseek-harness.github.io/deepseek-harness/)

### R13 · MCP

[Model Context Protocol Specification](https://modelcontextprotocol.io/specification/latest)

### R14 · 评测基准

[SWE-bench](https://www.swebench.com/) · [Terminal-Bench](https://www.tbench.ai/) · [GAIA](https://huggingface.co/gaia-benchmark)

