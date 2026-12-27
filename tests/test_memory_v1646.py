# -*- coding: utf-8 -*-
"""1.6.46 修复项回归：schema 迁移开销、注入预算、反馈清理频率、自动拆分锁。"""
import asyncio
import os
import sqlite3
import tempfile
import unittest

from memory import store, retriever
from memory.manager import MemoryManager


class _Plugin:
    def __init__(self, path, config=None):
        self.path = path
        self.config = dict(config or {})

    def _local_db(self, owner):
        return sqlite3.connect(self.path, timeout=5)

    def _cfg(self, key, default=None):
        return self.config.get(key, default)


class MemoryV1646Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "history.db")
        self.conn = sqlite3.connect(self.path)
        self.conn.execute(
            "CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT, "
            "role TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL, source_message_id TEXT)"
        )
        store.ensure_schema(self.conn)
        self.manager = MemoryManager(_Plugin(self.path))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def add_topic(self, key, text, ts=1000):
        topic_id, _ = store.create_topic(
            self.conn, "owner", key, key, text, importance=.6, confidence=.9,
            source_type="explicit", ts=ts,
        )
        return topic_id

    def test_ensure_schema_never_bulk_syncs_messages_on_every_db_call(self):
        self.conn.executemany(
            "INSERT INTO messages(conversation_id,role,text,ts) VALUES(?,?,?,?)",
            [("conv-1", "user", "今天去露营了 %d" % i, 1000.0 + i) for i in range(6)],
        )
        self.conn.commit()
        store.ensure_schema(self.conn)
        store.ensure_schema(self.conn)
        state = self.conn.execute("SELECT last_id FROM message_fts_state WHERE id=1").fetchone()[0]
        rows = self.conn.execute("SELECT COUNT(*) FROM message_fts").fetchone()[0]
        self.assertEqual((state, rows), (0, 0))
        self.assertEqual(store.sync_message_fts(self.conn, batch_size=50), 6)
        store.ensure_schema(self.conn)
        state = self.conn.execute("SELECT last_id FROM message_fts_state WHERE id=1").fetchone()[0]
        rows = self.conn.execute("SELECT COUNT(*) FROM message_fts").fetchone()[0]
        self.assertEqual((state, rows), (6, 6))
        self.assertTrue(any("露营" in row["text"] for row in store.search_raw_messages(self.conn, "露营", limit=5)))

    def test_summary_fts_is_backfilled_only_when_first_created(self):
        store.upsert_session_summary(self.conn, "owner", "conv-summary", "一起去京都旅行", 5, 3)
        self.conn.commit()
        store.ensure_schema(self.conn)
        store.ensure_schema(self.conn)
        rows = self.conn.execute(
            "SELECT COUNT(*) FROM memory_session_summary_fts WHERE summary_id IN "
            "(SELECT CAST(id AS TEXT) FROM memory_session_summaries WHERE owner_umo='owner')"
        ).fetchone()[0]
        self.assertEqual(rows, 1)
        hits = store.search_session_summaries(self.conn, "owner", "京都旅行", limit=3)
        self.assertTrue(hits)

    def test_episodic_summary_shares_injection_char_budget(self):
        self.add_topic("preferences", "主人喜欢露营和徒步，周末常去山里。")
        store.upsert_session_summary(self.conn, "owner", "conv-long", "长摘要" * 300, 20, 20)
        self.conn.commit()
        manager = MemoryManager(_Plugin(self.path, {
            "memory_inject_max_chars": 300,
            "memory_retrieval_feedback_enabled": False,
        }))
        injection, hits = manager._retrieve_for_injection_sync("owner", "露营 摘要")
        self.assertTrue(hits)
        self.assertIn("情景记忆", injection)
        self.assertIn("主题长期记忆", injection)
        self.assertLess(injection.count("长摘要"), 80)
        self.assertLess(len(injection), 1200)

    def test_format_episodic_summaries_accepts_budget_and_truncates(self):
        text = retriever.format_episodic_summaries([
            {"conversation_id": "conv-1", "summary": "很长的摘要" * 300, "updated_at": 1},
        ], max_chars=160)
        self.assertIn("情景记忆", text)
        self.assertLess(len(text), 500)
        self.assertEqual(retriever.format_episodic_summaries([
            {"conversation_id": "conv-1", "summary": "摘要", "updated_at": 1},
        ], max_chars=0), "")

    def test_note_retrieval_does_not_delete_feedback_every_call(self):
        statements = []
        self.conn.set_trace_callback(statements.append)
        try:
            self.manager._note_retrieval(self.conn, "owner", [
                {"id": 1, "topic_id": 1, "topic_key": "preferences", "topic_name": "偏好", "score": .7},
            ], query="露营")
            self.manager._note_retrieval(self.conn, "owner", [
                {"id": 1, "topic_id": 1, "topic_key": "preferences", "topic_name": "偏好", "score": .7},
            ], query="徒步")
        finally:
            self.conn.set_trace_callback(None)
        deletes = [sql for sql in statements if "DELETE FROM memory_retrieval_feedback" in sql.upper()]
        self.assertEqual(deletes, [])
        count = self.conn.execute(
            "SELECT COUNT(*) FROM memory_retrieval_feedback WHERE owner_umo='owner' AND source='injection'"
        ).fetchone()[0]
        self.assertEqual(count, 2)

    def test_auto_split_holds_organize_lock_during_reorganize(self):
        self.add_topic("long-topic", "一条很长的记忆内容。" * 100)
        self.conn.commit()
        manager = MemoryManager(_Plugin(self.path, {
            "memory_auto_split_enabled": True,
            "memory_auto_split_min_chars": 800,
        }))
        seen = {}

        async def fake_reorganize(owner, topic_id):
            seen["locked"] = manager._organize_lock.locked()
            seen["topic_id"] = topic_id
            return {"ok": True}

        manager.reorganize_topic = fake_reorganize
        result = asyncio.run(manager._auto_split_one_topic("owner"))
        self.assertEqual(result, {"ok": True})
        self.assertTrue(seen.get("locked"))
        self.assertEqual(seen.get("topic_id"), 1)


if __name__ == "__main__":
    unittest.main()