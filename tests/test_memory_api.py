# -*- coding: utf-8 -*-
"""v1.6.15 记忆中心：WebUI API / LLM 工具 / 配置 / 注入钩子 集成自检（桩导入 main.py，不依赖 AstrBot 运行环境）。

用法: python tests/test_memory_api.py
"""
import asyncio
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import types

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, PLUGIN)

FAILS = []


def check(name, ok, extra=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", name, extra))
    if not ok:
        FAILS.append(name)


def _dec(*a, **k):
    return lambda fn: fn


class DummyFilter:
    def event_message_type(self, *a, **k):
        return _dec()
    def on_llm_request(self, *a, **k):
        return _dec()
    def on_llm_response(self, *a, **k):
        return _dec()
    def command(self, *a, **k):
        return _dec()
    def llm_tool(self, *a, **k):
        return _dec()


def install_stubs():
    api = types.ModuleType("astrbot.api")
    api.logger = types.SimpleNamespace(info=lambda *a, **k: None, debug=lambda *a, **k: None,
                                       warning=lambda *a, **k: None, error=lambda *a, **k: None)
    ev = types.ModuleType("astrbot.api.event")
    ev.filter = DummyFilter()

    class AstrMessageEvent:
        pass
    ev.AstrMessageEvent = AstrMessageEvent
    ev.MessageChain = None
    star = types.ModuleType("astrbot.api.star")
    star.Context = object
    star.Star = type("Star", (), {"__init__": lambda self, *a, **k: None})
    star.register = lambda *a, **k: (lambda cls: cls)
    web = types.ModuleType("astrbot.api.web")
    web.request = None
    mc = types.ModuleType("astrbot.api.message_components")
    mc.Plain = object
    sys.modules.update({"astrbot": types.ModuleType("astrbot"), "astrbot.api": api,
                        "astrbot.api.event": ev, "astrbot.api.star": star,
                        "astrbot.api.web": web, "astrbot.api.message_components": mc})


def load_module():
    install_stubs()
    spec = importlib.util.spec_from_file_location("pmb_mem_api", os.path.join(PLUGIN, "main.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Req:
    def __init__(self, username="admin"):
        self.username = username
        self.body = {}

    async def json(self, default=None):
        return self.body

    async def get_json(self, silent=True):
        return self.body


class Provider:
    def __init__(self):
        self.reply = "[]"

    async def text_chat(self, prompt="", **kw):
        return types.SimpleNamespace(completion_text=self.reply)


def make_instance(mod, tmpdir):
    inst = object.__new__(mod.PrivateMemoryBridge)
    provider = Provider()
    inst.context = types.SimpleNamespace(
        plugin_data_path=lambda name: tmpdir,
        register_web_api=lambda *a, **k: None,
        provider_manager=types.SimpleNamespace(get_provider_by_id=lambda pid: _ok(provider)),
        get_using_provider_async=lambda umo=None: _ok(provider),
    )
    inst.config = {}
    inst._local_state_lock = threading.Lock()
    inst._local_db_ready = set()
    inst._cache = {}
    inst._kw_cache = {}
    inst._wake_cache = {"last_wake_ts": 0.0, "next_wake_ts": 0.0, "word_index": 0, "history": [],
                        "last_user_ts": 0.0, "last_user_ts_by_umo": {}}
    inst._wake_last_save_ts = 0.0
    inst._wake_save_executor = None
    inst._memory = mod._MemoryManager(inst)
    return inst, provider



def store_count_pending(inst, owner):
    conn = inst._local_db(owner)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM memory_candidates WHERE owner_umo=? AND status='pending'",
            (owner,),
        ).fetchone()[0]
    finally:
        conn.close()

async def _ok(v):
    return v


def main():
    mod = load_module()
    tmp_parent = os.environ.get("PMB_TEST_TMP") or os.path.join(tempfile.gettempdir(), "pmb_mem_tests")
    os.makedirs(tmp_parent, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="pmb_api_", dir=tmp_parent)
    fails_before = len(FAILS)
    try:
        inst, provider = make_instance(mod, tmpdir)
        req = Req("admin")
        mod._web_request = req
        owner = "aiocqhttp:FriendMessage:10001"
        umo = owner

        # 0) 版本与注册
        check("主模块版本为 1.6.15", mod._VERSION == "1.6.15")
        check("memory 子包可正常导入", mod._MemoryManager is not None and mod._memory_store is not None)
        # 通过 __init__ 真实验证 WebAPI 注册（用假 context 收集注册项）
        reg = []
        init_ctx = types.SimpleNamespace(
            register_web_api=lambda path, fn, methods, desc="": reg.append((path, getattr(fn, "__name__", ""), tuple(methods))),
            plugin_data_path=lambda name: tmpdir,
            provider_manager=inst.context.provider_manager,
            get_using_provider_async=inst.context.get_using_provider_async,
        )

        async def _do_init():
            mod.PrivateMemoryBridge.__init__(inst, init_ctx)
            await asyncio.sleep(0.05)
            created = inst._memory_task is not None
            for t in (inst._memory_task, inst._wake_task, getattr(inst, "_model_refresh_task", None)):
                if t is not None:
                    t.cancel()
            return created
        try:
            task_created = asyncio.run(_do_init())
        except Exception as exc:
            check("插件 __init__ 可运行", False, repr(exc))
            task_created = False
        else:
            check("插件 __init__ 可运行", True)
        names = {r[0].split("/")[-1]: (r[1], r[2]) for r in reg}
        memory_apis = [k for k in names if k.startswith("memory_")]
        check("已注册 18 个记忆中心 API", len(memory_apis) == 18, str(len(memory_apis)))
        check("所有 api_memory_* 方法与注册项对得上",
              all(hasattr(inst, "api_memory_" + k[len("memory_"):]) for k in memory_apis))
        check("记忆整理后台任务已创建", task_created)
        # 清理 __init__ 可能创建的状态写盘线程
        try:
            ex = getattr(inst, "_wake_save_executor", None)
            if ex is not None:
                ex.shutdown(wait=False)
        except Exception:
            pass
        # 重建干净实例用于后续 API 测试
        inst, provider = make_instance(mod, tmpdir)
        inst.config = {"self_wake_umo": owner}
        mem = inst._memory

        # 1) 鉴权
        mod._web_request = Req(None)
        r = asyncio.run(inst.api_memory_topics({"owner": owner}))
        check("未登录 WebUI 拒绝访问", r.get("ok") is False and "登录" in r.get("error", ""))
        mod._web_request = req

        # 2) 采集 + 手动创建
        mem.collect_turn(owner, "conv-1", "我喜欢喝乌龙茶，也喜欢 FTS5 本地检索", "好的，记住了")
        conn = inst._local_db(owner)
        check("_local_db 打开即迁移出新表",
              conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='memory_topics'").fetchone()[0] == 1)
        conn.close()
        c1 = asyncio.run(inst.api_memory_topic_create({"owner": owner, "topic_key": "preferences",
                                                        "topic_name": "兴趣偏好", "content": "主人喜欢喝乌龙茶。",
                                                        "importance": 0.8}))
        check("API 新建主题", c1.get("ok") is True and c1.get("mode") == "created", str(c1)[:100])
        tid = c1["topic"]["id"]
        provider.reply = json.dumps([
            {"topic_key": "tech_habits", "topic_name": "技术习惯", "content": "主人喜欢用 FTS5 做本地检索。",
             "source_type": "explicit", "importance": 0.7, "confidence": 0.9, "action": "add", "reason": "偏好"},
        ], ensure_ascii=False)
        org = asyncio.run(inst.api_memory_organize_now({"owner": owner, "batch_size": 4}))
        check("API 立即整理成功", org.get("ok") is True and org.get("created") == 1, str(org))

        # 3) owners / overview
        # 额外验证边界场景：只有候选的用户、以及仅剩归档主题的用户也必须可选。
        candidate_only = "aiocqhttp:FriendMessage:30003"
        candidate_conn = inst._local_db(candidate_only)
        candidate_conn.execute(
            "INSERT INTO memory_candidates(owner_umo, conversation_id, candidate_type, content, importance, status, payload, created_at) "
            "VALUES(?,?,?,?,?,?,?,strftime('%s','now'))",
            (candidate_only, "candidate-only", "turn", "待整理的记忆候选", 0.5, "pending", "{}"),
        )
        candidate_conn.commit()
        candidate_conn.close()

        archived_only = "aiocqhttp:FriendMessage:30004"
        archived_conn = inst._local_db(archived_only)
        archived_conn.execute(
            "INSERT INTO memory_topics(owner_umo, scope_type, scope_id, topic_key, topic_name, content, summary, importance, confidence, status, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,strftime('%s','now'),strftime('%s','now'))",
            (archived_only, "user", "", "old_topic", "已归档主题", "保留用于恢复测试", "", 0.5, 0.8, "archived"),
        )
        archived_conn.commit()
        archived_conn.close()

        ow = asyncio.run(inst.api_memory_owners())
        owner_rows = ow.get("owners", [])
        check("API owners 列出用户", ow.get("ok") and any(o["owner"] == owner for o in owner_rows), str(ow)[:120])
        check("只有待整理候选的用户也能列出", any(o["owner"] == candidate_only and o["topics"] == 0 for o in owner_rows))
        check("只有归档主题的用户也能列出", any(o["owner"] == archived_only and o["topics"] == 1 for o in owner_rows))
        ov = asyncio.run(inst.api_memory_overview({"owner": owner}))
        check("API 总览", ov.get("ok") and ov.get("counts", {}).get("active", 0) >= 2 and ov.get("fts") is True)
        check("总览 counts 与 active 主题同步", ov["counts"]["active"] == 2, str(ov.get("counts")))
        ov2 = asyncio.run(inst.api_memory_overview({}))
        check("总览无 owner 时自动选默认用户", ov2.get("ok") and ov2.get("owner") == owner, str(ov2.get("owner")))
        inst.config = {"self_wake_umo": "10001"}
        inst._wake_cache["last_user_ts_by_umo"] = {owner: 123.0}
        qq_owners = asyncio.run(inst.api_memory_owners())
        check("纯 QQ 号目标可通过活动记录解析成用户", any(x.get("owner") == owner for x in qq_owners.get("owners", [])))
        check("纯 QQ 号目标也能成为默认记忆用户", inst._memory_default_owner().get("owner") == owner)
        inst._wake_cache["last_user_ts_by_umo"] = {}
        class ConversationManager:
            async def get_conversations(self):
                return [types.SimpleNamespace(user_id=owner, updated_at=123.0)]
        inst.context.conversation_manager = ConversationManager()
        qq_owners_from_conversations = asyncio.run(inst.api_memory_owners())
        check("活动缓存为空时纯 QQ 号仍可从已有私聊会话解析", any(
            x.get("owner") == owner for x in qq_owners_from_conversations.get("owners", [])))
        qq_default = asyncio.run(inst.api_memory_overview({}))
        check("总览默认用户支持从会话记录解析纯 QQ 号", qq_default.get("ok") and qq_default.get("owner") == owner)
        inst.config = {"self_wake_umo": owner}
        inst.context.conversation_manager = None

        # 3b) 原始历史只导入 messages 的情况：先显示原始统计，再由用户显式回填候选。
        history_owner = "aiocqhttp:FriendMessage:40004"
        inst.config["memory_candidates_max"] = 50
        hconn = inst._local_db(history_owner)
        hconn.executemany(
            "INSERT INTO messages(conversation_id,role,text,ts) VALUES(?,?,?,?)",
            [
                ("old-conv", "user", "我喜欢粉色主题，也希望界面简洁。", 1796000000),
                ("old-conv", "assistant", "好的，我会保留粉色主题。", 1796000001),
                ("old-conv", "user", "我正在开发记忆管理插件。", 1796000002),
                ("old-conv", "user", "这轮还有一条补充消息。", 1796000003),
                ("old-conv", "assistant", "可以把这一轮完整聊天整理成长期记忆候选。", 1796000004),
            ],
        )
        hconn.commit()
        hconn.close()
        howners = asyncio.run(inst.api_memory_owners())
        check("只有原始消息的历史库显示为未匹配诊断项",
              any(x.get("messages") == 5 for x in howners.get("unmatched_history", [])),
              str(howners.get("unmatched_history")))
        inst.config = {"self_wake_umo": history_owner}
        matched_owners = asyncio.run(inst.api_memory_owners())
        matched_row = next((x for x in matched_owners.get("owners", []) if x.get("owner") == history_owner), None)
        check("配置的 UMO 能把仅含原始消息的历史库关联到用户",
              bool(matched_row and matched_row.get("history_messages") == 5))
        inst.config = {"self_wake_umo": owner, "memory_candidates_max": 50}
        hconn = inst._local_db(history_owner)
        # 已整理候选保留用于审计，但不应占用待整理队列容量。
        hconn.executemany(
            "INSERT INTO memory_candidates(owner_umo, candidate_type, content, importance, status, payload, created_at) "
            "VALUES(?,?,?,?,?,?,strftime('%s','now'))",
            [(history_owner, "turn", "历史已接受候选 %d" % i, 0.5, "accepted", "",) for i in range(51)],
        )
        hconn.commit()
        hconn.close()
        backfill = asyncio.run(inst.api_memory_backfill_candidates({"owner": history_owner, "limit": 10}))
        check("API 从原始聊天生成候选", backfill.get("ok") and backfill.get("added") == 2, str(backfill))
        backfill_again = asyncio.run(inst.api_memory_backfill_candidates({"owner": history_owner, "limit": 10}))
        check("历史回填可重复点击但不重复生成", backfill_again.get("ok") and backfill_again.get("added") == 0)
        hconn = inst._local_db(history_owner)
        check("回填不改写原始聊天条数",
              hconn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 5)
        check("回填产生两条待整理候选",
              hconn.execute("SELECT COUNT(*) FROM memory_candidates WHERE owner_umo=? AND status='pending'",
                            (history_owner,)).fetchone()[0] == 2)
        check("已接受的历史候选不占待整理队列上限",
              hconn.execute("SELECT COUNT(*) FROM memory_candidates WHERE owner_umo=? AND status='accepted'",
                            (history_owner,)).fetchone()[0] == 51)
        merged_candidate = hconn.execute(
            "SELECT content FROM memory_candidates WHERE owner_umo=? ORDER BY id DESC LIMIT 1",
            (history_owner,),
        ).fetchone()
        merged_payload = json.loads(merged_candidate[0]) if merged_candidate else {}
        check("连续用户消息会合并保留在同一候选",
              "这轮还有一条补充消息" in merged_payload.get("user", ""))
        hconn.close()
        hov = asyncio.run(inst.api_memory_overview({"owner": history_owner}))
        check("总览显示原始聊天与会话统计",
              hov.get("ok") and hov.get("raw_history", {}).get("messages") == 5
              and hov.get("raw_history", {}).get("conversations") == 1)
        check("实时采集不会因已整理候选超过容量而误删新候选",
              mem.collect_turn(history_owner, "new-conv", "这是一条新的长期偏好", "好的，我会记住。")
              and store_count_pending(inst, history_owner) == 3)

        # 4) topics 列表 / 详情 / 保存
        lst = asyncio.run(inst.api_memory_topics({"owner": owner, "status": "active", "q": "乌龙"}))
        check("API 主题列表支持筛选", lst.get("ok") and len(lst["topics"]) == 1 and lst["topics"][0]["topic_key"] == "preferences")
        det = asyncio.run(inst.api_memory_topic_detail({"owner": owner, "topic_id": tid}))
        check("API 主题详情含来源与版本", det.get("ok") and det["sources"] and det["revisions"])
        sv = asyncio.run(inst.api_memory_topic_save({"owner": owner, "topic_id": tid,
                                                      "content": "主人喜欢喝乌龙茶，尤其是高山乌龙。",
                                                      "summary": "喝茶偏好", "importance": 0.85}))
        check("API 保存主题写新版本", sv.get("ok") and sv.get("changed") is True and
              len(sv["topic"]["content"]) > 0)

        # 5) 冲突：制造一个 conflict 候选再通过 API 解决
        conn = inst._local_db(owner)
        conn.execute(
            "INSERT INTO memory_candidates(owner_umo, conversation_id, candidate_type, content, importance, status, payload, created_at) "
            "VALUES(?,?,?,?,?,?,?,strftime('%s','now'))",
            (owner, "c", "conflict", "主人不喝乌龙茶了。", 0.8, "conflict",
             json.dumps({"topic_key": "preferences", "topic_name": "兴趣偏好", "content": "主人不喝乌龙茶了。",
                         "source_type": "explicit", "importance": 0.8, "confidence": 0.9, "action": "conflict",
                         "reason": "变化"}, ensure_ascii=False)),
        )
        conn.commit()
        cid = conn.execute("SELECT MAX(id) FROM memory_candidates WHERE owner_umo=?", (owner,)).fetchone()[0]
        conn.close()
        cf = asyncio.run(inst.api_memory_conflicts({"owner": owner}))
        check("API 冲突列表", cf.get("ok") and any(c["id"] == cid for c in cf["conflicts"]))
        rc = asyncio.run(inst.api_memory_conflict_resolve({"owner": owner, "candidate_id": cid, "accept": True}))
        check("API 接受冲突写入主题", rc.get("ok") and rc.get("resolved") == "accepted")
        det2 = asyncio.run(inst.api_memory_topic_detail({"owner": owner, "topic_id": tid}))
        check("接受冲突后主题内容包含新信息", "不喝乌龙茶" in det2["topic"]["content"])

        # 6) 单主题重新整理
        provider.reply = json.dumps({"content": "主人喜欢喝乌龙茶。", "summary": "喝茶", "importance": 0.8, "confidence": 0.9},
                                    ensure_ascii=False)
        rg = asyncio.run(inst.api_memory_topic_reorganize({"owner": owner, "topic_id": tid}))
        check("API 单主题重新整理", rg.get("ok") is True and "乌龙茶" in rg["topic"]["content"], str(rg)[:100])

        # 7) 搜索 / 关系图 / 导出 / 工作记忆
        conn = inst._local_db(owner)
        conn.execute("INSERT INTO messages(conversation_id, role, text, ts) VALUES('conv-1','user','我喜欢喝乌龙茶，也喜欢 FTS5 本地检索',strftime('%s','now'))")
        conn.commit()
        conn.close()
        sr = asyncio.run(inst.api_memory_search({"owner": owner, "q": "乌龙茶", "limit": 5}))
        check("API 搜索返回主题与原始消息", sr.get("ok") and sr["topics"] and sr["messages"])
        gp = asyncio.run(inst.api_memory_graph({"owner": owner}))
        check("API 关系图节点", gp.get("ok") and len(gp["nodes"]) >= 2)
        wk = asyncio.run(inst.api_memory_working({"owner": owner}))
        check("API 工作记忆", wk.get("ok") and "working" in wk)
        ex = asyncio.run(inst.api_memory_export({"owner": owner}))
        check("API 导出", ex.get("ok") and len(ex["data"]["topics"]) >= 2)

        # 8) 历史版本与恢复
        hs = asyncio.run(inst.api_memory_history({"owner": owner, "limit": 20}))
        check("API 历史版本列表", hs.get("ok") and len(hs["revisions"]) >= 3)
        target = None
        for r in hs["revisions"]:
            if r.get("old_content") and "不喝乌龙茶" not in r["old_content"] and r.get("memory_id") == tid:
                target = r
                break
        if target is None:
            target = [r for r in hs["revisions"] if r.get("memory_id") == tid][-1]
        rr = asyncio.run(inst.api_memory_revision_restore({"owner": owner, "revision_id": target["id"]}))
        check("API 恢复历史版本", rr.get("ok") is True)

        # 9) 归档 / 恢复 / 删除 / 恢复
        act = asyncio.run(inst.api_memory_topic_action({"owner": owner, "topic_id": tid, "action": "delete"}))
        check("API 软删除", act.get("ok") and act.get("status") == "deleted")
        lst_del = asyncio.run(inst.api_memory_topics({"owner": owner, "status": "deleted"}))
        check("已删除主题在 deleted 筛选可见", any(t["id"] == tid for t in lst_del["topics"]))
        act2 = asyncio.run(inst.api_memory_topic_action({"owner": owner, "topic_id": tid, "action": "undelete"}))
        check("API 恢复删除", act2.get("ok") and act2.get("status") == "active")

        # 10) 配置读写：全部记忆配置项可读可写，布尔字符串正确解析，写后立即生效
        cfg_r = asyncio.run(inst.api_get_config())
        check("API 配置包含全部 memory_* 键", cfg_r.get("ok") and all(
            k in cfg_r["config"] for k in mod._MEMORY_CONFIG_KEYS), str([k for k in mod._MEMORY_CONFIG_KEYS if k not in cfg_r.get("config", {})]))
        with open(os.path.join(PLUGIN, "_conf_schema.json"), encoding="utf-8") as sf:
            all_schema_keys = set(json.load(sf).keys())
        with open(os.path.join(PLUGIN, "views", "memory", "app.js"), encoding="utf-8") as af:
            app_source = af.read()
        group_block = app_source[app_source.index("const SETTINGS_GROUPS"):app_source.index("];", app_source.index("const SETTINGS_GROUPS")) + 2]
        ui_setting_keys = []
        for key_blob in re.findall(r"keys:\[([^\]]*)\]", group_block):
            ui_setting_keys.extend(re.findall(r'"([^"]+)"', key_blob))
        check("WebUI 分类完整覆盖全部 59 项配置", set(ui_setting_keys) == all_schema_keys
              and len(ui_setting_keys) == len(set(ui_setting_keys)))
        check("配置 API 返回全部 schema 配置键", cfg_r.get("ok") and all_schema_keys.issubset(set(cfg_r.get("config", {}))))
        check("记忆配置默认值正确", cfg_r["config"]["memory_conflict_mode"] == "cautious"
              and cfg_r["config"]["memory_inject_top_k"] == 4 and cfg_r["config"]["memory_tool_delete_enabled"] is False)
        req.body = {"memory_conflict_mode": "auto", "memory_tools_write_enabled": "false",
                    "memory_inject_top_k": 6, "memory_model_timeout": 15, "memory_inject_enabled": False,
                    "unknown_key": "x"}
        cfg_w = asyncio.run(inst.api_set_config(req.body))
        check("API 保存记忆配置", cfg_w.get("ok") and cfg_w["config"]["memory_conflict_mode"] == "auto"
              and cfg_w["config"]["memory_tools_write_enabled"] is False
              and cfg_w["config"]["memory_inject_top_k"] == 6
              and cfg_w["config"]["memory_model_timeout"] == 15
              and cfg_w["config"]["memory_inject_enabled"] is False, str(cfg_w)[:160])
        check("未在白名单的键不会被写入", "unknown_key" not in inst.config)
        # 注入开关生效：memory_inject_enabled=False 时不注入
        inj, hits = mem.retrieve_for_injection(owner, "乌龙茶 FTS5")
        check("关闭注入开关后不注入", inj == "" and hits == [])
        req.body = {"memory_inject_enabled": True, "memory_tools_write_enabled": True, "memory_conflict_mode": "cautious"}
        asyncio.run(inst.api_set_config(req.body))

        # 11) LLM 工具：权限 / 私聊限制 / 功能
        class Ev:
            def __init__(self, umo):
                self.unified_msg_origin = umo
        ev_priv = Ev(umo)
        ev_group = Ev("aiocqhttp:GroupMessage:999")
        res = json.loads(asyncio.run(inst.memory_search_tool(ev_priv, query="乌龙茶", limit=3)))
        check("工具 memory_search 命中", res.get("ok") and any(t["topic_key"] == "preferences" for t in res["topics"]), str(res)[:120])
        res = json.loads(asyncio.run(inst.memory_search_tool(ev_group, query="乌龙茶")))
        check("群聊中工具被拒绝", res.get("ok") is False)
        res = json.loads(asyncio.run(inst.memory_read_tool(ev_priv, topic_key="preferences")))
        check("工具 memory_read 读取详情", res.get("ok") and "乌龙茶" in res.get("content", ""))
        res = json.loads(asyncio.run(inst.memory_profile_tool(ev_priv, limit=12)))
        check("工具 memory_profile 返回跨主题画像", res.get("ok") and "summary" in res
              and isinstance(res.get("topics"), list))
        res_group = json.loads(asyncio.run(inst.memory_profile_tool(ev_group)))
        check("群聊中禁止读取 memory_profile", res_group.get("ok") is False)
        res = json.loads(asyncio.run(inst.memory_create_tool(ev_priv, topic_key="life_events", topic_name="生活经历",
                                                             content="主人养了一只叫团子的猫。", importance=0.7)))
        check("工具 memory_create 新建", res.get("ok") and res.get("mode") == "created", str(res))
        # 关闭写权限后拒绝写工具
        inst.config["memory_tools_write_enabled"] = False
        res = json.loads(asyncio.run(inst.memory_update_tool(ev_priv, topic_key="life_events", content="改内容")))
        check("关闭写权限后写工具被拒绝", res.get("ok") is False and "未开启" in res.get("error", ""))
        inst.config["memory_tools_write_enabled"] = True
        res = json.loads(asyncio.run(inst.memory_update_tool(ev_priv, topic_key="life_events",
                                                             content="主人养了一只叫团子的橘猫。", reason="更新")))
        check("工具 memory_update 更新", res.get("ok") and res.get("changed") is True, str(res))
        res = json.loads(asyncio.run(inst.memory_archive_tool(ev_priv, topic_key="life_events")))
        check("工具 memory_archive 归档", res.get("ok") and res.get("status") == "archived")
        res = json.loads(asyncio.run(inst.memory_restore_tool(ev_priv, topic_key="life_events")))
        check("工具 memory_restore 恢复", res.get("ok") and res.get("status") == "active")
        res = json.loads(asyncio.run(inst.memory_delete_tool(ev_priv, topic_key="life_events")))
        check("默认禁止工具删除记忆", res.get("ok") is False and "未开启" in res.get("error", ""))
        inst.config["memory_tool_delete_enabled"] = True
        res = json.loads(asyncio.run(inst.memory_delete_tool(ev_priv, topic_key="life_events")))
        check("开启后工具 memory_delete 软删除", res.get("ok") and res.get("status") == "deleted")
        inst.config["memory_tool_delete_enabled"] = False
        res = json.loads(asyncio.run(inst.memory_read_tool(ev_priv, topic_key="no_such_key")))
        check("读取不存在主题返回错误", res.get("ok") is False)
        inst.config["memory_tools_read_enabled"] = False
        res = json.loads(asyncio.run(inst.memory_search_tool(ev_priv, query="乌龙茶")))
        check("关闭读权限后读工具被拒绝", res.get("ok") is False)
        inst.config["memory_tools_read_enabled"] = True

        # 12) 工具注册信息（名字/docstring Args 齐全）
        for name in ("memory_profile_tool", "memory_search_tool", "memory_read_tool", "memory_create_tool", "memory_update_tool",
                     "memory_archive_tool", "memory_restore_tool", "memory_delete_tool"):
            fn = getattr(inst, name)
            doc = fn.__doc__ or ""
            check("工具 %s 有 Args 说明" % name, "Args:" in doc)

        # 13) 后台循环可启动/取消
        async def run_loop_briefly():
            t = asyncio.create_task(inst._memory_loop())
            await asyncio.sleep(0.1)
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                return True
            return False
        check("_memory_loop 可正常取消", asyncio.run(run_loop_briefly()) is True)

        # 14) 注入路径（不依赖完整 LLM 事件）：retrieve_for_injection + format_injection 带 owner 隔离
        text, hits = mem.retrieve_for_injection(owner, "主人喜欢喝乌龙茶还是咖啡")
        check("按需检索注入包含主题标记", bool(text) and "<private_memory_topics>" in text and bool(hits), str([h["topic_key"] for h in hits]))
        text2, hits2 = mem.retrieve_for_injection("aiocqhttp:FriendMessage:other", "主人喜欢喝乌龙茶")
        check("别的用户检索不到该用户主题", text2 == "" and hits2 == [])

        # 15) 配置 schema 与 metadata 一致性
        schema = json.load(open(os.path.join(PLUGIN, "_conf_schema.json"), encoding="utf-8"))
        missing = [k for k in mod._MEMORY_CONFIG_KEYS if k not in schema]
        check("配置 schema 包含全部记忆键", not missing, str(missing))
        check("schema 默认值与代码默认一致", all(schema[k]["default"] == mod._MEMORY_CONFIG_DEFAULTS[k]
                                                for k in mod._MEMORY_CONFIG_KEYS))
        meta = open(os.path.join(PLUGIN, "metadata.yaml"), encoding="utf-8").read()
        check("metadata 版本 1.6.15", 'version: "1.6.15"' in meta)
        check("metadata 注册 memory 视图", "name: memory" in meta and "title: 记忆中心" in meta)
        for rel in ("views/memory/index.html", "views/memory/app.js"):
            check("前端文件存在 " + rel, os.path.exists(os.path.join(PLUGIN, rel)))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    print("\n==== %s ====" % ("ALL PASS" if len(FAILS) == fails_before else "FAILED: " + ", ".join(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())