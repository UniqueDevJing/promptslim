<div align="center">

# PromptSlim

**AI 提示词瘦身工具包 — 在每次 API 调用前，从源头减少 Token 消耗。**
两行 Python 代码，或对现有 OpenAI 客户端加一行补丁。

[![PyPI version](https://img.shields.io/pypi/v/promptslim?style=flat-square)](https://pypi.org/project/promptslim/)
[![Python](https://img.shields.io/pypi/pyversions/promptslim)](https://pypi.org/project/promptslim/)
[![CI](https://github.com/UniqueDevJing/promptslim/actions/workflows/python-test.yml/badge.svg)](https://github.com/UniqueDevJing/promptslim/actions/workflows/python-test.yml)
[![Tests](https://img.shields.io/badge/tests-120%20passed-brightgreen.svg)](#测试与质量)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Downloads](https://img.shields.io/pypi/dm/promptslim)](https://pypi.org/project/promptslim/)

Token 优化 · 成本节省 · Prompt 工程 · LLM 工具 · [English](README.md)

<img src="docs/assets/pipeline.svg" alt="PromptSlim 流水线：保护区掩码、冗余剥离、保护区还原、净收益闸门，输出压缩文本或回退原文" width="1000">

</div>

> 掘金详解：[PromptSlim v0.3.0](https://juejin.cn/post/7652277909156790272)（文章针对 v0.3.0，当前版本为 v0.7.0，新增保护区与净收益闸门）

## 目录

- [解决什么问题](#解决什么问题)
- [快速开始](#快速开始)
- [效果演示](#效果演示)
- [工作原理](#工作原理)
- [可复现 Benchmark](#可复现-benchmark)
- [测试与质量](#测试与质量)
- [Token 计数口径](#token-计数口径)
- [冗余模式覆盖](#冗余模式覆盖)
- [与 AI Cost Sentinel 配合](#与-ai-cost-sentinel-配合)
- [项目结构](#项目结构)
- [已知限制](#已知限制)
- [路线图](#路线图)

## 解决什么问题

你发给 LLM 的每一个词都花钱。填充词、冗余表达、礼貌废话在悄悄消耗你的预算。

**PromptSlim** 在 prompt 层面剥离冗余——在请求到达 API 之前——零代码侵入，免费节省。

设计上刻意保守：代码、JSON、模板占位符、引号内字符串、URL、文件路径、数字、否定词全部进入**保护区**，压缩后逐字节还原；压缩后 token 数没有变少、或保护区被破坏时，**直接回退原文**。

| 痛点 | PromptSlim 的回答 |
|---|---|
| 嗯嗯啊啊、very very 这类填充词让每次调用都变贵 | 规则引擎去冗余，零 API 成本，完全离线 |
| 压缩可能弄坏代码 / JSON / 数字 / 否定词 | 保护区先掩码为 `__PSLIM_KEEP_N__`，压缩后逐字节还原 |
| 有时"压缩"完反而更长 | 净收益闸门：token 没下降或保护区受损就回退原文 |
| 长对话历史撑爆上下文窗口 | 可选 LLM 语义压缩 `smart_compress` |
| 调用前后花了多少说不清 | 每次报告 `savings_pct` / `cost_saved`，tiktoken 计数 |
| 压缩静态提示词怕打碎 KV / Prompt Caching | `Prefix-Safe` 模式（`preserve_prefix_lines=N`）逐字节锁死前 N 行静态指令，只压动态尾部 |
| Agent 工具返回巨型 JSON 带重复键 | `compact_tool_json()` 默认真无损：同构字典列表打包为 `_pslim_packed` + `_schema` + `rows`，空值保留、`expand_tool_json()` 可往返还原；`lossless=False` 才是有损删空模式（`patch_openai` 对 `tool` 消息自动启用无损模式） |

## 快速开始

```bash
pip install promptslim            # 核心（仅 tiktoken）
pip install "promptslim[cli]"     # + rich，CLI 表格输出
pip install "promptslim[smart]"   # + httpx，smart_compress
```

要求 Python >= 3.10。核心依赖仅 `tiktoken`；`httpx` / `rich` 为可选 extras。

### Python SDK

```python
from promptslim import quick_slim

text = "嗯，那个我想说的是，这个功能非常非常好用，对吧？"
report = quick_slim(text)
print(f"节省 Token: {report.savings_pct}% | 节省费用: ${report.cost_saved:.6f}/次")
```

### 一行代码接入 OpenAI

```python
import promptslim
promptslim.patch_openai()  # 一行代码，自动压缩所有 prompt

from openai import OpenAI
client = OpenAI()
# 所有调用自动压缩 — 无需改动业务代码
response = client.chat.completions.create(model="gpt-4o", messages=[...])

promptslim.unpatch_openai()  # 卸载，恢复原始 SDK 方法
```

缓存确定性：`system`/`developer` 永不压缩，`user`/`tool` 压缩是确定性纯函数——同一 messages 每轮产出逐字节相同输出，每轮重压历史不破坏 Prompt/KV Cache 前缀稳定性。`patch_openai(aggressive=True)` 将 tool 消息切换为有损删空模式，默认无损。content-parts 里的文本 part 会被压缩（非文本 part 原样透传）；Responses API 同样被 patch（`input` 压缩、`instructions` 静态前缀不压缩、`function_call_output` 走无损 tool JSON 打包）。

> **警告：本次修复之前的版本不要在生产 prompt 上启用 `patch_openai()`。**
> 这些版本的 `unpatch_openai()` 是空操作（模块级变量没有 `global` 声明，原始函数从未被记录），卸载无效；而且规则引擎没有保护区，可能删掉实义词、数字和否定词。请先升级再启用。

### CLI

```bash
# 统计 Token 数
promptslim count "Hello world" -m gpt-4o

# 快速去冗余（规则引擎，无需 API）
promptslim slim prompt.txt -o slimmed.txt

# 逐条规则命中报告：哪条规则删了哪段、删了多少 token
promptslim slim prompt.txt --diff

# 只分析不落盘
promptslim slim prompt.txt -o out.txt --dry-run

# 智能压缩（LLM 语义压缩）
promptslim smart long_chat.json -m gpt-4o-mini --max-tokens 512 -o slimmed.txt

# 对比两个文本
promptslim compare old.txt new.txt
```

文件输入推荐使用显式 `file:` 前缀（如 `promptslim slim file:prompt.txt`）；直接传已存在文件路径的旧用法仍兼容。单个输入文件上限 10 MiB，文件缺失/不可读/超限时以退出码 1 结束并在 stderr 给出友好提示。

## 效果演示

![PromptSlim CLI Demo](demo.gif)

以下为当前版本的实际输出（`promptslim slim`，gpt-4o 计数）：

```
原始: In order to basically say that this is really very important
      and actually I think we should definitely consider it.
瘦身: to say that this is important and I think we should consider it.
节省: 33.3% Token（21 → 14）

原始: 嗯，那个我想说的是，这个功能非常非常非常好用，对吧？你知道吗？
瘦身: 我想说的是，这个功能好用，对？你知道吗？
节省: 31.8% Token（22 → 15）
```

## 工作原理

| 能力 | 说明 |
|------|------|
| 冗余检测 | 保守的中英文冗余模式——填充词 / 修饰词 / 啰嗦句式，按词与分句边界匹配 |
| 保护区 | 围栏/行内代码、JSON 对象与数组、`{var}` / `{{var}}` 占位符、引号内字符串、URL、文件路径、数字、否定词——压缩前替换为 `__PSLIM_KEEP_N__`，压缩后逐字节还原 |
| 净收益闸门 | 压缩后 token 数没有减少、或保护区保留率低于阈值（`min_keep_ratio` / `PROMPTSLIM_MIN_KEEP_RATIO` / `--min-keep-ratio`，默认 100%）时回退原文 |
| 智能压缩 | 可选的 LLM 语义压缩，在上下文溢出前压缩对话历史 |
| Token 计数 | 基于 tiktoken；**仅 OpenAI 模型为原生精确编码**，Claude / DeepSeek / Qwen 为近似估算 |
| 缓存分析 | `analyze(messages, model, tools=..., ttl='5m'|'1h')` 按 tools → system → messages 累计前缀评估，含模型最小可缓存长度、易变内容（UUID/时间戳）检测与断点建议（最多 4 个） |
| OpenAI 补丁 | `patch_openai()` / `unpatch_openai()` 在请求发出前改写 Chat Completions 与 Responses 请求；静态角色/`instructions` 不压缩、确定性输出保缓存前缀稳定 |
| Tool JSON 紧凑化 | `compact_tool_json()` 默认真无损（`_pslim_packed` 标记打包、`expand_tool_json()` 往返、token 闸门）；`lossless=False` 为显式有损模式 |

```mermaid
flowchart LR
    subgraph Entry["接入方式"]
        S["Python SDK<br/>quick_slim()"]
        P["patch_openai()<br/>拦截 OpenAI SDK"]
        C["CLI<br/>promptslim slim / smart / count"]
    end

    subgraph Core["promptslim 核心模块"]
        CP["compressor.py<br/>保护区 + 冗余模式 + 净收益闸门"]
        LC["smart_compress<br/>LLM 语义压缩（可选）"]
        TK["tokenizer.py<br/>多模型 tiktoken 计数"]
        CA["cache.py<br/>Anthropic Prompt Caching 分析"]
    end

    S --> CP
    P --> CP
    C --> CP
    C --> LC
    C --> TK
    C --> CA
    CP -->|"token 下降且保护区完好"| OUT["压缩后 Prompt"]
    CP -->|"否则"| ORIG["原文返回"]
    OUT --> API["LLM API"]
    ORIG --> API
```

## 可复现 Benchmark

```bash
python scripts/benchmark.py            # 固定种子 + 内置语料，无需任何外部下载
python scripts/benchmark.py --json
```

内置语料（`--seed 20260612 -n 24 -m gpt-4o`）最近一次运行结果：

| 指标 | 结果 |
|------|------|
| Token 总量 | 1589 → 1455（总体节省 8.4%） |
| 单样本节省率 | 最小 0.0% / 平均 11.2% / 最大 35.3% |
| 关键词保留率 | 100% |
| 数字保留率 | 100% |
| 否定词保留率 | 100% |
| 代码保留率 | 100% |
| 回退原文的样本 | 2 / 24 |

```
Token 总量（gpt-4o，24 条样本）

压缩前  ████████████████████████████████████████  1589
压缩后  █████████████████████████████████████      1455   -8.4%

单样本节省率分布（最小 0% / 平均 11.2% / 最大 35.3%）

0%      ███████████████████  （回退 / 本就精炼）
~10%    ██████████████████
~20%    ███████████
~30%+   ██████
```

节省比例完全取决于 prompt 本身有多冗余，上表是这份内置语料的结果，**不是对你流量的承诺**。
保留率用独立于本库保护区逻辑的正则重新提取后比对，不复用库内部实现。

## 内容路由、预算式 API 与 smart 护栏（v0.7.0）

- `classify_content(text)` / `route_compress(text)`：确定性分治——
  JSON 走真无损 tool-JSON 紧凑，日志折叠连续重复行（带 `[repeated xN]`
  显式标记），代码只做空白整理不跑散文规则，散文走规则压缩+保护区。
  任一路线无净收益回退原文。
- `compress_to_budget(text, target_tokens=... | rate=...)`：路由压缩 →
  全量去重 → 抽取式删分句/行（含数字/否定的优先保留）→ 带标记尾部
  截断的阶梯策略。抽取/截断是有损的，`strategy` 如实标注，`achieved`
  表示是否达到预算；已在预算内原样返回。
- `smart_compress_guarded(...)` 返回 `SmartResult`：保护区先掩码、输出
  占位符计数+顺序校验、数据包裹注入隔离、输出预算校验，任何失败回退
  规则压缩并在 `reason` 显式标记。`smart_compress()` 签名不变。
- `promptslim.evals.run_evals()`：内置样本三档离线评测（none/rules/
  budget70）。当前本地数字：rules 档事实保留 100%、token 比 0.86；
  budget70 事实保留 66.7%、token 比 0.59——强压预算必然有损，已实测
  标注。这是本地确定性代理指标，**不是**下游 LLM 任务准确率；真实
  下游评测需 API key + 公开集。

## 测试与质量

| 套件 | 用例数 | 覆盖重点 |
|------|:---:|------|
| `tests/test_promptslim.py` | 36 | 核心压缩、分词计数、缓存分析、CLI、patch/unpatch |
| `tests/test_preserve_regions.py` | 38 | 保护区、净收益闸门、回退行为 |
| `tests/test_prefix_and_json.py` | 12 | Prefix-Safe、无损/有损 Tool JSON、patch 缓存确定性 |
| `tests/test_p1_cache_protection.py` | 10 | 累计前缀缓存分析、保护区校验、重复行模式、content-parts/Responses patch |
| `tests/test_p1_cost_cli.py` | 6 | 带日期/前缀模型计价解析、CLI 富文本输出与 smart 回退提示 |
| `tests/test_p2_routing_budget_evals.py` | 12 | 内容路由、预算压缩 API、受保护 smart 压缩、离线评测 |
| `tests/test_p2_cli_input.py` | 6 | CLI 文件输入大小上限、友好错误、compare 差值符号 |
| pytest 实测 | **120 passed** | 七个套件收集用例合计；CI 矩阵：Python 3.10 / 3.11 / 3.12 |

```bash
pip install -e ".[dev]"
python -m pytest tests/ -v
```

## Token 计数口径

- `count(text, model)` 只统计**内容 token**，不含消息结构开销。
- `count_message()` / `count_messages()` 计入 Chat 格式开销：每条消息 +3 token（role/分隔符），整轮对话 +3 token 回复引导。这是 OpenAI 公开口径，对其它厂商**仅为估算**。
- 只有 OpenAI 系模型使用其原生 BPE（gpt-4o/o1/o3 → `o200k_base`，gpt-4/gpt-3.5 → `cl100k_base`）；Claude / DeepSeek / Qwen 没有可离线使用的公开分词器，统一用 `cl100k_base` **近似，不是精确计数**。可用 `promptslim.tokenizer.is_native(model)` 判断。
- 离线：tiktoken 首次加载会联网下载 BPE。把缓存目录指向 `TIKTOKEN_CACHE_DIR` 即可完全离线；设置 `PROMPTSLIM_OFFLINE=1` 时，编码器不可用会回退到字符估算且不再重试下载。
- `cost(model, input_t, output_t)` 支持精确名、`provider/model` 前缀及带日期/版本后缀的模型名（按最长边界匹配，如 `gpt-4o-mini-2024-07-18`）；未知模型回退 `default` 价。

## 冗余模式覆盖

| 类型 | 示例 |
|------|------|
| 英文填充词 | `um, uh, hmm, basically, literally, actually` |
| 英文修饰词 | `very, really, extremely, absolutely`（否定词前后不删） |
| 英文啰嗦句式 | `in order to → to`, `due to the fact that → because` |
| 中文填充词 | 句首独立语气词 `嗯/啊/哦/呃`，分句末尾语气词 `呀/啦/嘛/吧` |
| 中文修饰词 | `非常, 特别, 极其, 十分, 超级, 相当`（`异常`、`以上`、`个` 等会改变语义的词条已移除） |
| 礼貌废话 | `希望对你有所帮助, 如有问题请随时联系` |
| 重复标点 | `！！→！`, `？？→？`（不再折叠重复汉字） |

## 与 AI Cost Sentinel 配合

**调用前瘦身 → 调用中追踪。** 形成完整的成本优化闭环。

```mermaid
flowchart LR
    A["Prompt<br/>（含冗余）"] --> B["PromptSlim<br/>quick_slim / patch_openai"]
    B -->|"压缩后 prompt"| C["AI Cost Sentinel<br/>:8000 代理"]
    C -->|"转发"| D["上游 LLM API"]
    D -->|"usage"| C
    C --> E["SQLite<br/>调用与费用"]
    E --> F["仪表盘 / 预算告警"]
```

> 详见 [ai-cost-sentinel](https://github.com/UniqueDevJing/ai-cost-sentinel)

## 项目结构

```
promptslim/
├── promptslim/
│   ├── __init__.py        # 公共 API
│   ├── __main__.py        # python -m promptslim 入口
│   ├── cache.py           # Anthropic Prompt Caching 分析
│   ├── cli.py             # CLI 入口
│   ├── compressor.py      # 保护区 + 冗余模式 + 净收益闸门 + LLM 压缩器
│   ├── patch.py           # OpenAI SDK 自动拦截
│   └── tokenizer.py       # 多模型 Token 计数
├── scripts/
│   ├── benchmark.py           # 可复现基准（固定种子 + 内置语料）
│   └── generate_demo_gif.py
├── tests/                     # 120 个用例（核心 + 保护区 + 前缀/JSON + P1 + P2）
├── docs/assets/pipeline.svg   # README 动效流水线图
├── demo.gif / demo-new.png    # CLI 演示
├── pyproject.toml
└── README.md / README_zh.md
```

## 已知限制

- 规则引擎只做安全删除（填充词、冗余表达），不会改写你的写作风格。
- 保护区内容逐字节还原，但保护区**周围**的文字仍会被编辑——对生产流量启用 `patch_openai()` 前请先看 `--diff` 输出。
- 不适用于法律/合同文本——那里的"冗余"往往是刻意的强调。
- `smart_compress` 依赖 LLM 质量；先用免费的离线 `quick_slim`。
- 非 OpenAI 模型的 Token 数为近似值（见上文）。
- 目前仅支持 OpenAI 兼容接口。

## 路线图

- [ ] Web 在线体验（粘贴文本，实时看节省）
- [ ] VS Code 插件（保存时自动瘦身）
- [ ] 自定义正则规则
- [ ] 批量处理目录
- [ ] LangChain / LlamaIndex 集成

## 许可证

MIT — 详见 [LICENSE](LICENSE)
