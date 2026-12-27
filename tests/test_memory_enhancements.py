# -*- coding: utf-8 -*-
"""Offline regression tests for v1.6.33 memory architecture and v1.6.32 fixes."""

import json
import os
import sqlite3
import tempfile
import unittest

from memory import extractor, retriever, store
from memory.manager import MemoryManager
from memory.schemas import validate_candidate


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


class MemoryEnhancementTests(unittest.TestCase):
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

    def tearDown(self):
        try:
            self.conn.close()
        except Exception:
            pass
        self.temp.cleanup()

    def add_topic(self, key, content, message_id=None, conv="conv-a"):
        mid, _ = store.create_topic(
            self.conn, "owner-a", key, key, content,
            importance=0.6, confidence=0.9, source_type="explicit",
            message_id=message_id, conversation_id=conv, ts=1000,
        )
        return mid

    def test_extract_prompt_teaches_update_vs_conflict(self):
        prompt = extractor.build_extract_prompt(
            [("user", "我现在更喜欢白色，之前喜欢蓝色是旧偏好。")],
            [{"topic_key": "preferences", "topic_name": "兴趣偏好", "content": "主人喜欢蓝色"}],
        )
        self.assertIn('"update"', prompt)
        self.assertIn("不要擅自覆盖", prompt)
        item = validate_candidate({
            "topic_key": "preferences", "topic_name": "兴趣偏好", "content": "主人现在更喜欢白色",
            "source_type": "explicit", "importance": 0.8, "confidence": 0.9, "action": "update",
        })
        self.assertEqual(item["action"], "update")

    def test_explicit_update_replaces_current_and_preserves_revision(self):
        self.conn.execute(
            "INSERT INTO messages(conversation_id, role, text, ts) VALUES('conv-a','user','我现在更喜欢白色',2000)"
        )
        old_id = self.add_topic("preferences", "主人喜欢蓝色")
        self.conn.commit()
        plugin = _FakePlugin(self.db_path, {"memory_fact_update_auto": True})
        manager = MemoryManager(plugin)
        stats = manager._apply_items(
            "owner-a", [{"conversation_id": "conv-a", "message_id": 1}],
            [{
                "topic_key": "preferences", "topic_name": "preferences",
                "content": "主人现在更喜欢白色", "source_type": "explicit",
                "importance": 0.8, "confidence": 0.9, "action": "update", "reason": "明确纠正",
                "source_message_id": 1,
            }],
        )
        self.assertEqual(stats["updated"], 1)
        topic = store.get_topic(self.conn, "owner-a", topic_id=old_id)
        self.assertEqual(topic["content"], "主人现在更喜欢白色")
        revisions = store.list_revisions(self.conn, memory_id=old_id, limit=5)
        self.assertTrue(any(r.get("old_content") == "主人喜欢蓝色" and
                            r.get("new_content") == "主人现在更喜欢白色" for r in revisions))

    def test_uncertain_update_becomes_conflict(self):
        self.conn.execute(
            "INSERT INTO messages(conversation_id, role, text, ts) VALUES('conv-a','user','也许以后会喜欢白色',2000)"
        )
        self.add_topic("preferences", "主人喜欢蓝色")
        self.conn.commit()
        manager = MemoryManager(_FakePlugin(self.db_path, {"memory_fact_update_auto": True}))
        stats = manager._apply_items(
            "owner-a", [{"conversation_id": "conv-a", "message_id": 1}],
            [{
                "topic_key": "preferences", "topic_name": "preferences",
                "content": "主人也许以后会喜欢白色", "source_type": "inferred",
                "importance": 0.5, "confidence": 0.55, "action": "update", "reason": "不确定",
            }],
        )
        self.assertEqual(stats["conflicts"], 1)
        self.assertEqual(store.get_topic(self.conn, "owner-a", topic_key="preferences")["content"], "主人喜欢蓝色")
        pending = store.list_candidates(self.conn, "owner-a", statuses=("conflict",), limit=10)
        self.assertEqual(len(pending), 1)

    def test_extracted_fact_uses_its_own_candidate_source(self):
        self.conn.executemany(
            "INSERT INTO messages(conversation_id, role, text, ts) VALUES(?,?,?,?)",
            [
                ("conv-a", "user", "A 会话提出的项目", 1000),
                ("conv-b", "user", "B 会话提出的项目", 2000),
            ],
        )
        self.conn.commit()
        manager = MemoryManager(_FakePlugin(self.db_path))
        stats = manager._apply_items(
            "owner-a",
            [
                {"id": 101, "conversation_id": "conv-a", "message_id": 1},
                {"id": 202, "conversation_id": "conv-b", "message_id": 2},
            ],
            [{
                "topic_key": "projects", "topic_name": "项目", "content": "主人正在开发 B 项目",
                "source_type": "explicit", "importance": 0.7, "confidence": 0.9,
                "action": "add", "reason": "候选 B", "source_candidate_id": 202,
            }],
        )
        self.assertEqual(stats["created"], 1)
        source = self.conn.execute(
            "SELECT message_id, conversation_id, created_at FROM memory_sources WHERE memory_id=("
            "SELECT id FROM memory_topics WHERE owner_umo='owner-a' AND topic_key='projects')"
        ).fetchone()
        self.assertEqual(source, (2, "conv-b", 2000))

    def test_bounded_multi_hop_relation_recall(self):
        a = self.add_topic("project_alpha", "项目 Alpha 使用 Python")
        b = self.add_topic("project_beta", "长期迭代任务需要稳定部署")
        c = self.add_topic("project_gamma", "长期构建任务需要持续维护")
        store.add_relation(self.conn, "owner-a", a, b, confidence=1.0, ts=1000)
        store.add_relation(self.conn, "owner-a", b, a, confidence=1.0, ts=1000)
        store.add_relation(self.conn, "owner-a", b, c, confidence=1.0, ts=1000)
        store.add_relation(self.conn, "owner-a", c, b, confidence=1.0, ts=1000)
        self.conn.commit()
        hits = retriever.retrieve(
            self.conn, "owner-a", "Alpha Python", top_k=5, min_score=0.05,
            related_enabled=True, related_limit=2, related_depth=2,
            source_context_enabled=False,
        )
        by_id = {int(h["id"]): h for h in hits}
        self.assertIn(a, by_id)
        self.assertIn(b, by_id)
        self.assertIn(c, by_id)
        self.assertEqual(by_id[b]["relation_depth"], 1)
        self.assertEqual(by_id[c]["relation_depth"], 2)

    def test_source_context_never_crosses_conversation(self):
        rows = [
            ("conv-a", "user", "A 会话前文", 100),
            ("conv-b", "user", "绝不能混入的 B 会话内容", 110),
            ("conv-a", "assistant", "A 会话来源原文", 120),
            ("conv-b", "assistant", "B 会话其他内容", 130),
            ("conv-a", "user", "A 会话后文", 140),
        ]
        self.conn.executemany(
            "INSERT INTO messages(conversation_id, role, text, ts) VALUES(?,?,?,?)", rows
        )
        mid = self.add_topic("project_alpha", "A 会话项目记忆", message_id=3, conv="conv-a")
        self.conn.commit()
        contexts = store.source_contexts(self.conn, mid, limit=1, radius=1, max_chars=220)
        self.assertEqual(len(contexts), 1)
        texts = " ".join(m["text"] for m in contexts[0]["messages"])
        self.assertIn("A 会话来源原文", texts)
        self.assertIn("A 会话前文", texts)
        self.assertIn("A 会话后文", texts)
        self.assertNotIn("B 会话", texts)




    def test_source_context_skips_mismatched_source_conversation(self):
        self.conn.executemany(
            "INSERT INTO messages(conversation_id, role, text, ts) VALUES(?,?,?,?)",
            [("conv-a", "user", "原始内容属于 A", 100),
             ("conv-b", "assistant", "不能错误拼到 A 的来源", 110)],
        )
        mid = self.add_topic("project_alpha", "来源会话不匹配测试", message_id=1, conv="conv-b")
        self.conn.commit()
        contexts = store.source_contexts(self.conn, mid, limit=1, radius=1, max_chars=220)
        self.assertEqual(contexts, [])

    def test_manual_conflict_accept_uses_original_message_timestamp(self):
        self.conn.execute(
            "INSERT INTO messages(conversation_id, role, text, ts) VALUES('conv-a','user','我现在改用 Go',4000)"
        )
        mid = self.add_topic("projects", "主人之前用 Python")
        payload = {
            "topic_key": "projects", "topic_name": "项目", "content": "主人现在改用 Go",
            "source_type": "explicit", "importance": 0.8, "confidence": 0.95,
            "action": "update", "reason": "明确更新",
        }
        candidate_id = store.add_candidate(
            self.conn, "owner-a", "主人现在改用 Go", candidate_type="conflict", status="conflict",
            conversation_id="conv-a", message_id=1, payload=json.dumps(payload, ensure_ascii=False),
            ts=5000,
        )
        self.conn.commit()
        manager = MemoryManager(_FakePlugin(self.db_path))
        result = manager.resolve_conflict("owner-a", candidate_id, True)
        self.assertTrue(result["ok"], result)
        source_time = self.conn.execute(
            "SELECT created_at FROM memory_sources WHERE memory_id=? ORDER BY id DESC LIMIT 1", (mid,)
        ).fetchone()[0]
        self.assertEqual(source_time, 4000)
        self.assertEqual(store.get_topic(self.conn, "owner-a", topic_id=mid)["content"], "主人现在改用 Go")

    def test_time_only_query_can_recall_by_source_timestamp(self):
        self.conn.execute(
            "INSERT INTO messages(conversation_id, role, text, ts) VALUES('conv-a','user','当时发生的项目事件',1700000000)"
        )
        mid = self.add_topic("old_event", "一个没有日期关键词的事件记忆", message_id=1, conv="conv-a")
        # Earlier versions recorded processing time; temporal retrieval should prefer the source message ts.
        self.conn.execute("UPDATE memory_sources SET created_at=? WHERE memory_id=?", (1800000000, mid))
        self.conn.commit()
        # Use an explicit date that covers the source timestamp; no lexical token is needed.
        local_source_date = __import__("datetime").datetime.fromtimestamp(1700000000).strftime("%Y-%m-%d")
        hits = retriever.retrieve(
            self.conn, "owner-a", local_source_date, top_k=5, min_score=0.05,
            related_enabled=False, source_context_enabled=False,
        )
        self.assertIn(mid, {int(hit["id"]) for hit in hits})


    def test_explicit_update_is_not_mistaken_for_substring_duplicate(self):
        self.conn.execute(
            "INSERT INTO messages(conversation_id, role, text, ts) VALUES('conv-a','user','现在以浅蓝色为准',3000)"
        )
        old_id = self.add_topic("preferences", "历史：蓝色；当前：浅蓝色")
        self.conn.commit()
        manager = MemoryManager(_FakePlugin(self.db_path, {"memory_fact_update_auto": True}))
        stats = manager._apply_items(
            "owner-a", [{"conversation_id": "conv-a", "message_id": 1}],
            [{
                "topic_key": "preferences", "topic_name": "preferences",
                "content": "当前：浅蓝色", "source_type": "explicit",
                "importance": 0.8, "confidence": 0.9, "action": "update",
                "reason": "主人明确更新偏好", "source_message_id": 1,
            }],
        )
        # 多行主题不会自动整块替换，防止把同主题其它事实一并丢失。
        self.assertEqual(stats["conflicts"], 1)
        self.assertEqual(store.get_topic(self.conn, "owner-a", topic_id=old_id)["content"],
                         "历史：蓝色；当前：浅蓝色")

    def test_append_dedup_does_not_drop_distinct_longer_fact(self):
        mid = self.add_topic("preferences", "主人喜欢蓝色")
        result = store.append_to_topic(self.conn, "owner-a", mid, "主人喜欢蓝色，也喜欢白色")
        self.assertEqual(result, "appended")
        content = store.get_topic(self.conn, "owner-a", topic_id=mid)["content"]
        self.assertIn("也喜欢白色", content)

    def test_append_dedup_ignores_bullet_and_whitespace_variants(self):
        mid = self.add_topic("preferences", "主人喜欢蓝色")
        result = store.append_to_topic(self.conn, "owner-a", mid, "- 主人 喜欢 蓝色")
        self.assertEqual(result, "duplicate")


    def test_atomic_items_schema_migration_is_idempotent_and_preserves_legacy_topic(self):
        mid = self.add_topic("single_fact", "主人喜欢安静的环境")
        multi = self.add_topic("multi_fact", "主人喜欢蓝色\n主人使用 Linux")
        self.conn.commit()
        store.ensure_schema(self.conn)
        store.ensure_schema(self.conn)
        one = store.list_memory_items(self.conn, "owner-a", topic_id=mid)
        many = store.list_memory_items(self.conn, "owner-a", topic_id=multi)
        self.assertEqual(len(one), 1)
        self.assertEqual(len(many), 0)
        self.assertEqual(store.get_topic(self.conn, "owner-a", topic_id=multi)["content"], "主人喜欢蓝色\n主人使用 Linux")

    def test_new_topic_and_append_create_independent_atomic_items(self):
        mid = self.add_topic("atomic_test", "主人正在开发记忆插件")
        result = store.append_to_topic(self.conn, "owner-a", mid, "主人使用低配 ARM 设备")
        self.assertEqual(result, "appended")
        rows = store.list_memory_items(self.conn, "owner-a", topic_id=mid)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({r["content_hash"] for r in rows}), 2)

    def test_atomic_item_search_returns_item_level_hits(self):
        mid = self.add_topic("item_search", "主人正在开发 Python 插件")
        hits = retriever.retrieve(self.conn, "owner-a", "Python 插件", top_k=4, min_score=.05,
                                  related_enabled=False, source_context_enabled=False)
        self.assertTrue(any(h.get("kind") == "item" and h.get("content") == "主人正在开发 Python 插件" for h in hits))


    def test_retrieval_regression_set_30_queries(self):
        cases = [
            ("Python plugin", "主人正在开发 Python plugin"),
            ("Linux server", "主人使用 Linux server"),
            ("ARMv7 device", "主人测试 ARMv7 device"),
            ("SQLite database", "项目使用 SQLite database"),
            ("memory cache", "主人优化 memory cache"),
            ("Android download", "主人研究 Android download"),
            ("OpenClash gaming", "主人配置 OpenClash gaming"),
            ("Google Play", "主人遇到 Google Play 下载问题"),
            ("embedding provider", "项目接入 embedding provider"),
            ("FTS5 search", "项目使用 FTS5 search"),
            ("BM25 ranking", "检索计划加入 BM25 ranking"),
            ("MMR dedup", "检索计划使用 MMR dedup"),
            ("source tracing", "记忆需要 source tracing"),
            ("backup migration", "数据库必须 backup migration"),
            ("WebUI editor", "记忆中心需要 WebUI editor"),
            ("function calling", "本地模型 function calling 能力有限"),
            ("low memory", "服务器 low memory 只有 1GB"),
            ("CPU optimization", "插件关注 CPU optimization"),
            ("long term plan", "主人制定 long term plan"),
            ("conversation history", "插件保存 conversation history"),
            ("Tokyo trip", "主人计划 Tokyo trip"),
            ("image upload", "MemoryChat 支持 image upload"),
            ("Jetpack Compose", "Android App 使用 Jetpack Compose"),
            ("user profile", "记忆心维护 user profile"),
            ("validity period", "原子事实支持 validity period"),
            ("superseded chain", "事实更新建立 superseded chain"),
            ("rolling summary", "原始聊天生成 rolling summary"),
            ("retrieval feedback", "检索记录 retrieval feedback"),
            ("float32 BLOB", "Embedding 使用 float32 BLOB"),
            ("LRU cache", "Embedding LRU cache 限制内存占用"),
        ]
        for index, (query, fact) in enumerate(cases):
            self.add_topic("regression_%02d" % index, fact)
        self.conn.commit()
        for query, expected in cases:
            hits = retriever.retrieve(self.conn, "owner-a", query, top_k=5, min_score=.05,
                                      related_enabled=False, source_context_enabled=False)
            self.assertTrue(any(expected in str(hit.get("content") or "") for hit in hits), query)
        empty = retriever.retrieve(self.conn, "owner-a", "underwater astronomy nebula", top_k=5,
                                   min_score=.15, related_enabled=False, source_context_enabled=False)
        self.assertEqual(empty, [])

    def test_direct_candidate_is_not_downgraded_by_relation_expansion(self):
        a = self.add_topic("direct_seed", "独特种子词 AlphaSeed")
        b = self.add_topic("direct_neighbour", "独特直接命中词 BetaDirect")
        store.add_relation(self.conn, "owner-a", a, b, confidence=1.0, ts=1000)
        store.add_relation(self.conn, "owner-a", b, a, confidence=1.0, ts=1000)
        self.conn.commit()
        hits = retriever.retrieve(self.conn, "owner-a", "AlphaSeed BetaDirect", top_k=5, min_score=.01,
                                  related_enabled=True, related_limit=2, related_depth=2,
                                  source_context_enabled=False)
        direct = [h for h in hits if int(h.get("id") or 0) == b]
        self.assertTrue(direct)
        self.assertFalse(direct[0].get("related"))



    def test_first_atomic_schema_upgrade_creates_sqlite_backup(self):
        backup_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(backup_dir.name, "legacy.db")
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE memory_topics (id INTEGER PRIMARY KEY, owner_umo TEXT, scope_type TEXT, scope_id TEXT, topic_key TEXT, topic_name TEXT, content TEXT, summary TEXT, importance REAL, confidence REAL, status TEXT, created_at INTEGER, updated_at INTEGER)")
        conn.execute("INSERT INTO memory_topics VALUES(1,'owner-a','user','','old','旧主题','旧内容','旧内容',0.5,0.8,'active',1,1)")
        conn.commit()
        store.ensure_schema(conn)
        conn.close()
        backup_path = db_path + ".pre-1.6.33.bak"
        self.assertTrue(os.path.exists(backup_path))
        backup = sqlite3.connect(backup_path)
        self.assertEqual(backup.execute("SELECT content FROM memory_topics WHERE id=1").fetchone()[0], "旧内容")
        backup.close()
        backup_dir.cleanup()



    def test_manual_update_accept_keeps_other_facts_in_same_topic(self):
        self.conn.execute("INSERT INTO messages(conversation_id,role,text,ts) VALUES('conv-a','user','我现在更喜欢白色',6000)")
        mid = self.add_topic("preferences", "主人喜欢蓝色\n主人喜欢安静")
        payload = {"topic_key": "preferences", "topic_name": "兴趣偏好", "content": "主人现在更喜欢白色",
                   "source_type": "explicit", "importance": .8, "confidence": .95,
                   "action": "update", "reason": "明确纠正"}
        cid = store.add_candidate(self.conn, "owner-a", "主人现在更喜欢白色", candidate_type="conflict",
                                  status="conflict", conversation_id="conv-a", message_id=1,
                                  payload=json.dumps(payload, ensure_ascii=False), ts=6100)
        self.conn.commit()
        manager = MemoryManager(_FakePlugin(self.db_path))
        result = manager.resolve_conflict("owner-a", cid, True)
        self.assertTrue(result["ok"], result)
        content = store.get_topic(self.conn, "owner-a", topic_id=mid)["content"]
        self.assertIn("主人喜欢蓝色", content)
        self.assertIn("主人喜欢安静", content)
        self.assertIn("主人现在更喜欢白色", content)



    def test_single_fact_update_creates_supersession_chain(self):
        mid = self.add_topic("preferences", "主人喜欢蓝色")
        old_item = store.list_memory_items(self.conn, "owner-a", topic_id=mid)[0]
        self.conn.execute("INSERT INTO messages(conversation_id,role,text,ts) VALUES('conv-a','user','现在更喜欢白色',7000)")
        self.conn.commit()
        manager = MemoryManager(_FakePlugin(self.db_path, {"memory_fact_update_auto": True}))
        stats = manager._apply_items(
            "owner-a", [{"conversation_id": "conv-a", "message_id": 1}],
            [{"topic_key": "preferences", "topic_name": "兴趣偏好", "content": "主人现在更喜欢白色",
              "source_type": "explicit", "importance": .8, "confidence": .95,
              "action": "update", "reason": "明确纠正", "source_message_id": 1}],
        )
        self.assertEqual(stats["updated"], 1)
        atoms = store.list_memory_items(self.conn, "owner-a", topic_id=mid, statuses=("active", "superseded"))
        old = self.conn.execute("SELECT status,valid_to,superseded_by FROM memory_items WHERE id=?", (old_item["id"],)).fetchone()
        self.assertEqual(old[0], "superseded")
        self.assertIsNotNone(old[1])
        self.assertIsNotNone(old[2])
        self.assertTrue(any(a["content"] == "主人现在更喜欢白色" and a["status"] == "active" for a in atoms))

    def test_topic_whole_edit_is_blocked_when_multiple_atoms_exist(self):
        mid = self.add_topic("multi_atom", "主人开发 Python 插件")
        store.append_to_topic(self.conn, "owner-a", mid, "主人使用 Linux 服务器")
        self.conn.commit()
        manager = MemoryManager(_FakePlugin(self.db_path))
        result = manager.save_topic("owner-a", mid, {"content": "整段覆盖的新主题正文"})
        self.assertFalse(result["ok"])
        self.assertIn("逐条编辑", result["error"])



    def test_profile_aggregates_atomic_items_without_dropping_topic(self):
        mid = self.add_topic("profile_atoms", "主人正在开发 AstrBot 插件")
        store.append_to_topic(self.conn, "owner-a", mid, "主人偏好轻量本地检索")
        self.conn.commit()
        manager = MemoryManager(_FakePlugin(self.db_path))
        profile = manager.profile("owner-a")
        self.assertTrue(profile["ok"], profile)
        entry = next(x for x in profile["topics"] if x["topic_key"] == "profile_atoms")
        self.assertGreaterEqual(len(entry["items"]), 2)
        self.assertIn("轻量本地检索", entry["summary"])



    def test_manual_update_replaces_only_matching_atom_in_multi_fact_topic(self):
        mid = self.add_topic("projects", "主人开发 Python 插件")
        store.append_to_topic(self.conn, "owner-a", mid, "主人使用 Linux 服务器")
        atoms = store.list_memory_items(self.conn, "owner-a", topic_id=mid)
        old_python = next(a for a in atoms if a["content"] == "主人开发 Python 插件")
        payload = {"topic_key": "projects", "topic_name": "项目", "content": "主人开发 Rust 插件",
                   "source_type": "explicit", "importance": .8, "confidence": .95,
                   "action": "update", "reason": "明确更新"}
        cid = store.add_candidate(self.conn, "owner-a", "主人开发 Rust 插件", candidate_type="conflict",
                                  status="conflict", conversation_id="conv-a", payload=json.dumps(payload, ensure_ascii=False), ts=8000)
        self.conn.commit()
        result = MemoryManager(_FakePlugin(self.db_path)).resolve_conflict("owner-a", cid, True)
        self.assertTrue(result["ok"], result)
        active = store.list_memory_items(self.conn, "owner-a", topic_id=mid, statuses=("active",))
        superseded = self.conn.execute("SELECT status,superseded_by FROM memory_items WHERE id=?", (old_python["id"],)).fetchone()
        self.assertEqual(superseded[0], "superseded")
        self.assertIsNotNone(superseded[1])
        self.assertTrue(any(a["content"] == "主人开发 Rust 插件" for a in active))
        self.assertTrue(any(a["content"] == "主人使用 Linux 服务器" for a in active))



    def test_source_evidence_shares_25_percent_global_budget(self):
        for i in range(3):
            self.conn.execute("INSERT INTO messages(conversation_id,role,text,ts) VALUES('conv-a','user',?,?)",
                              ("Python plugin evidence source %d with enough text to test budget" % i, 9000 + i))
            self.add_topic("evidence_%d" % i, "主人开发 Python plugin evidence project %d" % i,
                           message_id=i + 1, conv="conv-a")
        self.conn.commit()
        hits = retriever.retrieve(self.conn, "owner-a", "Python plugin evidence", top_k=3, max_chars=400,
                                  min_score=.01, related_enabled=False, source_context_enabled=True,
                                  source_context_radius=1, source_context_limit=1)
        evidence_chars = sum(len(h.get("_evidence_line") or "") for h in hits)
        self.assertLessEqual(evidence_chars, 100)



if __name__ == "__main__":
    unittest.main()
