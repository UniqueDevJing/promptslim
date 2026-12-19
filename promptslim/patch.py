"""OpenAI SDK monkey-patch — 一行代码自动压缩所有 prompt

缓存确定性（cache-safe）：压缩是纯函数式的确定性变换——同一 messages 输入
每轮产出逐字节相同的输出，因此历史消息每轮重压不会破坏 Prompt/KV Cache
前缀稳定性；system/developer 静态前缀则完全不压缩。反之只压最新块会让
客户端保存的原文历史与首轮发送字节不一致，更伤缓存，故不采用。
"""

from __future__ import annotations

import functools
import logging

logger = logging.getLogger(__name__)

_original_create = None
_original_async_create = None
_patched = False

# 静态前缀角色：永不压缩，保证缓存前缀字节稳定
_STATIC_ROLES = {"system", "developer"}


def _compress_messages(messages, *, model: str, aggressive: bool):
    from .compressor import compact_tool_json, looks_like_code, strip_text

    compressed = []
    for msg in messages:
        if not isinstance(msg, dict):
            compressed.append(msg)
            continue
        content = msg.get("content", "")
        role = msg.get("role", "")
        # content-parts（list）等非字符串内容原样透传，不破坏结构
        if not isinstance(content, str) or not content.strip() or role in _STATIC_ROLES:
            compressed.append(msg)
        elif role == "tool":
            compressed.append(
                {
                    **msg,
                    "content": compact_tool_json(
                        content, lossless=not aggressive, model=model
                    ),
                }
            )
        elif not looks_like_code(content):
            compressed.append({**msg, "content": strip_text(content, model=model)})
        else:
            compressed.append(msg)
    return compressed


def _rewrite_call(args, kwargs, *, aggressive: bool):
    """处理 messages/model 的 kwargs 与位置参数两种传法（现行 SDK 为 keyword-only）。"""
    args = list(args)
    model = kwargs.get("model")
    if model is None and len(args) >= 2 and isinstance(args[1], str):
        model = args[1]
    model = model if isinstance(model, str) and model else "gpt-4o"
    if "messages" in kwargs:
        kwargs = {
            **kwargs,
            "messages": _compress_messages(
                kwargs["messages"], model=model, aggressive=aggressive
            ),
        }
    elif args and isinstance(args[0], (list, tuple)):
        args[0] = _compress_messages(args[0], model=model, aggressive=aggressive)
    return tuple(args), kwargs


def patch_openai(aggressive: bool = False):
    """安装 monkey-patch：自动压缩所有 OpenAI SDK 发出的消息

    import promptslim
    promptslim.patch_openai()

    # 之后所有调用自动压缩
    client = OpenAI()
    client.chat.completions.create(model="gpt-4o", messages=[...])

    aggressive=False（默认）：tool 消息走 compact_tool_json 无损模式；
    aggressive=True：tool 消息走有损模式（删空字段/空元素），仅在确认
    空值无语义时启用。system/developer 永不压缩；user/tool 确定性压缩，
    同一 messages 每轮产出相同字节，不破坏前缀缓存。

    注意：0.4.1 及更早版本的 unpatch_openai() 是空操作（缺少 global 声明），
    卸载无效。升级前请不要在生产 prompt 上启用 patch_openai()。
    openai 未安装时抛 ImportError，不会静默假装安装成功。
    """
    global _patched, _original_create, _original_async_create
    if _patched:
        return

    try:
        from openai.resources.chat.completions import AsyncCompletions, Completions
    except ImportError as exc:
        raise ImportError(
            "patch_openai 需要 openai SDK，请先安装：pip install openai"
        ) from exc

    _original_create = Completions.create
    _original_async_create = AsyncCompletions.create

    @functools.wraps(_original_create)
    def _patched_create(self, *args, **kwargs):
        args, kwargs = _rewrite_call(args, kwargs, aggressive=aggressive)
        return _original_create(self, *args, **kwargs)

    @functools.wraps(_original_async_create)
    async def _patched_async_create(self, *args, **kwargs):
        args, kwargs = _rewrite_call(args, kwargs, aggressive=aggressive)
        return await _original_async_create(self, *args, **kwargs)

    Completions.create = _patched_create
    AsyncCompletions.create = _patched_async_create
    _patched = True
    logger.info("PromptSlim patch 已安装 — OpenAI SDK 调用将自动压缩")


def unpatch_openai():
    """卸载 monkey-patch，恢复原始行为"""
    global _patched, _original_create, _original_async_create
    if not _patched:
        return

    try:
        from openai.resources.chat.completions import AsyncCompletions, Completions
    except ImportError:
        Completions = AsyncCompletions = None

    if Completions is not None and _original_create:
        Completions.create = _original_create
    if AsyncCompletions is not None and _original_async_create:
        AsyncCompletions.create = _original_async_create

    _original_create = None
    _original_async_create = None
    _patched = False
    logger.info("PromptSlim patch 已卸载")
