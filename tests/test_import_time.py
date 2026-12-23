# -*- coding: utf-8 -*-
"""导入时间回归：历史记录时间取自 conversation_events，不再用导入时刻。"""
import asyncio
import importlib.util
import os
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


class Ev:
    def __init__(self, seq, role, text, ts):
        self.seq = seq
        self.created_at = ts
        self.payload = {"message": {"role": role,
                                    "content": [{"type": "text", "text": text}]}}


class Store:
    def __init__(self, rows):
        self.rows = rows

    async def events(self, cid, **kw):
        after = kw.get("after_seq", 0)
        limit = kw.get("limit", 1000)
        return [r for r in self.rows if r.seq > after][:limit]


class Manager:
    def __init__(self, rows):
        self.db = types.SimpleNamespace(conversation_store=Store(rows))


fails = 0

# --- 1. 事件时间对齐 ---
rows = [Ev(1, "user", "第一句话", 1700000000.0),
        Ev(2, "assistant", "第一句回复", 1700000060.0)]
records = [("user", "第一句话", 0.0), ("assistant", "第一句回复", 0.0)]
aligned = mod.PrivateMemoryBridge._match_event_times(
    records, [("user", "第一句话", 1700000000.0), ("assistant", "第一句回复", 1700000060.0)])
ok = [r[2] for r in aligned] == [1700000000.0, 1700000060.0]
print(f"[{'PASS' if ok else 'FAIL'}] align event timestamps: {aligned}")
fails += not ok

# --- 2. 对不上时间时保持 0，而不是当前时间 ---
records = [("user", "事件里没有这句话", 0.0)]
aligned = mod.PrivateMemoryBridge._match_event_times(
    records, [("user", "第一句话", 1700000000.0)])
ok = aligned[0][2] == 0.0
print(f"[{'PASS' if ok else 'FAIL'}] unmatched keeps ts=0: {aligned}")
fails += not ok

# --- 3. _conversation_records 用事件时间 ---
async def check_records():
    mgr = Manager(rows)

    async def get_conversation(umo, cid):
        return types.SimpleNamespace(history=[
            {"role": "user", "content": "第一句话"},
            {"role": "assistant", "content": "第一句回复"},
        ])

    mgr.get_conversation = get_conversation
    plugin = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    recs = await plugin._conversation_records(mgr, "umo-a", "cid-a")
    return [r[2] for r in recs]

got = asyncio.run(check_records())
ok = got == [1700000000.0, 1700000060.0]
print(f"[{'PASS' if ok else 'FAIL'}] import uses event time: {got}")
fails += not ok

# --- 4. 没有 events API 时退化为 0，不写导入时间 ---
class NoStoreManager:
    db = types.SimpleNamespace()

async def check_no_events():
    mgr = NoStoreManager()

    async def get_conversation(umo, cid):
        return types.SimpleNamespace(history=[{"role": "user", "content": "一句话"}])

    mgr.get_conversation = get_conversation
    plugin = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    recs = await plugin._conversation_records(mgr, "umo-a", "cid-a")
    return [r[2] for r in recs]

got = asyncio.run(check_no_events())
ok = got == [0.0]
print(f"[{'PASS' if ok else 'FAIL'}] no events API -> ts=0: {got}")
fails += not ok

# --- 5. 时间型检索跳过 ts=0 ---
fd, db_path = tempfile.mkstemp(suffix=".db")
os.close(fd)
try:
    import sqlite3
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, conversation_id TEXT, role TEXT, text TEXT, ts REAL)")
    conn.executemany("INSERT INTO messages VALUES(?,?,?,?,?)", [
        (1, "conv-a", "user", "有时间的消息", 1000.0),
        (2, "conv-a", "user", "时间未知的消息", 0.0),
    ])
    conn.commit()
    conn.close()
    plugin = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    plugin._local_db = lambda umo: sqlite3.connect(db_path)
    rows_out = plugin._local_time_records("umo-a", "first", 5, exclude_last_id=0)
    ok = [r[1] for r in rows_out] == ["有时间的消息"]
    print(f"[{'PASS' if ok else 'FAIL'}] time query skips ts=0: {rows_out}")
    fails += not ok
finally:
    try:
        os.remove(db_path)
    except OSError:
        pass


# --- 6. 重复导入时纠正已有记录的时间 ---
fd, db_path = tempfile.mkstemp(suffix=".db")
os.close(fd)
try:
    import sqlite3
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT, role TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL)")
    conn.execute("INSERT INTO messages(conversation_id,role,text,ts) VALUES('cid-a','user','第一句话',9999999999.0)")
    conn.commit()
    conn.close()
    plugin = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    plugin.config = {}
    plugin._local_db = lambda umo: sqlite3.connect(db_path)
    n = plugin._local_import_records("umo-a", "cid-a",
                                     [("user", "第一句话", 1700000000.0)])
    conn = sqlite3.connect(db_path)
    ts = conn.execute("SELECT ts FROM messages WHERE text='第一句话'").fetchone()[0]
    conn.close()
    ok = n == 0 and abs(ts - 1700000000.0) < 1
    print(f"[{'PASS' if ok else 'FAIL'}] duplicate import repairs ts: inserted={n} ts={ts}")
    fails += not ok
finally:
    try:
        os.remove(db_path)
    except OSError:
        pass

print(f"SUMMARY fails={fails}")
sys.exit(1 if fails else 0)
