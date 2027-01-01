# -*- coding: utf-8 -*-
"""1.9.7 回归：新春元素补充、主题读取缓存、主卡文案随主题切换、版本号统一。"""
import asyncio
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from tests.test_import_events import main

ROOT = Path(__file__).resolve().parents[1]


class UiThemeCacheTests(unittest.TestCase):
    def _plugin(self, hist):
        plugin = main.PrivateMemoryBridge.__new__(main.PrivateMemoryBridge)
        plugin._local_base_dir = lambda: hist
        return plugin

    def test_read_ui_theme_cache_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = os.path.join(tmp, "histories")
            os.makedirs(hist)
            plugin = self._plugin(hist)
            self.assertEqual(plugin._read_ui_theme(), "newyear")
            path = plugin._ui_theme_path()
            self.assertTrue(path)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"theme": "pink"}, f)
            os.utime(path, (1000, 1000))
            self.assertEqual(plugin._read_ui_theme(), "pink")
            # mtime 变化后必须重新读盘，不能一直返回旧缓存
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"theme": "newyear"}, f)
            os.utime(path, (2000, 2000))
            self.assertEqual(plugin._read_ui_theme(), "newyear")
            # 非法取值回落默认主题
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"theme": "rainbow"}, f)
            os.utime(path, (3000, 3000))
            self.assertEqual(plugin._read_ui_theme(), "newyear")

    def test_set_theme_invalidates_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = os.path.join(tmp, "histories")
            os.makedirs(hist)
            plugin = self._plugin(hist)
            plugin._dashboard_authenticated = lambda: True
            self.assertEqual(plugin._read_ui_theme(), "newyear")
            result = asyncio.run(plugin.api_ui_theme_set({"theme": "pink"}))
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(plugin._read_ui_theme(), "pink")
            with open(plugin._ui_theme_path(), encoding="utf-8") as f:
                self.assertEqual(json.load(f).get("theme"), "pink")

    def test_set_theme_rejects_unknown_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = os.path.join(tmp, "histories")
            os.makedirs(hist)
            plugin = self._plugin(hist)
            plugin._dashboard_authenticated = lambda: True
            result = asyncio.run(plugin.api_ui_theme_set({"theme": "rainbow"}))
            self.assertFalse(result.get("ok"))


class NewYearExtrasTests(unittest.TestCase):
    def setUp(self):
        self.memory_html = (ROOT / "views/memory/index.html").read_text(encoding="utf-8")
        self.old_html = (ROOT / "views/old_history/index.html").read_text(encoding="utf-8")
        self.app_js = (ROOT / "views/memory/app.js").read_text(encoding="utf-8")

    def test_new_year_decorations_present(self):
        for marker in ("ny-fireworks", "ny-motto", "岁岁平安", "ny-seal", "ny-frame:after"):
            self.assertIn(marker, self.memory_html, marker)

    def test_mast_copy_hooked_for_both_themes(self):
        self.assertIn('id="mastTitle"', self.memory_html)
        self.assertIn('id="mastSub"', self.memory_html)
        self.assertIn("syncMastCopy", self.app_js)
        self.assertIn("重要的事情，", self.app_js)
        self.assertIn("祝您新年快乐", self.app_js)

    def test_decorations_hidden_outside_new_year(self):
        # 默认隐藏规则覆盖篆印，粉白主题下不出现新春专属元素
        self.assertIn(".ny-mast-deco,.ny-old-decor,.ny-seal{display:none}", self.memory_html)
        self.assertIn('.ny-seal{display:none}', self.memory_html)
        self.assertIn(
            'html[data-pmb-theme="newyear"] .ny-seal{display:none}', self.memory_html
        )

    def test_old_history_has_cut_paper(self):
        self.assertIn("剪纸团花", self.old_html)
        self.assertIn("viewBox='0 0 120 120'", self.old_html)

    def test_no_english_kicker_left(self):
        self.assertEqual(self.memory_html.count("A PERSONAL KNOWLEDGE SPACE"), 0)


class VersionSyncTests(unittest.TestCase):
    def test_version_is_consistent_everywhere(self):
        main_text = (ROOT / "main.py").read_text(encoding="utf-8")
        expected = re.search(r'_VERSION = "(\d+\.\d+\.\d+)"', main_text).group(1)
        files = {
            "metadata.yaml": re.compile(r'version: "(\d+\.\d+\.\d+)"'),
            "docs/使用说明.md": re.compile(r"# 记忆心 (\d+\.\d+\.\d+) 使用说明"),
            "views/memory/index.html": re.compile(r"MEMORY HEART / (\d+\.\d+\.\d+)"),
            "views/old_history/index.html": re.compile(r"MEMORY HEART / (\d+\.\d+\.\d+)"),
        }
        for rel, pattern in files.items():
            text = (ROOT / rel).read_text(encoding="utf-8")
            found = sorted(set(pattern.findall(text)))
            self.assertEqual(found, [expected], f"{rel}: {found} != {expected}")

    def test_changelog_has_197_and_full_history(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("让陪伴，更有年味"))
        self.assertIn("## v1.9.7", text)
        for ver in ("1.6.8", "1.6.25", "1.6.26", "1.6.27", "1.9.7", "1.9.6", "1.0.0"):
            self.assertIn(f"## v{ver}", text, ver)
        self.assertIn("## v1.9.8", text)
        versions = re.findall(r"^## v(\d+\.\d+\.\d+)", text, re.M)
        self.assertEqual(len(versions), len(set(versions)), "版本条目不应重复")
        # 1.6.x 系列必须连续，v1.6.8 补入后不再有缺号
        patch = sorted(int(v.split(".")[2]) for v in versions if v.startswith("1.6."))
        self.assertEqual(patch, list(range(patch[0], patch[-1] + 1)), "1.6.x 日志存在缺号")


if __name__ == "__main__":
    unittest.main()
