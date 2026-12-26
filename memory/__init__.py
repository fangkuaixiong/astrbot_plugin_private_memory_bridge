# -*- coding: utf-8 -*-
"""记忆心 v1.6.30 长期记忆子包。

四层结构：
- 原始聊天记忆 raw memory：沿用原有 messages / conversation_events（不改写）。
- 主题长期记忆 topic memory：memory_topics + memory_sources + memory_revisions。
- 记忆索引与关系：FTS5 全文索引（不可用时回退 instr 扫描）+ memory_relations。
- 当前工作记忆 working memory：memory_working。

对外只暴露 MemoryManager 与少量工具函数；所有 DB 操作都是同步 sqlite3，
由调用方（main.py）放到线程池执行，不阻塞事件循环。
"""

from .schemas import (  # noqa: F401
    VALID_SOURCE_TYPES,
    SOURCE_TYPE_LABEL,
    TOPIC_PRESETS,
    TOPIC_NAMES,
    normalize_topic_key,
    normalize_topic_name,
    validate_candidate,
)
from .manager import MemoryManager  # noqa: F401