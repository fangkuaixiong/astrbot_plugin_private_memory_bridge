# -*- coding: utf-8 -*-
"""v1.6.14 WebUI 星图与设置工作台静态回归检查。"""
from html.parser import HTMLParser
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent

class Doc(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.tags = []
    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])

def check(name, cond):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")
    return bool(cond)

fails = 0
memory_html = (ROOT / "views/memory/index.html").read_text(encoding="utf-8")
memory_js = (ROOT / "views/memory/app.js").read_text(encoding="utf-8")
archive_html = (ROOT / "views/old_history/index.html").read_text(encoding="utf-8")
archive_js = (ROOT / "views/old_history/app.js").read_text(encoding="utf-8")

mem_doc = Doc(); mem_doc.feed(memory_html)
arc_doc = Doc(); arc_doc.feed(archive_html)
mem_ids = set(mem_doc.ids); arc_ids = set(arc_doc.ids)
fails += not check("记忆中心 HTML 可解析且 ID 无重复", len(mem_doc.ids) == len(mem_ids))
fails += not check("记忆中心六个页面容器完整", all(f"page-{x}" in mem_ids for x in ("overview", "topics", "search", "graph", "history", "settings")))
fails += not check("记忆中心 JS 静态 DOM 依赖完整", set(re.findall(r'\$\([\"\']([^\"\']+)[\"\']\)', memory_js)) - {"workspaceOwner", "graphOpenTopic", "graphOpenDaySearch", "vhDetail", "vhShowChanges", "vhCopy", "vhRestore"} <= mem_ids)
fails += not check("关系图使用独立 Canvas 星图，不再是固定 SVG 环形图", "id=\"graphCanvas\"" in memory_html and "id=\"graphSvg\"" not in memory_html and "function drawGalaxy()" in memory_js)
fails += not check("星图保留搜索、缩放、旋转、连线和重置交互", all(x in memory_html and x in memory_js for x in ("graphSearch", "graphZoomIn", "graphZoomOut", "graphToggleEdges", "graphReset")) and "pointerdown" in memory_js and "wheel" in memory_js)
fails += not check("星图包含主题簇星云、星体标签和触屏双指缩放", "clusterGroups" in memory_js and "labelAllowed" in memory_js and "g.pinch" in memory_js and "g.pointers.size >= 2" in memory_js)
fails += not check("真实关系边来自 memory_graph，不生成虚构关系", "apiPost(\"memory_graph\"" in memory_js and "graphData.edges" in memory_js and "no decorative line is presented as a fact" in memory_js)
fails += not check("星图设计参考有明确署名且代码为独立实现", "Yuuyuko-uu/dsh-xingxi" in (ROOT / "README.md").read_text(encoding="utf-8") and "独立实现" in (ROOT / "README.md").read_text(encoding="utf-8"))
fails += not check("关系图与版本详情的动态节点由 JS 创建", all(x in memory_js for x in ("graphOpenTopic", "vhDetail", "vhShowChanges", "vhCopy", "vhRestore")))
fails += not check("桌面端采用水平主导航而非旧侧栏", "grid-template-columns:232px" not in memory_html and "class=\"nav-list\"" in memory_html)
fails += not check("移动端存在底部六项导航适配", "grid-template-columns:repeat(6,minmax(0,1fr))" in memory_html)
fails += not check("设置页采用全宽配置门户而非错误双列容器", "settings-category-grid" in memory_html and "settings-workspace" in memory_html and "class=\"settings-index\"" not in memory_html)
fails += not check("设置分类卡片由 JS 完整渲染且可进入独立详情页", "data-setting-cat" in memory_js and "设置工作台" in memory_html and "settingsDetail" in memory_html)
fails += not check("设置页桌面三列、移动双列/窄屏单列响应式布局", "grid-template-columns:repeat(3,minmax(0,1fr))" in memory_html and "grid-template-columns:repeat(2,minmax(0,1fr))" in memory_html and "max-width:380px" in memory_html and "grid-template-columns:1fr" in memory_html)
fails += not check("旧版记忆中心侧栏骨架已移除", 'class="side"' not in memory_html and 'class="tabs"' not in memory_html)

archive_required = {"hist", "conf", "wake", "convList", "histMsg", "btnImportAll", "btnClearHist", "confForm", "btnSave", "wakeStatus", "btnWakeNow", "confirmModal", "confirmDelete", "confirmCancel"}
fails += not check("对话档案室所有既有功能锚点完整", archive_required <= arc_ids)
fails += not check("对话档案室清理二次确认语义保留", "是否删除插件自带的聊天记录？" in archive_html and ">确定删除<" in archive_html)
fails += not check("对话档案室 JS 所需控件均存在", set(re.findall(r'\$\([\"\']([^\"\']+)[\"\']\)', archive_js)) <= arc_ids)
fails += not check("两页都保留 AstrBot 页面桥接脚本", "AstrBotPluginView" in memory_js and "AstrBotPluginView" in archive_js)
fails += not check("星图包含日星（原始聊天按天聚合）与来源连线", "graphDayCount" in memory_html and 'kind === "day"' in memory_js and "source_day" in (ROOT / "memory" / "manager.py").read_text(encoding="utf-8"))
fails += not check("日星按月份着色并沿外圈时间环排布", "GALAXY_MONTH_COLORS" in memory_js and "isDay: true" in memory_js)
fails += not check("日星详情可跳转探索按日期搜索", "renderDayStarDetail" in memory_js and "graphOpenDaySearch" in memory_js)

print(f"SUMMARY fails={fails}")
sys.exit(1 if fails else 0)
