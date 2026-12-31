# 20 软件与分布式系统基础

[知识体系总纲](../agent-engineering-knowledge-system.md#20-软件与分布式系统基础) · [09 Agent Runtime](../03-reliable-agents/09-agent-runtime-and-lifecycle.md) · [13 Agent 交互协议与 SDK](../03-reliable-agents/13-agent-protocols-and-sdk.md) · [16 Agent Platform](../04-special-topics/16-agent-platform-engineering.md)

Go worker 在持续失败时执行了 4 次。已经完成复现和定位，也确认这次修复应把开发工作区的 `max_attempts` 从 4 改为 3。接下来把这条**配置写入任务**投进队列：第一个消费者写入成功但 ACK 丢了，队列再次投递；另一次运行中，用户在写入提交前后点击取消。

要正确处理，得把三个事实分开记录：**任务是什么状态、业务修改有没有提交、这次消息投递有没有被确认**。本章用同一个 SQLite 事务保存任务结果和配置写入，再用独立的队列替身模拟投递和 ACK。这个边界也帮助理解第 09 章的情况：真实配置服务在另一端时，Runtime 就必须查回执和对账。

## 1. 发布任务、领取与确认各自证明什么

队列为生产者和消费者提供缓冲。任务队列还要解决工作归属、超时、重投与终态查询。一个常见的流程如下：

| 步骤 | 谁做什么 | 此时能证明什么 |
| --- | --- | --- |
| 创建任务 | 提交端持久化 `task-1`，登记拟执行的 `edit-1`、期望版本 0、新值 3 | 已有可追踪的业务意图 |
| 发布与投递 | 队列把消息交给消费者，并分配本次交付标识 | 消费者收到了某次投递，业务写入尚未得到证明 |
| 领取 | W1 从 `queued` 原子领取成 `running`，保存执行者身份 | 当前谁可以尝试提交这个任务 |
| 提交 | 数据库在一次事务中修改配置、记操作回执、推进任务终态 | 业务动作的效果已经落地 |
| ACK | 消费者通知队列本次交付可以结束 | Broker 可以停止追踪这次交付，任务的事实仍从业务存储查 |

发布方收到 Broker 的确认，与消费者在处理后发出的 ACK 是两件事。RabbitMQ 文档把两条确认链分开说明；某些队列用可见性期限和删除回执表达类似的交付生命周期。接入时应按实际中间件核对重投与确认的语义。 [RabbitMQ 的消费者 ACK 与发布确认](https://www.rabbitmq.com/docs/confirms)

本案采用可能重投的交付模型。W1 本地事务刚提交，网络就断了，Broker 可能没收到 ACK。之后 W2 拿到的是新一次投递，但还是原来的 `task-1`、`edit-1`。它先查任务和操作回执，复用已提交的结论，再确认自己的投递。收到第二条消息并不代表应该再执行一次修改。

用命令推动工作，用事件记录事实。`CancelTask` 是停止后续工作的请求，`task.cancelled` 是取消已被业务状态机接受的事实；`task.succeeded` 同样要在写入事务提交后才可发布。消息到达顺序、客户端刷新顺序和业务提交顺序可能不同。要用任务身份、版本和操作回执把这些事实关联起来。 [09 的事件与任务状态](../03-reliable-agents/09-agent-runtime-and-lifecycle.md#事件状态和投递渠道)

## 2. 给任务、操作和每次投递独立的标识

这个练习的任务就是「在已核准的版本上改一个配置项」。`succeeded` 表示这次配置写入事务已提交；完整的 Coding Agent 修复还要在当前版本运行回归。状态机可以从一个小表开始。

| 当前状态 | 输入 | 结果 |
| --- | --- | --- |
| `queued` | 第一次合法领取 | `running`，登记持有者 |
| `queued` | 取消 | `cancelled`，没有写入 |
| `running` | 有归属的消费者完成，且版本匹配 | 同事务修改配置、保存回执和 `succeeded` |
| `running` | 有归属的消费者完成，但资源版本已经变化 | `failed`，源配置不变 |
| `running` | 取消先完成状态转换 | `cancelled`，随后到达的完成尝试不能写入 |
| 任一终态 | 同一逻辑任务被重投、晚到取消或再次查询 | 读取原终态，终态保持稳定 |

仍在 `queued` 的任务不能直接完成；另一个消费者看见 `running` 时，也不能把别人的运行当成自己的领取。实验只展示竞争中的状态和效果，未实现领取超时后的回收。生产任务领取通常有租约和代次，失联后要查询已有副作用，再安全接续。 [16 的执行器租约回收](../04-special-topics/16-agent-platform-engineering.md)

| 标识 | 如何使用 |
| --- | --- |
| `task_id` | 查询业务任务的状态和持有者。 |
| `operation_id` | 表示这次配置写入，同一个 ID 必须绑定同一目标、请求参数和预期版本。 |
| `delivery_tag` | 标识队列的本次交付，用于 ACK。新的投递有自己的 tag，不能拿旧的一次 ACK 代替。 |
| `event_id` | 标识已发生的业务事件。投影或下游处理按事件身份去重。 |

所谓幂等，要以最终效果来检验。把配置设为 3 看起来天然可重复，实际上写入可能增加版本、留下审计事件或触发下游请求。本例让同一个 `edit-1` 始终对应同一个配置变化。重投时复用其回执；同一个 ID 换成新值 5，则是请求冲突。只按消息 tag 去重捕捉不到这类重投，按参数内容去重又可能把两次独立的授权变更混成一件事。 [AWS Builders’ Library 的幂等重试设计](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/)

## 3. 并发时，把状态和写入的决定放在一起

同步或异步描述调用方怎样等结果。调用方可以同步等一次读取；提交长任务时通常先取得任务 ID，再通过查询或事件获得结果。并发描述多个操作在相近时间推进；有多核、多个进程或异步 I/O 时，其中一部分工作可以同时进行。两个消费者即使各自按同步代码顺序执行，也会在数据库上发生竞争。

线程共享进程内存，适合用锁协调同进程数据；进程拥有独立地址空间；协程在 I/O 等待让出执行权。它们都无法仅凭进程内锁保护跨进程、跨机器的任务记录。两个消费者分别读取「任务还没被领取」，再分别修改，就留下了竞态。把领取做成事务中的条件更新，或者用持久层提供的比较并写入，让状态只被一个消费者推进。

### ACK 丢失时为什么能安全重投

在本例中，配置、任务状态、写入回执和待发布的终态事件位于**同一个数据库事务**内：

1. 检查仍为 `running`、归属正确，且配置版本匹配。
2. 写入配置并递增版本，登记 `edit-1` 的实际结果。
3. 将任务推进到 `succeeded` 并登记终态事件。
4. 提交完成后才确认本次队列交付。

事务途中失败时回滚整组变更。如果提交成功但 ACK 丢失，重新连接业务存储可查到原回执；重投的消费者无需第二次写入。若数据库事务成功而事件发送失败，outbox 中仍有待发布的事件。中继进程可以继续发送，下游依其事件 ID 去重。outbox 解决同一存储事务中「状态更新与发布意图」的关联，发送端与下游仍需处理重复和断线。 [SQLite 事务](https://www.sqlite.org/lang_transaction.html) · [SQLite 隔离](https://www.sqlite.org/isolation.html)

外部工具通常无法加入 Runtime 的本地事务。此时要先记录操作意图，用稳定的操作 ID 调用执行端，再按回执或权威状态对账。只在本地放一个 `done` 字段，既无法证明目标系统已经写入，也不能让外部系统自动去重。 [09 的外部副作用与重复执行控制](../03-reliable-agents/09-agent-runtime-and-lifecycle.md#没查到回执时哪些证据够用)

### 取消与完成竞争，以提交结果决定

取消与写入完成使用同一份任务状态，在同一个可串行化的写入边界竞争。实际点击和请求到达的先后都不直接决定终态。

| 先完成的事务 | 另一个请求再到达时 | 留下的证据 |
| --- | --- | --- |
| 取消 | 完成尝试读到 `cancelled`，不写配置 | 旧值 4、版本 0、无写入回执、一个取消终态事件 |
| 配置写入 | 取消读到 `succeeded`，返回已经完成 | 新值 3、版本 1、一个写入回执、一个成功终态事件 |

这一结论依赖配置效果也在同一个事务里。如果写入已经发给不可原子控制的外部工具，取消可以先挡住后续调用并记录 `cancel_requested`，还要查已发出动作的实际结果。成功落地的修改不会因收到取消而自动撤销。需要补偿时，再用当前版本和授权处理。 [09 的取消与恢复](../03-reliable-agents/09-agent-runtime-and-lifecycle.md#暂停打断取消各自改变什么)

## 4. 超时、重试、限流与通信各有边界

- **超时**限定等待，不能单靠超时推断请求没有执行。提交或确认的结果未知时，先查持久记录。
- **重试**用来恢复暂时故障，应复用原业务操作 ID，并按剩余时间和次数预算退避。避免 SDK、队列消费者和下游客户端各自独立把重试次数乘起来。
- **熔断**在依赖持续异常时减少后续请求，给系统留恢复空间。它不会确认此前在途动作的结果。
- **限流**控制准入和并发。按租户与资源保护容量，队列上的消费者也可以限制未确认投递的数量。部分不可恢复的消息应单独留档或按策略进入死信，避免反复无效重投。 [RabbitMQ 的消费预取与确认](https://www.rabbitmq.com/docs/consumers)

RPC 用来表达「提交任务」「取消」「查询结果」等调用。JSON-RPC 用请求 ID 配对响应；SSE 可单向推送事件，WebSocket 可承载双向消息。传输层的一次读取可能只有半条消息，也可能包含多条，应由所选传输的分帧规则组装。请求响应丢了先用业务命令的幂等标识和权威状态核对，重连取回的是结果与事件，不是重做动作。队列的 ACK、RPC 回复和客户端最后应用的事件游标是三个不同的边界。 [13 Agent 交互协议与 SDK](../03-reliable-agents/13-agent-protocols-and-sdk.md#2-分清控制命令传输和事件)

### 插件和执行环境也要遵守同一契约

本文把持久存储和队列对象传给消费者，因此可以换用丢 ACK 的队列替身，不用重写业务规则。实际 Agent 可以依赖注入模型、工具、时钟和持久层；插件注册或替换实现时，要保留取消、状态、回执和错误的约定。

执行工具前要核对文件与工作区身份，并在操作系统权限或沙箱里限制文件、网络、子进程和凭据。认证确认当前调用主体，授权决定能否创建这个任务、领取它、改指定资源或查回执；收到队列消息并不能提供这些权限。实验用一个临时 SQLite 文件模拟单一配置资源和已授权任务，不实现真实的鉴权、消息代理或跨服务事务。 [10 的工具权限与沙箱](../03-reliable-agents/10-agent-safety-permissions-and-reliability.md)

## 5. 手写一条可重投、可取消的执行链

先纸上推两条轨迹。第一条，W1 提交 `edit-1` 成功，Broker 没收到 ACK，W2 重领；第二条，已经领取但还未提交时，取消与完成竞争。分别写出最终配置、任务状态、回执数和应留下的终态事件数，再对照代码。

将下面代码保存为 `state_machine_lab.py`，用 Python 3.10 或更新版本运行 `python3 state_machine_lab.py --demo` 看轨迹，用 `python3 state_machine_lab.py` 跑验收。SQLite 事务使用独立连接、先进入写事务再竞争状态；消息 ACK 在事务之外。本地替身的重投由测试主动触发，并不模拟真实 Broker 的网络、超时或租约协议。

```python
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest


TERMINAL = {"succeeded", "failed", "cancelled"}


@dataclass(frozen=True)
class Edit:
    task_id: str
    operation_id: str
    expected_revision: int
    max_attempts: int


@dataclass(frozen=True)
class Delivery:
    tag: int
    edit: Edit


EDIT = Edit("task-1", "edit-1", expected_revision=0, max_attempts=3)


class Store:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def prepare(self, edit, *, current_revision=0):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE task (
                    id TEXT PRIMARY KEY, operation_id TEXT NOT NULL UNIQUE,
                    expected_revision INTEGER NOT NULL, requested_attempts INTEGER NOT NULL,
                    state TEXT NOT NULL, owner TEXT
                );
                CREATE TABLE config (
                    id INTEGER PRIMARY KEY CHECK (id=1),
                    revision INTEGER NOT NULL, max_attempts INTEGER NOT NULL
                );
                CREATE TABLE receipt (operation_id TEXT PRIMARY KEY, revision INTEGER NOT NULL);
                CREATE TABLE outbox (task_id TEXT PRIMARY KEY, event TEXT NOT NULL);
            """)
            with db:
                db.execute("INSERT INTO config VALUES (1, ?, 4)", (current_revision,))
                db.execute("INSERT INTO task VALUES (?, ?, ?, ?, 'queued', NULL)",
                           (edit.task_id, edit.operation_id, edit.expected_revision, edit.max_attempts))

    @staticmethod
    def task_for(db, edit):
        row = db.execute(
            "SELECT operation_id, expected_revision, requested_attempts, state, owner "
            "FROM task WHERE id=?", (edit.task_id,),
        ).fetchone()
        if row is None or row[:3] != (edit.operation_id, edit.expected_revision, edit.max_attempts):
            raise ValueError("delivery conflicts with registered intent")
        return row[3], row[4]

    def claim(self, edit, worker):
        with self.transaction() as db:
            state, _ = self.task_for(db, edit)
            if state != "queued":
                return state
            db.execute("UPDATE task SET state='running', owner=? WHERE id=?", (worker, edit.task_id))
            return "claimed"

    @staticmethod
    def terminal(db, task_id, state):
        db.execute("UPDATE task SET state=? WHERE id=?", (state, task_id))
        db.execute("INSERT INTO outbox VALUES (?, ?)", (task_id, f"task.{state}"))
        return state

    def complete(self, edit, worker):
        with self.transaction() as db:
            state, owner = self.task_for(db, edit)
            if state in TERMINAL:
                return state
            if state != "running" or owner != worker:
                raise ValueError("no active claim for this worker")

            updated = db.execute(
                "UPDATE config SET max_attempts=?, revision=revision+1 WHERE id=1 AND revision=?",
                (edit.max_attempts, edit.expected_revision),
            )
            if updated.rowcount != 1:
                return self.terminal(db, edit.task_id, "failed")
            db.execute("INSERT INTO receipt VALUES (?, ?)",
                       (edit.operation_id, edit.expected_revision + 1))
            return self.terminal(db, edit.task_id, "succeeded")

    def cancel(self, edit):
        with self.transaction() as db:
            state, _ = self.task_for(db, edit)
            if state in TERMINAL:
                return state
            return self.terminal(db, edit.task_id, "cancelled")

    def snapshot(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("""
                SELECT state, config.max_attempts, config.revision,
                       (SELECT count(*) FROM receipt), (SELECT event FROM outbox)
                FROM task CROSS JOIN config
            """).fetchone()


class Queue:
    def __init__(self, edit):
        self.edit = edit
        self.tag = 0
        self.acknowledged = False
        self.drop_next_ack = False

    def deliver(self):
        if self.acknowledged:
            raise RuntimeError("message already acknowledged")
        self.tag += 1
        return Delivery(self.tag, self.edit)

    def ack(self, delivery):
        if delivery.tag != self.tag:
            raise ValueError("ACK must use the current delivery tag")
        if self.drop_next_ack:
            self.drop_next_ack = False
            return
        self.acknowledged = True


def consume(store, queue, delivery, worker):
    state = store.claim(delivery.edit, worker)
    if state == "claimed":
        state = store.complete(delivery.edit, worker)
    if state in TERMINAL:
        queue.ack(delivery)
    return state


def demo():
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "worker.sqlite"
        store = Store(path)
        store.prepare(EDIT)
        queue = Queue(EDIT)
        first = queue.deliver()
        queue.drop_next_ack = True
        print("First delivery:", first.tag, consume(store, queue, first, "w1"))
        print("ACK received:", queue.acknowledged, "stored:", store.snapshot())
        retry = queue.deliver()
        print("Redelivery:", retry.tag, consume(Store(path), queue, retry, "w2"))
        print("ACK received:", queue.acknowledged, "stored:", store.snapshot())

        for first_action in ("cancel", "complete"):
            branch = Store(Path(tmp) / f"{first_action}.sqlite")
            branch.prepare(EDIT)
            branch.claim(EDIT, "w1")
            if first_action == "cancel":
                branch.cancel(EDIT)
                branch.complete(EDIT, "w1")
            else:
                branch.complete(EDIT, "w1")
                branch.cancel(EDIT)
            print(f"{first_action} first:", branch.snapshot())


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "worker.sqlite")
        self.store.prepare(EDIT)
        self.queue = Queue(EDIT)

    def test_queued_task_cannot_finish_without_a_claim(self):
        with self.assertRaisesRegex(ValueError, "no active claim"):
            self.store.complete(EDIT, "w1")
        self.assertEqual(self.store.snapshot(), ("queued", 4, 0, 0, None))

    def test_repeat_delivery_during_active_claim_does_not_ack_or_write(self):
        first = self.queue.deliver()
        self.assertEqual(self.store.claim(first.edit, "w1"), "claimed")
        repeat = self.queue.deliver()
        self.assertEqual(consume(self.store, self.queue, repeat, "w2"), "running")
        self.assertFalse(self.queue.acknowledged)
        with self.assertRaisesRegex(ValueError, "no active claim"):
            self.store.complete(EDIT, "w2")
        self.assertEqual(self.store.snapshot(), ("running", 4, 0, 0, None))

    def test_lost_ack_then_redelivery_reuses_committed_result(self):
        self.queue.drop_next_ack = True
        original = self.queue.deliver()
        self.assertEqual(consume(self.store, self.queue, original, "w1"), "succeeded")
        self.assertFalse(self.queue.acknowledged)
        redelivery = self.queue.deliver()
        self.assertNotEqual(redelivery.tag, original.tag)
        self.assertEqual(consume(Store(self.store.path), self.queue, redelivery, "w2"), "succeeded")
        self.assertTrue(self.queue.acknowledged)
        self.assertEqual(self.store.snapshot(), ("succeeded", 3, 1, 1, "task.succeeded"))

    def test_failed_terminal_event_write_rolls_back_config_and_receipt(self):
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute("""
                CREATE TRIGGER reject_outbox BEFORE INSERT ON outbox
                BEGIN SELECT RAISE(ABORT, 'outbox unavailable'); END
            """)
        delivery = self.queue.deliver()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "outbox unavailable"):
            consume(self.store, self.queue, delivery, "w1")
        self.assertFalse(self.queue.acknowledged)
        self.assertEqual(self.store.snapshot(), ("running", 4, 0, 0, None))

    def test_same_operation_id_with_changed_arguments_is_rejected(self):
        self.assertEqual(consume(self.store, self.queue, self.queue.deliver(), "w1"), "succeeded")
        conflicting = Queue(replace(EDIT, max_attempts=5))
        with self.assertRaisesRegex(ValueError, "conflicts"):
            consume(self.store, conflicting, conflicting.deliver(), "w2")
        self.assertFalse(conflicting.acknowledged)
        self.assertEqual(self.store.snapshot(), ("succeeded", 3, 1, 1, "task.succeeded"))

    def test_cancel_then_finish_preserves_configuration(self):
        self.store.claim(EDIT, "w1")
        self.assertEqual(self.store.cancel(EDIT), "cancelled")
        self.assertEqual(self.store.complete(EDIT, "w1"), "cancelled")
        self.assertEqual(self.store.snapshot(), ("cancelled", 4, 0, 0, "task.cancelled"))

    def test_finish_then_cancel_preserves_committed_result(self):
        self.store.claim(EDIT, "w1")
        self.assertEqual(self.store.complete(EDIT, "w1"), "succeeded")
        self.assertEqual(self.store.cancel(EDIT), "succeeded")
        self.assertEqual(self.store.snapshot(), ("succeeded", 3, 1, 1, "task.succeeded"))

    def test_cancel_and_finish_race_across_independent_connections(self):
        self.store.claim(EDIT, "w1")
        gate = Barrier(2)

        def compete(action):
            gate.wait(timeout=5)
            return action()

        actions = (lambda: self.store.cancel(EDIT), lambda: self.store.complete(EDIT, "w1"))
        with ThreadPoolExecutor(max_workers=2) as workers:
            first, second = workers.map(compete, actions)
        expected = {
            "cancelled": ("cancelled", 4, 0, 0, "task.cancelled"),
            "succeeded": ("succeeded", 3, 1, 1, "task.succeeded"),
        }
        self.assertEqual(first, second)
        self.assertEqual(self.store.snapshot(), expected[first])

    def test_stale_workspace_fails_without_effect(self):
        store = Store(self.store.path.with_name("stale.sqlite"))
        store.prepare(EDIT, current_revision=1)
        self.assertEqual(consume(store, self.queue, self.queue.deliver(), "w1"), "failed")
        self.assertTrue(self.queue.acknowledged)
        self.assertEqual(store.snapshot(), ("failed", 4, 1, 0, "task.failed"))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
```

观察输出中的快照顺序为「任务状态、配置值、配置版本、回执数、终态事件」。ACK 丢失后重投，前后快照都应是 `('succeeded', 3, 1, 1, 'task.succeeded')`。取消先提交时保持旧值和空回执，写入先提交时保留新值和原来的成功事件。并发测试允许两种提交顺序，每种顺序只接受与之匹配的完整快照。测试还会让终态事件写入失败，验证未提交的配置修改与回执一并回滚，消息维持未确认。
