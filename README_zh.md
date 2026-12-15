# PromptSlim 🪒

**AI 提示词瘦身工具包 — 在每次 API 调用前，从源头减少 Token 消耗。**

[![PyPI](https://img.shields.io/badge/pip-install-blue)](https://pypi.org)
[![Python](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Model](https://img.shields.io/badge/models-GPT|Claude|DeepSeek|Qwen-green)]()
![Category](https://img.shields.io/badge/category-llm--tools%20|%20token--optimization%20|%20prompt--engineering-orange)

> 🎯 **Token 优化 · 成本节省 · Prompt 工程 · LLM 工具**

> [English](README.md) | 📖 [掘金详解 v0.3.0](https://juejin.cn/post/7652277909156790272)

## 解决什么问题？

你发给 LLM 的每一个词都花钱。填充词、冗余表达、礼貌废话在悄悄消耗你的预算。

**PromptSlim** 在 prompt 层面剥离冗余——在请求到达 API 之前——零代码侵入，免费节省。

设计上刻意保守：代码、JSON、模板占位符、引号内字符串、URL、文件路径、数字、否定词全部进入**保护区**，压缩后逐字节还原；压缩后 token 数没有变少、或保护区被破坏时，**直接回退原文**。

[![PyPI version](https://img.shields.io/pypi/v/promptslim?style=flat-square)](https://pypi.org/project/promptslim/)

## 快速开始

```bash
pip install promptslim
```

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

> ⚠️ **警告：本次修复之前的版本不要在生产 prompt 上启用 `patch_openai()`。**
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

节省比例完全取决于 prompt 本身有多冗余，上表是这份内置语料的结果，**不是对你流量的承诺**。
保留率用独立于本库保护区逻辑的正则重新提取后比对，不复用库内部实现。

## 功能

| 功能 | 描述 |
|------|------|
| 🔍 **冗余检测** | 保守的中英文冗余模式——填充词/修饰词/啰嗦句式，按词与分句边界匹配 |
| 🛡️ **保护区** | 围栏/行内代码、JSON 对象与数组、`{var}`/`{{var}}`、引号内字符串、URL、文件路径、数字、否定词，压缩前掩码、压缩后逐字节还原 |
| 🚦 **净收益闸门** | 压缩后 token 数没有减少、或保护区保留率低于阈值（默认 100%，可配置）时回退原文 |
| 📝 **智能压缩** | LLM 语义压缩对话历史，防止上下文溢出 |
| 📊 **对比报告** | 瘦身前后的 Token 数、费用、节省比例一目了然；`--diff` 输出逐条规则命中 |
| 🎯 **多模型分词** | 基于 tiktoken；**仅 OpenAI 模型为原生精确编码**，Claude / DeepSeek / Qwen 为近似估算 |
| 🔧 **Python SDK** | 一行：`from promptslim import quick_slim` |
| ⚡ **OpenAI 集成** | 零代码：`promptslim.patch_openai()` / `unpatch_openai()` 成对生效 |
| 🌐 **双语支持** | 中英文文本均可处理 |
| ⚡ **Anthropic 缓存分析** | 分析 Prompt Caching 节省潜力，缓存命中再省 90% |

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

## Token 计数口径

- `count(text, model)` 只统计**内容 token**，不含消息结构开销。
- `count_message()` / `count_messages()` 计入 Chat 格式开销：每条消息 +3 token（role/分隔符），整轮对话 +3 token 回复引导。这是 OpenAI 公开口径，对其它厂商**仅为估算**。
- 只有 OpenAI 系模型使用其原生 BPE（gpt-4o/o1/o3 → `o200k_base`，gpt-4/gpt-3.5 → `cl100k_base`）；Claude / DeepSeek / Qwen 没有可离线使用的公开分词器，统一用 `cl100k_base` **近似，不是精确计数**。可用 `promptslim.tokenizer.is_native(model)` 判断。
- 离线：tiktoken 首次加载会联网下载 BPE。把缓存目录指向 `TIKTOKEN_CACHE_DIR` 即可完全离线；设置 `PROMPTSLIM_OFFLINE=1` 时，编码器不可用会回退到字符估算且不再重试下载。

## 与 AI Cost Sentinel 配合

**调用前瘦身 → 调用中追踪。** 形成完整的成本优化闭环。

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
├── tests/
│   ├── test_promptslim.py
│   └── test_preserve_regions.py
├── pyproject.toml
└── README.md
```

## 路线图

- [ ] Web 在线体验（粘贴文本，实时看节省）
- [ ] VS Code 插件（保存时自动瘦身）
- [ ] 自定义正则规则
- [ ] 批量处理目录
- [ ] LangChain / LlamaIndex 集成

## 许可证

MIT — 详见 [LICENSE](LICENSE)
