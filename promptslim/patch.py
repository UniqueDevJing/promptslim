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
_original_responses_create = None
_original_async_responses_create = None
_patched = False

# 静态前缀角色：永不压缩，保证缓存前缀字节稳定
_STATIC_ROLES = {"system", "developer"}


# content-parts 中可压缩的文本 part 类型（其余如 image_url 原样透传）
_TEXT_PART_TYPES = {"text", "input_text", "output_text"}


def _compress_text(content: str, *, role: str, model: str, aggressive: bool) -> str:
    from .compressor import compact_tool_json, looks_like_code, strip_text

    if not content.strip() or role in _STATIC_ROLES:
        return content
    if role == "tool":
        return compact_tool_json(content, lossless=not aggressive, model=model)
    if looks_like_code(content):
        return content
    return strip_text(content, model=model)


def _compress_content_parts(parts, *, role: str, model: str, aggressive: bool):
    """压缩 content-parts 里的文本 part，结构/顺序/非文本 part 原样保留。"""
    out = []
    for part in parts:
        if (
            isinstance(part, dict)
            and part.get("type") in _TEXT_PART_TYPES
            and isinstance(part.get("text"), str)
        ):
            out.append({
                **part,
                "text": _compress_text(
                    part["text"], role=role, model=model, aggressive=aggressive
                ),
            })
        else:
            out.append(part)
    return out


def _compress_messages(messages, *, model: str, aggressive: bool):
    compressed = []
    for msg in messages:
        if not isinstance(msg, dict):
            compressed.append(msg)
            continue
        content = msg.get("content", "")
        role = msg.get("role", "")
        if role in _STATIC_ROLES:
            compressed.append(msg)
        elif isinstance(content, str):
            compressed.append({
                **msg,
                "content": _compress_text(
                    content, role=role, model=model, aggressive=aggressive
                ),
            })
        elif isinstance(content, list):
            compressed.append({
                **msg,
                "content": _compress_content_parts(
                    content, role=role, model=model, aggressive=aggressive
                ),
            })
        else:
            compressed.append(msg)
    return compressed


def _compress_responses_input(value, *, model: str, aggressive: bool):
    """Responses API input：str / 消息列表 / function_call_output 项。

    instructions 是静态前缀，由调用方保证不压缩（不在此处理）。
    function_call_output 的 output 按 tool 角色走 compact_tool_json。
    """
    if isinstance(value, str):
        return _compress_text(value, role="user", model=model, aggressive=aggressive)
    if not isinstance(value, list):
        return value
    out = []
    for item in value:
        if not isinstance(item, dict):
            out.append(item)
            continue
        if item.get("type") == "function_call_output":
            output = item.get("output", "")
            if isinstance(output, str):
                out.append({
                    **item,
                    "output": _compress_text(
                        output, role="tool", model=model, aggressive=aggressive
                    ),
                })
            elif isinstance(output, list):
                out.append({
                    **item,
                    "output": _compress_content_parts(
                        output, role="tool", model=model, aggressive=aggressive
                    ),
                })
            else:
                out.append(item)
        elif "role" in item or "content" in item:
            out.append(_compress_messages([item], model=model, aggressive=aggressive)[0])
        else:
            out.append(item)
    return out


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


def _rewrite_responses_call(args, kwargs, *, aggressive: bool):
    """Responses API：压缩 input，instructions（静态前缀）不压缩。"""
    args = list(args)
    model = kwargs.get("model")
    if model is None and len(args) >= 2 and isinstance(args[1], str):
        model = args[1]
    model = model if isinstance(model, str) and model else "gpt-4o"
    if "input" in kwargs:
        kwargs = {
            **kwargs,
            "input": _compress_responses_input(
                kwargs["input"], model=model, aggressive=aggressive
            ),
        }
    elif args and isinstance(args[0], (str, list)):
        args[0] = _compress_responses_input(args[0], model=model, aggressive=aggressive)
    return tuple(args), kwargs


def patch_openai(aggressive: bool = False):
    """安装 monkey-patch：自动压缩所有 OpenAI SDK 发出的消息

    import promptslim
    promptslim.patch_openai()

    # 之后所有调用自动压缩
    client = OpenAI()
    client.chat.completions.create(model="gpt-4o", messages=[...])

    同时 patch Chat Completions 与 Responses API（input 压缩、
    instructions 静态前缀不压缩）；content-parts 的文本 part 也会压缩，
    非文本 part 原样透传。
    aggressive=False（默认）：tool 消息走 compact_tool_json 无损模式；
    aggressive=True：tool 消息走有损模式（删空字段/空元素），仅在确认
    空值无语义时启用。system/developer 永不压缩；user/tool 确定性压缩，
    同一 messages 每轮产出相同字节，不破坏前缀缓存。

    注意：0.4.1 及更早版本的 unpatch_openai() 是空操作（缺少 global 声明），
    卸载无效。升级前请不要在生产 prompt 上启用 patch_openai()。
    openai 未安装时抛 ImportError，不会静默假装安装成功。
    """
    global _patched, _original_create, _original_async_create
    global _original_responses_create, _original_async_responses_create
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

    # Responses API（旧版 SDK 无此资源时跳过，不影响 Chat Completions patch）
    try:
        from openai.resources.responses import AsyncResponses, Responses
    except ImportError:
        Responses = AsyncResponses = None
    if Responses is not None:
        _original_responses_create = Responses.create
        _original_async_responses_create = AsyncResponses.create

        @functools.wraps(_original_responses_create)
        def _patched_responses_create(self, *args, **kwargs):
            args, kwargs = _rewrite_responses_call(args, kwargs, aggressive=aggressive)
            return _original_responses_create(self, *args, **kwargs)

        @functools.wraps(_original_async_responses_create)
        async def _patched_async_responses_create(self, *args, **kwargs):
            args, kwargs = _rewrite_responses_call(args, kwargs, aggressive=aggressive)
            return await _original_async_responses_create(self, *args, **kwargs)

        Responses.create = _patched_responses_create
        AsyncResponses.create = _patched_async_responses_create

    _patched = True
    logger.info("PromptSlim patch 已安装 — OpenAI SDK 调用将自动压缩")


def unpatch_openai():
    """卸载 monkey-patch，恢复原始行为"""
    global _patched, _original_create, _original_async_create
    global _original_responses_create, _original_async_responses_create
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

    try:
        from openai.resources.responses import AsyncResponses, Responses
    except ImportError:
        Responses = AsyncResponses = None
    if Responses is not None and _original_responses_create:
        Responses.create = _original_responses_create
    if AsyncResponses is not None and _original_async_responses_create:
        AsyncResponses.create = _original_async_responses_create

    _original_create = None
    _original_async_create = None
    _original_responses_create = None
    _original_async_responses_create = None
    _patched = False
    logger.info("PromptSlim patch 已卸载")
