# -*- coding: utf-8 -*-
"""v1.6.0 长期记忆核心自检（独立临时目录，不碰真实数据）。

覆盖：旧库向前兼容迁移、主题创建/追加去重、版本历史与恢复、来源记录、
冲突谨慎/自动模式、用户隔离、FTS/回退检索与注入转义、整理失败退回待整理、
并发采集、归档/删除/恢复、单主题重新整理、导出与关系图。

用法: python tests/test_memory_core.py
"""
import asyncio
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from memory import MemoryManager, extractor, retriever, store  # noqa: E402
from memory.schemas import validate_candidate  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", name, extra))
    if not ok:
        FAILS.append(name)


class FakeProvider:
    def __init__(self):
        self.reply = "[]"
        self.error = None
        self.calls = 0

    async def text_chat(self, prompt="", **kw):
        self.calls += 1
        if self.error:
            raise RuntimeError(self.error)
        return types.SimpleNamespace(completion_text=self.reply)


class FakePlugin:
    def __init__(self, base, cfg=None):
        self.base = base
        self.cfg = dict(cfg or {})
        self.provider = FakeProvider()
        self.context = types.SimpleNamespace(
            provider_manager=types.SimpleNamespace(get_provider_by_id=self._gp),
            get_using_provider_async=self._using,
            get_using_provider=self._using_sync,
        )

    async def _gp(self, pid):
        return self.provider

    async def _using(self, umo=None):
        return self.provider

    def _using_sync(self, umo=None):
        return self.provider

    def _cfg(self, key, default=None):
        return self.cfg.get(key, default)

    def _local_base_dir(self):
        return self.base

    def _local_db_path(self, owner):
        import hashlib
        tag = hashlib.sha1(str(owner).encode("utf-8")).hexdigest()[:12]
        return os.path.join(self.base, "history_%s.db" % tag)

    def _local_db(self, owner):
        conn = sqlite3.connect(self._local_db_path(owner), timeout=5)
        conn.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                     "conversation_id TEXT, role TEXT, text TEXT, ts REAL)")
        conn.execute("CREATE TABLE IF NOT EXISTS facts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                     "fact TEXT NOT NULL, keywords TEXT NOT NULL DEFAULT '', verified INTEGER NOT NULL DEFAULT 0, "
                     "ts REAL NOT NULL)")
        store.ensure_schema(conn)
        return conn


def tmpdir():
    # 临时库目录：优先 PMB_TEST_TMP（本机测试时指向 E 盘），否则用系统临时目录
    parent = os.environ.get("PMB_TEST_TMP") or os.path.join(tempfile.gettempdir(), "pmb_mem_tests")
    os.makedirs(parent, exist_ok=True)
    return tempfile.mkdtemp(prefix="pmb_mem_", dir=parent)


def main():
    base = tmpdir()
    try:
        run_all(base)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print("\n==== %s ====" % ("ALL PASS" if not FAILS else "FAILED: " + ", ".join(FAILS)))
    return 1 if FAILS else 0


def run_all(base):
    plugin = FakePlugin(base, {"memory_conflict_mode": "cautious"})
    mem = MemoryManager(plugin)
    owner = "aiocqhttp:FriendMessage:10001"
    other = "aiocqhttp:FriendMessage:20002"

    # 1. 旧库向前兼容迁移：只含 messages/facts 的旧库，补建新表且旧数据原样保留
    old_path = plugin._local_db_path(owner)
    conn = sqlite3.connect(old_path)
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT, "
                 "role TEXT, text TEXT, ts REAL)")
    conn.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY AUTOINCREMENT, fact TEXT NOT NULL, "
                 "keywords TEXT NOT NULL DEFAULT '', verified INTEGER NOT NULL DEFAULT 0, ts REAL NOT NULL)")
    conn.execute("INSERT INTO messages(conversation_id, role, text, ts) VALUES('c1','user','旧消息：我喜欢喝乌龙茶',1.0)")
    conn.execute("INSERT INTO facts(fact, keywords, ts) VALUES('旧事实','旧',1.0)")
    conn.commit()
    conn.close()
    conn = plugin._local_db(owner)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    ok = {"messages", "facts", "memory_topics", "memory_sources", "memory_revisions",
          "memory_candidates", "memory_relations", "memory_working", "memory_meta"} <= tables
    check("旧库迁移：新表补建且旧表保留", ok)
    check("旧库迁移：旧消息未改动", conn.execute("SELECT text FROM messages WHERE id=1").fetchone()[0].endswith("乌龙茶"))
    check("FTS5 可用", store.fts_available(conn))
    conn.close()

    # 1.1 v1.6.0 已有数据库：只给版本表添加主题名称字段
    legacy_rev_path = os.path.join(base, "legacy_v160_revision.db")
    legacy_rev = sqlite3.connect(legacy_rev_path)
    legacy_rev.execute("CREATE TABLE memory_revisions (id INTEGER PRIMARY KEY AUTOINCREMENT, memory_id INTEGER NOT NULL, old_content TEXT, new_content TEXT, change_reason TEXT NOT NULL DEFAULT '', changed_by TEXT NOT NULL DEFAULT 'plugin', changed_at INTEGER NOT NULL)")
    legacy_rev.execute("INSERT INTO memory_revisions(memory_id, old_content, new_content, change_reason, changed_by, changed_at) VALUES(1,'旧内容','新内容','legacy','plugin',1)")
    legacy_rev.commit()
    store.ensure_schema(legacy_rev)
    rev_cols = {r[1] for r in legacy_rev.execute("PRAGMA table_info(memory_revisions)")}
    legacy_row = legacy_rev.execute("SELECT old_content,new_content,old_topic_name,new_topic_name FROM memory_revisions WHERE id=1").fetchone()
    check("v1.6.0 数据库只增补主题名称版本列", {"old_topic_name", "new_topic_name"} <= rev_cols and legacy_row == ("旧内容", "新内容", None, None), str(legacy_row))
    legacy_rev.close()

    # 2. 创建主题 -> 版本/来源/FTS
    conn = plugin._local_db(owner)
    mid, created = store.create_topic(conn, owner, "preferences", "", "主人喜欢喝乌龙茶。",
                                      importance=0.8, confidence=0.9, source_type="explicit",
                                      conversation_id="c1", reason="test", changed_by="user")
    conn.commit()
    check("创建主题成功", created and mid > 0)
    check("创建即写入 1 条版本", len(store.list_revisions(conn, memory_id=mid)) == 1)
    check("创建即写入 1 条来源", len(store.list_sources(conn, mid)) == 1)
    check("同 key 再建返回已存在", store.create_topic(conn, owner, "preferences", "", "x")[1] is False)

    # 3. 追加去重
    r1 = store.append_to_topic(conn, owner, mid, "主人喜欢喝乌龙茶。", source_type="observed")
    conn.commit()
    r2 = store.append_to_topic(conn, owner, mid, "主人也喜欢喝咖啡。", source_type="observed",
                               conversation_id="c2")
    conn.commit()
    check("追加重复杂内容不写入", r1 == "duplicate")
    check("追加新内容成功", r2 == "appended")
    row = store.get_topic(conn, owner, topic_id=mid)
    check("追加后正文包含新旧两条", "乌龙茶" in row["content"] and "咖啡" in row["content"])
    check("追加产生新版本", len(store.list_revisions(conn, memory_id=mid)) == 2)
    check("追加记录新来源", len(store.list_sources(conn, mid)) == 2)

    # 4. FTS 搜索
    hits = store.search_topics(conn, owner, "乌龙茶")
    check("FTS 中文搜索命中", any(int(h["id"]) == mid for h in hits), str([h["topic_key"] for h in hits]))
    hits2 = store.search_topics(conn, owner, "咖啡")
    check("FTS 第二个关键词命中", any(int(h["id"]) == mid for h in hits2))

    # 5. 版本历史与恢复
    old_rev = store.list_revisions(conn, memory_id=mid, limit=1)[0]
    old_text = old_rev["old_content"] if old_rev["old_content"] is not None else old_rev["new_content"]
    changed = store.update_topic(conn, owner, mid, "主人只喝美式咖啡。", reason="test_update",
                                 changed_by="user", source_type="explicit", conversation_id="c3")
    conn.commit()
    check("修改主题成功", changed is True and "美式" in store.get_topic(conn, owner, topic_id=mid)["content"])
    check("相同内容更新返回 False", store.update_topic(conn, owner, mid, "主人只喝美式咖啡。", reason="noop") is False)
    check("修改写入版本", len(store.list_revisions(conn, memory_id=mid)) == 3)
    revs = store.list_revisions(conn, owner=owner, limit=10, with_topic=True)
    target_rev = [r for r in revs if r.get("old_content") == "主人只喝美式咖啡。"]
    # 恢复“乌龙茶+咖啡”版本：取包含咖啡且 old_content 的版本
    restore_id = None
    for r in revs:
        c = r.get("new_content") or ""
        if "乌龙茶" in c and "咖啡" in c and "美式" not in c:
            restore_id = r["id"]
            break
    ok_restore = False
    if restore_id is not None:
        store.restore_revision(conn, owner, restore_id)
        conn.commit()
        content_now = store.get_topic(conn, owner, topic_id=mid)["content"]
        ok_restore = "乌龙茶" in content_now and "咖啡" not in content_now and "美式" not in content_now
    check("恢复到历史版本成功（撤销该次追加，回到只含乌龙茶）", ok_restore)
    for src in store.list_sources(conn, mid):
        check("来源字段完整", src.get("source_type") in ("explicit", "observed", "inferred"))

    # 6. 用户隔离
    conn2 = plugin._local_db(other)
    check("其它用户看不到该主题", store.list_topics(conn2, other) == [])
    check("其它用户搜索不到", store.search_topics(conn2, other, "乌龙茶") == [])

    # 7. 检索打分与注入转义
    conn3 = plugin._local_db(owner)
    store.create_topic(conn3, owner, "projects", "工作与项目", "主人在做一个叫 <script>& 的插件项目，涉及 FTS5 检索。",
                       importance=0.9, confidence=0.8, source_type="explicit")
    conn3.commit()
    q = "主人在做什么插件项目"
    hits = retriever.retrieve(conn3, owner, q, top_k=4, max_chars=800, min_score=0.15)
    check("按需检索命中 projects", any(h["topic_key"] == "projects" for h in hits),
          str([(h["topic_key"], h["score"]) for h in hits]))
    text = retriever.format_injection(hits)
    check("注入文本带标记与 JSON", "<!--private-memory-topics-->" in text and "<private_memory_topics>" in text)
    check("注入文本转义尖括号", "\\u003cscript\\u003e" in text and "<script>" not in text)
    empty = retriever.retrieve(conn3, owner, "完全无关的词汇zzz", top_k=4, min_score=0.9)
    check("无关内容不注入", empty == [])

    # 8. 检索会更新工作记忆
    inj, hit_info = mem.retrieve_for_injection(owner, "插件项目 FTS5")
    conn3.commit()
    working = store.get_working(conn3, owner)
    check("注入文本非空", bool(inj))
    check("工作记忆记录当前主题/召回事件", bool(working.get("current_topic")) and any(
        e.get("type") == "recall" for e in working.get("recent_events", [])))

    # 9. 归档/恢复
    store.set_topic_status(conn3, owner, mid, "archived", reason="test", changed_by="user")
    conn3.commit()
    check("归档后不在 active 列表", all(int(t["id"]) != mid for t in store.list_topics(conn3, owner, statuses=("active",))))
    check("归档后 FTS 搜不到", all(int(h["id"]) != mid for h in store.search_topics(conn3, owner, "乌龙茶")))
    store.set_topic_status(conn3, owner, mid, "active", reason="test", changed_by="user")
    conn3.commit()
    check("恢复后重新可搜", any(int(h["id"]) == mid for h in store.search_topics(conn3, owner, "乌龙茶")))

    # 10. 候选采集：并发 20 条不丢
    def collect(i):
        mem.collect_turn(owner, "conv%d" % i, "用户消息%d 我喜欢新东西%d" % (i, i),
                         "助手回复%d 好的，记下了" % i, message_id=i)
    threads = [threading.Thread(target=collect, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    conn4 = plugin._local_db(owner)
    n_pending = store.pending_count(conn4, owner)
    check("并发采集 20 条候选全部入库", n_pending == 20, "pending=%d" % n_pending)
    check("候选上限/去重采集：空内容不写入", mem.collect_turn(owner, "c", "", "") is False)

    # 11. 整理失败恢复：模型不可用 -> 候选退回 pending
    plugin.provider.error = "boom"
    res = asyncio.run(mem.organize(owner, manual=True, batch_size=5))
    check("模型失败时整理返回失败", res.get("ok") is False)
    conn4 = plugin._local_db(owner)
    check("模型失败后候选退回 pending", store.pending_count(conn4, owner) == 20,
          "pending=%d" % store.pending_count(conn4, owner))
    check("模型失败不产生新主题", len([t for t in store.list_topics(conn4, owner) if t["topic_key"] == "other"]) == 0)

    # 12. 模型输出不是 JSON -> 退回 pending
    plugin.provider.error = None
    plugin.provider.reply = "抱歉，我无法整理。"
    res = asyncio.run(mem.organize(owner, manual=True, batch_size=5))
    check("非法输出整理返回失败", res.get("ok") is False)
    conn4 = plugin._local_db(owner)
    check("非法输出后候选仍为 pending", store.pending_count(conn4, owner) == 20)

    # 13. 正常整理：创建新主题 + 追加已有主题 + 忽略
    plugin.provider.reply = "```json\n" + json.dumps([
        {"topic_key": "tech_habits", "topic_name": "技术习惯", "content": "主人喜欢用 FTS5 做本地全文检索。",
         "source_type": "explicit", "importance": 0.7, "confidence": 0.9, "action": "add", "reason": "明确偏好"},
        {"topic_key": "preferences", "topic_name": "兴趣偏好", "content": "主人最近开始喝手冲咖啡。",
         "source_type": "observed", "importance": 0.6, "confidence": 0.8, "action": "add", "reason": "新偏好"},
        {"topic_key": "bad", "content": "", "source_type": "explicit", "importance": 0.5, "confidence": 0.5},
        {"topic_key": "x", "content": "无来源类型应被丢弃", "importance": 0.5, "confidence": 0.5},
    ], ensure_ascii=False) + "\n```"
    res = asyncio.run(mem.organize(owner, manual=True, batch_size=8))
    check("正常整理成功", res.get("ok") is True and res.get("processed") == 8 and res.get("created") == 1
          and res.get("appended") == 1 and res.get("invalid") == 2, str(res))
    conn4 = plugin._local_db(owner)
    check("整理后剩余 12 条 pending", store.pending_count(conn4, owner) == 12, str(store.pending_count(conn4, owner)))
    t_tech = store.get_topic(conn4, owner, topic_key="tech_habits")
    check("新建主题内容正确", t_tech is not None and "FTS5" in t_tech["content"])
    t_pref = store.get_topic(conn4, owner, topic_key="preferences")
    check("已有主题被追加而非覆盖", "手冲咖啡" in t_pref["content"] and "乌龙茶" in t_pref["content"])

    # 14. 冲突谨慎模式：不覆盖，进入待确认
    plugin.provider.reply = json.dumps([
        {"topic_key": "preferences", "topic_name": "兴趣偏好", "content": "主人不喝咖啡了。",
         "source_type": "explicit", "importance": 0.8, "confidence": 0.9, "action": "conflict", "reason": "与现有矛盾"},
    ], ensure_ascii=False)
    before = store.get_topic(conn4, owner, topic_key="preferences")["content"]
    res = asyncio.run(mem.organize(owner, manual=True, batch_size=12))
    after = store.get_topic(conn4, owner, topic_key="preferences")["content"]
    check("谨慎模式冲突不直接覆盖", before == after and res.get("conflicts") == 1, str(res))
    conflicts = mem.list_conflicts(owner)
    check("冲突列表可见", conflicts.get("ok") and len(conflicts["conflicts"]) >= 1)
    cid = conflicts["conflicts"][0]["id"]
    # 拒绝冲突
    rej = mem.resolve_conflict(owner, cid, False)
    check("拒绝冲突候选", rej.get("resolved") == "rejected")
    # 再来一次并接受
    plugin.provider.reply = json.dumps([
        {"topic_key": "preferences", "topic_name": "兴趣偏好", "content": "主人不喝咖啡了。",
         "source_type": "explicit", "importance": 0.8, "confidence": 0.9, "action": "conflict", "reason": "变化"},
    ], ensure_ascii=False)
    mem.collect_turn(owner, "c9", "我戒咖啡了", "好的")
    asyncio.run(mem.organize(owner, manual=True, batch_size=12))
    conflicts = mem.list_conflicts(owner)
    if conflicts["conflicts"]:
        acc = mem.resolve_conflict(owner, conflicts["conflicts"][0]["id"], True)
        check("接受冲突后写入主题", acc.get("resolved") == "accepted" and
              "不喝咖啡" in store.get_topic(conn4, owner, topic_key="preferences")["content"])

    # 15. 冲突 auto 模式：explicit 且高可信才自动更新
    plugin.cfg["memory_conflict_mode"] = "auto"
    plugin.provider.reply = json.dumps([
        {"topic_key": "tech_habits", "topic_name": "技术习惯", "content": "主人改用 FTS5 + 关键词混合检索。",
         "source_type": "explicit", "importance": 0.8, "confidence": 0.9, "action": "conflict", "reason": "升级"},
    ], ensure_ascii=False)
    mem.collect_turn(owner, "c10", "我现在用混合检索", "了解")
    res = asyncio.run(mem.organize(owner, manual=True, batch_size=12))
    check("auto 模式高可信冲突自动更新", res.get("updated") == 1, str(res))
    plugin.cfg["memory_conflict_mode"] = "cautious"

    # 16. 单主题重新整理
    plugin.provider.reply = json.dumps({"content": "主人喜欢用 FTS5 + 关键词混合检索。", "summary": "检索方案",
                                        "importance": 0.85, "confidence": 0.9}, ensure_ascii=False)
    reorg = asyncio.run(mem.reorganize_topic(owner, t_tech["id"]))
    check("单主题重新整理写回", reorg.get("ok") and "混合检索" in
          store.get_topic(conn4, owner, topic_id=t_tech["id"])["content"], str(reorg)[:120])

    # 17. 导出 / 关系图 / 搜索 / 历史
    exp = mem.export_all(owner)
    check("导出包含主题/来源/版本/关系", exp.get("ok") and exp["data"]["topics"] and
          "sources" in exp["data"]["topics"][0] and "revisions" in exp["data"]["topics"][0])
    g = mem.graph(owner)
    check("关系图返回节点", g.get("ok") and len(g["nodes"]) >= 2)
    store.add_relation(conn4, owner, t_tech["id"], t_pref["id"], "related", 0.8)
    conn4.commit()
    g2 = mem.graph(owner)
    check("关系边返回", any(int(e["source_memory_id"]) == int(t_tech["id"]) for e in g2["edges"]))

    # 17.1 Claude 式主题导航：相关主题自动建立双向关联，弱相关主题不强行关联
    rel_a, _ = store.create_topic(conn4, owner, "astrbot_project", "AstrBot 项目",
                                  "主人正在开发 AstrBot 记忆心插件，优化长期记忆检索与整理。")
    rel_b, _ = store.create_topic(conn4, owner, "memory_design", "记忆架构",
                                  "主人正在优化 AstrBot 记忆心插件的主题记忆与长期记忆检索。")
    rel_c, _ = store.create_topic(conn4, owner, "tea_preference", "饮茶偏好",
                                  "主人喜欢高山乌龙茶，偏好清香型茶叶。")
    mem._link_related_topics(conn4, owner, rel_a)
    rel_rows = store.list_relations(conn4, owner, limit=1000)
    linked_ab = any(int(r.get("source_memory_id") or 0) == rel_a and int(r.get("target_memory_id") or 0) == rel_b for r in rel_rows)
    linked_ba = any(int(r.get("source_memory_id") or 0) == rel_b and int(r.get("target_memory_id") or 0) == rel_a for r in rel_rows)
    linked_ac = any(int(r.get("source_memory_id") or 0) == rel_a and int(r.get("target_memory_id") or 0) == rel_c for r in rel_rows)
    check("相关主题建立双向导航关系", linked_ab and linked_ba)
    check("无关主题不会被强行关联", not linked_ac)

    # 17.2 关联重评估：内容变化后删除失效边；重复 upsert 刷新置信度
    store.add_relation(conn4, owner, rel_a, rel_b, "related", 0.3)
    store.add_relation(conn4, owner, rel_a, rel_b, "related", 0.72)
    refreshed = conn4.execute(
        "SELECT confidence FROM memory_relations WHERE owner_umo=? AND source_memory_id=? "
        "AND target_memory_id=? AND relation_type='related'",
        (owner, rel_a, rel_b),
    ).fetchone()
    check("重复关系写入会刷新置信度", refreshed is not None and abs(float(refreshed[0]) - 0.72) < 0.001)
    store.update_topic(conn4, owner, rel_a, "主人最近在研究天文望远镜与星云摄影。",
                       topic_name="天文摄影", reason="relationship_recheck")
    mem._link_related_topics(conn4, owner, rel_a)
    stale_edge = conn4.execute(
        "SELECT 1 FROM memory_relations WHERE owner_umo=? AND source_memory_id=? "
        "AND target_memory_id=? AND relation_type='related'",
        (owner, rel_a, rel_b),
    ).fetchone()
    check("主题内容变化后清理失效双向关系", stale_edge is None)
    store.add_relation(conn4, owner, rel_a, rel_b, "related", 0.7)
    store.add_relation(conn4, owner, rel_b, rel_a, "related", 0.7)
    conn4.commit()
    archived_rel = mem.topic_action(owner, rel_a, "archive")
    remaining_edge = conn4.execute(
        "SELECT 1 FROM memory_relations WHERE owner_umo=? AND "
        "((source_memory_id=? AND target_memory_id=?) OR (source_memory_id=? AND target_memory_id=?))",
        (owner, rel_a, rel_b, rel_b, rel_a),
    ).fetchone()
    check("归档主题时清除双向关系边", archived_rel.get("ok") and remaining_edge is None)
    # 模拟旧版遗留的归档关系；打开关系图时会清除不可用边。
    legacy_rel_topic, _ = store.create_topic(conn4, owner, "legacy_rel", "旧版关系主题", "用于验证旧边清理。")
    store.add_relation(conn4, owner, legacy_rel_topic, rel_b, "related", 0.6)
    conn4.execute("UPDATE memory_topics SET status='archived' WHERE id=?", (legacy_rel_topic,))
    conn4.commit()
    mem.graph(owner)
    legacy_edge = conn4.execute("SELECT 1 FROM memory_relations WHERE owner_umo=? AND source_memory_id=?",
                                (owner, legacy_rel_topic)).fetchone()
    check("关系图访问时清理旧版本遗留的归档边", legacy_edge is None)
    restored_rel = mem.topic_action(owner, rel_a, "restore")
    check("恢复主题后关系重新按内容评估", restored_rel.get("ok")
          and conn4.execute("SELECT COUNT(*) FROM memory_relations WHERE owner_umo=? AND "
                            "(source_memory_id=? OR target_memory_id=?)", (owner, rel_a, rel_a)).fetchone()[0] == 0)

    # 17.3 关联搜索不再局限于最近 300 个主题
    old_related, _ = store.create_topic(
        conn4, owner, "old_related", "旧主题",
        "主人长期使用 NebulaCache 与 AstrBot 进行跨会话记忆检索。",
        ts=int(time.time()) - 10000,
    )
    for i in range(305):
        store.create_topic(conn4, owner, "noise_%d" % i, "无关主题%d" % i,
                           "unrelated_noise_token_%d 仅用于测试索引规模。" % i,
                           ts=int(time.time()) + i)
    new_related, _ = store.create_topic(
        conn4, owner, "new_related", "新主题",
        "主人继续使用 AstrBot 与 NebulaCache 改进跨会话记忆检索。",
        ts=int(time.time()) + 1000,
    )
    mem._link_related_topics(conn4, owner, new_related)
    wide_edge = conn4.execute(
        "SELECT 1 FROM memory_relations WHERE owner_umo=? AND source_memory_id=? "
        "AND target_memory_id=? AND relation_type='related'",
        (owner, new_related, old_related),
    ).fetchone()
    check("关联检索可发现最近 300 个之外的旧主题", wide_edge is not None)

    # 17.4 跨主题画像、时间复核提示与原始来源追溯
    old_source_ts = int(time.time()) - 200 * 86400
    source_cur = conn4.execute(
        "INSERT INTO messages(conversation_id, role, text, ts) VALUES('profile_c','user',?,?)",
        ("主人明确说自己长期喜欢研究天文摄影。", old_source_ts),
    )
    source_message_id = int(source_cur.lastrowid)
    profile_id, _ = store.create_topic(
        conn4, owner, "user_profile", "主人资料",
        "主人长期喜欢研究天文摄影。", summary="长期兴趣：天文摄影", importance=0.9,
        confidence=0.95, source_type="explicit", message_id=source_message_id,
        conversation_id="profile_c", ts=old_source_ts,
    )
    conn4.commit()
    profile = mem.profile(owner, limit=20)
    profile_item = next((x for x in profile.get("topics", []) if x.get("id") == profile_id), None)
    profile_source = (profile_item or {}).get("sources", [{}])[0]
    check("跨主题画像聚合现有主题且保留 topic_key", profile.get("ok") and profile_item and profile_item.get("topic_key") == "user_profile")
    check("长期未更新主题仅标记建议复核", profile_item and profile_item.get("freshness", {}).get("status") == "review_due"
          and "不能仅凭时间" in profile.get("summary", ""))
    check("画像来源能追溯原始消息", profile_source.get("message_id") == source_message_id
          and profile_source.get("original_available") is True
          and "天文摄影" in profile_source.get("excerpt", ""))
    profile_detail = mem.topic_detail(owner, profile_id)
    check("主题详情展示原始来源可用状态", profile_detail.get("ok")
          and profile_detail.get("sources", [{}])[0].get("original_available") is True)

    sr = mem.search(owner, "手冲咖啡", limit=10)
    check("搜索同时返回主题与原始消息", sr.get("ok") and isinstance(sr.get("topics"), list)
          and isinstance(sr.get("messages"), list))
    # 原始消息搜索（旧消息仍在 messages 表）
    conn4.execute("INSERT INTO messages(conversation_id, role, text, ts) VALUES('c1','user','旧消息：我喜欢喝乌龙茶',2.0)")
    conn4.commit()
    sr2 = mem.search(owner, "乌龙茶", limit=10)
    check("原始聊天搜索可命中旧消息", len(sr2.get("messages") or []) >= 1)
    hist = mem.history(owner, limit=50)
    check("历史版本列表有数据", hist.get("ok") and len(hist["revisions"]) >= 3)
    rev_ok = mem.restore_revision(owner, hist["revisions"][-1]["id"])
    check("通过 manager 恢复版本不报错", rev_ok.get("ok") is True)

    # 18. 手动编辑 / 新建 / 动作
    e1 = mem.save_topic(owner, t_tech["id"], {"content": "主人偏好本地 SQLite + FTS5，不引入向量库。",
                                              "importance": 0.88, "reason": "手动改"}, "user", "manual_edit")
    check("手动编辑写版本", e1.get("ok") and e1.get("changed") is True)
    before_name = store.get_topic(conn4, owner, topic_id=t_tech["id"])["topic_name"]
    rename = mem.save_topic(owner, t_tech["id"], {"topic_name": "技术习惯新版名称"}, "user", "rename_test")
    renamed_search = mem.search(owner, "技术习惯新版名称", limit=10)
    renamed_history = mem.history(owner, limit=50)
    rename_rev = next((r for r in renamed_history.get("revisions", []) if r.get("new_topic_name") == "技术习惯新版名称"), None)
    check("仅修改主题名称会同步更新全文索引", rename.get("changed") and any(x.get("id") == t_tech["id"] for x in renamed_search.get("topics", [])))
    check("主题名称修改写入前后名称版本", bool(rename_rev) and rename_rev.get("old_topic_name") == before_name)
    if rename_rev:
        rename_restore = mem.restore_revision(owner, rename_rev["id"])
        restored_name = store.get_topic(conn4, owner, topic_id=t_tech["id"])["topic_name"]
        check("恢复名称版本可回滚主题名称", rename_restore.get("ok") and restored_name == before_name)
    e2 = mem.create_topic(owner, {"topic_key": "life_events", "topic_name": "生活经历",
                                  "content": "主人养了一只叫团子的猫。", "importance": 0.7}, "user")
    check("手动新建主题", e2.get("ok") and e2.get("mode") == "created")
    e3 = mem.topic_action(owner, e2["topic"]["id"], "archive")
    check("手动归档", e3.get("ok") and e3.get("status") == "archived")
    e4 = mem.topic_action(owner, e2["topic"]["id"], "restore")
    check("手动恢复归档", e4.get("ok") and e4.get("status") == "active")
    e5 = mem.topic_action(owner, e2["topic"]["id"], "delete")
    check("手动软删除", e5.get("ok") and e5.get("status") == "deleted")
    e6 = mem.topic_action(owner, e2["topic"]["id"], "undelete")
    check("恢复删除", e6.get("ok") and e6.get("status") == "active")
    e7 = mem.topic_action(owner, e2["topic"]["id"], "bogus")
    check("非法动作被拒绝", e7.get("ok") is False)

    # 19. 总览
    ov = mem.overview(owner)
    h = ov.get("health") or {}
    check("总览返回计数与健康度", ov.get("ok") and ov["counts"]["active"] >= 2 and "conflicts" in h
          and "last_organize" in ov and ov.get("fts") is True and ov.get("db_size", 0) > 0, str(ov.get("counts")))
    check("总览同时提供长期画像", ov.get("profile", {}).get("ok") is True
          and ov["profile"].get("topic_count", 0) >= 1)

    # 20. 卡死 processing 自动恢复
    conn5 = plugin._local_db(owner)
    cid2 = store.add_candidate(conn5, owner, '{"user":"x","assistant":"y"}', ts=int(time.time()) - 9999)
    conn5.commit()
    store.mark_candidate(conn5, cid2, "processing", owner=owner, ts=int(time.time()) - 9999)
    conn5.commit()
    recovered = store.recover_stale_processing(conn5, owner, stale_seconds=300)
    conn5.commit()
    check("卡死 processing 退回 pending", recovered >= 1 and store.pending_count(conn5, owner) >= 1)

    # 21. validate_candidate 边界
    try:
        validate_candidate({"content": "x", "source_type": None})
        check("source_type 缺失视为非法", False)
    except ValueError:
        check("source_type 缺失视为非法", True)
    c = validate_candidate({"content": "主人在学日语。", "source_type": "inferred",
                            "importance": 0.99, "confidence": 0.99, "topic_key": "My Topic!!"})
    check("inferred 上限 0.6 且 topic_key 规范化", c["confidence"] <= 0.6 and c["importance"] <= 0.6
          and c["topic_key"] == "my_topic", str(c["topic_key"]))

    # 22. parse 失败与忽略动作
    items, invalid = extractor.parse_extract_result("[{\"topic_key\":\"other\",\"content\":\"x\",\"source_type\":\"explicit\",\"action\":\"ignore\"}]")
    check("ignore 动作保留为 ignore", invalid == 0 and items[0]["action"] == "ignore")
    items, invalid = extractor.parse_extract_result("not json at all")
    check("无 JSON 输出记为非法", items == [] and invalid == 1)

    # 23. 后台 tick：达阈值时自动整理
    plugin.provider.reply = "[]"
    plugin.cfg["memory_organize_min_candidates"] = 1
    conn6 = plugin._local_db(owner)
    store.add_candidate(conn6, owner, json.dumps({"user": "后台测试消息", "assistant": "收到"}, ensure_ascii=False))
    conn6.commit()
    r = asyncio.run(mem.organize_tick())
    check("后台 tick 触发整理", isinstance(r, dict) and r.get("ok") is True, str(r))
    check("后台 tick 后 pending 清空", store.pending_count(plugin._local_db(owner), owner) == 0)

    # 24. 候选上限截断
    plugin.cfg["memory_candidates_max"] = 50
    for i in range(60):
        mem.collect_turn(owner, "cap", "上限测试消息内容%d" % i, "助手回应内容%d" % i)
    conn7 = plugin._local_db(owner)
    check("候选数受上限约束", store.pending_count(conn7, owner) <= 55, str(store.pending_count(conn7, owner)))

    # 清理所有连接
    for c in (conn, conn2, conn3, conn4, conn5, conn6, conn7):
        try:
            c.close()
        except Exception:
            pass



    # 25. 关系图：日星（原始聊天按天聚合）与真实来源连线
    import sqlite3 as _sq
    conn8 = plugin._local_db(owner)
    conn8.execute("INSERT INTO messages(conversation_id, role, text, ts) VALUES('conv-g','user','测试日星消息',strftime('%s','now'))")
    conn8.commit()
    g = mem.graph(owner)
    check("关系图包含日星", g.get("ok") and any(n.get("kind") == "day" for n in g.get("nodes", [])),
          str(len(g.get("nodes", []))))
    check("关系图日星来自真实原始聊天", any(n.get("kind") == "day" and n.get("message_count", 0) >= 1 for n in g.get("nodes", [])))
    check("来源日连线只来自 memory_sources", all(e.get("relation_type") != "source_day" or str(e.get("target_memory_id", "")).startswith("day:")
                                               for e in g.get("edges", [])))
    try:
        conn8.close()
    except Exception:
        pass


    # 26. 平台消息 ID（非数字）来源：主题详情/画像不报错，且能按 source_message_id 追溯
    conn9 = plugin._local_db(owner)
    cols9 = {r[1] for r in conn9.execute("PRAGMA table_info(messages)")}
    if "source_message_id" not in cols9:
        conn9.execute("ALTER TABLE messages ADD COLUMN source_message_id TEXT")
    conn9.execute("INSERT INTO messages(conversation_id, role, text, ts, source_message_id) VALUES('conv-p','user','平台消息ID测试',strftime('%s','now'),'ROBOT1.0_test_platform_id')")
    conn9.commit()
    platform_row_id = int(conn9.execute("SELECT id FROM messages WHERE source_message_id='ROBOT1.0_test_platform_id'").fetchone()[0])
    plat_mid, _created = store.create_topic(
        conn9, owner, "platform_id_test", "平台来源测试", "验证非数字消息 ID 不会导致详情加载失败",
        source_type="explicit", message_id="ROBOT1.0_test_platform_id",
        conversation_id="conv-p", reason="test", changed_by="user",
    )
    conn9.commit()
    detail_plat = mem.topic_detail(owner, plat_mid)
    check("非数字平台消息 ID 的主题详情不报错", detail_plat.get("ok") is True, str(detail_plat)[:120])
    src_plat = (detail_plat.get("sources") or [{}])[0]
    check("非数字平台消息 ID 可按 source_message_id 追溯原文",
          src_plat.get("original_available") is True and "平台消息ID测试" in str(src_plat.get("excerpt") or ""))
    prof = mem.profile(owner)
    check("画像遇到非数字来源 ID 不报错", prof.get("ok") is True)
    check("collect_turn 会把平台消息 ID 规范成本地行号",
          mem.collect_turn(owner, "conv-p", "平台 id 采集测试文本", "助手回复内容够长", "ROBOT1.0_test_platform_id") is True)
    c_p = plugin._local_db(owner)
    cand_id = c_p.execute("SELECT message_id FROM memory_candidates WHERE content LIKE '%平台 id 采集测试文本%' ORDER BY id DESC LIMIT 1").fetchone()[0]
    check("候选保存的是本地 messages.id", cand_id == platform_row_id, "%r != %r" % (cand_id, platform_row_id))
    try:
        conn9.close()
        c_p.close()
    except Exception:
        pass

if __name__ == "__main__":
    sys.exit(main())