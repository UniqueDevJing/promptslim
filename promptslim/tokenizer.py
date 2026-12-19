"""Token 计数与成本估算

口径说明（重要）：
- `count()` 只统计**纯文本内容**的 token，不含任何消息结构开销。
- `count_message()` / `count_messages()` 按 OpenAI Chat Completions 的公开口径
  计入消息开销：每条消息 +3 token（role / 分隔符），整轮对话再 +3 token 的回复引导。
  这是**估算口径**，Anthropic / DeepSeek / Qwen 的实际开销不同，仅作参考。
- 编码器映射：只有 OpenAI 系模型使用其真实 BPE 编码；Claude / DeepSeek / Qwen
  没有公开可离线使用的分词器，这里统一套用 cl100k_base，**属于近似估算，不是精确计数**。
- 离线：tiktoken 首次加载会联网下载 BPE 文件。把 BPE 文件放到某目录并设置环境变量
  `TIKTOKEN_CACHE_DIR` 即可完全离线；`PROMPTSLIM_OFFLINE=1` 可强制禁用联网下载。
  编码器不可用时自动回退到 `est_zh()` 的字符估算，并打印一次 warning。
"""

from __future__ import annotations

import logging
import os
import re

import tiktoken

logger = logging.getLogger(__name__)

_enc_cache: dict[str, tiktoken.Encoding | None] = {}
_zh = re.compile(r"[\u4e00-\u9fff]")
_en = re.compile(r"[a-zA-Z0-9]+")

# 每条消息的结构开销（role + 分隔符），整轮对话的回复引导开销
MESSAGE_OVERHEAD_TOKENS = 3
REPLY_PRIMING_TOKENS = 3

# 模型前缀 -> 真实编码。仅 OpenAI 系为精确映射，其余模型一律近似。
_EXACT_ENCODINGS = (
    ("gpt-4o", "o200k_base"),
    ("gpt-4.1", "o200k_base"),
    ("gpt-5", "o200k_base"),
    ("o1", "o200k_base"),
    ("o3", "o200k_base"),
    ("o4", "o200k_base"),
    ("gpt-4", "cl100k_base"),
    ("gpt-3.5", "cl100k_base"),
    ("text-embedding", "cl100k_base"),
)

COST = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4-turbo": (10.00, 30.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-opus-4-7": (15.00, 75.00),
    "claude-haiku-4-5": (0.80, 4.00),
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "qwen-plus": (0.80, 2.80),
    "qwen-turbo": (0.30, 0.60),
    "qwen-max": (2.40, 9.60),
    "default": (1.00, 3.00),
}


def encoding_for(model: str) -> tuple[str, bool]:
    """返回 (tiktoken 编码名, 是否为该模型的原生编码)。

    只有 OpenAI 系模型返回 True；Claude / DeepSeek / Qwen 等返回 False（近似）。
    """
    name = (model or "").lower()
    for prefix, enc in _EXACT_ENCODINGS:
        if name.startswith(prefix):
            return enc, True
    if "o200k" in name:
        return "o200k_base", False
    return "cl100k_base", False


def is_native(model: str) -> bool:
    """该模型的 token 计数是否为原生编码（否则为近似估算）"""
    return encoding_for(model)[1]


def _offline() -> bool:
    """PROMPTSLIM_OFFLINE=1 时，编码器加载失败一律回退估算且不重试"""
    return os.getenv("PROMPTSLIM_OFFLINE", "").strip().lower() in {"1", "true", "yes", "on"}


def _enc(model: str) -> tiktoken.Encoding | None:
    name, _ = encoding_for(model)
    if name in _enc_cache:
        return _enc_cache[name]
    try:
        # tiktoken 首次加载会联网下载 BPE；已设置 TIKTOKEN_CACHE_DIR 且缓存命中时不会联网。
        enc = tiktoken.get_encoding(name)
    except Exception as exc:  # 网络不可用 / 未配置 TIKTOKEN_CACHE_DIR
        logger.warning(
            "tiktoken 编码器 %s 不可用（%s），回退到字符估算。"
            "离线使用请设置 TIKTOKEN_CACHE_DIR 指向已下载的 BPE 缓存目录。",
            name,
            exc,
        )
        if not _offline():
            return None  # 非离线模式：下次调用重试，不写入缓存
        enc = None
    _enc_cache[name] = enc
    return enc


def count(text: str, model: str = "gpt-4o") -> int:
    """统计纯文本 token 数（不含消息结构开销）"""
    if not text:
        return 0
    enc = _enc(model)
    if enc is None:
        return est_zh(text)
    return len(enc.encode(text))


def count_batch(texts: list[str], model: str = "gpt-4o") -> list[int]:
    return [count(t, model) for t in texts]


def count_message(msg: dict, model: str = "gpt-4o") -> int:
    """单条消息的 token 数 = 内容 token + 每条消息的结构开销"""
    tokens = MESSAGE_OVERHEAD_TOKENS
    content = msg.get("content", "") if isinstance(msg, dict) else getattr(msg, "content", "")
    if isinstance(content, str):
        tokens += count(content, model)
    elif isinstance(content, list):  # 分段内容（多模态 / text parts）
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                tokens += count(part["text"], model)
    if isinstance(msg, dict):
        for key in ("name", "tool_call_id"):
            value = msg.get(key)
            if isinstance(value, str) and value:
                tokens += count(value, model) + 1
    return tokens


def count_messages(messages: list[dict], model: str = "gpt-4o") -> int:
    """整轮对话的 token 估算 = Σ(每条消息) + 回复引导开销"""
    total = sum(count_message(m, model) for m in messages)
    return total + REPLY_PRIMING_TOKENS if messages else 0


def est_zh(text: str) -> int:
    zh = len(_zh.findall(text))
    en = len(_en.findall(text))
    return int(zh / 1.5 + en / 4)


def _cost_candidates(model: str) -> list[str]:
    name = (model or "").strip().lower()
    if not name:
        return []
    cands = [name]
    if "/" in name:  # 兼容 provider/model（如 openai/gpt-4o）
        cands.append(name.rsplit("/", 1)[1])
    return cands


def resolve_cost_model(model: str) -> str:
    """把模型名解析到 COST 表中的计价键（未匹配返回 default）。

    支持带日期/版本后缀（如 gpt-4o-2024-08-06）与 provider/model 前缀：
    先精确匹配，再按最长键做边界前缀匹配（后缀分隔符 - : @ .），
    避免 gpt-4o-mini-2024-07-18 被错配到 gpt-4o 的价格。
    """
    known = sorted((k for k in COST if k != "default"), key=len, reverse=True)
    for cand in _cost_candidates(model):
        if cand in COST and cand != "default":
            return cand
    for cand in _cost_candidates(model):
        for key in known:
            if cand.startswith(key) and len(cand) > len(key) and cand[len(key)] in "-:@.":
                return key
    return "default"


def cost(model: str, input_t: int, output_t: int) -> float:
    key = resolve_cost_model(model)
    in_c, out_c = COST[key]
    return input_t * in_c / 1e6 + output_t * out_c / 1e6
