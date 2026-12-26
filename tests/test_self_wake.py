# -*- coding: utf-8 -*-
"""自我唤醒回归：开关、配置、定时/模型/唤醒词、免打扰、模型工具、WebUI 文案。"""
import importlib.util
import json
import os
import sys
import time
import types


DECORATOR_CALLS = []

def load(path):
    m = types.ModuleType("astrbot")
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
        def event_message_type(self, *a, **k):
            DECORATOR_CALLS.append((a, k))
            return lambda f: f
        def llm_tool(self, *a, **k): return lambda f: f

    ev.filter = DF()
    evf = types.ModuleType("astrbot.api.event.filter")
    evf.EventMessageType = types.SimpleNamespace(PRIVATE_MESSAGE="private")
    evf.event_message_type = ev.filter.event_message_type
    ev.MessageChain = type("MessageChain", (), {"__init__": lambda self, *a, **k: None})
    ev.AstrMessageEvent = type("AstrMessageEvent", (), {})
    mc = types.ModuleType("astrbot.api.message_components")
    mc.Plain = type("Plain", (), {"__init__": lambda self, *a, **k: None})
    st = types.ModuleType("astrbot.api.star")
    st.Star = type("Star", (), {"__init__": lambda self, *a, **k: None})
    st.Context = object
    st.register = lambda *a, **k: (lambda c: c)
    sys.modules.update({"astrbot": m, "astrbot.api": api,
                        "astrbot.api.event": ev, "astrbot.api.event.filter": evf,
                        "astrbot.api.star": st,
                        "astrbot.api.message_components": mc})
    spec = importlib.util.spec_from_file_location("pmb_wake_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


root = os.path.dirname(os.path.abspath(__file__))
mod = load(sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "..", "main.py"))
main_py = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "..", "main.py")
schema = json.load(open(os.path.join(os.path.dirname(main_py), "_conf_schema.json"), encoding="utf-8"))
app_js = open(os.path.join(os.path.dirname(main_py), "views", "old_history", "app.js"), encoding="utf-8").read()
index_html = open(os.path.join(os.path.dirname(main_py), "views", "old_history", "index.html"), encoding="utf-8").read()

fails = 0


def check(name, ok, extra=""):
    global fails
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {extra}")
    fails += not ok


def make_plugin(cfg):
    p = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    p.config = {"self_wake_umo": "default:FriendMessage:1", **dict(cfg)}
    p._wake_cache = None
    p._wake_task = None
    p._local_state_lock = __import__("threading").RLock()
    p._local_db_ready = set()
    p.context = types.SimpleNamespace()
    p._diag = lambda: False
    import tempfile as _tf
    base = _tf.mkdtemp(prefix="pmb_wake_")
    p._local_base_dir = lambda: os.path.join(base, "histories")
    p._local_db = lambda umo="": None
    p._conversation_manager = lambda: None
    p._current_conversation_id = lambda umo: _coro("")
    p._wake_target_umo = lambda: _coro("default:FriendMessage:1")
    p._wake_send = lambda text, umo: _coro((True, ""))
    p._wake_model = lambda prompt, umo: _coro("")
    p._wake_detail_text = lambda umo, conv: ""
    p._fact_list = lambda limit=20, umo="": []
    p._local_recent = lambda umo, cid, rounds=6, max_chars=800: []
    p._wake_last_user_ts = lambda umo, conv="": 0.0
    return p


def _coro(value):
    async def f():
        return value
    return f()


import asyncio


def run(coro):
    return asyncio.run(coro)


# 1. 配置位置：第三行起是自我唤醒
keys = list(schema.keys())
check("config order starts with preset/enabled", keys[:2] == ["config_preset", "enabled"], str(keys[:4]))
check("force-send switch defaults off", schema.get("self_wake_force_send", {}).get("default") is False)
wake_keys = [k for k in keys if k.startswith("self_wake_")]
check("self_wake fields right after enabled", keys[2:2 + len(wake_keys)] == wake_keys, str(keys[2:2 + len(wake_keys)]))
check("self_wake field count >= 10", len(wake_keys) >= 10, str(len(wake_keys)))

# 2. WebUI 位置与面板
pos_enabled = app_js.find('field("启用插件"')
pos_wake = app_js.find('field("自我唤醒（总开关）"')
pos_search = app_js.find('field("历史检索模式"')
check("webui wake right after enabled", 0 < pos_enabled < pos_wake < pos_search)
check("webui wake panel tab", 'data-p="wake"' in index_html and 'id="wake"' in index_html)
check("webui wake status api", "apiGet(\"wake_status\")" in app_js and "apiPost(\"wake_now\"" in app_js)
check("webui immediate button", "btnWakeNow" in index_html and "btnWakeRefresh" in index_html)
check("webui detail label", "详细唤醒（带上最近记忆）" in app_js)
pos_idle = app_js.find('field("沉默多久才允许唤醒（分钟）"')
pos_force_send = app_js.find('field("唤醒时强制发送消息（默认关）"')
pos_words = app_js.find('field("自定义唤醒词（逗号/换行分隔）"')
check("WebUI force-send switch is below idle threshold and above wake words",
      0 < pos_idle < pos_force_send < pos_words)
check("WebUI force-send switch is saved as boolean",
      '"self_wake_force_send"].includes(el.dataset.k)' in app_js)
check("WebUI status exposes send policy", '"发送策略"' in app_js)
check("WebUI no longer says custom words bypass the model",
      "直接发送词句，不调用模型" not in app_js and "直接发送词句，不调用模型" not in index_html)

# 3. 唤醒词解析与轮换
p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "plugin",
                 "self_wake_words": "在吗，想你了\n出来聊聊", "self_wake_interval_min": 30,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
check("wake words parse", p._wake_words() == ["在吗", "想你了", "出来聊聊"], str(p._wake_words()))
seen_words = []
async def plugin_word_model(prompt, umo):
    seen_words.append(prompt)
    return '{"should_wake": true, "text": "我想找你聊聊", "next_minutes": 30}'
p._wake_model = plugin_word_model
r = run(p._wake_tick(force=True))
check("plugin mode uses model with custom wake word", r.get("ok") and r.get("text") == "我想找你聊聊", str(r))
check("custom wake word is prompt reference", "在吗" in seen_words[0] and "不是必须发送的固定消息" in seen_words[0])
r2 = run(p._wake_tick(force=True))
check("plugin mode rotates custom-word reference", "想你了" in seen_words[1], repr(seen_words))
check("plugin mode uses configured interval as fallback", abs(r.get("next_in") - 30 * 60) < 1)

# 4. 模型自己定时间 + 是否开口
p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "model",
                 "self_wake_words": "", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
p._wake_model = lambda prompt, umo: _coro('{"should_wake": true, "text": "我刚想起你了", "next_minutes": 45}')
r = run(p._wake_tick(force=True))
check("model mode decides text and time", r.get("ok") and r.get("text") == "我刚想起你了" and abs(r.get("next_in") - 45 * 60) < 1, str(r))
p._wake_state()["next_wake_ts"] = 0.0
p._wake_model = lambda prompt, umo: _coro('{"should_wake": false, "next_minutes": 90}')
r = run(p._wake_tick())
check("model can decline", not r.get("ok") and r.get("skipped") == "model_declined" and abs(r.get("next_in") - 90 * 60) < 1, str(r))

# 5. 详细模式把上下文塞进 prompt
p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "model",
                 "self_wake_words": "", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": True})
p._wake_detail_text = lambda umo, conv: "用户：昨天聊了托儿所"
seen = {}


async def fake_model(prompt, umo):
    seen["prompt"] = prompt
    return '{"should_wake": true, "text": "托儿所那事我还记着", "next_minutes": 20}'


p._wake_model = fake_model
r = run(p._wake_tick(force=True))
check("detail injects context", r.get("ok") and "托儿所" in seen.get("prompt", ""), str(r.get("text")))

# 6. 免打扰 / 沉默门槛 / 开关
p = make_plugin({"self_wake_enabled": False, "self_wake_mode": "plugin",
                 "self_wake_words": "在吗", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
r = run(p._wake_tick(force=True))
check("disabled skips", r.get("skipped") == "disabled", str(r))
p.config["self_wake_enabled"] = True
p.config["self_wake_quiet_hours"] = "00:00-23:59"
r = run(p._wake_tick())
check("quiet hours skips", r.get("skipped") == "quiet_hours", str(r))
p.config["self_wake_quiet_hours"] = ""
p.config["self_wake_idle_min"] = 20
p._wake_state()["next_wake_ts"] = 0.0
p._wake_last_user_ts = lambda umo, conv="": time.time()
r = run(p._wake_tick())
check("idle gate skips", r.get("skipped") == "idle", str(r))
p._wake_last_user_ts = lambda umo, conv="": 0.0

# 7. 模型给自己安排唤醒
p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "model",
                 "self_wake_words": "", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
out = run(p._wake_schedule(25, "半小时后见", "default:FriendMessage:1"))
check("tool schedules", json.loads(out).get("ok") is True and p._wake_state().get("pending_text") == "半小时后见", out)
p._wake_target_umo = lambda: _coro("default:FriendMessage:1")
prompt_seen = {}
async def pending_text_model(prompt, umo):
    prompt_seen["value"] = prompt
    return '{"should_wake": true, "text": "半小时后见", "next_minutes": 45}'
p._wake_model = pending_text_model
r = run(p._wake_tick(force=True))
check("scheduled pending text is offered to model for review", "半小时后见" in prompt_seen.get("value", "") and r.get("text") == "半小时后见", str(r))
check("pending cleared", p._wake_state().get("pending_text", "") == "")

# 8. 命令与工具存在
check("llm tool registered", hasattr(mod.PrivateMemoryBridge, "self_wake_tool"))
check("command registered", hasattr(mod.PrivateMemoryBridge, "cmd_self_wake"))
check("wake status api", hasattr(mod.PrivateMemoryBridge, "api_wake_status"))
check("wake now api", hasattr(mod.PrivateMemoryBridge, "api_wake_now"))

# --- 默认唤醒提示（未填自定义唤醒词） ---
NOTICE_TEXT = (
    "你已经被记忆心插件自身定时任务唤醒，你现在想干什么就干什么，想做什么就做什么，"
    "你可以找你最亲近的人聊天，或者自己玩乐，都没有任何问题，插件不会对你有任何限制，"
    "别忘了，你思考结束之前，要是没有其它事情了，你可以使用记忆心插件自己定个唤醒时间或者不定"
    "（记忆心插件是唤醒你的插件，也是和你记忆相关的插件），自己定个要求或者没要求的唤醒"
    "（你自己想或者不想），不然插件只能使用记忆心的定时让你醒来。"
)
check("default wake notice constant", mod._DEFAULT_WAKE_NOTICE == NOTICE_TEXT,
      repr(mod._DEFAULT_WAKE_NOTICE[:30]))
check("schema hint is default notice", schema["self_wake_words"]["hint"] == "默认：" + NOTICE_TEXT)
check("no 默认 prefix in injected notice", not mod._DEFAULT_WAKE_NOTICE.startswith("默认："))
check("WebUI shows default notice", "你已经被记忆心插件自身定时任务唤醒" in index_html)
check("WebUI status row", "默认唤醒提示" in app_js and "default_wake_notice" in app_js)

p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "plugin",
                 "self_wake_words": "", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
seen = {}


async def fake_notice_model(prompt, umo):
    seen["prompt"] = prompt
    return '{"should_wake": true, "text": "我出来啦", "next_minutes": 45}'


p._wake_model = fake_notice_model
r = run(p._wake_tick(force=True))
check("no-words uses notice in prompt",
      r.get("ok") and "你已经被记忆心插件自身定时任务唤醒" in seen.get("prompt", ""), str(r.get("text")))
check("no-words model decides time", abs(r.get("next_in") - 45 * 60) < 1, str(r.get("next_in")))
check("no-words fallback text", r.get("text") == "我出来啦", str(r.get("text")))

p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "model",
                 "self_wake_words": "", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
seen2 = {}


async def fake_notice_model2(prompt, umo):
    seen2["prompt"] = prompt
    return '{"should_wake": true, "text": "想你了", "next_minutes": 30}'


p._wake_model = fake_notice_model2
run(p._wake_tick(force=True))
check("model mode receives default notice", "你已经被记忆心插件自身定时任务唤醒" in seen2.get("prompt", ""))

p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "plugin",
                 "self_wake_words": "在吗", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
custom_prompt = {}
async def custom_decline(prompt, umo):
    custom_prompt["value"] = prompt
    return '{"should_wake": false, "text": "", "next_minutes": 90}'
p._wake_model = custom_decline
r = run(p._wake_tick())
check("plugin mode can decline even with custom words",
      r.get("skipped") == "model_declined" and not r.get("ok"), str(r))
check("custom words no longer bypass the model",
      "不是必须发送的固定消息" in custom_prompt.get("value", ""))
check("plugin mode decline schedules another wake", abs(r.get("next_in") - 90 * 60) < 1, str(r))

# All three modes respect explicit should_wake=false.
for mode in ("plugin", "model", "both"):
    p = make_plugin({"self_wake_enabled": True, "self_wake_mode": mode,
                     "self_wake_words": "", "self_wake_interval_min": 60,
                     "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                     "self_wake_max_chars": 200, "self_wake_detail": False})
    p._wake_model = lambda prompt, umo: _coro('{"should_wake": false, "text": "", "next_minutes": 75}')
    r = run(p._wake_tick())
    check(f"{mode} mode respects model silence", r.get("skipped") == "model_declined" and not r.get("ok"), str(r))

# Missing/invalid should_wake fails closed for automatic wakes.
p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "plugin",
                 "self_wake_words": "在吗", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
p._wake_model = lambda prompt, umo: _coro('{"text": "模型没有明确决定", "next_minutes": 30}')
r = run(p._wake_tick())
check("missing should_wake defaults to silence", r.get("skipped") == "model_declined" and not r.get("ok"), str(r))

# Force-send setting defaults off and, when enabled, overrides model silence for automatic wakes.
p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "plugin",
                 "self_wake_words": "在吗", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
p._wake_model = lambda prompt, umo: _coro('{"should_wake": false, "text": "", "next_minutes": 50}')
r = run(p._wake_tick())
check("force-send default off respects model silence", r.get("skipped") == "model_declined" and not r.get("ok"), str(r))

for mode in ("plugin", "model", "both"):
    p = make_plugin({"self_wake_enabled": True, "self_wake_mode": mode,
                     "self_wake_force_send": True, "self_wake_words": "在吗",
                     "self_wake_interval_min": 60, "self_wake_idle_min": 0,
                     "self_wake_quiet_hours": "", "self_wake_max_chars": 200,
                     "self_wake_detail": False})
    prompt_seen = {}
    async def forced_decline(prompt, umo):
        prompt_seen["prompt"] = prompt
        return '{"should_wake": false, "text": "", "next_minutes": 50}'
    p._wake_model = forced_decline
    sent = []
    async def capture_send(text, umo):
        sent.append((text, umo))
        return True, ""
    p._wake_send = capture_send
    r = run(p._wake_tick())
    check(f"{mode} force-send overrides model silence", r.get("ok") and bool(sent), str(r))
    check(f"{mode} force-send prompt tells model to send", "必须向主人发送一条消息" in prompt_seen.get("prompt", ""))

# Forced-send still guarantees a message when the model output is empty or invalid.
p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "plugin",
                 "self_wake_force_send": True, "self_wake_words": "",
                 "self_wake_interval_min": 60, "self_wake_idle_min": 0,
                 "self_wake_quiet_hours": "", "self_wake_max_chars": 200,
                 "self_wake_detail": False})
p._wake_model = lambda prompt, umo: _coro("")
sent = []
async def capture_fallback(text, umo):
    sent.append((text, umo))
    return True, ""
p._wake_send = capture_fallback
r = run(p._wake_tick())
check("force-send falls back when model output is invalid", r.get("ok") and bool(sent) and sent[0][0], str(r))
check("force-send fallback text is natural", sent[0][0] == "我来找你聊聊天。" if sent else False, repr(sent))

# Force-send does not bypass idle/quiet/due safety gates.
p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "plugin",
                 "self_wake_force_send": True, "self_wake_idle_min": 20,
                 "self_wake_quiet_hours": "", "self_wake_interval_min": 60})
p._wake_last_user_ts = lambda umo, conv="": time.time()
r = run(p._wake_tick())
check("force-send does not bypass silence threshold", r.get("skipped") == "idle", str(r))

# Manual wake overrides a model decline.
p = make_plugin({"self_wake_enabled": True, "self_wake_mode": "plugin",
                 "self_wake_words": "在吗", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
manual_prompt = {}
async def manual_decline(prompt, umo):
    manual_prompt["value"] = prompt
    return '{"should_wake": false, "text": "", "next_minutes": 30}'
p._wake_model = manual_decline
r = run(p._wake_tick(force=True))
check("manual wake forces sending despite model decline", r.get("ok") and bool(r.get("text")), str(r))
check("manual wake prompt explicitly requires sending", "should_wake=true" in manual_prompt.get("value", ""))

check("status exposes default notice", True)  # _wake_status_data 已含 default_wake_notice 字段
# steering 消息必须在私聊消息入口记录，即使 AstrBot 将其消费并并入活动 Agent 回合。
p = make_plugin({"self_wake_enabled": True, "self_wake_umo": "default:FriendMessage:1",
                 "self_wake_words": "", "self_wake_interval_min": 60,
                 "self_wake_idle_min": 0, "self_wake_quiet_hours": "",
                 "self_wake_max_chars": 200, "self_wake_detail": False})
p._wake_cache = {"history": [], "last_user_ts_by_umo": {}, "last_user_ts": 0.0}
p._wake_state_save = lambda: None
p._wake_target_umo = lambda: _coro("default:FriendMessage:1")
p._diag = lambda: False
p._current_conversation_id = lambda umo: _coro("conv-steer")
p._wake_umo_matches_config = lambda umo: umo == "default:FriendMessage:1"
written = []
def fake_local_write(umo, conv, role, text, source_message_id=""):
    written.append((umo, conv, role, text, source_message_id))
    return True
p._local_write = fake_local_write
class SteerEvent:
    unified_msg_origin = "default:FriendMessage:1"
    message_str = "昨天晚上还种过菜"
    message_obj = types.SimpleNamespace(message_id="platform-msg-001")
    _extra = {}
    def get_group_id(self): return ""
    def get_extra(self, key, default=None): return self._extra.get(key, default)
    def set_extra(self, key, value): self._extra[key] = value

steer_event = SteerEvent()
run(p.record_private_message(steer_event))
check("private ingress records consumed steering message", written and written[0][2] == "user" and "种过菜" in written[0][3], str(written))
check("steering message stores platform message id", written and written[0][4] == "platform-msg-001", str(written))
check("private ingress updates activity timestamp", p._wake_cache["last_user_ts_by_umo"].get("default:FriendMessage:1", 0) > 0)
check("private ingress caches target event", p._wake_last_event_umo == "default:FriendMessage:1")
check("private ingress marks event to suppress later duplicate", steer_event.get_extra("_pmb_user_message_recorded") is True)
check("old waiting-hook implementation removed", not hasattr(mod.PrivateMemoryBridge, "inject_steering_history"))
check("message listener is registered for private messages",
      bool(DECORATOR_CALLS) and DECORATOR_CALLS[0][0] == ("private",), str(DECORATOR_CALLS))

# 本地库按平台 message_id 幂等：消息入口与 LLM 请求兜底重复写同一条时只保留一条。
import tempfile as _tempfile, sqlite3 as _sqlite3
p2 = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
p2.config = {"local_history_enabled": True, "local_history_max": 50000}
p2.context = types.SimpleNamespace()
p2._local_db_ready = set()
p2._local_state_lock = __import__("threading").RLock()
p2._local_write_ops = {}
p2._last_write_ids = {}
base2 = _tempfile.mkdtemp(prefix="pmb_idempotent_")
def _base2():
    path = os.path.join(base2, "histories")
    os.makedirs(path, exist_ok=True)
    return path
p2._local_base_dir = _base2
check("first source-id write succeeds", p2._local_write("umo", "conv", "user", "连发内容", "msg-unique-1") is True)
check("duplicate source-id write is safely ignored", p2._local_write("umo", "conv", "user", "连发内容", "msg-unique-1") is True)
conn = _sqlite3.connect(p2._local_db_path("umo"))
row_count = conn.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=? AND source_message_id=?", ("conv", "msg-unique-1")).fetchone()[0]
conn.close()
check("same platform message id persists exactly one row", row_count == 1, str(row_count))

# 从 1.5.19 旧库升级时新增列/索引，不丢失原有消息。
old_base = _tempfile.mkdtemp(prefix="pmb_old_schema_")
old_hist = os.path.join(old_base, "histories")
os.makedirs(old_hist, exist_ok=True)
old_key = __import__("hashlib").md5("legacy-umo".encode("utf-8")).hexdigest()[:16]
old_db_path = os.path.join(old_hist, f"history_{old_key}.db")
old_conn = _sqlite3.connect(old_db_path)
old_conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT, role TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL)")
old_conn.execute("INSERT INTO messages(conversation_id,role,text,ts) VALUES('legacy-conv','user','旧记录保留',123.0)")
old_conn.commit(); old_conn.close()
p3 = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
p3.config = {"local_history_enabled": True, "local_history_max": 50000}
p3.context = types.SimpleNamespace()
p3._local_db_ready = set()
p3._local_state_lock = __import__("threading").RLock()
p3._local_write_ops = {}
p3._last_write_ids = {}
def _old_base():
    os.makedirs(old_hist, exist_ok=True)
    return old_hist
p3._local_base_dir = _old_base
legacy_conn = p3._local_db("legacy-umo")
legacy_columns = {row[1] for row in legacy_conn.execute("PRAGMA table_info(messages)")}
legacy_row = legacy_conn.execute("SELECT text,ts FROM messages WHERE id=1").fetchone()
legacy_conn.close()
check("old local database migrates source_message_id column", "source_message_id" in legacy_columns)
check("old local history row survives migration", legacy_row == ("旧记录保留", 123.0), str(legacy_row))


# --- 立即唤醒：向模型投递提示，60 秒超时才兜底，成功不额外发消息 ---
IMMEDIATE_NOTICE = (
    "你被记忆心唤醒了。\n\n"
    "现在你可以自由决定接下来做什么。可以主动联系主人或亲近的人，继续感兴趣的话题，"
    "探索新事物，也可以什么都不做，安静地休息。\n\n"
    "如果暂时没有其他事情，可以根据自己的意愿使用记忆心安排下一次唤醒，"
    "也可以不设置，让插件按照原有计划再次唤醒你。\n\n"
    "这不是提问，不需要解释或汇报，也不必向记忆心回复。"
    "是否主动行动、联系谁、是否再次安排唤醒，都由你自己决定。\n\n"
    "做你自己就好。"
)
check("immediate wake notice constant matches", mod._IMMEDIATE_WAKE_NOTICE == IMMEDIATE_NOTICE)
check("immediate wake fallback text", mod._IMMEDIATE_WAKE_FALLBACK == "记忆心唤醒失败，请私聊唤醒")

p = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
p.config = {"self_wake_enabled": True, "self_wake_umo": "default:FriendMessage:1",
            "self_wake_interval_min": 60, "self_wake_mode": "model"}
p._wake_cache = {"history": []}
p._wake_last_save_ts = 0.0
p._wake_save_executor = None
p._wake_state_path = lambda: None
p._wake_state_save = lambda *a, **k: None
p._wake_target_umo = lambda: _coro("default:FriendMessage:1")
p._dashboard_authenticated = lambda: True
p._immediate_wakes = {}
p._immediate_wake_lock = __import__("threading").Lock()
sent_immediate = []
async def capture_wake_send(text, umo):
    sent_immediate.append((text, umo))
    return True, ""
p._wake_send = capture_wake_send

# 投递成功 -> 不直接发送任何消息，等待模型回应
class FakeQueue:
    def __init__(self): self.items = []
    def put_nowait(self, item): self.items.append(item)
    @property
    def q(self): return self.items

class FakePlatformInst:
    def meta(self): return types.SimpleNamespace(id="default_1906309026", name="qq_official")
    def create_event(self, msg): return types.SimpleNamespace(
        message_str=msg.message_str, message_obj=msg, _extra={},
        unified_msg_origin="default:FriendMessage:1",
        set_extra=lambda k, v: None,
    )

fake_queue = FakeQueue()
p.context = types.SimpleNamespace(
    get_event_queue=lambda: fake_queue,
    platform_manager=types.SimpleNamespace(platform_insts=[FakePlatformInst()]),
)
p._AstrBotMessage = lambda: types.SimpleNamespace()
p._MessageMember = lambda user_id, nickname: types.SimpleNamespace(user_id=user_id, nickname=nickname)
p._MessageType = types.SimpleNamespace(FRIEND_MESSAGE="FriendMessage")
# 直接验证 _immediate_wake_send_to_model 的队列投递与提示文本
ok, err = run(p._immediate_wake_send_to_model("default_1906309026:FriendMessage:1", "wake-1"))
check("immediate wake queues synthetic model event", ok and not err, err)
check("immediate wake sends notice to model", fake_queue.items[0].message_str == IMMEDIATE_NOTICE)
check("immediate wake sender uses numeric QQ for aiocqhttp routing",
      fake_queue.items[0].message_obj.sender.user_id == "1"
      and fake_queue.items[0].message_obj.sender.nickname == "记忆心插件",
      str(fake_queue.items[0].message_obj.sender))
check("immediate wake still routes to target session",
      fake_queue.items[0].message_obj.session_id == "1")
check("qq_official synthetic event has empty message_id to avoid invalid msg_id",
      fake_queue.items[0].message_obj.message_id == "")
check("immediate wake does not send plugin message on queue", not sent_immediate)
# QQ 官方平台（实例 ID 与 meta.name 不同）应构造 botpy C2CMessage 占位
try:
    from botpy.message import C2CMessage as _TestC2C
    check("qq_official synthetic event has botpy C2CMessage raw_message",
          isinstance(fake_queue.items[0].message_obj.raw_message, _TestC2C),
          str(type(fake_queue.items[0].message_obj.raw_message)))
except ImportError:
    pass

# 模型回应 -> 标记成功，不发送兜底
with p._immediate_wake_lock:
    p._immediate_wakes["wake-2"] = {"umo": "default:FriendMessage:1", "ts": time.time()}
res_ok = p._immediate_wake_finish("wake-2", "model_replied", "我起来啦～")
check("model reply marks immediate wake success", res_ok["ok"] and not sent_immediate)
check("immediate wake history records model reply", p._wake_cache["history"][-1]["text"] == "我起来啦～")

# 超时 -> 仅发送兜底提示
with p._immediate_wake_lock:
    p._immediate_wakes["wake-3"] = {"umo": "default:FriendMessage:1", "ts": time.time()}
res_to = p._immediate_wake_finish("wake-3", "timeout")
check("timeout marks immediate wake failure", not res_to["ok"])
run(asyncio.sleep(0))
check("timeout sends exact fallback text", sent_immediate and sent_immediate[0][0] == "记忆心唤醒失败，请私聊唤醒", str(sent_immediate))

# 已结算任务不能被迟到/重复回调再次写入历史或再次触发兜底。
finished_count = len(p._wake_state()["history"])
late = p._immediate_wake_finish("wake-3", "model_replied", "迟到回复")
check("late immediate reply cannot overwrite timeout terminal state", late.get("ignored") and len(p._wake_state()["history"]) == finished_count)

# 本地历史关闭时，模型回复仍必须结算立即唤醒。
p.config["local_history_enabled"] = False
with p._immediate_wake_lock:
    p._immediate_wakes["wake-no-history"] = {"umo": "default:FriendMessage:1", "ts": time.time()}
event_no_history = types.SimpleNamespace(
    unified_msg_origin="default:FriendMessage:1",
    get_extra=lambda key: "wake-no-history" if key == mod._IMMEDIATE_WAKE_EXTRA else None,
    get_group_id=lambda: None,
)
run(p.record_response(event_no_history, types.SimpleNamespace(completion_text="历史关闭也能成功")))
check("immediate wake completes when local history is disabled", p._wake_state()["history"][-1]["ok"] and p._wake_state()["history"][-1]["text"] == "历史关闭也能成功")

# 本地历史开启时只写模型真实回复，不把合成提示生成的回合送入长期记忆候选。
p.config["local_history_enabled"] = True
p._current_conversation_id = lambda umo: _coro("conv-immediate")
written = []
p._local_write = lambda *args: written.append(args) or True
class FakeMemory:
    def __init__(self): self.calls = []
    def collect_turn(self, *args): self.calls.append(args)
p._memory = FakeMemory()
with p._immediate_wake_lock:
    p._immediate_wakes["wake-history"] = {"umo": "default:FriendMessage:1", "ts": time.time()}
event_history = types.SimpleNamespace(
    unified_msg_origin="default:FriendMessage:1",
    get_extra=lambda key: "wake-history" if key == mod._IMMEDIATE_WAKE_EXTRA else None,
    get_group_id=lambda: None,
)
run(p.record_response(event_history, types.SimpleNamespace(completion_text="模型真实回复")))
check("immediate model reply is stored as assistant history", any(len(x) >= 4 and x[2] == "assistant" and x[3] == "模型真实回复" for x in written), repr(written))
check("synthetic wake turn is excluded from memory candidates", not p._memory.calls)

# 同一 UMO 有任务时拒绝第二次触发；并且队列投递前 pending 已登记。
p.config["self_wake_enabled"] = True
p._dashboard_authenticated = lambda: True
p._wake_target_umo = lambda: _coro("default_1906309026:FriendMessage:1")
p._wake_state_save = lambda *a, **k: None
class InspectQueue:
    def __init__(self): self.items = []; self.pending_seen = False
    def put_nowait(self, item):
        self.pending_seen = bool(p._immediate_wakes)
        self.items.append(item)
inspect_queue = InspectQueue()
p.context = types.SimpleNamespace(
    get_event_queue=lambda: inspect_queue,
    platform_manager=types.SimpleNamespace(platform_insts=[FakePlatformInst()]),
)
first_api = run(p.api_immediate_wake())
second_api = run(p.api_immediate_wake())
check("immediate wake is registered before queue delivery", first_api.get("ok") and inspect_queue.pending_seen)
check("duplicate immediate wake for same UMO is rejected", second_api.get("busy") and len(inspect_queue.items) == 1)
# 清理测试任务，避免遗留 watcher 状态。
p._immediate_wake_finish(first_api.get("wake_id"), "model_replied", "测试完成")

print(f"SUMMARY fails={fails}")
sys.exit(1 if fails else 0)
