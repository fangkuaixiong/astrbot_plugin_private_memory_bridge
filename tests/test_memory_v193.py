# -*- coding: utf-8 -*-
"""1.9.3 回归：整理前去噪、说话人约束、回想强化。"""
import json
import os
import sqlite3
import tempfile
import time
import unittest

from memory import extractor, retriever, store
from memory.manager import MemoryManager


class _FakePlugin:
    def __init__(self, db_path, config=None):
        self.db_path = db_path
        self.config = dict(config or {})

    def _local_db(self, _owner):
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = None
        return conn

    def _cfg(self, key, default=None):
        return self.config.get(key, default)


class IngestNoiseTests(unittest.TestCase):
    def test_strip_system_reminder_and_tool_noise(self):
        raw = (
            "<system_reminder>Current datetime: 2026-12-29</system_reminder>"
            "今天想去爬山 <tool_call>{\"name\":\"search\"}</tool_call>带好水"
        )
        cleaned = extractor.strip_memory_noise(raw)
        self.assertNotIn("system_reminder", cleaned)
        self.assertNotIn("Current datetime", cleaned)
        self.assertNotIn("search", cleaned)
        self.assertIn("今天想去爬山", cleaned)
        self.assertIn("带好水", cleaned)
        self.assertNotIn("\n", extractor.strip_memory_noise("第一行\n第二行"))

    def test_collect_turn_drops_system_wrappers_from_candidate(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = os.path.join(tmp.name, "history.db")
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "conversation_id TEXT, role TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL, "
            "source_message_id TEXT)"
        )
        store.ensure_schema(conn)
        conn.commit()
        conn.close()

        manager = MemoryManager(_FakePlugin(db_path))
        ok = manager.collect_turn(
            "owner-a", "conv-a",
            "<system_reminder>Current datetime: 2026-12-29</system_reminder>我下个月去南京",
            "祝你顺利",
        )
        self.assertTrue(ok)
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT content FROM memory_candidates ORDER BY id DESC LIMIT 1").fetchone()
        conn.close()
        self.assertIsNotNone(row)
        payload = json.loads(row[0])
        self.assertIn("我下个月去南京", payload["user"])
        self.assertNotIn("system_reminder", payload["user"])
        self.assertNotIn("Current datetime", payload["user"])

    def test_extract_prompt_forbids_attributing_assistant_text_to_user(self):
        prompt = extractor.build_extract_prompt([("user", "我喜欢蓝色"), ("assistant", "我记得你喜欢红色")])
        self.assertIn("只有 [user] 片段", prompt)
        self.assertIn("不能把助手的自述、推测、示例、安慰或承诺记成主人的事实", prompt)


class RetrievalStrengthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "history.db")
        self.conn = sqlite3.connect(self.db_path)
        store.ensure_schema(self.conn)

    def tearDown(self):
        try:
            self.conn.close()
        except Exception:
            pass
        self.temp.cleanup()

    def test_topic_usage_strength_reinforces_recent_hits_and_decays_old(self):
        now = int(time.time())
        for _ in range(5):
            store.record_retrieval_feedback(self.conn, "owner-a", topic_id=1, feedback="pending",
                                            source="injection", ts=now)
        for _ in range(5):
            store.record_retrieval_feedback(self.conn, "owner-a", topic_id=2, feedback="pending",
                                            source="injection", ts=now - 100 * 86400)
        for _ in range(5):
            store.record_retrieval_feedback(self.conn, "owner-a", topic_id=3, feedback="irrelevant",
                                            source="injection", ts=now)
        strength = store.topic_usage_strength(self.conn, "owner-a", now=now, days=30)
        self.assertGreater(strength.get(1, 0.0), 0.5)
        self.assertLessEqual(strength.get(1, 0.0), 1.0)
        self.assertNotIn(2, strength)
        self.assertNotIn(3, strength)

    def test_score_topic_strength_boost_is_small_and_bounded(self):
        topic = {"topic_name": "兴趣", "content": "主人喜欢蓝色", "summary": "喜欢蓝色",
                 "importance": 0.5, "confidence": 0.8, "updated_at": int(time.time())}
        base, hits, _ = retriever.score_topic(topic, ["蓝色"], now=time.time(), strength=0.0)
        boosted, _, _ = retriever.score_topic(topic, ["蓝色"], now=time.time(), strength=1.0)
        self.assertEqual(hits, 1)
        self.assertGreater(boosted, base)
        self.assertLessEqual(boosted - base, 0.061)
        self.assertLessEqual(boosted, 1.0)

    def test_retrieve_exposes_strength_and_reason(self):
        mid, _ = store.create_topic(
            self.conn, "owner-a", "preferences", "兴趣偏好", "主人喜欢蓝色",
            importance=0.6, confidence=0.9, source_type="explicit", ts=1000,
        )
        hits = retriever.retrieve(
            self.conn, "owner-a", "蓝色", top_k=3, min_score=0.01,
            related_enabled=False, source_context_enabled=False,
            usage_strength={mid: 0.8},
        )
        self.assertTrue(hits)
        self.assertGreater(hits[0]["strength"], 0.7)
        self.assertIn("回想强化", hits[0]["reasons"])


if __name__ == "__main__":
    unittest.main()
