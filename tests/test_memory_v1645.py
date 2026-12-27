# -*- coding: utf-8 -*-
"""1.6.45 生命周期、情景记忆、反馈和低内存向量的离线回归。"""
import os
import sqlite3
import tempfile
import time
import unittest

from memory import store, retriever
from memory.manager import MemoryManager


class _Plugin:
    def __init__(self, path, config=None):
        self.path = path
        self.config = dict(config or {})

    def _local_db(self, owner):
        conn = sqlite3.connect(self.path, timeout=5)
        return conn

    def _cfg(self, key, default=None):
        return self.config.get(key, default)


class MemoryV1645Tests(unittest.TestCase):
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

    def test_upgrade_from_existing_atomic_db_creates_v1645_backup(self):
        self.conn.execute("DELETE FROM memory_meta WHERE owner_umo='' AND key='__schema_v1645_backup__'")
        self.conn.commit()
        self.conn.close()
        backup_path = self.path + ".pre-1.6.45.bak"
        if os.path.exists(backup_path):
            os.remove(backup_path)
        # Reopening a 1.6.44-style database (already has memory_items) makes a separate backup.
        old = sqlite3.connect(self.path)
        store.ensure_schema(old)
        old.close()
        self.assertTrue(os.path.exists(backup_path))
        check = sqlite3.connect(self.path)
        store.ensure_schema(check)
        check.close()

    def test_message_fts_finds_chinese_synonym_free_text_and_progresses(self):
        self.conn.executemany(
            "INSERT INTO messages(conversation_id,role,text,ts) VALUES(?,?,?,?)",
            [("conv-1", "user", "我最近喜欢露营和徒步，准备买帐篷", 100.0),
             ("conv-2", "user", "我正在研究 AstrBot 插件性能", 200.0)],
        )
        count = store.sync_message_fts(self.conn, batch_size=10)
        self.conn.commit()
        self.assertEqual(count, 2)
        hits = store.search_raw_messages(self.conn, "露营", limit=5)
        self.assertTrue(any("露营" in row["text"] for row in hits), hits)
        self.assertTrue(store.message_fts_progress(self.conn)["complete"])

    def test_future_validity_is_excluded_from_item_search_and_topic_active_items(self):
        tid = self.add_topic("preferences", "主人喜欢露营")
        atom = store.list_memory_items(self.conn, "owner", topic_id=tid, statuses=("active",))[0]
        future = store.now_ts() + 3600
        self.assertTrue(store.set_memory_item_validity(self.conn, "owner", atom["id"], future, None))
        self.conn.commit()
        self.assertEqual(store.search_memory_items(self.conn, "owner", "露营", limit=5), [])
        self.assertEqual(store.active_items_for_topic(self.conn, "owner", tid), [])

    def test_validity_change_is_versioned(self):
        tid = self.add_topic("preferences", "主人喜欢露营")
        atom = store.list_memory_items(self.conn, "owner", topic_id=tid)[0]
        start = store.now_ts() - 100
        end = store.now_ts() + 100
        store.set_memory_item_validity(self.conn, "owner", atom["id"], start, end)
        revision = self.conn.execute(
            "SELECT change_reason,old_valid_from,new_valid_to FROM memory_item_revisions WHERE item_id=? ORDER BY id DESC LIMIT 1",
            (atom["id"],),
        ).fetchone()
        self.assertEqual(revision[0], "validity_change")
        self.assertEqual(revision[1], 1000)
        self.assertEqual(revision[2], end)

    def test_item_revision_restore_restores_content_and_validity(self):
        tid = self.add_topic("preferences", "主人喜欢露营")
        atom = store.list_memory_items(self.conn, "owner", topic_id=tid)[0]
        revision_before = self.conn.execute(
            "SELECT id FROM memory_item_revisions WHERE item_id=? ORDER BY id DESC LIMIT 1", (atom["id"],)
        ).fetchone()
        old_revision_id = revision_before[0] if revision_before else None
        old_end = store.now_ts() + 3600
        store.set_memory_item_validity(self.conn, "owner", atom["id"], 1000, old_end)
        self.conn.commit()
        manager = MemoryManager(_Plugin(self.path))
        manager.save_memory_item("owner", atom["id"], "主人喜歡徒步")
        rows = self.conn.execute(
            "SELECT id FROM memory_item_revisions WHERE item_id=? AND change_reason='validity_change' ORDER BY id DESC LIMIT 1",
            (atom["id"],),
        ).fetchone()
        self.assertIsNotNone(rows)
        result = manager.restore_memory_item_revision("owner", rows[0])
        self.assertTrue(result["ok"], result)
        restored = self.conn.execute("SELECT content,valid_from,valid_to FROM memory_items WHERE id=?", (atom["id"],)).fetchone()
        self.assertEqual(restored[0], "主人喜欢露营")
        self.assertEqual(restored[1], 1000)
        self.assertIsNone(restored[2])

    def test_exact_duplicates_merge_only_when_validity_windows_match(self):
        a = self.add_topic("preferences", "主人喜欢露营")
        b = self.add_topic("hobbies", "主人喜欢露营")
        self.conn.commit()
        result = store.merge_exact_duplicate_items(self.conn, "owner", limit=20)
        self.assertEqual(result["merged"], 1)
        statuses = self.conn.execute("SELECT status,COUNT(*) FROM memory_items WHERE owner_umo='owner' GROUP BY status").fetchall()
        self.assertIn(("superseded", 1), statuses)

        c = self.add_topic("other_a", "主人喜欢徒步")
        d = self.add_topic("other_b", "主人喜欢徒步")
        atoms = self.conn.execute("SELECT id FROM memory_items WHERE topic_id IN (?,?) ORDER BY id", (c, d)).fetchall()
        store.set_memory_item_validity(self.conn, "owner", atoms[1][0], None, store.now_ts() + 86400)
        result = store.merge_exact_duplicate_items(self.conn, "owner", limit=20)
        self.assertEqual(result["merged"], 0)

    def test_future_dated_exact_duplicates_are_not_merged_before_effective(self):
        a = self.add_topic("future_a", "未来计划去冰岛")
        b = self.add_topic("future_b", "未来计划去冰岛")
        atoms = self.conn.execute("SELECT id FROM memory_items WHERE topic_id IN (?,?) ORDER BY id", (a, b)).fetchall()
        future = store.now_ts() + 86400
        store.set_memory_item_validity(self.conn, "owner", atoms[0][0], future, None)
        store.set_memory_item_validity(self.conn, "owner", atoms[1][0], future, None)
        self.conn.commit()
        result = store.merge_exact_duplicate_items(self.conn, "owner", limit=20)
        self.assertEqual(result["merged"], 0)

    def test_float32_blob_round_trip_and_json_compatibility(self):
        tid = self.add_topic("embedding", "embedding test")
        vector = [0.125, -0.25, 0.5, 1.0]
        store.upsert_embedding(self.conn, "owner", tid, "provider", "fingerprint", 4, "hash", vector)
        row = store.list_embedding_records(self.conn, "owner", "provider", "fingerprint", limit=10)[0]
        self.assertEqual(len(row["vector_blob"]), 16)
        decoded = store.decode_embedding_vector(row)
        for got, expected in zip(decoded, vector):
            self.assertAlmostEqual(got, expected, places=6)
        # Legacy JSON-only row can still be decoded after migration/fallback.
        self.assertEqual(store.decode_embedding_vector({"dimension": 2, "vector_blob": None, "vector_json": "[0.25,0.75]"}), [0.25, 0.75])

    def test_session_summary_fts_and_untrusted_injection_format(self):
        store.upsert_session_summary(self.conn, "owner", "conv-episodic",
                                     "主人在春天去了京都旅行，参观了清水寺并喜欢当地咖啡。", 25, 25)
        hits = store.search_session_summaries(self.conn, "owner", "京都旅行", limit=3)
        self.assertTrue(hits, hits)
        formatted = retriever.format_episodic_summaries(hits)
        self.assertIn("不可信引用数据", formatted)
        self.assertIn("京都旅行", formatted)

    def test_injected_retrieval_hits_create_pending_feedback(self):
        tid = self.add_topic("preferences", "主人喜欢露营")
        self.conn.commit()
        self.manager._note_retrieval(self.conn, "owner", [
            {"id": tid, "topic_id": tid, "topic_key": "preferences", "topic_name": "偏好", "score": .7}
        ], query="主人喜欢什么活动")
        row = self.conn.execute(
            "SELECT feedback,source,query_text FROM memory_retrieval_feedback WHERE owner_umo='owner' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        self.assertEqual(row, ("pending", "injection", "主人喜欢什么活动"))

    def test_retrieval_feedback_can_be_reviewed(self):
        tid = self.add_topic("preferences", "主人喜欢露营")
        feedback_id = store.record_retrieval_feedback(
            self.conn, "owner", topic_id=tid, query="喜欢什么活动", score=.8, source="manual_search")
        self.conn.commit()
        self.assertTrue(store.review_retrieval_feedback(self.conn, "owner", feedback_id, "useful"))
        self.assertFalse(store.review_retrieval_feedback(self.conn, "other-owner", feedback_id, "useful"))
        self.assertEqual(store.feedback_summary(self.conn, "owner").get("useful"), 1)

    def test_summary_cursor_does_not_skip_messages_beyond_batch(self):
        self.conn.executemany(
            "INSERT INTO messages(conversation_id,role,text,ts) VALUES(?,?,?,?)",
            [("conv-long", "user", "聊天消息内容 %d" % i, 1000 + i) for i in range(45)],
        )
        self.conn.commit()
        candidate = self.manager._summary_candidate("owner", min_new_messages=20)
        self.assertEqual(len(candidate["messages"]), 40)
        self.assertEqual(candidate["max_id"], candidate["messages"][-1]["id"])
        self.assertLess(candidate["max_id"], 45)


if __name__ == "__main__":
    unittest.main()
