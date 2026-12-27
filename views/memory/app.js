// 记忆心 v1.6.34 · MEMORY COSMOS 记忆心前端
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
let galaxyState = null;
let modalTopic = null;
let modalMode = "view";
let mobileData = { users: [], total_memories: 0 };
let mobileUser = "";

const SOURCE_LABEL = { explicit: "主人明确表达", observed: "多次聊天观察到", inferred: "模型推断（待确认）" };
const STATUS_LABEL = { active: "生效中", archived: "已归档", deleted: "已删除" };
const CHANGED_BY_LABEL = { extractor: "后台整理", user: "手动编辑", model: "模型整理", model_tool: "模型工具", plugin: "插件" };
const PAGE_LABELS = { overview: "总览", topics: "主题记忆", search: "搜索", graph: "关系图", history: "版本历史", mobile: "手机端记忆", settings: "设置" };

function updateWorkspaceMeta() {
  const page = $("workspacePageName");
  const owner = $("workspaceOwner");
  if (page) page.textContent = PAGE_LABELS[curPage] || "记忆心";
  const ownerWrap = document.querySelector(".top-actions .owner-wrap");
  if (ownerWrap) ownerWrap.style.display = curPage === "mobile" ? "none" : "";
  if (owner) {
    const selected = $("ownerSel")?.selectedOptions?.[0];
    owner.textContent = curOwner ? (selected?.textContent || shortOwner(curOwner)) : "等待选择用户";
    owner.title = curOwner || "尚未选择记忆用户";
  }
}

const SETTINGS_GROUPS = [
  { id:"general", title:"基础设置", desc:"插件总开关与推荐配置档位；推荐配置档位始终放在第一项。", icon:"settings", keys:["config_preset","enabled"] },
  { id:"history", title:"历史检索", desc:"本地聊天搜索策略、关键词、召回数量和注入预算。", icon:"search", keys:["search_mode","keyword_model_id","keyword_model_timeout","keyword_cache_ttl","custom_keywords","max_entries","max_chars","max_chars_per_entry","min_keyword_len","recent_skip_count"] },
  { id:"storage", title:"数据管理", desc:"本地聊天数据库、历史导入、缓存与保留上限。", icon:"database", keys:["local_history_enabled","local_history_max","local_cache_ttl","import_text_only","max_conversations","max_cache_chars_per_user"] },
  { id:"context", title:"上下文管理", desc:"跨重启上下文快照、自适应召回与事实记忆注入。", icon:"layers", keys:["context_snapshot_enabled","context_snapshot_rounds","context_snapshot_chars","adaptive_recall_enabled","near_decay_rate","fact_max_items"] },
  { id:"memory", title:"长期记忆", desc:"候选采集、记忆读写权限以及冲突处理方式。", icon:"brain", keys:["memory_center_enabled","memory_extract_enabled","memory_organize_enabled","memory_conflict_mode","memory_tools_read_enabled","memory_tools_write_enabled","memory_tool_delete_enabled"] },
  { id:"fact_evolution", title:"事实演变与有效期", desc:"明确事实更新、有效时间范围、替代关系和历史恢复。", icon:"git-branch", keys:["memory_fact_update_auto"] },
  { id:"organize", title:"自动整理", desc:"后台候选整理、将长主题拆为独立原子事实与整理模型。", icon:"sparkles", keys:["memory_organize_batch","memory_organize_min_candidates","memory_organize_interval_min","memory_candidates_max","memory_model_id","memory_model_timeout","memory_auto_split_enabled","memory_auto_split_min_chars","memory_auto_split_interval_min"] },
  { id:"lifecycle", title:"记忆生命周期", desc:"增量原始聊天索引、精确重复事实合并。只合并完全相同的事实，保留来源和版本。", icon:"refresh-cw", keys:["memory_lifecycle_enabled","memory_message_fts_batch"] },
  { id:"episodic", title:"情景记忆", desc:"跨轮滚动会话摘要。原始聊天仍完整保留，摘要仅作检索线索。", icon:"history", keys:["memory_session_summary_enabled","memory_session_summary_min_messages"] },
  { id:"injection", title:"记忆注入", desc:"控制每轮召回多少条记忆，以及注入长度与相关度。", icon:"book-open", keys:["memory_inject_enabled","memory_inject_top_k","memory_inject_max_chars","memory_min_score"] },
  { id:"semantic", title:"语义与关联检索", desc:"可选 Embedding、时间线索、多跳关联、证据排序和原始来源回溯。", icon:"brain", keys:["memory_semantic_enabled","memory_embedding_provider_id","memory_semantic_timeout","memory_semantic_backfill_batch","memory_relation_recall_enabled","memory_relation_limit","memory_relation_max_depth","memory_rerank_enabled","memory_source_context_enabled","memory_source_context_radius","memory_source_context_limit","memory_time_aware_enabled","memory_semantic_candidate_limit","memory_embedding_cache_size"] },
  { id:"feedback", title:"反馈与评测", desc:"记录命中反馈，支持标记有帮助、不相关或已纠正。检索回归集与性能基准由离线测试运行。", icon:"message-square-heart", keys:["memory_retrieval_feedback_enabled","memory_retrieval_debug"] },
  { id:"mobile_chat", title:"心意连", desc:"手机端联动、内置直连网关与访问令牌配置。", icon:"smartphone", keys:["mobile_chat_enabled","mobile_chat_token","mobile_chat_sender_name","mobile_chat_timeout","mobile_chat_direct_enabled","mobile_chat_direct_port"] },
  { id:"self_wake", title:"自我唤醒", desc:"主动联系目标、唤醒方式、免打扰时段与模型权限。", icon:"message-circle-heart", keys:["self_wake_enabled","self_wake_mode","self_wake_interval_min","self_wake_idle_min","self_wake_force_send","self_wake_words","self_wake_tools_enabled","self_wake_model_id","self_wake_umo","self_wake_quiet_hours","self_wake_max_chars","self_wake_timeout","self_wake_detail"] },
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
  bindEvents();
  await loadOwners();
  await reloadPage();
}

function bindEvents() {
  $("navTabs").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => switchPage(b.dataset.p)));
  document.querySelectorAll("[data-page-shortcut]").forEach((b) => b.addEventListener("click", () => switchPage(b.dataset.pageShortcut)));
  $("ownerSel").addEventListener("change", async () => { curOwner = $("ownerSel").value; updateWorkspaceMeta(); await reloadPage(); });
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
  $("mobileQ").addEventListener("input", () => { clearTimeout(mobileQTimer); mobileQTimer = setTimeout(() => { if (curPage === "mobile") loadMobilePage(); }, 220); });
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
  const d = await apiGet("memory_owners");
  const sel = $("ownerSel");
  if (!d || !d.ok) {
    sel.innerHTML = "<option value=''>（加载失败）</option>";
    setMsg($("globalMsg"), "加载用户列表失败：" + ((d && d.error) || "未知错误"), false);
    updateWorkspaceMeta();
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
    updateWorkspaceMeta();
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
  if (p === "mobile" && $("globalMsg")) setMsg($("globalMsg"), "", true);
  updateWorkspaceMeta();
  reloadPage();
}
async function reloadPage() {
  if (curPage === "mobile") return loadMobilePage();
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

// 宝石色盘：玫瑰粉、柔和兰紫、珍珠白与浅莓色。
// 色相按主题 key 稳定展开，同时保持整张星图与记忆心 LOGO 的品牌色一致。
const GALAXY_GEM_PALETTE = [
  "#ffffff", "#daa8dd", "#ffffff",
  "#d08abe", "#e8d9e4", "#df6cc0",
  "#ffffff", "#c783d8", "#ffffff",
  "#ffffff", "#d689a6", "#ffffff",
  "#edb7cb", "#c56187", "#ffffff",
  "#ca6f92", "#be839a", "#e481a7",
];

const GALAXY_MONTH_COLORS = {
  1: "#ffffff", 2: "#cc71b4", 3: "#d4789b", 4: "#ffffff",
  5: "#ffffff", 6: "#efbed1", 7: "#d86cc6", 8: "#ffffff",
  9: "#ecbdf0", 10: "#d384d8", 11: "#cfa7c4", 12: "#c75d86",
};

function galaxyStarColor(node) {
  if (node && node.kind === "day") {
    const month = Number(String(node.date || "").slice(5, 7));
    return GALAXY_MONTH_COLORS[month] || "#c463aa";
  }
  const key = String(node.topic_key || node.id || "");
  let h = 2166136261;
  for (let i = 0; i < key.length; i++) h = Math.imul(h ^ key.charCodeAt(i), 16777619) >>> 0;
  return GALAXY_GEM_PALETTE[h % GALAXY_GEM_PALETTE.length];
}

// 日期轴：按 updated_at 把星体映射到 0..1，越新的星越亮（老星只是变暗，不消失）。
function galaxyRecency(updatedAt) {
  const now = Date.now() / 1000;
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
    .sort((a, b) => String(a.date || "").localeCompare(String(b.date || "")));
  const topicGroups = galaxyComponents(topicNodes, edges.filter((e) => !String(e.target_memory_id).startsWith("day:")));
  const result = new Map();
  const golden = Math.PI * (3 - Math.sqrt(5));
  topicGroups.forEach((group, gi) => {
    // Connected components form real star clusters; isolated topics remain visible as lone stars.
    const outerR = topicGroups.length <= 1 ? 0 : 0.08 + Math.sqrt((gi + 0.5) / topicGroups.length) * 0.38;
    const outerA = gi * golden + hashFloat(group[0]?.topic_key) * 0.7;
    const cx = Math.cos(outerA) * outerR;
    const cz = Math.sin(outerA) * outerR * 0.72;
    group.forEach((n, ni) => {
      const vec = n.topic_key || n.id ? galaxySphereVector(String(n.topic_key || n.id)) : { x: 0, y: 0, z: 0 };
      const a = ni * golden + hashFloat(n.topic_key || n.id) * 1.8;
      const local = group.length === 1 ? 0 : Math.min(0.44, 0.10 + Math.sqrt(ni + 0.4) * 0.09);
      const importance = Math.max(0, Math.min(1, Number(n.importance) || 0.45));
      const recency = galaxyRecency(n.updated_at);
      result.set(String(n.id), {
        node: n,
        x: cx + Math.cos(a) * local + vec.x * 0.012,
        y: (hashFloat(String(n.id) + "y") - 0.5) * (0.07 + (group.length > 3 ? 0.075 : 0.035)) + vec.y * 0.012,
        z: cz + Math.sin(a) * local + vec.z * 0.012,
        degree: degree.get(String(n.id)) || 0,
        cluster: gi,
        color: galaxyStarColor(n),
        size: 2.5 + importance * 3.5 + Math.min(4, (degree.get(String(n.id)) || 0) * 0.8),
        seed: hashFloat(String(n.id) + "star"),
        recency,
      });
    });
  });

  // 星历：日星沿外圈时间环排布，越近的日期越靠前；月份色相区分。
  if (dayNodes.length) {
    const ring = 0.62 + Math.min(0.16, dayNodes.length * 0.004);
    dayNodes.forEach((n, di) => {
      const t = dayNodes.length === 1 ? 0.5 : di / (dayNodes.length - 1);
      const angle = -Math.PI * 0.95 + t * Math.PI * 1.9;
      const wobble = (hashFloat(String(n.id) + "y") - 0.5) * 0.10;
      const count = Math.max(1, Number(n.message_count) || Number(n.source_count) || 1);
      result.set(String(n.id), {
        node: n,
        x: Math.cos(angle) * ring,
        y: wobble,
        z: Math.sin(angle) * ring,
        degree: edges.filter((e) => String(e.target_memory_id) === String(n.id)).length,
        cluster: topicGroups.length,
        color: galaxyStarColor(n),
        size: 2.2 + Math.min(3.2, Math.log2(count + 1) * 0.9),
        seed: hashFloat(String(n.id) + "day"),
        recency: 0.6,
        isDay: true,
      });
    });
  }
  const groups = topicGroups.concat(dayNodes.length ? [dayNodes] : []);
  return { stars: [...result.values()], groups, topicGroups };
}

function renderGraph() {
  const canvas = $("graphCanvas");
  if (!canvas) return;
  const layout = createGalaxyLayout();
  if (!galaxyState) {
    galaxyState = {
      canvas, ctx: canvas.getContext("2d"), stars: layout.stars, groups: layout.groups,
      yaw: 0.22, pitch: -0.42, zoom: 1, showEdges: true, query: "", hoverId: null,
      timeCutoff: 100,
      selectedId: selNodeId, drag: null, pointers: new Map(), raf: 0, observer: null,
      dpr: 1, width: 1, height: 1, particles: null, pinch: null, reduced: window.matchMedia?.("(prefers-reduced-motion: reduce)").matches || false,
      lastDraw: 0, needsDraw: true,
    };
    bindGalaxyCanvas(galaxyState);
  } else {
    galaxyState.stars = layout.stars;
    galaxyState.groups = layout.groups;
    galaxyState.selectedId = selNodeId;
    galaxyState.needsDraw = true;
  }
  if (galaxyState.raf) cancelAnimationFrame(galaxyState.raf);
  resizeGalaxy();
  galaxyState.raf = requestAnimationFrame(drawGalaxy);
}

function bindGalaxyCanvas(g) {
  const canvas = g.canvas;
  g.particles = Array.from({ length: 230 }, (_, i) => ({
    u: hashFloat("dust-x-" + i), v: hashFloat("dust-y-" + i),
    radius: 0.35 + hashFloat("dust-r-" + i) * (i % 23 === 0 ? 1.25 : 0.65),
    alpha: 0.08 + hashFloat("dust-a-" + i) * (i % 17 === 0 ? 0.35 : 0.14),
    phase: hashFloat("dust-p-" + i) * Math.PI * 2,
    color: ["#ffffff", "#ffffff", "#de6cc0", "#ffffff"][i % 4],
  }));
  const pointerPos = (e) => {
    const r = canvas.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };
  canvas.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    const p = pointerPos(e);
    g.pointers.set(e.pointerId, p);
    if (g.pointers.size === 1) g.drag = { x: p.x, y: p.y, moved: false, yaw: g.yaw, pitch: g.pitch, lastX: p.x, lastY: p.y };
    if (g.pointers.size === 2) {
      const pts = [...g.pointers.values()];
      g.pinch = { distance: Math.max(1, Math.hypot(pts[0].x-pts[1].x, pts[0].y-pts[1].y)), zoom: g.zoom };
      g.drag = null;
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
      g.zoom = Math.max(.55, Math.min(3.3, g.pinch.zoom * distance / g.pinch.distance));
      g.needsDraw = true;
      return;
    }
    if (g.drag && g.pointers.size === 1) {
      const dx = p.x - g.drag.lastX, dy = p.y - g.drag.lastY;
      if (Math.abs(p.x - g.drag.x) + Math.abs(p.y - g.drag.y) > 5) g.drag.moved = true;
      if (g.drag.moved) {
        g.yaw += dx * 0.007;
        g.pitch = Math.max(-1.2, Math.min(1.2, g.pitch + dy * 0.006));
      }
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
    g.zoom = Math.max(0.55, Math.min(3.3, g.zoom * (e.deltaY < 0 ? 1.12 : 0.89)));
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

function projectGalaxyStar(star) {
  const g = galaxyState;
  const cy = Math.cos(g.yaw), sy = Math.sin(g.yaw);
  const x1 = star.x * cy + star.z * sy;
  const z1 = -star.x * sy + star.z * cy;
  const cp = Math.cos(g.pitch), sp = Math.sin(g.pitch);
  const y2 = star.y * cp - z1 * sp;
  const z2 = star.y * sp + z1 * cp;
  const perspective = 1.22 / (1.22 + z2 * 0.42);
  const scale = Math.min(g.width, g.height) * 0.58 * g.zoom * perspective;
  return { x: g.width / 2 + x1 * scale, y: g.height / 2 + y2 * scale, z: z2, scale, perspective };
}

function hitGalaxyStar(x, y) {
  const g = galaxyState;
  if (!g) return null;
  let best = null, bestD = 22;
  g.stars.forEach((s) => {
    const p = projectGalaxyStar(s);
    const d = Math.hypot(x - p.x, y - p.y);
    const reach = Math.max(bestD, s.size * p.perspective + 11);
    if (d < reach && (!best || d < best.distance)) best = { ...s, screen: p, distance: d };
  });
  return best;
}

function drawGalaxy() {
  const g = galaxyState;
  if (!g || !g.ctx) return;
  if (!document.getElementById("page-graph")?.classList.contains("on")) {
    g.raf = 0;
    return;
  }
  const now = performance.now();
  if (!g.drag && !g.hoverId && !g.reduced) g.yaw += 0.00016;
  const c = g.ctx, w = g.width, h = g.height;
  c.clearRect(0, 0, w, h);
  c.fillStyle = "#ac96a5"; c.fillRect(0, 0, w, h);

  // Original layered nebula and milky-way band, deliberately subtle behind data.
  c.save(); c.globalCompositeOperation = "screen";
  const clouds = [
    [w * 0.23, h * 0.30, Math.min(w,h) * 0.42, "rgba(176, 81, 183, .18)"],
    [w * 0.77, h * 0.65, Math.min(w,h) * 0.40, "rgba(116, 53, 132, .15)"],
    [w * 0.57, h * 0.43, Math.min(w,h) * 0.32, "rgba(178, 99, 157, .10)"],
  ];
  clouds.forEach(([x,y,r,color],i) => {
    const drift = g.reduced ? 0 : Math.sin(now / 10000 + i) * 7;
    const grad = c.createRadialGradient(x + drift, y - drift, 0, x + drift, y - drift, r);
    grad.addColorStop(0, color); grad.addColorStop(1, "rgba(180, 160, 173, 0)");
    c.fillStyle = grad; c.fillRect(x-r, y-r, r*2, r*2);
  });
  c.save(); c.translate(w/2,h/2); c.rotate(-0.42);
  const band = c.createLinearGradient(0,-h*.34,0,h*.34);
  band.addColorStop(0,"rgba(163, 57, 170, 0)"); band.addColorStop(.35,"rgba(177, 55, 186, .025)");
  band.addColorStop(.5,"rgba(195, 40, 206, .075)"); band.addColorStop(.67,"rgba(150, 52, 157, .025)"); band.addColorStop(1,"rgba(163, 57, 170, 0)");
  c.fillStyle=band; c.fillRect(-w,-h,w*2,h*2); c.restore(); c.restore();

  // Quiet parallax dust; each dot has a stable seed and a slow independent pulse.
  g.particles.forEach((p,i) => {
    const pulse = g.reduced ? 1 : .65 + .35 * Math.sin(now / 1250 + p.phase);
    const x = ((p.u + g.yaw*.012 + (g.reduced ? 0 : now*.000002*(i%2 ? 1 : -1))) % 1 + 1) % 1 * w;
    const y = ((p.v + g.pitch*.02 + (g.reduced ? 0 : now*.0000015)) % 1 + 1) % 1 * h;
    c.globalAlpha = p.alpha * pulse; c.fillStyle = p.color;
    c.beginPath(); c.arc(x,y,p.radius*(.8+.3*pulse),0,Math.PI*2); c.fill();
  });
  c.globalAlpha = 1;

  const projected = new Map();
  g.stars.forEach((s) => projected.set(String(s.node.id), { ...s, screen: projectGalaxyStar(s) }));

  // Each real connected component gets its own soft nebula halo; this is atmosphere, not a relation edge.
  const clusterGroups = new Map();
  projected.forEach((s) => {
    if (!clusterGroups.has(s.cluster)) clusterGroups.set(s.cluster, []);
    clusterGroups.get(s.cluster).push(s);
  });
  c.save(); c.globalCompositeOperation = "screen";
  clusterGroups.forEach((items) => {
    if (items.length && items.every((s) => s.isDay)) return;
    const cx = items.reduce((sum, s) => sum + s.screen.x, 0) / items.length;
    const cy = items.reduce((sum, s) => sum + s.screen.y, 0) / items.length;
    const spread = items.reduce((max, s) => Math.max(max, Math.hypot(s.screen.x-cx, s.screen.y-cy)), 0);
    const radius = Math.max(34, Math.min(Math.min(w,h)*.29, spread*1.9+40));
    const color = items[0].color;
    const glow = c.createRadialGradient(cx,cy,0,cx,cy,radius);
    glow.addColorStop(0,color+"25"); glow.addColorStop(.48,color+"0e"); glow.addColorStop(1,color+"00");
    c.fillStyle = glow; c.beginPath(); c.arc(cx,cy,radius,0,Math.PI*2); c.fill();
  });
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
  const query = g.query;
  const match = (s) => !query || (String(s.node.name || "") + " " + String(s.node.topic_key || "") + " " + String(s.node.date || "")).toLocaleLowerCase().includes(query);

  // 星座底纹：同一星群内按几何最近邻连淡线，纯氛围，不冒充真实关联；
  // 真实关系由下方 memory_relations 的独立曲线绘制，二者线型和透明度明显不同。
  if (g.showEdges) {
    c.save();
    c.globalAlpha = focusNeighbors ? 0.10 : 0.16;
    c.strokeStyle = "rgba(193, 52, 203, .75)";
    c.lineWidth = 0.55;
    clusterGroups.forEach((items) => {
      if (items.length < 2) return;
      items.forEach((a) => {
        const nearest = items
          .filter((b) => b !== a)
          .map((b) => ({ b, d: Math.hypot(a.screen.x - b.screen.x, a.screen.y - b.screen.y) }))
          .sort((x, y) => x.d - y.d)
          .slice(0, Math.min(3, items.length - 1));
        nearest.forEach(({ b }) => {
          c.beginPath(); c.moveTo(a.screen.x, a.screen.y); c.lineTo(b.screen.x, b.screen.y); c.stroke();
        });
      });
    });
    c.restore();
  }

  // 日星—主题星来源连线：来自 memory_sources 的真实 message_id 归属，用虚线表示，与主题间关联区分。
  if (g.showEdges) {
    c.save();
    c.setLineDash([3, 4]);
    (graphData.edges || []).forEach((e) => {
      if (!String(e.target_memory_id).startsWith("day:")) return;
      const a = projected.get(String(e.source_memory_id)), b = projected.get(String(e.target_memory_id));
      if (!a || !b) return;
      const focused = !focusNeighbors || focusNeighbors.has(String(a.node.id)) || focusNeighbors.has(String(b.node.id));
      c.globalAlpha = focusNeighbors ? (focused ? .42 : .04) : .10;
      c.strokeStyle = "#edb3c9";
      c.lineWidth = focused ? .9 : .5;
      c.beginPath(); c.moveTo(a.screen.x, a.screen.y); c.lineTo(b.screen.x, b.screen.y); c.stroke();
    });
    c.setLineDash([]);
    c.restore();
  }

  // Only persisted memory_relations are rendered as lines: no decorative line is presented as a fact.
  if (g.showEdges) {
    c.save();
    (graphData.edges || []).filter((e) => !String(e.target_memory_id).startsWith("day:")).forEach((e) => {
      const a = projected.get(String(e.source_memory_id)), b = projected.get(String(e.target_memory_id));
      if (!a || !b) return;
      const focused = !focusNeighbors || focusNeighbors.has(String(a.node.id)) && focusNeighbors.has(String(b.node.id));
      const conf = Math.max(.15, Math.min(1, Number(e.confidence) || .3));
      c.globalAlpha = focusNeighbors ? (focused ? .82 : .055) : .12 + conf * .26;
      c.strokeStyle = /related|similar|关联|相关/i.test(String(e.relation_type || "")) ? "#e8bedb" : "#d99bc1";
      c.lineWidth = focused ? 1.3 : .75;
      c.beginPath(); c.moveTo(a.screen.x,a.screen.y); c.quadraticCurveTo((a.screen.x+b.screen.x)/2 + (a.screen.y-b.screen.y)*.035,(a.screen.y+b.screen.y)/2 + (b.screen.x-a.screen.x)*.035,b.screen.x,b.screen.y); c.stroke();
    });
    c.restore();
  }

  // Back-to-front star rendering gives the same useful depth cue as a 3D star field.
  const ordered = [...projected.values()].sort((a,b) => a.screen.z - b.screen.z);
  const labelRects = [];
  ordered.forEach((s) => {
    const id = String(s.node.id), p = s.screen;
    const selected = id === String(g.selectedId), hovered = id === String(g.hoverId);
    const focused = !focusNeighbors || focusNeighbors.has(id);
    const searched = match(s);
    const recency = Number.isFinite(s.recency) ? s.recency : 0.55;
    const cutoff = galaxyCutoffTime();
    const beyond = cutoff !== null && Number(s.node.updated_at || 0) > cutoff;
    const dim = beyond ? 0.05 : (!searched ? .10 : (focused ? 0.55 + recency * 0.45 : .16));
    const r = Math.max(2.2, s.size * p.perspective * (selected ? 1.28 : 1) * (0.86 + recency * 0.24));
    const pulse = g.reduced ? 1 : .92 + .08 * Math.sin(now / 900 + s.seed * 10);
    c.save(); c.globalAlpha = dim;
    const halo = c.createRadialGradient(p.x,p.y,0,p.x,p.y,r*(selected ? 7 : 5.4));
    halo.addColorStop(0, s.color + "bb"); halo.addColorStop(.24, s.color + "44"); halo.addColorStop(1, s.color + "00");
    c.fillStyle = halo; c.beginPath(); c.arc(p.x,p.y,r*(selected ? 7 : 5.4),0,Math.PI*2); c.fill();
    if (selected || hovered) {
      c.strokeStyle = selected ? "rgba(255, 255, 255, .9)" : "rgba(255, 255, 255, .8)"; c.lineWidth = 1;
      c.beginPath(); c.arc(p.x,p.y,r*2.25,0,Math.PI*2); c.stroke();
      c.beginPath(); c.arc(p.x,p.y,r*2.8,0,Math.PI*2); c.globalAlpha *= .36; c.stroke();
    }
    const core = c.createRadialGradient(p.x-r*.25,p.y-r*.28,0,p.x,p.y,r*1.25);
    core.addColorStop(0, recency > .68 ? "#fff7fc" : "#bd8bb4");
    core.addColorStop(.23, s.color);
    core.addColorStop(1, s.color + (recency > .68 ? "50" : "30"));
    c.globalAlpha = dim * pulse; c.fillStyle = core; c.beginPath(); c.arc(p.x,p.y,r,0,Math.PI*2); c.fill();
    if (s.degree > 2 || selected) {
      c.globalAlpha = dim * .6; c.strokeStyle = s.color; c.lineWidth = .7;
      c.beginPath(); c.moveTo(p.x-r*2.3,p.y); c.lineTo(p.x+r*2.3,p.y); c.moveTo(p.x,p.y-r*2.3); c.lineTo(p.x,p.y+r*2.3); c.stroke();
    }
    const labelAllowed = s.isDay ? (selected || hovered || g.zoom > 1.25) : (g.stars.length <= 22 || selected || hovered || (g.zoom > 1.08 && searched));
    if (labelAllowed && (searched || selected || hovered)) {
      const title = String(s.node.name || s.node.topic_key || "未命名主题");
      const label = title.length > 15 ? title.slice(0,14)+"…" : title;
      c.font = `${selected || hovered ? "700" : "500"} ${selected || hovered ? 11 : 9}px system-ui, sans-serif`;
      const labelW = c.measureText(label).width + 12;
      const labelY = p.y + r + 7;
      const box = { left:p.x-labelW/2, right:p.x+labelW/2, top:labelY-2, bottom:labelY+13 };
      const collision = labelRects.some((q) => !(box.right < q.left-5 || box.left > q.right+5 || box.bottom < q.top-4 || box.top > q.bottom+4));
      if (!collision || selected || hovered) {
        labelRects.push(box);
        c.globalAlpha = selected || hovered ? .98 : dim * .72;
        c.textAlign = "center"; c.textBaseline = "top"; c.fillStyle = selected ? "#ffffff" : "#f4c7e1";
        c.fillText(label,p.x,labelY);
      }
    }
    c.restore();
  });
  if (query && !ordered.some(match)) {
    c.save(); c.fillStyle="rgba(229, 171, 205, .90)"; c.font="12px system-ui"; c.textAlign="center"; c.fillText("没有找到匹配的主题星体",w/2,h*.88); c.restore();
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
  galaxyState.zoom = Math.max(.55, Math.min(3.3, galaxyState.zoom * factor));
  galaxyState.needsDraw = true;
}
function galaxyReset() {
  if (!galaxyState) return;
  galaxyState.yaw = .22; galaxyState.pitch = -.42; galaxyState.zoom = 1;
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
  $("settingsCategories").innerHTML = SETTINGS_GROUPS.map((g, index) => `
    <button type="button" class="setting-category" data-setting-cat="${esc(g.id)}">
      <span class="setting-cat-icon" aria-hidden="true">${settingIcon(g.icon)}</span>
      <span class="setting-cat-text"><b>${esc(g.title)}</b><small>${esc(g.desc)}</small><span class="setting-cat-count">${g.keys.length} 项配置 · ${String(index + 1).padStart(2,"0")}</span></span>
      <span class="setting-cat-arrow" aria-hidden="true">↗</span>
    </button>`).join("");
  $("settingsCategories").querySelectorAll("[data-setting-cat]").forEach((btn) => {
    btn.addEventListener("click", () => openSettingsCategory(btn.dataset.settingCat));
  });
  window.scrollTo({ top: 0, behavior: "smooth" });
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
  $("settingsDetail").style.display = "block";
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
    } else if (["self_wake_words", "custom_keywords"].includes(key)) {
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
    return `<div class="setting-form-section"><div class="setting-switch" style="border-color:#cfe3ef;background:#f5fbff;min-height:0;align-items:flex-start;gap:12px">
        <div class="txt" style="flex:1"><b style="color:#2f6280">内置直连网关 · 同局域网不用 Gateway</b><span style="color:#5b6f7b;display:block;margin-top:5px;line-height:1.7">需先到 AstrBot 后台「机器人」页手动添加并启用「心意连」平台适配器，再显式开启上方的「心意连总开关」和本网关（默认关闭；插件不会改写宿主配置）。开启后网关只监听本机内网地址，手机和 AstrBot 在同一局域网时，MemoryChat App 的网关地址填 <b>${esc(directUrl)}</b>（以日志/状态显示的实际内网监听地址为准），令牌填上面的「心意连访问令牌」即可，不需要公网、隧道或外部 Gateway。修改端口或开关后点下方保存即可立即生效。</span>
        <button class="btn sm" id="btnCopyDirectGateway" type="button" style="margin-top:8px">复制直连地址</button></div>
      </div></div>`;
  })();
  const notice = group.id === "mobile_chat"
    ? `${directNotice}<div class="setting-form-section"><div class="setting-switch" style="border-color:#efd7e8;background:#fff7fb;min-height:0;align-items:flex-start;gap:12px">
        <div class="txt" style="flex:1"><b style="color:#98507f">温馨提示 · 测试阶段</b><span style="color:#806d82;display:block;margin-top:5px;line-height:1.7">「心意连」手机端联动功能目前正在测试中，可能与后续版本存在差异。等后续稳定版本发布并完善后，再作为正式功能提供；期间如遇连接不稳定或需重新配置，属正常现象。</span></div>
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

init();