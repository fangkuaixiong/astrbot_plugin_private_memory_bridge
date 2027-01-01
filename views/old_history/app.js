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
const WAKE_MODE_LABELS = {plugin: "插件定时唤醒", model: "模型自己定", both: "两者结合"};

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

function field(label, key, type, value, opts, hint) {
  if (type === "select") {
    const options = (opts || []).map((o) => {
      const boolLabel = (o === true || o === "true" || o === "1") ? "开" : (o === false || o === "false" || o === "0") ? "关" : "";
      const shown = (key === "config_preset" && PRESETS[o]) ? PRESETS[o].label : (key === "search_mode" && MODE_LABELS[o]) ? MODE_LABELS[o] : (key === "self_wake_mode" && WAKE_MODE_LABELS[o]) ? WAKE_MODE_LABELS[o] : boolLabel || (o || "默认");
      return `<option value="${esc(o)}" ${String(o) === String(value) ? "selected" : ""}>${esc(shown)}</option>`;
    }).join("");
    return `<div class="field"><label>${label}</label><select data-k="${key}">${options}</select></div>`;
  }
  if (type === "textarea") {
    return `<div class="field"><label>${label}</label><textarea data-k="${key}">${esc(value || "")}</textarea></div>`;
  }
  if (type === "switch") {
    const checked = value === true || value === 1 || value === "1" || value === "true";
    return `<div class="field switch-field"><label for="switch-${key}">${label}</label>` +
      `<label class="switch-control" aria-label="${label}"><input id="switch-${key}" data-k="${key}" type="checkbox" ${checked ? "checked" : ""}>` +
      `<span class="switch-slider" aria-hidden="true"></span><span class="switch-state">${checked ? "开" : "关"}</span></label>` +
      `<div class="field-hint">${esc(hint || (key === "self_wake_tools_enabled" ? "开启后允许唤醒 Agent 调用记忆心自身工具；不会开放其他插件工具。" : "唤醒设置开关。"))}</div></div>`;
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

      field("自我唤醒（总开关）", "self_wake_enabled", "select", config.self_wake_enabled, [true, false]),
      field("自我唤醒方式", "self_wake_mode", "select", config.self_wake_mode,
            ["plugin", "model", "both"]),
      field("自定义唤醒间隔（分钟）", "self_wake_interval_min", "number", config.self_wake_interval_min),
      field("沉默多久才允许唤醒（分钟）", "self_wake_idle_min", "number", config.self_wake_idle_min),
      field("唤醒时强制发送消息（默认关）", "self_wake_force_send", "switch", config.self_wake_force_send === true, null, "关闭：由模型自主决定是否给你发消息；开启：只要唤醒条件满足，就必须给目标用户发送一条消息。模型负责生成内容；模型无有效输出时会使用唤醒词或简短兜底消息。手动立即唤醒始终强制发送。"),
      field("自定义唤醒词（逗号/换行分隔）", "self_wake_words", "textarea", config.self_wake_words),
      field("自我唤醒时允许使用记忆心工具（默认开）", "self_wake_tools_enabled", "switch", config.self_wake_tools_enabled !== false),
      field("自我唤醒用模型（留空=当前会话）", "self_wake_model_id", "text", config.self_wake_model_id),
      field("唯一唤醒目标（UMO 或 QQ 号，必填）", "self_wake_umo", "text", config.self_wake_umo, null, "完整 UMO（如 1:FriendMessage:1564303207）或纯 QQ 号（如 1564303207）都可以；填 QQ 号时只从已有私聊记录/最近事件解析，不会落到群聊。"),
      field("免打扰时段（如 23:00-08:00）", "self_wake_quiet_hours", "text", config.self_wake_quiet_hours),
      field("唤醒消息最大字符数", "self_wake_max_chars", "number", config.self_wake_max_chars),
      field("唤醒模型超时（秒）", "self_wake_timeout", "number", config.self_wake_timeout),
      field("详细唤醒（带上最近记忆）", "self_wake_detail", "select", config.self_wake_detail, [true, false]),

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
    ["self_wake_tools_enabled", "self_wake_force_send"].forEach((key) => {
      const sw = form.querySelector('[data-k="' + key + '"]');
      if (sw) sw.addEventListener("change", () => {
        const state = sw.parentElement.querySelector(".switch-state");
        if (state) state.textContent = sw.checked ? "开" : "关";
      });
    });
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
    let v = el.type === "checkbox" ? el.checked : el.value;
    if (["max_entries", "max_conversations", "max_chars", "min_keyword_len",
         "singleflight_timeout", "singleflight_pending_max", "max_cache_chars_per_user",
         "recent_skip_count", "local_history_max", "context_snapshot_rounds", "context_snapshot_chars", "max_chars_per_entry",
         "self_wake_interval_min", "self_wake_idle_min", "self_wake_max_chars", "self_wake_timeout"].includes(el.dataset.k)) {
      v = Number(v);
    }
    if (["local_history_enabled", "debug_logging", "enabled", "experimental_enabled", "singleflight_enabled", "adaptive_recall_enabled", "context_snapshot_enabled", "import_text_only", "self_wake_enabled", "self_wake_detail", "self_wake_tools_enabled", "self_wake_force_send"].includes(el.dataset.k)) {
      v = el.type === "checkbox" ? el.checked : (v === true || v === "true" || v === "1");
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

function fmtTime(ts) {
  if (!ts) return "从未";
  try { return new Date(ts * 1000).toLocaleString("zh-CN", {hour12: false}); }
  catch (e) { return String(ts); }
}
function fmtDur(sec) {
  sec = Math.max(0, Math.floor(Number(sec) || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
  return (h ? h + " 小时 " : "") + m + " 分钟";
}

async function loadWakeStatus() {
  try {
    const d = await getBridge().apiGet("wake_status");
    if (!d || !d.ok) {
      $("wakeStatus").innerHTML = "<div class='card'>状态读取失败：" + esc((d && d.error) || "未知") + "</div>";
      return;
    }
    const c = d.config || {};
    const rows = [
      ["状态", d.enabled ? "已开启" : "已关闭"],
      ["唤醒方式", (WAKE_MODE_LABELS[c.self_wake_mode] || c.self_wake_mode || "-")],
      ["自定义间隔", (c.self_wake_interval_min ?? 60) + " 分钟"],
      ["模型建议间隔", (d.history && d.history.length && d.history[d.history.length - 1].planned_minutes)
        ? d.history[d.history.length - 1].planned_minutes + " 分钟（上次模型决定）" : "暂无"],
      ["沉默门槛", (c.self_wake_idle_min ?? 20) + " 分钟"],
      ["发送策略", c.self_wake_force_send ? "强制发送（唤醒条件满足后必须发送）" : "模型自主决定是否发送"],
      ["免打扰", c.self_wake_quiet_hours || "不限", d.quiet_hours_now ? "现在处于免打扰，剩 " + fmtDur(d.quiet_left_seconds) : ""],
      ["详细唤醒", c.self_wake_detail ? "开（带最近记忆）" : "关"],
      ["记忆心工具权限", c.self_wake_tools_enabled !== false ? (d.tool_agent_ready ? "已开启（工具上下文就绪）" : "已开启（等待目标私聊消息建立上下文）") : "已关闭"],
      ["循环任务", d.task_alive ? "运行中" : "未运行"],
      ["目标私聊", d.target_umo || "未确定"],
      ["唤醒词", (d.wake_words || []).length ? (d.wake_words.length + " 条，下一词序 #" + (d.word_index || 0)) : "留空＝使用默认唤醒提示"],
      ["默认唤醒提示", d.default_wake_notice ? "已启用（不填自定义唤醒词时生效）" : "未启用（已填自定义唤醒词）"],
      ["上次唤醒", fmtTime(d.last_wake_ts)],
      ["下次唤醒", d.next_wake_ts ? fmtTime(d.next_wake_ts) + "（约 " + fmtDur(d.next_in_seconds) + " 后）" : "待定"],
      ["用户最后发言", fmtTime(d.last_user_ts)],
      ["沉默还剩", d.last_user_ts ? fmtDur(d.idle_left_seconds) : "-"],
    ];
    let html = "<div class='card'><div class='conv-title'>自我唤醒 · 详细状态</div>"
      + rows.map((r) => "<div class='line'><b>" + esc(r[0]) + "：</b>" + esc(r[1]) + (r[2] ? " <span style='opacity:.6'>· " + esc(r[2]) + "</span>" : "") + "</div>").join("")
      + "</div>";
    const hist = (d.history || []).slice().reverse();
    html += "<div class='card'><div class='conv-title'>最近唤醒记录（" + hist.length + "）</div>";
    if (!hist.length) html += "<div class='line'>暂无记录</div>";
    else html += hist.map((h) => "<div class='line'>" + esc(fmtTime(h.ts)) + " · "
      + (h.ok ? "已发送" : "跳过") + " · " + esc(h.mode || "") + " · "
      + esc(h.text || h.error || "") + (h.planned_minutes ? " · 下次 " + esc(h.planned_minutes) + " 分钟" : "") + "</div>").join("");
    html += "</div>";
    $("wakeStatus").innerHTML = html;
  } catch (e) {
    $("wakeStatus").innerHTML = "<div class='card'>状态读取失败：" + esc(e.message) + "</div>";
  }
}

async function doWakeNow(btn) {
  btn.disabled = true;
  try {
    const d = await getBridge().apiPost("wake_now", {});
    msg($("wakeMsg"), d.ok ? ("已向模型发送立即唤醒提示，等待模型回应…") : ("未执行：" + (d.skipped || d.error || "未知")), !!d.ok);
    await loadWakeStatus();
  } catch (e) {
    msg($("wakeMsg"), "唤醒失败：" + e.message, false);
  } finally {
    btn.disabled = false;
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
  $("btnWakeNow").addEventListener("click", (e) => doWakeNow(e.target));
  $("btnWakeRefresh").addEventListener("click", loadWakeStatus);
  const clearBtn = $("btnClearHist");
  if (clearBtn) clearBtn.addEventListener("click", (e) => doClearHistory(e.target, $("histMsg")));
  const clearBtn2 = $("btnClearHist2");
  if (clearBtn2) clearBtn2.addEventListener("click", (e) => doClearHistory(e.target, $("clearMsg")));
}


async function loadUiThemeFromServer(bridge) {
  try {
    const d = await bridge.apiGet("ui_theme");
    if (!d || !d.ok) return;
    const theme = d.theme === "pink" ? "pink" : "newyear";
    document.documentElement.setAttribute("data-pmb-theme", theme);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", theme === "pink" ? "#fff6fb" : "#8e0d1b");
    try { localStorage.setItem("pmb_ui_theme", theme); } catch (e) {}
  } catch (e) {}
}

(async function init() {
  const bridge = await waitBridge();
  if (!bridge) {
    msg($("histMsg"), "页面组件未就绪，请刷新页面重试", false);
    msg($("confMsg"), "页面组件未就绪，请刷新页面重试", false);
    return;
  }
  try { await bridge.ready(); } catch (e) {}
  await loadUiThemeFromServer(bridge);
  bind();
  await Promise.all([loadHistory(), loadConfig(), loadWakeStatus()]);
})();
