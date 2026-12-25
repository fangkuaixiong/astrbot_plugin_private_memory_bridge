# -*- coding: utf-8 -*-
"""v1.5.17 自我唤醒工具授权/Agent 循环测试。"""
import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import threading
import types


class FakeToolSet:
    def __init__(self):
        self.tools = []

    def add_tool(self, tool):
        self.tools.append(tool)


class FakeFilter:
    def command(self, *a, **k): return lambda f: f
    def on_llm_request(self, *a, **k): return lambda f: f
    def on_llm_response(self, *a, **k): return lambda f: f
    def llm_tool(self, *a, **k): return lambda f: f
    def on_waiting_llm_request(self, *a, **k): return lambda f: f


api = types.ModuleType("astrbot.api")
api.logger = types.SimpleNamespace(
    info=lambda *a, **k: None,
    warning=lambda *a, **k: None,
    debug=lambda *a, **k: None,
)
api.ToolSet = FakeToolSet

event_mod = types.ModuleType("astrbot.api.event")
event_mod.filter = FakeFilter()
event_mod.AstrMessageEvent = type("AstrMessageEvent", (), {})
event_mod.MessageChain = type("MessageChain", (), {})

msg_mod = types.ModuleType("astrbot.api.message_components")
msg_mod.Plain = type("Plain", (), {})

star_mod = types.ModuleType("astrbot.api.star")
star_mod.Star = type("Star", (), {"__init__": lambda self, *a, **k: None})
star_mod.Context = object
star_mod.register = lambda *a, **k: (lambda cls: cls)

sys.modules.update({
    "astrbot.api": api,
    "astrbot.api.event": event_mod,
    "astrbot.api.message_components": msg_mod,
    "astrbot.api.star": star_mod,
})

root = os.path.dirname(os.path.abspath(__file__))
main_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "..", "main.py")
spec = importlib.util.spec_from_file_location("pmb_wake_agent_test", main_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

TARGET = "aiocqhttp:FriendMessage:123456"


class FakeProvider:
    def __init__(self):
        self.text_calls = []

    def meta(self):
        return types.SimpleNamespace(id="provider-current")

    async def text_chat(self, prompt=None):
        self.text_calls.append(prompt)
        return types.SimpleNamespace(completion_text='{"text":"普通文本","next_minutes":60}')


class FakeManager:
    def __init__(self, tool):
        self.tool = tool
        self.requested = []

    def get_func(self, name):
        self.requested.append(name)
        return self.tool if name == "self_wake" else None


class FakeEvent:
    unified_msg_origin = TARGET


class FakeContext:
    def __init__(self, tool=None):
        self.tool = tool or types.SimpleNamespace(name="self_wake", active=True)
        self.manager = FakeManager(self.tool)
        self.tool_calls = []
        self.response = types.SimpleNamespace(completion_text='{"text":"工具调用后回复","next_minutes":35}')

    def get_llm_tool_manager(self):
        return self.manager

    async def tool_loop_agent(self, **kwargs):
        self.tool_calls.append(kwargs)
        return self.response


def make_plugin(enabled=True, event=True):
    p = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    p.config = {
        "self_wake_enabled": True,
        "self_wake_tools_enabled": enabled,
        "self_wake_umo": TARGET,
        "self_wake_model_id": "",
        "self_wake_timeout": 8,
    }
    p.context = FakeContext()
    p._wake_last_event = FakeEvent() if event else None
    p._wake_last_event_umo = TARGET if event else ""
    p._wake_provider = get_provider
    return p


async def get_provider(umo):
    return provider

provider = FakeProvider()

fails = 0

def check(name, condition, detail=""):
    global fails
    print(f"[{'PASS' if condition else 'FAIL'}] {name} {detail}")
    if not condition:
        fails += 1


async def main():
    global provider
    provider = FakeProvider()

    # 配置和 WebUI 均提供明确开关，且位于自定义唤醒词之后。
    plugin_root = os.path.dirname(os.path.abspath(main_path))
    with open(os.path.join(plugin_root, "_conf_schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    props = schema.get("properties", schema)
    keys = list(props.keys())
    check("native config exposes tools switch default-on",
          props.get("self_wake_tools_enabled", {}).get("type") == "bool"
          and props.get("self_wake_tools_enabled", {}).get("default") is True)
    check("native config switch follows custom wake words",
          keys.index("self_wake_words") < keys.index("self_wake_tools_enabled"))
    with open(os.path.join(plugin_root, "views", "old_history", "app.js"), encoding="utf-8") as f:
        app_js = f.read()
    check("WebUI uses visible switch below custom wake words",
          app_js.index('field("自定义唤醒词（逗号/换行分隔）"')
          < app_js.index('field("自我唤醒时允许使用记忆心工具（默认开）", "self_wake_tools_enabled", "switch"'))
    check("WebUI saves checkbox as boolean", 'el.type === "checkbox" ? el.checked' in app_js)

    # 授权开启时，只把记忆心自己的 self_wake 工具交给 tool_loop_agent。
    p = make_plugin(enabled=True, event=True)
    p._wake_provider = get_provider
    text = await p._wake_model("唤醒测试 prompt", TARGET)
    calls = p.context.tool_calls
    check("enabled uses AstrBot tool_loop_agent", len(calls) == 1)
    if calls:
        args = calls[0]
        check("uses the fixed target event", args.get("event") is p._wake_last_event)
        check("uses current provider id", args.get("chat_provider_id") == "provider-current")
        check("passes isolated contexts", args.get("contexts") == [])
        toolset = args.get("tools")
        tool_names = [getattr(t, "name", "") for t in getattr(toolset, "tools", [])]
        check("only memory-heart self_wake tool is exposed", tool_names == ["self_wake"], str(tool_names))
        check("bounded agent steps", args.get("max_steps") == 4)
    check("returns final agent response", text == '{"text":"工具调用后回复","next_minutes":35}', text)
    check("does not fall back to duplicate text_chat", not provider.text_calls)

    # 开关关闭时保持普通文本模式，不构建工具集、不运行工具循环。
    provider = FakeProvider()
    p = make_plugin(enabled=False, event=True)
    p._wake_provider = get_provider
    text = await p._wake_model("无工具 prompt", TARGET)
    check("disabled does not invoke tool loop", not p.context.tool_calls)
    check("disabled uses plain text_chat", len(provider.text_calls) == 1)
    check("disabled returns plain response", text == '{"text":"普通文本","next_minutes":60}')

    # 开关开启但无事件上下文：明确降级为无工具文本调用，并说明工具不可用。
    provider = FakeProvider()
    p = make_plugin(enabled=True, event=False)
    p._wake_provider = get_provider
    text = await p._wake_model("无事件 prompt", TARGET)
    check("missing event skips tool loop", not p.context.tool_calls)
    check("missing event falls back to text", len(provider.text_calls) == 1 and text == '{"text":"普通文本","next_minutes":60}')
    check("fallback prompt discloses tools unavailable", "暂不可调用" in provider.text_calls[0])
    check("wrong event UMO cannot enter tool loop", p._wake_tool_event("aiocqhttp:FriendMessage:999") is None)

    # 注册工具不可用时也不暴露全局工具。
    provider = FakeProvider()
    p = make_plugin(enabled=True, event=True)
    p.context = FakeContext(tool=None)
    def missing_tool(name):
        p.context.manager.requested.append(name)
        return None
    p.context.manager.get_func = missing_tool
    p._wake_provider = get_provider
    await p._wake_model("工具缺失 prompt", TARGET)
    check("missing self_wake tool falls back safely", not p.context.tool_calls and len(provider.text_calls) == 1)
    check("never requests unrelated global tools", p.context.manager.requested == ["self_wake"])

    # WebUI 保存整份配置时即使携带相同目标 UMO，也不能清除事件上下文。
    p = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    p.config = {"self_wake_umo": TARGET, "self_wake_interval_min": 60,
                "self_wake_tools_enabled": True}
    p._dashboard_authenticated = lambda: True
    p._persist_config = lambda cfg: None
    p._kw_cache = {}
    p._cache = {}
    p._wake_cache = {"history": []}
    p._wake_state = lambda: p._wake_cache
    p._wake_state_save = lambda: None
    p._wake_last_event = FakeEvent()
    p._wake_last_event_umo = TARGET
    await p.api_set_config({"self_wake_tools_enabled": False, "self_wake_umo": TARGET})
    check("saving unchanged target preserves Agent event", p._wake_last_event is not None)
    await p.api_set_config({"self_wake_umo": "aiocqhttp:FriendMessage:654321"})
    check("changing target clears old Agent event", p._wake_last_event is None and p._wake_last_event_umo == "")

    # 工具安排的下次唤醒应覆盖模型最后 JSON 中 next_minutes。
    p = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    p.config = {"self_wake_enabled": True, "self_wake_umo": TARGET,
                "self_wake_interval_min": 60, "self_wake_idle_min": 0,
                "self_wake_mode": "model", "self_wake_words": "",
                "self_wake_tools_enabled": True}
    p._wake_cache = {"history": [], "next_wake_ts": 0.0, "schedule_revision": 0}
    p._wake_task = None
    p._local_state_lock = threading.RLock()
    p._wake_state_path = lambda: None
    p._wake_state_save = lambda: None
    p._wake_target_umo = lambda: coro(TARGET)
    p._current_conversation_id = lambda umo: coro("conv")
    p._wake_last_user_ts = lambda umo, conv="": 0.0
    p._wake_send = lambda text, umo: coro((True, ""))
    p._wake_record = lambda *a, **k: None
    p._diag = lambda: False

    async def compose_and_schedule(umo, conv, force=False):
        await p._wake_schedule(25, "", TARGET)
        return "我安排好了", 90, True

    p._wake_compose = compose_and_schedule
    result = await p._wake_tick(force=True)
    check("tool schedule revision increments", p._wake_state().get("schedule_revision") == 1)
    check("tool schedule beats JSON next_minutes", abs(result.get("next_in", 0) - 25 * 60) < 2,
          str(result.get("next_in")))

async def coro(value):
    return value

asyncio.run(main())
print(f"SUMMARY fails={fails}")
sys.exit(1 if fails else 0)
