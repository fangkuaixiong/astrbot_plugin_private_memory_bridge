const $ = (id) => document.getElementById(id);

// bridge 可能晚于脚本注入，动态获取并等待
function getBridge() {
  return window.AstrBotPluginView || window.AstrBotPluginPage || null;
}
async function waitBridge() {
  for (let i = 0; i < 100; i++) {
    const b = getBridge();
    if (b) return b;
    await new Promise((r) => setTimeout(r, 100));
  }
  return null;
}

let models = [];
let config = {};

function msg(el, text, ok) {
  el.textContent = text || "";
  el.className = "msg " + (ok ? "ok" : "err");
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

async function loadHistory() {
  const box = $("convList");
  box.innerHTML = "<div class='card'>加载中…</div>";
  try {
    const d = await getBridge().apiGet("history");
    if (!d || !d.ok) { msg($("histMsg"), "加载失败：" + (d && d.error || "未知"), false); return; }
    const convs = d.conversations || [];
    msg($("histMsg"), "共 " + d.total + " 个会话", true);
    if (!convs.length) { box.innerHTML = "<div class='card'>暂无历史记录（发几条消息后再刷新）</div>"; return; }
    box.innerHTML = convs.map((c, i) => `
      <div class="card">
        <div class="conv-count">${c.count} 条</div>
        <div class="conv-title">${esc(c.sender_name || c.title || "无标题对话")}</div>
        <div class="conv-id">${c.umo && c.umo.includes("FriendMessage") ? "私聊 · " : ""}${esc(c.umo || c.conversation_id)}</div>
        <button class="btn-import" data-umo="${esc(c.umo || "")}" data-cid="${esc(c.conversation_id || "")}" data-name="${esc(c.sender_name || c.title || "对话")}">导入此对话</button>
        <div class="toggle" data-i="${i}">展开查看 ▾</div>
        <div class="lines" id="lines-${i}">
          ${(c.lines || []).map((l) => `<div class="line">${esc(l)}</div>`).join("")}
        </div>
      </div>`).join("");
    box.querySelectorAll(".toggle").forEach((t) => {
      t.addEventListener("click", () => {
        const target = $("lines-" + t.dataset.i);
        target.classList.toggle("open");
        t.textContent = target.classList.contains("open") ? "收起 ▴" : "展开查看 ▾";
      });
    });
    box.querySelectorAll(".btn-import").forEach((b) => {
      b.addEventListener("click", () => doImport(b.dataset.umo, b.dataset.cid, b.dataset.name));
    });
  } catch (e) {
    msg($("histMsg"), "加载失败：" + e.message, false);
  }
}

const MODE_LABELS = {plugin: "插件本地检索", model: "模型智能检索", hybrid: "模型+插件混合", custom: "自定义关键词"};

// 推荐配置档位: 切换时填入固定值; 手动改动档位内字段自动变为自定义
const PRESETS = {
  low:    { label: "零碎记忆（零成本）· 只带零碎的近期片段", search_mode: "plugin", max_chars: 500,  max_chars_per_entry: 100, max_entries: 4,  min_keyword_len: 2, recent_skip_count: 30, local_history_enabled: true, local_history_max: 10000,  context_snapshot_enabled: false, context_snapshot_rounds: 6,  context_snapshot_chars: 800,  max_cache_chars_per_user: 20000, max_conversations: 5 },
  normal: { label: "片段回忆（零成本）· 尽量记起详细片段", search_mode: "plugin", max_chars: 1000, max_chars_per_entry: 150, max_entries: 8,  min_keyword_len: 2, recent_skip_count: 20, local_history_enabled: true, local_history_max: 50000,  context_snapshot_enabled: false, context_snapshot_rounds: 6,  context_snapshot_chars: 800,  max_cache_chars_per_user: 50000, max_conversations: 10 },
  full:   { label: "完整记忆（启用模型·消耗调用）· 尽量想起某处精确回忆", search_mode: "hybrid", max_chars: 2000, max_chars_per_entry: 300, max_entries: 16, min_keyword_len: 2, recent_skip_count: 10, local_history_enabled: true, local_history_max: 100000, context_snapshot_enabled: true,  context_snapshot_rounds: 6,  context_snapshot_chars: 800,  max_cache_chars_per_user: 100000, max_conversations: 20 },
  deep:   { label: "内心深处（启用模型·消耗调用）· 尽量想起你提过所有事情", search_mode: "hybrid", max_chars: 4000, max_chars_per_entry: 500, max_entries: 32, min_keyword_len: 2, recent_skip_count: 0,  local_history_enabled: true, local_history_max: 200000, context_snapshot_enabled: true,  context_snapshot_rounds: 20, context_snapshot_chars: 2000, max_cache_chars_per_user: 200000, max_conversations: 40 },
  custom: { label: "自定义" }
};
const PRESET_KEYS = ["search_mode","max_chars","max_chars_per_entry","max_entries","min_keyword_len","recent_skip_count","local_history_enabled","local_history_max","context_snapshot_enabled","context_snapshot_rounds","context_snapshot_chars","max_cache_chars_per_user","max_conversations"];

function highlightPreset(name) {
  document.querySelectorAll(".preset-btn").forEach((b) => {
    b.classList.toggle("on", b.dataset.preset === name);
  });
  const note = $("presetNote");
  if (note) {
    note.textContent = (name === "full" || name === "deep") ? "已启用模型关键词，会消耗模型调用" : "本地检索，零模型成本";
  }
}

async function quickSetPreset(name) {
  // 加载当前配置 -> 填入预设 -> 保存 -> 重新加载
  if (!config || !Object.keys(config).length) {
    try {
      const d = await getBridge().apiGet("config");
      if (d && d.ok) config = d.config || {};
    } catch (e) {}
  }
  const p = PRESETS[name];
  if (!p) return;
  const body = {};
  Object.keys(config).forEach((k) => { if (k !== "label") body[k] = config[k]; });
  Object.keys(p).forEach((k) => { if (k !== "label") body[k] = p[k]; });
  body.config_preset = name;
  Object.assign(config, body);
  try {
    const d = await getBridge().apiPost("config", body);
    if (d.ok) {
      highlightPreset(name);
      const note = $("presetNote");
      if (note) note.textContent = "已切换到「" + (PRESETS[name] ? PRESETS[name].label : name) + "」";
      // 同步设置页表单, 避免文件里还是旧档位数值
      if ($("confForm") && $("confForm").children.length) {
        await loadConfig();
      }
    }
  } catch (e) {}
}

function applyPreset(name) {
  const p = PRESETS[name];
  if (!p || name === "custom") return;
  const form = $("confForm");
  PRESET_KEYS.forEach((k) => {
    if (!(k in p)) return;
    const el = form.querySelector('[data-k="' + k + '"]');
    if (el) el.value = String(p[k]);
  });
}

function detectPreset() {
  const form = $("confForm");
  const cur = form.querySelector('[data-k="config_preset"]');
  if (!cur || cur.value === "custom") return;
  const p = PRESETS[cur.value];
  if (!p) return;
  let changed = false;
  PRESET_KEYS.forEach((k) => {
    if (!(k in p)) return;
    const el = form.querySelector('[data-k="' + k + '"]');
    if (el && el.value !== String(p[k])) changed = true;
  });
  if (changed) cur.value = "custom";
}

function field(label, key, type, value, opts) {
  if (type === "select") {
    const options = (opts || []).map((o) => {
      const boolLabel = (o === true || o === "true" || o === "1") ? "开" : (o === false || o === "false" || o === "0") ? "关" : "";
      const shown = (key === "config_preset" && PRESETS[o]) ? PRESETS[o].label : (key === "search_mode" && MODE_LABELS[o]) ? MODE_LABELS[o] : boolLabel || (o || "默认");
      return `<option value="${esc(o)}" ${String(o) === String(value) ? "selected" : ""}>${esc(shown)}</option>`;
    }).join("");
    return `<div class="field"><label>${label}</label><select data-k="${key}">${options}</select></div>`;
  }
  if (type === "textarea") {
    return `<div class="field"><label>${label}</label><textarea data-k="${key}">${esc(value || "")}</textarea></div>`;
  }
  return `<div class="field"><label>${label}</label><input data-k="${key}" type="${type}" value="${esc(value == null ? "" : value)}"></div>`;
}

async function loadConfig() {
  try {
    const d = await getBridge().apiGet("config");
    if (!d || !d.ok) { msg($("confMsg"), "加载失败：" + (d && d.error || "未知"), false); return; }
    config = d.config || {};
    models = d.models || [];
    const form = $("confForm");
    form.innerHTML = [
      field("推荐配置（切换自动填值）", "config_preset", "select", config.config_preset || "normal",
            ["low", "normal", "full", "deep", "custom"]),
      field("启用插件", "enabled", "select", config.enabled, [true, false]),

      field("历史检索模式", "search_mode", "select", config.search_mode,
            ["plugin", "model", "hybrid", "custom"]),
      field("关键词提取模型（留空=默认）", "keyword_model_id", "select", config.keyword_model_id,
            [""].concat(models)),
      field("模型关键词超时（秒，默认3）", "keyword_model_timeout", "number", config.keyword_model_timeout),
      field("模型关键词缓存有效期（秒，默认300）", "keyword_cache_ttl", "number", config.keyword_cache_ttl),
      field("自定义关键词（逗号/顿号/空格分隔）", "custom_keywords", "textarea", config.custom_keywords),

      field("最多导入条数（0-1000，0=不导入）", "max_entries", "number", config.max_entries),
      field("注入最大字符数", "max_chars", "number", config.max_chars),
      field("单条记忆最大字符数", "max_chars_per_entry", "number", config.max_chars_per_entry),
      field("关键词最短长度", "min_keyword_len", "number", config.min_keyword_len),
      field("当前会话跳过最近条数", "recent_skip_count", "number", config.recent_skip_count),

      field("启用本地历史库（毫秒检索）", "local_history_enabled", "select", config.local_history_enabled, [true, false]),
      field("本地历史库最大条数", "local_history_max", "number", config.local_history_max),
      field("历史缓存有效期（秒，默认120）", "local_cache_ttl", "number", config.local_cache_ttl),
      field("导入时只把 text 块当作聊天正文", "import_text_only", "select", config.import_text_only !== false, [true, false]),

      field("最多扫描会话数", "max_conversations", "number", config.max_conversations),
      field("每个 UMO 的缓存字符上限", "max_cache_chars_per_user", "number", config.max_cache_chars_per_user),

      field("上下文快照(跨重启保留)", "context_snapshot_enabled", "select", config.context_snapshot_enabled, [true, false]),
      field("快照保留轮数", "context_snapshot_rounds", "number", config.context_snapshot_rounds),
      field("快照最大字符数", "context_snapshot_chars", "number", config.context_snapshot_chars),

      field("自适应召回（默认开·零成本）", "adaptive_recall_enabled", "select", config.adaptive_recall_enabled !== false, [true, false]),
      field("近因衰减系数（默认0.02）", "near_decay_rate", "number", config.near_decay_rate),
      field("事实注入条数（1-20，默认5）", "fact_max_items", "number", config.fact_max_items),

      field("实验功能总开关（默认关闭）", "experimental_enabled", "select", config.experimental_enabled, [true, false]),
      field("实验性：相同 UMO 并发读取合并", "singleflight_enabled", "select", config.singleflight_enabled, [true, false]),
      field("Single-Flight 等待超时（秒）", "singleflight_timeout", "number", config.singleflight_timeout),
      field("Single-Flight 最大待处理 UMO 数", "singleflight_pending_max", "number", config.singleflight_pending_max),

      field("诊断日志开关（排查用，默认关）", "debug_logging", "select", config.debug_logging, [true, false]),
    ].join("");
    // 档位切换: 填入预设值; 手改档位内任一字段: 自动变自定义
    const presetSel = form.querySelector('[data-k="config_preset"]');
    if (presetSel) presetSel.addEventListener("change", () => applyPreset(presetSel.value));
    PRESET_KEYS.forEach((k) => {
      const el = form.querySelector('[data-k="' + k + '"]');
      if (el) el.addEventListener("change", detectPreset);
    });
    highlightPreset(config.config_preset || "normal");
    msg($("confMsg"), "已加载，模型 " + models.length + " 个", true);
  } catch (e) {
    msg($("confMsg"), "加载失败：" + e.message, false);
  }
}

async function doRefresh(btn, targetMsg, then) {
  btn.disabled = true;
  try {
    const d = await getBridge().apiPost("refresh", {});
    msg(targetMsg, d.ok ? d.message : "失败：" + d.error, !!d.ok);
    if (d.ok && then) await then(d);
  } catch (e) {
    msg(targetMsg, "失败：" + e.message, false);
  } finally {
    btn.disabled = false;
  }
}

async function doImport(umo, conversationId, name) {
  if (!umo || !conversationId) { msg($("histMsg"), "该会话缺少 UMO 或会话 ID，无法安全导入", false); return; }
  msg($("histMsg"), "正在导入「" + name + "」…", true);
  try {
    const d = await getBridge().apiPost("import", {mode: "conversation", umo: umo, conversation_id: conversationId});
    msg($("histMsg"), d.ok ? ("该会话新增导入 " + d.imported + " 条，纠正时间 " + (d.repaired || 0) + " 条，跳过空文本 " + (d.skipped_empty || 0) + " 条、重复 " + (d.skipped_duplicate || 0) + " 条，时间未知 " + (d.unmatched_time || 0) + " 条") : ("导入失败：" + d.error), !!d.ok);
  } catch (e) {
    msg($("histMsg"), "导入失败：" + e.message, false);
  }
}

async function doImportAll() {
  msg($("histMsg"), "正在导入全部私聊历史，可能需要几十秒…", true);
  try {
    const d = await getBridge().apiPost("import", {mode: "all"});
    msg($("histMsg"), d.ok ? ("已导入 " + d.imported + " 条（" + d.users + " 个用户，" + d.conversations + " 个会话）；纠正时间 " + (d.repaired || 0) + " 条，跳过空文本 " + (d.skipped_empty || 0) + " 条、重复 " + (d.skipped_duplicate || 0) + " 条，时间未知 " + (d.unmatched_time || 0) + " 条") : ("导入失败：" + d.error), !!d.ok);
  } catch (e) {
    msg($("histMsg"), "导入失败：" + e.message, false);
  }
}

function askClearConfirm() {
  return new Promise((resolve) => {
    const mask = $("confirmModal");
    if (!mask) { resolve(false); return; }
    const ok = $("confirmDelete");
    const cancel = $("confirmCancel");
    const close = (val) => {
      mask.classList.remove("open");
      ok.removeEventListener("click", onOk);
      cancel.removeEventListener("click", onCancel);
      mask.removeEventListener("click", onMask);
      document.removeEventListener("keydown", onKey);
      resolve(val);
    };
    const onOk = () => close(true);
    const onCancel = () => close(false);
    const onMask = (e) => { if (e.target === mask) close(false); };
    const onKey = (e) => { if (e.key === "Escape") close(false); };
    ok.addEventListener("click", onOk);
    cancel.addEventListener("click", onCancel);
    mask.addEventListener("click", onMask);
    document.addEventListener("keydown", onKey);
    mask.classList.add("open");
    ok.focus();
  });
}

async function doClearHistory(btn, targetMsg) {
  const confirmed = await askClearConfirm();
  if (!confirmed) {
    msg(targetMsg, "已取消，插件聊天记录没有改动。", true);
    return;
  }
  btn.disabled = true;
  msg(targetMsg, "正在清空插件聊天记录…", true);
  try {
    const d = await getBridge().apiPost("clear", {});
    if (d && d.ok) {
      msg(targetMsg, d.message || ("已清空 " + (d.cleared || 0) + " 条插件聊天记录（未改动 AstrBot 会话数据）"), true);
      if (targetMsg === $("histMsg")) {
        await loadHistory();
      }
    } else {
      msg(targetMsg, "清空失败：" + ((d && d.error) || "未知"), false);
    }
  } catch (e) {
    msg(targetMsg, "清空失败：" + e.message, false);
  } finally {
    btn.disabled = false;
  }
}

async function saveConfig() {
  detectPreset(); // 保存前再判一次: 手改过档位内数值就自动变自定义
  const body = {};
  $("confForm").querySelectorAll("[data-k]").forEach((el) => {
    let v = el.value;
    if (["max_entries", "max_conversations", "max_chars", "min_keyword_len",
         "singleflight_timeout", "singleflight_pending_max", "max_cache_chars_per_user",
         "recent_skip_count", "local_history_max", "context_snapshot_rounds", "context_snapshot_chars", "max_chars_per_entry"].includes(el.dataset.k)) {
      v = Number(v);
    }
    if (["local_history_enabled", "debug_logging", "enabled", "experimental_enabled", "singleflight_enabled", "adaptive_recall_enabled", "context_snapshot_enabled", "import_text_only"].includes(el.dataset.k)) {
      v = v === "true" || v === "1";
    }
    body[el.dataset.k] = v;
  });
  try {
    const d = await getBridge().apiPost("config", body);
    msg($("confMsg"), d.ok ? "已保存" : "失败：" + d.error, !!d.ok);
  } catch (e) {
    msg($("confMsg"), "失败：" + e.message, false);
  }
}

function bind() {
  document.querySelectorAll(".tab").forEach((t) => {
    t.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((x) => x.classList.remove("on"));
      document.querySelectorAll(".panel").forEach((x) => x.classList.remove("on"));
      t.classList.add("on");
      $(t.dataset.p).classList.add("on");
    });
  });
  document.querySelectorAll(".preset-btn").forEach((b) => {
    b.addEventListener("click", () => quickSetPreset(b.dataset.preset));
  });
  $("btnRefresh").addEventListener("click", (e) =>
    doRefresh(e.target, $("histMsg"), loadHistory));
  $("btnReloadHist").addEventListener("click", loadHistory);
  $("btnImportAll").addEventListener("click", doImportAll);
  $("btnRefresh2").addEventListener("click", (e) =>
    doRefresh(e.target, $("confMsg"), () => loadConfig()));
  $("btnSave").addEventListener("click", saveConfig);
  const clearBtn = $("btnClearHist");
  if (clearBtn) clearBtn.addEventListener("click", (e) => doClearHistory(e.target, $("histMsg")));
  const clearBtn2 = $("btnClearHist2");
  if (clearBtn2) clearBtn2.addEventListener("click", (e) => doClearHistory(e.target, $("clearMsg")));
}

(async function init() {
  const bridge = await waitBridge();
  if (!bridge) {
    msg($("histMsg"), "页面组件未就绪，请刷新页面重试", false);
    msg($("confMsg"), "页面组件未就绪，请刷新页面重试", false);
    return;
  }
  try { await bridge.ready(); } catch (e) {}
  bind();
  await Promise.all([loadHistory(), loadConfig()]);
})();
