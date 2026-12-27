# -*- coding: utf-8 -*-
"""1.7.3 回归：AstrBot conversation_events 全量记录用于历史导入。"""
import asyncio
import hashlib
import logging
import os
import sqlite3
import sys
import tempfile
import types
import unittest


def _load_main():
    try:
        import main  # noqa: F401
        return sys.modules["main"]
    except ModuleNotFoundError:
        astrbot = types.ModuleType("astrbot")
        api = types.ModuleType("astrbot.api")
        api.logger = logging.getLogger("test-pmb")

        event_mod = types.ModuleType("astrbot.api.event")

        class _Filter:
            @staticmethod
            def event_message_type(*_a, **_k):
                return lambda f: f

            @staticmethod
            def command(*_a, **_k):
                return lambda f: f

            @staticmethod
            def on_llm_request(*_a, **_k):
                return lambda f: f

            @staticmethod
            def on_llm_response(*_a, **_k):
                return lambda f: f

        class _AstrMessageEvent:
            pass

        event_mod.filter = _Filter
        event_mod.AstrMessageEvent = _AstrMessageEvent

        star_mod = types.ModuleType("astrbot.api.star")

        class _Star:
            def __init__(self, context=None):
                self.context = context

        star_mod.Star = _Star
        star_mod.Context = object
        star_mod.register = lambda *_a, **_k: (lambda cls: cls)
        api.event = event_mod
        api.star = star_mod
        sys.modules.update({
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.event": event_mod,
            "astrbot.api.star": star_mod,
        })
        import main
        return main


main = _load_main()


class _Event:
    def __init__(self, seq, role, content, created_at):
        self.seq = seq
        self.created_at = created_at
        self.payload = {"message": {"role": role, "content": content}}


class _Store:
    def __init__(self, events):
        self._events = list(events)

    async def events(self, conv_id, event_type=None, after_seq=0, limit=1000):
        rows = [ev for ev in self._events if ev.seq > after_seq]
        return rows[:limit]


class _DB:
    def __init__(self, events):
        self.conversation_store = _Store(events)


class _Manager:
    def __init__(self, events=(), history=None, paginated=None):
        self.db = _DB(events)
        self._history = history
        self._paginated = paginated or []
        self.calls = []

    async def get_conversation(self, umo, conv_id):
        self.calls.append((umo, conv_id))
        if self._history is None:
            raise RuntimeError("no history")
        return {"history": self._history}

    async def get_human_readable_context(self, umo, conv_id, page=1, page_size=200):
        return list(self._paginated), 1


def _plugin(text_only=True):
    plugin = main.PrivateMemoryBridge.__new__(main.PrivateMemoryBridge)
    plugin.config = {"import_text_only": text_only}
    return plugin


class ImportEventsTests(unittest.TestCase):
    def test_full_event_records_replace_truncated_official_history(self):
        events = [
            _Event(1, "user", [
                {"type": "text", "text": "你好"},
                {"type": "think", "text": "内部思考"},
            ], "2026-01-01T10:00:00+08:00"),
            _Event(2, "assistant", [
                {"type": "text", "text": "最近好吗"},
                {"type": "text", "text": "新年快乐"},
            ], "2026-01-01T10:00:05+08:00"),
            _Event(3, "user", "纯字符串消息", "2026-01-02T10:00:00+08:00"),
            _Event(4, "tool", [{"type": "text", "text": "工具事件"}], "2026-01-02T10:00:01+08:00"),
            _Event(5, "assistant", [{"type": "image", "url": "x"}], "2026-01-02T10:00:02+08:00"),
        ]
        # 官方 history 只返回被截断后的最近一条；事件表能给出全部 3 条有效文本消息。
        manager = _Manager(events, history=[
            {"role": "user", "content": "纯字符串消息"},
        ])
        records = asyncio.run(_plugin()._conversation_records(manager, "umo-a", "conv-a"))
        self.assertEqual(len(records), 3)
        self.assertEqual([r[0] for r in records], ["user", "assistant", "user"])
        self.assertEqual(records[0][1], "你好")
        self.assertEqual(records[1][1], "最近好吗 新年快乐")
        self.assertEqual(records[2][1], "纯字符串消息")
        self.assertTrue(all(float(ts) > 0 for _role, _text, ts in records))
        self.assertEqual(manager.calls, [("umo-a", "conv-a")])

    def test_official_records_keep_time_alignment_when_events_not_larger(self):
        events = [
            _Event(1, "user", [{"type": "text", "text": "旧消息一"}], "2026-01-01T10:00:00+08:00"),
        ]
        manager = _Manager(events, history=[
            {"role": "user", "content": "旧消息一", "timestamp": 0},
        ])
        records = asyncio.run(_plugin()._conversation_records(manager, "umo-a", "conv-a"))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][0], "user")
        self.assertEqual(records[0][1], "旧消息一")
        self.assertGreater(records[0][2], 0)

    def test_paginated_fallback_still_works_without_event_api(self):
        manager = _Manager(events=(), history=None, paginated=[
            "User: 分页用户消息",
            "Assistant: 分页助手消息",
        ])
        records = asyncio.run(_plugin()._conversation_records(manager, "umo-a", "conv-a"))
        self.assertEqual(records, [
            ("user", "分页用户消息", 0.0),
            ("assistant", "分页助手消息", 0.0),
        ])


class _ConversationManager:
    def __init__(self, items):
        self._items = list(items)

    async def get_conversations(self):
        return list(self._items)


class MemoryOwnersRecoveryTests(unittest.TestCase):
    def _write_history_db(self, base, owner, rows):
        key = hashlib.md5(owner.encode("utf-8")).hexdigest()[:16]
        path = os.path.join(base, "history_%s.db" % key)
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "conversation_id TEXT, role TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL)"
        )
        conn.executemany(
            "INSERT INTO messages(conversation_id, role, text, ts) VALUES(?,?,?,?)",
            rows,
        )
        conn.commit()
        conn.close()
        return path

    def _plugin(self, base, conversations):
        plugin = main.PrivateMemoryBridge.__new__(main.PrivateMemoryBridge)
        plugin.config = {}
        plugin._dashboard_authenticated = lambda: True

        async def no_wake_target():
            return ""

        plugin._wake_target_umo = no_wake_target
        plugin._wake_config_target = lambda: ""
        plugin._wake_is_private_umo = lambda umo: True
        plugin._local_base_dir = lambda: base
        plugin._conversation_manager = lambda: _ConversationManager(conversations)
        return plugin

    def test_history_only_db_recovers_owner_from_conversation_id(self):
        with tempfile.TemporaryDirectory() as base:
            owner = "aiocqhttp:private:123456"
            self._write_history_db(base, owner, [
                ("conv-1", "user", "旧消息一", 100.0),
                ("conv-1", "assistant", "旧消息二", 101.0),
            ])
            plugin = self._plugin(base, [{"cid": "conv-1", "user_id": owner}])
            result = asyncio.run(plugin.api_memory_owners())
            self.assertTrue(result["ok"])
            self.assertEqual(result["unmatched_history"], [])
            self.assertTrue(result["history_databases"][0]["matched"])
            info = {item["owner"]: item for item in result["owners"]}[owner]
            self.assertEqual(info["history_messages"], 2)
            self.assertEqual(info["history_conversations"], 1)

    def test_history_db_does_not_claim_wrong_hash(self):
        with tempfile.TemporaryDirectory() as base:
            owner = "aiocqhttp:private:123456"
            wrong_file_owner = "aiocqhttp:private:999999"
            self._write_history_db(base, wrong_file_owner, [
                ("conv-1", "user", "消息", 100.0),
            ])
            plugin = self._plugin(base, [{"cid": "conv-1", "user_id": owner}])
            result = asyncio.run(plugin.api_memory_owners())
            self.assertTrue(result["ok"])
            self.assertFalse(result["history_databases"][0]["matched"])
            self.assertEqual(len(result["unmatched_history"]), 1)
            self.assertNotIn(owner, [item["owner"] for item in result["owners"]])


if __name__ == "__main__":
    unittest.main()