"""Anthropic Prompt Caching 分析（累计前缀口径）

官方缓存按累计前缀命中：层级顺序 tools → system → messages，断点标在
某个块末尾时，缓存的是从开头到该块的全部内容；前缀中任一字节变化
（包括易变的时间戳/UUID）都会使该断点之后的缓存全部失效。因此本模块
按累计 token 评估，而不是逐条消息独立判断"够不够长"。

最小可缓存长度与倍率是公开价目口径的近似表，模型更新后可能变化；
可用 min_cache_tokens 覆盖。估算只用于断点规划，不代替账单对账。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .tokenizer import cost, count, count_message

CACHE_WRITE_MULT = 1.25  # 5m TTL 写入倍率（兼容旧常量）
CACHE_READ_MULT = 0.10
CACHE_TTL = 300
MIN_CACHE_TOKENS = 1024
MAX_BREAKPOINTS = 4

# TTL 档位: 写入倍率 / 秒数
TTL_TIERS = {
    "5m": {"write_mult": 1.25, "seconds": 300},
    "1h": {"write_mult": 2.0, "seconds": 3600},
}

# 模型最小可缓存前缀 token（前缀匹配，长键优先；未知模型用默认值）
MIN_CACHE_TOKENS_BY_MODEL = {
    "claude-opus-4": 4096,
    "claude-sonnet-4": 2048,
    "claude-haiku-4": 2048,
    "claude-3-5-haiku": 2048,
    "claude-3-haiku": 2048,
    "claude": 1024,
}

# 易变内容：出现在前缀里会让每轮请求字节不同，缓存永远命不中
_VOLATILE_PATTERNS = [
    ("uuid", re.compile(
        r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
    )),
    ("iso_datetime", re.compile(
        r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:?\d{2})?\b"
    )),
    ("date", re.compile(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b|\b\d{4}年\d{1,2}月\d{1,2}日\b")),
    ("unix_timestamp", re.compile(r"\b1[6-9]\d{8}(\d{3})?\b")),
    ("current_time_phrase", re.compile(
        r"current (date|time)|today'?s date|当前(日期|时间)|今天是|现在是",
        re.IGNORECASE,
    )),
]


def min_cache_tokens_for(model: str) -> int:
    for prefix in sorted(MIN_CACHE_TOKENS_BY_MODEL, key=len, reverse=True):
        if model.startswith(prefix):
            return MIN_CACHE_TOKENS_BY_MODEL[prefix]
    return MIN_CACHE_TOKENS


def detect_volatile(text: str) -> list[str]:
    """返回命中的易变内容类别（如 uuid/iso_datetime），无命中返回 []。"""
    if not text:
        return []
    return [name for name, pattern in _VOLATILE_PATTERNS if pattern.search(text)]


@dataclass
class CacheReport:
    model: str
    total_tokens: int
    cacheable_tokens: int
    blocks: list[dict]
    breakpoints: int
    ttl: str = "5m"
    min_cache_tokens: int = MIN_CACHE_TOKENS
    suggested_breakpoints: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def write_mult(self) -> float:
        return TTL_TIERS[self.ttl]["write_mult"]

    @property
    def ttl_seconds(self) -> int:
        return TTL_TIERS[self.ttl]["seconds"]

    @property
    def cacheable_pct(self) -> float:
        if self.total_tokens == 0:
            return 0.0
        return round(self.cacheable_tokens / self.total_tokens * 100, 1)

    @property
    def cost_without_cache(self) -> float:
        return cost(self.model, self.total_tokens, 0)

    @property
    def cost_first_call(self) -> float:
        uncacheable = self.total_tokens - self.cacheable_tokens
        return cost(self.model, int(self.cacheable_tokens * self.write_mult), 0) + \
               cost(self.model, uncacheable, 0)

    @property
    def cost_cached_call(self) -> float:
        uncacheable = self.total_tokens - self.cacheable_tokens
        return cost(self.model, int(self.cacheable_tokens * CACHE_READ_MULT), 0) + \
               cost(self.model, uncacheable, 0)

    @property
    def savings_per_call(self) -> float:
        return round(self.cost_without_cache - self.cost_cached_call, 6)

    @property
    def savings_pct(self) -> float:
        if self.cost_without_cache == 0:
            return 0.0
        return round(self.savings_per_call / self.cost_without_cache * 100, 1)

    def savings_n_calls(self, n: int) -> float:
        if n <= 1:
            return 0.0
        total_without = self.cost_without_cache * n
        total_with = self.cost_first_call + self.cost_cached_call * (n - 1)
        return round(total_without - total_with, 6)

    def to_dict(self) -> dict:
        return {
            "model": self.model,
            "total_tokens": self.total_tokens,
            "cacheable_tokens": self.cacheable_tokens,
            "cacheable_pct": self.cacheable_pct,
            "blocks": len(self.blocks),
            "breakpoints": self.breakpoints,
            "suggested_breakpoints": self.suggested_breakpoints,
            "warnings": self.warnings,
            "min_cache_tokens": self.min_cache_tokens,
            "ttl": self.ttl,
            "cost_without_cache_usd": round(self.cost_without_cache, 6),
            "cost_first_call_usd": round(self.cost_first_call, 6),
            "cost_cached_call_usd": round(self.cost_cached_call, 6),
            "savings_per_call_usd": round(self.savings_per_call, 6),
            "savings_pct": self.savings_pct,
            "ttl_seconds": self.ttl_seconds,
        }


def _block_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts)
    return ""


def analyze(
    messages: list[dict],
    model: str = "claude-opus-4-7",
    tools: list[dict] | None = None,
    ttl: str = "5m",
    min_cache_tokens: int | None = None,
) -> CacheReport:
    """按 tools → system → messages 累计前缀评估可缓存量并建议断点。

    - tools/system 视为静态层，messages 中除最后一条外视为历史层；
      最后一条通常是本轮新输入，不建议在其后设断点。
    - 累计前缀达到模型最小长度、且前缀内无易变内容的块尾是断点候选；
      最多建议 MAX_BREAKPOINTS 个：tools 尾、system 尾、历史中段、
      历史尾（去重后按位置排序）。
    - cacheable_tokens = 最后一个建议断点处的累计 token。
    """
    if ttl not in TTL_TIERS:
        raise ValueError(f"ttl 必须是 {sorted(TTL_TIERS)} 之一，收到 {ttl!r}")
    min_tokens = min_cache_tokens if min_cache_tokens is not None else min_cache_tokens_for(model)

    raw_blocks: list[dict] = []
    if tools:
        tools_text = json.dumps(tools, ensure_ascii=False, sort_keys=True)
        raw_blocks.append({
            "kind": "tools", "role": "tools", "index": -1,
            "tokens": count(tools_text, model), "text": tools_text,
        })
    system_msgs = [m for m in messages if isinstance(m, dict) and m.get("role") == "system"]
    other_msgs = [m for m in messages if not (isinstance(m, dict) and m.get("role") == "system")]
    for msg in system_msgs:
        raw_blocks.append({
            "kind": "system", "role": "system", "index": messages.index(msg),
            "tokens": count_message(msg, model), "text": _block_text(msg.get("content")),
        })
    for i, msg in enumerate(other_msgs):
        if not isinstance(msg, dict):
            continue
        raw_blocks.append({
            "kind": "message", "role": msg.get("role", "user"), "index": i,
            "tokens": count_message(msg, model), "text": _block_text(msg.get("content")),
        })

    blocks: list[dict] = []
    warnings: list[str] = []
    cumulative = 0
    volatile_prefix = False
    for pos, raw in enumerate(raw_blocks):
        cumulative += raw["tokens"]
        volatile = detect_volatile(raw["text"])
        if volatile and not volatile_prefix:
            warnings.append(
                f"第 {pos} 块（{raw['kind']}）含易变内容 {volatile}："
                "其后所有断点的缓存都会因前缀字节变化失效，"
                "建议把易变内容移到最后一条消息"
            )
        volatile_prefix = volatile_prefix or bool(volatile)
        is_last = pos == len(raw_blocks) - 1
        blocks.append({
            "position": pos,
            "kind": raw["kind"],
            "role": raw["role"],
            "index": raw["index"],
            "tokens": raw["tokens"],
            "cumulative_tokens": cumulative,
            "volatile": volatile,
            "prefix_volatile": volatile_prefix,
            "breakpoint_candidate": (
                not is_last and not volatile_prefix and cumulative >= min_tokens
            ),
        })

    candidates = [b for b in blocks if b["breakpoint_candidate"]]
    suggested: list[dict] = []
    if candidates:
        picks: list[dict] = []
        for kind in ("tools", "system"):
            hit = [b for b in candidates if b["kind"] == kind]
            if hit:
                picks.append(hit[-1])
        picks.append(candidates[-1])  # 历史尾：缓存量最大
        if len(candidates) > 2:
            picks.append(candidates[len(candidates) // 2])  # 中段：历史增长时保底命中
        seen_pos = set()
        for block in sorted(picks, key=lambda b: b["position"]):
            if block["position"] in seen_pos or len(suggested) >= MAX_BREAKPOINTS:
                continue
            seen_pos.add(block["position"])
            suggested.append({
                "position": block["position"],
                "kind": block["kind"],
                "role": block["role"],
                "cumulative_tokens": block["cumulative_tokens"],
            })

    total = cumulative
    cacheable = suggested[-1]["cumulative_tokens"] if suggested else 0
    if total > 0 and not suggested and not warnings:
        warnings.append(
            f"累计前缀未达到模型 {model} 的最小可缓存长度 {min_tokens} token，"
            "或可缓存部分只在最后一条消息内"
        )
    return CacheReport(
        model=model,
        total_tokens=total,
        cacheable_tokens=cacheable,
        blocks=blocks,
        breakpoints=len(suggested),
        ttl=ttl,
        min_cache_tokens=min_tokens,
        suggested_breakpoints=suggested,
        warnings=warnings,
    )
