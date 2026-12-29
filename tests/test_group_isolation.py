# -*- coding: utf-8 -*-
"""1.9.1/1.9.2 群聊记忆隔离与别名显示回归：私聊/群聊隔离、群成员隔离、cron 群事件拦截。"""
import asyncio
import hashlib
import os
import sqlite3
import tempfile
import threading
import types
import unittest
from collections import OrderedDict

from tests.test_import_events import main
from memory.manager import MemoryManager


class _FakeTextPart:
    def __init__(self, text=""):
        self.text = text

    def mark_as_temp(self):
        return self


class _Req:
    def __init__(self):
        self.extra_user_content_parts = []


class _Event:
    def __init__(self, umo, group_id="", sender_id="", text="", message_id="msg-1"):
        self.unified_msg_origin = umo
        self.message_str = text
        self._group_id = group_id
        self._sender_id = sender_id
        self._extras = {}
        self.message_obj = types.SimpleNamespace(message_id=message_id)

    def get_group_id(self):
        return self._group_id

    def get_sender_id(self):
        return self._sender_id

    def get_message_chain(self):
        return []

    def get_extra(self, key, default=None):
        return self._extras.get(key, default)

    def set_extra(self, key, value):
        self._extras[key] = value

    def plain_result(self, text):
        return text


class _Manager:
    def __init__(self, conv_id="conv-group", conversations=None):
        self.conv_id = conv_id
        self.conversations = list(conversations or [])
        self.curr_calls = []
        self.list_calls = 0

    async def get_curr_conversation_id(self, umo):
        self.curr_calls.append(str(umo))
        return self.conv_id

    async def get_conversations(self, **kwargs):
        self.list_calls += 1
        return list(self.conversations)

    async def get_human_readable_context(self, umo, conv_id, page=1, page_size=100):
        return [], 0


class _NoopMemory:
    def __init__(self):
        self.turns = []
        self.inject_calls = []

    async def retrieve_for_injection_async(self, owner, query):
        self.inject_calls.append((owner, query))
        return "", []

    def collect_turn(self, owner, conversation_id, user_text, assistant_text, message_id=None, ts=None):
        self.turns.append((owner, conversation_id, user_text, assistant_text))
        return True


class _PluginFactory(unittest.TestCase):
    def setUp(self):
        self._old_text_part = main._TextPart
        main._TextPart = _FakeTextPart
        self.tmp = tempfile.TemporaryDirectory()
        self.base = os.path.join(self.tmp.name, "histories")
        os.makedirs(self.base, exist_ok=True)

    def tearDown(self):
        main._TextPart = self._old_text_part
        self.tmp.cleanup()

    def _plugin(self, manager=None, config=None):
        plugin = main.PrivateMemoryBridge.__new__(main.PrivateMemoryBridge)
        plugin.config = dict(config or {})
        plugin.context = types.SimpleNamespace(
            conversation_manager=manager or _Manager(),
            plugin_data_path=lambda _name: self.tmp.name,
        )
        plugin._local_base_dir = lambda: self.base
        plugin._local_db_ready = set()
        plugin._local_state_lock = threading.RLock()
        plugin._local_write_ops = {}
        plugin._last_write_ids = {}
        plugin._last_recall = {}
        plugin._cache = OrderedDict()
        plugin._cache_ttl = 120
        plugin._facts_migrated = False
        plugin._memory = None
        return plugin


class GroupOwnerTests(_PluginFactory):
    def test_group_owner_is_isolated_by_group_and_sender(self):
        plugin = self._plugin(config={"group_bridge_enabled": True})
        g1a = _Event("1:GroupMessage:464620023", "464620023", "10001")
        g1b = _Event("1:GroupMessage:464620023", "464620023", "10002")
        g2a = _Event("1:GroupMessage:999999", "999999", "10001")
        private = _Event("1:FriendMessage:10001")

        ctx = plugin._memory_event_context(g1a)
        ctx_b = plugin._memory_event_context(g1b)
        ctx_g2 = plugin._memory_event_context(g2a)
        ctx_private = plugin._memory_event_context(private)

        self.assertEqual(ctx["owner"], "1:GroupMessage:464620023#m:10001")
        self.assertEqual(ctx["scope"], "group_member")
        self.assertEqual(ctx["umo"], "1:GroupMessage:464620023")
        self.assertNotEqual(ctx["owner"], ctx_b["owner"])
        self.assertNotEqual(ctx["owner"], ctx_g2["owner"])
        self.assertEqual(ctx_private["owner"], "1:FriendMessage:10001")
        self.assertEqual(ctx_private["scope"], "private")

    def test_group_cron_without_real_group_id_is_rejected(self):
        plugin = self._plugin(config={"group_bridge_enabled": True})
        cron = _Event(
            "1:GroupMessage:464620023", group_id="", sender_id="",
            text="<system_reminder># CRON JOB CONTEXT</system_reminder>",
        )
        ctx = plugin._memory_event_context(cron)
        self.assertEqual(ctx["owner"], "")
        self.assertEqual(ctx["reason"], "background_group_event")

    def test_group_bridge_defaults_off(self):
        plugin = self._plugin()  # 不显式配置，模拟全新安装的默认值
        group = _Event("1:GroupMessage:464620023", "464620023", "10001")
        ctx = plugin._memory_event_context(group)
        self.assertEqual(ctx["owner"], "")
        self.assertEqual(ctx["reason"], "group_bridge_disabled")
        private = _Event("1:FriendMessage:10001")
        self.assertEqual(plugin._memory_event_context(private)["owner"], "1:FriendMessage:10001")

    def test_group_without_sender_is_rejected(self):
        plugin = self._plugin(config={"group_bridge_enabled": True})
        ev = _Event("1:GroupMessage:464620023", group_id="464620023", sender_id="")
        ctx = plugin._memory_event_context(ev)
        self.assertEqual(ctx["owner"], "")
        self.assertEqual(ctx["reason"], "group_missing_sender")


class GroupInjectionTests(_PluginFactory):
    def test_group_injection_only_reads_current_member_memory(self):
        manager = _Manager(conv_id="conv-group")
        plugin = self._plugin(manager=manager, config={"recent_skip_count": 0, "group_bridge_enabled": True})
        group_a = "1:GroupMessage:464620023#m:10001"
        group_b = "1:GroupMessage:464620023#m:10002"
        private = "1:FriendMessage:10001"
        plugin._local_write(group_a, "conv-group", "user", "成员A在群里说过的暗号是蓝莓", "m-a-old")
        plugin._local_write(group_b, "conv-group", "user", "成员B的秘密暗号是芒果", "m-b-old")
        plugin._local_write(private, "conv-private", "user", "私聊里的秘密暗号是西瓜", "m-p-old")

        event_a = _Event("1:GroupMessage:464620023", "464620023", "10001",
                         text="还记得我们的暗号吗？", message_id="m-a-new")
        req = _Req()
        asyncio.run(plugin.inject_history(event_a, req))
        injected = "\n".join(part.text for part in req.extra_user_content_parts)

        self.assertIn("成员A在群里说过的暗号是蓝莓", injected)
        self.assertNotIn("成员B的秘密暗号是芒果", injected)
        self.assertNotIn("私聊里的秘密暗号是西瓜", injected)
        # 群聊不应回退到 AstrBot 共享群会话历史，只用了当前会话 ID 定位对话。
        self.assertEqual(manager.list_calls, 0)

    def test_private_injection_keeps_private_owner_and_isolated_from_group(self):
        manager = _Manager(conv_id="conv-private")
        plugin = self._plugin(manager=manager, config={"recent_skip_count": 0, "group_bridge_enabled": True})
        plugin._wake_umo_matches_config = lambda _umo: False
        plugin._wake_state = lambda: {}
        plugin._wake_state_save = lambda **_kwargs: None
        private = "1:FriendMessage:10001"
        group_a = "1:GroupMessage:464620023#m:10001"
        plugin._local_write(private, "conv-private", "user", "私聊里提过最喜欢的水果是山竹", "p-old")
        plugin._local_write(group_a, "conv-group", "user", "群里提过最喜欢的水果是榴莲", "g-old")

        event = _Event("1:FriendMessage:10001", text="我最喜欢的水果是什么？", message_id="p-new")
        req = _Req()
        asyncio.run(plugin.inject_history(event, req))
        injected = "\n".join(part.text for part in req.extra_user_content_parts)
        self.assertIn("山竹", injected)
        self.assertNotIn("榴莲", injected)

    def test_group_injection_only_reaches_target_member_db(self):
        manager = _Manager(conv_id="conv-group")
        plugin = self._plugin(manager=manager, config={"group_bridge_enabled": True})
        group_a = "1:GroupMessage:464620023#m:10001"
        group_b = "1:GroupMessage:464620023#m:10002"
        private = "1:FriendMessage:10001"
        event_a = _Event("1:GroupMessage:464620023", "464620023", "10001",
                         text="完全无关的一句话", message_id="m-a-new")
        asyncio.run(plugin.inject_history(event_a, _Req()))

        self.assertTrue(os.path.exists(plugin._local_db_path(group_a)))
        self.assertFalse(os.path.exists(plugin._local_db_path(group_b)))
        self.assertFalse(os.path.exists(plugin._local_db_path(private)))

    def test_group_bridge_disabled_stops_group_recording_and_injection(self):
        manager = _Manager(conv_id="conv-group")
        plugin = self._plugin(manager=manager, config={"group_bridge_enabled": False})
        mem = _NoopMemory()
        plugin._memory = mem
        group_owner = "1:GroupMessage:464620023#m:10001"
        plugin._local_write(group_owner, "conv-group", "user", "群里的旧暗号是蓝莓", "m-old")
        event = _Event("1:GroupMessage:464620023", "464620023", "10001",
                       text="群里的旧暗号是什么？", message_id="m-new")

        ctx = plugin._memory_event_context(event)
        self.assertEqual(ctx["owner"], "")
        self.assertEqual(ctx["reason"], "group_bridge_disabled")
        req = _Req()
        asyncio.run(plugin.inject_history(event, req))
        asyncio.run(plugin.record_response(event, types.SimpleNamespace(completion_text="不知道")))
        asyncio.run(plugin.record_private_message(event))
        self.assertEqual(req.extra_user_content_parts, [])
        self.assertEqual(mem.turns, [])

        conn = sqlite3.connect(plugin._local_db_path(group_owner))
        count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        conn.close()
        self.assertEqual(count, 1)

        private = _Event("1:FriendMessage:10001", text="私聊还能用吗", message_id="p-new")
        ctx_private = plugin._memory_event_context(private)
        self.assertEqual(ctx_private["owner"], "1:FriendMessage:10001")
        self.assertEqual(ctx_private["scope"], "private")

    def test_group_cron_event_never_writes_or_injects(self):
        manager = _Manager(conv_id="conv-group")
        plugin = self._plugin(manager=manager, config={"group_bridge_enabled": True})
        cron = _Event("1:GroupMessage:464620023", group_id="", sender_id="",
                      text="<system_reminder># CRON JOB CONTEXT</system_reminder>")
        req = _Req()
        asyncio.run(plugin.inject_history(cron, req))
        asyncio.run(plugin.record_response(cron, types.SimpleNamespace(completion_text="定时任务回复")))
        asyncio.run(plugin.record_private_message(cron))

        self.assertEqual(req.extra_user_content_parts, [])
        self.assertEqual([n for n in os.listdir(self.base) if n.endswith(".db")], [])
        self.assertEqual(manager.list_calls, 0)

    def test_record_response_and_memory_tools_use_group_member_owner(self):
        manager = _Manager(conv_id="conv-group")
        plugin = self._plugin(manager=manager, config={"group_bridge_enabled": True})
        mem = _NoopMemory()
        plugin._memory = mem
        event_a = _Event("1:GroupMessage:464620023", "464620023", "10001",
                         text="我喜欢蓝色", message_id="m-a-new")
        asyncio.run(plugin.record_response(event_a, types.SimpleNamespace(completion_text="记住啦")))
        owner_a = "1:GroupMessage:464620023#m:10001"

        self.assertEqual(mem.turns[0][0], owner_a)
        self.assertEqual(mem.turns[0][1], "conv-group")
        self.assertEqual(mem.turns[0][2], "我喜欢蓝色")
        tool_owner, err = plugin._memory_tool_context(event_a)
        self.assertEqual(tool_owner, owner_a)
        self.assertIsNone(err)
        cron_owner, cron_err = plugin._memory_tool_context(
            _Event("1:GroupMessage:464620023", group_id="", sender_id="")
        )
        self.assertEqual(cron_owner, None)
        self.assertTrue(cron_err)

    def test_group_turn_collects_candidate_under_member_owner_and_lists_label(self):
        manager = _Manager(conv_id="conv-group")
        plugin = self._plugin(manager=manager, config={"group_bridge_enabled": True})
        plugin._memory = MemoryManager(plugin)
        event_a = _Event("1:GroupMessage:464620023", "464620023", "10001",
                         text="我喜欢蓝色", message_id="m-a-new")
        asyncio.run(plugin.record_response(event_a, types.SimpleNamespace(completion_text="记住你喜欢蓝色啦")))
        owner = "1:GroupMessage:464620023#m:10001"
        conn = sqlite3.connect(plugin._local_db_path(owner))
        try:
            rows = conn.execute("SELECT owner_umo FROM memory_candidates").fetchall()
        finally:
            conn.close()
        self.assertEqual([row[0] for row in rows], [owner])

        plugin._dashboard_authenticated = lambda: True

        async def no_wake_target():
            return ""

        plugin._wake_target_umo = no_wake_target
        plugin._wake_config_target = lambda: ""
        result = asyncio.run(plugin.api_memory_owners())
        info = {item["owner"]: item for item in result["owners"]}[owner]
        self.assertIn("群聊", info["label"])
        self.assertIn("成员10001", info["label"])
        self.assertNotIn("私聊", info["label"])

    def test_group_facts_commands_are_member_scoped(self):
        plugin = self._plugin(config={"group_bridge_enabled": True})
        event_a = _Event("1:GroupMessage:464620023", "464620023", "10001",
                         text="/记住 群里的约定是周五聚会")
        event_b = _Event("1:GroupMessage:464620023", "464620023", "10002",
                         text="/事实 约定")

        async def run_cmd(gen):
            return [item async for item in gen]

        out_a = asyncio.run(run_cmd(plugin.cmd_remember(event_a)))
        self.assertIn("已记住", out_a[0])
        out_b = asyncio.run(run_cmd(plugin.cmd_fact(event_b)))
        self.assertIn("没找到相关事实", out_b[0])

        owner_a = "1:GroupMessage:464620023#m:10001"
        owner_b = "1:GroupMessage:464620023#m:10002"
        self.assertTrue(any("周五聚会" in fact for fact, _v in plugin._fact_list(20, owner_a)))
        self.assertEqual(plugin._fact_list(20, owner_b), [])

    def test_legacy_global_facts_not_migrated_into_group_owner(self):
        global_db = os.path.join(self.base, "history.db")
        conn = sqlite3.connect(global_db)
        conn.execute("CREATE TABLE facts(id INTEGER PRIMARY KEY, fact TEXT, keywords TEXT, verified INTEGER, ts REAL)")
        conn.execute("INSERT INTO facts(fact,keywords,verified,ts) VALUES(?,?,?,?)",
                     ("旧版私聊全局秘密", "[]", 1, 1.0))
        conn.commit()
        conn.close()

        plugin = self._plugin(config={"group_bridge_enabled": True})
        group_owner = "1:GroupMessage:464620023#m:10001"
        self.assertEqual(plugin._fact_search("旧版私聊全局秘密", 5, group_owner), [])
        self.assertFalse(plugin._facts_migrated)
        conn = sqlite3.connect(plugin._local_db_path(group_owner))
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0], 0)
        finally:
            conn.close()
        # 私聊归属仍然获得一次性迁移。
        facts = plugin._fact_list(20, "1:FriendMessage:10001")
        self.assertEqual(facts, [("旧版私聊全局秘密", True)])


class OwnersLabelTests(_PluginFactory):
    def _write_db(self, owner, topic_name):
        path = os.path.join(self.base, "history_%s.db" % hashlib.md5(owner.encode("utf-8")).hexdigest()[:16])
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, conversation_id TEXT, role TEXT, text TEXT, ts REAL)")
        conn.execute("CREATE TABLE memory_topics(id INTEGER PRIMARY KEY, owner_umo TEXT, topic_name TEXT)")
        conn.execute("INSERT INTO messages(conversation_id,role,text,ts) VALUES(?,?,?,?)",
                     ("conv", "user", topic_name, 1.0))
        conn.execute("INSERT INTO memory_topics(owner_umo,topic_name) VALUES(?,?)", (owner, topic_name))
        conn.commit()
        conn.close()

    def test_owner_labels_and_order(self):
        private = "1:FriendMessage:10001"
        group_member = "1:GroupMessage:464620023#m:10001"
        legacy_group = "1:GroupMessage:464620023"
        for owner, name in ((legacy_group, "旧群"), (group_member, "群成员"), (private, "私聊")):
            self._write_db(owner, name)

        plugin = main.PrivateMemoryBridge.__new__(main.PrivateMemoryBridge)
        plugin.config = {}
        plugin._dashboard_authenticated = lambda: True
        plugin._local_base_dir = lambda: self.base
        plugin._conversation_manager = lambda: None

        async def no_wake_target():
            return ""

        plugin._wake_target_umo = no_wake_target
        plugin._wake_config_target = lambda: ""
        result = asyncio.run(plugin.api_memory_owners())
        self.assertTrue(result["ok"])
        by_owner = {item["owner"]: item for item in result["owners"]}
        self.assertTrue(by_owner[private]["label"].startswith("私聊 · "))
        self.assertIn("群聊", by_owner[group_member]["label"])
        self.assertIn("成员10001", by_owner[group_member]["label"])
        self.assertNotIn("私聊", by_owner[group_member]["label"])
        self.assertIn("群聊旧库", by_owner[legacy_group]["label"])
        self.assertNotIn("私聊", by_owner[legacy_group]["label"])
        self.assertEqual(result["owners"][0]["owner"], private)
        self.assertEqual(result["owners"][-1]["owner"], legacy_group)

    def _plugin_for_owners(self, db_path=""):
        plugin = main.PrivateMemoryBridge.__new__(main.PrivateMemoryBridge)
        plugin.config = {}
        plugin._dashboard_authenticated = lambda: True
        plugin._local_base_dir = lambda: self.base
        plugin._conversation_manager = lambda: None
        plugin._astrbot_owner_db_path = lambda db=None: db_path

        async def no_wake_target():
            return ""

        plugin._wake_target_umo = no_wake_target
        plugin._wake_config_target = lambda: ""
        return plugin

    def _write_astrbot_alias_db(self):
        path = os.path.join(self.tmp.name, "data_v4.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE umo_aliases(umo TEXT, auto_name TEXT, user_alias TEXT)")
        conn.execute("CREATE TABLE umo_senders(umo TEXT, sender_id TEXT, sender_name TEXT)")
        conn.executemany(
            "INSERT INTO umo_aliases(umo, auto_name, user_alias) VALUES(?,?,?)",
            [
                ("1:GroupMessage:464620023", "XF：3天", None),
                ("default_1906309026:FriendMessage:1EEBE72036A1CE52A3D285E3", "小橘子", "主人"),
                ("webchat:FriendMessage:webchat!root!abc", "root", None),
            ],
        )
        conn.execute(
            "INSERT INTO umo_senders(umo, sender_id, sender_name) VALUES(?,?,?)",
            ("1:GroupMessage:464620023", "10001", "正月"),
        )
        conn.commit()
        conn.close()
        return path

    def test_owner_labels_use_astrbot_aliases_and_sender_names(self):
        group_member = "1:GroupMessage:464620023#m:10001"
        legacy_group = "1:GroupMessage:464620023"
        private = "default_1906309026:FriendMessage:1EEBE72036A1CE52A3D285E3"
        root_private = "webchat:FriendMessage:webchat!root!abc"
        for owner, name in (
            (group_member, "群成员"), (legacy_group, "旧群"),
            (private, "主人"), (root_private, "网页"),
        ):
            self._write_db(owner, name)
        plugin = self._plugin_for_owners(self._write_astrbot_alias_db())
        result = asyncio.run(plugin.api_memory_owners())
        by_owner = {item["owner"]: item for item in result["owners"]}
        self.assertEqual(by_owner[group_member]["label"], "群聊 · XF：3天 · 成员正月")
        self.assertEqual(by_owner[legacy_group]["label"], "群聊旧库（未区分成员） · XF：3天")
        self.assertEqual(by_owner[private]["label"], "私聊 · 主人")
        self.assertEqual(by_owner[root_private]["label"], "私聊 · " + root_private[-24:])

    def test_owner_picker_scope_folds_group_members(self):
        group_member = "1:GroupMessage:464620023#m:10001"
        legacy_group = "1:GroupMessage:464620023"
        private = "default_1906309026:FriendMessage:1EEBE72036A1CE52A3D285E3"
        for owner, name in ((group_member, "群成员"), (legacy_group, "旧群"), (private, "主人")):
            self._write_db(owner, name)
        plugin = self._plugin_for_owners(self._write_astrbot_alias_db())
        result = asyncio.run(plugin.api_memory_owners())
        by_owner = {item["owner"]: item for item in result["owners"]}
        self.assertEqual(by_owner[group_member]["scope_key"], "1:GroupMessage:464620023")
        self.assertEqual(by_owner[group_member]["scope_label"], "群聊 · XF：3天")
        self.assertEqual(by_owner[group_member]["member_label"], "成员正月")
        self.assertEqual(by_owner[legacy_group]["scope_key"], "1:GroupMessage:464620023")
        self.assertEqual(by_owner[legacy_group]["member_label"], "未区分成员")
        self.assertEqual(by_owner[private]["scope_key"], "private")
        self.assertEqual(by_owner[private]["scope_label"], "私聊")
        self.assertEqual(by_owner[private]["member_label"], "主人")

    def test_owner_picker_disambiguates_duplicate_member_labels(self):
        private_a = "1:FriendMessage:10001"
        private_b = "1:FriendMessage:10002"
        self._write_db(private_a, "阿橘")
        self._write_db(private_b, "阿橘")

        class _DB:
            async def get_umo_aliases(self):
                return [
                    {"umo": private_a, "auto_name": "阿橘", "user_alias": ""},
                    {"umo": private_b, "auto_name": "阿橘", "user_alias": ""},
                ]

        plugin = self._plugin_for_owners("")
        plugin.context = types.SimpleNamespace(get_db=lambda: _DB())
        result = asyncio.run(plugin.api_memory_owners())
        labels = [item["member_label"] for item in result["owners"]]
        self.assertEqual(len(labels), 2)
        self.assertNotEqual(labels[0], labels[1])
        self.assertTrue(all(label.startswith("阿橘 · ") for label in labels))
        self.assertTrue(all(item["scope_key"] == "private" for item in result["owners"]))

    def test_owner_labels_read_public_alias_api_when_db_file_unavailable(self):
        private = "1:FriendMessage:88FC32DECA8054C683E27016"
        self._write_db(private, "主号")

        class _DB:
            async def get_umo_aliases(self):
                return [{"umo": private, "auto_name": "阿橘", "user_alias": ""}]

        plugin = self._plugin_for_owners("")
        plugin.context = types.SimpleNamespace(get_db=lambda: _DB())
        result = asyncio.run(plugin.api_memory_owners())
        by_owner = {item["owner"]: item for item in result["owners"]}
        self.assertEqual(by_owner[private]["label"], "私聊 · 阿橘")

    def test_owner_labels_fall_back_safely_without_alias_tables(self):
        private = "1:FriendMessage:10001"
        self._write_db(private, "私聊")
        broken_db = os.path.join(self.tmp.name, "empty.db")
        sqlite3.connect(broken_db).close()
        plugin = self._plugin_for_owners(broken_db)
        result = asyncio.run(plugin.api_memory_owners())
        by_owner = {item["owner"]: item for item in result["owners"]}
        self.assertEqual(by_owner[private]["label"], "私聊 · " + private[-24:])


class ProviderOwnerTests(unittest.TestCase):
    def test_memory_manager_maps_group_owner_to_base_umo_for_provider(self):
        seen = []

        class _Ctx:
            async def get_using_provider_async(self, umo=None):
                seen.append(umo)
                return object()

        class _Plugin:
            context = _Ctx()

            def _cfg(self, _key, default=None):
                return default

            def _owner_to_umo(self, owner):
                return str(owner).split("#m:", 1)[0]

        manager = MemoryManager(_Plugin())
        provider = asyncio.run(manager._get_provider("1:GroupMessage:464620023#m:10001"))
        self.assertIsNotNone(provider)
        self.assertEqual(seen[0], "1:GroupMessage:464620023")


if __name__ == "__main__":
    unittest.main()