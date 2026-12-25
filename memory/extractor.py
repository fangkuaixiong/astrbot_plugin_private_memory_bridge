# -*- coding: utf-8 -*-
"""记忆提取 / 单主题重新整理的提示词构造与结果解析（纯函数，不访问 DB）。"""

import json

from .schemas import TOPIC_PRESETS, VALID_SOURCE_TYPES, validate_candidate

_TOPIC_LIST_TEXT = "、".join("%s(%s)" % (name, key) for key, name in TOPIC_PRESETS)

_EXTRACT_SYSTEM_RULES = (
    "你是长期记忆整理器。只从下面的聊天片段里提取「对未来对话长期有用」的信息，"
    "不要提取寒暄、临时情绪、一次性的询问。\n"
    "输出必须是 JSON 数组，每个元素字段：\n"
    '  "topic_key": 从这些主题键里选一个或自定义英文小写下划线键：' + _TOPIC_LIST_TEXT + '；\n'
    '  "topic_name": 对应中文主题名；\n'
    '  "content": 一条简明、可长期使用的记忆正文（用第三人称「主人」表述，不超过80字）；\n'
    '  "source_type": 只能是 "explicit"（主人明确说出）/ "observed"（多次聊天可观察到）/ "inferred"（你推测的，不确定）；\n'
    '  "importance": 0~1 小数，越长期重要越高；\n'
    '  "confidence": 0~1 小数；\n'
    '  "action": "add"（新信息）/ "conflict"（与已有记忆可能矛盾，需要确认）；\n'
    '  "reason": 一句话说明为什么这样归类或为什么算冲突。\n'
    "硬性要求：\n"
    "1. 不要把推测写成主人明确说过的事实：不确定就用 inferred，且 confidence 不高于 0.6。\n"
    "2. 主人明确说过的话才能标 explicit。\n"
    "3. 没有值得长期保存的信息时，输出 []。\n"
    "4. 只输出 JSON 数组本身，不要解释、不要 markdown 代码块。\n"
)


def build_extract_prompt(turns, existing_topics=None):
    """turns: [(role, text), ...]；existing_topics: [{topic_key, topic_name, summary}]"""
    lines = ["【已有主题摘要（用于判断 add 还是 conflict）】"]
    if existing_topics:
        for t in existing_topics[:40]:
            lines.append("- %s(%s)：%s" % (
                str(t.get("topic_name") or ""), str(t.get("topic_key") or ""),
                str(t.get("summary") or "")[:120],
            ))
    else:
        lines.append("（暂无）")
    lines.append("")
    lines.append("【待整理聊天片段】")
    for role, text in turns:
        who = "主人" if role == "user" else "助手"
        lines.append("%s：%s" % (who, str(text or "")[:600]))
    return _EXTRACT_SYSTEM_RULES + "\n" + "\n".join(lines)


def _find_json_array(raw):
    text = str(raw or "").strip()
    if not text:
        return None
    # 去掉 markdown 代码块包裹
    if text.startswith("```"):
        text = text.strip("`")
        nl = text.find("\n")
        if nl >= 0:
            text = text[nl + 1:]
    start = text.find("[")
    if start < 0:
        return None
    decoder = json.JSONDecoder()
    try:
        data, _end = decoder.raw_decode(text[start:])
    except Exception:
        return None
    return data if isinstance(data, list) else None


def parse_extract_result(raw, max_items=16):
    """解析模型返回的候选数组，逐条校验；非法条目丢弃而不是整批失败。

    返回 (valid_items, invalid_count)。
    """
    arr = _find_json_array(raw)
    if arr is None:
        return [], 1
    valid = []
    invalid = 0
    for item in arr[:max_items]:
        try:
            valid.append(validate_candidate(item))
        except Exception:
            invalid += 1
    return valid, invalid


def build_reorganize_prompt(topic, source_excerpts=None):
    """单主题重新整理：把当前内容、历史版本与来源片段交给模型，输出合并后的正文。"""
    parts = [
        "请根据下面同一个主题的「当前记忆」「历史版本摘要」「原始聊天摘录」重新整理这个主题的长期记忆。",
        "要求：保留仍然有效的信息；合并重复内容；把被新信息取代的旧内容精简为「历史：…」一句或删除；",
        "只输出 JSON 对象：{\"content\": \"整理后的正文\", \"summary\": \"一句话摘要\", "
        "\"importance\": 0到1小数, \"confidence\": 0到1小数}，不要 markdown 代码块。",
        "",
        "【主题】%s（%s）" % (str(topic.get("topic_name") or ""), str(topic.get("topic_key") or "")),
        "【当前记忆】",
        str(topic.get("content") or ""),
        "【历史版本摘要】",
    ]
    old_contents = list(topic.get("_old_contents") or [])[:10]
    if old_contents:
        for item in old_contents:
            parts.append("- " + str(item)[:200])
    else:
        parts.append("（无）")
    parts.append("【原始聊天摘录】")
    if source_excerpts:
        for ex in source_excerpts[:20]:
            parts.append("- " + str(ex)[:300])
    else:
        parts.append("（无来源摘录，仅基于当前记忆整理）")
    return "\n".join(parts)


def _find_json_object(raw):
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        nl = text.find("\n")
        if nl >= 0:
            text = text[nl + 1:]
    start = text.find("{")
    if start < 0:
        return None
    try:
        data, _end = json.JSONDecoder().raw_decode(text[start:])
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def parse_reorganize_result(raw):
    """解析单主题整理结果；失败返回 None。"""
    data = _find_json_object(raw)
    if not data:
        return None
    content = " ".join(str(data.get("content") or "").split()).strip()
    if not content:
        return None

    def clamp(v, d):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return d
        return max(0.0, min(1.0, f))

    summary = " ".join(str(data.get("summary") or "").split()).strip()[:120]
    return {
        "content": content[:4000],
        "summary": summary,
        "importance": clamp(data.get("importance"), None),
        "confidence": clamp(data.get("confidence"), None),
    }