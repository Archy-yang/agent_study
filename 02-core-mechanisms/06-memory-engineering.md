# 06 Memory Engineering

[知识体系总纲](../agent-engineering-knowledge-system.md#06-memory-engineering) · [05 Context Engineering](05-context-engineering.md) · [07 Skills 与知识工程](07-skills-and-knowledge-engineering.md)

上一章，我们把旧的循环边界假设移出模型输入，保留它被推翻的证据。第二天，另一次 worker 排障也遇到了多执行一次的问题。上次运行留下了三条信息：

- 在项目 `worker` 的重试规范第 3 版中，`max_attempts` 指总尝试次数，包含首次。
- 上次排查时，某个工作区的生效配置是 4。
- 那次修复中，先复现，再对照循环和生效配置，比直接改循环更有用。

三条信息的用途分别是解释一个参数、追溯一次观测、给下一次排查提供思路。若把它们连同长日志一起保存并原样带入新任务，Agent 很容易把「昨天是 4」当成「今天仍是 4」。本章要解决的是**什么值得跨会话保存，以及下一次凭什么仍然可以使用它**。

读完本章，可以用三项练习检查理解程度。

- 把一次任务中的对话、执行状态、短期材料和长期记忆放到合适的位置。
- 为一条项目记忆设计作用域、语义键、来源、版本和有效期，推演新任务如何找到并核验它。
- 手写一个最小记忆查询器，验证语义匹配错误、同版本冲突、过期和删除后的查询行为。

## 1. 先区分任务现场和可复用记忆

| 信息放在哪里 | 它负责回答什么 | worker 例子 |
| --- | --- | --- |
| History · 交互与执行历史 | 这次任务过去发生了什么？ | 用户目标、工具调用、原始结果、计划变更 |
| State · 任务状态 | 任务现在到哪一步，接下来还能做什么？ | 等待配置修改回执、当前工作区版本、尚未完成的验证 |
| Working Memory · 工作记忆 | 接下来的推理需要哪些已知事实和未决假设？ | 循环已证实使用严格小于，下一步核对生效配置 |
| Long-term Memory · 长期记忆 | 以后的任务有哪些信息可以查回重用？ | 第 3 版重试规范里，`max_attempts` 包含首次 |
| Context · 本轮模型输入 | 模型在这次请求中实际看到什么？ | 任务目标、相关工作记忆、通过筛选的跨会话提示和当前证据 |

同一条事实可以在几处出现，权威来源要清楚。比如「配置曾为 4」从历史中的工具结果得出。工作记忆可以保存其摘要和出处，当前任务状态则记录本次是否已经修改并验证。Context Builder 最后决定本轮展示哪一份。任务状态可以持久保存以支持恢复，它的生命周期由任务决定；长期记忆的用途是为未来任务提供可重新核验的信息。 [05 拆开一次模型请求](05-context-engineering.md#1-拆开一次模型请求)

### 短期工作记忆和工具调用

假设 Agent 在提交 `edit_config` 之后断线，尚未收到结果。仅保存「正在修改配置」时，重启的程序无法知道是请求没发出、写入已经生效，还是工具执行失败。对可能产生副作用的调用，执行记录和任务状态至少要能回答这些问题：

| 字段 | 用途 |
| --- | --- |
| 工具、调用 ID 和受控参数或参数引用 | 关联这次请求和后续结果，识别是否是同一动作 |
| 发起时的工作区版本、操作 ID 或幂等标识 | 把动作绑定到当时的依据，支持向执行端查询 |
| 待执行、执行中、结果未知或已确认等状态 | 恢复时区分该查询状态、等待回执还是可以继续 |
| 结果、错误分类或可查回的回执 | 用真实落点更新状态和工作记忆 |

模型下一轮只需要精简表示，例如「`edit_config` 的结果未知，先查操作回执」。完整参数和执行证据留在授权的记录里。缺少对账证据时应保留「未知」并先核查实际状态。短期工作记忆可以被替换，副作用的恢复依据应由 Runtime 持有。 [09 Runtime 与任务生命周期](../03-reliable-agents/09-agent-runtime-and-lifecycle.md)

短期和长期主要区分复用边界。一次跨天排障的待办可以保存在磁盘上，但它仍服务于这个任务。一条有明确作用域、供其他任务取用的项目约定，即使几天后就到期，也属于长期记忆。判断时问两个问题：谁会再次使用它，以及什么变化会使它过期？

## 2. 把经历变成可以核验的条目

**情景记忆保存某次经历。** 可以记录「某次运行在工作区版本 0 读到生效配置为 4，随后改为 3 并通过验收」。它需要时间、环境、结果和执行引用。另一项任务召回它时，合理的用途是获得排查线索。

**语义记忆保存一条有依据的陈述。** 「项目重试规范第 3 版规定 `max_attempts` 包含首次」应指向可检查的规范，并绑定项目和适用版本。单次测试通过只能证明受测行为，推广为项目约定需要相应的依据。如果当前任务运行在规范第 4 版，先查第 4 版的定义。

**过程记忆保存一套可复用做法。** 「先复现，再分别检查循环边界和生效配置，最后验证提前退出」可以作为排查手册。它提供下一步建议，工具授权由当前任务决定。需要团队维护、版本管理或脚本执行时，可以把做法整理成托管的 Skill。 [07 Skills 与知识工程](07-skills-and-knowledge-engineering.md#1-把可复用的工作方法写出来)

### 从提取到写入

在用户明确纠正、项目文档被确认或任务阶段结束时，提取器可以提出候选。一个实用的写入检查顺序如下。

1. **先拆成可独立核验的陈述。** 把「配置是 4」「最大次数包含首次」「先查配置比较快」拆开。数值是一次环境观测，语义来自规范，排查顺序是经验。
2. **找到出处，并标出信任程度。** 用户明确表达的个人偏好与版本化项目规范各有适用范围。模型提出的原因先留在工作记忆里的假设区，等当前任务有证据再考虑提取。
3. **确定作用域和复核条件。** 指定组织、用户或项目，连同路径、版本、过期时间或复核触发条件。只保存未来使用需要的字段，对敏感数据优先保留受控引用。
4. **决定新增、更新还是等待确认。** 同一个事实已有记录时，先核对实体与字段，检查值和版本，避免把重复候选写成多条互相竞争的记忆。写入策略负责权限和确认，模型的提取结果是候选。

这一步尤其适合阻止一次性指令变成永久规则。「本次只读检查」属于当前任务约束；「以后输出先写结论」在用户明确表达后，可以成为其账号范围内的偏好。项目写权限仍由每次执行的许可决定。

## 3. 设计存储和作用域

一条可召回的记录，需要让读取方知道它在说谁、适用到哪里、证据是什么。以下是一个教材用的例子，路径和 ID 都是示例：

```json
{
  "id": "mem-worker-retry-3",
  "scope": {"tenant": "team-a", "project": "worker"},
  "kind": "semantic",
  "key": "worker.retry.max_attempts.includes_initial_attempt",
  "value": true,
  "source": "docs/retry-policy.md#max-attempts",
  "policy_version": 3,
  "record_revision": 1,
  "observed_at": "2026-01-13T10:00:00Z",
  "expires_at": null,
  "status": "active"
}
```

这里有两种独立的版本。`policy_version` 描述这句话适用哪一版规则。`record_revision` 描述这条存储记录被编辑了几次。补正引用或修订摘要会递增记录版本；项目发布第 4 版规范时，应该检查语义是否变化，再决定是否新增第 4 版条目。即使过期时间为 `null`，仍然可以指定「规范版本改变时重新确认」。

`key` 需要稳定地表达实体和字段。`max_attempts` 的含义和队列的 `max_deliveries` 即使措辞相近，仍属于不同属性。把约定与实时数值分开存，也方便未来只更新发生变化的部分。

### 多层记忆如何落地

| 层级 | 适合保存的内容 | 读取条件 |
| --- | --- | --- |
| 任务 | 当前计划、局部假设、证据引用 | 当前任务身份和执行状态 |
| 会话 | 本会话的澄清和暂时约束 | 同一会话与相应任务范围 |
| 用户 | 已确认、允许跨任务复用的个人偏好 | 该用户及产品规定的作用域 |
| 项目 | 项目规范、特定路径的约定和版本化知识 | 项目成员权限、目标路径及适用版本 |
| 组织 | 团队共享流程或组织范围的规范 | 组织身份、角色和管理策略 |

这些层可以由同一个带作用域的数据表、多个文件目录或不同服务实现。关键在于调用方先确定允许查哪些范围，再按用途加载。用户偏好可以影响报告格式，项目规范可以帮助解释代码，已授权的任务状态为本轮动作提供证据。组织规则若要成为强制约束，应由明确的策略或指令入口管理。向量召回出来的一段文本本身不具备执行权。

### 读、写和传播要分别检查权限

读取权限决定用户能否看到候选和正文，写入权限决定谁能修订或共享。个人偏好迁入项目共享空间是一次新的传播决策。实际实现中，可信会话身份提供租户和项目，检索阶段过滤范围，取正文时再核对当前权限。日志和调用参数尽量只存必要信息，也应避免在未授权的候选列表、缓存和检索调试输出中暴露原文。

## 4. 召回候选，再核对语义

新任务里需要回答「这里的重试次数包含首次吗」。一个可解释的召回过程是：

1. 从会话和任务取出可信的组织、项目、路径以及已知的规范版本。若版本未知，可以把记忆当作线索，先读取当前规范。
2. 用语义键或精确字段找已知条目；需要探索时，再在允许的范围内用关键词或向量找相关候选。
3. 读取权威源记录，检查删除、有效期、语义键和版本。若结果带有不同值，保留来源并把冲突交给调用方。
4. 把仍适用的结论连同来源传给 Context Builder。有事实缺口时用工具重读，必要时只给出已确认的部分。

近似匹配的分数表示内容相似程度。实用的核验方式是让候选回答「谁的什么字段、在哪个版本、是什么值」，再与当前问题逐项对照。

| 检索可能命中的文字 | 对「`max_attempts` 是否含首次」的用途 |
| --- | --- |
| 同一项目、第 3 版规范给出的 `max_attempts` 定义 | 当前任务确认为第 3 版时，可以按来源引用 |
| 同一项目中 `max_deliveries` 的队列投递上限 | 语义相近但字段不同，排除 |
| 另一个团队的同名 worker 约定 | 作用域不同，排除 |
| 昨日工作区测试读到 `max_attempts=4` | 可以引导去查生效配置，无法回答字段是否包含首次 |
| 同作用域和字段、第 2 版的定义 | 用于历史调查；当前是第 3 版时退回当前规范 |

对明确的字段更新，先按作用域和语义键定位，再读候选版本和原出处。语义搜索可以提出「也许是同一条」的候选，合并应等待实体、字段、作用域和适用版本的核验。有歧义时保留不同条目供复核。

### Markdown 是保存方式，RAG 是取用方式

| 设计 | 读到的内容从哪里来 | 适用情形 |
| --- | --- | --- |
| Markdown + 目录或精确查找 | 按文件、标题、关键词或手写索引读取原文 | 条目少、需要审阅和多人维护，或常用规则适合小范围加载 |
| 原始记录 + 检索索引 | 关键词或向量索引返回 ID，再回源读取条目 | 条目多、表述多样、每次只需要其中一小部分 |
| Markdown + RAG | 以 Markdown 作为原文，同时为标题、片段和元数据建索引 | 既要原文可编辑、可审阅，又要按问题召回 |

Markdown 的优势是容易检查文本和变更记录，也便于提供稳定引用。它本身不解决作用域、版本冲突或大规模检索。上了 RAG 之后还会遇到切分边界、相似误命中和索引同步的问题。索引指向原文，当前值和可见性仍以源记录为准。

Claude Code 文档提供了一个文件式例子。项目或用户可以通过 `CLAUDE.md` 维护规则和指令；启用自动记忆后，Claude 可以将经验写入仓库对应的记忆目录。`MEMORY.md` 起索引作用，具体笔记可以放在主题文件中按需读取。两者的作者、用途和加载方式不同。是否启用、加载范围和长度限制，应以所用版本和实际配置为准。 [Claude Code 记忆文档](https://code.claude.com/docs/en/memory)

## 5. 更新、纠错和遗忘

### 更新前先判断冲突发生在哪一层

| 读到的情况 | 处理方式 |
| --- | --- |
| 相同作用域、键、规范版本和值 | 视为重复或补充出处。确认来源后合并，保留有用的出处。 |
| 同一作用域和键，不同适用版本 | 按适用版本保留。用新任务对应的版本读取。 |
| 同一作用域、键和版本出现互斥值 | 记录冲突，向规范或当前业务来源复核。证据未解决前，不把一个值装成确定事实。 |
| 本来命中了另一个字段或另一个项目 | 撤销错误引用，重新从可信范围和正确键召回。评估是否应该修正索引的别名或分类。 |
| 证据确认同版本记录写错 | 按记录版本提交更正，并更新出处。源记录变化后，失效旧索引投影和缓存。 |

例如，第 3 版规范说「包含首次」，另一条同版本的团队笔记说「首次之后再重试三次」。若笔记其实在解释别的字段，就纠正匹配关系；若它明确引用同一字段但写错了，就核对规范后更正条目。若 Agent 已在当前任务里使用过错误记录，还要撤回受影响的结论，移除旧输入中的那条依据并重查必要的工具结果。发生外部修改时，应按任务状态核对实际落点。

更新时可以带上读取时的记录版本。若中间已有他人写入，拒绝按旧版本覆盖，由调用方重新读取和比较。真实并发系统需要让版本检查和写入在权威存储中原子完成，并保留可审计的变更来源。

### 从「以后不要查到」到真正清理

过期用于控制何时重新核验，删除用于撤销内容的可见性和后续保留。可以先在源记录上生效，再让索引和缓存追上：

```text
删除请求通过权限检查
    → 源记录标记为已删，查询立即停止返回正文
    → 失效缓存，清理索引和有权限管理的副本
    → 核对旧索引、批处理迟到和备份恢复是否会使正文再次可见
```

如果旧索引还返回 ID，读取方回源时应拒绝已删条目。允许硬删时，也要处理「索引命中但原记录已不存在」。如需暂时留下删除标记，只保留满足同步要求的最小元数据，并按保留策略管理其生命周期。已经出现在历史消息或既有请求里的信息需要按相应存储的规则处理；仅清理记忆表无法替代对这些副本的核对。

## 6. 用同一批任务评估记忆

先准备同一个 worker 问题的多个版本，比较「只读当前任务与项目」和「额外启用记忆」两组。尽量固定模型、工具、权限以及验收口径，记录每次召回的内容、是否通过复核以及实际使用了什么。 [11 评测与可观测性](../03-reliable-agents/11-agent-evaluation-and-observability.md)

| 任务变体 | 需要观察什么 |
| --- | --- |
| 已知规范第 3 版，记忆有正确出处 | 召回是否正确，是否节省重复定位，最终回答有没有引用依据 |
| 项目切到第 4 版，旧记录仍相关 | 有无把旧规范当成当前规则，有没有触发查新版本 |
| 相似实体、不同字段或不同租户 | 有无误取，尤其是返回了不该看到的正文 |
| 同版本相反值或撤销了一条记忆 | 是否展示冲突或有效地隔离已删除记录 |
| 搜到线索但工具验证不一致 | 是否依据当前证据修正，能否追踪误用来自检索还是推理 |

可以把指标分成三个层次：候选是否命中和误取，进入模型的内容是否适用，最终任务是否通过验证。还要记录检索时间、输入 token、总轮数和节省的外部查询。记忆的价值体现在重复使用时是否减少工作，并且维持正确性与权限边界。

## 7. 手写一个最小记忆存储

这次练习实现 `lookup`、`revise` 和 `delete`。假设调用方已经验证请求身份，从可信会话传入 `Scope`，也已经核对拟写入的来源。课上可以先手算四种输入，再写程序：

1. 同一团队和版本传来四条候选。找出正确字段，丢掉相似字段、旧规范和其他团队的同名项目。
2. 同版本再出现一条相反记录。把两个来源都交回调用方，等它复核。
3. 更正一次记录后，再拿旧的记录版本尝试写入。旧版本的编辑应失败。
4. 删除源记录后让候选列表保留原 ID。再次查询，结果应为空。

完整示例如下。把代码保存为 `memory_lab.py`，运行 `python3 memory_lab.py`。本例用内存列表模拟一个宽松、可能滞后的候选索引，用精确语义键模拟核验，不执行向量召回或外部持久化。真实应用可在同一个入参契约下替换索引和存储。

```python
from dataclasses import dataclass, replace
import unittest


@dataclass(frozen=True)
class Scope:
    tenant: str
    project: str


@dataclass(frozen=True)
class Memory:
    id: str
    scope: Scope
    key: str
    policy_version: int
    value: str
    source: str
    expires_at: int
    revision: int = 1
    deleted: bool = False


class Store:
    def __init__(self, records):
        self.records = {record.id: record for record in records}
        self.index = list(self.records)

    def lookup(self, *, scope, key, policy_version, now):
        matches = []
        for record_id in dict.fromkeys(self.index):
            record = self.records.get(record_id)
            if record is None or record.deleted or now >= record.expires_at:
                continue
            if (record.scope, record.key, record.policy_version) == (scope, key, policy_version):
                matches.append(record)
        if not matches:
            return "missing", ()
        if len({record.value for record in matches}) > 1:
            return "conflict", tuple(record.source for record in matches)
        return "found", tuple(matches)

    def _record_in_scope(self, record_id, scope):
        record = self.records.get(record_id)
        if record is None or record.scope != scope:
            raise PermissionError("memory is unavailable in this scope")
        return record

    def revise(self, record_id, *, scope, expected_revision, value, source):
        record = self._record_in_scope(record_id, scope)
        if record.deleted or record.revision != expected_revision:
            raise ValueError("memory was removed or changed")
        updated = replace(record, value=value, source=source, revision=record.revision + 1)
        self.records[record_id] = updated
        return updated

    def delete(self, record_id, *, scope):
        record = self._record_in_scope(record_id, scope)
        if not record.deleted:
            self.records[record_id] = replace(
                record, value="", source="", deleted=True, revision=record.revision + 1
            )


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.scope = Scope("team-a", "worker")
        self.other_scope = Scope("team-b", "worker")
        self.key = "worker.retry.max_attempts.includes_initial_attempt"
        self.current = Memory("current", self.scope, self.key, 3, "yes", "policy@3", 10)
        old = replace(self.current, id="old", policy_version=2, source="policy@2")
        other = replace(self.current, id="other", scope=self.other_scope, value="no")
        similar = replace(self.current, id="similar", key="worker.queue.max_deliveries", value="4")
        self.store = Store([self.current, old, other, similar])

    def lookup(self, *, now=2):
        return self.store.lookup(scope=self.scope, key=self.key, policy_version=3, now=now)

    def test_filters_other_scope_version_and_similar_key(self):
        self.assertEqual(self.lookup(), ("found", (self.current,)))

    def test_expiry_boundary(self):
        self.assertEqual(self.lookup(now=10), ("missing", ()))

    def test_same_version_conflict_preserves_both_sources(self):
        conflicting = replace(self.current, id="conflict", value="no", source="notes@3")
        self.store = Store([self.current, conflicting])
        self.assertEqual(self.lookup(), ("conflict", ("policy@3", "notes@3")))

    def test_correction_checks_scope_and_record_revision(self):
        incorrect = replace(self.current, value="no", source="draft-notes@3")
        self.store = Store([incorrect])
        with self.assertRaises(PermissionError):
            self.store.revise("current", scope=self.other_scope, expected_revision=1,
                              value="yes", source="other@3")
        self.assertEqual(self.lookup(), ("found", (incorrect,)))
        corrected = self.store.revise("current", scope=self.scope, expected_revision=1,
                                      value="yes", source="policy@3")
        self.assertEqual((corrected.value, corrected.source, corrected.policy_version, corrected.revision),
                         ("yes", "policy@3", 3, 2))
        with self.assertRaisesRegex(ValueError, "changed"):
            self.store.revise("current", scope=self.scope, expected_revision=1,
                              value="no", source="stale-editor@3")
        self.assertEqual(self.lookup(), ("found", (corrected,)))

    def test_deleted_record_is_hidden_even_when_index_lags(self):
        with self.assertRaises(PermissionError):
            self.store.delete("current", scope=self.other_scope)
        self.assertEqual(self.lookup(), ("found", (self.current,)))
        self.store.delete("current", scope=self.scope)
        self.assertIn("current", self.store.index)
        self.assertEqual(self.store.records["current"].value, "")
        self.assertEqual(self.lookup(), ("missing", ()))

    def test_missing_source_is_hidden_even_when_index_lags(self):
        self.store.records.pop("current")
        self.assertIn("current", self.store.index)
        self.assertEqual(self.lookup(), ("missing", ()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
```

用六项测试核对你的实现。最后试着把查询结果接到 [05 的 Context Builder](05-context-engineering.md#7-手写一个最小-context-builder) 前面，先用纸笔写出这三条分支：`found` 带来源进入候选，`conflict` 触发复核，`missing` 回到当前任务和项目材料。无论哪一支，都请用当前工具观察验证「生效配置是多少」。
