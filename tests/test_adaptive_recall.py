# -*- coding: utf-8 -*-
"""1.5.2 跨轮复用验收：断言式，真实调用 main._keywords / _has_entity_token / _is_topic_shift"""
import importlib.util, sys, types
from collections import namedtuple

def load():
    m = types.ModuleType('astrbot'); api = types.ModuleType('astrbot.api')
    api.logger = types.SimpleNamespace(info=print, warning=print, debug=print)
    ev = types.ModuleType('astrbot.api.event')
    class DF:
        def command(self, *a, **k): return lambda f: f
        def on_llm_request(self, *a, **k): return lambda f: f
        def on_llm_response(self, *a, **k): return lambda f: f
        def on_waiting_llm_request(self, *a, **k): return lambda f: f
    ev.filter = DF()
    class AME: pass
    ev.AstrMessageEvent = AME
    st = types.ModuleType('astrbot.api.star')
    class Star:
        def __init__(self, c=None): pass
    st.Star = Star; st.Context = object; st.register = lambda *a, **k: (lambda c: c)
    sys.modules.update({'astrbot': m, 'astrbot.api': api, 'astrbot.api.event': ev, 'astrbot.api.star': st})
    path = sys.argv[1] if len(sys.argv) > 1 else '/root/data/plugins/astrbot_plugin_private_memory_bridge/main.py'
    spec = importlib.util.spec_from_file_location('pmb', path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod

mod = load()

def has_entity(cur_kw):
    return any(mod._has_entity_token(k) for k, _w in cur_kw)

def judge(text, prev_kw, prev_age=5):
    """复刻 inject_history 里的复用判定（同一份常量/函数，不重写逻辑）"""
    local_kw = mod._keywords(text, 2)
    turn = mod._is_topic_shift(text)
    # 与 inject_history 同源: 调用源码里的 _kw_overlap（归一化匹配）
    overlap = mod._kw_overlap(local_kw, prev_kw)
    he = has_entity(local_kw)
    reuse = (not turn) and prev_age <= 600 and (overlap or (not he and len(local_kw) < 5))
    return local_kw, he, turn, overlap, reuse

# ---- 断言契约：输入 -> 期望 (has_entity, turn, reuse)；prev 固定为 ["小明","钓鱼","后山"] ----
PREV = [("小明", 2.0), ("钓鱼", 2.0), ("后山", 2.0)]

CASES = [
    ("然后呢",             False, False, True,  "纯追问: 无实词, 复用"),
    ("后来怎么样了",        False, False, True,  "纯追问(怎么样已入_STOP), 复用"),
    ("那小明呢",            True,  False, True,  "含实词, 与pre重叠 -> 复用"),
    ("还记得小红吗",        True,  False, False, "含实词小红, 无overlap -> 不复用"),
    ("那小明、小红、小刚、小李、小王呢", True, False, True, "多词+overlap -> 不被len<5拦"),
    ("对了，换个话题",      None,  True,  False, "转折词强制不复用"),
    ("另外一个人也去了",    True,  False, False, "非转折, 有实词, 无overlap"),
]

fails = 0
for text, exp_he, exp_turn, exp_reuse, note in CASES:
    lk, he, turn, overlap, reuse = judge(text, PREV)
    ok = (exp_he is None or exp_he == he) and turn == exp_turn and reuse == exp_reuse
    if not ok: fails += 1
    print(f"[{'PASS' if ok else 'FAIL'}] {text!r} | note={note}")
    print(f"   _keywords={lk}")
    print(f"   has_entity={he}(exp {exp_he}) turn={turn}(exp {exp_turn}) overlap={overlap} reuse={reuse}(exp {exp_reuse})")

# ---- 对照组: prev 不含"小明" -> 那小明呢 必须不复用 ----
print("--- 对照: prev=['钓鱼','后山'] ---")
lk, he, turn, overlap, reuse = judge("那小明呢", [("钓鱼", 2.0), ("后山", 2.0)])
ok = reuse is False
if not ok: fails += 1
print(f"[{'PASS' if ok else 'FAIL'}] 那小明呢 reuse={reuse}(exp False) overlap={overlap} _keywords={lk}")

print("--- TTL: 首记录 11 分钟前 ---")
lk, he, turn, overlap, reuse = judge("然后呢", PREV, prev_age=660)
ok = reuse is False
if not ok: fails += 1
print(f"[{'PASS' if ok else 'FAIL'}] 然后呢(age=660s) reuse={reuse}(exp False)")

print("--- _has_entity_token 逐词 ---")
for w, exp in [("然后呢",False),("那小明",True),("记得小红",True),("小红吗",True),("怎么样",False),("后来怎么样",False),("小刚小李",True)]:
    got = mod._has_entity_token(w)
    ok = got == exp
    if not ok: fails += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {w!r} -> {got}(exp {exp})")

print(f"\nSUMMARY fails={fails}")
sys.exit(1 if fails else 0)
