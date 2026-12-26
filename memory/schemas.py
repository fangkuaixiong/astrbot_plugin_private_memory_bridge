# -*- coding: utf-8 -*-
"""主题记忆的数据结构、常量与候选校验。

模型只能提出候选（dict），由这里统一校验后交给 store 落库；
模型不能返回 SQL，也不能决定 owner / scope。
"""

import re

VALID_SOURCE_TYPES = ("explicit", "observed", "inferred")

SOURCE_TYPE_LABEL = {
    "explicit": "主人明确表达",
    "observed": "多次聊天观察到",
    "inferred": "模型推断（待确认）",
}

# 默认主题分类（与 WebUI「主题记忆」分类一致，顺序即展示顺序）
TOPIC_PRESETS = [
    ("user_profile", "主人资料"),
    ("relationships", "人物关系"),
    ("preferences", "兴趣偏好"),
    ("life_events", "生活经历"),
    ("projects", "工作与项目"),
    ("tech_habits", "技术习惯"),
    ("long_term_plans", "长期计划"),
    ("decisions", "重要决定"),
    ("other", "其他记忆"),
]
TOPIC_NAMES = dict(TOPIC_PRESETS)

VALID_ACTIONS = ("add", "update", "conflict", "ignore")

_KEY_RE = re.compile(r"[^a-z0-9_\-]+")


def normalize_topic_key(raw):
    """稳定主题 ID：小写英文/数字/下划线/连字符，空或非法回退 other。"""
    text = str(raw or "").strip().lower()
    text = _KEY_RE.sub("_", text).strip("_-")
    text = text[:40]
    return text or "other"


def normalize_topic_name(raw, topic_key="other"):
    """主题名称兜底：优先传入的中文名，其次预设名，否则「其他记忆」。"""
    name = str(raw or "").strip()[:40]
    if name:
        return name
    return TOPIC_NAMES.get(str(topic_key or "").strip(), "其他记忆")


def _clamp01(value, default=0.5):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return float(default)
    if num != num:  # NaN
        return float(default)
    return max(0.0, min(1.0, num))


def validate_candidate(item, default_topic_key="other"):
    """校验模型提出的记忆候选，返回规范化 dict；非法直接抛 ValueError。

    字段：
      topic_key      稳定主题 ID
      topic_name     主题中文名
      content        记忆正文（非空）
      source_type    explicit | observed | inferred（null/缺失视为非法）
      importance     0..1
      confidence     0..1
      action         add | update | conflict | ignore（默认 add）
      reason         变更原因（可空）
      source_message_id  可选原始消息 ID
      source_candidate_id  本批待整理候选 ID，用于精确关联来源会话
    """
    if not isinstance(item, dict):
        raise ValueError("candidate must be a dict")

    source_type = str(item.get("source_type") or "").strip().lower()
    if source_type not in VALID_SOURCE_TYPES:
        raise ValueError("Invalid source_type: %r" % (item.get("source_type"),))

    content = " ".join(str(item.get("content") or "").split()).strip()
    if not content:
        raise ValueError("Empty memory content")
    if len(content) > 2000:
        content = content[:2000]

    action = str(item.get("action") or "add").strip().lower()
    if action not in VALID_ACTIONS:
        action = "add"

    topic_key = normalize_topic_key(item.get("topic_key") or default_topic_key)
    topic_name = normalize_topic_name(item.get("topic_name"), topic_key)

    importance = _clamp01(item.get("importance", 0.5), 0.5)
    confidence = _clamp01(item.get("confidence", 0.5), 0.5)
    if source_type == "inferred":
        # 模型推断可信度与重要度不允许给满，避免冒充事实
        confidence = min(confidence, 0.6)
        importance = min(importance, 0.6)

    reason = " ".join(str(item.get("reason") or "").split()).strip()[:200]
    src_msg = item.get("source_message_id")
    try:
        src_msg = int(src_msg) if src_msg is not None else None
    except (TypeError, ValueError):
        src_msg = None

    src_candidate = item.get("source_candidate_id")
    try:
        src_candidate = int(src_candidate) if src_candidate is not None else None
        if src_candidate is not None and src_candidate <= 0:
            src_candidate = None
    except (TypeError, ValueError):
        src_candidate = None

    return {
        "topic_key": topic_key,
        "topic_name": topic_name,
        "content": content,
        "source_type": source_type,
        "importance": importance,
        "confidence": confidence,
        "action": action,
        "reason": reason,
        "source_message_id": src_msg,
        "source_candidate_id": src_candidate,
    }