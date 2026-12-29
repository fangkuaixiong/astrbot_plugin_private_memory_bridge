# -*- coding: utf-8 -*-
"""记忆提取 / 单主题重新整理的提示词构造与结果解析（纯函数，不访问 DB）。"""

import json
import re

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
    '  "action": "add"（补充一条不同的新信息）/ "update"（主人明确纠正或更新同一事实）/ '
    '"conflict"（有矛盾但无法判断新旧或是否为同一事实）/ "ignore"（不值得保存）；\n'
    '  "reason": 一句话说明为什么这样归类或为什么算冲突。\n'
    '  "source_candidate_id": 对应聊天片段标注的候选ID（必须原样返回）。\n'
    "硬性要求：\n"
    "1. 不要把推测写成主人明确说过的事实：不确定就用 inferred，且 confidence 不高于 0.6。\n"
    "2. 主人明确说过的话才能标 explicit。\n"
    "3. 没有值得长期保存的信息时，输出 []。\n"
    "4. add 只用于可并存的新事实；不要把新事实误判为对旧事实的替代。\n"
    "5. 只有主人明确表达‘现在改为/之前说错了/已经不再/以后以……为准’等更新或纠正时，才使用 update。\n"
    "6. update 的 content 必须写成更新后的完整当前事实，不要只写补丁；旧版本会由系统单独保留。\n"
    "7. 如果新旧说法看似矛盾，但主人没有明确说明是更新、纠正或替代，使用 conflict，不要擅自覆盖。\n"
    "8. 临时尝试、假设、计划草案与一次性情绪通常不要写成稳定长期事实；不确定时 ignore 或 inferred。\n"
    "9. 只输出 JSON 数组本身，不要解释、不要 markdown 代码块。\n"
    "10. 严格区分说话人：只有 [user] 片段能作为主人事实、经历、偏好或承诺的依据；"
    "[assistant] 只是对话上下文，不能把助手的自述、推测、示例、安慰或承诺记成主人的事实。"
    "如果一条候选无法在 [user] 片段中找到直接依据，使用 inferred 或 ignore。\n"
)


_NOISE_BLOCK_RE = re.compile(
    r"<\s*(system_reminder|private_memory_topics|private_memory_facts|private_memory_episodes|"
    r"tool_call|tool_result|tool_response)\b[^>]*>.*?<\s*/\s*\1\s*>",
    re.I | re.S,
)
_NOISE_UNCLOSED_RE = re.compile(
    r"<\s*(system_reminder|private_memory_topics|private_memory_facts|private_memory_episodes|"
    r"tool_call|tool_result|tool_response)\b[^>]*>.*$",
    re.I | re.S,
)
_CRON_CONTEXT_RE = re.compile(r"^\s*#\s*CRON JOB CONTEXT\b.*$", re.I | re.M)


def strip_memory_noise(text):
    """整理前剔除 AstrBot 系统提示、插件注入和工具调用包装，只留真实对话文本。

    原始聊天库保持原样；这里只影响写入长期记忆候选的内容，避免把系统元数据、
    定时任务提示或工具中间过程当成用户/角色事实。
    """
    raw = str(text or "")
    cleaned = _NOISE_BLOCK_RE.sub(" ", raw)
    cleaned = _NOISE_UNCLOSED_RE.sub(" ", cleaned)
    cleaned = _CRON_CONTEXT_RE.sub(" ", cleaned)
    cleaned = re.sub(r"<\s*/?\s*(?:system_reminder|tool_call|tool_result|tool_response)\s*>", " ", cleaned, flags=re.I)
    return " ".join(cleaned.split()).strip()


def build_extract_prompt(turns, existing_topics=None):
    """turns: [(role, text) 或 (role, text, candidate_id)]；主题列表包含完整正文摘要。"""
    lines = ["【已有主题摘要（用于判断 add 还是 conflict）】"]
    if existing_topics:
        for t in existing_topics[:40]:
            lines.append("- %s(%s)：%s" % (
                str(t.get("topic_name") or ""), str(t.get("topic_key") or ""),
                str(t.get("content") or t.get("summary") or "")[:360],
            ))
    else:
        lines.append("（暂无）")
    lines.append("")
    lines.append("【待整理聊天片段】")
    for turn in turns:
        if len(turn) >= 3:
            role, text, candidate_id = turn[0], turn[1], turn[2]
        else:
            role, text = turn[0], turn[1]
            candidate_id = "未知"
        who = "主人" if role == "user" else "助手"
        lines.append("[%s] %s：%s" % (candidate_id, who, str(text or "")[:600]))
    lines.append("")
    lines.append("每条记忆都必须返回它依据的候选ID；如果综合多个候选，source_candidate_id 选择最直接支持该事实的一条。")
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
    """单主题重新整理：把当前内容、历史版本与来源片段交给模型，输出合并后的原子条目。"""
    parts = [
        "请根据下面同一个主题的「当前记忆」「历史版本摘要」「原始聊天摘录」重新整理这个主题的长期记忆。",
        "要求：保留仍然有效的信息；合并重复内容；把被新信息取代的旧内容精简为「历史：…」一句或删除；",
        "每条原子记忆只写一个独立、完整、可单独确认或修改的事实，不要把多个事实挤进同一条，最多 30 条。",
        "只输出 JSON 对象：{\"items\": [\"原子事实1\", \"原子事实2\"], \"summary\": \"一句话摘要\", "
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
    """解析单主题整理结果；支持 items 数组，也兼容旧版只返回 content 的模型输出。"""
    data = _find_json_object(raw)
    if not data:
        return None
    items = []
    raw_items = data.get("items")
    if isinstance(raw_items, list):
        for value in raw_items:
            line = " ".join(str(value or "").split()).strip()
            if line and line not in items:
                items.append(line[:500])
    if not items:
        raw_content = str(data.get("content") or "")
        lines = [" ".join(x.split()).strip() for x in raw_content.splitlines() if x.strip()]
        lines = [x for x in lines if x]
        if len(lines) > 1:
            items = [x[:500] for x in lines]
        elif lines:
            items = [lines[0][:4000]]
    items = items[:30]
    content = "\n".join(items).strip()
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
        "items": items,
        "summary": summary,
        "importance": clamp(data.get("importance"), None),
        "confidence": clamp(data.get("confidence"), None),
    }