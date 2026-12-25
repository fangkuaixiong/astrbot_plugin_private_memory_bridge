# -*- coding: utf-8 -*-
"""自我唤醒目标与权限隔离回归测试。"""
import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import threading
import types


def load(path):
    api = types.ModuleType("astrbot.api")
    api.logger = types.SimpleNamespace(info=lambda *a, **k: None,
                                       warning=lambda *a, **k: None,
                                       debug=lambda *a, **k: None)
    ev = types.ModuleType("astrbot.api.event")

    class DF:
        def command(self, *a, **k): return lambda f: f
        def on_llm_request(self, *a, **k): return lambda f: f
        def on_llm_response(self, *a, **k): return lambda f: f
        def on_waiting_llm_request(self, *a, **k): return lambda f: f
        def llm_tool(self, *a, **k): return lambda f: f

    ev.filter = DF()
    ev.AstrMessageEvent = type("AstrMessageEvent", (), {})
    ev.MessageChain = type("MessageChain", (), {})
    mc = types.ModuleType("astrbot.api.message_components")
    mc.Plain = type("Plain", (), {})
    st = types.ModuleType("astrbot.api.star")
    st.Star = type("Star", (), {"__init__": lambda self, *a, **k: None})
    st.Context = object
    st.register = lambda *a, **k: (lambda c: c)
    sys.modules.update({"astrbot.api": api, "astrbot.api.event": ev,
                        "astrbot.api.star": st, "astrbot.api.message_components": mc})
    spec = importlib.util.spec_from_file_location("pmb_wake_security_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


root = os.path.dirname(os.path.abspath(__file__))
main_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "..", "main.py")
mod = load(main_path)
TARGET = "aiocqhttp:FriendMessage:123456"


def coro(value):
    async def _f(): return value
    return _f()


def make_plugin(config=None):
    p = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    p.config = {"self_wake_enabled": True, "self_wake_umo": TARGET,
                "self_wake_interval_min": 60, "self_wake_idle_min": 20,
                "self_wake_mode": "plugin", "self_wake_words": "在吗",
                **(config or {})}
    p._wake_cache = {"history": []}
    p._wake_task = None
    p._local_state_lock = threading.RLock()
    p._local_base_dir = lambda: tempfile.gettempdir()
    p._local_db = lambda umo: None
    p._current_conversation_id = lambda umo: coro("cid")
    p._wake_target_umo = lambda: coro(p.config.get("self_wake_umo", "")
                                       if mod.PrivateMemoryBridge._wake_is_private_umo(
                                           p.config.get("self_wake_umo", "")) else "")
    p._wake_state_path = lambda: None
    p._wake_state_save = lambda: None
    p._persist_config = lambda cfg: None
    return p


class Event:
    def __init__(self, umo, message="/自我唤醒 状态", group_id=None):
        self.unified_msg_origin = umo
        self.message_str = message
        self._group_id = group_id
        self.results = []

    def get_group_id(self): return self._group_id
    def plain_result(self, text):
        self.results.append(str(text))
        return str(text)


async def consume(gen):
    return [item async for item in gen]


fails = 0

def check(name, ok, detail=""):
    global fails
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    fails += not ok


p = make_plugin()
check("fixed private UMO selected", asyncio.run(p._wake_target_umo()) == TARGET)
def forbidden_manager():
    raise AssertionError("自我唤醒不能扫描全部会话")
p._conversation_manager = forbidden_manager
check("target resolution never scans conversations",
      asyncio.run(p._wake_target_umo()) == TARGET)

p.config["self_wake_umo"] = ""
check("empty target disables wake", asyncio.run(p._wake_target_umo()) == "")
p.config["self_wake_umo"] = "aiocqhttp:GroupMessage:123456"
check("group UMO rejected", asyncio.run(p._wake_target_umo()) == "")
p.config["self_wake_umo"] = "aiocqhttp:FriendMessage:"
check("incomplete private UMO rejected", asyncio.run(p._wake_target_umo()) == "")
p.config["self_wake_umo"] = "weixin_oc:friend:user_id"
check("lowercase friend UMO accepted", asyncio.run(p._wake_target_umo()) == "weixin_oc:friend:user_id")
p.config["self_wake_umo"] = TARGET

ok, reason, _ = p._wake_event_authorized(Event(TARGET))
check("target private event authorized", ok, reason)
ok, reason, _ = p._wake_event_authorized(Event("aiocqhttp:FriendMessage:999"))
check("other private event rejected", not ok)
ok, reason, _ = p._wake_event_authorized(Event("aiocqhttp:GroupMessage:123456", group_id="123456"))
check("group event rejected", not ok)

# schedule cannot be redirected to another UMO
result = json.loads(asyncio.run(p._wake_schedule(20, "hello", "aiocqhttp:FriendMessage:999")))
check("schedule cannot target another UMO", not result.get("ok"))
result = json.loads(asyncio.run(p._wake_schedule(20, "hello", TARGET)))
check("schedule accepts configured target", result.get("ok"))

# last activity is isolated by UMO; legacy timestamp does not bleed into another account
p._wake_cache = {"last_user_ts": 1234.0, "last_user_umo": TARGET,
                 "last_user_ts_by_umo": {TARGET: 5678.0, "other": 9000.0}, "history": []}
check("activity read uses target UMO", p._wake_last_user_ts(TARGET) == 5678.0)
check("activity not shared across UMO", p._wake_last_user_ts("other-2") == 0.0)


# Custom self-wake provider supports AstrBot's synchronous Context API and async variants.
p = make_plugin({"self_wake_model_id": "custom-provider"})
marker = object()
p.context = types.SimpleNamespace(get_provider_by_id=lambda provider_id: marker)
check("custom provider supports sync AstrBot API",
      asyncio.run(p._wake_provider(TARGET)) is marker)

async def async_provider_getter(provider_id):
    return marker
p.context = types.SimpleNamespace(get_provider_by_id=async_provider_getter)
check("custom provider supports async API",
      asyncio.run(p._wake_provider(TARGET)) is marker)

# chat command status must use internal status function, not WebUI authentication
p = make_plugin()
p._wake_status_data = lambda: coro({
    "ok": True, "enabled": True,
    "config": {"self_wake_mode": "plugin", "self_wake_interval_min": 60,
                   "self_wake_detail": False},
    "next_in_seconds": 120, "target_umo": TARGET,
    "wake_words": ["在吗"], "task_alive": True, "history": []
})
ev = Event(TARGET)
asyncio.run(consume(p.cmd_self_wake(ev)))
check("command status works without WebUI login", bool(ev.results) and "自我唤醒：开" in ev.results[0])
p._dashboard_authenticated = lambda: False
web_status = asyncio.run(p.api_wake_status())
check("WebUI status API remains login-protected",
      not web_status.get("ok") and "需要登录" in web_status.get("error", ""))

# another UMO cannot toggle global config
p = make_plugin()
ev = Event("aiocqhttp:FriendMessage:999", message="/自我唤醒 开")
asyncio.run(consume(p.cmd_self_wake(ev)))
check("unauthorized command cannot enable", p.config["self_wake_enabled"] is True and "无权操作" in ev.results[0])

# LLM tool is subject to the same UMO restriction and cannot route elsewhere
p = make_plugin()
ret = json.loads(asyncio.run(p.self_wake_tool(Event("aiocqhttp:FriendMessage:999"), minutes=5)))
check("unauthorized LLM tool rejected", not ret.get("ok"))
ret = json.loads(asyncio.run(p.self_wake_tool(Event(TARGET), minutes=5,
                                             umo="aiocqhttp:FriendMessage:999")))
check("LLM tool cannot override UMO", not ret.get("ok"))

# 目标同时支持完整 UMO 和纯 QQ 号（QQ 号从已有活动记录/事件缓存解析到私聊 UMO）。
p = make_plugin({"self_wake_umo": "1564303207"})
del p._wake_target_umo
p._wake_cache = {"history": [], "last_user_ts": 1.0,
                 "last_user_ts_by_umo": {"1:FriendMessage:1564303207": 10.0,
                                         "1:GroupMessage:464620023": 20.0}}
p._wake_last_event = None
p._wake_last_event_umo = ""
check("QQ number resolves to private UMO",
      asyncio.run(p._wake_target_umo()) == "1:FriendMessage:1564303207")
check("QQ number never resolves to group",
      "GroupMessage" not in asyncio.run(p._wake_target_umo()))
check("QQ number target matches only that private UMO",
      p._wake_umo_matches_config("1:FriendMessage:1564303207")
      and not p._wake_umo_matches_config("1:GroupMessage:464620023")
      and not p._wake_umo_matches_config("1:FriendMessage:999999"))
ok, reason, current = p._wake_event_authorized(Event("1:FriendMessage:1564303207"))
check("QQ number authorizes target private event", ok and current == "1:FriendMessage:1564303207", reason)
ok, reason, _ = p._wake_event_authorized(Event("1:GroupMessage:464620023", group_id="464620023"))
check("QQ number rejects group event", not ok, reason)
ok, reason, _ = p._wake_event_authorized(Event("1:FriendMessage:999999"))
check("QQ number rejects other private event", not ok, reason)

# 纯 QQ 号首次配置时，从已有会话记录里精确补出 UMO；不会选中群聊。
class Conv:
    def __init__(self, user_id, updated_at):
        self.user_id = user_id
        self.updated_at = updated_at

class ConvManager:
    async def get_conversations(self, **kwargs):
        return [Conv("1:GroupMessage:464620023", 99), Conv("1:FriendMessage:1564303207", 50)]

p = make_plugin({"self_wake_umo": "1564303207"})
del p._wake_target_umo
p._wake_cache = {"history": [], "last_user_ts_by_umo": {}}
p._conversation_manager = lambda: ConvManager()
check("QQ number resolves from conversation records",
      asyncio.run(p._wake_target_umo()) == "1:FriendMessage:1564303207")
p._wake_cache = {"history": [], "last_user_ts_by_umo": {}}
p._conversation_manager = lambda: None
check("QQ number without any record is unresolved", asyncio.run(p._wake_target_umo()) == "")
p.config["self_wake_umo"] = "qq:1564303207"
p._wake_cache = {"history": [], "last_user_ts": 1.0,
                 "last_user_ts_by_umo": {"1:FriendMessage:1564303207": 10.0}}
check("qq: prefix accepted",
      asyncio.run(p._wake_target_umo()) == "1:FriendMessage:1564303207")

# 工具事件上下文同样接受 QQ 号配置。
class QEvent:
    unified_msg_origin = "1:FriendMessage:1564303207"
p.config["self_wake_umo"] = "1564303207"
p._wake_last_event = QEvent()
p._wake_last_event_umo = "1:FriendMessage:1564303207"
check("tool event accepts QQ number target", p._wake_tool_event("1:FriendMessage:1564303207") is p._wake_last_event)
check("tool event rejects other private UMO", p._wake_tool_event("1:FriendMessage:999999") is None)
p.config["self_wake_umo"] = TARGET


print(f"SUMMARY fails={fails}")
sys.exit(1 if fails else 0)
