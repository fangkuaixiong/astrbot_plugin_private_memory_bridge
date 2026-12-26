# -*- coding: utf-8 -*-
"""Regression tests for v1.6.34 atomic-memory consistency fixes."""

import asyncio
import json
import os
import sqlite3
import tempfile
import unittest

from memory import extractor, retriever, store
from memory.manager import MemoryManager


class _FakePlugin:
    def __init__(self, db_path, config=None):
        self.db_path = db_path
        self.config = dict(config or {})
        self.logger = None

    def _local_db(self, _owner):
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = None
        return conn

    def _cfg(self, key, default=None):
        return self.config.get(key, default)


class MemoryV1634Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "history.db")
        self.conn = sqlite3.connect(self.db_path)
        self.conn.execute(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "conversation_id TEXT, role TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL, "
            "source_message_id TEXT)"
        )
        store.ensure_schema(self.conn)
        self.manager = MemoryManager(_FakePlugin(self.db_path, {"memory_semantic_enabled": False}))

    def tearDown(self):
        try:
            self.conn.close()
        except Exception:
            pass
        self.temp.cleanup()

    def add_topic(self, key, content, message_id=None, conv="conv-a", ts=1000):
        mid, _ = store.create_topic(
            self.conn, "owner-a", key, key, content,
            importance=0.6, confidence=0.9, source_type="explicit",
            message_id=message_id, conversation_id=conv, ts=ts,
        )
        return mid

    def query(self, text, **kw):
        params = dict(top_k=4, min_score=0.01, related_enabled=False,
                      source_context_enabled=False, max_chars=800)
        params.update(kw)
        return retriever.retrieve(self.conn, "owner-a", text, **params)

    def atom_texts(self, hits):
        return [h.get("content") for h in hits]

    def test_muted_and_archived_atoms_do_not_leak_parent_topic_content(self):
        mid = self.add_topic("preferences", "我喜欢蓝色")
        store.append_to_topic(self.conn, "owner-a", mid, "我喜欢白色")
        self.conn.commit()
        atoms = store.list_memory_items(self.conn, "owner-a", topic_id=mid, statuses=("active",))
        blue = next(a for a in atoms if "蓝" in a["content"])

        self.manager.action_memory_item("owner-a", blue["id"], "mute")
        hits = self.query("蓝色")
        self.assertFalse(any("蓝" in (h.get("content") or "") for h in hits), hits)
        self.assertEqual([h for h in hits if h.get("kind") == "topic"], [])

        self.manager.action_memory_item("owner-a", blue["id"], "archive")
        hits = self.query("蓝色")
        self.assertFalse(any("蓝" in (h.get("content") or "") for h in hits), hits)
        white_hits = self.query("白色")
        self.assertTrue(any(h.get("kind") == "item" and "白" in (h.get("content") or "") for h in white_hits))

    def test_profile_skips_muted_and_expired_atoms(self):
        mid = self.add_topic("preferences", "我喜欢蓝色")
        store.append_to_topic(self.conn, "owner-a", mid, "我喜欢白色")
        self.conn.commit()
        atoms = store.list_memory_items(self.conn, "owner-a", topic_id=mid, statuses=("active",))
        blue = next(a for a in atoms if "蓝" in a["content"])
        self.manager.action_memory_item("owner-a", blue["id"], "mute")
        profile = self.manager.profile("owner-a")
        self.assertTrue(profile["ok"])
        entry = next((x for x in profile["topics"] if x["topic_key"] == "preferences"), None)
        self.assertIsNotNone(entry)
        self.assertNotIn("蓝", json.dumps(entry, ensure_ascii=False))

    def test_conflict_auto_updates_atomic_layer(self):
        self.conn.execute(
            "INSERT INTO messages(conversation_id,role,text,ts) VALUES('conv-a','user','我现在用 Rust 了',2000)"
        )
        mid = self.add_topic("projects", "主人用 Python")
        self.conn.commit()
        plugin = _FakePlugin(self.db_path, {"memory_conflict_mode": "auto", "memory_fact_update_auto": True})
        manager = MemoryManager(plugin)
        stats = manager._apply_items(
            "owner-a", [{"conversation_id": "conv-a", "message_id": 1}],
            [{"topic_key": "projects", "topic_name": "项目", "content": "主人用 Rust",
              "source_type": "explicit", "importance": 0.8, "confidence": 0.9,
              "action": "conflict", "reason": "冲突自动覆盖"}],
        )
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(store.get_topic(self.conn, "owner-a", topic_id=mid)["content"], "主人用 Rust")
        active = store.list_memory_items(self.conn, "owner-a", topic_id=mid, statuses=("active",))
        self.assertEqual([a["content"] for a in active], ["主人用 Rust"])
        old = self.conn.execute(
            "SELECT status, superseded_by FROM memory_items WHERE content='主人用 Python'"
        ).fetchone()
        self.assertEqual(old[0], "superseded")
        self.assertIsNotNone(old[1])
        self.assertEqual(self.query("Python"), [])
        self.assertTrue(any(h.get("kind") == "item" and h.get("content") == "主人用 Rust"
                            for h in self.query("Rust")))

    def test_restore_revision_restores_atomic_layer_and_profile(self):
        mid = self.add_topic("preferences", "主人喜欢蓝色")
        self.conn.commit()
        self.assertTrue(self.manager.save_topic("owner-a", mid, {"content": "主人喜欢白色"})["ok"])
        rev = next(r for r in store.list_revisions(self.conn, memory_id=mid, limit=10)
                   if r.get("new_content") == "主人喜欢蓝色")
        self.manager.restore_revision("owner-a", rev["id"])
        self.assertEqual(store.get_topic(self.conn, "owner-a", topic_id=mid)["content"], "主人喜欢蓝色")
        active = store.list_memory_items(self.conn, "owner-a", topic_id=mid, statuses=("active",))
        self.assertEqual([a["content"] for a in active], ["主人喜欢蓝色"])
        self.assertEqual(self.query("白色"), [])
        self.assertTrue(any("蓝色" in (h.get("content") or "") for h in self.query("蓝色")))
        self.assertIn("蓝色", self.manager.profile("owner-a")["summary"])
        self.assertNotIn("白色", self.manager.profile("owner-a")["summary"])

    def test_search_memory_items_does_not_truncate_bm25_best_before_ranking(self):
        mid = self.add_topic("preferences", "蓝色")
        self.conn.execute(
            "UPDATE memory_items SET importance=0.1, confidence=0.9, updated_at=1 WHERE content='蓝色'"
        )
        filler = " ".join("无关填充词%d" % i for i in range(60))
        for i in range(40):
            store.create_memory_item(self.conn, "owner-a", mid, "蓝色 %s 编号%d" % (filler, i),
                                     importance=0.95, confidence=0.9)
        self.conn.commit()
        results = store.search_memory_items(self.conn, "owner-a", "蓝色", limit=20)
        self.assertEqual(len(results), 20)
        self.assertEqual(results[0]["content"], "蓝色")

    def test_reorganize_multi_atom_topic_uses_items_array(self):
        mid = self.add_topic("preferences", "我喜欢蓝色")
        store.append_to_topic(self.conn, "owner-a", mid, "我住在常州")
        self.conn.commit()
        seen = {}

        async def fake_model(owner, prompt):
            seen["prompt"] = prompt
            return json.dumps({
                "items": ["我喜欢蓝色", "我住在常州", "我喜欢浅蓝色"],
                "summary": "颜色与住址偏好", "importance": 0.7, "confidence": 0.9,
            }, ensure_ascii=False), None

        self.manager._call_model = fake_model
        result = asyncio.run(self.manager.reorganize_topic("owner-a", mid))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["items_count"], 3)
        self.assertIn("我喜欢蓝色", seen["prompt"])
        self.assertIn("我住在常州", seen["prompt"])
        active = store.list_memory_items(self.conn, "owner-a", topic_id=mid, statuses=("active",))
        self.assertEqual(sorted(a["content"] for a in active),
                         sorted(["我喜欢蓝色", "我住在常州", "我喜欢浅蓝色"]))
        superseded = self.conn.execute(
            "SELECT COUNT(*) FROM memory_items WHERE topic_id=? AND status='superseded'", (mid,)
        ).fetchone()[0]
        self.assertGreaterEqual(superseded, 0)
        self.assertEqual(set(self.manager.profile("owner-a")["summary"].splitlines()[1:2]) != set(), True)

    def test_migration_preserves_source_type_and_message_id(self):
        # 手工模拟 1.6.32 旧库：只有主题与 memory_sources，没有原子表。
        old_dir = tempfile.TemporaryDirectory()
        self.addCleanup(old_dir.cleanup)
        old_path = os.path.join(old_dir.name, "old.db")
        raw = sqlite3.connect(old_path)
        raw.execute(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "conversation_id TEXT, role TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL, "
            "source_message_id TEXT)"
        )
        store.ensure_schema(raw)
        raw.execute("INSERT INTO messages(conversation_id,role,text,ts) VALUES('conv-a','user','我喜欢蓝色',1000)")
        raw.execute(
            "INSERT INTO memory_topics(owner_umo,scope_type,scope_id,topic_key,topic_name,content,summary,"
            "importance,confidence,status,created_at,updated_at) VALUES"
            "('owner-a','user','','preferences','偏好','我喜欢蓝色','我喜欢蓝色',0.8,0.9,'active',1000,1000)"
        )
        mid = raw.execute("SELECT id FROM memory_topics").fetchone()[0]
        raw.execute(
            "INSERT INTO memory_sources(memory_id,message_id,conversation_id,source_type,detail,created_at) "
            "VALUES(?,?,?,?,?,?)", (mid, 1, "conv-a", "explicit", "", 1000)
        )
        for table in ("memory_item_fts", "memory_item_sources", "memory_item_revisions", "memory_items"):
            raw.execute("DROP TABLE IF EXISTS " + table)
        raw.commit()
        raw.close()

        upgraded = sqlite3.connect(old_path)
        upgraded.row_factory = sqlite3.Row
        store.ensure_schema(upgraded)
        atom = upgraded.execute("SELECT content, source_type, legacy FROM memory_items").fetchone()
        self.assertEqual(atom["content"], "我喜欢蓝色")
        self.assertEqual(atom["source_type"], "explicit")
        self.assertEqual(atom["legacy"], 1)
        src = upgraded.execute(
            "SELECT message_id, conversation_id, source_type, source_ts FROM memory_item_sources"
        ).fetchone()
        self.assertEqual((src["message_id"], src["conversation_id"], src["source_type"], src["source_ts"]),
                         (1, "conv-a", "explicit", 1000))
        upgraded.close()

    def test_atomic_hit_evidence_uses_item_sources_and_budget(self):
        self.conn.execute(
            "INSERT INTO messages(conversation_id,role,text,ts) VALUES('conv-a','user','我喜欢蓝色并且住在常州',1000)"
        )
        mid = self.add_topic("preferences", "我喜欢蓝色", message_id=1, conv="conv-a", ts=1000)
        self.conn.commit()
        hits = self.query("蓝色", source_context_enabled=True, source_context_radius=0,
                          source_context_limit=1, max_chars=800)
        atom_hit = next(h for h in hits if h.get("kind") == "item")
        self.assertTrue(atom_hit.get("sources"))
        self.assertIn("我喜欢蓝色并且住在常州", atom_hit.get("_evidence_line") or "")
        evidence_chars = sum(len(h.get("_evidence_line") or "") for h in hits)
        self.assertLessEqual(evidence_chars, 200)

    def test_append_to_legacy_multiline_topic_splits_all_lines(self):
        mid = self.add_topic("projects", "第一行事实\n第二行事实")
        self.conn.commit()
        store.append_to_topic(self.conn, "owner-a", mid, "第三行事实")
        self.conn.commit()
        active = store.list_memory_items(self.conn, "owner-a", topic_id=mid, statuses=("active",))
        self.assertEqual(sorted(a["content"] for a in active),
                         sorted(["第一行事实", "第二行事实", "第三行事实"]))

    def test_item_edit_mute_and_archive_refresh_topic_mirror(self):
        mid = self.add_topic("preferences", "我喜欢蓝色")
        store.append_to_topic(self.conn, "owner-a", mid, "我喜欢白色")
        self.conn.commit()
        atoms = store.list_memory_items(self.conn, "owner-a", topic_id=mid, statuses=("active",))
        blue = next(a for a in atoms if "蓝" in a["content"])

        res = self.manager.save_memory_item("owner-a", blue["id"], "我喜欢深蓝色")
        self.assertTrue(res["ok"], res)
        mirror = store.get_topic(self.conn, "owner-a", topic_id=mid)["content"]
        self.assertEqual(set(mirror.splitlines()), {"我喜欢深蓝色", "我喜欢白色"})

        self.manager.action_memory_item("owner-a", blue["id"], "mute")
        self.assertEqual(store.get_topic(self.conn, "owner-a", topic_id=mid)["content"], "我喜欢白色")

        self.manager.action_memory_item("owner-a", blue["id"], "unmute")
        mirror = store.get_topic(self.conn, "owner-a", topic_id=mid)["content"]
        self.assertEqual(set(mirror.splitlines()), {"我喜欢深蓝色", "我喜欢白色"})

        self.manager.action_memory_item("owner-a", blue["id"], "archive")
        self.assertEqual(store.get_topic(self.conn, "owner-a", topic_id=mid)["content"], "我喜欢白色")

    def test_export_all_includes_atomic_items_sources_and_revisions(self):
        mid = self.add_topic("preferences", "我喜欢蓝色", message_id=1, conv="conv-a")
        self.conn.commit()
        result = self.manager.export_all("owner-a")
        self.assertTrue(result["ok"], result)
        data = result["data"]
        self.assertEqual(data["version"], "1.6.34")
        self.assertEqual(len(data["items"]), 1)
        atom = data["items"][0]
        self.assertEqual(atom["content"], "我喜欢蓝色")
        self.assertEqual(len(atom["sources"]), 1)
        self.assertGreaterEqual(len(atom["revisions"]), 1)
        self.assertNotIn("owner_umo", atom)

    def test_reorganize_parse_supports_legacy_content_only_output(self):
        parsed = extractor.parse_reorganize_result(
            json.dumps({"content": "第一件事\n第二件事", "summary": "两件事", "importance": 0.5,
                        "confidence": 0.8}, ensure_ascii=False)
        )
        self.assertEqual(parsed["items"], ["第一件事", "第二件事"])
        self.assertEqual(parsed["content"], "第一件事\n第二件事")
        prompt = extractor.build_reorganize_prompt({"topic_name": "偏好", "topic_key": "pref",
                                                    "content": "我喜欢蓝色"})
        self.assertIn('"items"', prompt)
        self.assertIn("原子", prompt)


if __name__ == "__main__":
    unittest.main()