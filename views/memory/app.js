// 记忆心 v1.6.4 · 记忆中心前端（使用 AstrBot 插件视图 bridge）
const $ = (id) => document.getElementById(id);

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

let bridge = null;
let curOwner = "";
let owners = [];
let curPage = "overview";
let topicStatus = "all";
let topicQ = "";
let settingsCache = {};
let settingsSchema = {};
let settingsCategory = "";

let graphData = { nodes: [], edges: [] };
let selNodeId = null;
let modalTopic = null;
let modalMode = "view";

const SOURCE_LABEL = { explicit: "主人明确表达", observed: "多次聊天观察到", inferred: "模型推断（待确认）" };
const STATUS_LABEL = { active: "生效中", archived: "已归档", deleted: "已删除" };
const CHANGED_BY_LABEL = { extractor: "后台整理", user: "手动编辑", model: "模型整理", model_tool: "模型工具", plugin: "插件" };

const SETTINGS_GROUPS = [
  { id:"general", title:"基础设置", desc:"插件总开关与推荐配置档位。", icon:"settings", keys:["config_preset","enabled"] },
  { id:"self_wake", title:"自我唤醒", desc:"主动联系目标、唤醒方式、免打扰时段与模型权限。", icon:"message-circle-heart", keys:["self_wake_enabled","self_wake_mode","self_wake_interval_min","self_wake_idle_min","self_wake_force_send","self_wake_words","self_wake_tools_enabled","self_wake_model_id","self_wake_umo","self_wake_quiet_hours","self_wake_max_chars","self_wake_timeout","self_wake_detail"] },
  { id:"history", title:"历史检索", desc:"历史搜索策略、关键词、召回数量和注入预算。", icon:"search", keys:["search_mode","keyword_model_id","keyword_model_timeout","keyword_cache_ttl","custom_keywords","max_entries","max_chars","max_chars_per_entry","min_keyword_len","recent_skip_count"] },
  { id:"storage", title:"数据管理", desc:"本地聊天数据库、历史导入、缓存与保留上限。", icon:"database", keys:["local_history_enabled","local_history_max","local_cache_ttl","import_text_only","max_conversations","max_cache_chars_per_user"] },
  { id:"context", title:"上下文管理", desc:"跨重启上下文快照、自适应召回与事实记忆注入。", icon:"layers", keys:["context_snapshot_enabled","context_snapshot_rounds","context_snapshot_chars","adaptive_recall_enabled","near_decay_rate","fact_max_items"] },
  { id:"memory", title:"长期记忆", desc:"候选采集、模型读写权限以及冲突处理方式。", icon:"brain", keys:["memory_center_enabled","memory_extract_enabled","memory_organize_enabled","memory_conflict_mode","memory_tools_read_enabled","memory_tools_write_enabled","memory_tool_delete_enabled"] },
  { id:"organize", title:"自动整理", desc:"后台批量整理、候选队列上限与整理模型。", icon:"sparkles", keys:["memory_organize_batch","memory_organize_min_candidates","memory_organize_interval_min","memory_candidates_max","memory_model_id","memory_model_timeout"] },
  { id:"injection", title:"记忆注入", desc:"控制每轮召回多少条主题记忆，以及注入长度与相关度。", icon:"book-open", keys:["memory_inject_enabled","memory_inject_top_k","memory_inject_max_chars","memory_min_score"] },
  { id:"experimental", title:"实验功能与诊断", desc:"实验功能默认关闭；开启总开关后才能使用 Single-Flight。", icon:"flask-conical", keys:["experimental_enabled","singleflight_enabled","singleflight_timeout","singleflight_pending_max","debug_logging"] },
];

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}
function setMsg(el, text, ok) {
  if (!el) return;
  el.textContent = text || "";
  el.className = "msg " + (ok ? "ok" : "err");
}
function fmtTime(ts) {
  if (!ts) return "—";
  const d = new Date(Number(ts) * 1000);
  if (isNaN(d.getTime())) return "—";
  const p = (n) => String(n).padStart(2, "0");
  return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " + p(d.getHours()) + ":" + p(d.getMinutes());
}
function pct(v) { return Math.round(Math.max(0, Math.min(1, Number(v) || 0)) * 100); }
function shortOwner(o) {
  const s = String(o || "");
  const parts = s.split(":");
  return parts[parts.length - 1] || s;
}
function bytes(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
  return (n / 1048576).toFixed(2) + " MB";
}
async function apiGet(path) {
  if (!bridge) return { ok: false, error: "页面桥接尚未就绪" };
  try { return await bridge.apiGet(path); } catch (e) { return { ok: false, error: e.message || String(e) }; }
}
async function apiPost(path, body) {
  if (!bridge) return { ok: false, error: "页面桥接尚未就绪" };
  try { return await bridge.apiPost(path, body || {}); } catch (e) { return { ok: false, error: e.message || String(e) }; }
}

// ---------------- 初始化与导航 ----------------
async function init() {
  bridge = await waitBridge();
  if (!bridge) { setMsg($("globalMsg"), "无法连接插件页面桥接，请从 AstrBot WebUI 插件页进入。", false); return; }
  bindEvents();
  await loadOwners();
  await reloadPage();
}

function bindEvents() {
  $("navTabs").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => switchPage(b.dataset.p)));
  $("ownerSel").addEventListener("change", async () => { curOwner = $("ownerSel").value; await reloadPage(); });
  $("btnReload").addEventListener("click", async () => { await loadOwners(); await reloadPage(); });
  $("btnOrganize").addEventListener("click", doOrganizeNow);
  $("btnExport").addEventListener("click", doExport);
  document.querySelectorAll("#page-topics .pill").forEach((b) => b.addEventListener("click", () => {
    topicStatus = b.dataset.status;
    document.querySelectorAll("#page-topics .pill").forEach((x) => x.classList.toggle("on", x === b));
    loadTopics();
  }));
  let qTimer = null;
  $("topicQ").addEventListener("input", () => { clearTimeout(qTimer); qTimer = setTimeout(() => { topicQ = $("topicQ").value.trim(); loadTopics(); }, 220); });
  const lm = $("linkManageMemories");
  if (lm) lm.addEventListener("click", () => switchPage("topics"));
  document.querySelectorAll("[data-sq]").forEach((b) => b.addEventListener("click", () => { $("searchQ").value = b.dataset.sq; doSearch(); }));
  $("btnNewTopic").addEventListener("click", () => openTopicModal(null));
  $("btnSearch").addEventListener("click", doSearch);
  $("searchQ").addEventListener("keydown", (e) => { if (e.key === "Enter") doSearch(); });
  $("btnSaveSettings").addEventListener("click", saveSettings);
  $("btnSettingsBack").addEventListener("click", () => renderSettingsHome());
  $("btnBackfill").addEventListener("click", doBackfillCandidates);
  // 主题弹窗
  $("tmCancel").addEventListener("click", closeTopicModal);
  $("tmSave").addEventListener("click", saveTopicModal);
  $("tmBtnReorg").addEventListener("click", reorganizeModal);
  $("tmBtnArchive").addEventListener("click", () => modalAction("archive"));
  $("tmBtnRestore").addEventListener("click", () => modalAction(modalTopic && modalTopic.status === "deleted" ? "undelete" : "restore"));
  $("tmBtnDelete").addEventListener("click", () => modalAction("delete"));
  $("tmImp").addEventListener("input", () => { $("tmImpVal").textContent = Number($("tmImp").value).toFixed(2); });
  $("tmConf").addEventListener("input", () => { $("tmConfVal").textContent = $("tmConf").value + "%"; });
  $("topicModal").addEventListener("click", (e) => { if (e.target === $("topicModal")) closeTopicModal(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("topicModal").classList.contains("open")) closeTopicModal(); });
}

function reviewBadge(status, ageDays) {
  const map = { fresh: "近期更新", aging: "较久未核对", review_due: "建议复核", unknown: "时间未知" };
  if (!status) return "";
  const cls = status === "review_due" ? "archived" : status === "aging" ? "" : "";
  const days = ageDays == null ? "" : "（" + ageDays + " 天）";
  return `<span class="badge ${cls}" title="超过 90 天提示关注，超过 180 天建议复核；不会仅凭时间自动过期">${esc(map[status] || status)}${esc(days)}</span>`;
}

async function loadOwners() {
  setMsg($("globalMsg"), "加载用户列表…", true);
  const d = await apiGet("memory_owners");
  const sel = $("ownerSel");
  if (!d || !d.ok) {
    sel.innerHTML = "<option value=''>（加载失败）</option>";
    setMsg($("globalMsg"), "加载用户列表失败：" + ((d && d.error) || "未知错误"), false);
    return;
  }
  owners = d.owners || [];
  const orphan = d.unmatched_history || [];
  if (!owners.length) {
    sel.innerHTML = "<option value=''>（暂无可识别的记忆用户）</option>";
    const rawCount = orphan.reduce((n, x) => n + Number(x.messages || 0), 0);
    setMsg($("globalMsg"), orphan.length
      ? `发现 ${orphan.length} 个无法匹配用户身份的历史数据库，共 ${rawCount} 条原始聊天。数据库只保存了文件哈希，无法反向还原 UMO；请检查自我唤醒目标或重新导入历史。`
      : "还没有可用的用户记忆库：先和角色私聊几句，或在「私聊历史」页导入历史。", false);
    curOwner = "";
    return;
  }
  let saved = "";
  try { saved = localStorage.getItem("pmb_mem_owner") || ""; } catch (e) {}
  if (!curOwner || !owners.some((o) => o.owner === curOwner)) {
    curOwner = (saved && owners.some((o) => o.owner === saved)) ? saved : owners[0].owner;
  }
  sel.innerHTML = owners.map((o) => {
    const label = (o.label ? o.label + " · " : "") + shortOwner(o.owner) + (o.topics ? "（" + o.topics + " 主题）" : "");
    return `<option value="${esc(o.owner)}" ${o.owner === curOwner ? "selected" : ""}>${esc(label)}</option>`;
  }).join("");
  try { localStorage.setItem("pmb_mem_owner", curOwner); } catch (e) {}
  if (orphan.length) {
    const rawCount = orphan.reduce((n, x) => n + Number(x.messages || 0), 0);
    setMsg($("globalMsg"), `另发现 ${orphan.length} 个未匹配的原始历史库（${rawCount} 条聊天）；请核对当前用户标识。`, false);
  } else {
    setMsg($("globalMsg"), "", true);
  }
}

function switchPage(p) {
  curPage = p;
  document.querySelectorAll("#navTabs button").forEach((b) => b.classList.toggle("on", b.dataset.p === p));
  document.querySelectorAll(".page").forEach((s) => s.classList.toggle("on", s.id === "page-" + p));
  reloadPage();
}
async function reloadPage() {
  if (!curOwner) return;
  if (curPage === "overview") return loadOverview();
  if (curPage === "topics") return loadTopics();
  if (curPage === "graph") return loadGraph();
  if (curPage === "history") return loadHistory();
  if (curPage === "settings") return loadSettings();
}

// ---------------- 总览 ----------------
async function loadOverview() {
  const d = await apiPost("memory_overview", { owner: curOwner });
  if (!d || !d.ok) { setMsg($("globalMsg"), "加载总览失败：" + ((d && d.error) || "未知错误"), false); return; }
  const c = d.counts || {};
  const cand = d.candidates || {};
  const h = d.health || {};
  const stats = [
    { num: c.active || 0, lbl: "生效中的主题记忆", cls: "c-green", sub: "归档 " + (c.archived || 0) + " · 删除 " + (c.deleted || 0) },
    { num: d.pending || 0, lbl: "待整理候选", cls: "c-accent", sub: "已接受 " + (cand.accepted || 0) + " · 失败 " + (cand.failed || 0) },
    { num: h.conflicts || 0, lbl: "待确认冲突", cls: "c-amber", sub: "谨慎模式下不会自动覆盖" },
    { num: (d.recent_revisions || []).length, lbl: "最近版本记录", cls: "c-purple", sub: "数据体积 " + bytes(d.db_size) },
  ];
  $("ovStats").innerHTML = stats.map((s) => `
    <div class="card stat">
      <div class="num ${s.cls}">${s.num}</div>
      <div class="lbl">${esc(s.lbl)}</div>
      <div class="sub">${esc(s.sub)}</div>
    </div>`).join("");

  const healthRows = [
    ["索引方式", d.fts ? "FTS5 全文索引可用" : "FTS5 不可用（已回退字面匹配）", d.fts ? "c-green" : "c-amber"],
    ["无来源主题", h.no_source || 0, (h.no_source || 0) ? "c-amber" : ""],
    ["超过 30 天未更新", h.stale || 0, ""],
    ["待确认冲突", h.conflicts || 0, (h.conflicts || 0) ? "c-amber" : ""],
    ["失败候选", h.failed || 0, (h.failed || 0) ? "c-red" : ""],
    ["内容完全重复", h.duplicates || 0, (h.duplicates || 0) ? "c-amber" : ""],
  ];
  $("ovHealth").innerHTML = healthRows.map((r) =>
    `<div class="list-item row between"><span class="muted">${esc(r[0])}</span><b class="${r[2]}">${esc(String(r[1]))}</b></div>`).join("");

  const profile = d.profile || {};
  const profileTopics = profile.topics || [];
  $("ovProfileMeta").textContent = (profile.topic_count || 0) + " 个主题 · "
    + (profile.review_due_count || 0) + " 条建议复核";
  $("ovProfile").innerHTML = `
    <div class="muted" style="white-space:pre-wrap;line-height:1.65;">${esc(profile.summary || "目前还没有可汇总的长期主题记忆。")}</div>
    ${profileTopics.length ? `<div class="grid g2" style="margin-top:10px;">${profileTopics.map((t) => `
      <div class="list-item">
        <div class="row between"><b>${esc(t.topic_name || t.topic_key || "主题记忆")}</b>
          <span class="badge ${t.freshness && t.freshness.status === "review_due" ? "archived" : ""}">${esc((t.freshness && t.freshness.label) || "状态未知")}</span></div>
        <div class="muted" style="margin:4px 0;">${esc(String(t.summary || "").slice(0, 110))}</div>
        <div class="muted">${Number(t.source_count || 0)} 条来源 · <a href="javascript:void(0)" data-profile-open="${Number(t.id)}" style="color:var(--accent);">查看原记忆</a></div>
      </div>`).join("")}</div>` : ""}`;
  $("ovProfile").querySelectorAll("[data-profile-open]").forEach((a) =>
    a.addEventListener("click", () => openTopicModal(Number(a.dataset.profileOpen))));

  const raw = d.raw_history || {};
  $("ovRawHistory").innerHTML = raw.db_exists === false
    ? `<div class="empty">未找到与当前用户标识对应的历史数据库。请确认选择的 UMO 是否正确。</div>`
    : `<div class="raw-history-grid">
        <div><b>${Number(raw.messages || 0).toLocaleString()}</b><span>原始消息</span></div>
        <div><b>${Number(raw.user_messages || 0).toLocaleString()}</b><span>用户消息</span></div>
        <div><b>${Number(raw.assistant_messages || 0).toLocaleString()}</b><span>角色回复</span></div>
        <div><b>${Number(raw.conversations || 0).toLocaleString()}</b><span>会话</span></div>
      </div>
      <p class="muted raw-history-note">原始聊天与主题长期记忆分开保存。旧聊天不会自动进入候选队列；可在下方手动分批生成候选。${raw.zero_timestamp ? `其中 ${raw.zero_timestamp} 条记录缺少有效时间戳。` : ""}</p>`;
  $("btnBackfill").disabled = !raw.messages || Number(raw.messages) <= 0;
  $("btnBackfill").textContent = Number(raw.messages || 0) ? "从旧聊天生成候选（每批最多 200 轮）" : "没有可回填的原始聊天";
  $("ovBackfillHint").textContent = raw.messages
    ? "只新增待整理候选，不改写或删除原始聊天；自动整理开启时，达到阈值后会按配置调用模型。队列满时先整理候选，或在「设置 → 自动整理」提高上限。"
    : "先确认该用户已有原始聊天数据库。";

  const w = d.working || {};
  const evs = (w.recent_events || []).slice(-6).reverse();
  $("ovWorking").innerHTML = `
    <div class="list-item"><span class="muted">当前话题：</span>${w.current_topic ? esc(w.current_topic) : "（暂无）"}</div>
    <div class="list-item"><span class="muted">最近召回事件：</span>${evs.length ? evs.map((e) =>
      `<div class="muted" style="margin-top:3px;">${esc(fmtTime(e.ts))} · ${esc(e.topic_name || e.topic_key || e.type || "")}${e.type === "recall" ? "（注入）" : ""}</div>`).join("") : "（暂无）"}</div>
    <div class="list-item"><span class="muted">未完成事项：</span>${(w.unfinished && w.unfinished.length) ? w.unfinished.map((u) => esc(typeof u === "string" ? u : JSON.stringify(u))).join("；") : "（暂无）"}</div>`;

  const recent = d.recent_topics || [];
  $("ovRecentTopics").innerHTML = recent.length ? recent.map((t) => `
    <div class="list-item">
      <div class="row between"><b>${esc(t.topic_name)}</b><span class="badge ${esc(t.status)}">${esc(STATUS_LABEL[t.status] || t.status)}</span></div>
      <div class="muted" style="margin:3px 0;">${esc(String(t.summary || t.content || "").slice(0, 90))}</div>
      <div class="muted">${esc(fmtTime(t.updated_at))} · <a href="javascript:void(0)" data-open="${t.id}" style="color:var(--accent);">查看</a></div>
    </div>`).join("") : "<div class='empty'>暂无主题记忆</div>";
  $("ovRecentTopics").querySelectorAll("[data-open]").forEach((a) => a.addEventListener("click", () => openTopicModal(Number(a.dataset.open))));

  const revs = d.recent_revisions || [];
  $("ovRecentRevisions").innerHTML = revs.length ? revs.map((r) => `
    <div class="list-item">
      <div><b>${esc(r.topic_name || ("#" + r.memory_id))}</b> <span class="badge">${esc(CHANGED_BY_LABEL[r.changed_by] || r.changed_by || "")}</span></div>
      <div class="muted" style="margin-top:2px;">${esc(fmtTime(r.changed_at))} · ${esc(r.change_reason || "")}</div>
    </div>`).join("") : "<div class='empty'>暂无版本记录</div>";

  const st = d.last_stats || {};
  const infoParts = [];
  if (d.last_organize) infoParts.push("上次整理：" + fmtTime(d.last_organize));
  if (st && Object.keys(st).length) {
    infoParts.push("新建 " + (st.created || 0) + " · 追加 " + (st.appended || 0) + " · 更新 " + (st.updated || 0)
      + " · 冲突 " + (st.conflicts || 0) + " · 重复 " + (st.duplicates || 0) + " · 忽略 " + (st.ignored || 0) + " · 失败 " + (st.errors || 0));
  }
  $("ovOrganizeInfo").textContent = infoParts.join("　|　") || "尚未整理过";
  await loadConflicts();
}

async function loadConflicts() {
  const box = $("ovConflicts");
  const d = await apiPost("memory_conflicts", { owner: curOwner });
  if (!d || !d.ok) { box.innerHTML = "<div class='empty'>" + esc((d && d.error) || "加载失败") + "</div>"; return; }
  const list = d.conflicts || [];
  $("conflictCount").textContent = String(list.length);
  if (!list.length) { box.innerHTML = "<div class='empty'>没有待确认的冲突，记忆之间没有矛盾。</div>"; return; }
  box.innerHTML = list.map((c) => `
    <div class="card conflict" style="margin-top:8px;background:var(--panel2);">
      <div class="row between">
        <b>${esc(c.topic_name || c.topic_key || "未分类")}</b>
        <span class="badge inferred">${esc(SOURCE_LABEL[c.source_type] || c.source_type || "")}</span>
      </div>
      <div style="margin:8px 0;line-height:1.6;">提议的新内容：${esc(c.content)}</div>
      <div class="muted">原因：${esc(c.reason || "—")} · ${esc(fmtTime(c.created_at))}</div>
      <div class="row" style="margin-top:8px;">
        <button class="btn sm ok" data-cf-accept="${c.id}">采用新内容</button>
        <button class="btn sm danger" data-cf-reject="${c.id}">保留原记忆</button>
      </div>
    </div>`).join("");
  box.querySelectorAll("[data-cf-accept]").forEach((b) => b.addEventListener("click", () => resolveConflict(Number(b.dataset.cfAccept), true, b)));
  box.querySelectorAll("[data-cf-reject]").forEach((b) => b.addEventListener("click", () => resolveConflict(Number(b.dataset.cfReject), false, b)));
}

async function resolveConflict(id, accept, btn) {
  if (btn) btn.disabled = true;
  const d = await apiPost("memory_conflict_resolve", { owner: curOwner, candidate_id: id, accept: accept });
  if (!d || !d.ok) { setMsg($("globalMsg"), "处理冲突失败：" + ((d && d.error) || "未知错误"), false); if (btn) btn.disabled = false; return; }
  setMsg($("globalMsg"), accept ? "已采用新内容并更新主题" : "已保留原记忆，拒绝该冲突", true);
  await loadOverview();
}

async function doOrganizeNow() {
  const btn = $("btnOrganize");
  btn.disabled = true;
  setMsg($("ovOrganizeMsg"), "正在整理，请稍候（会调用一次模型）…", true);
  const d = await apiPost("memory_organize_now", { owner: curOwner });
  btn.disabled = false;
  if (!d || !d.ok) {
    setMsg($("ovOrganizeMsg"), d && d.skipped === "no_candidates" ? "没有待整理的候选" : ("整理失败：" + ((d && d.error) || "未知错误")), false);
    if (d && d.skipped === "no_candidates") setMsg($("ovOrganizeMsg"), "没有待整理的候选", true);
    return;
  }
  if (d.skipped === "no_candidates") { setMsg($("ovOrganizeMsg"), "没有待整理的候选", true); return; }
  setMsg($("ovOrganizeMsg"), `整理完成：处理 ${d.processed || 0} 条候选 → 新建 ${d.created || 0}、追加 ${d.appended || 0}、更新 ${d.updated || 0}、冲突 ${d.conflicts || 0}、重复 ${d.duplicates || 0}、忽略 ${d.ignored || 0}、失败 ${d.errors || 0}`, true);
  await loadOverview();
}

async function doExport() {
  const d = await apiPost("memory_export", { owner: curOwner });
  if (!d || !d.ok) { setMsg($("ovOrganizeMsg"), "导出失败：" + ((d && d.error) || "未知错误"), false); return; }
  try {
    const blob = new Blob([JSON.stringify(d.data, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "memory_" + shortOwner(curOwner) + "_" + new Date().toISOString().slice(0, 10) + ".json";
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
    setMsg($("ovOrganizeMsg"), "已导出 " + ((d.data && d.data.topics && d.data.topics.length) || 0) + " 条主题记忆", true);
  } catch (e) {
    setMsg($("ovOrganizeMsg"), "导出失败：" + (e.message || e), false);
  }
}

// ---------------- 主题记忆 ----------------
async function loadTopics() {
  const box = $("topicList");
  box.innerHTML = "<div class='card'>加载中…</div>";
  const d = await apiPost("memory_topics", { owner: curOwner, status: topicStatus, q: topicQ });
  if (!d || !d.ok) { setMsg($("topicMsg"), "加载失败：" + ((d && d.error) || "未知错误"), false); box.innerHTML = ""; return; }
  const list = d.topics || [];
  setMsg($("topicMsg"), "共 " + (d.total || list.length) + " 条主题记忆", true);
  if (!list.length) { box.innerHTML = "<div class='card empty'>暂无主题记忆。可以点右上角「＋ 新建主题」，或先聊几条再点「立即整理」。</div>"; return; }
  box.innerHTML = list.map((t) => `
    <div class="card topic-card" data-id="${t.id}">
      <div class="row between">
        <span class="name">${esc(t.topic_name)}</span>
        <span><span class="badge ${esc(t.status)}">${esc(STATUS_LABEL[t.status] || t.status)}</span></span>
      </div>
      <div class="muted" style="margin-top:2px;"><code>${esc(t.topic_key)}</code> · 更新 ${esc(fmtTime(t.updated_at))} ${reviewBadge(t.review_status, t.age_days)}</div>
      <div class="body">${esc(t.content || "")}</div>
      <div class="kv"><span>重要度 ${pct(t.importance)}%</span><span>可信度 ${pct(t.confidence)}%</span><span>来源 ${t.source_count || 0}</span><span>版本 ${t.revision_count || 0}</span></div>
      <div class="bar"><i style="width:${pct(t.importance)}%"></i></div>
      <div class="card-actions">
        <button type="button" class="ca view" data-ca="open">查看</button>
        <button type="button" class="ca edit" data-ca="open">编辑</button>
        <button type="button" class="ca del" data-ca="delete">删除</button>
      </div>
    </div>`).join("");
  box.querySelectorAll(".topic-card").forEach((c) => c.addEventListener("click", () => openTopicModal(Number(c.dataset.id))));
  box.querySelectorAll(".topic-card [data-ca]").forEach((b) => b.addEventListener("click", async (e) => {
    e.stopPropagation();
    const card = b.closest(".topic-card");
    const id = Number(card.dataset.id);
    if (b.dataset.ca === "open") { openTopicModal(id); return; }
    if (b.dataset.ca === "delete") {
      if (!confirm("确定删除这条主题记忆吗？删除后仍可在「已删除」里恢复。")) return;
      b.disabled = true;
      const res = await apiPost("memory_topic_action", { owner: curOwner, topic_id: id, action: "delete" });
      if (!res || !res.ok) { setMsg($("topicMsg"), "删除失败：" + ((res && res.error) || "未知错误"), false); b.disabled = false; return; }
      setMsg($("topicMsg"), "已删除（可在「已删除」里恢复）", true);
      loadTopics();
    }
  }));
}

async function openTopicModal(id) {
  modalTopic = null;
  modalMode = id ? "edit" : "create";
  setMsg($("tmMsg"), "", true);
  $("topicModal").classList.add("open");
  if (!id) {
    $("tmName").textContent = "新建主题记忆";
    $("tmBadges").innerHTML = "";
    $("tmMeta").textContent = "手动写入一条长期记忆；如果主题键已存在且生效中，会把新内容追加到该主题。";
    $("tmTitle").value = "";
    $("tmKey").value = "";
    $("tmContent").value = "";
    $("tmReason").value = "";
    $("tmImp").value = "0.6"; $("tmImpVal").textContent = "0.60";
    $("tmConf").value = "90"; $("tmConfVal").textContent = "90%";
    $("tmCreateFields").style.display = "";
    $("tmDetail").style.display = "none";
    ["tmBtnReorg", "tmBtnArchive", "tmBtnRestore", "tmBtnDelete"].forEach((b) => { $(b).style.display = "none"; });
    $("tmBtnDelete").style.display = "none";
    $("tmSave").textContent = "创建主题";
    $("tmSave").style.display = "";
    return;
  }
  $("tmCreateFields").style.display = "none";
  $("tmDetail").style.display = "";
  $("tmSave").textContent = "保存修改";
  $("tmSave").style.display = "";
  $("tmContent").value = "";
  $("tmMeta").textContent = "加载中…";
  $("tmSources").innerHTML = "<div class='empty'>加载中…</div>";
  $("tmRevisions").innerHTML = "";
  $("tmRelations").innerHTML = "";
  const d = await apiPost("memory_topic_detail", { owner: curOwner, topic_id: id });
  if (!d || !d.ok) { $("tmMeta").textContent = "加载失败：" + ((d && d.error) || "未知错误"); return; }
  modalTopic = d.topic || {};
  const t = modalTopic;
  $("tmName").textContent = t.topic_name || "主题记忆";
  $("tmBadges").innerHTML = `<span class="badge ${esc(t.status)}">${esc(STATUS_LABEL[t.status] || t.status)}</span> ${reviewBadge(t.review_status, t.age_days)} <code>${esc(t.topic_key)}</code>`;
  $("tmMeta").textContent = "创建 " + fmtTime(t.created_at) + " · 更新 " + fmtTime(t.updated_at) + " · 来源 " + (d.sources || []).length + " 条 · 版本 " + (d.revisions || []).length + " 个"
    + (t.review_hint ? " · " + t.review_hint : "");
  $("tmTitle").value = t.topic_name || "";
  $("tmContent").value = t.content || "";
  $("tmImp").value = String(t.importance == null ? 0.5 : t.importance); $("tmImpVal").textContent = Number($("tmImp").value).toFixed(2);
  $("tmConf").value = String(pct(t.confidence)); $("tmConfVal").textContent = pct(t.confidence) + "%";
  $("tmReason").value = "";
  const isActive = t.status === "active";
  $("tmBtnReorg").style.display = isActive ? "" : "none";
  $("tmBtnArchive").style.display = isActive ? "" : "none";
  $("tmBtnRestore").style.display = isActive ? "none" : "";
  $("tmBtnDelete").style.display = t.status === "deleted" ? "none" : "";
  $("tmSave").style.display = isActive ? "" : "none";
  renderModalDetail(d, isActive);
}

function renderModalDetail(d, isActive) {
  const sources = d.sources || [];
  $("tmSources").innerHTML = sources.length ? sources.map((s) => `
    <div class="src">
      <div class="row between"><span class="badge ${esc(s.source_type)}">${esc(SOURCE_LABEL[s.source_type] || s.source_type || "")}</span><span class="muted">${esc(fmtTime(s.created_at))}</span></div>
      ${s.excerpt ? `<div style="margin-top:5px;">「${esc(s.excerpt)}」</div>` : `<div class="muted" style="margin-top:5px;">${s.original_available === false ? "（原始聊天已不存在，仅保留来源记录）" : esc(s.detail || "（手动写入，无原始消息）")}</div>`}
    </div>`).join("") : "<div class='empty'>暂无来源记录</div>";
  const revs = d.revisions || [];
  $("tmRevisions").innerHTML = revs.length ? revs.map((r) => `
    <div class="list-item">
      <div class="row between">
        <span><span class="badge">${esc(CHANGED_BY_LABEL[r.changed_by] || r.changed_by || "")}</span> <span class="muted">${esc(r.change_reason || "")}</span></span>
        <span class="muted">${esc(fmtTime(r.changed_at))}</span>
      </div>
      <div class="muted" style="margin-top:4px;line-height:1.55;">旧：${esc((r.old_content == null ? "（新建）" : r.old_content || "").slice(0, 120))}</div>
      <div class="muted" style="line-height:1.55;">新：${esc((r.new_content || "").slice(0, 120))}</div>
      <button class="btn sm" style="margin-top:6px;" data-rev-restore="${r.id}" data-status="${esc((d.topic || {}).status || "")}">恢复到此版本之前</button>
    </div>`).join("") : "<div class='empty'>暂无版本</div>";
  $("tmRevisions").querySelectorAll("[data-rev-restore]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("确定把该主题恢复到这个版本的状态吗？当前内容会先保存为一个新版本。")) return;
    b.disabled = true;
    const res = await apiPost("memory_revision_restore", { owner: curOwner, revision_id: Number(b.dataset.revRestore) });
    if (!res || !res.ok || res.changed === false) {
      setMsg($("tmMsg"), (res && res.ok) ? "内容与该版本一致，无需恢复" : ("恢复失败：" + ((res && res.error) || "未知错误")), false);
      b.disabled = false;
      return;
    }
    setMsg($("tmMsg"), "已恢复到历史版本", true);
    await openTopicModal(modalTopic.id);
    loadTopics();
  }));
  const rels = d.relations || [];
  const relBox = $("tmRelations");
  const relItems = [];
  rels.forEach((r) => {
    const otherName = r.source_memory_id === modalTopic.id ? (r.target_name || r.target_key || ("#" + r.target_memory_id))
      : (r.source_name || r.source_key || ("#" + r.source_memory_id));
    const otherId = r.source_memory_id === modalTopic.id ? r.target_memory_id : r.source_memory_id;
    relItems.push(`<div class="list-item row between"><a href="javascript:void(0)" data-goto="${otherId}" style="color:var(--accent);">${esc(otherName)}</a><span class="muted">${esc(r.relation_type || "相关")} · 可信 ${pct(r.confidence)}%</span></div>`);
  });
  relBox.innerHTML = relItems.length ? relItems.join("") : "<div class='empty'>暂无关联主题</div>";
  relBox.querySelectorAll("[data-goto]").forEach((a) => a.addEventListener("click", () => openTopicModal(Number(a.dataset.goto))));
}

function closeTopicModal() {
  $("topicModal").classList.remove("open");
  modalTopic = null;
}

async function saveTopicModal() {
  const btn = $("tmSave");
  const content = $("tmContent").value.trim();
  const title = $("tmTitle").value.trim();
  if (!content) { setMsg($("tmMsg"), "记忆内容不能为空", false); return; }
  btn.disabled = true;
  let d;
  if (modalMode === "create") {
    d = await apiPost("memory_topic_create", {
      owner: curOwner, topic_key: $("tmKey").value.trim() || "other", topic_name: title,
      content: content, importance: Number($("tmImp").value), confidence: Number($("tmConf").value) / 100,
      reason: $("tmReason").value.trim() || "manual_create",
    });
  } else if (modalTopic) {
    d = await apiPost("memory_topic_save", {
      owner: curOwner, topic_id: modalTopic.id, topic_name: title, content: content,
      importance: Number($("tmImp").value), confidence: Number($("tmConf").value) / 100,
      reason: $("tmReason").value.trim() || "manual_edit",
    });
  }
  btn.disabled = false;
  if (!d || !d.ok) { setMsg($("tmMsg"), "保存失败：" + ((d && d.error) || "未知错误"), false); return; }
  if (modalMode === "create") {
    setMsg($("tmMsg"), d.mode === "appended" ? "已追加到已有主题" : (d.mode === "duplicate" ? "内容已存在，未重复写入" : "主题已创建"), true);
    closeTopicModal();
    loadTopics();
    return;
  }
  if (d.changed === false) { setMsg($("tmMsg"), "内容没有变化", true); return; }
  setMsg($("tmMsg"), "已保存，旧内容已存入历史版本", true);
  await openTopicModal(modalTopic.id);
  loadTopics();
}

async function modalAction(action) {
  if (!modalTopic) return;
  if (action === "delete" && !confirm("确定删除这条主题记忆吗？删除后仍可在「已删除」里恢复。")) return;
  const d = await apiPost("memory_topic_action", { owner: curOwner, topic_id: modalTopic.id, action: action });
  if (!d || !d.ok) { setMsg($("tmMsg"), "操作失败：" + ((d && d.error) || "未知错误"), false); return; }
  const names = { archive: "已归档", restore: "已恢复为生效中", undelete: "已恢复为生效中", delete: "已删除（可恢复）" };
  setMsg($("tmMsg"), names[action] || "已完成", true);
  await openTopicModal(modalTopic.id);
  loadTopics();
}

async function reorganizeModal() {
  if (!modalTopic) return;
  const btn = $("tmBtnReorg");
  btn.disabled = true;
  btn.textContent = "整理中…";
  setMsg($("tmMsg"), "正在调用模型重新整理该主题，请稍候…", true);
  const d = await apiPost("memory_topic_reorganize", { owner: curOwner, topic_id: modalTopic.id });
  btn.disabled = false;
  btn.textContent = "模型重新整理";
  if (!d || !d.ok) { setMsg($("tmMsg"), "重新整理失败：" + ((d && d.error) || "未知错误"), false); return; }
  setMsg($("tmMsg"), d.changed === false ? "整理后内容没有变化" : "已重新整理并写入新版本", true);
  await openTopicModal(modalTopic.id);
  loadTopics();
}

// ---------------- 搜索 ----------------
async function doSearch() {
  const q = $("searchQ").value.trim();
  if (!q) { setMsg($("searchMsg"), "请输入搜索关键词", false); return; }
  setMsg($("searchMsg"), "搜索中…", true);
  const d = await apiPost("memory_search", { owner: curOwner, q: q, limit: 20 });
  if (!d || !d.ok) { setMsg($("searchMsg"), "搜索失败：" + ((d && d.error) || "未知错误"), false); return; }
  const topics = d.topics || [];
  const msgs = d.messages || [];
  setMsg($("searchMsg"), `主题命中 ${topics.length} 条 · 原始聊天命中 ${msgs.length} 条`, true);
  $("searchTopics").innerHTML = topics.length ? topics.map((t) => `
    <div class="list-item">
      <div class="row between"><b>${esc(t.topic_name)}</b><span class="badge active">相关度 ${pct(t.score)}%</span></div>
      <div class="muted" style="margin:3px 0;"><code>${esc(t.topic_key)}</code> · 重要度 ${pct(t.importance)}% · 可信度 ${pct(t.confidence)}%</div>
      <div style="line-height:1.6;">${esc(t.content || "")}</div>
      <a href="javascript:void(0)" data-open-search="${t.id}" style="color:var(--accent);font-size:12px;">打开主题</a>
    </div>`).join("") : "<div class='empty'>没有命中的主题记忆</div>";
  $("searchTopics").querySelectorAll("[data-open-search]").forEach((a) => a.addEventListener("click", () => openTopicModal(Number(a.dataset.openSearch))));
  $("searchMsgs").innerHTML = msgs.length ? msgs.map((m) => `
    <div class="list-item">
      <div class="row between"><span class="badge">${m.role === "user" ? "主人" : "助手"}</span><span class="muted">${esc(fmtTime(m.ts))} · 会话 ${esc(m.conversation_id || "—")}</span></div>
      <div style="margin-top:4px;line-height:1.6;">${esc(m.text || "")}</div>
    </div>`).join("") : "<div class='empty'>没有命中的原始聊天记录</div>";
}

// ---------------- 关系图 ----------------
async function loadGraph() {
  const svg = $("graphSvg");
  svg.innerHTML = "<text x='20' y='30'>加载中…</text>";
  const d = await apiPost("memory_graph", { owner: curOwner });
  if (!d || !d.ok) { svg.innerHTML = `<text x="20" y="30">加载失败：${esc((d && d.error) || "未知错误")}</text>`; return; }
  graphData = { nodes: d.nodes || [], edges: d.edges || [] };
  selNodeId = null;
  renderGraph();
  $("graphSide").innerHTML = "<h3>节点详情</h3><div class='muted'>点击左侧节点查看主题信息与关联。</div>";
}

function renderGraph() {
  const svg = $("graphSvg");
  const nodes = graphData.nodes || [];
  const edges = graphData.edges || [];
  if (!nodes.length) { svg.innerHTML = "<text x='20' y='30'>暂无主题记忆节点</text>"; return; }
  const W = 760, H = 460, cx = W / 2, cy = H / 2;
  const deg = {};
  edges.forEach((e) => { deg[e.source_memory_id] = (deg[e.source_memory_id] || 0) + 1; deg[e.target_memory_id] = (deg[e.target_memory_id] || 0) + 1; });
  const pos = {};
  if (nodes.length === 1) {
    pos[nodes[0].id] = { x: cx, y: cy };
  } else {
    const R = Math.min(200, Math.max(110, 26 * nodes.length / (2 * Math.PI) + 60));
    nodes.forEach((n, i) => {
      const a = -Math.PI / 2 + (2 * Math.PI * i) / nodes.length;
      const r = nodes.length > 18 && i % 2 ? R * 0.58 : R;
      pos[n.id] = { x: cx + r * Math.cos(a), y: cy + r * Math.sin(a) };
    });
  }
  let html = "";
  edges.forEach((e) => {
    const a = pos[e.source_memory_id], b = pos[e.target_memory_id];
    if (!a || !b) return;
    html += `<line x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" stroke="rgba(124,168,255,.38)" stroke-width="1.2" />`;
  });
  nodes.forEach((n) => {
    const p = pos[n.id];
    const r = 9 + Math.round(8 * Math.max(0, Math.min(1, Number(n.importance) || 0.5))) + Math.min(6, deg[n.id] || 0);
    html += `<g class="node ${selNodeId === n.id ? "sel" : ""}" data-node="${n.id}">
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r}" fill="url(#ng)" stroke="rgba(160,205,255,.45)" />
      <text x="${p.x.toFixed(1)}" y="${(p.y + r + 14).toFixed(1)}" text-anchor="middle">${esc(n.name || n.topic_key)}</text>
    </g>`;
  });
  svg.innerHTML = `<defs><radialGradient id="ng" cx="35%" cy="30%" r="80%"><stop offset="0%" stop-color="#ffd8e8"/><stop offset="100%" stop-color="#e36a9e"/></radialGradient></defs>` + html;
  svg.querySelectorAll(".node").forEach((g) => g.addEventListener("click", () => selectGraphNode(Number(g.dataset.node))));
}

function selectGraphNode(id) {
  selNodeId = id;
  renderGraph();
  const n = (graphData.nodes || []).find((x) => x.id === id);
  if (!n) return;
  const rel = (graphData.edges || []).filter((e) => e.source_memory_id === id || e.target_memory_id === id);
  const relHtml = rel.length ? rel.map((e) => {
    const other = e.source_memory_id === id ? (e.target_name || e.target_key || ("#" + e.target_memory_id)) : (e.source_name || e.source_key || ("#" + e.source_memory_id));
    return `<div class="list-item"><a href="javascript:void(0)" data-gnode="${e.source_memory_id === id ? e.target_memory_id : e.source_memory_id}" style="color:var(--accent);">${esc(other)}</a> <span class="muted">· ${esc(e.relation_type || "相关")}</span></div>`;
  }).join("") : "<div class='muted'>暂无关联</div>";
  $("graphSide").innerHTML = `<h3>${esc(n.name || n.topic_key)}</h3>
    <div class="muted" style="margin-bottom:8px;"><code>${esc(n.topic_key)}</code></div>
    <div class="list-item"><span class="muted">重要度</span> ${pct(n.importance)}%</div>
    <div class="list-item"><span class="muted">可信度</span> ${pct(n.confidence)}%</div>
    <div class="list-item"><span class="muted">来源</span> ${n.source_count || 0} 条</div>
    <div class="list-item"><span class="muted">更新</span> ${esc(fmtTime(n.updated_at))}</div>
    <div class="list-item"><b>关联主题</b>${relHtml}</div>
    <button class="btn sm primary" style="margin-top:10px;" id="graphOpenTopic">打开主题详情</button>`;
  $("graphSide").querySelectorAll("[data-gnode]").forEach((a) => a.addEventListener("click", () => selectGraphNode(Number(a.dataset.gnode))));
  $("graphOpenTopic").addEventListener("click", () => openTopicModal(id));
}

// ---------------- 历史（版本列表 + 差异视图） ----------------
let historyCache = [];
let historySel = null;
let historyShowChanges = true;

function diffLines(oldText, newText) {
  const a = String(oldText == null ? "" : oldText).split("\n");
  const b = String(newText || "").split("\n");
  let pre = 0;
  while (pre < a.length && pre < b.length && a[pre] === b[pre]) pre++;
  let suf = 0;
  while (suf < a.length - pre && suf < b.length - pre && a[a.length - 1 - suf] === b[b.length - 1 - suf]) suf++;
  const am = a.slice(pre, a.length - suf);
  const bm = b.slice(pre, b.length - suf);
  const n = am.length, m = bm.length;
  const ops = [];
  if (n * m > 250000) {
    am.forEach((s) => ops.push({ t: "del", s }));
    bm.forEach((s) => ops.push({ t: "add", s }));
  } else {
    const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
    for (let i = n - 1; i >= 0; i--) {
      for (let j = m - 1; j >= 0; j--) {
        dp[i][j] = am[i] === bm[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    let i = 0, j = 0;
    while (i < n && j < m) {
      if (am[i] === bm[j]) { ops.push({ t: "same", s: am[i] }); i++; j++; }
      else if (dp[i + 1][j] >= dp[i][j + 1]) { ops.push({ t: "del", s: am[i] }); i++; }
      else { ops.push({ t: "add", s: bm[j] }); j++; }
    }
    while (i < n) { ops.push({ t: "del", s: am[i++] }); }
    while (j < m) { ops.push({ t: "add", s: bm[j++] }); }
  }
  const out = [];
  a.slice(0, pre).forEach((s) => out.push({ t: "same", s }));
  ops.forEach((o) => out.push(o));
  a.slice(a.length - suf).forEach((s) => out.push({ t: "same", s }));
  return out;
}

function countDiff(rev) {
  const ops = diffLines(rev.old_content, rev.new_content);
  let add = 0, del = 0;
  ops.forEach((o) => { if (o.t === "add") add++; else if (o.t === "del") del++; });
  return { ops, add, del };
}

async function loadHistory() {
  const box = $("historyList");
  box.innerHTML = "<div class='card'><div class='empty'>加载中…</div></div>";
  const d = await apiPost("memory_history", { owner: curOwner, limit: 200 });
  if (!d || !d.ok) { setMsg($("historyMsg"), "加载失败：" + ((d && d.error) || "未知错误"), false); box.innerHTML = ""; return; }
  const revs = d.revisions || [];
  setMsg($("historyMsg"), "共 " + revs.length + " 条版本记录（最新在前）", true);
  if (!revs.length) { box.innerHTML = "<div class='card empty'>暂无历史版本。每次新建、修改、整理、归档都会留一条版本。</div>"; return; }
  historyCache = revs;
  if (!historyCache.some((r) => r.id === historySel)) historySel = revs[0].id;
  renderHistoryPane();
}

function renderHistoryPane() {
  const box = $("historyList");
  const revs = historyCache;
  const total = revs.length;
  const items = revs.map((r, i) => {
    const cd = countDiff(r);
    const firstAdd = cd.ops.find((o) => o.t === "add");
    const firstDel = cd.ops.find((o) => o.t === "del");
    const snippet = firstAdd || firstDel;
    const titleChanged = r.old_topic_name && r.new_topic_name && r.old_topic_name !== r.new_topic_name;
    return `<button type="button" class="vh-item ${r.id === historySel ? "on" : ""}" data-vh="${r.id}">
      <div class="vh-item-top">
        <span class="vh-ver">v${total - i}</span>
        <span class="vh-name">${esc(r.topic_name || ("主题 #" + r.memory_id))}</span>
        <span class="vh-stat">${cd.del ? `<i class="del">−${cd.del}</i>` : ""}${cd.add ? `<i class="add">+${cd.add}</i>` : ""}</span>
      </div>
      <div class="vh-item-sub">
        <span class="badge">${esc(CHANGED_BY_LABEL[r.changed_by] || r.changed_by || "")}</span>
        <span class="muted">${esc(r.change_reason || "—")}</span>
        <span class="muted vh-time">${esc(fmtTime(r.changed_at))}</span>
      </div>
      ${titleChanged ? `<div class="vh-snip add">名称：${esc(r.old_topic_name)} → ${esc(r.new_topic_name)}</div>` : ""}
      ${snippet ? `<div class="vh-snip ${snippet.t}">${snippet.t === "add" ? "＋" : "－"} ${esc(snippet.s.slice(0, 60))}</div>` : (!titleChanged ? `<div class="muted" style="font-size:12px;">内容未变化</div>` : "")}
    </button>`;
  }).join("");
  box.innerHTML = `<div class="vh">
    <div class="vh-list">
      <div class="vh-list-head"><span>版本记录</span><span class="muted">${total} 个版本</span></div>
      <div class="vh-items">${items}</div>
    </div>
    <div class="vh-detail" id="vhDetail"></div>
  </div>`;
  box.querySelectorAll(".vh-item").forEach((b) => b.addEventListener("click", () => {
    historySel = Number(b.dataset.vh);
    renderHistoryPane();
  }));
  renderHistoryDetail();
}

function renderHistoryDetail() {
  const box = $("vhDetail");
  if (!box) return;
  const idx = historyCache.findIndex((r) => r.id === historySel);
  if (idx < 0) { box.innerHTML = ""; return; }
  const rev = historyCache[idx];
  const ver = "v" + (historyCache.length - idx);
  const cd = countDiff(rev);
  const body = historyShowChanges
    ? cd.ops.map((o) => `<div class="ln ${o.t}"><span class="ln-sign">${o.t === "add" ? "+" : (o.t === "del" ? "−" : " ")}</span><span class="ln-txt">${esc(o.s) || "&nbsp;"}</span></div>`).join("")
    : `<div class="ln same"><span class="ln-txt">${esc(rev.new_content || "")}</span></div>`;
  box.innerHTML = `
    <div class="vh-d-head">
      <div class="vh-d-title">
        <span class="vh-ver big">${ver}</span>
        <b>${esc(rev.new_topic_name || rev.topic_name || ("主题 #" + rev.memory_id))}</b>
        ${rev.topic_key ? `<code>${esc(rev.topic_key)}</code>` : ""}
      </div>
      <div class="row">
        <label class="vh-toggle"><input type="checkbox" id="vhShowChanges" ${historyShowChanges ? "checked" : ""} /> 显示变更</label>
        <button class="btn sm" id="vhCopy" type="button">复制</button>
        <button class="btn sm primary" id="vhRestore" type="button">恢复到这次变更之前</button>
      </div>
    </div>
    <div class="vh-d-meta">
      ${rev.old_topic_name && rev.new_topic_name && rev.old_topic_name !== rev.new_topic_name ? `<span class="badge explicit">名称：${esc(rev.old_topic_name)} → ${esc(rev.new_topic_name)}</span>` : ""}
      <span class="badge">${esc(CHANGED_BY_LABEL[rev.changed_by] || rev.changed_by || "")}</span>
      <span class="muted">${esc(fmtTime(rev.changed_at))} · ${esc(rev.change_reason || "—")}</span>
      <span class="vh-legend"><i class="lg add"></i>新增 ${cd.add} <i class="lg del"></i>删除 ${cd.del}</span>
    </div>
    <div class="vh-code">${body}</div>`;
  $("vhShowChanges").addEventListener("change", (e) => { historyShowChanges = e.target.checked; renderHistoryDetail(); });
  $("vhCopy").addEventListener("click", async () => {
    const txt = rev.new_content || "";
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) await navigator.clipboard.writeText(txt);
      else throw new Error("no clipboard");
      setMsg($("historyMsg"), "已复制该版本内容", true);
    } catch (e) {
      try {
        const ta = document.createElement("textarea");
        ta.value = txt; ta.style.position = "fixed"; ta.style.opacity = "0";
        document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove();
        setMsg($("historyMsg"), "已复制该版本内容", true);
      } catch (e2) { setMsg($("historyMsg"), "复制失败，请手动选择文本", false); }
    }
  });
  $("vhRestore").addEventListener("click", async () => {
    if (!confirm("确定把该主题恢复到这条版本记录之前的状态吗？当前内容会先保存为新版本。")) return;
    const btn = $("vhRestore");
    btn.disabled = true;
    const res = await apiPost("memory_revision_restore", { owner: curOwner, revision_id: Number(rev.id) });
    if (!res || !res.ok) { setMsg($("historyMsg"), "恢复失败：" + ((res && res.error) || "未知错误"), false); btn.disabled = false; return; }
    setMsg($("historyMsg"), res.changed === false ? "内容与该版本一致，无需恢复" : "已恢复", true);
    loadHistory();
  });
}

// ---------------- 设置：分类主页 + 独立二级页面 ----------------
async function loadSettings() {
  const d = await apiGet("config");
  if (!d || !d.ok) {
    $("settingsCategories").innerHTML = `<div class="empty">加载设置失败：${esc((d && d.error) || "未知错误")}</div>`;
    return;
  }
  settingsCache = d.config || {};
  settingsSchema = d.settings_schema || {};
  const models = d.models || [];
  settingsSchema.__models = models;
  renderSettingsHome();
}

function renderSettingsHome() {
  settingsCategory = "";
  $("settingsHome").style.display = "";
  $("settingsDetail").style.display = "none";
  $("settingsCategories").innerHTML = SETTINGS_GROUPS.map((g) => `
    <button type="button" class="setting-category" data-setting-cat="${esc(g.id)}">
      <span class="setting-cat-icon" aria-hidden="true">${settingIcon(g.icon)}</span>
      <span class="setting-cat-text"><b>${esc(g.title)}</b><small>${esc(g.desc)}</small></span>
      <span class="setting-cat-arrow">›</span>
    </button>`).join("");
  $("settingsCategories").querySelectorAll("[data-setting-cat]").forEach((btn) => {
    btn.addEventListener("click", () => openSettingsCategory(btn.dataset.settingCat));
  });
}

function settingIcon(name) {
  const icons = {
    settings:"⚙", "message-circle-heart":"♡", search:"⌕", database:"▤",
    layers:"▱", brain:"✧", sparkles:"✦", "book-open":"▤", "flask-conical":"⚗"
  };
  return icons[name] || "✦";
}

function openSettingsCategory(id) {
  const group = SETTINGS_GROUPS.find((g) => g.id === id);
  if (!group) return;
  settingsCategory = id;
  $("settingsHome").style.display = "none";
  $("settingsDetail").style.display = "";
  $("settingsCategoryTitle").textContent = group.title;
  $("settingsCategoryDesc").textContent = group.desc;
  renderSettings(group);
  setMsg($("settingsMsg"), "", true);
}

function settingDescriptor(key) {
  return settingsSchema[key] || {};
}

function renderSettings(group) {
  const box = $("settingsForm");
  const models = settingsSchema.__models || [];
  const bools = [];
  const fields = [];
  group.keys.forEach((key) => {
    const def = settingDescriptor(key);
    const value = settingsCache[key];
    const label = def.description || key;
    const hint = def.hint || "";
    const type = def.type || (typeof value === "boolean" ? "bool" : "string");
    if (type === "bool") {
      const isSingleFlight = key.startsWith("singleflight_");
      const disabled = isSingleFlight && !settingsCache.experimental_enabled;
      bools.push(`<div class="switch setting-switch">
        <div class="txt"><b>${esc(label)}</b><span>${esc(hint)}</span></div>
        <input type="checkbox" data-sk="${esc(key)}" ${value ? "checked" : ""} ${disabled ? "disabled" : ""}/>
      </div>`);
      return;
    }
    let control = "";
    const options = Array.isArray(def.options) ? def.options : [];
    if (options.length) {
      const labels = Array.isArray(def.labels) ? def.labels : [];
      const opts = options.map((op, i) => {
        const val = String(op);
        const text = String(labels[i] || op);
        return `<option value="${esc(val)}" ${String(value) === val ? "selected" : ""}>${esc(text)}</option>`;
      });
      control = `<select data-sk="${esc(key)}">${opts.join("")}</select>`;
    } else if (key.endsWith("_model_id")) {
      const allModels = [...new Set([...(models || []), ...(value ? [String(value)] : [])])];
      control = `<select data-sk="${esc(key)}">
        <option value="">（留空：自动回退 / 跟随当前会话）</option>
        ${allModels.map((model) => `<option value="${esc(model)}" ${String(value || "") === String(model) ? "selected" : ""}>${esc(model)}</option>`).join("")}
      </select>`;
    } else if (type === "int" || type === "float") {
      const step = type === "float" ? (key === "memory_min_score" ? "0.01" : "0.001") : "1";
      const min = def.minimum == null ? "" : `min="${esc(def.minimum)}"`;
      const max = def.maximum == null ? "" : `max="${esc(def.maximum)}"`;
      control = `<input type="number" data-sk="${esc(key)}" ${min} ${max} step="${step}" value="${esc(value == null ? "" : value)}"/>`;
    } else if (["self_wake_words", "custom_keywords"].includes(key)) {
      control = `<textarea data-sk="${esc(key)}" rows="4">${esc(value || "")}</textarea>`;
    } else {
      control = `<input type="text" data-sk="${esc(key)}" value="${esc(value == null ? "" : value)}"/>`;
    }
    fields.push(`<div class="field setting-field"><label>${esc(label)}</label>${control}${hint ? `<div class="muted setting-hint">${esc(hint)}</div>` : ""}</div>`);
  });

  box.innerHTML = `${bools.length ? `<div class="setting-switches">${bools.join("")}</div>` : ""}
    ${fields.length ? `<div class="set-grid setting-fields">${fields.join("")}</div>` : ""}`;
  box.querySelectorAll('[data-sk="experimental_enabled"]').forEach((el) => {
    el.addEventListener("change", () => {
      const enabled = el.checked;
      box.querySelectorAll('[data-sk^="singleflight_"]').forEach((input) => { input.disabled = !enabled; });
    });
  });
}

async function saveSettings() {
  const body = {};
  $("settingsForm").querySelectorAll("[data-sk]").forEach((el) => {
    const k = el.dataset.sk;
    if (el.type === "checkbox") body[k] = el.checked;
    else if (el.type === "number") {
      if (el.value === "") return;
      const n = Number(el.value);
      if (!Number.isFinite(n)) return;
      const min = el.min === "" ? null : Number(el.min);
      const max = el.max === "" ? null : Number(el.max);
      if (min !== null && n < min || max !== null && n > max) return;
      body[k] = n;
    } else body[k] = el.value;
  });
  const btn = $("btnSaveSettings");
  btn.disabled = true;
  const d = await apiPost("config", body);
  btn.disabled = false;
  if (!d || !d.ok) { setMsg($("settingsMsg"), "保存失败：" + ((d && d.error) || "未知错误"), false); return; }
  settingsCache = d.config || { ...settingsCache, ...body };
  setMsg($("settingsMsg"), "设置已保存并立即生效", true);
  const group = SETTINGS_GROUPS.find((g) => g.id === settingsCategory);
  if (group) renderSettings(group);
}

async function doBackfillCandidates() {
  const btn = $("btnBackfill");
  btn.disabled = true;
  setMsg($("ovBackfillMsg"), "正在分析旧聊天并生成候选……", true);
  const d = await apiPost("memory_backfill_candidates", { owner: curOwner, limit: 200 });
  btn.disabled = false;
  if (!d || !d.ok) {
    setMsg($("ovBackfillMsg"), "生成失败：" + ((d && d.error) || "未知错误"), false);
    return;
  }
  setMsg($("ovBackfillMsg"),
    `本批新增 ${d.added || 0} 条；可回填 ${d.eligible || 0} 条；重复跳过 ${d.skipped_duplicate || 0} 条；队列 ${d.queue_count || 0}/${d.queue_cap || 0}。${d.remaining_in_this_history ? `还有约 ${d.remaining_in_this_history} 条可分批回填。` : ""}`,
    true);
  await loadOverview();
}

init();