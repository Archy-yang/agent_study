# 18 LLM 基础原理

[知识体系总纲](../agent-engineering-knowledge-system.md#18-llm-基础原理) · [01 Agent 基础理论](../01-first-agent/01-agent-fundamentals.md) · [05 Context Engineering](../02-core-mechanisms/05-context-engineering.md) · [17 AI Infra 与成本治理](../04-special-topics/17-ai-infra-and-cost-governance.md)

Go worker 持续失败时执行了 4 次，目标是最多 3 次。模型第一轮建议检查循环边界。Harness 读到循环已经是严格小于，把这条结果加入下一次请求。这一轮模型需要决定，是继续查代码，还是提出 `inspect_config` 查询生效配置。

本章跟着这一次请求走完四步：把输入变成 Token，理解一个位置如何通过 Attention 读取已有信息，在 Prefill 得到首个输出，再用 Decode 逐步生成后续内容。最后用同一份输入比较使用和不使用 KV Cache 的计算量，再分开讨论延迟、显存和费用。

## 1. 从消息到 Token 和上下文窗口

### 模型输入是一串位置

Harness 看到的是带角色、工具和结果的消息。适配器把它们变成模型 API 接受的请求，服务端按该模型的格式编码输入。Tokenizer 把文本映射成词表中的 Token ID。例如代码标识、数字、标点、空格和中文都可能改变切分，一个单词不一定正好对应一个 Token。BPE 是一种切分方法，通常从较小单位开始，按学习到的规则合并相邻片段。查模型的 tokenizer 或实际用量才知道准确计数。 [tiktoken 的 BPE 实现说明](https://github.com/openai/tiktoken)

Token ID 表示词表中的条目。输入 embedding 再将 ID 转成模型内部的向量，模型结合位置信息处理顺序。「在版本 0 已经查过循环」与「当前版本是 1」对下一步的含义不同，顺序和来源都重要。RAG 用的检索 embedding 则通常表达一段问题或文档，便于相似度查找，其输出用途与模型输入的逐 Token 向量不同。

### 输入和输出都要占预算

第二轮请求可以包含系统规则、用户目标、工具定义、上次的工具调用和工具观测。把所有历史序列化进请求会消耗上下文容量；输出也需要可用空间。假设本轮窗口限制为 1,000，模型允许预留 240 个输出 Token，输入总量最多 760。

| 组成 | 教学用 Token 数 |
| --- | ---: |
| 规则与用户目标 | 120 |
| 可用工具描述和参数结构 | 170 |
| 保留历史与循环检查结果 | 470 |
| 输入合计 | 760 |
| 输出预留 | 240 |

再多放 1 个输入 Token，按本例的窗口规则就不够。如果数不下，应先保住目标、权限和关键工具结果，再裁剪长日志或延后读取。真实模型还可能单独限制最大输入、最大输出，或将工具协议内容一并计入输入；这些限制要按具体 API 核对。Token 数合规也不能保证模型获得了足够证据，还是要检查实际保留了什么。 [05 的上下文预算](../02-core-mechanisms/05-context-engineering.md#3-预算保留和按需读取)

## 2. 手算一次因果 Attention

### Q、K、V 如何交换信息

在一个简化的 decoder-only Transformer 中，每层用当前位置的表示计算查询 **Q**，并由各位置的表示计算键 **K** 和值 **V**。查询和键的点积衡量匹配程度，按键向量维度的平方根缩放，再用 Softmax 把可见位置的分数归一成权重。该位置的输出是值向量的加权和。多头可以并行做多组投影与聚合；前馈网络、残差与归一化等组件共同形成逐层的上下文表示。最后由输出层给词表中的候选 Token 打分。 [Attention Is All You Need](https://arxiv.org/abs/1706.03762)

用一次单头、单维运算看因果掩码。假设第 2 个位置的查询是 1，三个候选位置的键是 `[0, 1, 4]`、值是 `[10, 20, 100]`。位置 2 可以关注位置 1、2，位置 3 属于将来。屏蔽位置 3 后：

| 项目 | 计算 |
| --- | --- |
| 可见分数 | `[1 × 0, 1 × 1] = [0, 1]` |
| 归一权重 | `[1 / (1 + e), e / (1 + e)]`，约为 `[0.269, 0.731]` |
| 加权输出 | `0.269 × 10 + 0.731 × 20 ≈ 17.31` |

后一个位置的值再大也不会进入当前聚合。实际模型中的权重和向量是学习出来的，无法把某个标量直接解释为「循环边界的重要性」。这个手算只说明模型如何从可见位置取信息。Agent 仍要通过工具实际读到代码，才能给模型提供「循环确实是严格小于」这条观测。

## 3. 跟踪一轮生成从 Prefill 到 Decode

自回归生成每次在已处理的序列上预测一个新 Token。采样或贪心选出的 Token 成为后续步骤的输入，直到结束标记、输出上限或协议结束条件出现。工具名与参数也来自这一串输出；收到完整调用后，Harness 再解析、鉴权和执行。工具结果来自外部环境，加入下一次模型请求后，才会影响后续生成。 [02 的模型请求与工具回填](../01-first-agent/02-agent-loop.md#24-模型请求与响应处理)

### 同一个请求里，首个输出与后续输出的工作不同

用三个教学位置表示「worker、循环是严格小于、持续失败时执行 4 次」。实际请求包含更多 Token，下面的符号用来对齐步骤。假设输出是 `inspect`、`_config` 和结束标记。

| 阶段 | 这一步处理哪些输入位置 | 得到什么 |
| --- | --- | --- |
| Prefill | 处理三个 prompt 位置。因果掩码仍然适用，但已知的输入位置可并行计算。 | 建立 prompt 的 K/V，最后一个输入位置的 logits 给出首个输出 `inspect` |
| Decode 1 | 将刚选出的 `inspect` 作为新位置输入，关注已有 prompt 与该位置 | 加入这个位置的 K/V，得到 `_config` |
| Decode 2 | 将 `_config` 作为新位置输入 | 加入这个位置的 K/V，得到结束标记 |
| 结束 | 结束标记触发停止，本例不再将它送回下一轮 | 可见输出为 `inspect_config`，工具是否执行由 Harness 决定 |

因此，首个输出可直接由 Prefill 的最后一个位置预测；后续输出才需要把已生成 Token 送回 Decode。令 `P` 为 prompt 的 Token 数、`G` 为输出步数（包含本例的结束决策），常见的逐 Token 示意是一次 Prefill，再做 `G - 1` 次单步 Decode。推测式解码、分块 Prefill 和多模态预处理可能改变服务端调度方式，但不改变本例要区分的输入处理与后续生成。 [Transformers 的 KV 缓存说明](https://huggingface.co/docs/transformers/en/cache_explanation)

### 缓存保存什么，Decode 还要做什么

因果注意力使前面位置的表示不依赖后续位置。推理端可以为每层保存已经处理位置的 K 和 V。下一步只为新增位置计算投影，复用前面位置的 K/V。新查询仍需与可见的历史键计算关联并读取对应的值；上下文越长，这部分读取和计算仍可能增加。缓存并不会让每个生成 Token 的成本与历史长度无关。

| 步骤 | 已处理前缀长度 | 不复用时新建 K/V 的位置 | 复用时新建 K/V 的位置 |
| --- | ---: | ---: | ---: |
| Prefill | 3 | 3 | 3 |
| Decode 1 | 4 | 4 | 1 |
| Decode 2 | 5 | 5 | 1 |
| **合计** | | **12** | **5** |

下方实验还会数可见的注意力分数。按这个单头因果模型，三次重算的分数总数为 `6 + 10 + 15 = 31`。复用时 Prefill 计算 6 个分数，后两步只计算当前行的 4 和 5 个分数，总计 15。它们衡量这个玩具前向过程的工作量，实际引擎的内核、并行、调度和带宽决定墙钟延迟。

## 4. KV Cache 占多少显存，与延迟和费用是什么关系

### 按 KV 头数计算逻辑容量

单序列存下来的 K/V 字节数可以用下式估算。不同层使用不同结构时，应按层分别求和。

```text
2 × 层数 × 已缓存位置数 × 每层 KV 头数 × head_dim × 每元素字节数
```

假设 32 层、每层 8 个 KV 头、头维度 128、每元素 2 字节。每 Token 的逻辑 K/V 为 `131,072` 字节，也就是 128 KiB。4,096 个位置约占 **512 MiB/序列**，8 个同长且不共享前缀的序列约占 4 GiB。使用 GQA 时，多个 Query 头可共享一组 K/V，估算应使用 **KV 头数**。这项计算单列 KV，不包含模型权重和运行时其他内存。分片、块分配、量化、窗口机制与前缀共享都会改变真实占用。 [Transformers 的 Cache 策略](https://huggingface.co/docs/transformers/en/kv_cache) · [17 的推理资源与路由](../04-special-topics/17-ai-infra-and-cost-governance.md#5-自建推理时再看-gpu-和服务瓶颈)

### 不同的缓存影响不同阶段

| 机制 | 能复用什么 | 怎样在实测中验证 |
| --- | --- | --- |
| 单请求内的 KV Cache | 前面已经处理的位置，免去重建历史 K/V | 关注 Decode 的 Token 间隔、显存、并发与实际输出长度 |
| 跨请求的前缀缓存 | 服务端可匹配且仍有效的 prompt 前缀 | 固定模型、模板与流量，记录缓存读写、排队、TTFT 与全响应延迟 |
| 供应商缓存计价 | 实际返回的命中或写入 Token 按对应费率结算 | 看用量和费率。不同模型、部署及协议的折扣与资格有差异 |

TTFT 从指定的请求起点到第一个实际输出 Token，通常包含网络、排队、Prefill 和首次生成的开销。应注明测的是首个上游 Token 还是首个用户可见 Token。前缀命中能节省部分 Prefill，在长输出任务中仍要逐步 Decode。并发上升时，KV 占用也可能限制同时驻留的序列数，影响排队和尾延迟。 [vLLM 自动前缀缓存](https://docs.vllm.ai/en/latest/features/automatic_prefix_caching/) · [vLLM Metrics](https://docs.vllm.ai/en/latest/design/metrics/)

按第 17 章的教学价格手算。一次请求有 2,400 个输入 Token 和 120 个输出 Token。每百万 Token 的普通输入、缓存读、缓存写和输出价格依次设为 4、1、5、12。

| 输入组成 | 费用 |
| --- | ---: |
| 2,400 普通输入；输出 120 | 0.01104 |
| 1,400 普通输入、800 缓存读、200 缓存写；输出 120 | 0.00884 |

两例的总输入相同，计价拆成互斥的桶。不能把 2,400 全部算作普通输入，再将缓存读写完整加一次。价格是教学用的假设；真实比较采用供应商上报的用量和生效的价目，不能从 K/V 计算量降幅推算账单折扣。回退或重试产生的实际用量仍记到同一个任务。 [OpenAI 的 Prompt Caching 费用说明](https://developers.openai.com/api/docs/guides/prompt-caching) · [17 的成本归因](../04-special-topics/17-ai-infra-and-cost-governance.md#一次任务包含多轮逻辑调用每轮可能有多次尝试)

## 5. 从模型输出回到 Agent 的执行边界

**训练与推理。** 预训练让模型学习序列中的统计规律；监督微调（SFT）用任务示范塑造模型行为；强化学习可以根据奖励优化输出策略。服务推理读取现场消息并用固定权重生成。把「版本 0 的循环已经严格小于」加入输入会改变下一步的分布，不会修改这次调用的模型权重。任务状态和持久记忆由 Agent 系统另外管理。

**推理投入。** 部分推理模型或模式可以在复杂任务上投入更多推理计算。对同一 worker 样例，比较实际定位正确率、工具动作、耗时和用量。日志中已经有明确版本和错误行时，也可以比较便宜的模型或固定规则。模型选择依据验收，不按输出解释的长短决定。 [11 的控制变量评测](../03-reliable-agents/11-agent-evaluation-and-observability.md#5-固定任务和模型单独验证-harness)

**采样。** 对给定 logits，正的 Temperature 可以通过缩放改变分布的集中程度；Top-P 按概率取累计达到阈值的候选集，再从中选择。贪心则取概率最大的候选，下面的练习使用贪心。采样更集中有时会减少变异，但任务是否正确仍由真实证据决定。需要复测时固定模型、提示、工具、推理配置和判分规则，记录接口支持的参数与实际值。

**结构化输出。** 约束解码可以限制生成结果符合可支持的字段和类型，例如请求 `{"action":"inspect_config"}`。权限、参数业务语义和工作区版本仍在执行端检查。流式传输中遇到截断或只收到半段参数，应先标记调用未完成。 [03 的 Schema 与参数校验](../01-first-agent/03-tool-engineering-and-mcp.md#把输入收窄到业务动作)

**多模态输入。** 适当的模型可以接收截图、声音和文字，对各模态做编码再用于生成。例如截图可以显示 IDE 测试面板，当前版本和退出码仍优先从真实测试工具取证。图片、音频的用量和限制按模型协议核对，不能直接套用文字的 Token 估算。

**事实核验。** 模型提议 `inspect_config` 是合理动作之一，但从「观察到 4 次尝试」还不能推出「生效配置一定为 4」。下一步应取关联版本的工具观测。类似地，模型写出的路径、测试结论和交付摘要，需要各自通过仓库、回执或独立测试核验。 [04 Planning 与决策系统](../02-core-mechanisms/04-planning-and-decision-systems.md) · [11 Agent Evaluation 与 Observability](../03-reliable-agents/11-agent-evaluation-and-observability.md)

## 6. 在本地跑一次最小 Prefill 与 Decode

先手算两个结论：掩码例子为什么接近 17.31，缓存例子为什么只需要构造 5 个位置的 K/V。然后把代码保存为 `llm_fundamentals_lab.py`，运行 `python3 llm_fundamentals_lab.py --demo` 看两条请求轨迹，运行 `python3 llm_fundamentals_lab.py` 执行验收。

本例使用标准库、手写的标量投影表和小型输出打分器。Tokenizer 演示只用正则划分文本，Attention 实验的位置符号也由课堂指定。这里没有加载或训练模型，也不测 GPU 时间。程序实际计算的是因果加权、缓存复用前后的一致性和运算计数。

```python
from dataclasses import dataclass
from decimal import Decimal
from math import exp, isclose
import re
import sys
import unittest


def toy_tokenize(text):
    return re.findall(r"[A-Za-z]+|[0-9]+|[^\s]", text)


def fits_window(prompt_tokens, output_reserve, window):
    return prompt_tokens + output_reserve <= window


def scalar_attention(query, pairs, *, visible):
    active = pairs[:visible]
    scores = [query * key for key, _ in active]
    high = max(scores)
    weights = [exp(score - high) for score in scores]
    return sum(weight * value for weight, (_, value) in zip(weights, active)) / sum(weights)


# Fixed scalar K and V projections for the teaching positions.
PROJECTIONS = {
    "worker": (0, 1),
    "strict-bound": (1, 2),
    "four-attempts": (2, 3),
    "inspect": (2, 4),
    "_config": (2, 5),
}
PROMPT = ("worker", "strict-bound", "four-attempts")
EOS = "<eos>"


def choose_token(attended):
    logits = {"inspect": 3.0 - attended, "_config": 0.0, EOS: attended - 3.5}
    return max(logits, key=logits.__getitem__)


@dataclass(frozen=True)
class Step:
    stage: str
    positions: int
    kv_built: int
    scores: int
    attended: float
    generated: str


def generate(prompt, *, cached, output_limit=3, window=8):
    if not prompt or output_limit < 1 or not fits_window(len(prompt), output_limit, window):
        raise ValueError("invalid prompt or generation budget")

    prefix = list(prompt)
    pairs = []
    trace = []
    for iteration in range(output_limit):
        length = len(prefix)
        if iteration == 0 or not cached:
            pairs = [PROJECTIONS[token] for token in prefix]
            rows = [scalar_attention(1, pairs, visible=end) for end in range(1, length + 1)]
            attended = rows[-1]
            built = length
            scores = length * (length + 1) // 2
        else:
            pairs.append(PROJECTIONS[prefix[-1]])
            attended = scalar_attention(1, pairs, visible=length)
            built = 1
            scores = length

        token = choose_token(attended)
        trace.append(Step("prefill" if iteration == 0 else "decode",
                          length, built, scores, attended, token))
        if token == EOS:
            break
        prefix.append(token)
    return trace


def kv_bytes(layers, positions, kv_heads, head_dim, bytes_per_element):
    return 2 * layers * positions * kv_heads * head_dim * bytes_per_element


def simulated_cost(ordinary, cache_read, cache_write, output):
    subtotal = (4 * ordinary + cache_read + 5 * cache_write + 12 * output)
    return Decimal(subtotal) / Decimal(1_000_000)


def demo():
    print("Toy tokens:", toy_tokenize("max_attempts=4"))
    for cached in (False, True):
        trace = generate(PROMPT, cached=cached)
        print("KV reuse:", cached)
        for step in trace:
            print(f"  {step.stage}: positions={step.positions}, built={step.kv_built}, "
                  f"scores={step.scores}, attention={step.attended:.4f}, token={step.generated}")
        print("Totals:", sum(step.kv_built for step in trace), sum(step.scores for step in trace))
    print("KV example at 4096 positions:", kv_bytes(32, 4096, 8, 128, 2), "bytes")
    print("Hypothetical cost:", simulated_cost(2400, 0, 0, 120),
          "→", simulated_cost(1400, 800, 200, 120))


class FundamentalTests(unittest.TestCase):
    def test_toy_token_counts_are_not_word_or_character_counts(self):
        self.assertEqual(toy_tokenize("max_attempts=4"), ["max", "_", "attempts", "=", "4"])
        self.assertEqual(toy_tokenize("重试 4 次"), ["重", "试", "4", "次"])

    def test_window_reserves_output(self):
        self.assertTrue(fits_window(760, 240, 1000))
        self.assertFalse(fits_window(761, 240, 1000))
        with self.assertRaisesRegex(ValueError, "generation budget"):
            generate(PROMPT, cached=True, output_limit=3, window=5)

    def test_attention_weights_only_visible_positions(self):
        pairs = [(0, 10), (1, 20), (4, 100)]
        self.assertTrue(isclose(scalar_attention(1, pairs, visible=2), 17.3105857863))
        self.assertEqual(scalar_attention(1, pairs, visible=1), 10)
        self.assertNotEqual(scalar_attention(1, pairs, visible=3),
                            scalar_attention(1, pairs, visible=2))

    def test_prefill_yields_first_token_and_decode_uses_new_positions(self):
        trace = generate(PROMPT, cached=True)
        self.assertEqual([s.stage for s in trace], ["prefill", "decode", "decode"])
        self.assertEqual([s.positions for s in trace], [3, 4, 5])
        self.assertEqual([s.generated for s in trace], ["inspect", "_config", EOS])
        self.assertEqual([s.generated for s in generate(PROMPT, cached=True, output_limit=1)],
                         ["inspect"])

    def test_kv_cache_preserves_outputs_and_avoids_recomputation(self):
        full = generate(PROMPT, cached=False)
        reused = generate(PROMPT, cached=True)
        self.assertEqual([s.generated for s in full], [s.generated for s in reused])
        for original, cached in zip(full, reused):
            self.assertTrue(isclose(original.attended, cached.attended))
        self.assertEqual([s.kv_built for s in full], [3, 4, 5])
        self.assertEqual([s.kv_built for s in reused], [3, 1, 1])
        self.assertEqual((sum(s.scores for s in full), sum(s.scores for s in reused)), (31, 15))

    def test_kv_memory_uses_kv_heads_and_counts_both_tensors(self):
        self.assertEqual(kv_bytes(32, 1, 8, 128, 2), 128 * 1024)
        self.assertEqual(kv_bytes(32, 4096, 8, 128, 2), 512 * 1024**2)

    def test_cost_uses_mutually_exclusive_input_buckets(self):
        self.assertEqual(2400, 1400 + 800 + 200)
        self.assertEqual(simulated_cost(2400, 0, 0, 120), Decimal("0.01104"))
        self.assertEqual(simulated_cost(1400, 800, 200, 120), Decimal("0.00884"))


if __name__ == "__main__":
    if sys.argv[1:] == ["--demo"]:
        demo()
    else:
        unittest.main(verbosity=2)
```

对照两条轨迹，`inspect_config` 的输出与 Attention 聚合值应该相同。启用复用后，K/V 新建位置从 12 降到 5，可见分数的计算数从 31 降到 15。若要转成真实模型实验，应固定模型、模板、请求并发和输出长度，分别跑冷请求和有机会命中的请求，再用实际 Token、缓存用量、首 Token 和端到端时间核对，而不是把课堂计数当成性能数据。
