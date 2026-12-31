# 09 Agent Runtime 与任务生命周期

[知识体系总纲](../agent-engineering-knowledge-system.md#09-agent-runtime-与任务生命周期) · [08 Harness Engineering](../02-core-mechanisms/08-harness-engineering.md) · [10 Agent 安全、权限与可靠性](10-agent-safety-permissions-and-reliability.md) · [13 Agent 交互协议与 SDK](13-agent-protocols-and-sdk.md)

第 08 章的 Planner 提出 `c4 edit_config`，要把 worker 的总尝试次数从 4 改为 3。假设配置服务已经提交修改，Agent 进程却在把回执写进自己的数据库前崩溃了。重启后，配置服务看到的是版本 1，Runtime 只看到「已准备发出写入，结果未知」。

这时最重要的动作是**先确认已有操作落到了哪里，再决定是否继续写**。本章先用 Session、Turn 和 Task 说明要恢复的是哪项工作，再分别处理暂停、取消和进程崩溃。最后在两个独立的 SQLite 文件里复现这个崩溃窗口。

## 1. 分清 Session、Turn 和 Task

Agent Loop 根据当前输入提议下一步，Runtime 负责把任务推进到可追踪、可恢复的位置。启动模型请求、等待批准、交还控制、重连后继续和对外部动作做对账，都是运行时决策。Runtime 要根据持久状态、当前权限和工具观测判定发生了什么。

| 对象 | 管理什么 | worker 案例 |
| --- | --- | --- |
| Session · 会话 | 持续交互的身份、历史和可访问的任务引用 | `s1` 保存用户的排障对话，客户端重连后仍能打开它 |
| Turn · 一轮交互 | 一次输入触发的处理及其输出，可包含多次模型请求和工具调用 | `t1` 接收修复要求，读循环与配置，提出审批请求后交还控制 |
| Task · 任务 | 一个有验收条件的业务目标，以及计划、预算和当前执行状态 | `fix-worker` 要求把持续失败时的总尝试限制为 3，并在最终版本验收 |
| Operation · 业务操作 | 一次可独立跟踪的副作用，用操作 ID、目标、参数和回执关联 | `edit-worker-1` 将工作区版本 0 的配置从 4 改为 3 |

一种实现中，`t1` 启动 `fix-worker` 并进入等待审批状态。`t2` 收到批准后恢复同一个任务，随后产生调用 `c4` 和业务操作 `edit-worker-1`。客户端断线后，`t3` 可以只查询该任务进度。Task 可以跨多个 Turn，也可以由调度器直接启动；会话、任务和进程分别持有自己的标识与生命周期。 [02 的 Session、Turn、Step、Item](../01-first-agent/02-agent-loop.md#23-sessionturnstepitem)

从这个例子可以判断该查哪个对象。想找用户批准了什么，查 Turn 和审批记录；想看目前应该做什么，查 Task 的检查点；想确认配置改没改，查 Operation 的执行端回执。关闭会话或丢失网络连接如何影响 Task，由产品明确声明。

## 2. 暂停、取消和超时怎样推进状态

任务状态描述下一步能否调度，操作状态描述一次工具动作目前知道多少。建议分别保存。示例的主路径可以画成：

```mermaid
flowchart LR
    Q["queued"] --> R["running"]
    R --> W["waiting_approval"]
    W --> R
    R --> P["paused"]
    P --> R
    R --> U["reconciling"]
    U --> R
    R --> S["succeeded"]
    R --> C["cancel_requested"]
    P --> C
    W --> C
    U --> C
    C --> Z["cancelled"]
    R --> F["failed"]
```

这是本章的教学状态图。恢复路径进入 `running` 之前，先核对当前权限、已发出的操作和适用的版本。`reconciling` 中的任务暂停发起可能冲突的新写入，等待操作结果厘清。若取消时仍有外部操作待核对，应为其保留回执收集路径和可见的待对账状态。任务显示什么终态，可以依产品契约决定；最终报告应把已发生的副作用和未知结果交代清楚。

### 暂停、打断、取消各自改变什么

| 用户操作或事件 | Runtime 怎么做 | 已发出的写入怎么办 |
| --- | --- | --- |
| 暂停 Suspend | 停止调度新步骤，在可恢复的位置保存检查点、预算和待办。恢复时读取同一任务记录。 | 先弄清在途状态；若暂停时仍未知，记录未结操作，由对账流程继续收集事实。 |
| 打断 Interrupt | 打断当前模型请求或可中止的工具，接收新输入，再判断这次任务怎样继续。 | 根据工具契约发中止信号。收到「已申请中止」时仍应核对实际结果。 |
| 取消 Cancel | 持久记录取消请求，挡住未开始的步骤，将取消信号尽可能传到模型请求和工具。 | 能证实未执行时可直接停止；已经完成或结果未知时，分别保留回执或进入对账。已提交的修改要撤销，应走单独的补偿流程及其授权。 |
| 客户端断线 | 由任务策略决定继续运行、等待重连或请求取消。 | 断开显示流本身只改变客户端连接。Runtime 从权威状态继续跟踪操作。 |

暂停适合「稍后继续」，取消适合「停止这项工作的后续步骤」。在计算重试期间点击取消，可以停止继续安排模型调用；在服务端事务已经提交后点击取消，原修改仍然存在。取消和完成同时到来时，用持久的任务状态及其条件更新判定哪个终态已被接受，迟到的工具回执仍需关联到对应操作。可以记录「任务取消，配置已提交，尚未验收」，避免用户把取消理解成没有发生过任何修改。

### 超时先判定事实，再决定重试

对只读检查，确认调用安全且仍有预算时，可以退避重试。对写操作，模型超时、连接丢失和等待工具超时都可能只表示本地没收到结果。先读操作状态：明确未执行才考虑重新发出；已经成功就补记回执；未知时需要对账，或者在服务明确提供有效幂等契约时使用原操作 ID 重试。每次恢复使用同一任务的总时间、工具次数和重试预算。

## 3. 保存能支持恢复的证据

### 事件、状态和投递渠道

下面是一条 Runtime 中的调用记录。`seq` 在任务范围内由权威记录分配。工作区版本描述受检资源，事件序号描述记录顺序，两者不能互换。

```json
{
  "task_id": "fix-worker",
  "session_id": "s1",
  "turn_id": "t2",
  "seq": 12,
  "event": "operation_dispatching",
  "operation_id": "edit-worker-1",
  "call_id": "c4",
  "schema_version": 1,
  "target": "worker/max_attempts",
  "expected_workspace_revision": 0,
  "desired_max_attempts": 3
}
```

事件总线负责传递，权威状态由事务或事件存储保证。一条工具结果可以比另一个工具的结果先到，也可能被重复投递。应当按操作 ID 关联，按任务的当前状态、版本和前置依赖决定能否应用。一条迟到的旧版本 `verify` 可以留档，但不能推进当前版本的验收。 [03 的调用关联和业务幂等](../01-first-agent/03-tool-engineering-and-mcp.md#调用关联与业务幂等分别处理)

### Session 持久化、Checkpoint 和 Snapshot

- **Session 持久化**保留消息、任务引用、用户身份关联和必要的上下文来源。恢复消息所需的信息与重新取得执行许可是两件事。
- **Checkpoint**标记可以从哪里继续。可以记「`fix-worker` 定位完成，待执行操作为 `edit-worker-1`，已处理到事件 12」。同时保存还未确认的操作及预算。
- **Snapshot**保存某一事件位置的任务状态投影，例如当前计划、操作列表与权限快照。读入快照后，再应用后面的事件。权限快照用于解释过去的动作，恢复时要重验实际授权。

简单实现可在一个本地事务里更新状态和审计事件。采用 Event Sourcing 时，追加记录可以重建权威状态，需要明确定义事件语义、版本和顺序。无论哪一种，事件里引用的外部回执都要来自实际查询或执行结果。可观测性日志可以诊断延迟、错误或卡点；缺日志不能独立证明业务没做过。

### Resume、Fork 和 Replay

`Resume` 从已保存的状态继续同一任务，检查未结操作和当前授权。`Fork` 创建另一条计划或任务分支，保留原状态的出处；如果还使用同一个可写工作区，仍要检查资源冲突、权限和版本。`Replay` 读取已经发生的记录，以重建状态或重算验收；回放不发出新的外部写入。它可以用来调试为什么任务当时停在「待对账」。

## 4. 已写成功，回执还没落盘就崩溃

### 从两个存储节点看同一次写入

这里的「回执没落盘」指 **Runtime 的本地结果还没写入**。配置服务已在自己的存储里提交修改和回执。两个库各自有事务，Runtime 的提交无法和远端提交自动成为一件事。

| 时刻 | Runtime 记录 | 配置服务事实 |
| --- | --- | --- |
| A | 保存 `edit-worker-1`、目标、预期版本 0、新值 3，状态 `registered` | 当前值为 4，版本 0 |
| B | 先持久化 `dispatching`，再发出请求 | 请求可能尚未到达，也可能已经开始 |
| C | 仍是 `dispatching` | 配置变为 3、版本升为 1，同时提交同一操作的回执 |
| D | **Runtime 在写入本地回执前崩溃** | 配置和回执都保持已提交 |
| E | 重启后按 `edit-worker-1` 查询配置服务，核对回执并持久化本地状态 | 查同一条回执，配置没有再次修改 |

恢复时按操作 ID 取结果，核对它属于相同主体、目标和请求参数，并保留可确认版本。确认写成功，只能结束**写入操作**。任务还要在适用的当前版本运行 worker 的三个验收用例，才有依据报告成功。若读到回执版本 1 但现场已到版本 2，应先重读版本 2 的配置和测试，避免把历史写入当作当前交付结果。

### 没查到回执时，哪些证据够用

| 发现 | 恢复动作 |
| --- | --- |
| 本地仍是 `registered`，且程序严格遵守先记 `dispatching` 再发出 | 可以认定尚未进入外部调度。重新核对当前授权和版本后可继续准备发出。 |
| 本地是 `dispatching`，权威回执证明同一个操作已经成功 | 在本地补记回执，继续当前版本的验收。 |
| 查不到回执，或查询暂时不可用 | 先保留未知并继续对账。「查不到」也可能是处理未结束、同步滞后或保留期已过。 |
| 目标现在也为 3，只有资源快照可看 | 只能确认当前值。另一个操作也可能把它改成 3，需要操作归因的证据。 |
| 服务明确支持按同一操作 ID 安全重试 | 在约定有效期内、权限与参数仍适用时，可用相同 ID 重试。服务端应识别重复请求并给出已有结果，拒绝同 ID 换参数。 |
| 服务只提供读写接口，无法查操作且没有幂等契约 | 保留未知，通过审计记录或执行端核对；缺证时交给人工决定，避免盲目重做。 |

要让最后两种恢复动作可靠，服务端应将业务更新和操作回执原子提交，或提供能给出等价保证的机制。若两个结果分别落地，服务本身也会留下「状态改了但无回执」的窗口。若回执有过期时间，要覆盖允许运行时重试和对账的周期。Runtime 本地的唯一主键只能避免本地重复登记，外部副作用是否重复取决于执行端的契约。 [AWS Builders’ Library 的幂等重试设计](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/)

## 5. 长任务、后台运行和调度

长任务适合分成可以恢复的里程碑，例如「复现有证据」「定位与授权已核对」「写入已对账」「最终版本验证完成」。每个里程碑保存可验证产物与下一步。心跳可以说明某个执行者近期活跃，完成仍要看验收记录。重启后即使更换模型上下文，也能从里程碑和实际工作区起步。 [Anthropic 的长任务交接实践](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)

**Headless** 表示可以通过命令或机器接口提交并查询任务。**后台执行**指任务寿命能够独立于客户端连接。一个 Headless 调用可以前台等待，也可以只返回任务 ID。通过任务 ID 查询权威状态，事件流负责增量反馈。SSE 可用于服务端推送，WebSocket 可用于双向消息。工具调用、状态和错误应各自带结构化事件类型与关联 ID。流上的一次读取可能只收到半条消息，也可能收到多条消息，适配器按传输层的分帧规则还原消息。连接重建后用事件游标和任务快照补齐进度。详细的协议与重连见 [13 Agent 交互协议与 SDK](13-agent-protocols-and-sdk.md#2-分清控制命令传输和事件)。

调度器需要决定谁领取任务、并发上限和优先级。用可续期的租约时，领取记录可保存 `owner`、`lease_epoch` 和 `expires_at`，续期与任务状态提交通过条件更新校验当前持有者和代次。租约过期后新工作者可以接管，但旧工作者的远端请求可能已经在途；若需要阻挡旧持有者，目标写端也要检查资源级围栏令牌或适当的版本与幂等条件。只在本地更新租约不足以取消远端写入。

排查长任务何处卡住时，从 `task_id` 串起排队、领取、模型调用、审批、工具调用、回执与验收。分别看排队时长、步骤时长、重试次数、最后心跳和待对账操作，才能区分等人、等资源、模型重试与写入状态不明。超时和限额应由 Runtime 在任务与操作两个层级记录。

## 6. 手写一个最小崩溃恢复实验

先在纸上推演：Runtime 已保存 `dispatching`，配置服务保存了 `edit-worker-1` 的回执，进程重启后本地尚无结果。第一次恢复应该查询哪一侧？第二次恢复时，如果配置服务不可用，哪一侧的记录已足够继续？如果只看见配置值为 3，却查不到属于这个操作的回执，又能确认什么？

然后在一个临时目录用两个 SQLite 文件实现这条轨迹。

1. Runtime 库保存调用意图、状态和本地回执。发请求之前，先提交 `dispatching`。
2. 配置服务库在**同一个事务**中修改配置、递增版本并保存带操作 ID 的回执。重复的同一请求返回原回执。
3. 让子进程在配置事务提交后、Runtime 记回执前退出。主进程打开原文件，查询配置服务并补记。
4. 再次重开 Runtime 库，故意不给它远端查询能力。它应能从本地读取同一回执，之后交给任务的验收阶段。

把下面的代码保存为 `recovery_lab.py`。使用 Python 3.10 或更新版本，运行 `python3 recovery_lab.py --demo` 看崩溃与恢复，再运行 `python3 recovery_lab.py` 验收。实验只操作临时文件。配置服务用第二个 SQLite 文件模拟，Runtime 和它仍遵守分开的事务边界；整个示例采用串行调度，不实现队列、租约或完整的会话存储。 [SQLite 事务说明](https://www.sqlite.org/lang_transaction.html)

```python
from contextlib import closing
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


@dataclass(frozen=True)
class Edit:
    id: str
    expected_revision: int
    max_attempts: int


EDIT = Edit("edit-worker-1", expected_revision=0, max_attempts=3)
CRASH_EXIT = 73


def prepare(folder):
    runtime_path = folder / "runtime.sqlite"
    service_path = folder / "config.sqlite"
    with closing(sqlite3.connect(runtime_path)) as runtime:
        runtime.execute(
            """CREATE TABLE operations (
                id TEXT PRIMARY KEY, expected_revision INTEGER NOT NULL,
                max_attempts INTEGER NOT NULL, state TEXT NOT NULL, receipt TEXT
            )"""
        )
    with closing(sqlite3.connect(service_path)) as service:
        service.executescript(
            """CREATE TABLE config (revision INTEGER NOT NULL, max_attempts INTEGER NOT NULL);
               INSERT INTO config VALUES (0, 4);
               CREATE TABLE receipts (
                   id TEXT PRIMARY KEY, expected_revision INTEGER NOT NULL,
                   max_attempts INTEGER NOT NULL, payload TEXT NOT NULL
               );"""
        )
    return runtime_path, service_path


def begin(db, edit):
    with db:
        db.execute(
            "INSERT INTO operations VALUES (?, ?, ?, 'registered', NULL)",
            (edit.id, edit.expected_revision, edit.max_attempts),
        )


def cancel_before_dispatch(db, operation_id):
    with db:
        update = db.execute(
            "UPDATE operations SET state='cancelled' WHERE id=? AND state='registered'",
            (operation_id,),
        )
    return update.rowcount == 1


def mark_dispatching(db, operation_id):
    with db:
        update = db.execute(
            "UPDATE operations SET state='dispatching' WHERE id=? AND state='registered'",
            (operation_id,),
        )
        if update.rowcount != 1:
            raise ValueError("operation is not dispatchable")
        revision, max_attempts = db.execute(
            "SELECT expected_revision, max_attempts FROM operations WHERE id=?", (operation_id,),
        ).fetchone()
    return Edit(operation_id, revision, max_attempts)


def apply_edit(db, edit):
    with db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT expected_revision, max_attempts, payload FROM receipts WHERE id=?", (edit.id,),
        ).fetchone()
        if existing is not None:
            expected, desired, payload = existing
            if (expected, desired) != (edit.expected_revision, edit.max_attempts):
                raise ValueError("same operation ID with different parameters")
            return json.loads(payload)

        revision, previous = db.execute("SELECT revision, max_attempts FROM config").fetchone()
        if revision != edit.expected_revision:
            raise ValueError("stale configuration version")
        receipt = {
            "operation_id": edit.id, "previous_attempts": previous,
            "max_attempts": edit.max_attempts, "revision": revision + 1,
        }
        db.execute("UPDATE config SET revision=?, max_attempts=?",
                   (receipt["revision"], receipt["max_attempts"]))
        db.execute(
            "INSERT INTO receipts VALUES (?, ?, ?, ?)",
            (edit.id, edit.expected_revision, edit.max_attempts, json.dumps(receipt)),
        )
        return receipt


def query_receipt(db, operation_id):
    row = db.execute("SELECT payload FROM receipts WHERE id=?", (operation_id,)).fetchone()
    return json.loads(row[0]) if row is not None else None


def recover(db, operation_id, lookup_receipt):
    row = db.execute(
        "SELECT state, receipt, expected_revision, max_attempts FROM operations WHERE id=?",
        (operation_id,),
    ).fetchone()
    if row is None:
        return "not_registered", None
    state, payload, expected_revision, desired = row
    if state == "done":
        return "already_recorded", json.loads(payload)
    if state == "registered":
        return "ready_to_dispatch", None
    if state == "cancelled":
        return "cancelled", None

    try:
        receipt = lookup_receipt(operation_id)
    except (TimeoutError, ConnectionError):
        return "unknown", None
    if receipt is None:
        return "unknown", None
    if (receipt["operation_id"], receipt["max_attempts"], receipt["revision"]) != (
        operation_id, desired, expected_revision + 1
    ):
        return "receipt_mismatch", None

    with db:
        update = db.execute(
            "UPDATE operations SET state='done', receipt=? WHERE id=? AND state='dispatching'",
            (json.dumps(receipt), operation_id),
        )
        saved, = db.execute("SELECT receipt FROM operations WHERE id=?", (operation_id,)).fetchone()
    status = "reconciled" if update.rowcount == 1 else "already_recorded"
    return status, json.loads(saved)


def crash_after_write(runtime_path, service_path):
    with closing(sqlite3.connect(runtime_path)) as runtime:
        edit = mark_dispatching(runtime, EDIT.id)
    with closing(sqlite3.connect(service_path)) as service:
        apply_edit(service, edit)
    os._exit(CRASH_EXIT)


def launch_crash(runtime_path, service_path):
    child = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--crash-after-write",
         str(runtime_path), str(service_path)],
        timeout=10,
    )
    if child.returncode != CRASH_EXIT:
        raise RuntimeError(f"expected crash exit {CRASH_EXIT}, got {child.returncode}")


def service_unavailable(_operation_id):
    raise ConnectionError("configuration service unavailable")


def demo():
    with TemporaryDirectory() as tmp:
        runtime_path, service_path = prepare(Path(tmp))
        with closing(sqlite3.connect(runtime_path)) as runtime:
            begin(runtime, EDIT)
        launch_crash(runtime_path, service_path)

        with closing(sqlite3.connect(runtime_path)) as runtime, \
                closing(sqlite3.connect(service_path)) as service:
            print("After crash:", runtime.execute("SELECT state, receipt FROM operations").fetchone())
            print("Service config:", service.execute("SELECT revision, max_attempts FROM config").fetchone())
            print("Recovery:", recover(runtime, EDIT.id, lambda op: query_receipt(service, op)))
        with closing(sqlite3.connect(runtime_path)) as runtime:
            print("Second restart:", recover(runtime, EDIT.id, service_unavailable))


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.runtime_path, self.service_path = prepare(Path(tmp.name))
        self.runtime = self.open_db(self.runtime_path)
        self.service = self.open_db(self.service_path)

    def open_db(self, path):
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        return db

    def lookup(self, operation_id):
        return query_receipt(self.service, operation_id)

    def current_config(self):
        return self.service.execute("SELECT revision, max_attempts FROM config").fetchone()

    def test_restart_before_dispatch_preserves_registered_intent(self):
        self.assertEqual(recover(self.runtime, EDIT.id, self.lookup), ("not_registered", None))
        begin(self.runtime, EDIT)
        with closing(sqlite3.connect(self.runtime_path)) as restarted:
            self.assertEqual(recover(restarted, EDIT.id, self.lookup), ("ready_to_dispatch", None))
        self.assertEqual(self.current_config(), (0, 4))

    def test_cancel_before_dispatch_blocks_start(self):
        begin(self.runtime, EDIT)
        self.assertTrue(cancel_before_dispatch(self.runtime, EDIT.id))
        with self.assertRaisesRegex(ValueError, "not dispatchable"):
            mark_dispatching(self.runtime, EDIT.id)
        self.assertEqual(recover(self.runtime, EDIT.id, self.lookup), ("cancelled", None))
        self.assertEqual(self.current_config(), (0, 4))

    def test_dispatched_without_receipt_stays_unknown(self):
        begin(self.runtime, EDIT)
        mark_dispatching(self.runtime, EDIT.id)
        self.assertFalse(cancel_before_dispatch(self.runtime, EDIT.id))
        self.assertEqual(recover(self.runtime, EDIT.id, self.lookup), ("unknown", None))
        self.assertEqual(recover(self.runtime, EDIT.id, service_unavailable), ("unknown", None))
        self.assertEqual(self.runtime.execute("SELECT state FROM operations").fetchone(),
                         ("dispatching",))
        self.assertEqual(self.current_config(), (0, 4))

    def test_child_crash_reconciles_once_and_saves_receipt_for_later(self):
        begin(self.runtime, EDIT)
        launch_crash(self.runtime_path, self.service_path)
        self.assertEqual(self.current_config(), (1, 3))
        expected = {"operation_id": EDIT.id, "previous_attempts": 4,
                    "max_attempts": 3, "revision": 1}

        with closing(sqlite3.connect(self.runtime_path)) as restarted:
            self.assertEqual(restarted.execute("SELECT state, receipt FROM operations").fetchone(),
                             ("dispatching", None))
            self.assertEqual(recover(restarted, EDIT.id, self.lookup), ("reconciled", expected))

        with closing(sqlite3.connect(self.runtime_path)) as restarted_again:
            self.assertEqual(recover(restarted_again, EDIT.id, service_unavailable),
                             ("already_recorded", expected))
        self.assertEqual(self.current_config(), (1, 3))
        self.assertEqual(self.service.execute("SELECT COUNT(*) FROM receipts").fetchone(), (1,))

    def test_service_replay_reuses_receipt_and_rejects_different_parameters(self):
        first = apply_edit(self.service, EDIT)
        self.assertEqual(apply_edit(self.service, EDIT), first)
        with self.assertRaisesRegex(ValueError, "different parameters"):
            apply_edit(self.service, replace(EDIT, max_attempts=2))
        self.assertEqual(self.current_config(), (1, 3))

    def test_matching_config_value_does_not_prove_this_operation(self):
        begin(self.runtime, EDIT)
        mark_dispatching(self.runtime, EDIT.id)
        apply_edit(self.service, replace(EDIT, id="another-operation"))
        self.assertEqual(self.current_config(), (1, 3))
        self.assertEqual(recover(self.runtime, EDIT.id, self.lookup), ("unknown", None))

    def test_mismatched_receipt_does_not_advance_state(self):
        begin(self.runtime, EDIT)
        mark_dispatching(self.runtime, EDIT.id)
        wrong_receipt = {"operation_id": EDIT.id, "revision": 1, "max_attempts": 2}
        self.assertEqual(recover(self.runtime, EDIT.id, lambda _: wrong_receipt),
                         ("receipt_mismatch", None))
        row = self.runtime.execute("SELECT state, receipt FROM operations").fetchone()
        self.assertEqual(row, ("dispatching", None))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    elif len(sys.argv) == 4 and sys.argv[1] == "--crash-after-write":
        crash_after_write(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        unittest.main(verbosity=2)
```

示例的关键观察是：崩溃后本地仍为 `dispatching` 且没有回执，服务端已在版本 1 写入值 3。第一次恢复返回 `reconciled`，第二次恢复即使查询端不可用也能读出 `already_recorded`。这是**同一次写入的确认**。下一步才是按第 08 章的要求，在当前版本运行 worker 验收。测试还会检查另一个操作碰巧写出相同值、回执不匹配、查不到回执与取消竞态中的写入边界。
