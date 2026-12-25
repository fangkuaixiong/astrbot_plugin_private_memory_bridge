# -*- coding: utf-8 -*-
"""时间型记忆检索回归测试：分类器 + 本地时间查询（含排除本轮写入）。"""
import importlib.util
import os
import sqlite3
import sys
import tempfile
import types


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

    ev.filter = DF()
    ev.AstrMessageEvent = type("AstrMessageEvent", (), {})
    st = types.ModuleType("astrbot.api.star")
    st.Star = type("Star", (), {"__init__": lambda self, *a, **k: None})
    st.Context = object
    st.register = lambda *a, **k: (lambda c: c)
    sys.modules.update({"astrbot": m, "astrbot.api": api,
                        "astrbot.api.event": ev, "astrbot.api.star": st})
    spec = importlib.util.spec_from_file_location("pmb_time_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mod = load(sys.argv[1] if len(sys.argv) > 1 else
           os.path.join(os.path.dirname(__file__), "..", "main.py"))

# --- 1. 分类器 ---
cases = {
    "我和你第一次聊天是什么时候": "first",
    "我们最早的对话是哪天": "first",
    "初次和你聊天的时间": "first",
    "上次和你聊了什么": "latest",
    "最近一次聊天是什么时候": "latest",
    "最后一次和你对话是哪天": "latest",
    "第一次做饭是什么时候": "",
    "最近天气怎么样": "",
    "今天聊什么": "",
}
fails = 0
for text, expected in cases.items():
    got = mod._time_query_kind(text)
    ok = got == expected
    print(f"[{'PASS' if ok else 'FAIL'}] classify {text!r}: {got!r} (expect {expected!r})")
    fails += not ok

# --- 2. 本地时间查询 ---
fd, db_path = tempfile.mkstemp(suffix=".db")
os.close(fd)
try:
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, conversation_id TEXT, role TEXT, text TEXT, ts REAL)")
    conn.executemany("INSERT INTO messages VALUES(?,?,?,?,?)", [
        (1, "conv-a", "user", "最早的用户消息", 1000.0),
        (2, "conv-a", "assistant", "最早的助手回复", 1001.0),
        (3, "conv-b", "user", "后来的一条消息", 2000.0),
        (4, "conv-b", "user", "本轮当前提问", 3000.0),
    ])
    conn.commit()
    conn.close()

    plugin = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    plugin._local_db = lambda umo: sqlite3.connect(db_path)
    first = plugin._local_time_records("umo-a", "first", 5, exclude_last_id=4)
    latest = plugin._local_time_records("umo-a", "latest", 5, exclude_last_id=4)
    ok_first = [x[1] for x in first] == ["最早的用户消息", "最早的助手回复", "后来的一条消息"]
    ok_latest = [x[1] for x in latest] == ["后来的一条消息", "最早的助手回复", "最早的用户消息"]
    for name, ok in (("first: time ascending, current turn excluded", ok_first),
                     ("latest: time descending, current turn excluded", ok_latest)):
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
        fails += not ok

    # 无记录 -> 空列表
    empty = plugin._local_time_records("umo-a", "first", 5, exclude_last_id=0)
    print(f"[{'PASS' if empty else 'FAIL'}] has records when not excluded")
    fails += not bool(empty)
finally:
    try:
        os.remove(db_path)
    except OSError:
        pass

print(f"SUMMARY fails={fails}")
sys.exit(1 if fails else 0)
