// 记忆心 v1.9.8 · MEMORY HEART 心忆手帐前端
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
let ownerScopes = [];
let curPage = "overview";
let topicStatus = "all";
let topicQ = "";
let settingsCache = {};
let settingsSchema = {};
let settingsCategory = "";

let graphData = { nodes: [], edges: [] };
let selNodeId = null;
let galaxyState = null;
let modalTopic = null;
let modalMode = "view";
let mobileData = { users: [], total_memories: 0 };
let mobileUser = "";

const SOURCE_LABEL = { explicit: "主人明确表达", observed: "多次聊天观察到", inferred: "模型推断（待确认）" };
const STATUS_LABEL = { active: "生效中", archived: "已归档", deleted: "已删除" };
const CHANGED_BY_LABEL = { extractor: "后台整理", user: "手动编辑", model: "模型整理", model_tool: "模型工具", plugin: "插件" };
const PAGE_LABELS = { overview: "总览", topics: "主题记忆", search: "搜索", graph: "关系图", history: "版本历史", settings: "设置" };

function updateWorkspaceMeta() {
  const page = $("workspacePageName");
  const owner = $("workspaceOwner");
  if (page) page.textContent = PAGE_LABELS[curPage] || "记忆心";
  const ownerWrap = document.querySelector(".top-actions .owner-wrap");
  if (ownerWrap) ownerWrap.style.display = "";
  if (owner) {
    const selectedMember = $("memberSel")?.selectedOptions?.[0];
    const selectedScope = $("ownerSel")?.selectedOptions?.[0];
    const text = selectedMember?.textContent || selectedScope?.textContent || shortOwner(curOwner);
    owner.textContent = curOwner ? text : "等待选择用户";
    owner.title = curOwner || "尚未选择记忆用户";
  }
}

function ownerScopeKey(o) {
  return String(o?.scope_key || (o?.kind === "private" ? "private" : String(o?.owner || "").split("#m:")[0] || "private"));
}

function renderOwnerMembers(scopeKey, selectedOwner) {
  const memberSel = $("memberSel");
  if (!memberSel) return "";
  const scope = ownerScopes.find((s) => s.key === scopeKey);
  if (!scope) {
    memberSel.hidden = true;
    memberSel.innerHTML = "";
    return "";
  }
  memberSel.hidden = scope.owners.length <= 1;
  const active = selectedOwner && scope.owners.some((o) => o.owner === selectedOwner)
    ? selectedOwner
    : scope.owners[0]?.owner || "";
  memberSel.innerHTML = scope.owners.map((o) => {
    const label = (o.member_label || o.label || shortOwner(o.owner)) + (o.topics ? `（${o.topics} 主题）` : "");
    return `<option value="${esc(o.owner)}" ${o.owner === active ? "selected" : ""}>${esc(label)}</option>`;
  }).join("");
  memberSel.value = active;
  return active;
}

async function applyOwnerSelection(owner) {
  if (!owner) return;
  curOwner = owner;
  try { localStorage.setItem("pmb_mem_owner", curOwner); } catch (e) {}
  updateWorkspaceMeta();
  await reloadPage();
}

const SETTINGS_GROUPS = [
  { id:"general", title:"基础设置", desc:"开启插件，并选择适合自己的记忆档位。", icon:"settings", keys:["config_preset","enabled","group_bridge_enabled"] },
  { id:"history", title:"历史检索", desc:"设置机器人怎样从以前的聊天里找内容。", icon:"search", keys:["search_mode","keyword_model_id","keyword_model_timeout","keyword_cache_ttl","custom_keywords","max_entries","max_chars","max_chars_per_entry","min_keyword_len","recent_skip_count"] },
  { id:"storage", title:"数据管理", desc:"管理聊天记录、历史导入和保存数量。", icon:"database", keys:["local_history_enabled","local_history_max","local_cache_ttl","import_text_only","max_conversations","max_cache_chars_per_user"] },
  { id:"context", title:"上下文管理", desc:"设置最近聊天内容怎样接续到新一轮对话。", icon:"layers", keys:["context_snapshot_enabled","context_snapshot_rounds","context_snapshot_chars","adaptive_recall_enabled","near_decay_rate","fact_max_items"] },
  { id:"memory", title:"长期记忆", desc:"设置记忆提取、读写和删除权限。", icon:"brain", keys:["memory_center_enabled","memory_extract_enabled","memory_organize_enabled","memory_conflict_mode","memory_tools_read_enabled","memory_tools_write_enabled","memory_tool_delete_enabled"] },
  { id:"theme", title:"心意主题", desc:"切换新春红金与原版心忆手帐主题，立即生效。", icon:"palette", keys:[], kind:"theme" },
  { id:"coexist", title:"心意共存", desc:"别家记忆插件已带入记忆时，记忆心要不要让一步。", icon:"heart", keys:["coexist_yield_mode","coexist_yield_markers"] },
  { id:"fact_evolution", title:"事实演变与有效期", desc:"设置新事实怎样更新旧事实，也可以恢复旧版本。", icon:"git-branch", keys:["memory_fact_update_auto"] },
  { id:"organize", title:"自动整理", desc:"把聊天整理成记忆；也可拆分过长的主题。", icon:"sparkles", keys:["memory_organize_batch","memory_organize_min_candidates","memory_organize_interval_min","memory_candidates_max","memory_model_id","memory_model_timeout","memory_auto_split_enabled","memory_auto_split_min_chars","memory_auto_split_interval_min"] },
  { id:"lifecycle", title:"记忆生命周期", desc:"更新搜索索引，合并完全相同的重复记忆。", icon:"refresh-cw", keys:["memory_lifecycle_enabled","memory_message_fts_batch"] },
  { id:"episodic", title:"情景记忆", desc:"按会话生成摘要，帮你找回以前聊过的内容。", icon:"history", keys:["memory_session_summary_enabled","memory_session_summary_min_messages"] },
  { id:"injection", title:"记忆注入", desc:"设置回答时带入多少条记忆、带入多长。", icon:"book-open", keys:["memory_inject_enabled","memory_inject_top_k","memory_inject_max_chars","memory_min_score"] },
  { id:"semantic", title:"语义与关联检索", desc:"按内容意思、时间和关联关系查找记忆。", icon:"brain", keys:["memory_semantic_enabled","memory_embedding_provider_id","memory_semantic_timeout","memory_semantic_backfill_batch","memory_relation_recall_enabled","memory_relation_limit","memory_relation_max_depth","memory_rerank_enabled","memory_source_context_enabled","memory_source_context_radius","memory_source_context_limit","memory_time_aware_enabled","memory_semantic_candidate_limit","memory_embedding_cache_size"] },
  { id:"self_wake", title:"自我唤醒", desc:"设置机器人什么时候、通过什么方式主动联系你。", icon:"message-circle-heart", keys:["self_wake_enabled","self_wake_mode","self_wake_interval_min","self_wake_idle_min","self_wake_force_send","self_wake_words","self_wake_tools_enabled","self_wake_model_id","self_wake_umo","self_wake_quiet_hours","self_wake_max_chars","self_wake_timeout","self_wake_detail"] },
  { id:"mobile_chat", title:"心意连", desc:"设置手机 App 如何连接 AstrBot。", icon:"smartphone", keys:["mobile_chat_enabled","mobile_chat_token","mobile_chat_sender_name","mobile_chat_timeout","mobile_chat_direct_enabled","mobile_chat_direct_port"] },
  { id:"mobile_memory", title:"手机端记忆", desc:"查看和管理手机 App 保存的记忆。", icon:"heart", keys:[], kind:"mobile" },
  { id:"feedback", title:"反馈与评测", desc:"给检索结果做评价，看看哪些记忆找得准不准。", icon:"message-square-heart", keys:["memory_retrieval_feedback_enabled","memory_retrieval_debug"] },
  { id:"experimental", title:"实验功能与诊断", desc:"用于排查问题和测试功能，平时建议保持关闭。", icon:"flask-conical", keys:["experimental_enabled","singleflight_enabled","singleflight_timeout","singleflight_pending_max","debug_logging"] },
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
async function copyToClipboard(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (e) {}
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch (e) { return false; }
}
function fmtTime(ts) {
  if (!ts) return "—";
  const d = new Date(Number(ts) * 1000);
  if (isNaN(d.getTime())) return "—";
  const p = (n) => String(n).padStart(2, "0");
  return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " + p(d.getHours()) + ":" + p(d.getMinutes());
}
function localDateInput(ts) {
  if (!ts) return "";
  const d = new Date(Number(ts) * 1000);
  if (isNaN(d.getTime())) return "";
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
function localDateToTs(value) {
  if (!value) return null;
  const n = new Date(value).getTime();
  return Number.isFinite(n) ? Math.floor(n / 1000) : null;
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
  try { await bridge.ready(); } catch (e) {}
  await loadUiThemeFromServer();
  bindEvents();
  await loadOwners();
  await reloadPage();
}

function bindEvents() {
  $("navTabs").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => switchPage(b.dataset.p)));
  document.querySelectorAll("[data-page-shortcut]").forEach((b) => b.addEventListener("click", () => switchPage(b.dataset.pageShortcut)));
  $("ownerSel").addEventListener("change", async () => {
    const owner = renderOwnerMembers($("ownerSel").value, "");
    await applyOwnerSelection(owner);
  });
  $("memberSel")?.addEventListener("change", async () => {
    await applyOwnerSelection($("memberSel").value);
  });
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
  let mobileQTimer = null;
  $("mobileQ").addEventListener("input", () => { clearTimeout(mobileQTimer); mobileQTimer = setTimeout(() => { if (curPage === "settings" && settingsCategory === "mobile_memory") loadMobilePage(); }, 220); });
  const lm = $("linkManageMemories");
  if (lm) lm.addEventListener("click", () => switchPage("topics"));
  document.querySelectorAll("[data-sq]").forEach((b) => b.addEventListener("click", () => { $("searchQ").value = b.dataset.sq; doSearch(); }));
  $("btnNewTopic").addEventListener("click", () => openTopicModal(null));
  $("btnSearch").addEventListener("click", doSearch);
  $("searchQ").addEventListener("keydown", (e) => { if (e.key === "Enter") doSearch(); });
  $("btnSaveSettings").addEventListener("click", saveSettings);
  $("btnSettingsBack").addEventListener("click", () => renderSettingsHome());
  $("btnGraphRefresh").addEventListener("click", loadGraph);
  $("graphTimeAxis").addEventListener("click", () => {
    const bar = $("graphTimeBar");
    const next = bar.hidden;
    bar.hidden = !next;
    $("graphTimeAxis").setAttribute("aria-pressed", String(next));
    if (!next) $("graphTimeRange").value = "100";
    if (galaxyState) {
      galaxyState.timeCutoff = next ? 100 : 100;
      galaxyState.needsDraw = true;
      updateTimeBarLabel();
    }
  });
  $("graphTimeRange").addEventListener("input", (e) => {
    if (!galaxyState) return;
    galaxyState.timeCutoff = Math.max(0, Math.min(100, Number(e.target.value) || 0));
    galaxyState.needsDraw = true;
    updateTimeBarLabel();
  });
  $("graphZoomIn").addEventListener("click", () => galaxyZoom(1.2));
  $("graphZoomOut").addEventListener("click", () => galaxyZoom(1 / 1.2));
  $("graphReset").addEventListener("click", galaxyReset);
  $("graphToggleEdges").addEventListener("click", () => {
    if (!galaxyState) return;
    galaxyState.showEdges = !galaxyState.showEdges;
    $("graphToggleEdges").setAttribute("aria-pressed", String(galaxyState.showEdges));
  });
  $("graphSearch").addEventListener("input", (e) => {
    if (galaxyState) galaxyState.query = String(e.target.value || "").trim().toLocaleLowerCase();
  });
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
  const sel = $("ownerSel");
  const memberSel = $("memberSel");
  const d = await apiGet("memory_owners");
  if (!d || !d.ok) {
    owners = [];
    ownerScopes = [];
    sel.innerHTML = "<option value=''>（加载失败）</option>";
    if (memberSel) { memberSel.hidden = true; memberSel.innerHTML = ""; }
    setMsg($("globalMsg"), "加载用户列表失败：" + ((d && d.error) || "未知错误"), false);
    updateWorkspaceMeta();
    return;
  }
  owners = d.owners || [];
  const orphan = d.unmatched_history || [];
  if (!owners.length) {
    ownerScopes = [];
    sel.innerHTML = "<option value=''>（暂无可识别的记忆用户）</option>";
    if (memberSel) { memberSel.hidden = true; memberSel.innerHTML = ""; }
    const rawCount = orphan.reduce((n, x) => n + Number(x.messages || 0), 0);
    setMsg($("globalMsg"), orphan.length
      ? `发现 ${orphan.length} 个无法匹配用户身份的历史数据库，共 ${rawCount} 条原始聊天。数据库只保存了文件哈希，无法反向还原 UMO；请检查自我唤醒目标或重新导入历史。`
      : "还没有可用的用户记忆库：先和角色私聊几句，或在「私聊历史」页导入历史。", false);
    curOwner = "";
    updateWorkspaceMeta();
    return;
  }
  // 按 API 提供的 scope_key 折叠：私聊归为一组，每个群一组，成员在第二层下拉选择。
  const scopes = new Map();
  owners.forEach((o) => {
    const key = ownerScopeKey(o);
    let scope = scopes.get(key);
    if (!scope) {
      scope = {
        key,
        label: o.scope_label || (o.kind === "private" ? "私聊" : o.owner),
        owners: [],
      };
      scopes.set(key, scope);
    }
    scope.owners.push(o);
  });
  ownerScopes = Array.from(scopes.values()).map((scope) => ({
    ...scope,
    owners: scope.owners.slice().sort((a, b) => (
      (Number(b.topics) || 0) - (Number(a.topics) || 0)
      || String(a.member_label || "").localeCompare(String(b.member_label || ""))
    )),
  })).sort((a, b) => {
    if (a.key === "private") return -1;
    if (b.key === "private") return 1;
    const at = a.owners.reduce((n, x) => n + (Number(x.topics) || 0), 0);
    const bt = b.owners.reduce((n, x) => n + (Number(x.topics) || 0), 0);
    return bt - at || String(a.label).localeCompare(String(b.label));
  });
  let saved = "";
  try { saved = localStorage.getItem("pmb_mem_owner") || ""; } catch (e) {}
  if (!curOwner || !owners.some((o) => o.owner === curOwner)) {
    curOwner = (saved && owners.some((o) => o.owner === saved)) ? saved : owners[0].owner;
  }
  const current = owners.find((o) => o.owner === curOwner) || owners[0];
  const scopeKey = ownerScopeKey(current);
  sel.innerHTML = ownerScopes.map((s) => (
    `<option value="${esc(s.key)}" ${s.key === scopeKey ? "selected" : ""}>${esc(s.label + "（" + s.owners.length + "）")}</option>`
  )).join("");
  sel.value = scopeKey;
  renderOwnerMembers(scopeKey, curOwner);
  try { localStorage.setItem("pmb_mem_owner", curOwner); } catch (e) {}
  updateWorkspaceMeta();
  if (orphan.length) {
    const rawCount = orphan.reduce((n, x) => n + Number(x.messages || 0), 0);
    setMsg($("globalMsg"), `另发现 ${orphan.length} 个未匹配的原始历史库（${rawCount} 条聊天）；请核对当前用户标识。`, false);
  } else {
    setMsg($("globalMsg"), "", true);
  }
}

function switchPage(p) {
  if (!Object.prototype.hasOwnProperty.call(PAGE_LABELS, p)) return;
  curPage = p;
  document.querySelectorAll("#navTabs button").forEach((b) => {
    const active = b.dataset.p === p;
    b.classList.toggle("on", active);
    if (active) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  document.querySelectorAll(".page").forEach((s) => s.classList.toggle("on", s.id === "page-" + p));
  updateWorkspaceMeta();
  reloadPage();
}
async function reloadPage() {
  if (!curOwner && curPage !== "settings") return;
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

function renderMobilePills() {
  const box = $("mobileUserPills");
  if (!box) return;
  const users = mobileData.users || [];
  const total = mobileData.total_memories || 0;
  const buttons = [`<button class="pill ${mobileUser === "" ? "on" : ""}" type="button" data-mobile-user="">全部（${total}）</button>`];
  users.forEach((u) => {
    const label = (u.bound ? u.name : "旧手机会话") + "（" + (u.topic_count || 0) + "）";
    buttons.push(`<button class="pill ${mobileUser === u.key ? "on" : ""}" type="button" data-mobile-user="${esc(u.key)}">${esc(label)}</button>`);
  });
  box.innerHTML = buttons.join("");
  box.querySelectorAll("[data-mobile-user]").forEach((b) => b.addEventListener("click", () => {
    mobileUser = b.dataset.mobileUser || "";
    renderMobilePills();
    renderMobileSummary();
    renderMobileMemories();
  }));
}

function renderMobileSummary() {
  const box = $("mobileSummary");
  if (!box) return;
  const users = mobileData.users || [];
  const selected = users.find((u) => u.key === mobileUser);
  if (selected) {
    box.innerHTML = `<div class="row between" style="gap:10px;flex-wrap:wrap;"><div><b>${esc(selected.name)}</b> ${selected.bound ? '<span class="badge explicit">已绑定唯一码</span>' : '<span class="badge">未绑定用户名</span>'}</div><span class="muted">设备 ${esc(selected.device_short || "—")} · 手机会话 ${(selected.umos || []).length} 个 · 主题记忆 ${selected.topic_count || 0} 条 · 原子条目 ${selected.item_count || 0} 条</span></div>`;
    return;
  }
  const bound = users.filter((u) => u.bound).length;
  const unbound = users.filter((u) => !u.bound).length;
  box.innerHTML = `<div class="row between" style="gap:10px;flex-wrap:wrap;"><div><b>手机端记忆总览</b> <span class="badge observed">${users.length} 个用户分组</span></div><span class="muted">已绑定用户名 ${bound} 个${unbound ? " · 未绑定旧会话分组 " + unbound + " 个" : ""} · 共 ${mobileData.total_memories || 0} 条主题记忆</span></div>`;
}

function renderMobileMemories() {
  const box = $("mobileMemoryList");
  if (!box) return;
  const all = mobileData.users || [];
  const users = mobileUser ? all.filter((u) => u.key === mobileUser) : all;
  const rows = [];
  users.forEach((u) => (u.memories || []).forEach((m) => rows.push({ u, m })));
  if (!rows.length) {
    box.innerHTML = `<div class="panel empty">${mobileUser ? "这个用户名下还没有可显示的记忆。" : "还没有手机端记忆。先在手机 App 通过「心意连」聊几条并触发记忆整理后再来看。"}</div>`;
    return;
  }
  box.innerHTML = rows.map(({ u, m }) => {
    const items = m.items || [];
    const bodyHtml = items.length
      ? items.map((it) => `<div style="padding:4px 0;border-bottom:1px dashed rgba(0,0,0,.06);line-height:1.65;">${it.pinned ? "<b>[固定]</b> " : ""}${esc(it.content)}</div>`).join("")
      : esc(m.content || m.summary || "（暂无正文）");
    const badge = `<span class="badge ${esc(m.status)}">${esc(STATUS_LABEL[m.status] || m.status)}</span>`;
    return `<div class="card topic-card" data-owner="${esc(m.owner_umo)}" data-id="${Number(m.topic_id)}" data-name="${esc(m.topic_name)}">
      <div class="row between"><span class="name">${esc(m.topic_name)}</span><span>${badge}</span></div>
      <div class="muted" style="margin-top:2px;">${u.bound ? esc(u.name) : "旧手机会话 " + esc(m.session_short || "")} · 更新 ${esc(fmtTime(m.updated_at))}</div>
      <div class="body">${bodyHtml}</div>
      <div class="kv"><span>主题键 ${esc(m.topic_key || "—")}</span><span>原子条目 ${items.length}</span><span>重要度 ${pct(m.importance)}%</span></div>
      <div class="card-actions"><button type="button" class="ca del" data-mobile-delete="1">删除</button></div>
    </div>`;
  }).join("");
  box.querySelectorAll("[data-mobile-delete]").forEach((b) => {
    let armed = false;
    let resetTimer = null;
    const resetBtn = () => {
      armed = false;
      b.disabled = false;
      b.textContent = "删除";
      b.title = "";
      b.classList.remove("armed");
      b.style.background = "";
      b.style.color = "";
    };
    b.addEventListener("click", async (e) => {
      e.stopPropagation();
      const card = b.closest(".topic-card");
      const name = card.dataset.name || "这条记忆";
      if (!armed) {
        armed = true;
        b.textContent = "再点一次确认删除";
        b.title = "删除「" + name + "」";
        b.classList.add("armed");
        b.style.background = "#b4233f";
        b.style.color = "#fff";
        clearTimeout(resetTimer);
        resetTimer = setTimeout(resetBtn, 5000);
        return;
      }
      clearTimeout(resetTimer);
      armed = false;
      b.disabled = true;
      b.textContent = "删除中…";
      const res = await apiPost("mobile_memory_action", { owner: card.dataset.owner, topic_id: Number(card.dataset.id), action: "delete" });
      if (!res || !res.ok) {
        const err = (res && res.error) || "未知错误";
        setMsg($("mobileMsg"), "删除失败：" + err, false);
        resetBtn();
        return;
      }
      await loadMobilePage();
      setMsg($("mobileMsg"), res.changed === false ? ("「" + name + "」已经是删除状态") : ("已删除「" + name + "」"), true);
    });
  });
}

function renderMobileUserRows() {
  const wrap = $("mobileUserManage");
  const box = $("mobileUserRows");
  if (!wrap || !box) return;
  const users = (mobileData.users || []).filter((u) => u.bound);
  if (!users.length) {
    wrap.style.display = "none";
    box.innerHTML = "";
    return;
  }
  wrap.style.display = "";
  const countEl = $("mobileUserManageCount");
  if (countEl) countEl.textContent = users.length + " 个";
  box.innerHTML = users.map((u) => `
    <div class="row between" style="gap:10px;padding:9px 0;border-top:1px solid rgba(0,0,0,.07);flex-wrap:wrap;">
      <div style="min-width:0;flex:1 1 150px;">
        <b>${esc(u.name)}</b>
        <div class="muted" style="font-size:11px;margin-top:2px;">设备 ${esc(u.device_short || "—")} · 手机会话 ${(u.umos || []).length} 个 · 主题记忆 ${u.topic_count || 0} 条</div>
      </div>
      <button type="button" class="btn sm" style="color:#b4233f;border-color:#e2a5b2;background:#fff5f7;" data-mobile-user-delete="${esc(u.key)}" data-mobile-user-name="${esc(u.name)}">删除用户名</button>
    </div>`).join("");
  box.querySelectorAll("[data-mobile-user-delete]").forEach((b) => {
    let armed = false;
    let resetTimer = null;
    const reset = () => {
      armed = false;
      b.disabled = false;
      b.textContent = "删除用户名";
      b.title = "";
      b.style.background = "#fff5f7";
      b.style.color = "#b4233f";
    };
    b.addEventListener("click", async (e) => {
      e.preventDefault();
      e.stopPropagation();
      const name = b.dataset.mobileUserName || "该用户名";
      const key = b.dataset.mobileUserDelete || "";
      if (!armed) {
        armed = true;
        b.textContent = "再点一次确认删除";
        b.title = "删除用户名「" + name + "」及其手机端会话和记忆";
        b.style.background = "#b4233f";
        b.style.color = "#fff";
        clearTimeout(resetTimer);
        resetTimer = setTimeout(reset, 5000);
        return;
      }
      clearTimeout(resetTimer);
      armed = false;
      b.disabled = true;
      b.textContent = "删除中…";
      const res = await apiPost("mobile_user_delete", { key: key, name: name });
      if (!res || !res.ok) {
        setMsg($("mobileMsg"), "删除用户名失败：" + ((res && res.error) || "未知错误"), false);
        reset();
        return;
      }
      if (mobileUser === key) mobileUser = "";
      await loadMobilePage();
      setMsg($("mobileMsg"), "已删除用户名「" + name + "」及其手机端记忆", true);
    });
  });
}

async function loadMobilePage() {
  setMsg($("mobileMsg"), "正在读取手机端记忆…", true);
  const d = await apiPost("mobile_memory_list", { q: ($("mobileQ")?.value || "").trim() });
  if (!d || !d.ok) {
    setMsg($("mobileMsg"), "加载手机端记忆失败：" + ((d && d.error) || "未知错误"), false);
    $("mobileSummary").innerHTML = '<div class="muted">加载失败</div>';
    $("mobileMemoryList").innerHTML = "";
    return;
  }
  mobileData = { users: d.users || [], total_memories: d.total_memories || 0 };
  if (mobileUser && !mobileData.users.some((u) => u.key === mobileUser)) mobileUser = "";
  const total = mobileData.total_memories || 0;
  setMsg($("mobileMsg"), total ? `共 ${mobileData.users.length} 个用户分组 · ${total} 条主题记忆` : "暂无手机端记忆", true);
  renderMobilePills();
  renderMobileSummary();
  renderMobileUserRows();
  renderMobileMemories();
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
  const atomItems = d.items || [];
  const atomBox = $("tmItems");
  atomBox.innerHTML = atomItems.length ? atomItems.map((it) => `
    <div class="list-item" data-atom-row="${Number(it.id)}">
      <div class="row between"><span class="badge">${esc(it.item_type || "fact")} · ${esc(it.status || "active")}</span><span class="muted">${esc(fmtTime(it.updated_at))} · 可信 ${pct(it.confidence)}% · 来源 ${(it.sources || []).length} · 版本 ${(it.revisions || []).length}</span></div>
      ${(it.sources || []).slice(0, 2).map((src) => `<div class="muted" style="margin-top:4px;">来源：${esc(SOURCE_LABEL[src.source_type] || src.source_type || "未知")} ${src.message_id ? "· 消息 #" + Number(src.message_id) : "· 手动记录"}</div>`).join("")}
      <textarea data-atom-content="${Number(it.id)}" rows="2" style="width:100%;margin-top:7px;">${esc(it.content || "")}</textarea>
      <div class="row" style="gap:8px;margin-top:7px;flex-wrap:wrap;">
        <label class="muted" style="font-size:11px;">生效时间 <input type="datetime-local" data-atom-from="${Number(it.id)}" value="${esc(localDateInput(it.valid_from))}" style="display:block;max-width:190px;"></label>
        <label class="muted" style="font-size:11px;">失效时间 <input type="datetime-local" data-atom-to="${Number(it.id)}" value="${esc(localDateInput(it.valid_to))}" style="display:block;max-width:190px;"></label>
      </div>
      ${(it.revisions || []).slice(0, 3).map((r) => `
        <div class="row between" style="gap:8px;margin-top:5px;">
          <span class="muted" style="font-size:11px;">历史 · ${esc(r.change_reason || "修改")} · ${esc(fmtTime(r.changed_at))}</span>
          <button class="btn sm" data-atom-rev-restore="${Number(r.id)}">恢复此版本</button>
        </div>`).join("")}
      <div class="row" style="gap:6px;margin-top:6px;">
        <button class="btn sm" data-atom-save="${Number(it.id)}">保存条目与有效期</button>
        ${it.status === "pending" || it.status === "conflict" ? `<button class="btn sm" data-atom-action="confirm" data-atom-id="${Number(it.id)}">确认</button>` : ""}
        <button class="btn sm" data-atom-action="${it.pinned ? "unpin" : "pin"}" data-atom-id="${Number(it.id)}">${it.pinned ? "取消固定" : "固定"}</button>
        <button class="btn sm" data-atom-action="${it.muted ? "unmute" : "mute"}" data-atom-id="${Number(it.id)}">${it.muted ? "取消静音" : "静音"}</button>
        <button class="btn sm" data-atom-action="${it.status === "archived" || it.status === "deleted" ? "restore" : "archive"}" data-atom-id="${Number(it.id)}">${it.status === "archived" || it.status === "deleted" ? "恢复" : "归档"}</button>
      </div>
    </div>`).join("") : "<div class='empty'>暂无原子条目（复杂旧主题会保留为兼容正文）</div>";
  atomBox.querySelectorAll("[data-atom-save]").forEach((b) => b.addEventListener("click", async () => {
    const id = Number(b.dataset.atomSave);
    const field = atomBox.querySelector(`[data-atom-content="${id}"]`);
    const from = atomBox.querySelector(`[data-atom-from="${id}"]`);
    const to = atomBox.querySelector(`[data-atom-to="${id}"]`);
    b.disabled = true;
    const res = await apiPost("memory_item_save", {
      owner: curOwner, item_id: id, content: field ? field.value : "", validity: true,
      valid_from: localDateToTs(from ? from.value : ""), valid_to: localDateToTs(to ? to.value : ""),
    });
    b.disabled = false;
    if (res && res.ok) {
      await openTopicModal(modalTopic.id);
      loadTopics();
      setMsg($("tmMsg"), "原子记忆已保存", true);
    } else {
      setMsg($("tmMsg"), "保存失败：" + ((res && res.error) || "未知错误"), false);
    }
  }));
  atomBox.querySelectorAll("[data-atom-rev-restore]").forEach((b) => {
    let armed = false;
    let resetTimer = null;
    const resetBtn = () => {
      armed = false;
      b.disabled = false;
      b.textContent = "恢复此版本";
      b.style.background = "";
      b.style.color = "";
    };
    b.addEventListener("click", async () => {
      if (!armed) {
        armed = true;
        b.textContent = "再点一次确认恢复";
        b.style.background = "var(--accent)";
        b.style.color = "#fff";
        clearTimeout(resetTimer);
        resetTimer = setTimeout(resetBtn, 5000);
        return;
      }
      clearTimeout(resetTimer);
      armed = false;
      b.disabled = true;
      b.textContent = "恢复中…";
      const res = await apiPost("memory_item_revision_restore", { owner: curOwner, revision_id: Number(b.dataset.atomRevRestore) });
      if (res && res.ok && res.changed) {
        setMsg($("tmMsg"), "原子记忆历史版本已恢复", true);
        await openTopicModal(modalTopic.id);
        loadTopics();
      } else {
        resetBtn();
        setMsg($("tmMsg"), (res && res.ok) ? "内容与历史版本一致，无需恢复" : ("恢复失败：" + ((res && res.error) || "未知错误")), false);
      }
    });
  });
  atomBox.querySelectorAll("[data-atom-action]").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    const res = await apiPost("memory_item_action", { owner: curOwner, item_id: Number(b.dataset.atomId), action: b.dataset.atomAction });
    if (res && res.ok) await openTopicModal(modalTopic.id);
    else setMsg($("tmMsg"), "操作失败：" + ((res && res.error) || "未知错误"), false);
    b.disabled = false;
  }));
  const sources = d.sources || [];
  const sourceCards = sources.length ? sources.map((s) => `
    <div class="src">
      <div class="row between"><span class="badge ${esc(s.source_type)}">${esc(SOURCE_LABEL[s.source_type] || s.source_type || "")}</span><span class="muted">${esc(fmtTime(s.created_at))}</span></div>
      ${s.excerpt ? `<div style="margin-top:5px;">「${esc(s.excerpt)}」</div>` : `<div class="muted" style="margin-top:5px;">${s.original_available === false ? "（原始聊天已不存在，仅保留来源记录）" : esc(s.detail || "（手动写入，无原始消息）")}</div>`}
    </div>`).join("") : "<div class='empty'>暂无来源记录</div>";
  const sourceContexts = (d.source_context || []).map((g) => `
    <div class="src" style="margin-top:8px;">
      <div class="row between"><b>原始消息 #${Number(g.message_id) || 0}</b><span class="muted">${esc(g.source_type || "来源")} · ${esc(fmtTime(g.created_at))}</span></div>
      ${(g.messages || []).map((m) => `<div class="muted" style="margin-top:4px;line-height:1.55;${m.is_source ? "color:var(--text);font-weight:600;" : ""}">${m.is_source ? "原文" : "上下文"} · ${esc(m.role_label || m.role || "消息")}：${esc(m.text || "")}</div>`).join("")}
    </div>`).join("");
  $("tmSources").innerHTML = sourceCards + (sourceContexts ? `<div class="muted" style="margin-top:12px;">原始对话前后文（只展示同一会话的相邻消息）</div>${sourceContexts}` : "");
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
  const summaries = d.summaries || [];
  const progress = d.message_fts || {};
  setMsg($("searchMsg"), `主题命中 ${topics.length} 条 · 情景摘要 ${summaries.length} 条 · 原始聊天 ${msgs.length} 条 · 全文索引 ${progress.complete ? "已完成" : `${progress.indexed_through || 0}/${progress.max_id || 0}`}`, true);
  const summaryBox = $("searchSummaries");
  if (summaryBox) summaryBox.innerHTML = summaries.length ? summaries.map((x) => `
    <div class="list-item"><div class="row between"><b>情景摘要</b><span class="muted">${esc(fmtTime(x.updated_at))} · ${pct(x.score)}%</span></div>
    <div class="muted" style="margin:3px 0;">会话 ${esc(x.conversation_id || "—")}</div><div style="line-height:1.6;">${esc(x.summary || "")}</div></div>`).join("") : "<div class='empty'>没有命中的情景摘要</div>";
  $("searchTopics").innerHTML = topics.length ? topics.map((t) => `
    <div class="list-item">
      <div class="row between"><b>${esc(t.topic_name)}</b><span class="badge active">相关度 ${pct(t.score)}%</span></div>
      <div class="muted" style="margin:3px 0;"><code>${esc(t.topic_key)}</code> · 重要度 ${pct(t.importance)}% · 可信度 ${pct(t.confidence)}%</div>
      <div class="muted" style="font-size:11px;margin:3px 0;">召回原因：${esc((t.reasons || []).join(" · ") || "未标注")} · 来源 ${Number(t.source_count) || 0} 条 · 证据质量 ${pct(t.evidence_quality)}%</div>
      <div style="line-height:1.6;">${esc(t.content || "")}</div>
      <div class="row" style="gap:8px;flex-wrap:wrap;margin-top:6px;">
        <a href="javascript:void(0)" data-open-search="${Number(t.topic_id || t.id)}" style="color:var(--accent);font-size:12px;">打开主题</a>
        ${t.feedback_id ? `<button class="btn sm" data-hit-feedback="${Number(t.feedback_id)}" data-feedback="useful">有帮助</button><button class="btn sm" data-hit-feedback="${Number(t.feedback_id)}" data-feedback="irrelevant">不相关</button><button class="btn sm" data-hit-feedback="${Number(t.feedback_id)}" data-feedback="corrected">已纠正</button>` : ""}
      </div>
    </div>`).join("") : "<div class='empty'>没有命中的主题记忆</div>";
  $("searchTopics").querySelectorAll("[data-open-search]").forEach((a) => a.addEventListener("click", () => openTopicModal(Number(a.dataset.openSearch))));
  $("searchTopics").querySelectorAll("[data-hit-feedback]").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    const res = await apiPost("memory_feedback", { owner: curOwner, feedback_id: Number(b.dataset.hitFeedback), feedback: b.dataset.feedback });
    if (res && res.ok && res.changed) { b.textContent = "已记录"; }
    else { b.disabled = false; setMsg($("searchMsg"), "反馈保存失败：" + ((res && res.error) || "该反馈可能已处理"), false); }
  }));
  $("searchMsgs").innerHTML = msgs.length ? msgs.map((m) => `
    <div class="list-item">
      <div class="row between"><span class="badge">${m.role === "user" ? "主人" : "助手"}</span><span class="muted">${esc(fmtTime(m.ts))} · 会话 ${esc(m.conversation_id || "—")}</span></div>
      <div style="margin-top:4px;line-height:1.6;">${esc(m.text || "")}</div>
    </div>`).join("") : "<div class='empty'>没有命中的原始聊天记录</div>";
}

// ---------------- Memory Cosmos：记忆星系画布 ----------------
async function loadGraph() {
  stopGalaxy();
  const hint = $("graphHint");
  if (hint) hint.textContent = "正在读取星域…";
  const d = await apiPost("memory_graph", { owner: curOwner });
  if (!d || !d.ok) {
    if (hint) hint.textContent = "星域读取失败：" + ((d && d.error) || "未知错误");
    $("graphEmpty").hidden = false;
    $("graphEmpty").innerHTML = `<b>暂时无法读取星域</b><span>${esc((d && d.error) || "请刷新后重试")}</span>`;
    return;
  }
  graphData = { nodes: d.nodes || [], edges: d.edges || [] };
  selNodeId = null;
  const nodes = graphData.nodes;
  const edges = graphData.edges;
  const dayNodes = nodes.filter((n) => n.kind === "day");
  const topicNodes = nodes.filter((n) => n.kind !== "day");
  $("graphNodeCount").textContent = topicNodes.length.toLocaleString();
  $("graphDayCount").textContent = dayNodes.length.toLocaleString();
  $("graphEdgeCount").textContent = edges.length.toLocaleString();
  $("graphClusterCount").textContent = galaxyComponents(topicNodes, edges.filter((e) => !String(e.target_memory_id).startsWith("day:"))).length.toLocaleString();
  $("graphEmpty").hidden = nodes.length > 0;
  $("graphHint").textContent = nodes.length ? "拖动旋转 · 滚轮缩放 · 点击星体" : "等待第一条长期记忆被整理成星体";
  $("graphSide").innerHTML = `<div class="graph-side-empty"><span class="side-orbit">✦</span><div class="eyebrow">STAR INSPECTOR</div><h3>选择一颗星</h3><p>点击星图中的主题星体。这里会显示它的记忆内容、来源可信度、更新时间，以及与它相连的其他主题。</p><div class="side-tip">从一颗星出发，沿真实关联继续探索。</div></div>`;
  renderGraph();
}

function hashFloat(value) {
  const s = String(value == null ? "" : value);
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619) >>> 0;
  return h / 4294967295;
}

function galaxyComponents(nodes, edges) {
  const ids = new Set(nodes.map((n) => String(n.id)));
  const parent = new Map(nodes.map((n) => [String(n.id), String(n.id)]));
  const find = (x) => {
    let p = parent.get(x);
    if (p == null) return x;
    while (p !== parent.get(p)) p = parent.get(p);
    let cur = x;
    while (parent.get(cur) !== p) { const next = parent.get(cur); parent.set(cur, p); cur = next; }
    return p;
  };
  (edges || []).forEach((e) => {
    const a = String(e.source_memory_id), b = String(e.target_memory_id);
    if (!ids.has(a) || !ids.has(b)) return;
    const ra = find(a), rb = find(b);
    if (ra !== rb) parent.set(rb, ra);
  });
  const groups = new Map();
  nodes.forEach((n) => {
    const root = find(String(n.id));
    if (!groups.has(root)) groups.set(root, []);
    groups.get(root).push(n);
  });
  return [...groups.values()].sort((a, b) => b.length - a.length || String(a[0]?.topic_key || "").localeCompare(String(b[0]?.topic_key || "")));
}

// 记忆星图 · 星夜宇宙
// 视觉借鉴 dsh-xingxi 的三维宝石星群思路：深空底、暖金核心、彩色玻璃珠星点、
// 三维球状星云与悬停聚焦；数据结构仍完全使用记忆心自己的主题 / 日星 / 真实关联。
// 星图配色随主题切换：新春朱霞红金 / 原版心忆手帐深空蓝紫。两套值都固定在 JS 里，
// 不依赖 CSS，画布换主题时直接重建调色即可，避免出现“界面切回粉白、星图还是红夜”的串色。
const GALAXY_THEMES = {
  newyear: {
    gem: [
      "#ffd166", "#f6b84a", "#ffe9a8", "#ffb347",
      "#ff7a59", "#e8503a", "#ffb199",
      "#d6202d", "#b3121f", "#ff8a8a",
      "#f06a8a", "#c9365a", "#ffc2cf",
      "#7fc8a9", "#3d8f73", "#c8e6c0",
    ],
    month: {
      1: "#e8503a", 2: "#f06a8a", 3: "#7fc8a9", 4: "#ffb347",
      5: "#ff7a59", 6: "#d6202d", 7: "#e8503a", 8: "#f06a8a",
      9: "#ffb347", 10: "#c9365a", 11: "#3d8f73", 12: "#b3121f",
    },
    monthFallback: "#e8503a",
    core: "#ffe3a2",
    dust: ["#ffd9a0", "#ff9b7a", "#ffc76b", "#ffe8bf"],
    bg: ["#3a0b14", "#26070e", "#170409", "#0c0205"],
    band: ["rgba(255,180,110,0)", "rgba(255,180,110,.03)", "rgba(255,224,170,.07)", "rgba(230,120,90,.03)", "rgba(255,180,110,0)"],
    clouds: [
      [0.16, 0.22, 0.48, "rgba(214, 60, 50, .125)", 1.75, 0.55],
      [0.82, 0.28, 0.40, "rgba(240, 170, 70, .085)", 1.55, 0.52],
      [0.77, 0.80, 0.46, "rgba(160, 40, 70, .095)", 1.72, 0.50],
      [0.22, 0.80, 0.40, "rgba(255, 130, 90, .07)", 1.65, 0.48],
    ],
    halo: ["rgba(255,240,202,.30)", "rgba(255,205,130,.17)", "rgba(230,120,80,.05)", "rgba(120,20,30,0)"],
    dayEdge: "rgba(255, 206, 128, .8)",
  },
  pink: {
    gem: [
      "#74aaff", "#4f8df0", "#9ed2ff", "#42b8ff",
      "#33d6ba", "#1aa89c", "#8fe8d3",
      "#a681ff", "#7d5de8", "#cbb2ff",
      "#ff8a58", "#e85f42", "#ffc36e",
      "#f265a4", "#d94586", "#ffa8c9",
      "#b5d64b", "#89a72e", "#dcef91",
    ],
    month: {
      1: "#6da8ff", 2: "#3bcbaa", 3: "#b6d95c", 4: "#ffd166",
      5: "#ff9466", 6: "#f36788", 7: "#dc74cf", 8: "#a98aff",
      9: "#7584ff", 10: "#58cbe4", 11: "#2fae9f", 12: "#e06086",
    },
    monthFallback: "#52cfe8",
    core: "#ffe3a2",
    dust: ["#a9c8ff", "#8fe0dc", "#d8b8ff", "#ffe0ac"],
    bg: ["#101b34", "#0a1327", "#060b18", "#03050c"],
    band: ["rgba(96,136,230,0)", "rgba(96,136,230,.025)", "rgba(180,202,255,.07)", "rgba(100,170,210,.025)", "rgba(96,136,230,0)"],
    clouds: [
      [0.16, 0.22, 0.48, "rgba(72, 110, 226, .125)", 1.75, 0.55],
      [0.82, 0.28, 0.40, "rgba(56, 176, 178, .075)", 1.55, 0.52],
      [0.77, 0.80, 0.46, "rgba(124, 92, 224, .095)", 1.72, 0.50],
      [0.22, 0.80, 0.40, "rgba(224, 96, 152, .055)", 1.65, 0.48],
    ],
    halo: ["rgba(255,240,202,.30)", "rgba(255,215,150,.17)", "rgba(166,142,255,.048)", "rgba(56,98,190,0)"],
    dayEdge: "rgba(138, 180, 255, .8)",
  },
};

function galaxySpec() {
  const theme = document.documentElement.getAttribute("data-pmb-theme");
  return GALAXY_THEMES[theme === "pink" ? "pink" : "newyear"];
}

function galaxyAlpha(hex, alpha) {
  const m = /^#([0-9a-f]{6})$/i.exec(String(hex || ""));
  if (!m) return `rgba(190, 212, 255, ${alpha})`;
  const v = parseInt(m[1], 16);
  return `rgba(${(v >> 16) & 255}, ${(v >> 8) & 255}, ${v & 255}, ${alpha})`;
}

function galaxyHashIndex(text, mod) {
  let h = 2166136261;
  const key = String(text || "");
  for (let i = 0; i < key.length; i++) h = Math.imul(h ^ key.charCodeAt(i), 16777619) >>> 0;
  return h % mod;
}

function galaxyStarColor(node) {
  const spec = galaxySpec();
  if (node && node.isCore) return spec.core;
  if (node && node.kind === "day") {
    const month = Number(String(node.date || "").slice(5, 7));
    return spec.month[month] || spec.monthFallback;
  }
  const key = String(node.topic_key || node.id || "");
  return spec.gem[galaxyHashIndex(key, spec.gem.length)];
}

const galaxySpriteCache = new Map();
function galaxySprite(color) {
  if (galaxySpriteCache.has(color)) return galaxySpriteCache.get(color);
  const cv = document.createElement("canvas");
  cv.width = 64; cv.height = 64;
  const c = cv.getContext("2d");
  const grad = c.createRadialGradient(32, 32, 0, 32, 32, 32);
  grad.addColorStop(0, galaxyAlpha(color, 1));
  grad.addColorStop(0.055, galaxyAlpha(color, 0.98));
  grad.addColorStop(0.16, galaxyAlpha(color, 0.78));
  grad.addColorStop(0.38, galaxyAlpha(color, 0.32));
  grad.addColorStop(0.68, galaxyAlpha(color, 0.085));
  grad.addColorStop(1, galaxyAlpha(color, 0));
  c.fillStyle = grad;
  c.fillRect(0, 0, 64, 64);
  c.globalCompositeOperation = "screen";
  const core = c.createRadialGradient(32, 32, 0, 32, 32, 7);
  core.addColorStop(0, "rgba(255,255,255,.88)");
  core.addColorStop(0.28, "rgba(255,255,255,.36)");
  core.addColorStop(1, "rgba(255,255,255,0)");
  c.fillStyle = core;
  c.beginPath(); c.arc(32, 32, 7, 0, Math.PI * 2); c.fill();
  galaxySpriteCache.set(color, cv);
  return cv;
}

// 日期轴：按 updated_at 把星体映射到 0..1，越新的星越亮。
function galaxyRecency(updatedAt) {
  const oldest = galaxyTimeRange.min, newest = galaxyTimeRange.max;
  const ts = Number(updatedAt) || 0;
  if (!ts || !newest || newest <= oldest) return 0.55;
  return Math.max(0, Math.min(1, (ts - oldest) / (newest - oldest)));
}

// 每颗星用稳定随机方向排布，保留球形的随机朝向，不因重绘乱跳。
function galaxySphereVector(seedText) {
  let h = 2166136261;
  for (let i = 0; i < seedText.length; i++) h = Math.imul(h ^ seedText.charCodeAt(i), 16777619) >>> 0;
  const rand = () => {
    h = (h + 0x6d2b79f5) >>> 0;
    let t = Math.imul(h ^ (h >>> 15), 1 | h);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const y = rand() * 2 - 1;
  const angle = rand() * Math.PI * 2;
  const radius = Math.sqrt(Math.max(0, 1 - y * y));
  return { x: radius * Math.cos(angle), y, z: radius * Math.sin(angle) };
}

let galaxyTimeRange = { min: 0, max: 0 };

function galaxyNodeScore(n, degree) {
  const importance = Math.max(0, Math.min(1, Number(n.importance) || 0.45));
  return importance * 3 + Math.min(6, degree || 0) * 0.35 + galaxyRecency(n.updated_at) * 0.9;
}

function createGalaxyLayout() {
  const nodes = graphData.nodes || [];
  const edges = graphData.edges || [];
  const degree = new Map(nodes.map((n) => [String(n.id), 0]));
  edges.forEach((e) => {
    const a = String(e.source_memory_id), b = String(e.target_memory_id);
    if (degree.has(a)) degree.set(a, degree.get(a) + 1);
    if (degree.has(b)) degree.set(b, degree.get(b) + 1);
  });
  const times = nodes.map((n) => Number(n.updated_at) || 0).filter((t) => t > 0).sort((a, b) => a - b);
  galaxyTimeRange = { min: times[0] || 0, max: times[times.length - 1] || 0 };

  const topicNodes = nodes.filter((n) => n.kind !== "day");
  const dayNodes = nodes.filter((n) => n.kind === "day")
    .sort((a, b) => String(b.date || "").localeCompare(String(a.date || "")));
  const topicGroups = galaxyComponents(topicNodes, edges.filter((e) => !String(e.target_memory_id).startsWith("day:")));
  const result = new Map();
  const sortedTopics = [...topicNodes].sort((a, b) => galaxyNodeScore(b, degree.get(String(b.id))) - galaxyNodeScore(a, degree.get(String(a.id))));
  const coreNode = sortedTopics[0] || null;
  const coreId = coreNode ? String(coreNode.id) : "";

  // 中心核心星：最高重要度 + 关联度的主题，暖白金色，成为整片星域的视觉锚点。
  if (coreNode) {
    const imp = Math.max(0, Math.min(1, Number(coreNode.importance) || 0.55));
    result.set(coreId, {
      node: coreNode,
      x: 0, y: 0, z: 0,
      degree: degree.get(coreId) || 0,
      cluster: 0,
      color: "#ffe3a2",
      size: 36 + imp * 14,
      isCore: true,
      seed: hashFloat(coreId + "core"),
      recency: galaxyRecency(coreNode.updated_at),
      phase: hashFloat(coreId + "phase") * Math.PI * 2,
    });
  }

  // 主题星：按重要度 / 新鲜度向外铺开，随机球面方向形成自然星团。
  const others = sortedTopics.slice(1);
  others.forEach((n, idx) => {
    const t = others.length <= 1 ? 0.35 : idx / Math.max(1, others.length - 1);
    const radius = 0.30 + Math.cbrt(t) * 0.36;
    const dir = galaxySphereVector("memory-topic-" + String(n.topic_key || n.id) + "-" + idx);
    const imp = Math.max(0, Math.min(1, Number(n.importance) || 0.45));
    const deg = degree.get(String(n.id)) || 0;
    result.set(String(n.id), {
      node: n,
      x: dir.x * radius,
      y: dir.y * radius * 0.98,
      z: dir.z * radius,
      degree: deg,
      cluster: topicGroups.findIndex((g) => g.some((x) => String(x.id) === String(n.id))),
      color: galaxyStarColor(n),
      size: 17 + imp * 12 + Math.min(8, deg * 1.6),
      seed: hashFloat(String(n.id) + "star"),
      recency: galaxyRecency(n.updated_at),
      phase: hashFloat(String(n.id) + "phase") * Math.PI * 2,
    });
  });

  // 日星：落在最外层的球壳上，像围绕记忆核心的遥远星群，颜色按月份区分。
  if (dayNodes.length) {
    const golden = Math.PI * (3 - Math.sqrt(5));
    dayNodes.forEach((n, di) => {
      const count = dayNodes.length;
      const y = count === 1 ? 0 : 1 - (di + 0.5) * 2 / count;
      const ring = Math.sqrt(Math.max(0, 1 - y * y));
      const angle = di * golden * 1.35 + hashFloat(String(n.date || n.id) + "angle");
      const radius = 0.83 + (hashFloat(String(n.id) + "shell") - 0.5) * 0.11;
      const messages = Math.max(1, Number(n.message_count) || Number(n.source_count) || 1);
      result.set(String(n.id), {
        node: n,
        x: Math.cos(angle) * ring * radius,
        y: y * radius,
        z: Math.sin(angle) * ring * radius,
        degree: edges.filter((e) => String(e.target_memory_id) === String(n.id)).length,
        cluster: 0,
        color: galaxyStarColor(n),
        size: 8.5 + Math.min(6.5, Math.log2(messages + 1) * 2.1),
        seed: hashFloat(String(n.id) + "day"),
        recency: 0.58,
        phase: hashFloat(String(n.id) + "day-phase") * Math.PI * 2,
        isDay: true,
      });
    });
  }

  // 记忆碎星：每颗主题星周围的彩色宝石微粒。没有足够数据时也保证画面是丰盈的星域。
  const microStars = [];
  const gemPalette = galaxySpec().gem;
  const addMicro = (parent, count, spread, sizeBase) => {
    const p = result.get(parent);
    if (!p) return;
    for (let i = 0; i < count; i++) {
      const dir = galaxySphereVector("micro-" + parent + "-" + i);
      const distance = 0.018 + Math.cbrt(hashFloat("micro-d-" + parent + "-" + i)) * spread;
      const color = gemPalette[(galaxyHashIndex(parent + "-" + i, gemPalette.length) + i * 5 + 3) % gemPalette.length];
      microStars.push({
        x: p.x + dir.x * distance,
        y: p.y + dir.y * distance * 0.98,
        z: p.z + dir.z * distance,
        size: sizeBase + hashFloat("micro-s-" + parent + "-" + i) * 5.2,
        color,
        alpha: 0.50 + hashFloat("micro-a-" + parent + "-" + i) * 0.46,
        phase: hashFloat("micro-p-" + parent + "-" + i) * Math.PI * 2,
        parentId: parent,
      });
    }
  };
  sortedTopics.forEach((n) => {
    const p = result.get(String(n.id));
    if (!p) return;
    const imp = Math.max(0, Math.min(1, Number(n.importance) || 0.45));
    const count = p.isCore ? 16 : Math.max(4, Math.round(4 + imp * 5 + Math.min(6, p.degree * 0.7)));
    addMicro(String(n.id), count, p.isCore ? 0.16 : 0.115, p.isCore ? 6.0 : 5.4);
  });
  dayNodes.forEach((n) => addMicro(String(n.id), 1 + (hashFloat(String(n.id) + "mic") > 0.55 ? 1 : 0), 0.045, 3.8));

  // 环境碎星：在没有真实节点的小角落也铺满星尘，让整个星域有体积感。
  const targetMicro = Math.max(260, Math.min(460, 260 + topicNodes.length * 6));
  const ambientCount = Math.max(0, targetMicro - microStars.length);
  for (let i = 0; i < ambientCount; i++) {
    const dir = galaxySphereVector("ambient-star-" + i);
    const radius = 0.11 + Math.cbrt(hashFloat("ambient-r-" + i)) * 0.77;
    microStars.push({
      x: dir.x * radius,
      y: dir.y * radius * 0.98,
      z: dir.z * radius,
      size: 4.4 + hashFloat("ambient-s-" + i) * 5.0,
      color: gemPalette[galaxyHashIndex("ambient-c-" + i, gemPalette.length)],
      alpha: 0.42 + hashFloat("ambient-a-" + i) * 0.48,
      phase: hashFloat("ambient-p-" + i) * Math.PI * 2,
      parentId: null,
    });
  }

  const groups = topicGroups.concat(dayNodes.length ? [dayNodes] : []);
  return { stars: [...result.values()], microStars, coreId, groups, topicGroups };
}

function renderGraph() {
  const canvas = $("graphCanvas");
  if (!canvas) return;
  const layout = createGalaxyLayout();
  if (!galaxyState) {
    galaxyState = {
      canvas, ctx: canvas.getContext("2d"), stars: layout.stars, groups: layout.groups,
      quat: galaxyInitialQuat(), spin: { x: 0, y: 0, z: 0 }, zoom: 1, showEdges: true, query: "", hoverId: null, microStars: layout.microStars, coreId: layout.coreId,
      timeCutoff: 100,
      selectedId: selNodeId, drag: null, pointers: new Map(), raf: 0, observer: null,
      dpr: 1, width: 1, height: 1, particles: null, pinch: null, reduced: window.matchMedia?.("(prefers-reduced-motion: reduce)").matches || false,
      lastDraw: 0, needsDraw: true,
    };
    bindGalaxyCanvas(galaxyState);
  } else {
    galaxyState.stars = layout.stars;
    galaxyState.microStars = layout.microStars;
    galaxyState.coreId = layout.coreId;
    galaxyState.groups = layout.groups;
    galaxyState.selectedId = selNodeId;
    galaxyState.needsDraw = true;
  }
  if (galaxyState.raf) cancelAnimationFrame(galaxyState.raf);
  resizeGalaxy();
  galaxyState.raf = requestAnimationFrame(drawGalaxy);
}

// 切换主题时重建星图调色：星体颜色在布局阶段就已写入，必须重建才能整体变色。
function refreshGalaxyTheme() {
  if (!graphData || !galaxyState) return;
  const pageOn = document.getElementById("page-graph")?.classList.contains("on");
  if (!pageOn) { stopGalaxy(); galaxyState = null; return; }
  const keep = {
    quat: galaxyState.quat, zoom: galaxyState.zoom, showEdges: galaxyState.showEdges,
    timeCutoff: galaxyState.timeCutoff, selectedId: galaxyState.selectedId, hoverId: galaxyState.hoverId,
  };
  stopGalaxy();
  galaxyState = null;
  renderGraph();
  if (!galaxyState) return;
  galaxyState.quat = keep.quat || galaxyState.quat;
  galaxyState.zoom = keep.zoom || 1;
  galaxyState.showEdges = keep.showEdges !== false;
  galaxyState.timeCutoff = keep.timeCutoff ?? 100;
  galaxyState.selectedId = keep.selectedId || null;
  galaxyState.hoverId = keep.hoverId || null;
  galaxyState.needsDraw = true;
}

function bindGalaxyCanvas(g) {
  const canvas = g.canvas;
  g.particles = Array.from({ length: 300 }, (_, i) => {
    const bright = i < 14;
    return {
      u: hashFloat("dust-x-" + i), v: hashFloat("dust-y-" + i),
      radius: bright ? 0.7 + hashFloat("dust-r-" + i) * 0.8 : 0.35 + hashFloat("dust-r-" + i) * 0.6,
      alpha: bright ? 0.22 + hashFloat("dust-a-" + i) * 0.22 : 0.04 + Math.pow(hashFloat("dust-a-" + i), 2) * 0.16,
      bright,
      phase: hashFloat("dust-p-" + i) * Math.PI * 2,
      colorIndex: i % 4,
    };
  });
  const pointerPos = (e) => {
    const r = canvas.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };
  canvas.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    const p = pointerPos(e);
    g.pointers.set(e.pointerId, p);
    if (g.pointers.size === 1) {
      g.spin = { x: 0, y: 0, z: 0 };
      g.drag = { x: p.x, y: p.y, moved: false, lastX: p.x, lastY: p.y, vec: galaxyArcballVector(p.x, p.y, g), lastT: performance.now() };
    }
    if (g.pointers.size === 2) {
      const pts = [...g.pointers.values()];
      g.pinch = { distance: Math.max(1, Math.hypot(pts[0].x-pts[1].x, pts[0].y-pts[1].y)), zoom: g.zoom };
      g.drag = null;
      g.spin = { x: 0, y: 0, z: 0 };
    }
    canvas.setPointerCapture?.(e.pointerId);
    canvas.classList.add("dragging");
  });
  canvas.addEventListener("pointermove", (e) => {
    const p = pointerPos(e);
    if (g.pointers.has(e.pointerId)) g.pointers.set(e.pointerId, p);
    if (g.pointers.size >= 2 && g.pinch) {
      const pts = [...g.pointers.values()];
      const distance = Math.max(1, Math.hypot(pts[0].x-pts[1].x, pts[0].y-pts[1].y));
      g.zoom = Math.max(.55, Math.min(3.2, g.pinch.zoom * distance / g.pinch.distance));
      g.needsDraw = true;
      return;
    }
    if (g.drag && g.pointers.size === 1) {
      if (Math.abs(p.x - g.drag.x) + Math.abs(p.y - g.drag.y) > 5) g.drag.moved = true;
      const cur = galaxyArcballVector(p.x, p.y, g);
      if (g.drag.moved) {
        // 轨迹球：拖动方向的切向轴 + 两向量夹角，让球可以朝任意方向自由翻滚
        const prev = g.drag.vec;
        const dot = Math.max(-1, Math.min(1, prev.x * cur.x + prev.y * cur.y + prev.z * cur.z));
        let ax = prev.y * cur.z - prev.z * cur.y;
        let ay = prev.z * cur.x - prev.x * cur.z;
        let az = prev.x * cur.y - prev.y * cur.x;
        const sin = Math.hypot(ax, ay, az);
        const angle = Math.atan2(sin, dot);
        if (sin > 1e-6 && angle > 1e-5) {
          ax /= sin; ay /= sin; az /= sin;
          g.quat = galaxyQuatNormalize(galaxyQuatMultiply(galaxyQuatFromAxisAngle(ax, ay, az, angle), g.quat));
          const now = performance.now();
          const dt = Math.max(8, Math.min(64, now - g.drag.lastT));
          const speed = Math.min(0.008, angle / dt);
          g.spin = { x: ax * speed, y: ay * speed, z: az * speed };
          g.drag.lastT = now;
        }
      }
      g.drag.vec = cur;
      g.drag.lastX = p.x; g.drag.lastY = p.y;
      g.needsDraw = true;
      return;
    }
    if (e.pointerType === "mouse" || e.pointerType === "pen") {
      const hit = hitGalaxyStar(p.x, p.y);
      g.hoverId = hit ? String(hit.node.id) : null;
      const tip = $("graphTooltip");
      if (hit) {
        tip.hidden = false;
        tip.style.left = Math.min(g.width - 220, Math.max(10, p.x + 14)) + "px";
        tip.style.top = Math.min(g.height - 60, Math.max(66, p.y - 8)) + "px";
        tip.innerHTML = hit.node.kind === "day"
          ? `<b>${esc(hit.node.date)}</b><span>${Number(hit.node.message_count || 0)} 条原始聊天 · ${hit.degree} 个关联主题</span>`
          : `<b>${esc(hit.node.name || hit.node.topic_key)}</b><span>重要度 ${pct(hit.node.importance)}% · ${hit.degree} 条关联</span>`;
      } else tip.hidden = true;
      g.needsDraw = true;
    }
  });
  const finish = (e) => {
    const p = pointerPos(e);
    const wasDrag = g.drag && g.drag.moved;
    const start = g.drag;
    g.pointers.delete(e.pointerId);
    if (g.pointers.size < 2) g.pinch = null;
    if (g.pointers.size === 0) {
      if (wasDrag && start && performance.now() - (start.lastT || 0) > 180) g.spin = { x: 0, y: 0, z: 0 };
      g.drag = null;
      canvas.classList.remove("dragging");
      if (!wasDrag && start) {
        const hit = hitGalaxyStar(p.x, p.y);
        if (hit) selectGraphNode(hit.node.id);
      }
    }
    g.needsDraw = true;
  };
  canvas.addEventListener("pointerup", finish);
  canvas.addEventListener("pointercancel", finish);
  canvas.addEventListener("pointerleave", () => {
    if (!g.drag) { g.hoverId = null; $("graphTooltip").hidden = true; g.needsDraw = true; }
  });
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    g.zoom = Math.max(0.55, Math.min(3.2, g.zoom * (e.deltaY < 0 ? 1.12 : 0.89)));
    g.needsDraw = true;
  }, { passive: false });
  g.observer = new ResizeObserver(resizeGalaxy);
  g.observer.observe(canvas.parentElement);
}

function resizeGalaxy() {
  const g = galaxyState;
  if (!g || !g.canvas || !g.ctx) return;
  const rect = g.canvas.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  g.width = Math.max(1, rect.width); g.height = Math.max(1, rect.height); g.dpr = dpr;
  g.canvas.width = Math.round(g.width * dpr); g.canvas.height = Math.round(g.height * dpr);
  g.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.needsDraw = true;
}

function galaxyViewportFit() {
  const g = galaxyState;
  if (!g) return 1;
  return Math.min(g.width * 0.50, g.height * 0.50);
}

function galaxyQuatFromAxisAngle(ax, ay, az, angle) {
  const len = Math.hypot(ax, ay, az);
  if (!len || !angle) return { x: 0, y: 0, z: 0, w: 1 };
  const s = Math.sin(angle / 2) / len;
  return { x: ax * s, y: ay * s, z: az * s, w: Math.cos(angle / 2) };
}
function galaxyQuatMultiply(a, b) {
  return {
    x: a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
    y: a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
    z: a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w,
    w: a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z,
  };
}
function galaxyQuatNormalize(q) {
  const len = Math.hypot(q.x, q.y, q.z, q.w);
  if (!len || !Number.isFinite(len)) return { x: 0, y: 0, z: 0, w: 1 };
  return { x: q.x / len, y: q.y / len, z: q.z / len, w: q.w / len };
}
function galaxyInitialQuat() {
  const qYaw = galaxyQuatFromAxisAngle(0, 1, 0, 0.42);
  const qPitch = galaxyQuatFromAxisAngle(1, 0, 0, -0.45);
  return galaxyQuatNormalize(galaxyQuatMultiply(qPitch, qYaw));
}
function galaxyArcballVector(px, py, g) {
  const radius = Math.max(1, Math.min(g.width, g.height) * 0.46);
  let x = (px - g.width / 2) / radius;
  let y = (py - g.height / 2) / radius;
  const d = Math.hypot(x, y);
  if (d > 0.96) { x *= 0.96 / d; y *= 0.96 / d; }
  // 朝向观察者的一侧为 -z（投影中 +z 才表示远离镜头）
  return { x, y, z: -Math.sqrt(Math.max(0, 1 - x * x - y * y)) };
}
function projectGalaxyPoint(x, y, z) {
  const g = galaxyState;
  const q = g.quat || { x: 0, y: 0, z: 0, w: 1 };
  // v' = q * v * q⁻¹；相机坐标与屏幕同向（x 右、y 下），因此任意姿态都能直接投影
  const tx = 2 * (q.y * z - q.z * y);
  const ty = 2 * (q.z * x - q.x * z);
  const tz = 2 * (q.x * y - q.y * x);
  const x1 = x + q.w * tx + (q.y * tz - q.z * ty);
  const y2 = y + q.w * ty + (q.z * tx - q.x * tz);
  const z2 = z + q.w * tz + (q.x * ty - q.y * tx);
  const focal = 4.6;
  const perspective = focal / (focal + z2);
  const scale = galaxyViewportFit() * g.zoom * perspective;
  return {
    x: g.width / 2 + x1 * scale,
    y: g.height / 2 + y2 * scale,
    z: z2, scale, perspective,
  };
}

function projectGalaxyStar(star) {
  return projectGalaxyPoint(star.x, star.y, star.z);
}

function hitGalaxyStar(x, y) {
  const g = galaxyState;
  if (!g) return null;
  let best = null, bestD = 20;
  g.stars.forEach((s) => {
    const p = projectGalaxyStar(s);
    const d = Math.hypot(x - p.x, y - p.y);
    const reach = Math.max(bestD, Math.min(26, s.size * p.perspective * 0.42 + 11));
    if (d < reach && (!best || d < best.distance)) best = { ...s, screen: p, distance: d };
  });
  return best;
}

function galaxyRoundRect(c, x, y, w, h, r) {
  const rr = Math.min(r, w / 2, h / 2);
  c.beginPath();
  c.moveTo(x + rr, y);
  c.arcTo(x + w, y, x + w, y + h, rr);
  c.arcTo(x + w, y + h, x, y + h, rr);
  c.arcTo(x, y + h, x, y, rr);
  c.arcTo(x, y, x + w, y, rr);
  c.closePath();
}

function drawGalaxy() {
  const g = galaxyState;
  if (!g || !g.ctx) return;
  if (!document.getElementById("page-graph")?.classList.contains("on")) {
    g.raf = 0;
    return;
  }
  if (document.hidden) {
    // 页面不可见时挂起重绘，回到前台再继续，避免后台空转占 CPU（小机器更明显）。
    g.raf = requestAnimationFrame(drawGalaxy);
    g.lastDraw = 0;
    return;
  }
  const now = performance.now();
  const dtMs = g.lastDraw ? Math.max(1, Math.min(50, now - g.lastDraw)) : 16.667;
  g.lastDraw = now;
  const dragging = g.drag && g.pointers && g.pointers.size === 1;
  if (!dragging && !g.reduced) {
    const spinMag = Math.hypot(g.spin.x, g.spin.y, g.spin.z);
    if (spinMag > 0.00001) {
      // 松手惯性：沿拖拽留下的角速度继续转，再自然衰减，像真正转动一颗球
      const angle = spinMag * dtMs;
      const dq = galaxyQuatFromAxisAngle(g.spin.x / spinMag, g.spin.y / spinMag, g.spin.z / spinMag, angle);
      g.quat = galaxyQuatNormalize(galaxyQuatMultiply(dq, g.quat));
      const decay = Math.exp(-dtMs / 220);
      g.spin = { x: g.spin.x * decay, y: g.spin.y * decay, z: g.spin.z * decay };
      if (Math.hypot(g.spin.x, g.spin.y, g.spin.z) < 0.00002) g.spin = { x: 0, y: 0, z: 0 };
      g.needsDraw = true;
    } else if (!g.hoverId) {
      // 静止时绕屏幕竖轴缓慢自转，保持“星球的立体感”
      const dq = galaxyQuatFromAxisAngle(0, 1, 0, 0.00012 * (dtMs / 16.667));
      g.quat = galaxyQuatNormalize(galaxyQuatMultiply(dq, g.quat));
      g.needsDraw = true;
    }
  }
  const c = g.ctx, w = g.width, h = g.height;
  const unit = Math.min(w, h);
  const time = now / 1000;
  c.clearRect(0, 0, w, h);

  // 底色随主题：新春为朱霞酒红夜空，心忆手帐回到深空蓝黑穹顶。
  const spec = galaxySpec();
  const bg = c.createRadialGradient(w * 0.5, h * 0.48, 0, w * 0.5, h * 0.48, Math.max(w, h) * 0.78);
  bg.addColorStop(0, spec.bg[0]);
  bg.addColorStop(0.38, spec.bg[1]);
  bg.addColorStop(0.72, spec.bg[2]);
  bg.addColorStop(1, spec.bg[3]);
  c.fillStyle = bg;
  c.fillRect(0, 0, w, h);

  // 极淡的银河带，斜贯整个视口。
  c.save();
  c.translate(w / 2, h / 2);
  c.rotate(-0.35);
  const band = c.createLinearGradient(0, -h * 0.30, 0, h * 0.30);
  band.addColorStop(0, spec.band[0]);
  band.addColorStop(0.30, spec.band[1]);
  band.addColorStop(0.50, spec.band[2]);
  band.addColorStop(0.70, spec.band[3]);
  band.addColorStop(1, spec.band[4]);
  c.fillStyle = band;
  c.fillRect(-w, -h, w * 2, h * 2);
  c.restore();

  // 低对比度星云：蓝 / 青 / 紫 / 玫瑰四团，拉成长椭圆漫反射光带。
  c.save();
  c.globalCompositeOperation = "screen";
  const clouds = spec.clouds;
  clouds.forEach(([u, v, rad, color, sx, sy], i) => {
    const driftX = g.reduced ? 0 : Math.sin(time * 0.035 + i * 1.4) * 6;
    const driftY = g.reduced ? 0 : Math.cos(time * 0.03 + i * 1.1) * 5;
    c.save();
    c.translate(w * u + driftX, h * v + driftY);
    c.rotate(-0.35 + i * 0.12);
    c.scale(sx, sy);
    const r = rad * unit;
    const grad = c.createRadialGradient(0, 0, 0, 0, 0, r);
    grad.addColorStop(0, color);
    grad.addColorStop(0.55, color.replace(/[\d.]+\)$/, "0.025)"));
    grad.addColorStop(1, "rgba(0,0,0,0)");
    c.fillStyle = grad;
    c.beginPath(); c.arc(0, 0, r, 0, Math.PI * 2); c.fill();
    c.restore();
  });
  c.restore();

  // 背景尘：稀疏、低亮，只负责把深空撑出距离感。
  c.save();
  g.particles.forEach((p, i) => {
    const dustX = (g.quat.y + g.quat.z * 0.4) * 0.04;
    const dustY = (g.quat.x + g.quat.y * 0.4) * 0.04;
    const px = (((p.u + dustX + (g.reduced ? 0 : time * 0.0010)) % 1) + 1) % 1 * w;
    const py = (((p.v + dustY + (g.reduced ? 0 : time * 0.0008)) % 1) + 1) % 1 * h;
    const pulse = g.reduced ? 1 : 0.7 + 0.3 * Math.sin(time * (0.22 + (i % 9) * 0.02) + p.phase);
    c.globalAlpha = p.alpha * pulse;
    c.fillStyle = spec.dust[p.colorIndex % spec.dust.length];
    if (p.bright) {
      c.beginPath(); c.arc(px, py, p.radius * (0.75 + 0.3 * pulse), 0, Math.PI * 2); c.fill();
    } else {
      const s = p.radius * (0.9 + 0.25 * pulse);
      c.fillRect(px, py, s, s);
    }
  });
  c.restore();

  // 投影所有星体（真实主题星 / 日星 / 记忆碎星）。
  const projectedStars = g.stars.map((s) => ({ ...s, screen: projectGalaxyStar(s) }));
  const projectedMicros = (g.microStars || []).map((m) => ({ ...m, screen: projectGalaxyStar(m) }));
  const coreStar = g.coreId ? projectedStars.find((s) => String(s.node.id) === String(g.coreId)) : null;
  const corePoint = coreStar ? coreStar.screen : projectGalaxyPoint(0, 0, 0);

  // 暖白核心光晕：像记忆最初的那束光。
  const corePulse = g.reduced ? 1 : 0.96 + 0.04 * Math.sin(time * 0.55);
  const coreR = Math.max(94, Math.min(w, h) * 0.38) * corePulse * (0.92 + g.zoom * 0.08);
  const halo = c.createRadialGradient(corePoint.x, corePoint.y, 0, corePoint.x, corePoint.y, coreR);
  halo.addColorStop(0, spec.halo[0]);
  halo.addColorStop(0.20, spec.halo[1]);
  halo.addColorStop(0.52, spec.halo[2]);
  halo.addColorStop(1, spec.halo[3]);
  c.save();
  c.globalCompositeOperation = "screen";
  c.fillStyle = halo;
  c.beginPath(); c.arc(corePoint.x, corePoint.y, coreR, 0, Math.PI * 2); c.fill();
  c.restore();

  const focusId = g.selectedId || g.hoverId;
  let focusNeighbors = null;
  if (focusId) {
    focusNeighbors = new Set([String(focusId)]);
    (graphData.edges || []).forEach((e) => {
      if (String(e.source_memory_id) === String(focusId)) focusNeighbors.add(String(e.target_memory_id));
      if (String(e.target_memory_id) === String(focusId)) focusNeighbors.add(String(e.source_memory_id));
    });
  }
  const query = String(g.query || "").trim().toLocaleLowerCase();
  const matches = (s) => !query || (String(s.node.name || "") + " " + String(s.node.topic_key || "") + " " + String(s.node.date || "")).toLocaleLowerCase().includes(query);
  const cutoff = galaxyCutoffTime();

  // 真实关联线：星点之间真正的记忆关系。默认很轻，聚焦时被点亮。
  if (g.showEdges) {
    c.save();
    c.globalCompositeOperation = "screen";
    c.lineCap = "round";
    (graphData.edges || []).forEach((e, idx) => {
      const a = projectedStars.find((s) => String(s.node.id) === String(e.source_memory_id));
      const b = projectedStars.find((s) => String(s.node.id) === String(e.target_memory_id));
      if (!a || !b) return;
      const isDayEdge = String(e.target_memory_id).startsWith("day:") || String(e.source_memory_id).startsWith("day:");
      const focused = focusNeighbors && focusNeighbors.has(String(a.node.id)) && focusNeighbors.has(String(b.node.id));
      const conf = Math.max(.15, Math.min(1, Number(e.confidence) || .3));
      if (isDayEdge) {
        c.save();
        c.setLineDash([2, 5]);
        c.globalAlpha = focusNeighbors ? (focused ? .55 : .04) : .13;
        c.strokeStyle = spec.dayEdge;
        c.lineWidth = focused ? 1.0 : .65;
        c.beginPath(); c.moveTo(a.screen.x, a.screen.y); c.lineTo(b.screen.x, b.screen.y); c.stroke();
        c.restore();
        return;
      }
      const grad = c.createLinearGradient(a.screen.x, a.screen.y, b.screen.x, b.screen.y);
      grad.addColorStop(0, galaxyAlpha(a.color, focused ? .9 : .5));
      grad.addColorStop(1, galaxyAlpha(b.color, focused ? .9 : .5));
      c.save();
      c.globalAlpha = focusNeighbors ? (focused ? .8 : .055) : (.18 + conf * .22);
      c.strokeStyle = grad;
      c.lineWidth = focused ? 1.45 : .7;
      if (focused) { c.shadowColor = a.color; c.shadowBlur = 8; }
      c.beginPath(); c.moveTo(a.screen.x, a.screen.y); c.lineTo(b.screen.x, b.screen.y); c.stroke();
      c.shadowBlur = 0;
      if (focused && !g.reduced) {
        const t = ((time * 0.16) + idx * 0.19) % 1;
        c.globalAlpha = Math.sin(t * Math.PI) * .85;
        c.fillStyle = "#fff8ea";
        c.beginPath(); c.arc(a.screen.x + (b.screen.x - a.screen.x) * t, a.screen.y + (b.screen.y - a.screen.y) * t, 1.35, 0, Math.PI * 2); c.fill();
      }
      c.restore();
    });
    c.restore();
  }

  // 把所有星点按深度排序，远的先画；碎星跟着整体一起旋转，形成真正的球状星云。
  const drawables = [];
  projectedStars.forEach((s) => drawables.push({ ...s, type: "star" }));
  projectedMicros.forEach((m) => drawables.push({ ...m, type: "micro" }));
  // 核心星最后画，保持全场最亮。
  drawables.sort((a, b) => (a.isCore ? 1 : 0) - (b.isCore ? 1 : 0) || b.screen.z - a.screen.z);

  drawables.forEach((item) => {
    const p = item.screen;
    if (item.type === "micro") {
      const parentFocused = focusNeighbors && item.parentId && focusNeighbors.has(String(item.parentId));
      let alpha = item.alpha * (0.72 + 0.28 * Math.sin(time * (0.35 + (item.size % 3) * 0.05) + item.phase));
      if (query) alpha *= 0.12;
      if (focusNeighbors) alpha *= parentFocused ? 0.95 : 0.18;
      if (cutoff !== null) alpha *= .45;
      if (alpha <= 0.015) return;
      const size = Math.max(2, item.size * (0.82 + 0.25 * g.zoom) * p.perspective);
      c.globalAlpha = Math.min(1, alpha);
      c.drawImage(galaxySprite(item.color), p.x - size / 2, p.y - size / 2, size, size);
      return;
    }
    const id = String(item.node.id);
    const selected = id === String(g.selectedId), hovered = id === String(g.hoverId);
    const focused = !focusNeighbors || focusNeighbors.has(id);
    const searched = matches(item);
    const beyond = cutoff !== null && Number(item.node.updated_at || 0) > cutoff;
    const recency = Number.isFinite(item.recency) ? item.recency : 0.55;
    const pulse = g.reduced ? 1 : 0.96 + 0.04 * Math.sin(time * (0.42 + (item.seed % 5) * 0.025) * 2 + item.phase);
    let dim = (0.68 + recency * 0.32) * pulse;
    if (beyond) dim = 0.045;
    else if (query && !searched) dim = 0.10;
    else if (focusNeighbors && !focused) dim = 0.22;
    if (item.isCore) dim = Math.max(dim, 0.92);
    let size = item.size * (0.86 + 0.26 * g.zoom) * p.perspective;
    if (selected) size *= 1.45;
    else if (hovered) size *= 1.25;
    if (item.isDay) size *= 0.9;

    // 悬停 / 选中时的一圈柔光，平时保持干净。
    if (selected || hovered) {
      c.save();
      c.globalCompositeOperation = "screen";
      c.globalAlpha = dim * (selected ? .42 : .26);
      const gr = size * 0.72;
      const glow = c.createRadialGradient(p.x, p.y, 0, p.x, p.y, gr);
      glow.addColorStop(0, galaxyAlpha(item.color, .72));
      glow.addColorStop(0.45, galaxyAlpha(item.color, .22));
      glow.addColorStop(1, galaxyAlpha(item.color, 0));
      c.fillStyle = glow;
      c.beginPath(); c.arc(p.x, p.y, gr, 0, Math.PI * 2); c.fill();
      c.restore();
    }

    c.globalAlpha = Math.min(1, dim);
    c.drawImage(galaxySprite(item.color), p.x - size / 2, p.y - size / 2, size, size);

    // 核心星的独立暖白核光，像星图的心脏。
    if (item.isCore) {
      c.save();
      c.globalCompositeOperation = "screen";
      c.globalAlpha = 0.82 * pulse;
      const ringR = Math.max(9, size * 0.26);
      const ring = c.createRadialGradient(p.x, p.y, 0, p.x, p.y, ringR);
      ring.addColorStop(0, "rgba(255,252,235,.95)");
      ring.addColorStop(0.36, "rgba(255,231,171,.48)");
      ring.addColorStop(1, "rgba(255,198,108,0)");
      c.fillStyle = ring;
      c.beginPath(); c.arc(p.x, p.y, ringR, 0, Math.PI * 2); c.fill();
      c.restore();
    }
  });
  c.globalAlpha = 1;

  // 焦点星环：安静的一圈颜色和一圈珍珠白，不像靶心那么重。
  const ringStar = projectedStars.find((s) => String(s.node.id) === String(focusId));
  if (ringStar) {
    const p = ringStar.screen;
    const size = ringStar.size * (0.86 + 0.26 * g.zoom) * p.perspective;
    const ringR = Math.max(9, size * 0.31);
    c.save();
    c.strokeStyle = galaxyAlpha(ringStar.color, .9);
    c.lineWidth = 1.05;
    c.beginPath(); c.arc(p.x, p.y, ringR, 0, Math.PI * 2); c.stroke();
    c.strokeStyle = "rgba(225,236,255,.28)";
    c.lineWidth = .65;
    c.beginPath(); c.arc(p.x, p.y, ringR + 3, 0, Math.PI * 2); c.stroke();
    c.restore();
  }

  // 没有匹配结果时的提示，保持原来的搜索体验。
  if (query && !projectedStars.some(matches)) {
    c.save();
    c.fillStyle = "rgba(192, 210, 245, .88)";
    c.font = "12px Inter, system-ui, sans-serif";
    c.textAlign = "center";
    c.fillText("没有找到匹配的主题星体", w / 2, h * 0.90);
    c.restore();
  }

  g.raf = requestAnimationFrame(drawGalaxy);
}

function galaxyTimeBounds() {
  const times = (graphData.nodes || []).map((n) => Number(n.updated_at) || 0).filter((t) => t > 0).sort((a, b) => a - b);
  return { min: times[0] || 0, max: times[times.length - 1] || 0 };
}

function galaxyCutoffTime() {
  const g = galaxyState;
  if (!g || g.timeCutoff >= 100) return null;
  const bounds = galaxyTimeBounds();
  if (!bounds.max || bounds.max <= bounds.min) return null;
  return bounds.min + (bounds.max - bounds.min) * (g.timeCutoff / 100);
}

function updateTimeBarLabel() {
  const g = galaxyState;
  const el = $("graphTimeValue");
  if (!el || !g) return;
  if (g.timeCutoff >= 100) { el.textContent = "全部"; return; }
  const bounds = galaxyTimeBounds();
  const cutoff = galaxyCutoffTime();
  if (!cutoff) { el.textContent = "全部"; return; }
  const d = new Date(cutoff * 1000);
  const fmt = (x) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, "0")}-${String(x.getDate()).padStart(2, "0")}`;
  el.textContent = `${fmt(new Date(bounds.min * 1000))} ~ ${fmt(d)}`;
}

function galaxyZoom(factor) {
  if (!galaxyState) return;
  galaxyState.zoom = Math.max(.55, Math.min(3.2, galaxyState.zoom * factor));
  galaxyState.needsDraw = true;
}
function galaxyReset() {
  if (!galaxyState) return;
  galaxyState.quat = galaxyInitialQuat(); galaxyState.spin = { x: 0, y: 0, z: 0 }; galaxyState.zoom = 1;
  galaxyState.selectedId = null; galaxyState.hoverId = null; selNodeId = null;
  $("graphTooltip").hidden = true;
  $("graphSearch").value = ""; galaxyState.query = "";
  $("graphSide").innerHTML = `<div class="graph-side-empty"><span class="side-orbit">✦</span><div class="eyebrow">STAR INSPECTOR</div><h3>选择一颗星</h3><p>点击星图中的主题星体。这里会显示它的记忆内容、来源可信度、更新时间，以及与它相连的其他主题。</p><div class="side-tip">从一颗星出发，沿真实关联继续探索。</div></div>`;
  galaxyState.needsDraw = true;
}
function stopGalaxy() {
  if (!galaxyState) return;
  if (galaxyState.raf) cancelAnimationFrame(galaxyState.raf);
  galaxyState.raf = 0;
}

function selectGraphNode(id) {
  selNodeId = id;
  if (galaxyState) { galaxyState.selectedId = String(id); galaxyState.needsDraw = true; }
  const n = (graphData.nodes || []).find((x) => String(x.id) === String(id));
  if (n && n.kind === "day") { renderDayStarDetail(n); return; }
  if (!n) return;
  const rel = (graphData.edges || []).filter((e) => String(e.source_memory_id) === String(id) || String(e.target_memory_id) === String(id));
  const relHtml = rel.length ? rel.map((e) => {
    const otherId = String(e.source_memory_id) === String(id) ? e.target_memory_id : e.source_memory_id;
    const other = String(e.source_memory_id) === String(id) ? (e.target_name || e.target_key || ("#" + e.target_memory_id)) : (e.source_name || e.source_key || ("#" + e.source_memory_id));
    return `<div class="list-item"><a href="javascript:void(0)" data-gnode="${Number(otherId)}">${esc(other)}</a><span class="muted"> · ${esc(e.relation_type || "相关")} · 可信 ${pct(e.confidence)}%</span></div>`;
  }).join("") : "<div class='muted'>这颗星目前还没有已记录的关联。</div>";
  $("graphSide").innerHTML = `
    <div class="graph-node-hero"><div class="node-kicker">STAR RECORD / ${String(n.id).padStart(4,"0")}</div><h3>${esc(n.name || n.topic_key)}</h3><code>${esc(n.topic_key)}</code></div>
    <div class="graph-node-stats">
      <div class="graph-node-stat"><b>${pct(n.importance)}%</b><span>重要度</span></div>
      <div class="graph-node-stat"><b>${pct(n.confidence)}%</b><span>可信度</span></div>
      <div class="graph-node-stat"><b>${n.source_count || 0}</b><span>来源记录</span></div>
      <div class="graph-node-stat"><b>${rel.length}</b><span>真实关联</span></div>
    </div>
    <div class="graph-node-relations"><div class="eyebrow" style="margin:7px 0 4px">CONNECTED MEMORY</div>${relHtml}<div class="list-item"><span class="muted">最近更新</span><br><b>${esc(fmtTime(n.updated_at))}</b></div></div>
    <button class="btn primary graph-node-open" id="graphOpenTopic" type="button">打开完整记忆档案　→</button>`;
  $("graphSide").querySelectorAll("[data-gnode]").forEach((a) => a.addEventListener("click", () => selectGraphNode(Number(a.dataset.gnode))));
  $("graphOpenTopic").addEventListener("click", () => openTopicModal(id));
}

function renderDayStarDetail(n) {
  const rel = (graphData.edges || []).filter((e) => String(e.target_memory_id) === String(n.id));
  const relHtml = rel.length ? rel.map((e) => {
    const topic = (graphData.nodes || []).find((x) => Number(x.id) === Number(e.source_memory_id));
    const label = topic ? (topic.name || topic.topic_key) : ("#" + e.source_memory_id);
    return `<div class="list-item"><a href="javascript:void(0)" data-gnode="${Number(e.source_memory_id)}">${esc(label)}</a><span class="muted"> · 当天来源 · 可信 ${pct(e.confidence)}%</span></div>`;
  }).join("") : "<div class='muted'>这一天还没有被整理成主题记忆，原始聊天仍保留在记忆库中。</div>";
  $("graphSide").innerHTML = `
    <div class="graph-node-hero"><div class="node-kicker">DAY RECORD / ${esc(n.date)}</div><h3>${esc(n.date)}</h3><code>原始聊天日星</code></div>
    <div class="graph-node-stats">
      <div class="graph-node-stat"><b>${Number(n.message_count || 0)}</b><span>当天消息</span></div>
      <div class="graph-node-stat"><b>${Number(n.user_count || 0)}</b><span>主人发言</span></div>
      <div class="graph-node-stat"><b>${Number(n.assistant_count || 0)}</b><span>角色回复</span></div>
      <div class="graph-node-stat"><b>${rel.length}</b><span>关联主题</span></div>
    </div>
    <div class="graph-node-relations"><div class="eyebrow" style="margin:7px 0 4px">SOURCE MEMORY</div>${relHtml}
      <div class="list-item"><span class="muted">这一天在「探索」里可按日期搜索原文</span></div></div>
    <button class="btn primary graph-node-open" id="graphOpenDaySearch" type="button">去探索里查这一天　→</button>`;
  $("graphSide").querySelectorAll("[data-gnode]").forEach((a) => a.addEventListener("click", () => selectGraphNode(Number(a.dataset.gnode))));
  $("graphOpenDaySearch").addEventListener("click", () => {
    switchPage("search");
    $("searchQ").value = n.date || "";
    doSearch();
  });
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
  settingsSchema.__embeddingProviders = d.embedding_providers || [];
  renderSettingsHome();
}

function renderSettingsHome() {
  settingsCategory = "";
  $("settingsHome").style.display = "grid";
  $("settingsDetail").style.display = "none";
  $("settingsForm").style.display = "";
  $("settingsSavebar").style.display = "";
  $("settingsMobilePanel").style.display = "none";
  if ($("themePanel")) $("themePanel").style.display = "none";
  const countEl = $("settingsCount");
  if (countEl) countEl.textContent = `${SETTINGS_GROUPS.length} 个配置与记忆分区`;
  $("settingsCategories").innerHTML = SETTINGS_GROUPS.map((g, index) => {
    const kindClass = g.kind === "mobile" ? " setting-category-mobile" : (g.kind === "theme" ? " setting-category-theme" : "");
    const metaText = g.kind === "mobile" ? "记忆管理入口" : (g.kind === "theme" ? "外观主题入口" : g.keys.length + " 项配置");
    return `
    <button type="button" class="setting-category${kindClass}" data-setting-cat="${esc(g.id)}">
      <span class="setting-cat-icon" aria-hidden="true">${settingIcon(g.icon)}</span>
      <span class="setting-cat-text"><b>${esc(g.title)}</b><small>${esc(g.desc)}</small><span class="setting-cat-count">${metaText} · ${String(index + 1).padStart(2,"0")}</span></span>
      <span class="setting-cat-arrow" aria-hidden="true">↗</span>
    </button>`;
  }).join("");
  $("settingsCategories").querySelectorAll("[data-setting-cat]").forEach((btn) => {
    btn.addEventListener("click", () => openSettingsCategory(btn.dataset.settingCat));
  });
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function settingIcon(name) {
  const icons = {
    settings:"⚙", "message-circle-heart":"♡", search:"⌕", database:"▤",
    layers:"▱", brain:"✧", sparkles:"✦", "book-open":"▤", "flask-conical":"⚗", heart:"♡", palette:"◐"
  };
  return icons[name] || "✦";
}

function openSettingsCategory(id) {
  const group = SETTINGS_GROUPS.find((g) => g.id === id);
  if (!group) return;
  settingsCategory = id;
  $("settingsHome").style.display = "none";
  $("settingsDetail").style.display = "block";
  $("settingsCategoryTitle").textContent = group.title;
  $("settingsCategoryDesc").textContent = group.desc;
  setMsg($("settingsMsg"), "", true);
  const isMobile = group.kind === "mobile";
  const isTheme = group.kind === "theme";
  $("settingsForm").style.display = (isMobile || isTheme) ? "none" : "";
  $("settingsMobilePanel").style.display = isMobile ? "block" : "none";
  if ($("themePanel")) $("themePanel").style.display = isTheme ? "block" : "none";
  $("settingsSavebar").style.display = (isMobile || isTheme) ? "none" : "";
  if (isMobile) {
    loadMobilePage();
    window.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }
  if (isTheme) {
    syncThemePicker();
    window.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }
  renderSettings(group);
  window.scrollTo({ top: 0, behavior: "smooth" });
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
    } else if (key === "memory_embedding_provider_id") {
      const providers = [...new Set([...(settingsSchema.__embeddingProviders || []), ...(value ? [String(value)] : [])])];
      control = `<select data-sk="${esc(key)}">
        <option value="">（未选择：使用 FTS5 本地检索）</option>
        ${providers.map((provider) => `<option value="${esc(provider)}" ${String(value || "") === String(provider) ? "selected" : ""}>${esc(provider)}</option>`).join("")}
      </select>`;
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
    } else if (["self_wake_words", "custom_keywords", "coexist_yield_markers"].includes(key)) {
      control = `<textarea data-sk="${esc(key)}" rows="4">${esc(value || "")}</textarea>`;
    } else if (key === "mobile_chat_token") {
      control = `<input type="password" data-sk="${esc(key)}" autocomplete="new-password" value="${esc(value == null ? "" : value)}"/>`;
    } else {
      control = `<input type="text" data-sk="${esc(key)}" value="${esc(value == null ? "" : value)}"/>`;
    }
    fields.push(`<div class="field setting-field"><label>${esc(label)}</label>${control}${hint ? `<div class="muted setting-hint">${esc(hint)}</div>` : ""}</div>`);
  });

  let directUrl = "";
  const directNotice = (() => {
    if (group.id !== "mobile_chat") return "";
    const host = window.location.hostname || "AstrBot主机IP";
    const port = Number(settingsCache.mobile_chat_direct_port || 8790);
    directUrl = `http://${host}:${port}`;
    return `<div class="setting-form-section"><div class="setting-switch notice-card notice-info" style="min-height:0;align-items:flex-start;gap:12px">
        <div class="txt" style="flex:1"><b>内置直连网关 · 同局域网不用 Gateway</b><span style="display:block;margin-top:5px;line-height:1.7">需先到 AstrBot 后台「机器人」页手动添加并启用「心意连」平台适配器，再显式开启上方的「心意连总开关」和本网关（默认关闭；插件不会改写宿主配置）。开启后网关只监听本机内网地址，手机和 AstrBot 在同一局域网时，MemoryChat App 的网关地址填 <b>${esc(directUrl)}</b>（以日志/状态显示的实际内网监听地址为准），令牌填上面的「心意连访问令牌」即可，不需要公网、隧道或外部 Gateway。修改端口或开关后点下方保存即可立即生效。</span>
        <button class="btn sm" id="btnCopyDirectGateway" type="button" style="margin-top:8px">复制直连地址</button></div>
      </div></div>`;
  })();
  const notice = group.id === "mobile_chat"
    ? `${directNotice}<div class="setting-form-section"><div class="setting-switch notice-card notice-warm" style="min-height:0;align-items:flex-start;gap:12px">
        <div class="txt" style="flex:1"><b>温馨提示 · 测试阶段</b><span style="display:block;margin-top:5px;line-height:1.7">「心意连」手机端联动功能目前正在测试中，可能与后续版本存在差异。等后续稳定版本发布并完善后，再作为正式功能提供；期间如遇连接不稳定或需重新配置，属正常现象。</span></div>
        <span style="font-size:20px;line-height:1" aria-hidden="true">✦</span>
      </div></div>`
    : group.id === "coexist"
    ? `<div class="setting-form-section"><div class="setting-switch notice-card notice-info" style="min-height:0;align-items:flex-start;gap:12px">
        <div class="txt" style="flex:1"><b>心意共存 · 怎么让</b><span style="display:block;margin-top:5px;line-height:1.7">当从绫、MemoryCompanion、记忆日记等插件本轮已把记忆带进请求时，记忆心按这里的档位主动让一步：<b>减量</b>＝主题记忆与关键词历史字数各减半；<b>让位</b>＝本轮跳过这两路，只留上下文快照与明确记住的事实；<b>关闭</b>＝各按各的。只影响本轮注入，记录、整理、WebUI、心意连与自我唤醒照常；卸掉别家后自动恢复全量。检测的是下方标记是否出现在本轮请求里，带「没有检索到记忆」的空包不算。</span></div>
        <span style="font-size:20px;line-height:1" aria-hidden="true">✦</span>
      </div></div>`
    : "";
  box.innerHTML = `${notice}
    ${bools.length ? `<div class="setting-form-section"><div class="eyebrow">TOGGLES & PERMISSIONS</div><div class="setting-switches">${bools.join("")}</div></div>` : ""}
    ${fields.length ? `<div class="setting-form-section"><div class="eyebrow">VALUES & STRATEGY</div><div class="set-grid setting-fields">${fields.join("")}</div></div>` : ""}`;
  const copyDirectBtn = $("btnCopyDirectGateway");
  if (copyDirectBtn) {
    copyDirectBtn.addEventListener("click", async () => {
      const ok = await copyToClipboard(directUrl);
      copyDirectBtn.textContent = ok ? "已复制：" + directUrl : "复制失败，请手动填写 " + directUrl;
    });
  }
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

function setupStickyTopbar() {
  const bar = document.querySelector(".stage > .topbar");
  if (!bar) return;
  let raf = 0;
  const sync = () => {
    raf = 0;
    bar.classList.toggle("is-stuck", (window.scrollY || document.documentElement.scrollTop || 0) > 4);
  };
  const schedule = () => {
    if (!raf) raf = requestAnimationFrame(sync);
  };
  sync();
  window.addEventListener("scroll", schedule, { passive: true });
  window.addEventListener("resize", schedule, { passive: true });
}

// ---------------- 心意主题（本地保存，不改插件配置） ----------------
const UI_THEMES = {
  newyear: { label: "新春红金", color: "#8e0d1b" },
  pink: { label: "心忆手帐", color: "#fff6fb" },
};
const THEME_STORAGE_KEY = "pmb_ui_theme";
// 后端已保存的主题：与当前值一致时不再重复 POST，避免每次切换都写盘。
let lastSavedTheme = null;

// 主卡文案随主题切换：新春主题用祝福语，原版心忆手帐恢复原有文案。
const MAST_COPY = {
  newyear: { title: "记忆心，<br><em>祝您新年快乐！</em>", sub: "你的美好记忆与回忆，由我保存！" },
  pink: {
    title: "重要的事情，<br><em>值得被好好记住。</em>",
    sub: "将日常对话沉淀为主题记忆，让偏好、经历、关系和计划彼此连接。每一条记忆都有来源，每一次变化都有记录。",
  },
};

function syncMastCopy(theme) {
  const copy = MAST_COPY[theme] || MAST_COPY.newyear;
  const title = $("mastTitle");
  const sub = $("mastSub");
  if (title && title.dataset.theme !== theme) {
    title.innerHTML = copy.title;
    title.dataset.theme = theme;
  }
  if (sub && sub.dataset.theme !== theme) {
    sub.textContent = copy.sub;
    sub.dataset.theme = theme;
  }
}

function normalizeUiTheme(name) {
  return name === "pink" ? "pink" : "newyear";
}

function currentUiTheme() {
  return normalizeUiTheme(document.documentElement.getAttribute("data-pmb-theme"));
}

function syncThemePicker() {
  const theme = currentUiTheme();
  document.querySelectorAll("[data-theme-option]").forEach((btn) => {
    const on = btn.dataset.themeOption === theme;
    btn.classList.toggle("on", on);
    btn.setAttribute("aria-checked", String(on));
  });
  const cur = $("themeCurrent");
  if (cur) cur.textContent = `当前：${UI_THEMES[theme].label}`;
}

function applyUiTheme(name, persist) {
  const theme = normalizeUiTheme(name);
  const changed = document.documentElement.getAttribute("data-pmb-theme") !== theme;
  document.documentElement.setAttribute("data-pmb-theme", theme);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", UI_THEMES[theme].color);
  if (changed) { try { localStorage.setItem(THEME_STORAGE_KEY, theme); } catch (e) {} }
  if (persist !== false && theme !== lastSavedTheme) {
    apiPost("ui_theme", { theme }).then((d) => {
      if (d && d.ok) lastSavedTheme = theme;
      else console.warn("界面主题保存失败：", d && d.error);
    }).catch((e) => console.warn("界面主题保存失败：", e));
  }
  syncMastCopy(theme);
  refreshGalaxyTheme();
  syncThemePicker();
}

async function loadUiThemeFromServer() {
  if (!bridge) return;
  try {
    const d = await bridge.apiGet("ui_theme");
    if (d && d.ok && (d.theme === "newyear" || d.theme === "pink")) {
      lastSavedTheme = d.theme;
      applyUiTheme(d.theme, false);
    }
  } catch (e) {}
}

function initThemePicker() {
  const buttons = document.querySelectorAll("[data-theme-option]");
  buttons.forEach((btn) => {
    btn.addEventListener("click", () => applyUiTheme(btn.dataset.themeOption, true));
  });
  syncThemePicker();
}

setupStickyTopbar();
initThemePicker();
init();