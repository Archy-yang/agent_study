# 07 Skills 与知识工程

[知识体系总纲](../agent-engineering-knowledge-system.md#07-skills-与知识工程) · [03 Tool Engineering 与 MCP](../01-first-agent/03-tool-engineering-and-mcp.md) · [05 Context Engineering](05-context-engineering.md) · [06 Memory Engineering](06-memory-engineering.md)

队列 worker 持续失败时执行了 4 次。用户要知道原因，本次只允许诊断。上一次排查留下了一套流程，但今天使用的是第 3 版运行规范，旧笔记里的配置值也可能已经变化。

本章用这次排障区分三件事：

| 来源 | 要回答的问题 | 本案中的材料 |
| --- | --- | --- |
| Skill | 这类诊断按什么步骤做？ | 复现症状，确认规范版本，读生效配置，再给带证据的结论 |
| RAG | 当前任务适用的资料怎么说？ | 第 3 版规范规定，`max_attempts` 包含首次执行 |
| 工具观测 | 这个工作区现在是什么状态？ | 工作区版本 0 的生效配置为 4 |

先学习怎样把排查流程写成 Skill，再学习怎样从知识库找回适用的证据。最后把三者接到一个本地练习中。读者应该能解释每条结论从哪里来，以及缺少某类证据时还能回答到哪一步。

## 第一部分 · Skills

### 1. 把可复用的工作方法写出来

Skill 是宿主可以发现并按需加载的任务指导包。它适合保存跨任务复用的流程、前置条件和验收方式。把「先确认重试参数的语义」写进 Skill，把「第 3 版如何定义这个参数」放在有版本的规范里，把「今天生效的是 4」交给工具读。三者可以按各自的变化节奏维护。

这个例子的核心流程可以写得很短。读取用户给出的复现证据；找适用版本的配置规范；读取当前配置并记录工作区版本；区分已确认的观测和待核实的原因。如果用户只问原因，流程在诊断报告处结束。可复用步骤来自 Skill，实际读写的范围来自当前任务授权。

#### 一个最小 `SKILL.md`

Agent Skills 规范使用含 YAML frontmatter 的 `SKILL.md`。`name` 和 `description` 是必要字段，描述应告诉宿主这个包能做什么、何时考虑加载。示例的目录名为 `worker-retry`，与 `name` 一致。 [Agent Skills 规范](https://agentskills.io/specification)

```text
worker-retry/
├── SKILL.md
├── references/
│   └── evidence-checklist.md
└── assets/
    └── diagnostic-report.md
```

```markdown
---
name: worker-retry
description: Diagnose unexpected retry counts in a queue worker using current policy and effective configuration.
---
# Diagnose worker retries

1. Record the observed attempts and the expected behavior.
2. Find the retry policy for the current project and version.
3. Read the current effective configuration and record its revision.
4. Report observations with sources. Ask for authorization before any write.
```

`references/` 可以存诊断证据清单或详细流程，`assets/` 可以存报告模板。有重复而稳定的操作时，再将处理步骤放入 `scripts/`，例如把测试报告转换成固定字段。脚本应声明输入、输出、依赖和副作用。这个排查流程直接复用现有查询工具，已经足够支撑只读诊断。

### 2. 发现、触发和加载是三个步骤

| 阶段 | 宿主做什么 | worker 案例 |
| --- | --- | --- |
| 发现 | 从已启用且可见的包中读取名称、描述、来源和适用范围 | 候选目录包含 `worker-retry`，主体尚未进入模型上下文 |
| 触发 | 根据任务意图、项目和启用规则选出可能适用的包 | 「worker 一直失败，为什么跑了四次」可匹配；「Web 客户端重试太多」需要另找流程 |
| 加载 | 读取选定版本的正文，按需读取它引用的文件 | 加载排障步骤，只有需要交付报告时才读取报告模板 |
| 执行 | 把实际动作交给 Harness 及工具权限检查 | 有权读配置时调用检查工具，有写入请求时再按当前授权判断 |

触发可由用户显式选择，也可由程序按任务类别路由，或让模型从可见描述中建议。实际项目可以组合三者。描述与用户文字相似只能形成候选，项目作用域和启用状态仍要独立检查。

**渐进式披露**让宿主先看简短元数据，命中后再加载正文，只在需要时打开引用、脚本或模板。切换任务时可以停止把旧 Skill 的正文放入后续请求；已经进入历史的内容仍要由 Context Builder 按任务裁剪。加载包后，脚本、文件和工具动作继续由宿主检查实际权限。 [Agent Skills 规范](https://agentskills.io/specification#progressive-disclosure) · [05 Context Engineering](05-context-engineering.md#按任务范围加载规则和-skill)

### 3. 一套流程可以调用多个工具

| 概念 | 在这次排障里负责什么 |
| --- | --- |
| Skill | 指导先查规范、再读配置、最后给证据 |
| Tool | 完成一次限定动作，例如读取配置或运行一项验证 |
| MCP | 让宿主以统一的协议发现和调用外部工具或读取资源 |
| Hook | 在特定生命周期事件触发检查，例如写入前执行宿主规定的步骤 |

一个 Skill 可以只提供解释模板，也可以组织多个已有工具。若 `read_effective_config` 已在宿主注册，Skill 描述使用条件即可。必须执行的许可检查、版本检查和验收门槛应由程序保证。 [03 Tool Engineering 与 MCP](../01-first-agent/03-tool-engineering-and-mcp.md)

### 4. 组合、分发和评测

如果「worker 重试诊断」还需要「报告格式」，让前者负责诊断流程，后者只负责组织输出。宿主可以将第一个包设为主流程，声明第二个包是可选辅助。遇到两个包都想改变步骤、重复调用工具或指定不同验收标准时，先核对职责和版本；确有冲突的流程应暂停加载到同一个执行链。

给团队分发时，宿主自己的 Registry 可以记录包名、来源、版本、适用项目、依赖和启用状态。同名包来自不同来源时，用宿主配置区分并选择已审核版本。升级时可先在固定样例上对照新旧版本，再启用新版本，保留回到上一版本的配置路径。包清单记录的兼容性和依赖也应在实际宿主中验证。

评测 Skill 要覆盖两个方向：该触发的任务有无加载，类似但无关的任务是否被拦住。加载以后再检查流程质量，例如有没有引用适用规范、是否先读取当前配置、只读任务有无提出写操作。只看触发率，无法知道 Skill 是否改善诊断。

## 第二部分 · RAG 与知识工程

### 5. 从原始资料到可核对的回答

RAG 将外部检索到的材料作为生成输入。本例中，Agent 从文档读到字段定义，再用工具取得生效值。它可以引用规范来解释为什么 4 表示总共 4 次，但是否由该配置导致当前症状，还要结合运行轨迹，例如是否存在额外重投。 [RAG 原始论文](https://arxiv.org/abs/2005.11401)

| 链路 | 主要工作 | 本例产物 |
| --- | --- | --- |
| 离线入库 | 采集、解析、切片、保留元数据，建立词项或向量索引 | 项目和规范版本、文档 ID、标题、行范围和索引版本 |
| 在线检索 | 根据用户问题与可信任务范围构建查询，过滤后召回和排序 | 当前项目第 3 版中关于 `max_attempts` 的片段 |
| 取证与生成 | 回读必要上下文，核对权限和版本，把证据编入请求并生成答案 | 对「参数含义」引用规范，对「当前值」引用工具观测 |

文档入库需要更新和删除流程。在线侧还要处理找不到相应版本、缺少访问权限或找到互相冲突的材料。纯检索结果可直接作为证据列表供人核对；只有在结合检索结果生成回答时，才完整走到了 RAG 的生成阶段。

#### 切片要保住适用条件

假设文档第 2 行定义 `max_attempts` 包含首次，第 3 行说明这个参数仅约束 worker 内部尝试，队列投递次数另算。若索引只返回第 2 行，读者可能把定义误用到队列重投。按标题、段落、列表或表格结构切片，并保留父章节和原文位置，可以把相邻的限制带回来。

小片段容易精确命中配置键，可能缺少适用条件；大片段保有较多上下文，却占用更多窗口，也可能把不相关材料一同送入模型。可以用**子片段召回、父章节取证**：索引窄的子片段，命中后读取父章节的相关段落或相邻片段。跨文档引用则按文档 ID 与版本跟进，逐跳重新检查权限和适用范围，再把必要证据装进请求。父章节也可能很长，取回时仍要应用第 05 章的上下文预算。 [05 的预算与按需读取](05-context-engineering.md#3-预算保留和按需读取)

### 6. 让来源、适用版本和运行状态各自可见

用一个可回查的证据结构记录文档 ID、版本、标题、原文位置、项目、可见范围和抓取时间。文档「刚被索引」只能说明索引时间新；是否适用，仍要看目标项目、部署所对应的规范版本及证据来源。若检索索引指向的原文已经删除、下架或改版，回源校验应使旧投影失效。需要历史调查时，可显式指定历史版本并标明用途。

对本案分别引用两种来源：

- **规范说明**可以引用 `retry-policy.md@v3#L2-L3`，用于支持「首次执行计入总次数，队列重投另算」。
- **生效值**可以引用 `inspect_config` 的结果及工作区版本 0，用于支持「当前观测到值为 4」。

两条证据的适用条件不同。最近一次工具观测可以随环境变化而过期；长期记忆里保存的规范摘要，也应在规范版本变化后重新确认。 [06 Memory Engineering](06-memory-engineering.md#4-召回候选再核对语义)

### 7. 关键词、向量、融合与重排

| 方法 | 在哪里有优势 | 本例里怎么用 |
| --- | --- | --- |
| BM25 等词项检索 | 根据词匹配与文档统计建立排名，适合配置键、错误码和符号 | 搜 `max_attempts`；配置键的分词策略要能保留原始标识 |
| Embedding 向量检索 | 用向量近邻找语义相关的文字，适合问题与文档表述不同 | 用户说「首次算不算」，文档写「总尝试次数包含初次执行」 |
| 混合检索 | 把两路候选合并，提高得到正确证据的机会 | 合并精确键命中与语义解释结果，从通过授权和版本检查的候选中选取 |
| Rerank | 对已召回的小集合做更细的相关性判断 | 给同时解释字段、首次执行和适用范围的片段更高权重 |

不同来源的原始分数通常有不同量纲。一个做法是先将分数归一到可比较的范围，再按任务类型加权。另一种做法是按名次融合，例如 RRF，让两路排在更前的结果贡献更高，避免直接相加原始分数。调权重时固定同一批查询和候选范围，在精确键与自然语言两类问题上分别比较召回与排序。Rerank 发生在召回之后，漏进不了候选集的文档要回到召回步骤解决。 [Elastic 混合检索文档](https://www.elastic.co/docs/solutions/search/hybrid-search)

例如，两条文档都已通过权限和版本过滤，下表用假设的归一化分数展示加权效果。

| 候选 | 词项分 | 向量分 | 词项权重 0.7、向量 0.3 | 词项权重 0.3、向量 0.7 |
| --- | ---: | ---: | ---: | ---: |
| A · 配置字段定义 | 0.90 | 0.40 | 0.75 | 0.55 |
| B · 首次执行的运维说明 | 0.55 | 0.95 | 0.67 | 0.83 |

配置键查询可以以 A 定位定义，语义问题可以先读 B，再查 A 确认它指的是同一个字段。分数举例用于手算，生产权重应由评测得到。向量索引还需要记录 embedding 模型及其版本，迁移时重新建立兼容的索引或切换到新的投影。

### 8. 查询改写、按需检索和多跳证据

- **Rewrite**把依赖会话的「这四次是怎么数的」改写为「worker 第 3 版 `max_attempts` 是否计入首次，队列重投如何计数」。准确的项目和版本来自可信任务状态，用户原问题要保留，避免改写把猜测变成前提。
- **Expansion**保留原关键词，加上「总尝试次数」「首次计算」「队列重投」等补充查询。若扩展进了相似但不同的字段，需要在后续按字段与适用条件筛回去。
- **按需检索**先选资料来源，再查必要范围。命中配置定义后，如果原文引用另一个章节解释重投规则，就打开该版本的指定章节。沿链接追溯仍应用授权和版本检查。

固定 RAG 工作流可以预设「召回一次 → 重排 → 生成」。需要第二份证据时，Agentic Search 允许 Agent 根据缺口改写问题、切换来源或沿引用继续读取。放进 RAG 后，Agent 可以为生成回答安排多轮查找，也可在证据已经足够时提前结束。这个例子可以把停止条件定为：已取得适用字段定义与计数边界，或者达到查询预算并明确报告缺失材料。生效配置走工具查询，不能靠继续搜索文档来猜。

#### 什么时候用图辅助

字段定义有明确标题时，普通检索已能定位。若问题变成「某个部署到底从哪份覆盖配置读取重试参数」，关系查询可以沿 `部署 → worker → 配置入口 → 覆盖来源 → 参数定义` 查找，返回路径与每条边的原文证据。

构图可以让模型从有权限的文段中提议实体和关系，输出受约束的字段，例如主体、关系、客体、项目、版本和引用。再以符号全名、项目命名空间、实体类型和版本识别实体。两个都叫 `retry` 的节点，可能一个是 worker 的配置项，一个是队列投递策略。没有足够证据时保留为不同节点，或者标记待消歧。关系也要核查方向和出处，再进入图索引。对跨多份文档的全局问题，可以在实体图之上构造社区摘要；本地小型诊断通常只需找相关边并回读原文。 [Microsoft Research GraphRAG 论文](https://www.microsoft.com/en-us/research/publication/from-local-to-global-a-graph-rag-approach-to-query-focused-summarization/)

## 串联练习 · 用同一次排障交付证据

先在纸上做三次判断。查询「worker 为什么持续失败后跑了四次」应触发排障 Skill；查询「网页客户端为什么重复请求」应走别的流程。当前任务已确定规范第 3 版，就算第 2 版文档用了更相似的措辞，也只能用于历史分析。最后，即使知道 `max_attempts` 包含首次，仍须查当前配置才能写出「本次观测为 4」。

### 9. 手写一条最小链路

1. 发现阶段只读样例 `SKILL.md` 的元数据。用固定意图、安装范围和授权决定是否读取正文。
2. 按可信的租户、项目、版本和文档权限筛来源，再匹配配置键。返回文件、行号、版本及原文。
3. 证据充足且有工具许可时，调用模拟的生效配置读取。将规范引用和现场观测分别输出。缺证、出现多条待核材料或权限不足时，明确返回原因。

把下面的代码保存成 `skill_rag_lab.py`。运行 `python3 skill_rag_lab.py --demo` 看一条完整轨迹，运行 `python3 skill_rag_lab.py` 检查验收用例。它用固定意图、固定步骤与单行词项查找模拟宿主和检索，输出可核对的证据报告。完整 YAML 解析、向量召回、模型生成与真实配置服务分别是可替换的后续实现。

```python
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import sys
import unittest


SKILL = """---
name: worker-retry
description: Diagnose unexpected retry counts in a queue worker.
---
# Worker retry diagnosis
Use the reported reproduction, find the current policy, read the effective configuration,
and report the evidence without editing.
"""

INTENT = "worker retry diagnosis"


@dataclass(frozen=True)
class Task:
    tenant: str
    project: str
    policy_version: int
    permissions: frozenset[str]


@dataclass(frozen=True)
class Source:
    path: Path
    tenant: str
    project: str
    version: int
    permission: str = "read_policy"


@dataclass(frozen=True)
class Evidence:
    file: str
    line: int
    version: int
    text: str


class SkillCatalog:
    def __init__(self, entry, *, tenant, project):
        self.entry = entry
        self.scope = (tenant, project)
        self.body_reads = 0
        # Parse only the two scalar fields in this teaching fixture.
        with entry.open(encoding="utf-8") as stream:
            opening = stream.readline().strip()
            name = stream.readline().strip()
            description = stream.readline().strip()
            closing = stream.readline().strip()
        if opening != "---" or closing != "---":
            raise ValueError("invalid fixture frontmatter")
        if name != f"name: {entry.parent.name}" or not description.startswith("description: "):
            raise ValueError("invalid fixture metadata")
        self.name = entry.parent.name
        self.description = description.removeprefix("description: ")

    def activate(self, intent, task):
        if (
            intent != INTENT
            or (task.tenant, task.project) != self.scope
            or "use_worker_skill" not in task.permissions
        ):
            return None
        self.body_reads += 1
        return self.entry.read_text(encoding="utf-8").split("---", 2)[2].strip()


def retrieve(sources, task, term):
    if not term:
        raise ValueError("empty search term")
    pattern = re.compile(rf"\b{re.escape(term)}\b")
    evidence = []
    for source in sources:
        if (source.tenant, source.project, source.version) != (
            task.tenant, task.project, task.policy_version
        ) or source.permission not in task.permissions:
            continue
        for line_no, line in enumerate(source.path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                evidence.append(Evidence(source.path.name, line_no, source.version, line))
    return evidence


def diagnose(intent, task, catalog, sources, inspect_config):
    if catalog.activate(intent, task) is None:
        return {"status": "skill_unavailable"}

    matches = retrieve(sources, task, "max_attempts")
    if not matches:
        return {"status": "policy_missing"}
    if len(matches) > 1:
        return {"status": "policy_needs_review", "candidates": matches}
    if "read_config" not in task.permissions:
        return {"status": "config_not_authorized", "policy": matches[0]}

    return {
        "status": "evidence_ready",
        "skill": catalog.name,
        "policy": matches[0],
        "observation": inspect_config(),
    }


def prepare_fixture(root):
    directory = root / "worker-retry"
    directory.mkdir()
    entry = directory / "SKILL.md"
    entry.write_text(SKILL, encoding="utf-8")
    policy = root / "retry-policy-v3.md"
    policy.write_text(
        "# Queue worker retry\n"
        "max_attempts counts total attempts, including the first execution.\n"
        "Queue deliveries are counted separately.\n",
        encoding="utf-8",
    )
    task = Task("team-a", "worker", 3, frozenset({"use_worker_skill", "read_policy", "read_config"}))
    catalog = SkillCatalog(entry, tenant=task.tenant, project=task.project)
    return task, catalog, Source(policy, task.tenant, task.project, task.policy_version)


def demo():
    with TemporaryDirectory() as tmp:
        task, catalog, source = prepare_fixture(Path(tmp))
        report = diagnose(
            INTENT, task, catalog, [source],
            lambda: {"workspace_revision": 0, "max_attempts": 4},
        )
        quote = report["policy"]
        print(f"Skill: {report['skill']}")
        print(f"Policy: {quote.file}:{quote.line} (v{quote.version}) — {quote.text}")
        print(f"Current observation: {report['observation']}")


class SkillRagTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.task, self.catalog, self.source = prepare_fixture(self.root)
        self.config_reads = 0

    def inspect_config(self):
        self.config_reads += 1
        return {"workspace_revision": 0, "max_attempts": 4}

    def test_discovery_reads_metadata_and_activation_loads_body(self):
        self.assertEqual(self.catalog.name, "worker-retry")
        self.assertEqual(self.catalog.body_reads, 0)
        denied = replace(self.task, permissions=frozenset())
        self.assertIsNone(self.catalog.activate("api retry diagnosis", self.task))
        self.assertIsNone(self.catalog.activate(INTENT, denied))
        self.assertIsNone(self.catalog.activate(INTENT, replace(self.task, project="api")))
        self.assertEqual(self.catalog.body_reads, 0)
        self.assertIn("effective configuration", self.catalog.activate(INTENT, self.task))
        self.assertEqual(self.catalog.body_reads, 1)

    def test_diagnosis_preserves_policy_citation_and_live_observation(self):
        report = diagnose(INTENT, self.task, self.catalog, [self.source], self.inspect_config)
        self.assertEqual(report["status"], "evidence_ready")
        self.assertEqual(report["skill"], "worker-retry")
        evidence = report["policy"]
        self.assertEqual((evidence.file, evidence.line, evidence.version),
                         ("retry-policy-v3.md", 2, 3))
        self.assertEqual(evidence.text, self.source.path.read_text(encoding="utf-8").splitlines()[1])
        self.assertEqual(report["observation"], {"workspace_revision": 0, "max_attempts": 4})
        self.assertEqual(self.config_reads, 1)

    def test_filters_scope_version_and_permission_before_reading(self):
        unavailable = self.root / "must-not-be-opened.md"
        sources = [
            replace(self.source, path=unavailable, version=2),
            replace(self.source, path=unavailable, tenant="team-b"),
            replace(self.source, path=unavailable, project="api"),
            replace(self.source, path=unavailable, permission="read_private_policy"),
            self.source,
        ]
        matches = retrieve(sources, self.task, "max_attempts")
        self.assertEqual([item.file for item in matches], ["retry-policy-v3.md"])

    def test_does_not_treat_similar_config_key_as_evidence(self):
        nearby = self.root / "nearby.md"
        nearby.write_text("max_attempts_override is optional.\n", encoding="utf-8")
        self.assertEqual(retrieve([replace(self.source, path=nearby)], self.task, "max_attempts"), [])

    def test_missing_policy_preserves_factual_gap(self):
        report = diagnose(INTENT, self.task, self.catalog, [], self.inspect_config)
        self.assertEqual(report, {"status": "policy_missing"})
        self.assertEqual(self.config_reads, 0)

    def test_multiple_sources_are_reported_for_review(self):
        conflicting = self.root / "notes-v3.md"
        conflicting.write_text("max_attempts excludes the first execution.\n", encoding="utf-8")
        sources = [self.source, replace(self.source, path=conflicting)]
        report = diagnose(INTENT, self.task, self.catalog, sources, self.inspect_config)
        self.assertEqual(report["status"], "policy_needs_review")
        self.assertEqual([item.file for item in report["candidates"]],
                         ["retry-policy-v3.md", "notes-v3.md"])
        self.assertEqual(self.config_reads, 0)

    def test_skill_activation_and_policy_access_do_not_grant_config_read(self):
        restricted = replace(self.task, permissions=self.task.permissions - {"read_config"})
        report = diagnose(INTENT, restricted, self.catalog, [self.source], self.inspect_config)
        self.assertEqual(report["status"], "config_not_authorized")
        self.assertEqual(report["policy"].version, 3)
        self.assertNotIn("observation", report)
        self.assertEqual(self.catalog.body_reads, 1)
        self.assertEqual(self.config_reads, 0)


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
```

示例输出分三行。第一行说明选择了哪个流程，第二行给出规范文件、行号、版本与原文，第三行单独报告工具观测。用它组织一条诊断结论，可以写成「第 3 版规范将首次执行计入总次数，版本 0 的生效值为 4。该配置可以解释 worker 内部持续失败时尝试 4 次，是否还发生队列重投需要另查。」这份证据足够解释参数语义与观测值，当前任务的动作范围仍是只读诊断。

### 10. 评测分开看流程、召回和答案

| 评测层 | 怎么测 | 看到失败时查哪里 |
| --- | --- | --- |
| Skill | 用同一组正反任务比较触发、误触发、加载顺序、授权和诊断步骤 | 描述是否能区分任务，版本或作用域有没有漂移 |
| RAG 召回 | 给每道题标注适用的原文片段。对比不同切片、词项、向量、融合和重排的 Recall@k，以及相关结果的排序和延迟 | 原文是否入库，片段有没有切断限制，查询是否丢了术语或检索范围 |
| 证据与生成 | 检查每个关键陈述能否回到正确行号与版本，测试无证据、冲突证据以及过期和未授权的查询 | 正确片段是否已经检索到，Context Builder 有没有保住它，最终结论是否超出证据 |
| 任务结果 | 比较能否正确解释当前值、提出符合权限的下一步，并减少无效查找 | 区分流程选错、引用错资料和实时工具没查到三种失败 |

课堂上的七项测试验证固定案例的触发、引用、范围过滤、冲突及权限分支。可扩展的评测是加入一份合法的新版本规范和一种表述不同的用户问法，记录哪些变化需要更新索引或描述，哪些需要让工具重读现场。继续学习 [08 Harness Engineering](08-harness-engineering.md)，看宿主如何装配和约束这些能力。
