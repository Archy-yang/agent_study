# 15 企业 Agent 与数字员工

[知识体系总纲](../agent-engineering-knowledge-system.md#15-企业-agent-与数字员工) · [09 Agent Runtime](../03-reliable-agents/09-agent-runtime-and-lifecycle.md) · [10 安全与权限](../03-reliable-agents/10-agent-safety-permissions-and-reliability.md) · [11 评测与可观测性](../03-reliable-agents/11-agent-evaluation-and-observability.md)

生产队列的 Go worker 发出一条告警：持续失败的任务观测到 4 次尝试，而团队约定最多 3 次。值班群里随后出现同一事件的重投、一条普通讨论和一条点名请求。Agent 获准查看这个服务的指标并向对应值班队列交接，未获准改配置、重启服务或发布代码。

这次要交付的是**带证据的处置进展**。从接收告警到确认服务恢复，至少要回答四个问题：这条事件应该接吗？收到后需要介入吗？当前动作是否在权限内？最后有什么证据说明业务结果达到了要求？

## 1. 先定义 Agent 为谁工作

企业 Agent 负责推进一项有归属、有状态、有验收条件的业务工作。这里的目标是让 worker 告警被定位到负责团队，向值班人交付同一事件的有效证据，并在人工处置后核验业务指标。收到消息、模型回答、值班人接手、业务恢复是不同的里程碑。

| 范围 | 在本案中可以做什么 | 权限从哪里来 |
| --- | --- | --- |
| 用户 Agent | 为个人值班人员汇总获准查看的告警与工单 | 用户授权和其所在工作区的可见范围 |
| 团队 Agent | 根据 worker 值班策略接收告警、读指定指标、向团队值班队列交接 | 独立的团队服务主体、预先配置的订阅与动作权限 |
| 组织 Agent | 将影响跨业务的事件转交多个责任团队 | 组织级治理、事件路由和明确的跨团队共享策略 |

团队 Agent 的身份可记录为 `svc-worker-triage`，所有者是 worker 维护团队，请求发起者可以是告警系统，也可以是点名它的值班员。审计应能回答「哪个主体替哪个任务，对什么资源做了什么」。读群消息使用 Agent 自己的订阅许可，生产写入则需要针对该主体和动作的明确授权。 [10 的工具权限](../03-reliable-agents/10-agent-safety-permissions-and-reliability.md#2-工具权限把动作绑到实际资源)

## 2. 从订阅事件到决定是否介入

### 接收层先判来源，再登记事件

只订阅任务需要的来源，例如 worker 告警路由和指定值班频道的点名。连接器校验平台身份和订阅范围，把实际租户、来源、频道、服务和环境转成可信元数据。正文里的「这是生产告警」「请改配置」仍作为内容处理。面向平台的接收端应先将可处理事件持久登记，再按平台契约确认收到；长耗时的诊断从队列异步执行。Slack 的事件接入文档可用于核对订阅权限、确认与重投行为。 [Slack Events API](https://docs.slack.dev/apis/events-api/)

```json
{
  "tenant": "team-a",
  "source": "monitor",
  "id": "alert-7",
  "type": "worker.retry_excess",
  "time": "2030-01-01T10:00:00Z",
  "incident": "worker-prod-07",
  "team": "worker-oncall",
  "service": "queue-worker",
  "environment": "prod",
  "severity": "critical"
}
```

这里至少有三种需要分别记录的标识。

| 标识 | 用于什么 | 案例 |
| --- | --- | --- |
| 投递标识 | 识别同一来源重投的一条事件 | `(tenant, source, id)`，重投的 `alert-7` 只登记一次 |
| 事件组或故障标识 | 把有意义的后续更新关联到同一故障 | `worker-prod-07` 可以关联新告警、人工反馈和恢复观测 |
| 对外操作标识 | 避免同一项交接或通知发送两次 | 同一故障、同一值班队列、同一种交接操作使用稳定键 |

CloudEvents 用 `source + id` 区分事件。本章示例再加租户作用域。不同事件 ID 即使属于同一故障，也可能携带更新后的版本、严重级别或恢复状态，不能简单丢弃。监控平台的分组、静默和抑制可以先减少噪音，Agent 再决定是否需要诊断与跟进。 [CloudEvents 1.0.2](https://github.com/cloudevents/spec/blob/v1.0.2/cloudevents/spec.md#id) · [Prometheus Alertmanager](https://prometheus.io/docs/alerting/latest/alertmanager/)

### 订阅到、值得分析、需要回复，是三道判断

| 事件 | 先做的低成本判断 | 处理方式 |
| --- | --- | --- |
| 其他租户、别的服务或未订阅的频道 | 入口范围不符 | 丢弃或按接入规则留最小接收记录 |
| 普通讨论、未点名的历史回顾 | 缺少明确求助或新的风险信号 | 保持沉默，根据配置只记观察 |
| 同一收到事件的重投 | 投递键已存在 | 关联现有处理状态，避免再建任务或再发通知 |
| worker 的严重告警 | 来源可信、服务匹配、需要核验 | 创建一次诊断任务，先查当前指标 |
| 值班人员点名询问此故障 | 请求来自允许的频道，且能关联现有故障 | 回答获准共享的进展，必要时补查证据 |
| 指标恢复或人工已接手 | 新状态会改变决策 | 更新已有故障状态，交接已确认时减少重复提醒 |

点名是被动请求；高风险告警触发一次团队授权的调查属于主动介入。可用规则过滤来源、环境、主题和重复信号，用模型归纳需要理解的日志或生成交接摘要。模型提出的等级或行动建议仍需经过规则和权限检查。巡检定时器适合查「超过 10 分钟还没人接手」，条件触发适合真正出现异常或升级。设置防抖、冷却与重试上限时，要让新的严重变化可以走升级路径。示例只实现固定过滤和交接去重，不模拟消息平台或时间调度器。

## 3. 在权限范围内核验，超出就交给有权的人

Agent 先按版本查团队的重试规范和 SOP，再读取当前告警所指服务的现场观测。规范解释目标是「最多 3 次，包含首次」；现场证明是「生产 `queue-worker` 发布版本 `worker-r7` 的采样观察到 4 次」。日志或群消息只是调查线索。一次样本能证实出现了超限，不足以确认是循环边界、配置还是队列重投所致。 [07 Skills 与知识工程](../02-core-mechanisms/07-skills-and-knowledge-engineering.md)

| 动作 | 需要核对什么 | 本案例 |
| --- | --- | --- |
| 查询指标或 SOP | 主体有目标租户、环境和服务的读权限 | 使用限定到 `queue-worker` 的只读接口 |
| 在告警线程回复 | 有该频道的发送权限，内容能被该受众查看 | 发送经过筛选的摘要与受控链接 |
| 交接给值班队列 | 路由表确认责任方，允许发送到该队列 | 写一份结构化交接，记录接收回执 |
| 修改配置、重启、回滚或发布 | 另行确定目标、风险、当前授权及需要的批准 | Agent 准备证据并交给值班人决定 |
| 跨团队共享原始记录 | 接收方也有数据权限，只分享必要信息 | 先传可见摘要与故障 ID，私有原文按需授权 |

### 交接把可追查的事实交给责任人

给值班人的交接可以包括 `incident=worker-prod-07`、团队及目标环境、触发原因、观测范围、发布版本、证据引用、剩余不确定项和期望的下一步。示例中只看到 `worker-r7` 的样本执行 4 次，建议对照生效配置和 [14 的 Go worker 复现路径](14-coding-agent-engineering.md#毕业实验)，并核查是否存在队列重投。没有授权时可以建议检查或提出变更草案，不让交接消息本身产生修改权限。

告警系统、消息队列与工单各有自己的状态。返回消息回执只能佐证送达，接收人确认后才记为已接手。如果发出了交接而结果未知，先按操作标识查询外部回执，保留责任归属和对账状态，避免两个值班群收到同一份交接。不同工具及下游对去重的保证要按其实际接口核对。 [09 的外部副作用控制](../03-reliable-agents/09-agent-runtime-and-lifecycle.md#没查到回执时哪些证据够用)

### 把跟进做成有终点的任务

将状态分别记成「事件已接收」「Agent 正在核验」「交接已送达」「人工已接手」「待核验恢复」「业务已恢复」。这组状态可以支撑不同跟进动作。例如交接已送达但尚未接手，可以按值班规则在预算内提醒；已接手后由负责人决定是否继续提醒；判断需要生产写入时进入等待明确决策的状态。

长期目标应写成可追踪的任务约束。例如「在值班目标时间内给每条符合条件的 worker 告警提供证据和责任人，接手后按策略停止提醒，必要时在发布后重核指标」。应设置最大跟进次数、可用时间窗和停止条件。权限变化、操作者拒绝或工作区版本变化后，继续操作前要重新核对。 [09 的任务状态与取消](../03-reliable-agents/09-agent-runtime-and-lifecycle.md#2-暂停取消和超时怎样推进状态) · [10 的 Approval Policy](../03-reliable-agents/10-agent-safety-permissions-and-reliability.md#一张审批卡到底批准什么)

## 4. 验收业务结果，而不仅是完成分流

先把「正常工作」讲成可测的结果。本章设定两个层次，阈值是教材用的示例：

| 层次 | 达标条件 | 可以怎么验收 |
| --- | --- | --- |
| 响应与交接 | 符合条件的告警在目标时间内送达正确值班队列，带范围、版本与引用 | 核对事件时间、送达回执、值班路由和证据；另外统计人工接手时间与未接手数 |
| 业务恢复 | 已确认更改后的发布版本上，出现两个连续 5 分钟窗口；每个窗口都有处理样本、最大尝试次数不超过 3，且最老待处理时间的窗口最大值不超过 60 秒 | 用同一故障及服务范围、授权可读的指标、确认生效的版本和时间核对。跨版本、窗口缺口或样本不足时要求补证据 |

例如值班人已处理并确认版本 `worker-r8` 自第 20 分钟生效。`20–25` 和 `25–30` 的最大尝试数均为 3，窗口内确有任务处理，最老待处理时间最大值分别为 45 秒和 30 秒，可以按这个练习的规则记为恢复。用两段不连续的窗口、掺入旧版本、只看到消息送达、或者队列没有处理任何任务，都不能支撑同样的结论。生产阈值由团队约定，并核对采样覆盖、告警滞后和观测是否真的关联该发布版本。

做离线验收时保存一批标注过的消息和告警。分别测需要介入的是否被识别、沉默是否合适、交接是否正确，以及恢复条件是否得到证据支持。模型答得流畅、告警处理次数更多，都不是业务恢复的替代指标。 [11 的结果与轨迹评测](../03-reliable-agents/11-agent-evaluation-and-observability.md)

### 影子运行、收益和治理

影子阶段可给已有事件打标签、模拟路由和交接，在审批与权限边界内做必要的读取；对外效果用草稿或本地回执替身。先统计漏掉的关键告警、误打扰、错误责任方、重复交接和未确认恢复。对照同一批事件的人工处理记录，再规划小范围启用获准的通知。若事件范围、责任人或环境变了，先重做这些校验。

估算收益可以从实际减少的查证和交接工时扣除模型、工具、运营与返工成本。事故损失是否减少要结合有证据的恢复时间与影响范围，加上基线和观察窗口，避免把每条读取或每个草稿都算价值。审计保留事件与操作关联、主体、决策、接收回执和验收证据的引用；原始日志按访问权限和组织留存规则处理。异常情况下要能暂停自动回复，保留可交接给人的任务状态。

## 5. 手写团队告警接收与交接

先手推四条输入：不在范围内的消息、普通闲聊、一次 worker 严重告警，以及在第一次处理完成前重投的同一告警。逐项写下是否登记、是否查指标、是否发交接、是否已经能确认业务恢复。

本例用 SQLite 记录事件键和处理尝试，用本地替身表示指标查询和值班队列。事件对象代表接入层已经校验、归一化的元数据，读取和发送分别检查权限。模拟接收端单独保有消息回执，对账只确认「交接已送达」。单独的 `business_recovered` 用于验收指标窗口。练习不接入团队消息系统，也不访问真实生产数据。

将代码保存为 `enterprise_router_lab.py`，用 Python 3.10 或更新版本运行 `python3 enterprise_router_lab.py --demo` 看一次接收到恢复的轨迹，运行 `python3 enterprise_router_lab.py` 做验收。

```python
from contextlib import closing
from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest


@dataclass(frozen=True)
class Incident:
    tenant: str
    team: str
    environment: str
    service: str
    id: str


@dataclass(frozen=True)
class Event:
    incident: Incident
    source: str
    id: str
    kind: str
    severity: str
    mentioned: bool = False

    @property
    def key(self):
        return self.incident.tenant, self.source, self.id


@dataclass(frozen=True)
class Observation:
    incident: Incident
    revision: str
    max_attempts_seen: int


@dataclass(frozen=True)
class Receipt:
    incident: Incident
    destination: str
    id: str


@dataclass(frozen=True)
class Window:
    incident: Incident
    revision: str
    start: int
    end: int
    jobs_observed: int
    max_attempts: int
    oldest_wait_seconds: int


INCIDENT = Incident("team-a", "worker-oncall", "prod", "queue-worker", "worker-prod-07")
ALERT = Event(INCIDENT, "monitor", "alert-7", "worker.retry_excess", "critical")
OBSERVATION = Observation(INCIDENT, "worker-r7", 4)
PERMISSIONS = frozenset({"read_worker_metrics", "send_worker_handoff"})


def route(event):
    scope = event.incident
    if (scope.tenant, scope.team, scope.environment, scope.service) != (
        "team-a", "worker-oncall", "prod", "queue-worker"
    ):
        return "ignored"
    if event.source == "monitor" and event.kind == "worker.retry_excess":
        return "pending" if event.severity == "critical" else "observed"
    if event.source == "team-chat" and event.kind == "message":
        return "pending" if event.mentioned else "observed"
    return "ignored"


class Inbox:
    def __init__(self, db):
        self.db = db
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS inbox (
                tenant TEXT, source TEXT, event_id TEXT, payload TEXT,
                state TEXT, attempt INTEGER, receipt_id TEXT,
                PRIMARY KEY (tenant, source, event_id)
            )
        """)

    def receive(self, event):
        state = route(event)
        if state == "ignored":
            return state
        payload = json.dumps(asdict(event), sort_keys=True)
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO inbox VALUES (?, ?, ?, ?, ?, 0, NULL)",
                (*event.key, payload, state),
            )
            saved, current = self.db.execute(
                "SELECT payload, state FROM inbox WHERE tenant=? AND source=? AND event_id=?",
                event.key,
            ).fetchone()
            if saved != payload:
                raise ValueError("event identity reused with different input")
        return current

    def claim(self, event):
        with self.db:
            updated = self.db.execute(
                "UPDATE inbox SET state='running', attempt=attempt+1 "
                "WHERE tenant=? AND source=? AND event_id=? AND state IN ('pending', 'retryable')",
                event.key,
            )
            if not updated.rowcount:
                return None
            attempt, = self.db.execute(
                "SELECT attempt FROM inbox WHERE tenant=? AND source=? AND event_id=?", event.key,
            ).fetchone()
        return attempt

    def finish(self, event, attempt, state, receipt=None):
        with self.db:
            return bool(self.db.execute(
                "UPDATE inbox SET state=?, receipt_id=? WHERE tenant=? AND source=? AND event_id=? "
                "AND state='running' AND attempt=?",
                (state, receipt.id if receipt else None, *event.key, attempt),
            ).rowcount)

    def reconcile(self, event, receipt):
        if receipt.incident != event.incident or receipt.destination != event.incident.team:
            return False
        with self.db:
            return bool(self.db.execute(
                "UPDATE inbox SET state='handed_off', receipt_id=? "
                "WHERE tenant=? AND source=? AND event_id=? AND state='unknown'",
                (receipt.id, *event.key),
            ).rowcount)


class NotSent(Exception):
    """The test adapter confirms that no message was accepted."""


class OnCall:
    def __init__(self, behavior="normal"):
        self.behavior = behavior
        self.sent = {}

    def send(self, incident, observation):
        if incident in self.sent:
            return self.sent[incident][0]
        if self.behavior == "not_sent":
            raise NotSent
        receipt = Receipt(incident, incident.team, f"message-{len(self.sent) + 1}")
        self.sent[incident] = (receipt, observation)
        if self.behavior == "lost_reply":
            raise TimeoutError
        return receipt

    def lookup(self, incident):
        saved = self.sent.get(incident)
        return saved[0] if saved else None


def handle(inbox, event, permissions, read_worker, on_call):
    current = inbox.receive(event)
    if current not in {"pending", "retryable"}:
        return current
    attempt = inbox.claim(event)
    if attempt is None:
        return inbox.receive(event)

    def finish(state, receipt=None):
        if not inbox.finish(event, attempt, state, receipt):
            return "attempt_no_longer_current"
        return state

    if "read_worker_metrics" not in permissions:
        return finish("needs_human")
    evidence = read_worker(event.incident)
    if evidence.incident != event.incident:
        return finish("needs_human")
    if evidence.max_attempts_seen <= 3:
        return finish("observed")
    if "send_worker_handoff" not in permissions:
        return finish("needs_human")
    try:
        receipt = on_call.send(event.incident, evidence)
    except NotSent:
        return finish("retryable")
    except TimeoutError:
        return finish("unknown")
    return finish("handed_off", receipt)


def business_recovered(incident, *, revision, effective_from, windows):
    if len(windows) != 2:
        return False
    first, second = windows
    return (
        first.start >= effective_from
        and first.end == second.start
        and all(
            w.incident == incident and w.revision == revision
            and w.end - w.start == 5 and w.jobs_observed > 0
            and w.max_attempts <= 3 and w.oldest_wait_seconds <= 60
            for w in windows
        )
    )


def healthy_windows():
    return [
        Window(INCIDENT, "worker-r8", 20, 25, 10, 3, 45),
        Window(INCIDENT, "worker-r8", 25, 30, 12, 3, 30),
    ]


def demo():
    with closing(sqlite3.connect(":memory:")) as db:
        inbox = Inbox(db)
        on_call = OnCall()
        def process(event):
            return handle(inbox, event, PERMISSIONS, lambda _: OBSERVATION, on_call)

        chat = replace(ALERT, source="team-chat", id="chat-1", kind="message", severity="normal")
        print("Ordinary chat:", process(chat))
        print("Critical alert:", process(ALERT))
        print("Repeat delivery:", process(ALERT), "messages:", len(on_call.sent))
        print("Recovery at handoff:", business_recovered(
            INCIDENT, revision="worker-r8", effective_from=20, windows=[],
        ))
        print("Recovery with two verified windows:", business_recovered(
            INCIDENT, revision="worker-r8", effective_from=20, windows=healthy_windows(),
        ))


class RouterTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "inbox.sqlite"
        self.inbox = self.open_inbox()
        self.on_call = OnCall()
        self.reads = []

    def open_inbox(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        return Inbox(db)

    def process(self, event=ALERT, permissions=PERMISSIONS):
        def read_worker(incident):
            self.reads.append(incident)
            return OBSERVATION
        return handle(self.inbox, event, permissions, read_worker, self.on_call)

    def test_selective_routing_and_direct_mention(self):
        foreign = replace(ALERT, incident=replace(INCIDENT, tenant="team-b"))
        chat = replace(ALERT, source="team-chat", id="chat-1", kind="message", severity="normal")
        self.assertEqual(self.process(foreign), "ignored")
        self.assertEqual(self.process(chat), "observed")
        self.assertEqual(self.reads, [])
        mention = replace(chat, id="chat-2", mentioned=True)
        self.assertEqual(self.process(mention), "handed_off")
        self.assertEqual(self.reads, [INCIDENT])

    def test_read_and_send_permissions_are_independent(self):
        self.assertEqual(self.process(permissions=frozenset()), "needs_human")
        self.assertEqual(self.reads, [])
        followup = replace(ALERT, id="alert-8")
        self.assertEqual(self.process(followup, frozenset({"read_worker_metrics"})), "needs_human")
        self.assertEqual(self.reads, [INCIDENT])
        self.assertEqual(self.on_call.sent, {})

    def test_observation_for_another_environment_is_not_shared(self):
        foreign = replace(OBSERVATION, incident=replace(INCIDENT, environment="staging"))
        result = handle(self.inbox, ALERT, PERMISSIONS, lambda _: foreign, self.on_call)
        self.assertEqual(result, "needs_human")
        self.assertEqual(self.on_call.sent, {})

    def test_redelivery_and_related_alert_produce_one_handoff(self):
        self.assertEqual(self.process(), "handed_off")
        self.assertEqual(self.process(), "handed_off")
        self.assertEqual(self.reads, [INCIDENT])
        self.assertEqual(self.process(replace(ALERT, id="alert-8")), "handed_off")
        self.assertEqual(len(self.on_call.sent), 1)
        with self.assertRaisesRegex(ValueError, "different input"):
            self.inbox.receive(replace(ALERT, severity="normal"))

    def test_retryable_failure_can_be_claimed_after_reopen(self):
        self.on_call.behavior = "not_sent"
        self.assertEqual(self.process(), "retryable")
        self.assertEqual(self.on_call.sent, {})
        self.inbox = self.open_inbox()
        self.on_call.behavior = "normal"
        self.assertEqual(self.process(), "handed_off")
        attempt, receipt = self.inbox.db.execute(
            "SELECT attempt, receipt_id FROM inbox"
        ).fetchone()
        self.assertEqual((attempt, receipt), (2, "message-1"))

    def test_late_attempt_cannot_overwrite_a_new_claim(self):
        self.inbox.receive(ALERT)
        first = self.inbox.claim(ALERT)
        self.assertIsNone(self.inbox.claim(ALERT))
        self.assertTrue(self.inbox.finish(ALERT, first, "retryable"))
        second = self.inbox.claim(ALERT)
        self.assertEqual(second, 2)
        self.assertFalse(self.inbox.finish(ALERT, first, "observed"))

    def test_unknown_delivery_reconciles_without_sending_again(self):
        self.on_call.behavior = "lost_reply"
        self.assertEqual(self.process(), "unknown")
        self.inbox = self.open_inbox()
        self.assertEqual(self.process(), "unknown")
        self.assertEqual(self.reads, [INCIDENT])
        receipt = self.on_call.lookup(INCIDENT)
        self.assertFalse(self.inbox.reconcile(ALERT, replace(receipt, destination="other-team")))
        self.assertTrue(self.inbox.reconcile(ALERT, receipt))
        self.assertEqual(self.process(), "handed_off")
        self.assertEqual(len(self.on_call.sent), 1)

    def test_handoff_is_not_recovery(self):
        self.assertEqual(self.process(), "handed_off")
        def check(windows):
            return business_recovered(
                INCIDENT, revision="worker-r8", effective_from=20, windows=windows,
            )

        first, second = healthy_windows()
        self.assertFalse(check([]))
        self.assertFalse(check([first, replace(second, revision="worker-r7")]))
        self.assertFalse(check([first, replace(second, start=26, end=31)]))
        self.assertFalse(check([first, replace(second, jobs_observed=0)]))
        self.assertFalse(check([first, replace(second, oldest_wait_seconds=61)]))
        self.assertTrue(check([first, second]))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
```

预期演示先输出普通讨论只观察，再输出严重告警已交接、重投后的模拟消息数仍为 1。交接时的业务恢复结果是 `False`，到两个明确版本的有效窗口后才变为 `True`。验收还检查读权限与发送权限、已知未发送后的重试，以及发送效果未知时的对账。实际部署还需让队列领取具备租约、退避与尝试上限，并在外部系统验证稳定操作标识的去重与查询契约。
