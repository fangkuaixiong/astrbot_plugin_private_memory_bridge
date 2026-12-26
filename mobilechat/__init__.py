# -*- coding: utf-8 -*-
"""心意连（MemoryChat）AstrBot 原生平台适配器。

在 AstrBot 后台「机器人」页显示为可配置的 `memorychat` 平台适配器，
让 MemoryChat Android App 通过 Gateway 直接与 AstrBot 对话，
并天然经过记忆心的跨会话私聊历史 / 长期记忆注入。
"""
from .adapter import (  # noqa: F401
    MemoryChatPlatformAdapter,
    MOBILECHAT_ADAPTER_TYPE,
    MOBILECHAT_DEFAULT_CONFIG,
    MOBILECHAT_CONFIG_METADATA,
    get_active_memorychat_adapter,
)
