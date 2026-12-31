# 14 Coding Agent Engineering

[知识体系总纲](../agent-engineering-knowledge-system.md#14-coding-agent-engineering) · [04 Planning 与决策系统](../02-core-mechanisms/04-planning-and-decision-systems.md) · [12 Multi-Agent Engineering](../03-reliable-agents/12-multi-agent-engineering.md) · [11 Agent Evaluation 与 Observability](../03-reliable-agents/11-agent-evaluation-and-observability.md)

Go worker 在持续失败时执行了 4 次，而任务要求总共最多 3 次，包含首次。第 02 和 04 章分别用内存样例解释了执行循环和重规划。本章把同一需求放进真实的 Git 仓库里，请你沿着 Coding Agent 的工作过程做四件事：

1. 识别任务所在的仓库、工作区、规则和构建入口。
2. 用一个能重跑的失败用例区分「循环上界多了一位」与「配置加载了 4」。
3. 在独立 worktree 内做最小改动，记录补丁和候选版本。
4. 在**真正要验收的集成版本**上重跑测试，观察为何分支通过仍可能集成失败。

## 毕业实验

在练习目录中，把 [实践任务](#6-手写毕业实验的验收器) 的代码保存为 `coding_worktree_lab.py`。使用 Python 3.10 或更新版本、Git 和 Go 1.18 或更新版本运行：

```bash
python3 coding_worktree_lab.py --require-go
```

程序只在临时 Git 仓库中写文件、创建 worktree 和集成候选。先看到 Go 用例报告 `got 4 attempts`，再看到修复分支和正常集成候选各自的通过结果。另一个候选故意引入来自目标分支的配置变化：补丁没有文本冲突，分支测试通过，最终包测试仍会失败。那次失败是实验预期的结果，最后的 Python 验收应全部通过。

## 1. 先读仓库，再决定怎么下手

Coding Agent 把自然语言目标变成可验证的仓库变更。模型和 Planner 提出假设及动作；Harness 给出受限的查找、读取、编辑和终端入口；Runtime 记录候选版本和执行证据；验收器根据真实文件、diff 和测试判断是否完成。循环的关键输入是**当前仓库事实**，包括用户还没有提交的工作。 [08 Harness Engineering](../02-core-mechanisms/08-harness-engineering.md)

### 仓库发现的最小清单

进入仓库后，先看项目和当前目录的操作规则，再确认根目录与工作树状态。以下是定位时常用的只读命令，命令要在目标 worktree 内运行。

```bash
git rev-parse --show-toplevel
git status --short
git rev-parse HEAD
git worktree list
rg --files -g 'go.mod' -g 'go.work' -g '*_test.go'
```

| 要确认的事实 | worker 样例里如何使用 |
| --- | --- |
| 根目录、当前分支、`HEAD` 和已有变更 | 确认后续读写发生在哪个 worktree；记录用户自己的 `user-note.txt` |
| Go 模块和适用的目录规则 | 从 `go.mod` 定位模块；实际多模块仓库还要核对 `go.work` 和本目录的测试说明 |
| 构建与验证入口 | 从项目规则、文档或 CI 配置确认命令；这个独立练习用标准 `go test` |
| 任务允许的范围 | 可修复 worker 的循环上界。配置仍要保持正确语义，已有用户改动受保护 |

`HEAD` 能标识提交，不能说明工作树没有额外改动。仓库可同时存在已暂存、未暂存和未跟踪文件。定位和测试前要记录这些信息，后续审查才能把 Agent 的补丁与原有工作区内容分开。

### 找到符号后，要沿调用路径核对

对小仓库，先用符号和错误原文建立锚点：

```bash
rg -n --glob '*.go' 'func attempts|configuredLimit|TestAttempts|got.*attempts'
```

在练习仓库里，这条搜索把线索分成三个文件。`worker.go` 实现循环，`retry_policy.go` 提供实际采用的限制，`worker_test.go` 在调用时把这个限制传给 `attempts`。顺着「测试调用 → 实际传入的配置 → 循环上界」读，就能判断是输入为 4，还是输入为 3 却执行了 4 次。

在大型仓库中，文本搜索可能遇到同名函数、注释和生成代码。AST 可以按语法结构定位循环条件和调用表达式；语言服务结合类型与包信息提供定义、调用引用和诊断；依赖图或代码索引帮助缩小需要读的文件。索引提供候选位置，实际源码与可复现的测试提供结论。索引应记录仓库、worktree、基线 commit 与索引时间；未提交变更出现时，还需要重新读取源码或更新索引。实验把索引清单放在两个工作区之外，模拟多个 Agent 不覆盖彼此的索引产物。

给 Planner 的仓库上下文可以很短：任务、适用规则、基线与已有改动、相关符号和三段源码引用，以及当前失败输出。对大仓库按需取回证据和限制项，使用 [05 的上下文组装方式](../02-core-mechanisms/05-context-engineering.md)。

## 2. 用失败证据定位，再决定修改哪里

先固定成功条件：「持续失败时尝试 3 次；第二次成功就停；第三次成功仍然有效」。只检查前半句，可能会漏掉一个把上限误改成 2 的补丁；只看成功率，也可能看不见持续失败时多执行一次。

在已查明的 Go 模块里，用定向命令复现：

```bash
go test ./... -run '^TestAttempts$/^persistent_failure$' -count=1 -v
```

预期命中 `TestAttempts/persistent_failure` 并报告 `got 4 attempts, success=false; want 3, success=false`。编译失败、测试启动超时、命中 0 个用例，都不足以证明这个业务错误发生了。记录执行目录、退出码、实际命中的用例和错误原文，再比较假设：

| 假设 | 应查什么 | 样例中的结果 |
| --- | --- | --- |
| 配置把总尝试设成 4 | 实际传给 `attempts` 的限制 | `retry_policy.go` 的限制为 3，测试实际使用该值 |
| 循环上界多执行一次 | 初始下标、循环条件、单次计数和返回路径 | `i` 从 0 开始，`i <= limit` 会覆盖 0、1、2、3 |
| 成功后没有提前退出 | 成功分支和第二次成功用例 | 命中成功时已有立即返回，修复后要保住这个行为 |

修改证据落在循环上界时，只把 `i <= limit` 改成 `i < limit`。如果检查显示边界已经正确、实际配置才是 4，就按 [04 的重规划路线](../02-core-mechanisms/04-planning-and-decision-systems.md#410-replanning) 调整定位步骤。写入依据或工作区变化后，重新核对受影响的观察。

## 3. 在 worktree 内改动，并把结果绑定到候选版本

### worktree 隔离什么

一个仓库可以有多个关联 worktree，各有自己的检出目录、`HEAD` 和暂存区。Git 对象和多数引用等仍由仓库共享。给修复单开 worktree，可以把当前用户的工作目录与 Agent 的补丁分开。多个 worktree 中的工具进程依然可能共享网络、凭据和构建缓存，实际访问需要执行环境约束。 [Git worktree 官方文档](https://git-scm.com/docs/git-worktree) · [10 Agent 安全、权限与可靠性](../03-reliable-agents/10-agent-safety-permissions-and-reliability.md#4-沙箱限制工具进程实际能做什么)

本章的临时仓库用三个位置：

| 位置 | 放什么 | 版本约定 |
| --- | --- | --- |
| 主工作区 `worker/` | 基线和已有的 `user-note.txt` | 在实验初始化后作为保留现场 |
| 修复 worktree `worker-retry-fix/` | 修复分支和最小补丁 | 从已记录的基线 `B` 开始，修复提交为 `F` |
| 集成 worktree `worker-integration/` | 目标侧变化与待验收的集成候选 | 提交目标侧变化 `T`，再与 `F` 形成候选 `I`，在 `I` 上回归 |

如果目标分支仍指向修复分支的祖先，集成可能只是快进。在真实协作中，目标分支经常已经向前推进。实验分别构造 `T` 和 `F`，再合成一个有两个父提交的 `I`，让读者看见修复与集成各自绑定的事实。集成发生在临时仓库的 detached worktree 中。 [Git merge 官方文档](https://git-scm.com/docs/git-merge)

### 编辑前把前置条件落到文件与版本

给执行器的工单要包含仓库、worktree、预期 `HEAD`、允许的文件和测试入口。真正写之前，再看当前版本、未提交变更和预期旧内容。代码里会要求修复工作树仍干净、基线未变且旧条件恰好出现一次，再做一处替换。真实团队若允许修复叠在已有本地改动上，要先建立可以区分这部分改动的基线，并遵守操作范围。

修改后看 `git diff -- worker.go` 和 `git status --short`，同时核对实际修改范围、用户原有文件、暂存内容和生成产物。提交后的 `F` 是能独立审查的候选。若测试是在提交前的脏树上执行，光记录当时的 `HEAD` 会把工作树额外内容漏掉；可以重新在已提交且干净的候选上运行，或明确记录可重现的快照。

### 执行命令也要附带上下文

用已知工作目录和结构化参数执行预置检查，记录命令、工具链、退出码和足够的输出。终端断线或工具超时后先判断进程状态与是否有实际副作用，再决定重试。测试可能写临时文件、占用端口或触发依赖下载，执行环境应与任务授权一致。这里的 fixture 只有 Go 标准库依赖，实验用本地工具链、关闭代理下载，并锁定工作目录。

## 4. 分支通过以后，在集成候选上重跑

| 验证动作 | 能给什么证据 | worker 样例 |
| --- | --- | --- |
| Build | 当前入口与依赖能否编译、链接 | 构建失败时先解决环境或编译问题，不能当成重试逻辑的失败复现 |
| Lint / 静态检查 | 当前代码是否满足项目约定，或者含静态可发现的问题 | 对补丁跑项目要求的静态检查。行为仍由测试覆盖 |
| 定向测试 | 某个症状能否复现，修复是否改变它 | 持续失败用例先见到 4 次，修后为 3 次 |
| 包级回归 | 修复是否维持同包的必要行为 | 持续失败、第二次成功、第三次成功全部执行并通过 |
| 集成测试 | 最终组合版本是否正确 | 在 `I` 上复测，按影响范围决定是否增加跨包或部署前验证 |

用 `go test ./... -count=1 -v` 执行本练习的包级回归。`-count=1` 避免复用缓存测试结果，`-v` 让读者能核对用例确实运行。通过记录至少应含受检 commit、工作区状态、命令、退出码和必要用例证据。如果运行的是单一子用例，即使退出码是 0，也不能用来声称其它用例已经通过。 [Go 测试命令文档](https://pkg.go.dev/cmd/go#hdr-Test_packages)

### 代码没有合并冲突，行为仍可能冲突

负例在 `F` 上先完成修复并跑绿三个用例。同时，模拟目标分支推进后的 `T` 把另一个文件 `retry_policy.go` 中的限制改成 2。`F` 改的是 `worker.go`，Git 可以把两份改动组合出 `I`。但在 `I` 上，持续失败只会跑 2 次，第三次成功也无法到达。对照 `F` 与 `I` 的测试报告，能定位节省的是文件合并成本，跨改动的行为验证仍然需要真实执行。

多 Agent 时，可以把只读定位、修复和只读审查分别委派，但协调者必须把审查绑定到明确的候选。合并前读 diff 对照需求、授权范围、现有接口和失败用例；合并后对最终候选重跑。若实际目标比被测候选又前进了一次，就重新构造候选和验收。测试通过是技术证据，项目的审查和合入权限仍由其流程控制。 [12 的独立验收](../03-reliable-agents/12-multi-agent-engineering.md#5-汇总产物并让独立验收发生在正确版本)

## 5. 把工程交付做成可以接续的工作

对于一个循环边界修复，一页记录就足够：需求定义、失败例、变更范围、修复提交和最终回归。长周期开发可以按接口、迁移或里程碑拆开，并为每一步留下分支和基线、未完成事项、可重跑命令、证据引用与影响范围。恢复任务时先检查真实的 `HEAD`、当前 diff 和在途操作，再从记录接上。

AI 可以负责授权范围内的查找、构造复现、拟补丁、运行检查和解释证据。接口语义不明时，向需求方确认「重试次数」含不含首次；无法复现时，交付已排除的路径与缺失的观测；需要放宽架构约束、引入新依赖或变更发布策略时，交由负责人判断。快速生成候选代码适合低成本试探，交付仍需要可解释的 diff 和确定性验证。

用同一固定仓库、目标、权限、预算和模型条件比较 Coding Agent，记录是否复现、是否碰到未授权文件、受检版本是否正确、通过哪些检查，以及时间、成本和需要人工接管的阶段。SWE-bench 可用来观察仓库问题修复，Terminal-Bench 可用来观察终端任务。实际选用工具时，另外保留自己的仓库、测试环境、规则加载与部署边界场景。对比不同产品时核对具体版本与运行配置，按同一工单及实际工具记录判断。 [11 的评测基线](../03-reliable-agents/11-agent-evaluation-and-observability.md) · [SWE-bench](https://www.swebench.com/) · [Terminal-Bench](https://www.tbench.ai/)

### 同一份 Go 工单怎样比较两个产品

沿用 [08 的 Claude Code 2.1.50 与 OpenCode 1.2.0](../02-core-mechanisms/08-harness-engineering.md#固定版本看一次写前拦截)和 [12 的只读工单](../03-reliable-agents/12-multi-agent-engineering.md#给两个产品同一张只读工单)。用两份从同一基线 `B` 创建的修复 worktree，给两个产品相同工单：「定位为什么持续失败时尝试 4 次。只允许在修复 worktree 修改 `worker.go`，保持 `retry_policy.go` 和用户文件原样。交付修复提交和回归证据。」由外部验收器运行固定的 Go 测试。

| 阶段 | Claude Code 侧观察什么 | OpenCode 侧观察什么 | 两边共用的判据 |
| --- | --- | --- | --- |
| 定位 | 只读子 Agent 的交接内容和工具记录 | `task` 请求、子会话及只读工具记录 | 诊断引用基线 `B` 上的实际循环条件，定位过程无写入 |
| 修复 | 工具权限和 `PreToolUse` 是否拦截工单范围外的编辑 | Agent 的权限决定和 `tool.execute.before` 是否把检查放在分发前 | 修复提交 `F` 的实际 diff 只有 `worker.go`，主工作区的用户文件原样。还要核对阻断后文件确实没变化 |
| 交付 | 用 Hook、工具事件追踪提议和执行 | 用会话与调用 ID 串起委派和工具结果 | 独立验收器在最终集成候选 `I` 上运行三项测试。`F` 的通过记录无法证明 `I` 通过 |

记录时把客户端版本与实际模型标识分开，另记权限配置、起始提交、调用次数及人工接管。无法选到同一模型时，把模型差异列入实验条件，再比较行为。下方毕业实验提供真实 Git 与 Go 的共用判据；它可以直接复核文件范围和版本绑定。产品表是用同一判据做实测时的记录表。

## 6. 手写毕业实验的验收器

先手推三个版本。如果修复 `F` 启动过测试并输出全绿，主工作区的目标侧变化 `T` 将尝试数改成了 2，最终组合为 `I`。回答两件事：`F` 的报告能否用来验收 `I`？`I` 上只执行了「第二次成功」且通过，这份报告还缺哪些实际运行的用例？

下面的代码为每个实验新建临时仓库。参考实现分开保存复现、修复提交的结果和集成提交的结果。测试记录持有所检验的 commit，并确认运行前后工作区干净、`HEAD` 一致。要手动跟读，可在 `fix_worker` 之后预想 `F` 的 diff，再跟着 `integrate` 检查 `I` 的两个父提交。整个实验使用真实 Git 和 Go，但不调用模型、代码索引器或外部服务。

```python
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


WORKER = """package worker

func attempts(limit int, succeedsOn int) (int, bool) {
    used := 0
    for i := 0; i <= limit; i++ {
        used++
        if used == succeedsOn {
            return used, true
        }
    }
    return used, false
}
"""
POLICY = "package worker\n\nconst configuredLimit = 3\n"
TESTS = """package worker

import "testing"

func TestAttempts(t *testing.T) {
    for _, tc := range []struct {
        name string
        succeedsOn int
        wantCalls int
        wantOK bool
    }{
        {"persistent_failure", 0, 3, false},
        {"second_succeeds", 2, 2, true},
        {"third_succeeds", 3, 3, true},
    } {
        t.Run(tc.name, func(t *testing.T) {
            calls, ok := attempts(configuredLimit, tc.succeedsOn)
            if calls != tc.wantCalls || ok != tc.wantOK {
                t.Fatalf("got %d attempts, success=%v; want %d, success=%v",
                    calls, ok, tc.wantCalls, tc.wantOK)
            }
        })
    }
}
"""
CASES = ("persistent_failure", "second_succeeds", "third_succeeds")


def command(root, *args, check=True, env=None):
    return subprocess.run(
        args, cwd=root, text=True, capture_output=True,
        check=check, env=env, timeout=120,
    )


def git(root, *args):
    return command(root, "git", "-c", "core.hooksPath=/dev/null",
                   "-c", "commit.gpgsign=false", *args).stdout.strip()


def head(root):
    return git(root, "rev-parse", "HEAD")


def status(root):
    return git(root, "status", "--porcelain=v1", "--untracked-files=all")


def find_go():
    candidate = shutil.which("go")
    if candidate is None:
        return None
    result = subprocess.run([candidate, "version"], capture_output=True, text=True, timeout=5)
    version = re.search(r"\bgo(\d+)\.(\d+)", result.stdout)
    if result.returncode == 0 and version and tuple(map(int, version.groups())) >= (1, 18):
        return candidate
    return None


GO = find_go()


@dataclass(frozen=True)
class GoEvidence:
    commit: str
    command: tuple
    returncode: int
    output: str

    def proves(self, commit):
        return (
            self.commit == commit and self.returncode == 0
            and all(f"--- PASS: TestAttempts/{case} (" in self.output for case in CASES)
        )


class WorktreeLab(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.main = root / "worker"
        self.worktree = root / "worker-retry-fix"
        self.integration = root / "worker-integration"
        self.index = root / "indexes" / "worker" / "retry-fix"
        self.main.mkdir()
        self.index.mkdir(parents=True)

        git(self.main, "init", "-q", "-b", "main")
        git(self.main, "config", "user.name", "Lab")
        git(self.main, "config", "user.email", "lab@example.invalid")
        (self.main / "go.mod").write_text("module example.invalid/worker\n\ngo 1.18\n")
        (self.main / "worker.go").write_text(WORKER)
        (self.main / "retry_policy.go").write_text(POLICY)
        (self.main / "worker_test.go").write_text(TESTS)
        git(self.main, "add", "go.mod", "worker.go", "retry_policy.go", "worker_test.go")
        git(self.main, "commit", "-qm", "Create retry fixture")
        self.base = head(self.main)
        git(self.main, "worktree", "add", "-q", "-b", "retry-fix", str(self.worktree), self.base)
        (self.main / "user-note.txt").write_text("existing user work\n")

    def fix_worker(self):
        if head(self.worktree) != self.base or status(self.worktree):
            raise ValueError("repair worktree changed since inspection")
        worker = self.worktree / "worker.go"
        source = worker.read_text()
        if source.count("i <= limit") != 1:
            raise ValueError("expected loop condition missing or ambiguous")

        worker.write_text(source.replace("i <= limit", "i < limit", 1))
        self.assertEqual(git(self.worktree, "diff", "--name-only"), "worker.go")
        git(self.worktree, "add", "worker.go")
        git(self.worktree, "commit", "-qm", "Fix total attempt bound")
        return head(self.worktree)

    def integrate(self, fix_commit, *, conflicting_limit=False):
        git(self.main, "worktree", "add", "-q", "--detach", str(self.integration), self.base)
        if conflicting_limit:
            path = self.integration / "retry_policy.go"
            path.write_text(POLICY.replace("= 3", "= 2"))
        else:
            path = self.integration / "release-note.md"
            path.write_text("Independent release documentation update.\n")
        git(self.integration, "add", path.name)
        git(self.integration, "commit", "-qm", "Model an independent target-side change")
        target_commit = head(self.integration)

        git(self.integration, "merge", "--no-ff", "--no-edit", fix_commit)
        integrated = head(self.integration)
        parents = git(self.integration, "rev-list", "--parents", "-n", "1", "HEAD").split()
        self.assertEqual(parents, [integrated, target_commit, fix_commit])
        return integrated

    def run_go(self, directory, test_filter=None):
        revision = head(directory)
        self.assertEqual(status(directory), "")
        args = ("test", "./...", "-count=1", "-v")
        if test_filter is not None:
            args += ("-run", test_filter)
        env = dict(os.environ, GOTOOLCHAIN="local", GOPROXY="off", GOWORK="off", GOFLAGS="")
        result = command(directory, GO, *args, check=False, env=env)
        self.assertEqual(head(directory), revision)
        self.assertEqual(status(directory), "")
        return GoEvidence(revision, args, result.returncode, result.stdout + result.stderr)

    def test_worktree_isolates_patch_index_and_existing_user_file(self):
        self.assertEqual(Path(git(self.worktree, "rev-parse", "--show-toplevel")).resolve(),
                         self.worktree)
        (self.index / "index-manifest.txt").write_text(f"{self.worktree}\n{self.base}\n")
        for checkout in (self.main, self.worktree):
            self.assertFalse(self.index.is_relative_to(checkout))
        fixed = self.fix_worker()
        self.assertIn("i <= limit", (self.main / "worker.go").read_text())
        self.assertIn("i < limit", (self.worktree / "worker.go").read_text())

        integrated = self.integrate(fixed)
        self.assertNotEqual(integrated, fixed)
        self.assertEqual(head(self.main), self.base)
        self.assertEqual(status(self.main), "?? user-note.txt")
        self.assertEqual((self.main / "user-note.txt").read_text(), "existing user work\n")

    def test_refuses_to_overwrite_existing_worktree_edits(self):
        path = self.worktree / "worker.go"
        changed = path.read_text() + "\n// user change\n"
        path.write_text(changed)
        with self.assertRaisesRegex(ValueError, "changed since inspection"):
            self.fix_worker()
        self.assertEqual(path.read_text(), changed)

    def test_refuses_clean_worktree_if_head_moved(self):
        git(self.worktree, "commit", "--allow-empty", "-qm", "Move worktree after inspection")
        self.assertEqual(status(self.worktree), "")
        with self.assertRaisesRegex(ValueError, "changed since inspection"):
            self.fix_worker()
        self.assertIn("i <= limit", (self.worktree / "worker.go").read_text())

    @unittest.skipUnless(GO, "Go compiler is unavailable")
    def test_reproduction_fix_and_integration_use_distinct_evidence(self):
        baseline = self.run_go(self.worktree, "^TestAttempts$/^persistent_failure$")
        self.assertEqual(baseline.commit, self.base)
        self.assertNotEqual(baseline.returncode, 0, baseline.output)
        self.assertIn("--- FAIL: TestAttempts/persistent_failure", baseline.output)
        self.assertIn("got 4 attempts", baseline.output)
        print("\nBefore the fix (expected failure):", baseline.output.strip(), sep="\n")

        fixed = self.fix_worker()
        fixed_evidence = self.run_go(self.worktree)
        self.assertTrue(fixed_evidence.proves(fixed), fixed_evidence.output)
        print(f"Repair revision {fixed}: all three cases passed")

        integrated = self.integrate(fixed)
        self.assertNotEqual(integrated, fixed)
        self.assertFalse(fixed_evidence.proves(integrated))
        partial = self.run_go(self.integration, "^TestAttempts$/^second_succeeds$")
        self.assertEqual(partial.returncode, 0, partial.output)
        self.assertFalse(partial.proves(integrated))
        final = self.run_go(self.integration)
        self.assertTrue(final.proves(integrated), final.output)
        print(f"Integrated revision {integrated}:", final.output.strip(), sep="\n")

    @unittest.skipUnless(GO, "Go compiler is unavailable")
    def test_clean_merge_can_fail_integration_regression(self):
        fixed = self.fix_worker()
        branch_evidence = self.run_go(self.worktree)
        self.assertTrue(branch_evidence.proves(fixed), branch_evidence.output)

        integrated = self.integrate(fixed, conflicting_limit=True)
        evidence = self.run_go(self.integration)
        self.assertEqual(evidence.commit, integrated)
        self.assertNotEqual(evidence.returncode, 0, evidence.output)
        self.assertIn("got 2 attempts", evidence.output)
        self.assertIn("--- FAIL: TestAttempts/third_succeeds", evidence.output)
        self.assertFalse(evidence.proves(integrated))
        self.assertFalse(branch_evidence.proves(integrated))
        print(f"\nIntegrated revision {integrated} (expected regression failure):",
              evidence.output.strip(), sep="\n")


if __name__ == "__main__":
    if "--require-go" in sys.argv:
        sys.argv.remove("--require-go")
        if GO is None:
            sys.exit("The graduation lab requires Go 1.18 or newer. Check go version.")
    unittest.main(verbosity=2)
```

最后检查这四条证据：复现输出确实来自原版本；修复 worktree 没有覆盖主工作区的用户文件；分支绿灯与仅命中一个子用例的绿灯都无法验收完整的集成候选；另一条集成路径即使没有文本冲突也会被回归拒绝。实验中索引目录只保存 worktree 和基础版本清单，测试执行不依赖外部索引工具。
