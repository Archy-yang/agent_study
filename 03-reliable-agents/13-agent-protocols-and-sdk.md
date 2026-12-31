# 13 Agent 交互协议与 SDK

[知识体系总纲](../agent-engineering-knowledge-system.md#13-agent-交互协议与-sdk) · [08 Harness Engineering](../02-core-mechanisms/08-harness-engineering.md) · [09 Agent Runtime 与任务生命周期](09-agent-runtime-and-lifecycle.md) · [10 Agent 安全、权限与可靠性](10-agent-safety-permissions-and-reliability.md)

用户在 IDE 发起 worker 修复。Agent 发现生效配置为 4，提出改成 3，并等待写入审批。用户切到 TUI 点击批准，连接恰好在回复到达前断开。几秒后重连时，需要分别回答三个问题：服务端是否已经记下批准？工具有没有实际执行？客户端漏掉了哪些事件？

本章用这条交互串起 Core、Server、Client 和 SDK。最终练习会模拟**批准已被服务端接收，但客户端没有收到回复**；随后让 Runtime 推进任务，客户端重拉事件并重发原命令，验证只有一次写入。

## 1. 四层分别维护什么

| 层 | 负责什么 | 在 worker 案例里怎么分工 |
| --- | --- | --- |
| Agent Core | 管理决策与执行契约，协同 Planner、Loop、工具及验收器推进任务 | 提出修改、询问策略、调度工具，并用当前版本的测试结果决定是否完成 |
| Agent Server | 把 Core/Runtime 的能力提供给外部，校验身份、任务范围与命令，暴露查询和事件入口 | 接收用户的审批决定，查询任务状态，返回某个游标之后的事件 |
| Client | 显示可追赶的任务视图，接收用户操作并提交命令 | IDE 和 TUI 展示同一个待审批项、工具进度、验收结果与最终状态 |
| SDK | 封装连接、序列化、事件迭代、类型和错误，按契约处理重连与可重试请求 | 负责从任务游标重新订阅，或在回复丢失时用同一个命令 ID 重新查询或提交 |

第 09 章的 Runtime 持有权威任务状态，即使挂载它的 Server 有多个连接，写入和审批仍要归到同一个任务。Core 与 Server 可以在同一个进程运行，SDK 也可以封装本地进程接口。划分时看谁拥有事实、谁传递事实。客户端显示的「已点击批准」只是本地交互状态，后续以服务端事件确认。

TUI、Web、IDE 可以各自决定怎样绘制卡片、折叠日志和提示重连，共用任务 ID、审批 ID 与事件约定。Headless 入口可以读结构化输入、向 stdout 输出约定好的 JSONL 事件，把诊断日志写到 stderr；也可以返回任务 ID，让调用方之后查询。若命令只完成异步提交，应明示「已受理」；若等待了任务终态，退出码和最终事件要与成功、失败或等待输入的契约一致。

## 2. 分清控制命令、传输和事件

提交任务、批准动作、取消是**控制命令**。工具开始、工具完成、验收通过是服务端发布的**运行事件**。任务查询和快照读取只取事实。三类接口的失败与重试语义应分开定义。

- **JSON-RPC**通过 `id` 关联请求和响应。没有 `id` 的通知没有响应。双向连接允许 Server 向 Client 发出带 `id` 的审批请求，也允许 Client 查询任务。JSON-RPC 不规定字节流如何分帧：若用 stdio 并约定 JSONL，就积累输入到一整行后解码；若用长度前缀，就按指定长度收齐。一次底层读取可能得到半条或多条消息。 [JSON-RPC 2.0](https://www.jsonrpc.org/specification)
- **HTTP + SSE**常用 HTTP 提交、查状态和回复审批，用 SSE 从 Server 推送运行事件。SSE 的 `id` 可承载回放游标，浏览器的 `Last-Event-ID` 提供重连线索。应用仍要区分传输收到的 ID 与客户端已成功应用的游标。 [HTML 标准的 SSE 与 Last-Event-ID](https://html.spec.whatwg.org/multipage/server-sent-events.html#the-last-event-id-header)
- **WebSocket**适用于双向消息密集的场景，可以让命令与事件走同一连接。它的消息边界由 WebSocket 实现处理；认证、业务序号、丢线后补齐和幂等仍由应用协议约定。

这些选择不改变 `edit_config` 的许可条件。TCP 连着、HTTP 已返回成功、审批通知已收到，分别只说明对应传输或命令阶段发生了什么。

### 事件要有归属，标识要有单一用途

会话或 Thread 用来查找跨轮历史，Server 负责创建、读取、分页与归档时的访问检查。一个 Turn 下可能有用户消息、助手消息、工具调用或文件变更 Item。文本增量更新对应 Item，工具回执关联调用，任务终态由 Runtime 单独发布。对跨 Turn 持续的任务，订阅 Task 事件视图时要明确它包含哪些 Thread 和 Turn 的活动。 [09 的 Session、Turn 与 Task](09-agent-runtime-and-lifecycle.md#1-分清-sessionturn-和-task)

下面是本章的**教学协议**中的一条事件，和具体产品的线上事件名区分开。

```json
{
  "schema_version": 1,
  "task_id": "fix-worker",
  "thread_id": "thread-1",
  "turn_id": "turn-2",
  "epoch": 1,
  "seq": 3,
  "type": "approval.requested",
  "payload": {
    "approval_id": "approve-c4",
    "call_id": "c4",
    "action": "edit_config",
    "workspace": "worker-dev",
    "expected_revision": 0,
    "new_max_attempts": 3,
    "expires_at": "2030-01-01T12:00:00Z"
  }
}
```

| 标识 | 将什么连起来 |
| --- | --- |
| RPC `id` | 一次请求及其响应。若重连后改用新 RPC ID，仍可查询同一业务命令。 |
| `command_id` | 一次用户业务命令的重试，例如「Alice 同意这张审批卡」。 |
| `approval_id` 与 `call_id` | 审批针对哪次拟议工具调用；工具事件属于哪一次调用。 |
| `operation_id` | 执行端要识别的同一次业务写入。记录它用来对账和去重。 |
| `task_id`、`epoch`、`seq` | 在哪个任务、哪一代流、什么位置上应用事件。 |

这里约定同一个 `task_id + epoch` 内的事件序号连续。事件日志若按可见范围裁剪，需要先规定游标针对哪个可见流；不能给客户端承诺连续序号，却只补发它无权看的记录之外的部分。展示用时间戳可以用于排序解释，但原始到达时刻无法代替流内序号。

## 3. 一次工具审批怎么往返

以第 08 章的 `c4` 为例。上一步已查到版本 0 的生效配置为 4，Planner 请求改成 3。课堂协议按下面的顺序提交关键事件。

| seq | 事件 | 客户端怎样显示 |
| ---: | --- | --- |
| 1 | `task.started` | 任务正在运行 |
| 2 | `tool.requested(c4)` | 提议修改配置；此时没有写入 |
| 3 | `approval.requested(approve-c4, c4)` | 展示目标、值、工作区版本和有效期，等待用户选择 |
| 4 | `approval.resolved(approve-c4, allow)` | 已记下审批决定；尚需等待执行 |
| 5 | `tool.started(c4, edit-worker-1)` | 工具已开始执行，关联业务操作 ID |
| 6 | `tool.finished(c4, r1)` | 已取得写入回执，配置进入版本 1 |
| 7 | `verification.finished(r1)` | 已得到版本 1 的验收证据 |
| 8 | `task.completed` | 任务完成，最终结果绑定版本 1 |

若工具输出还有 stdout 增量，用相同 `call_id` 或 `item_id` 追加到对应面板。任务快照也保留尚未解决的审批卡片数据，重连后可直接重建显示。终态事件显式区分已完成、失败和拒绝。工具正常返回与业务测试通过也分开。客户端读到 `tool.finished` 时，只更新工具状态，等到任务验收的权威事件再展示「已修复」。

回复审批是一个有副作用的命令。客户端应把 `command_id`、`approval_id` 和决定一同发送，身份由可信会话或 API 凭据提供。Server 先核对主体、任务、动作参数、工作区版本和审批有效期，再提交审批决定。重复收到同一 `command_id` 及相同内容时返回原回执；同一个 ID 改了决定应拒绝。不同客户端即使用了两个命令 ID，也只能结算一次 `approval_id`，同决定可返回已有结果，相反决定需要冲突处理。 [10 的人工审批](10-agent-safety-permissions-and-reliability.md#一张审批卡到底批准什么)

### 三段去重保护三种不同的动作

| 边界 | 怎么做 | 防住什么 |
| --- | --- | --- |
| 客户端应用事件 | 按任务、epoch 和 seq 更新展示，只应用已补齐的连续序列 | 补发同一事件时，状态不会被旧内容倒退，也不会再产生一份待审批项 |
| 服务端结算审批命令 | 保存命令和响应，并在同一个持久边界上对审批请求做一次性状态转移 | 点击后回复丢失、两个客户端同时作答，也只会得到一次决定 |
| Runtime 执行工具 | 持久登记操作意图，用稳定的业务操作 ID 去重和对账。恢复时先查回执 | 审批已完成后进程重启或调度消息重复，不会盲目重做外部写入 |

上面的三层也处理三个不同的失败。审批响应超时只说明客户端没拿到回复；批准落盘不等于写入已发生；工具回执进入 Runtime 后，客户端能通过回放获得同一事实。生产系统需要把审批结算与待调度意图做可靠关联，例如同事务更新状态并写出待投递事件。调度仍可能重发，执行端按 `operation_id` 去重与查证。 [09 的外部副作用控制](09-agent-runtime-and-lifecycle.md#没查到回执时哪些证据够用)

### 新消息和取消同样走控制入口

用户在等审批时补充「先只读检查」，Server 将新消息记录为带任务与轮次归属的输入。Runtime 在可安全进入的边界应用新约束，必要时取消待执行动作，已有批准也要重新判断能否用于当前提议。客户端发出取消后，应区分「取消请求已受理」和实际任务终态。在途工具的回执仍按调用与操作 ID 关联。 [09 的暂停、取消与中断](09-agent-runtime-and-lifecycle.md#暂停打断取消各自改变什么)

## 4. 从断线位置重连，补齐可见状态

假设客户端已经应用 seq 1–3，看到待审批卡片。它提交批准，服务端记录了 seq 4，回复却没到客户端。恢复流程如下。

1. Client 保存任务标识、epoch、**已应用的** seq=3，以及还没收到响应的 `command_id`。重连时恢复身份并检查该任务是否仍可见。
2. 请求 `seq > 3` 的事件。Server 返回有明确范围的批次，例如水位 8 表示该批含 4–8 的完整可见事件。客户端按序去重，检查任务、epoch、缺口、水位和同序号冲突。
3. 批次全部通过后，提交新投影和游标 8。若批次缺 5，或只有 4–7 却声称到 8，则保持游标 3，重拉未确认区间。出现矛盾内容时，报告流一致性错误并按服务端契约重新同步。
4. 若仍需确认原命令的回复，用同一个 `command_id` 和相同决定查询或重试。同步投影本身只应用事件，不能自动发出新的批准或重新运行工具。

已经持久提交的旧 seq 可以按协议忽略重复发送。要检查历史项是否被服务端错误改写，需要另外保存对应的事件身份或持久记录。本章程序对未提交区间的同 seq 冲突做检查。若只把「最后收到的最大序号」当游标，收到 6 就直接跳过 4 和 5，客户端可能永远不知道审批是否已解决、工具是否真正启动。

### 日志已裁剪时，先取有水位的快照

如果日志只保留从 seq 6 开始的记录，客户端从 3 请求已无法补齐。Server 明确返回需要快照，客户端获取**某个已提交水位上的完整投影**，核对任务、当前访问范围及 epoch，再替换本地状态。若快照水位为 8，下一次请求是 `seq > 8`。快照与水位要一起读取；接收实时事件时，也要用水位之后的订阅或先缓存再衔接，避免快照请求和实时订阅之间漏掉新事件。

新 epoch 通常表示流被重建或替换。应通过可信的重新同步响应确认该换流，再以新快照为起点。客户端不能把没验证的新 epoch 混入旧序列。客户端落盘时，投影和游标也应一起提交；先保存游标再保存状态会在本地制造缺口。

### 背压和兼容性

客户端跟不上时，可对展示用文本做合并、采用独立的文本增量流、限制队列，或者让慢客户端从水位重新同步。承诺连续序号的关键状态流必须保持可追赶；审批、取消和完成信息不能静默丢弃。若某些增量可省略，需要在协议中明确哪些投影可以重建，以及客户端如何检测与补齐。连续增长的积压应有可观测的缓冲水位和重连次数。

### 统一 SDK 时保留真实能力差异

统一层可以提供 `submit`、`events`、`approve`、`cancel` 和 `get_status`，将供应商的 Thread、Turn、Item 与审批接口映射到自家的任务事件。Codex App Server 文档展示了带 Thread、Turn 和 Item 标识的 `item/commandExecution/requestApproval`；Claude Agent SDK 展示了由应用注册 `canUseTool` 回调并返回决策的方式。前者是协议交互，后者是库的回调入口。适配器需要保存原始关联及终态语义，并明确某个宿主是否具备持久事件与重连回放能力。 [Codex App Server](https://learn.chatgpt.com/docs/app-server) · [Claude Agent SDK 的审批与用户输入](https://code.claude.com/docs/en/agent-sdk/user-input)

协议演进时，可选展示字段通常可以兼容新增。无法识别的权威状态、审批语义和破坏性版本变更，应协商、走迁移层或请求兼容快照。复用固定的「待审批 → 断线 → 结果补齐」轨迹做契约测试，才能知道旧客户端实际会怎样处理新事件。支持版本与能力需要由接口声明和验证。

## 5. 手写一次断线后的审批恢复

先用表中的 seq 1–8 手推三种情况。客户端停在 3，收到 4、6、7、8，应该保留哪个游标？如果审批回复丢了，为什么重新打开审批卡发一个新决定会造成歧义？再看第 6 和第 8 条事件，哪一条足以让界面显示任务完成？

下面的程序用进程内对象模拟 Server、Core 和客户端投影，没有启动 HTTP 或 WebSocket。先批准但丢失回复，由 Core 完成一次写入和检查。客户端按原游标重连，再用同样的命令 ID 重试，核对事件、审批回执和执行计数。保存为 `event_replay_lab.py`，用 Python 3.10 或更新版本运行 `python3 event_replay_lab.py --demo` 看演示，用 `python3 event_replay_lab.py` 跑验收。

```python
from dataclasses import dataclass, replace
import sys
import unittest


TASK = "fix-worker"
CALL = "c4"
APPROVAL = "approve-c4"
OPERATION = "edit-worker-1"


class ProtocolError(ValueError):
    pass


class SnapshotRequired(ProtocolError):
    pass


@dataclass(frozen=True)
class ApprovalRequest:
    id: str
    resource: str
    expected_revision: int
    max_attempts: int
    expires_at: int


@dataclass(frozen=True)
class Event:
    task_id: str
    epoch: int
    seq: int
    kind: str
    call_id: str | None = None
    approval: ApprovalRequest | None = None
    operation_id: str | None = None
    revision: int | None = None
    passed: bool | None = None
    decision: str | None = None
    schema_version: int = 1


@dataclass(frozen=True)
class Projection:
    status: str = "queued"
    tool_status: str = "none"
    pending_approval: ApprovalRequest | None = None
    revision: int = 0
    verified_revision: int | None = None


def project(view, event):
    if event.kind == "task.started":
        return replace(view, status="running")
    if event.kind == "tool.requested":
        return replace(view, tool_status="requested")
    if event.kind == "approval.requested":
        if event.approval is None:
            raise ProtocolError("missing approval request")
        return replace(view, status="waiting_approval", pending_approval=event.approval)
    if event.kind == "approval.resolved":
        return replace(view, status="running", pending_approval=None)
    if event.kind == "tool.started":
        return replace(view, tool_status="running")
    if event.kind == "tool.finished":
        return replace(view, tool_status="finished", revision=event.revision)
    if event.kind == "verification.finished":
        return replace(view, verified_revision=event.revision if event.passed else None)
    if event.kind == "tool.denied":
        return replace(view, tool_status="denied", revision=event.revision)
    if event.kind == "task.blocked":
        return replace(view, status="blocked")
    if event.kind == "task.completed":
        return replace(view, status="succeeded")
    raise ProtocolError(f"unknown state event: {event.kind}")


@dataclass(frozen=True)
class Batch:
    task_id: str
    epoch: int
    watermark: int
    events: tuple[Event, ...]


@dataclass(frozen=True)
class Snapshot:
    task_id: str
    epoch: int
    watermark: int
    view: Projection


class Client:
    def __init__(self, task_id=TASK, epoch=1):
        self.task_id = task_id
        self.epoch = epoch
        self.cursor = 0
        self.view = Projection()

    def apply(self, batch):
        if (batch.task_id, batch.epoch) != (self.task_id, self.epoch):
            raise ProtocolError("wrong batch stream")
        if batch.watermark < self.cursor:
            raise ProtocolError("stale watermark")

        by_seq = {}
        for event in batch.events:
            if (event.task_id, event.epoch) != (self.task_id, self.epoch):
                raise ProtocolError("wrong event stream")
            if event.seq <= self.cursor:
                continue
            if event.seq > batch.watermark or event.schema_version != 1:
                raise ProtocolError("event outside batch or unsupported schema")
            if event.seq in by_seq and by_seq[event.seq] != event:
                raise ProtocolError(f"conflict at {event.seq}")
            by_seq[event.seq] = event

        view = self.view
        cursor = self.cursor
        for seq in sorted(by_seq):
            if seq != cursor + 1:
                raise ProtocolError(f"gap: expected {cursor + 1}")
            view = project(view, by_seq[seq])
            cursor = seq
        if cursor != batch.watermark:
            raise ProtocolError("incomplete replay")
        self.view, self.cursor = view, cursor

    def catch_up(self, server):
        try:
            batch = server.replay(self.cursor)
        except SnapshotRequired:
            self.install(server.snapshot())
            batch = server.replay(self.cursor)
        self.apply(batch)

    def install(self, snapshot):
        if (snapshot.task_id, snapshot.epoch) != (self.task_id, self.epoch):
            raise ProtocolError("wrong snapshot stream")
        if snapshot.watermark < self.cursor:
            raise ProtocolError("stale snapshot")
        self.view, self.cursor = snapshot.view, snapshot.watermark


@dataclass(frozen=True)
class ApprovalCommand:
    command_id: str
    approval_id: str = APPROVAL
    decision: str = "allow"
    expected_revision: int = 0


@dataclass(frozen=True)
class ApprovalReceipt:
    approval_id: str
    decision: str
    seq: int


class WorkerCore:
    def __init__(self):
        self.revision = 0
        self.max_attempts = 4
        self.writes = 0
        self.receipts = {}

    def write(self, operation_id, expected_revision, value):
        intent = (expected_revision, value)
        if operation_id in self.receipts:
            original_intent, result_revision = self.receipts[operation_id]
            if original_intent != intent:
                raise ProtocolError("conflicting operation")
            return result_revision
        if self.revision != expected_revision:
            raise ProtocolError("stale workspace")
        self.max_attempts = value
        self.revision += 1
        self.writes += 1
        self.receipts[operation_id] = (intent, self.revision)
        return self.revision

    def verify(self):
        attempts = self.max_attempts
        observed = tuple(
            (n, True) if n is not None and n <= attempts else (attempts, False)
            for n in (None, 2, 3)
        )
        return observed == ((3, False), (2, True), (3, True))


class Server:
    def __init__(self):
        self.core = WorkerCore()
        self.log = []
        self.seq = 0
        self.view = Projection()
        self.commands = {}
        self.approval = None
        self.request = ApprovalRequest(APPROVAL, "worker-dev/max_attempts", 0, 3, expires_at=100)
        self.write_allowed = True
        self.emit("task.started")
        self.emit("tool.requested", call_id=CALL)
        self.emit("approval.requested", call_id=CALL, approval=self.request)

    def emit(self, kind, **fields):
        event = Event(TASK, 1, self.seq + 1, kind, **fields)
        self.view = project(self.view, event)
        self.log.append(event)
        self.seq = event.seq

    def answer(self, actor, command, *, now):
        if actor != "reviewer":
            raise PermissionError("approval actor is not authorized")
        if (
            not command.command_id or command.approval_id != self.request.id
            or command.decision not in {"allow", "deny"}
        ):
            raise ProtocolError("invalid approval command")

        key = (actor, command.command_id)
        if key in self.commands:
            previous, receipt = self.commands[key]
            if previous != command:
                raise ProtocolError("command ID reused with different input")
            return receipt

        if self.approval is not None:
            if (
                command.decision != self.approval.decision
                or command.expected_revision != self.request.expected_revision
            ):
                raise ProtocolError("approval already resolved differently")
            self.commands[key] = (command, self.approval)
            return self.approval

        if (
            command.expected_revision != self.request.expected_revision
            or self.core.revision != self.request.expected_revision
            or now >= self.request.expires_at
        ):
            raise ProtocolError("approval expired or target changed")

        self.emit("approval.resolved", approval=self.request, decision=command.decision)
        self.approval = ApprovalReceipt(self.request.id, command.decision, self.seq)
        self.commands[key] = (command, self.approval)
        return self.approval

    def advance(self, *, now):
        if self.view.status != "running" or self.approval is None:
            return
        if (
            self.approval.decision != "allow" or not self.write_allowed
            or self.core.revision != self.request.expected_revision or now >= self.request.expires_at
        ):
            self.emit("tool.denied", call_id=CALL, revision=self.core.revision)
            self.emit("task.blocked")
            return

        self.emit("tool.started", call_id=CALL, operation_id=OPERATION)
        revision = self.core.write(OPERATION, self.request.expected_revision, self.request.max_attempts)
        self.emit("tool.finished", call_id=CALL, operation_id=OPERATION, revision=revision)
        passed = self.core.verify()
        self.emit("verification.finished", revision=revision, passed=passed)
        self.emit("task.completed" if passed else "task.blocked")

    def replay(self, cursor):
        floor = self.log[0].seq - 1 if self.log else self.seq
        if cursor < floor:
            raise SnapshotRequired("cursor older than retained events")
        return Batch(TASK, 1, self.seq, tuple(e for e in self.log if e.seq > cursor))

    def snapshot(self):
        return Snapshot(TASK, 1, self.seq, self.view)

    def compact(self):
        self.log.clear()


def demo():
    server, client = Server(), Client()
    client.catch_up(server)
    print(f"Before disconnect: cursor={client.cursor}, approval={client.view.pending_approval.id}")
    approval = ApprovalCommand("decision-1")
    server.answer("reviewer", approval, now=90)  # The reply is lost.
    server.advance(now=91)
    recovered = server.replay(client.cursor)
    print("Replayed:", [(e.seq, e.kind) for e in recovered.events])
    client.apply(recovered)
    receipt = server.answer("reviewer", approval, now=92)
    server.advance(now=92)
    print(f"Same decision receipt: seq={receipt.seq}")
    print(f"After reconnect: cursor={client.cursor}, status={client.view.status}, "
          f"verified revision={client.view.verified_revision}, writes={server.core.writes}")


class ReplayTests(unittest.TestCase):
    def waiting_client(self):
        server, client = Server(), Client()
        client.catch_up(server)
        return server, client

    def completed_batch(self, server, client):
        server.answer("reviewer", ApprovalCommand("decision-1"), now=90)
        server.advance(now=91)
        return server.replay(client.cursor)

    def test_lost_reply_and_duplicate_decisions_do_not_repeat_write(self):
        server, client = self.waiting_client()
        command = ApprovalCommand("decision-1")
        original = server.answer("reviewer", command, now=90)
        self.assertEqual(server.core.writes, 0)
        server.advance(now=91)
        client.catch_up(server)
        self.assertEqual(server.answer("reviewer", command, now=92), original)
        self.assertEqual(server.answer("reviewer", replace(command, command_id="second-click"), now=92),
                         original)
        with self.assertRaisesRegex(ProtocolError, "different input"):
            server.answer("reviewer", replace(command, decision="deny"), now=92)
        with self.assertRaisesRegex(ProtocolError, "resolved differently"):
            server.answer("reviewer", replace(command, command_id="different", decision="deny"), now=92)
        server.advance(now=93)
        self.assertEqual((client.cursor, client.view.status, server.core.writes), (8, "succeeded", 1))

    def test_worker_operation_can_be_retried_with_same_identity(self):
        server, client = self.waiting_client()
        self.completed_batch(server, client)
        self.assertEqual(server.core.write(OPERATION, expected_revision=0, value=3), 1)
        self.assertEqual(server.core.writes, 1)

    def test_current_permission_is_checked_after_approval(self):
        server, client = self.waiting_client()
        server.answer("reviewer", ApprovalCommand("decision-1"), now=90)
        server.write_allowed = False
        server.advance(now=91)
        client.catch_up(server)
        self.assertEqual((client.view.status, client.view.tool_status, server.core.writes),
                         ("blocked", "denied", 0))

    def test_wrong_actor_or_expired_approval_does_not_advance_task(self):
        server, client = self.waiting_client()
        command = ApprovalCommand("decision-1")
        with self.assertRaises(PermissionError):
            server.answer("viewer", command, now=90)
        with self.assertRaisesRegex(ProtocolError, "expired"):
            server.answer("reviewer", command, now=100)
        self.assertEqual((server.seq, client.view.pending_approval.id, server.core.writes),
                         (3, APPROVAL, 0))

    def test_approval_can_expire_before_execution(self):
        server, client = self.waiting_client()
        server.answer("reviewer", ApprovalCommand("decision-1"), now=90)
        server.advance(now=100)
        client.catch_up(server)
        self.assertEqual((client.view.status, server.core.writes), ("blocked", 0))

    def test_reordered_duplicate_events_apply_once(self):
        server, client = self.waiting_client()
        batch = self.completed_batch(server, client)
        repeated = tuple(reversed(batch.events)) + (batch.events[-1],)
        client.apply(replace(batch, events=repeated))
        client.apply(batch)
        self.assertEqual(client.view, server.snapshot().view)
        self.assertEqual(client.cursor, 8)

    def test_gap_missing_tail_and_conflict_leave_projection_unchanged(self):
        server, client = self.waiting_client()
        batch = self.completed_batch(server, client)
        original = client.view
        conflict = replace(batch.events[0], decision="deny")
        for payload, message in (
            (batch.events[1:], "gap"),
            (batch.events[:-1], "incomplete"),
            (batch.events + (conflict,), "conflict"),
            (batch.events[:-1] + (replace(batch.events[-1], epoch=2),), "wrong event stream"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ProtocolError, message):
                    client.apply(replace(batch, events=payload))
                self.assertEqual((client.cursor, client.view), (3, original))
        client.apply(batch)
        self.assertEqual(client.cursor, 8)

    def test_tool_finished_is_not_terminal_task_state(self):
        server, client = self.waiting_client()
        batch = self.completed_batch(server, client)
        client.apply(replace(batch, watermark=6, events=batch.events[:3]))
        self.assertEqual((client.view.tool_status, client.view.status), ("finished", "running"))
        self.assertEqual(batch.events[2].operation_id, OPERATION)
        client.catch_up(server)
        self.assertEqual((client.view.status, client.view.verified_revision), ("succeeded", 1))

    def test_snapshot_restores_the_waiting_approval_card(self):
        server, client = Server(), Client()
        server.compact()
        client.catch_up(server)
        self.assertEqual((client.cursor, client.view.status), (3, "waiting_approval"))
        self.assertEqual(client.view.pending_approval,
                         ApprovalRequest(APPROVAL, "worker-dev/max_attempts", 0, 3, 100))

    def test_compaction_uses_snapshot_then_replays_new_events(self):
        server, client = self.waiting_client()
        server.answer("reviewer", ApprovalCommand("decision-1"), now=90)
        server.compact()
        with self.assertRaises(SnapshotRequired):
            server.replay(client.cursor)
        client.catch_up(server)
        self.assertEqual((client.cursor, client.view.pending_approval, server.core.writes),
                         (4, None, 0))
        server.advance(now=91)
        client.catch_up(server)
        self.assertEqual((client.cursor, client.view.status, server.core.writes), (8, "succeeded", 1))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
```

预期演示输出包含 `cursor=3`、补发的 4–8 号事件、原审批回执的 `seq=4`，以及 `status=succeeded` 与 `writes=1`。验收既检查最终显示正确，也检查断线和重试没有多执行写入。进程内示例不会模拟 Server 崩溃后的持久重建；部署时，审批、任务事件水位和操作回执需要接回第 09 章的持久化与对账逻辑。
