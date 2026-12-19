"""离线确定性评测（P2）：三档压缩 × 事实保留/压缩比/延迟。

口径声明（重要）：这是**本地确定性代理指标**，不是下游 LLM 任务准确率。
样本为内置构造文本，每条标注必须保留的 key_facts（数字/否定/关键词），
指标 = 压缩后 key_facts 仍逐字出现的比例。它能回归检测「压缩把关键
事实删掉」这类退化，但不能证明下游模型答题质量；真实下游评测需带
API key 在公开集（GSM8K/BBH 等）上跑，不在本模块冒充。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .compressor import compress, compress_to_budget
from .tokenizer import count

# 内置样本：(文本, 必须保留的事实片段)
SAMPLES: list[tuple[str, list[str]]] = [
    ("嗯，那个我想说的是，这个接口的超时时间是 30 秒，绝对不能改成 0，"
     "因为下游还有重试逻辑。希望以上内容对你有所帮助。",
     ["30", "不能", "0"]),
    ("Please note that it is important to note that the budget is 5000 dollars "
     "and we must not exceed it without approval from finance.",
     ["5000", "not"]),
    ("那个，这个功能非常非常好用。订单金额超过 1000 元时必须走人工审核，"
     "不允许自动放行，感谢你的阅读。",
     ["1000", "不允许"]),
    ("I would like to basically say that retries are capped at 3 attempts "
     "and the backoff is 200 milliseconds, never more.",
     ["3", "200", "never"]),
    ("说白了就是，嗯，数据库连接池上限是 50，未做鉴权的接口不能暴露到公网，"
     "欢迎提出宝贵意见。",
     ["50", "未", "不能"]),
    ("In order to make this work, due to the fact that latency must stay "
     "below 120 milliseconds, caching is not optional here.",
     ["120", "not"]),
    ("其实我想说的是，发布窗口是周五 22 点，没有回滚方案就不允许上线。",
     ["22", "没有", "不允许"]),
    ("Um, I just wanted to say that the token limit is 8192 and "
     "truncation without warning is not acceptable.",
     ["8192", "without", "not"]),
]


@dataclass
class TierResult:
    tier: str
    fact_retention: float      # key_facts 保留比例（0-1）
    token_ratio: float         # 压缩后/压缩前 token（越小压得越狠）
    avg_latency_ms: float
    samples: int

    def to_dict(self) -> dict:
        return {
            "tier": self.tier,
            "fact_retention": round(self.fact_retention, 4),
            "token_ratio": round(self.token_ratio, 4),
            "avg_latency_ms": round(self.avg_latency_ms, 3),
            "samples": self.samples,
        }


@dataclass
class EvalReport:
    tiers: list[TierResult] = field(default_factory=list)
    methodology: str = (
        "local deterministic proxy: built-in samples with annotated key facts; "
        "fact_retention = share of key facts still present verbatim after "
        "compression. NOT downstream LLM task accuracy."
    )

    def to_dict(self) -> dict:
        return {"methodology": self.methodology,
                "tiers": [t.to_dict() for t in self.tiers]}


def _run_tier(name: str, fn, samples, model: str) -> TierResult:
    total_facts = kept_facts = 0
    before = after = 0
    start = time.perf_counter()
    for text, facts in samples:
        out = fn(text)
        before += count(text, model)
        after += count(out, model)
        for fact in facts:
            total_facts += 1
            if fact in out:
                kept_facts += 1
    elapsed_ms = (time.perf_counter() - start) * 1000
    return TierResult(
        tier=name,
        fact_retention=kept_facts / total_facts if total_facts else 1.0,
        token_ratio=after / before if before else 1.0,
        avg_latency_ms=elapsed_ms / len(samples) if samples else 0.0,
        samples=len(samples),
    )


def run_evals(samples=None, model: str = "gpt-4o") -> EvalReport:
    """三档：none（原文基线）/ rules（规则压缩）/ budget70（预算 70%）。"""
    data = SAMPLES if samples is None else samples
    tiers = [
        _run_tier("none", lambda t: t, data, model),
        _run_tier("rules", lambda t: compress(t, model=model).compressed, data, model),
        _run_tier(
            "budget70",
            lambda t: compress_to_budget(t, rate=0.7, model=model).compressed,
            data, model,
        ),
    ]
    return EvalReport(tiers=tiers)
