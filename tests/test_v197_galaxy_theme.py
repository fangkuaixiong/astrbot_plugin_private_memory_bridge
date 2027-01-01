"""v1.9.7：记忆星图（关联图谱）配色跟随主题切换。

1.9.6 把星图颜色写死成新春朱霞红，切回粉白主题时星图仍是深酒红夜空。
本次改造把颜色抽成 GALAXY_THEMES 两套调色板，并在切换主题时重建星图。
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_JS = (ROOT / "views" / "memory" / "app.js").read_text(encoding="utf-8")


class GalaxyThemeTests(unittest.TestCase):
    def test_theme_palettes_exist(self):
        self.assertIn("const GALAXY_THEMES = {", APP_JS)
        self.assertIn("function galaxySpec(", APP_JS)
        for key in ("newyear:", "pink:"):
            spec_start = APP_JS.index("const GALAXY_THEMES = {")
            self.assertIn(key, APP_JS[spec_start:spec_start + 4000])
        for field in ("gem", "month", "monthFallback", "core", "dust", "bg", "band", "clouds", "halo", "dayEdge"):
            self.assertGreaterEqual(APP_JS[:APP_JS.index("function galaxySpec(")].count(field + ":"), 2, field)

    def test_galaxy_spec_reads_data_theme(self):
        body = APP_JS[APP_JS.index("function galaxySpec("):]
        body = body[:body.index("\n}\n")]
        self.assertIn('getAttribute("data-pmb-theme")', body)
        self.assertIn("GALAXY_THEMES[", body)

    def test_newyear_colors_only_inside_palette(self):
        # 新春朱霞红只允许出现在调色板里，绘制代码不得再写死
        for literal in ("#3a0b14", "#26070e", "#170409", "#0c0205", "#ffd9a0", "#ffe8bf"):
            self.assertEqual(APP_JS.count(literal), 1, literal)

    def test_draw_uses_spec(self):
        body = APP_JS[APP_JS.index("function drawGalaxy("):]
        body = body[:body.index("\nfunction ")]
        self.assertIn("const spec = galaxySpec();", body)
        for legacy in ("createRadialGradient", ):
            self.assertIn(legacy, body)
        # 背景 / 银河带 / 星云 / 核心光晕 / 日星来源线 都改成取 spec
        self.assertIn("spec.bg[0]", body)
        self.assertIn("spec.band[0]", body)
        self.assertIn("spec.clouds", body)
        self.assertIn("spec.halo[0]", body)
        self.assertIn("spec.dayEdge", body)
        self.assertNotIn('"rgba(255, 206, 128, .8)"', body)

    def test_dust_particles_follow_theme(self):
        self.assertIn("colorIndex: i % 4", APP_JS)
        self.assertIn("c.fillStyle = spec.dust[p.colorIndex % spec.dust.length];", APP_JS)
        self.assertNotIn('color: ["#ffd9a0"', APP_JS)

    def test_theme_switch_rebuilds_galaxy(self):
        self.assertIn("function refreshGalaxyTheme()", APP_JS)
        apply_body = APP_JS[APP_JS.index("function applyUiTheme("):]
        apply_body = apply_body[:apply_body.index("\nfunction ")]
        self.assertIn("refreshGalaxyTheme();", apply_body)
        refresh_body = APP_JS[APP_JS.index("function refreshGalaxyTheme()"):]
        refresh_body = refresh_body[:refresh_body.index("\nfunction ")]
        self.assertIn("renderGraph();", refresh_body)
        self.assertIn("galaxyState = null;", refresh_body)
        # 关系图页面不活跃时只停掉动画，避免空转
        self.assertIn('classList.contains("on")', refresh_body)

    def test_pink_palette_matches_baseline(self):
        # 粉白主题恢复 1.9.5 深空蓝紫底
        self.assertIn("#101b34", APP_JS)
        self.assertIn("#03050c", APP_JS)
        self.assertIn("rgba(138, 180, 255, .8)", APP_JS)


if __name__ == "__main__":
    unittest.main()
