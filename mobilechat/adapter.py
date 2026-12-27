# -*- coding: utf-8 -*-
"""心意连 · AstrBot Platform adapter (`memorychat`)."""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

from astrbot.api import logger

try:
    from astrbot.api.message_components import Image as _Image, Plain as _Plain
    from astrbot.api.platform import (
        AstrBotMessage,
        AstrMessageEvent,
        MessageMember,
        MessageType,
        Platform,
        PlatformMetadata,
        register_platform_adapter,
    )
    from astrbot.core.message.message_event_result import MessageChain
    from astrbot.core.platform.platform import PlatformStatus
    from astrbot.core.platform.register import platform_cls_map
    _HAS_ASTRBOT = True
except ImportError:  # pragma: no cover - isolated local tests
    _HAS_ASTRBOT = False
    platform_cls_map = {}
    MessageChain = None
    _Plain = None
    _Image = None

    class PlatformStatus:
        PENDING = "pending"
        RUNNING = "running"
        ERROR = "error"
        STOPPED = "stopped"

    class MessageType:
        FRIEND_MESSAGE = "FriendMessage"
        GROUP_MESSAGE = "GroupMessage"

    class MessageMember:
        def __init__(self, user_id: str, nickname: str = "") -> None:
            self.user_id = user_id
            self.nickname = nickname

    class AstrBotMessage:
        def __init__(self) -> None:
            self.type = ""
            self.self_id = ""
            self.session_id = ""
            self.message_id = ""
            self.sender = None
            self.message = []
            self.message_str = ""
            self.raw_message = None
            self.timestamp = 0

    class PlatformMetadata:
        def __init__(self, **kwargs: Any) -> None:
            for k, v in kwargs.items():
                setattr(self, k, v)

    class AstrMessageEvent:
        def __init__(self, message_str, message_obj, platform_meta, session_id):
            self.message_str = message_str
            self.message_obj = message_obj
            self.platform_meta = platform_meta
            self.session_id = session_id
            self.session = type("_Session", (), {"session_id": session_id, "platform_id": platform_meta.id})()
            self.unified_msg_origin = f"{platform_meta.id}:FriendMessage:{session_id}"
            self._has_send_oper = False

        async def send(self, message):
            self._has_send_oper = True

        async def send_streaming(self, generator, use_fallback=False):
            self._has_send_oper = True

    class Platform:
        def __init__(self, config, event_queue):
            self.config = config
            self._event_queue = event_queue
            self._status = PlatformStatus.PENDING

        @property
        def status(self):
            return self._status

        @status.setter
        def status(self, value):
            self._status = value

        def commit_event(self, event):
            self._event_queue.put_nowait(event)

    def register_platform_adapter(*_args, **_kwargs):
        def _decorator(cls):
            return cls
        return _decorator


MOBILECHAT_ADAPTER_TYPE = "memorychat"
MOBILECHAT_DEFAULT_CONFIG: dict[str, Any] = {
    "id": "memorychat_main",
    "type": "memorychat",
    "enable": True,
    "access_token": "",
    "display_name": "心意连",
}
MOBILECHAT_CONFIG_METADATA: dict[str, Any] = {
    "access_token": {
        "description": "心意连访问令牌",
        "hint": "由 Gateway 转发前使用；远程 API 必须在记忆心插件设置中配置独立访问令牌。",
        "type": "string",
        "default": "",
    },
    "display_name": {
        "description": "适配器显示名称",
        "hint": "在 AstrBot 后台「机器人」页显示的名称。",
        "type": "string",
        "default": "心意连",
    },
}

class MemoryChatEvent(AstrMessageEvent):
    """把模型输出回收到心意连适配器，供 Gateway 长轮询取回。"""

    def __init__(
        self,
        message_str: str,
        message_obj: Any,
        platform_meta: Any,
        session_id: str,
        *,
        adapter: "MemoryChatPlatformAdapter",
    ) -> None:
        super().__init__(message_str, message_obj, platform_meta, session_id)
        self.adapter = adapter

    async def send(self, message: Any) -> None:
        if message is not None and getattr(message, "chain", None):
            await self.adapter.send_by_session(
                self.session, message,
                request_id=getattr(self, "_memorychat_request_id", ""),
            )
        await super().send(message)

    async def send_streaming(self, generator: Any, use_fallback: bool = False) -> None:
        # AstrBot may consume the generator in its base implementation. Buffer once
        # and replay it so both our reply collector and AstrBot see the same chunks.
        buffered: list[Any] = []
        parts: list[str] = []
        async for chunk in generator:
            buffered.append(chunk)
            for comp in getattr(chunk, "chain", ()) or ():
                if hasattr(comp, "text"):
                    parts.append(str(getattr(comp, "text", "") or ""))
        joined = "".join(parts).strip()
        if joined:
            message = type("_C", (), {
                "chain": [type("_P", (), {"text": joined, "type": "Plain"})()]
            })()
            await self.adapter.send_by_session(
                self.session, message,
                request_id=getattr(self, "_memorychat_request_id", ""),
            )

        async def replay():
            for item in buffered:
                yield item

        await super().send_streaming(replay(), use_fallback=use_fallback)


_ACTIVE_ADAPTER: "MemoryChatPlatformAdapter | None" = None


def get_active_memorychat_adapter() -> "MemoryChatPlatformAdapter | None":
    return _ACTIVE_ADAPTER


class MemoryChatPlatformAdapter(Platform):
    """AstrBot 原生平台适配器：心意连（MemoryChat App ↔ Gateway ↔ AstrBot）。"""

    def __init__(
        self,
        platform_config: dict[str, Any],
        platform_settings: dict[str, Any],
        event_queue: asyncio.Queue[Any],
    ) -> None:
        super().__init__(platform_config, event_queue)
        self.platform_settings = platform_settings or {}
        self._stop_event = asyncio.Event()
        self._shutting_down = False
        # Pending replies are keyed by a per-request UUID. This prevents a late
        # reply from a timed-out turn being consumed by the next turn in the same chat.
        self._pending: dict[str, asyncio.Queue[str]] = {}
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._session_lock_users: dict[str, int] = {}
        self._session_lock_guard = asyncio.Lock()
        self._reply_log: list[dict[str, Any]] = []
        self._reply_log_max = 200
        global _ACTIVE_ADAPTER
        _ACTIVE_ADAPTER = self

    def meta(self) -> PlatformMetadata:
        return PlatformMetadata(
            name=MOBILECHAT_ADAPTER_TYPE,
            description="心意连（MemoryChat 手机端 ↔ 记忆心）",
            id=str(self.config.get("id") or "memorychat_main"),
            adapter_display_name="心意连",
            support_streaming_message=False,
            support_proactive_message=True,
        )

    def _session_key(self, session_id: str) -> str:
        mid = str(self.config.get("id") or "memorychat_main")
        return f"{mid}:FriendMessage:{session_id}"

    def _record_reply(self, session_id: str, text: str, request_id: str = "") -> None:
        self._reply_log.append({
            "session_id": session_id, "request_id": request_id,
            "text": text, "ts": time.time(),
        })
        if len(self._reply_log) > self._reply_log_max:
            self._reply_log = self._reply_log[-self._reply_log_max:]
        queue = self._pending.get(str(request_id or ""))
        if queue is not None and not queue.full():
            queue.put_nowait(text)

    async def _acquire_session_lock(self, session_id: str):
        async with self._session_lock_guard:
            lock = self._session_locks.get(session_id)
            if lock is None:
                lock = asyncio.Lock()
                self._session_locks[session_id] = lock
            self._session_lock_users[session_id] = self._session_lock_users.get(session_id, 0) + 1
        try:
            await lock.acquire()
            return lock
        except BaseException:
            # Cancellation while waiting must not leak a registry reference.
            async with self._session_lock_guard:
                users = self._session_lock_users.get(session_id, 0) - 1
                if users <= 0:
                    self._session_lock_users.pop(session_id, None)
                    if self._session_locks.get(session_id) is lock:
                        self._session_locks.pop(session_id, None)
                else:
                    self._session_lock_users[session_id] = users
            raise

    async def _release_session_lock(self, session_id: str, lock: asyncio.Lock) -> None:
        lock.release()
        async with self._session_lock_guard:
            users = self._session_lock_users.get(session_id, 0) - 1
            if users <= 0:
                self._session_lock_users.pop(session_id, None)
                if self._session_locks.get(session_id) is lock:
                    self._session_locks.pop(session_id, None)
            else:
                self._session_lock_users[session_id] = users

    async def submit_message(
        self,
        text: str,
        session_id: str,
        *,
        sender_name: str = "心意连",
        timeout: float = 60.0,
        images: list[str] | None = None,
    ) -> str:
        """把手机消息送入 AstrBot 管线，并等待与本次事件 ID 对应的回复。"""
        if _Plain is None:
            raise RuntimeError("AstrBot Message API 不可用")
        if self._shutting_down:
            raise RuntimeError("心意连适配器已停止")
        session_id = str(session_id or "memorychat_owner").strip() or "memorychat_owner"
        if len(session_id) > 128 or any(ord(ch) < 32 for ch in session_id):
            raise ValueError("session_id 格式无效")

        lock = await self._acquire_session_lock(session_id)
        try:
            if self._shutting_down:
                raise RuntimeError("心意连适配器已停止")
            request_id = uuid.uuid4().hex
            queue: asyncio.Queue[str] = asyncio.Queue(maxsize=4)
            self._pending[request_id] = queue

            msg = AstrBotMessage()
            msg.type = MessageType.FRIEND_MESSAGE
            msg.self_id = ""
            msg.session_id = session_id
            msg.message_id = request_id
            sender_label = str(sender_name or "").strip() or "心意连"
            msg.sender = MessageMember(user_id=f"memorychat:{sender_label}", nickname=sender_label)
            msg.message = []
            image_failed = False
            for image_path in images or []:
                component = None
                try:
                    if _Image is not None and hasattr(_Image, "fromFileSystem"):
                        component = _Image.fromFileSystem(str(image_path))
                except Exception:
                    component = None
                if component is None:
                    try:
                        if _Image is not None:
                            component = _Image(file=str(image_path))
                    except Exception:
                        component = None
                if component is not None:
                    msg.message.append(component)
                else:
                    image_failed = True
            effective_text = str(text or "")
            if image_failed:
                effective_text = (effective_text + " [图片]" if effective_text else "[图片]")
            if _Plain is not None and effective_text:
                msg.message.append(_Plain(text=effective_text))
            if not msg.message and _Plain is not None:
                msg.message = [_Plain(text="[图片]")]
            msg.message_str = effective_text or "[图片]"
            msg.raw_message = None
            msg.timestamp = int(time.time())

            event = self.create_event(msg)
            if not isinstance(event, MemoryChatEvent):
                event = MemoryChatEvent(
                    msg.message_str, msg, self.meta(), session_id, adapter=self
                )
            event.adapter = self
            event._memorychat_request_id = request_id
            try:
                event.unified_msg_origin = self._session_key(session_id)
                event.is_at_or_wake_command = True
                event.is_wake = True
                event.call_llm = False
            except Exception as exc:
                logger.debug("[memorychat] 事件标记失败: %s", exc)
            self.status = PlatformStatus.RUNNING
            self.commit_event(event)
            try:
                return await asyncio.wait_for(
                    queue.get(), timeout=max(1.0, min(float(timeout), 600.0))
                )
            except asyncio.TimeoutError:
                logger.warning("[memorychat] 等待回复超时 session=%s request=%s", session_id, request_id)
                return ""
            finally:
                if self._pending.get(request_id) is queue:
                    self._pending.pop(request_id, None)
        finally:
            await self._release_session_lock(session_id, lock)

    def get_recent_replies(self, session_id: str = "", limit: int = 50) -> list[dict[str, Any]]:
        items = self._reply_log
        if session_id:
            items = [x for x in items if x.get("session_id") == session_id]
        return list(items[-max(1, min(limit, 200)):])

    async def send_by_session(
        self, session: Any, message_chain: Any, *, request_id: str = ""
    ) -> None:
        """收集 AstrBot 回复；没有匹配请求 ID 的迟到回复只进入日志。"""
        session_id = str(getattr(session, "session_id", "") or "").strip()
        text_parts: list[str] = []
        for comp in getattr(message_chain, "chain", ()) or ():
            if str(getattr(comp, "type", "")) == "Plain" or hasattr(comp, "text"):
                value = str(getattr(comp, "text", "") or "")
                if value:
                    text_parts.append(value)
        joined = "".join(text_parts).strip()
        if joined:
            self._record_reply(session_id, joined, request_id=request_id)

    async def run(self) -> None:
        self._shutting_down = False
        self._stop_event.clear()
        self.status = PlatformStatus.RUNNING
        logger.info("MemoryChatPlatformAdapter[%s] started", self.meta().id)
        try:
            await self._stop_event.wait()
        finally:
            self.status = PlatformStatus.STOPPED
            logger.info("MemoryChatPlatformAdapter[%s] stopped", self.meta().id)

    async def terminate(self) -> None:
        self._shutting_down = True
        self._stop_event.set()
        for queue in list(self._pending.values()):
            if not queue.full():
                queue.put_nowait("")
        self.status = PlatformStatus.STOPPED
        global _ACTIVE_ADAPTER
        if _ACTIVE_ADAPTER is self:
            _ACTIVE_ADAPTER = None


def _safe_register(cls: type) -> type:
    if not _HAS_ASTRBOT:
        return cls
    existing = platform_cls_map.get(MOBILECHAT_ADAPTER_TYPE)
    if existing is cls:
        return cls
    if existing is not None and existing.__name__ == cls.__name__:
        platform_cls_map[MOBILECHAT_ADAPTER_TYPE] = cls
        return cls
    return register_platform_adapter(
        MOBILECHAT_ADAPTER_TYPE,
        "心意连（MemoryChat 手机端 ↔ 记忆心）",
        default_config_tmpl=dict(MOBILECHAT_DEFAULT_CONFIG),
        adapter_display_name="心意连",
        support_streaming_message=False,
        config_metadata=dict(MOBILECHAT_CONFIG_METADATA),
    )(cls)


@_safe_register
class MemoryChatPlatformAdapter(MemoryChatPlatformAdapter):  # noqa: F811
    pass
