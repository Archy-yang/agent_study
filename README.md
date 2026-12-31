# Agent 工程学习手册 · V1

这本手册面向有基本编程经验、第一次系统学习 Agent 的读者。先理解模型、工具和运行时如何配合，再用 Python 亲手写一个最小 Agent。后续章节用同一个 worker 重试案例讲清机制、失败边界和工程取舍。

## Worker 案例分支

共同任务是让 Go 队列 worker **最多执行 3 次，包含首次执行**。两条修复分支都从「持续失败时实际执行 4 次」开始，修改哪一处由定位证据决定。

```mermaid
flowchart TD
    S["01–02 复现持续失败时执行 4 次"]
    S -->|"配置为 3，但循环包含上界"| A["02 和 04 的基线：修循环边界"]
    S -->|"循环边界正确，生效配置为 4"| B["04 的变体：查配置，再修配置"]
    A --> C["14 在 Git worktree 内修改，并验证集成版本"]
    B --> D["05–13 用配置修复练上下文、授权、恢复和验收"]
    S -->|"同一症状进入团队告警"| E["15 核验指标、交接值班、确认恢复"]
    S -->|"同类任务交给平台托管"| F["16–17 预留配额、回收租约、归集模型用量"]
```

02 的练习允许在临时样例内修复。04 的配置分支要先读到生效值，写入前再核对权限与证据版本。14 的代码验收要求持续失败恰好执行 3 次，第二次和第三次成功分别在对应次数返回。15 则以值班交接回执确认送达，以新版本的连续观测窗口确认业务恢复。图中各分支共用业务症状，按下面的学习路线阅读即可。

## 学习路线

### 第一篇 · 手写第一个 Agent

1. [01 Agent 基础理论](01-first-agent/01-agent-fundamentals.md) · 区分单次模型调用、工作流和 Agent，画出动作与反馈的循环。
2. [02 Agent Loop](01-first-agent/02-agent-loop.md) · 从一个固定的模型提议开始，手写工具分发、结果回填和停止条件。
3. [03 工具系统](01-first-agent/03-tool-engineering-and-mcp.md#1-跟完一次-function-calling) · 给工具定义参数、结果和错误边界。学完本地工具后，再进阶到 [MCP](01-first-agent/03-tool-engineering-and-mcp.md#5-把同一个能力接到-mcp)。

遇到上下文窗口或角色消息，回补 [18 LLM 基础原理](reference/18-llm-fundamentals.md) 和 [19 Prompt Engineering](reference/19-prompt-engineering.md)。

### 第二篇 · 理解核心机制

1. [04 Planning 与决策系统](02-core-mechanisms/04-planning-and-decision-systems.md) · 区分相同症状下的不同原因，让计划随工具证据更新。
2. [05 Context Engineering](02-core-mechanisms/05-context-engineering.md) · 手工组装下一轮模型输入，再实现按预算选择片段的 Context Builder。
3. [06 Memory Engineering](02-core-mechanisms/06-memory-engineering.md) · 区分一次决策需要的输入和跨会话复用的信息。
4. [07 Skills 与知识工程](02-core-mechanisms/07-skills-and-knowledge-engineering.md) · 分别学习怎样复用工作方法，以及怎样检索可引用的事实。
5. [08 Harness Engineering](02-core-mechanisms/08-harness-engineering.md) · 把模型、工具、状态和扩展点放回同一个系统，解释各组件负责的检查。

### 第三篇 · 让 Agent 可控、可验证

1. [09 Runtime 与任务生命周期](03-reliable-agents/09-agent-runtime-and-lifecycle.md) · 推演中断、重试和外部副作用的恢复。
2. [10 安全、权限与可靠性](03-reliable-agents/10-agent-safety-permissions-and-reliability.md) · 区分工具权限、审批和隔离分别约束什么。
3. [11 评测与可观测性](03-reliable-agents/11-agent-evaluation-and-observability.md) · 用结果与执行轨迹建立单 Agent 的评测基线。
4. [12 Multi-Agent Engineering](03-reliable-agents/12-multi-agent-engineering.md) · 比较委派、独立审查和直接执行的条件与代价。
5. [13 交互协议与 SDK](03-reliable-agents/13-agent-protocols-and-sdk.md) · 看客户端如何接收工具事件、插入审批和断线重连。

需要状态机、事件、幂等和隔离的背景时，回补 [20 软件与分布式系统基础](reference/20-software-and-distributed-systems.md)。

### 第四篇 · 研读应用专题

- [14 Coding Agent](04-special-topics/14-coding-agent-engineering.md) · 在一份可复现的真实 Git 仓库中验证修复和集成后的结果。
- [15 企业 Agent 与数字员工](04-special-topics/15-enterprise-agents-and-digital-workers.md) · 用事件触发、选择性处理和业务验收理解团队场景。
- [16 Agent Platform](04-special-topics/16-agent-platform-engineering.md) → [17 AI Infra 与成本治理](04-special-topics/17-ai-infra-and-cost-governance.md) · 学习托管、多租户、推理资源和任务成本。

[知识体系总纲](agent-engineering-knowledge-system.md) 用于按稳定的章节编号查找知识点。上面的顺序按学习依赖来读。

## 实验环境

- **Python 3.10 或更新版本。** 先运行 `python3 --version`。若系统默认版本较旧，使用已安装的新版命令，例如 `python3.12`。本地验收代码使用 Python 标准库，无需安装 Python 第三方包。
- **第 14 章另需 Git 和 Go 1.18 或更新版本。** 用 `git --version` 和 `go version` 确认环境。在临时仓库里的真实 Go 验收使用 `python3 coding_worktree_lab.py --require-go`，缺少 Go 时会提示补齐工具链。
- **模型、MCP 与外部服务。** 默认本地练习使用规则 Planner、模型替身或模拟回执，无需 API 密钥、MCP 服务或 GPU。接实际服务是各章注明的扩展练习。

## 实验依赖

按章内说明把代码块保存成指定文件。需要导入前章代码时，将相关文件放在同一个练习目录，并在该目录运行命令。需要第 02 章的 Harness 时，取「实践任务」中的**完整参考实现** `mini_harness.py`。三个检查点合写的 `agent_loop_steps.py` 用于练习从零搭建循环。

| 练习 | 复用文件 | 本章新增文件与运行方式 |
| --- | --- | --- |
| [02 Agent Loop](01-first-agent/02-agent-loop.md#从一轮循环开始) | 直接开始 | 将三个检查点依次追加到 `agent_loop_steps.py`，每次运行 `python3 agent_loop_steps.py`。另存完整实现为 `mini_harness.py`，运行 `python3 mini_harness.py --trace`。 |
| [04 Planning](02-core-mechanisms/04-planning-and-decision-systems.md#接续实验) | 02 的 `mini_harness.py` | 保存 `planning_worker.py` 和 `test_planning_worker.py`，运行 `python3 planning_worker.py`，再运行 `python3 -m unittest -v test_planning_worker`。 |
| [08 Harness](02-core-mechanisms/08-harness-engineering.md#6-手写一条共用的执行链) | 02 的 `mini_harness.py`、04 的 `planning_worker.py` | 保存 `harness_lab.py`，运行 `python3 harness_lab.py`；加 `--demo` 看两条执行轨迹。 |
| [11 Evaluation](03-reliable-agents/11-agent-evaluation-and-observability.md#6-手写一个-trace-评分器和-ab-练习) | 02 的 `mini_harness.py`、04 的 `planning_worker.py` | 保存 `evaluation_lab.py`，运行 `python3 evaluation_lab.py`；加 `--demo` 看 Trace 和对照评分。 |
| [12 Multi-Agent](03-reliable-agents/12-multi-agent-engineering.md#7-手写一次委派和独立验收) | 02 的 `mini_harness.py`、04 的 `planning_worker.py`、11 的 `evaluation_lab.py` | 保存 `multi_agent_lab.py`，运行 `python3 multi_agent_lab.py`；加 `--demo` 看单 Agent 与多 Agent 的基线对照。 |
| [13 交互协议与 SDK](03-reliable-agents/13-agent-protocols-and-sdk.md#5-手写一次断线后的审批恢复) | 独立练习 | 从仓库根目录运行 [event_replay_lab.py](labs/13-agent-protocols/event_replay_lab.py)；加 `--demo` 看审批回复丢失后的事件补发。 |
| [14 Coding Agent](04-special-topics/14-coding-agent-engineering.md#毕业实验) | 独立练习，脚本会创建临时 Git 仓库和 Go 样例 | 保存 `coding_worktree_lab.py`，运行 `python3 coding_worktree_lab.py --require-go`。 |
| [15 企业 Agent 与数字员工](04-special-topics/15-enterprise-agents-and-digital-workers.md#5-手写团队告警接收与交接) | 独立练习 | 从仓库根目录运行 [enterprise_router_lab.py](labs/15-enterprise-agents/enterprise_router_lab.py)；加 `--demo` 看告警分流、值班交接与恢复核验。 |
| [16 Agent Platform Engineering](04-special-topics/16-agent-platform-engineering.md#6-本地演练并发预留和故障接管) | 独立练习 | 从仓库根目录运行 [platform_admission_lab.py](labs/16-agent-platform/platform_admission_lab.py)；加 `--demo` 看并发配额预留和租约接管。 |
| [17 AI Infra 与成本治理](04-special-topics/17-ai-infra-and-cost-governance.md#6-手写路由与尝试级用量账本) | 租户结算复用同目录的网关账本，ASR CSV 独立运行 | 脚本已放在 [labs/17-ai-infra](labs/17-ai-infra/)，从仓库根目录按章内命令运行。 |
| [20 软件与分布式系统基础](reference/20-software-and-distributed-systems.md#5-手写一条可重投可取消的执行链) | 独立练习 | 从仓库根目录运行 [state_machine_lab.py](labs/20-distributed-systems/state_machine_lab.py)；加 `--demo` 看 ACK 丢失后的重投和取消竞争。 |
| 01、03、05–07、09–10、18–19 | 按各章说明独立运行 | 使用对应章节的文件名和命令。 |
