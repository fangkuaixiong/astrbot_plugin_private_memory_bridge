# -*- coding: utf-8 -*-
"""清空插件聊天记录回归：只删插件 histories 里的 messages，不碰 AstrBot 数据。"""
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
    spec = importlib.util.spec_from_file_location("pmb_clear_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mod = load(sys.argv[1] if len(sys.argv) > 1 else
           os.path.join(os.path.dirname(__file__), "..", "main.py"))

fails = 0
root = tempfile.mkdtemp()
hist = os.path.join(root, "histories")
os.makedirs(hist)
other = os.path.join(root, "astrbot_data_v4.db")

def make_db(path, rows):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, "
              "conversation_id TEXT, role TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL)")
    c.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
              "fact TEXT NOT NULL, keywords TEXT NOT NULL DEFAULT '', "
              "verified INTEGER NOT NULL DEFAULT 0, ts REAL NOT NULL)")
    c.executemany("INSERT INTO messages(conversation_id,role,text,ts) VALUES(?,?,?,?)", rows)
    c.commit()
    c.close()

try:
    make_db(os.path.join(hist, "history_a.db"),
            [("cid-a", "user", "第一句", 1000.0), ("cid-a", "assistant", "回复", 1001.0)])
    make_db(os.path.join(hist, "history_b.db"), [("cid-b", "user", "另一句", 2000.0)])
    make_db(other, [("cid-x", "user", "AstrBot 会话", 3000.0)])

    plugin = mod.PrivateMemoryBridge.__new__(mod.PrivateMemoryBridge)
    plugin._local_base_dir = lambda: hist
    plugin._cache = {}
    plugin._last_recall = {}
    plugin._last_write_ids = {}
    plugin._kw_cache = {}

    res = plugin._clear_local_history_sync()
    ok = res["files"] == 2 and res["cleared"] == 3 and res["total_before"] == 3 \
        and res["total_after"] == 0 and not res["errors"]
    print(f"[{'PASS' if ok else 'FAIL'}] clear plugin histories: {res}")
    fails += not ok

    # 插件库已空
    c = sqlite3.connect(os.path.join(hist, "history_a.db"))
    left = c.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    c.close()
    ok = left == 0
    print(f"[{'PASS' if ok else 'FAIL'}] plugin db messages emptied: {left}")
    fails += not ok

    # AstrBot 会话库没被动
    c = sqlite3.connect(other)
    untouched = c.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    c.close()
    ok = untouched == 1
    print(f"[{'PASS' if ok else 'FAIL'}] AstrBot db untouched: {untouched}")
    fails += not ok

    # facts 表保留
    c = sqlite3.connect(os.path.join(hist, "history_b.db"))
    has_facts = c.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
    c.close()
    ok = has_facts == 0
    print(f"[{'PASS' if ok else 'FAIL'}] facts table still there: {has_facts}")
    fails += not ok

finally:
    import shutil
    shutil.rmtree(root, ignore_errors=True)



# --- 二级确认弹窗文案检查 ---
html_path = os.path.join(os.path.dirname(__file__), "..", "views", "old_history", "index.html")
js_path = os.path.join(os.path.dirname(__file__), "..", "views", "old_history", "app.js")
html = open(html_path, encoding="utf-8").read()
js = open(js_path, encoding="utf-8").read()
checks = {
    "prompt text": "是否删除插件自带的聊天记录？（平常使用不建议删除，除非出现时间错误或者记忆错乱）" in html,
    "confirm button": ">确定删除<" in html,
    "cancel button": ">取消<" in html,
    "modal wired": "askClearConfirm" in js and "confirmModal" in js,
    "no native confirm": "window.confirm" not in js,
    "cancel message": "已取消，插件聊天记录没有改动" in js,
}
for name, ok in checks.items():
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    fails += not ok

print(f"SUMMARY fails={fails}")
sys.exit(1 if fails else 0)
