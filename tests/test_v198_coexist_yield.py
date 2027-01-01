# -*- coding: utf-8 -*-
"""v1.9.8 心意共存回归：识别别家记忆注入、减量/让位开关、设置分组与日志完整性。"""
import asyncio
import json
import re
import unittest

from tests.test_import_events import main
from tests.test_group_isolation import _Event, _Manager, _PluginFactory, _Req

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]

_LONG_BODY = (
    "他今天又提起想养一只橘猫，说已经想好名字叫团子，周末准备去领养中心看看，"
    "还问了猫砂和猫粮怎么挑，看起来是真的下定决心了。"
)


class _Part:
    def __init__(self, text=""):
        self.text = text

    def mark_as_temp(self):
        return self


class _MemReq:
    def __init__(self, parts=None, system_prompt=""):
        self.extra_user_content_parts = [_Part(t) for t in (parts or [])]
        self.system_prompt = system_prompt


class CoexistMarkerTests(unittest.TestCase):
    def test_default_markers_and_parsing(self):
        markers = main._coexist_marker_list("")
        self.assertEqual(markers, list(main._COEXIST_BUILTIN_MARKERS))
        self.assertIn("<!--congling:memory-->", markers)
        self.assertIn("<memory_companion_context>", markers)
        self.assertIn("<memory_diary>", markers)

        raw = "  <momo:mem> \n\n<momo:mem>\n  <!--congling:memory-->\r\n"
        parsed = main._coexist_marker_list(raw)
        self.assertEqual(parsed, ["<momo:mem>", "<!--congling:memory-->"])

    def test_detects_congling_block(self):
        req = _MemReq(["<!--congling:memory-->\n" + _LONG_BODY])
        hits = main._coexist_detect(req, main._COEXIST_BUILTIN_MARKERS)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][0], "<!--congling:memory-->")
        self.assertEqual(hits[0][1], "从绫")

    def test_detects_memory_companion_and_diary(self):
        req_a = _MemReq(["<memory_companion_context>\n" + _LONG_BODY + "\n</memory_companion_context>"])
        hits_a = main._coexist_detect(req_a, main._COEXIST_BUILTIN_MARKERS)
        self.assertEqual([h[0] for h in hits_a], ["<memory_companion_context>"])

        req_b = _MemReq(["<memory_diary>\n" + _LONG_BODY + "\n</memory_diary>"])
        hits_b = main._coexist_detect(req_b, main._COEXIST_BUILTIN_MARKERS)
        self.assertEqual([h[0] for h in hits_b], ["<memory_diary>"])

    def test_skips_own_injected_block(self):
        req = _MemReq([main._INJECT_MARK + "\n<!--congling:memory-->\n" + _LONG_BODY])
        self.assertEqual(main._coexist_detect(req, main._COEXIST_BUILTIN_MARKERS), [])

    def test_skips_empty_pack_and_short_body(self):
        empty_pack = (
            "<memory_companion_context>\n"
            "本轮没有检索到足够相关的长期记忆，以下是空包占位说明，不代表任何事实，请忽略这段内容继续正常对话即可。\n"
            "</memory_companion_context>"
        )
        self.assertEqual(
            main._coexist_detect(_MemReq([empty_pack]), main._COEXIST_BUILTIN_MARKERS), []
        )
        short = "<memory_diary>记得喝水</memory_diary>"
        self.assertEqual(
            main._coexist_detect(_MemReq([short]), main._COEXIST_BUILTIN_MARKERS), []
        )

    def test_scans_system_prompt_and_custom_marker(self):
        req = _MemReq([], system_prompt="<custom_mem>\n" + _LONG_BODY + "\n</custom_mem>")
        self.assertEqual(main._coexist_detect(req, main._COEXIST_BUILTIN_MARKERS), [])
        hits = main._coexist_detect(req, ["<custom_mem>"])
        self.assertEqual([h[0] for h in hits], ["<custom_mem>"])

    def test_other_plugin_tags_not_default(self):
        req = _MemReq(["<core_memory>\n" + _LONG_BODY + "\n</core_memory>",
                       "<MemoryCompanion-Context>\n" + _LONG_BODY + "\n</MemoryCompanion-Context>"])
        self.assertEqual(main._coexist_detect(req, main._COEXIST_BUILTIN_MARKERS), [])


class CoexistHookTests(unittest.TestCase):
    def test_hook_priority_and_code_paths(self):
        src = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("@filter.on_llm_request(priority=-30)", src)
        self.assertIn('coexist_mode == "cede"', src)
        self.assertIn("budget_scale=0.5", src)
        self.assertIn('if coexist_mode == "reduce":', src)
        self.assertIn("_inject_fact_memory(req, text, owner, scope, diag)", src)
        self.assertIn("await self._inject_fact_memory(req, text, owner, scope, diag)", src)
        # 关键词历史在减量时按一半压缩，且不低于下限
        self.assertIn("max(_COEXIST_MIN_SCALE_CHARS, int(max_chars * 0.5))", src)

    def test_manager_budget_scale_scaling(self):
        mgr_src = (ROOT / "memory" / "manager.py").read_text(encoding="utf-8")
        self.assertIn("def retrieve_for_injection_async(self, owner, query, budget_scale=1.0)", mgr_src)
        self.assertIn("def retrieve_for_injection(self, owner, query, budget_scale=1.0)", mgr_src)
        self.assertIn("def _retrieve_for_injection_sync(", mgr_src)
        self.assertIn("budget_scale=budget_scale", mgr_src)
        self.assertIn("max(120, int(max_chars * scale))", mgr_src)


class _FakeMem:
    def __init__(self):
        self.calls = []

    async def retrieve_for_injection_async(self, owner, query, budget_scale=1.0):
        self.calls.append((owner, query, budget_scale))
        return "", []


class CoexistInjectionBehaviorTests(_PluginFactory):
    def _stub_wake(self, plugin):
        plugin._wake_umo_matches_config = lambda _umo: False
        plugin._wake_state = lambda: {}
        plugin._wake_state_save = lambda **_kwargs: None

    def _event(self):
        return _Event("1:FriendMessage:10001", text="我最喜欢的水果是什么？", message_id="p-new")

    def test_cede_skips_topic_and_keyword_history_but_keeps_facts(self):
        plugin = self._plugin(manager=_Manager(conv_id="conv-1"),
                              config={"coexist_yield_mode": "cede", "recent_skip_count": 0})
        self._stub_wake(plugin)
        mem = _FakeMem()
        plugin._memory = mem
        plugin._local_write("1:FriendMessage:10001", "conv-1", "user", "我最喜欢的水果是山竹", "p-old")
        called = {"local_search": 0}

        def _boom(*_a, **_k):
            called["local_search"] += 1
            return []

        plugin._local_search = _boom
        req = _Req()
        req.extra_user_content_parts.append(_Part("<!--congling:memory-->\n" + _LONG_BODY))
        asyncio.run(plugin.inject_history(self._event(), req))
        self.assertEqual(mem.calls, [])
        self.assertEqual(called["local_search"], 0)
        # 只有别家那一段，记忆心没有追加任何注入
        self.assertEqual(len(req.extra_user_content_parts), 1)

    def test_reduce_halves_keyword_history_budget_and_passes_half_scale(self):
        def _run(mode, marker_parts):
            plugin = self._plugin(
                manager=_Manager(conv_id="conv-1"),
                config={"coexist_yield_mode": mode, "recent_skip_count": 0,
                        "max_chars": 1000, "max_entries": 8, "max_chars_per_entry": 150,
                        "search_mode": "plugin", "min_keyword_len": 2,
                        "adaptive_recall_enabled": False},
            )
            self._stub_wake(plugin)
            mem = _FakeMem()
            plugin._memory = mem
            line = "蓝莓的颜色是深蓝色，" + "细节" * 90
            plugin._local_search = lambda umo, kw, conv: [(1.0, "user", line) for _ in range(20)]
            req = _Req()
            req.extra_user_content_parts.extend(_Part(t) for t in marker_parts)
            asyncio.run(plugin.inject_history(self._event(), req))
            return mem, req

        def _chars(req):
            injected = "\n".join(part.text for part in req.extra_user_content_parts)
            m = re.search(r"<private_memory_history_json>\n(.*?)\n</private_memory_history_json>", injected, re.S)
            return sum(len(x) for x in json.loads(m.group(1))) if m else 0

        mem_off, req_off = _run("off", [])
        self.assertEqual(mem_off.calls[0][2], 1.0)
        chars_off = _chars(req_off)
        self.assertGreater(chars_off, 500)
        self.assertLessEqual(chars_off, 1000)

        mem_red, req_red = _run("reduce", ["<!--congling:memory-->\n" + _LONG_BODY])
        self.assertEqual(mem_red.calls[0][2], 0.5)
        chars_red = _chars(req_red)
        self.assertGreater(chars_red, 0)
        self.assertLessEqual(chars_red, 500)


class CoexistConfigUiTests(unittest.TestCase):
    def test_schema_and_config_keys(self):
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        mode = schema["coexist_yield_mode"]
        self.assertEqual(mode["type"], "string")
        self.assertEqual(mode["default"], "reduce")
        self.assertEqual(mode["options"], ["reduce", "off", "cede"])
        self.assertEqual(mode["description"], "心意共存")
        markers = schema["coexist_yield_markers"]
        self.assertEqual(markers["type"], "string")
        self.assertEqual(markers["description"], "共存识别标记")
        for line in ("<!--congling:memory-->", "<memory_companion_context>", "<memory_diary>"):
            self.assertIn(line, markers["default"])
        self.assertIn("coexist_yield_mode", main._MEMORY_CONFIG_KEYS)
        self.assertIn("coexist_yield_markers", main._MEMORY_CONFIG_KEYS)
        self.assertEqual(main._MEMORY_CONFIG_DEFAULTS["coexist_yield_mode"], "reduce")
        self.assertIn("<memory_diary>", main._MEMORY_CONFIG_DEFAULTS["coexist_yield_markers"])

    def test_settings_group_placement_and_textarea(self):
        js = (ROOT / "views" / "memory" / "app.js").read_text(encoding="utf-8")
        self.assertTrue(js.startswith("// 记忆心 v1.9.8"))
        i_theme = js.index('id:"theme"')
        i_coexist = js.index('id:"coexist"')
        i_next = js.index('id:"fact_evolution"')
        self.assertLess(i_theme, i_coexist)
        self.assertLess(i_coexist, i_next)
        seg = js[i_coexist:i_next]
        self.assertIn('title:"心意共存"', seg)
        self.assertIn('"coexist_yield_mode","coexist_yield_markers"', seg)
        self.assertIn('["self_wake_words", "custom_keywords", "coexist_yield_markers"].includes(key)', js)
        self.assertIn('group.id === "coexist"', js)

    def test_version_198_and_changelog_notes(self):
        self.assertEqual(main._VERSION, "1.9.8")
        log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        head = log[:log.index("## v1.9.7")]
        self.assertIn("## v1.9.8", head)
        self.assertIn("心意共存", head)
        self.assertIn("兼容更新", head)
        self.assertIn("手机端删除安全加固", head)
        self.assertIn("手机端删除隔离修复", head)
        old = log[log.index("## v1.9.7"):log.index("## v1.9.6")]
        self.assertNotIn("手机端删除安全加固", old)
        self.assertNotIn("手机端删除隔离修复", old)


if __name__ == "__main__":
    unittest.main()
