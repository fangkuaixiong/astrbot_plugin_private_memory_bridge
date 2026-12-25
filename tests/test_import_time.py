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


# --- 7. think-only 文本不写入 ---
ok = mod._plain_text([{"type": "think", "think": "内部思考"}]) == ""
print(f"[{'PASS' if ok else 'FAIL'}] think-only -> empty")
fails += not ok

# --- 8. tool-only 文本不写入 ---
ok = mod._plain_text([{"type": "tool_use", "id": "t1", "name": "x"}]) == ""
print(f"[{'PASS' if ok else 'FAIL'}] tool-only -> empty")
fails += not ok

# --- 9. text+think 只取 text ---
ok = mod._plain_text([{"type": "think", "think": "x"},
                      {"type": "text", "text": "正文"}]) == "正文"
print(f"[{'PASS' if ok else 'FAIL'}] text+think -> text only")
fails += not ok

# --- 10. 普通字符串照旧 ---
ok = mod._plain_text("普通消息") == "普通消息"
print(f"[{'PASS' if ok else 'FAIL'}] plain string kept")
fails += not ok

# --- 11. 主动消息无事件时保留原时间 ---
aligned = mod.PrivateMemoryBridge._match_event_times(
    [("assistant", "主动发的消息", 1700000000.0)],
    [("user", "别的消息", 1700001000.0)])
ok = aligned[0][2] == 1700000000.0
print(f"[{'PASS' if ok else 'FAIL'}] unmatched keeps original ts: {aligned}")
fails += not ok

# --- 12. 短文本不做前缀误配 ---
aligned = mod.PrivateMemoryBridge._match_event_times(
    [("assistant", "没事", 0.0)],
    [("assistant", "没事的话那就先这样吧咱们明天再聊这件事", 1700002000.0)])
ok = aligned[0][2] == 0.0
print(f"[{'PASS' if ok else 'FAIL'}] short text no prefix match: {aligned}")
fails += not ok

# --- 13. 长文本前缀仍可匹配 ---
long_base = "这是一段相当长的消息正文，用来验证截断前缀匹配在长度足够时仍然生效，"
aligned = mod.PrivateMemoryBridge._match_event_times(
    [("user", long_base + "后面还有更多内容", 0.0)],
    [("user", long_base + "后面还有更多内容以及原始事件里更长的尾巴", 1700003000.0)])
ok = aligned[0][2] == 1700003000.0
print(f"[{'PASS' if ok else 'FAIL'}] long text prefix matches: {aligned}")
fails += not ok

# --- 14. think 块在实时写入时被跳过 ---
fd, db_path = tempfile.mkstemp(suffix=".db")
os.close(fd)
try:
    import sqlite3
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT, role TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL)")
    conn.commit()
    conn.close()
    plugin = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    plugin.config = {}
    plugin._local_db = lambda umo: sqlite3.connect(db_path)
    plugin._last_write_ids = {}
    plugin._local_state_lock = __import__("threading").RLock()
    plugin._local_write_ops = {}
    plugin._local_db_path = lambda umo: db_path
    plugin._local_write("umo-a", "cid-a", "assistant", [{"type": "think", "think": "x"}])
    conn = sqlite3.connect(db_path)
    n = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    conn.close()
    ok = n == 0
    print(f"[{'PASS' if ok else 'FAIL'}] live write skips think-only: rows={n}")
    fails += not ok
finally:
    try:
        os.remove(db_path)
    except OSError:
        pass


# --- 15. 清理只识别可确认的 think/tool 列表，不误删多媒体/未知/混合内容 ---
fd, db_path = tempfile.mkstemp(suffix=".db")
os.close(fd)
try:
    import sqlite3
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, text TEXT)")
    conn.executemany("INSERT INTO messages(id,text) VALUES(?,?)", [
        (1, "[{'type': 'think', 'think': '内部思考'}]"),
        (2, "[{'type': 'tool_use', 'name': 'lookup'}]"),
        (3, "[{'type': 'think', 'think': 'x'}, {'type': 'text', 'text': '正文'}]"),
        (4, "[{'type': 'image', 'url': 'local://image'}]"),
        (5, "[{'type': 'audio', 'url': 'local://audio'}]"),
        (6, "[{'type': 'custom_block', 'content': 'unknown'}]"),
        (7, "[{'type': 'think', 'think': 'truncated'}"),
        (8, "['plain item']"),
    ])
    conn.commit()
    got = mod.PrivateMemoryBridge._nontext_row_ids(conn)
    conn.close()
    ok = got == [1, 2]
    print(f"[{'PASS' if ok else 'FAIL'}] cleanup only exact think/tool lists: {got}")
    fails += not ok
finally:
    try:
        os.remove(db_path)
    except OSError:
        pass

print(f"SUMMARY fails={fails}")
sys.exit(1 if fails else 0)
