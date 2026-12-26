# -*- coding: utf-8 -*-
"""主题长期记忆的 SQLite 存储层（纯同步函数，conn 由调用方传入）。

表：
  memory_topics     主题长期记忆（每 owner/scope/topic_key 唯一）
  memory_sources    每条记忆 -> 原始聊天消息的可追溯来源
  memory_revisions  每次内容变更的历史版本（可恢复）
  memory_candidates 待整理候选（turn=聊天轮次片段，conflict=待确认冲突）
  memory_relations  主题之间的关联
  memory_working    当前工作记忆（当前话题、近期事件、未完成事项）
  memory_meta       每用户杂项键值（最近整理时间、FTS 可用性等）
  memory_fts        预分词全文索引（FTS5，不可用时自动回退 instr 扫描）
"""

import re
import time

from .schemas import TOPIC_NAMES, normalize_topic_key, normalize_topic_name

VALID_STATUSES = ("active", "archived", "deleted")
CANDIDATE_STATUSES = ("pending", "processing", "accepted", "rejected", "failed", "conflict")

_EN_RE = re.compile(r"[a-zA-Z0-9_]{2,}")
_ZH_RE = re.compile(r"[\u4e00-\u9fff]+")
_STOP_ZH = {
    "什么", "怎么", "为什么", "这个", "那个", "我们", "你们", "他们", "可以", "应该",
    "现在", "今天", "昨天", "明天", "然后", "但是", "因为", "所以", "如果", "就是",
    "还是", "已经", "一下", "一些", "没有", "不是", "知道", "觉得", "记得", "时候",
}


def now_ts():
    return int(time.time())


# ---------------- 分词（FTS 预分词用） ----------------

def fts_tokens(text):
    """把文本切成适合 FTS 的 token：英文/数字小写单词 + 中文整段(<=6字)与二元组。"""
    s = str(text or "")
    out = []
    seen = set()

    def add(tok):
        if tok and tok not in seen:
            seen.add(tok)
            out.append(tok)

    for m in _EN_RE.finditer(s):
        add(m.group(0).lower())
    for m in _ZH_RE.finditer(s):
        seg = m.group(0)
        if len(seg) >= 2:
            if len(seg) <= 6:
                add(seg)
            for i in range(len(seg) - 1):
                bg = seg[i:i + 2]
                if bg not in _STOP_ZH:
                    add(bg)
    return out


def query_tokens(text, limit=32):
    """查询侧 token：去掉停用二元组，最多取 limit 个。"""
    toks = [t for t in fts_tokens(text) if len(t) >= 2]
    return toks[:max(1, int(limit))]


def _fts_query(tokens):
    safe = []
    for t in tokens:
        t = str(t).replace('"', " ").strip()
        if t:
            safe.append('"%s"' % t)
    return " OR ".join(safe)


# ---------------- schema ----------------

_SCHEMA_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS memory_topics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_umo TEXT NOT NULL,
        scope_type TEXT NOT NULL DEFAULT 'user',
        scope_id TEXT NOT NULL DEFAULT '',
        topic_key TEXT NOT NULL,
        topic_name TEXT NOT NULL,
        content TEXT NOT NULL DEFAULT '',
        summary TEXT NOT NULL DEFAULT '',
        importance REAL NOT NULL DEFAULT 0.5,
        confidence REAL NOT NULL DEFAULT 0.8,
        status TEXT NOT NULL DEFAULT 'active',
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        UNIQUE(owner_umo, scope_type, scope_id, topic_key)
    )""",
    """CREATE TABLE IF NOT EXISTS memory_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_id INTEGER NOT NULL,
        message_id INTEGER,
        conversation_id TEXT,
        source_type TEXT NOT NULL DEFAULT 'explicit',
        detail TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS memory_revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_id INTEGER NOT NULL,
        old_content TEXT,
        new_content TEXT,
        change_reason TEXT NOT NULL DEFAULT '',
        changed_by TEXT NOT NULL DEFAULT 'plugin',
        changed_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS memory_candidates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_umo TEXT NOT NULL,
        conversation_id TEXT,
        message_id INTEGER,
        candidate_type TEXT NOT NULL DEFAULT 'turn',
        content TEXT NOT NULL,
        importance REAL DEFAULT 0.5,
        status TEXT NOT NULL DEFAULT 'pending',
        payload TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL,
        processed_at INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS memory_relations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_umo TEXT NOT NULL,
        source_memory_id INTEGER NOT NULL,
        target_memory_id INTEGER NOT NULL,
        relation_type TEXT NOT NULL DEFAULT 'related',
        confidence REAL DEFAULT 0.8,
        created_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS memory_working (
        owner_umo TEXT PRIMARY KEY,
        current_topic TEXT NOT NULL DEFAULT '',
        current_topic_key TEXT NOT NULL DEFAULT '',
        recent_events TEXT NOT NULL DEFAULT '[]',
        unfinished TEXT NOT NULL DEFAULT '[]',
        updated_at INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS memory_meta (
        owner_umo TEXT NOT NULL,
        key TEXT NOT NULL,
        value TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(owner_umo, key)
    )""",
    """CREATE TABLE IF NOT EXISTS memory_embeddings (
        topic_id INTEGER PRIMARY KEY,
        owner_umo TEXT NOT NULL,
        provider_id TEXT NOT NULL,
        model_fingerprint TEXT NOT NULL,
        dimension INTEGER NOT NULL,
        content_hash TEXT NOT NULL,
        vector_json TEXT NOT NULL,
        indexed_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS memory_companion_sync (
        topic_id INTEGER PRIMARY KEY,
        owner_umo TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        memory_id TEXT NOT NULL DEFAULT '',
        synced_at INTEGER NOT NULL,
        last_error TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS idx_mem_topics_owner_status ON memory_topics(owner_umo, status)",
    "CREATE INDEX IF NOT EXISTS idx_mem_topics_owner_updated ON memory_topics(owner_umo, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_mem_sources_mem ON memory_sources(memory_id)",
    "CREATE INDEX IF NOT EXISTS idx_mem_sources_time ON memory_sources(created_at, memory_id)",
    "CREATE INDEX IF NOT EXISTS idx_mem_revisions_mem ON memory_revisions(memory_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_mem_revisions_time ON memory_revisions(changed_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_mem_candidates_owner_status ON memory_candidates(owner_umo, status, id)",
    "CREATE INDEX IF NOT EXISTS idx_mem_relations_owner ON memory_relations(owner_umo, source_memory_id)",
    "CREATE INDEX IF NOT EXISTS idx_mem_embeddings_owner_provider ON memory_embeddings(owner_umo, provider_id, model_fingerprint)",
    "CREATE INDEX IF NOT EXISTS idx_mem_companion_sync_owner ON memory_companion_sync(owner_umo, synced_at)",
]


def ensure_schema(conn):
    """在已有用户库上向前兼容地创建 v1.6.1 新表并探测 FTS5 可用性。

    只新增表/索引，不改动旧的 messages / facts 表。可重复调用。
    """
    for stmt in _SCHEMA_STATEMENTS:
        conn.execute(stmt)
    # v1.6.1：版本历史补充主题名称前后值。只追加可空列，不改写旧记录。
    revision_columns = {row[1] for row in conn.execute("PRAGMA table_info(memory_revisions)")}
    if "old_topic_name" not in revision_columns:
        conn.execute("ALTER TABLE memory_revisions ADD COLUMN old_topic_name TEXT")
    if "new_topic_name" not in revision_columns:
        conn.execute("ALTER TABLE memory_revisions ADD COLUMN new_topic_name TEXT")
    fts_ok = 1
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5("
            "topic_id UNINDEXED, owner_umo UNINDEXED, body)"
        )
    except Exception:
        fts_ok = 0
    try:
        conn.execute(
            "INSERT OR REPLACE INTO memory_meta(owner_umo, key, value) VALUES('', '__fts__', ?)",
            (str(fts_ok),),
        )
    except Exception:
        pass
    conn.commit()
    return fts_ok


def fts_available(conn):
    try:
        row = conn.execute(
            "SELECT value FROM memory_meta WHERE owner_umo='' AND key='__fts__'"
        ).fetchone()
        if row is not None:
            return str(row[0]) == "1"
    except Exception:
        pass
    return True


# ---------------- 行转换 / 小工具 ----------------

def _rows_to_dicts(cursor):
    cols = [d[0] for d in (cursor.description or [])]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def _topic_row(conn, owner, topic_id=None, topic_key=None, scope_type="user", scope_id="", include_deleted=True):
    sql = "SELECT * FROM memory_topics WHERE owner_umo=? AND scope_type=? AND scope_id=?"
    args = [str(owner), scope_type, scope_id]
    if topic_id is not None:
        sql += " AND id=?"
        args.append(int(topic_id))
    elif topic_key is not None:
        sql += " AND topic_key=?"
        args.append(normalize_topic_key(topic_key))
    else:
        return None
    if not include_deleted:
        sql += " AND status != 'deleted'"
    cur = conn.execute(sql + " LIMIT 1", args)
    row = cur.fetchone()
    if row is None:
        return None
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def _fts_upsert(conn, topic_id, owner, topic_name, content, summary=""):
    if not fts_available(conn):
        return
    try:
        conn.execute("DELETE FROM memory_fts WHERE topic_id=?", (int(topic_id),))
        body = " ".join(fts_tokens(" ".join([str(topic_name or ""), str(summary or ""), str(content or "")])))
        conn.execute(
            "INSERT INTO memory_fts(topic_id, owner_umo, body) VALUES(?,?,?)",
            (int(topic_id), str(owner), body),
        )
    except Exception:
        pass


def _fts_delete(conn, topic_id):
    try:
        conn.execute("DELETE FROM memory_fts WHERE topic_id=?", (int(topic_id),))
    except Exception:
        pass


def _short_summary(content, limit=120):
    text = " ".join(str(content or "").split())
    if len(text) <= limit:
        return text
    return text[:limit - 1] + "…"


# ---------------- 主题 CRUD ----------------

def list_topics(conn, owner, statuses=None, scope_type=None, q="", limit=500):
    sql = "SELECT * FROM memory_topics WHERE owner_umo=?"
    args = [str(owner)]
    if scope_type:
        sql += " AND scope_type=?"
        args.append(str(scope_type))
    if statuses:
        ph = ",".join("?" for _ in statuses)
        sql += " AND status IN (%s)" % ph
        args.extend(list(statuses))
    if q:
        like = "%" + str(q).strip() + "%"
        sql += " AND (topic_name LIKE ? OR topic_key LIKE ? OR content LIKE ? OR summary LIKE ?)"
        args.extend([like, like, like, like])
    sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
    args.append(max(1, int(limit)))
    cur = conn.execute(sql, args)
    return _rows_to_dicts(cur)


def list_topics_by_ids(conn, owner, topic_ids, statuses=("active",)):
    """按明确 ID 批量读取主题，避免语义检索每轮扫描整个主题表。"""
    ids = sorted({int(x) for x in topic_ids if x is not None})
    if not ids:
        return []
    out = []
    allowed = tuple(statuses or ())
    for offset in range(0, len(ids), 400):
        chunk = ids[offset:offset + 400]
        clauses = ["owner_umo=?"]
        args = [str(owner)]
        if allowed:
            clauses.append("status IN (%s)" % ",".join("?" for _ in allowed))
            args.extend(allowed)
        clauses.append("id IN (%s)" % ",".join("?" for _ in chunk))
        args.extend(chunk)
        cur = conn.execute(
            "SELECT * FROM memory_topics WHERE " + " AND ".join(clauses) + " ORDER BY updated_at DESC, id DESC",
            args,
        )
        out.extend(_rows_to_dicts(cur))
    return out


def get_topic(conn, owner, topic_id=None, topic_key=None, scope_type="user", scope_id=""):
    return _topic_row(conn, owner, topic_id=topic_id, topic_key=topic_key,
                      scope_type=scope_type, scope_id=scope_id)


def create_topic(conn, owner, topic_key, topic_name, content, summary="", importance=0.5,
                 confidence=0.8, scope_type="user", scope_id="", source_type="explicit",
                 message_id=None, conversation_id="", reason="create", changed_by="plugin",
                 detail="", ts=None):
    """新建主题（同 key 已存在时返回 (existing_id, False)）；写入初始版本与可选来源。"""
    ts = int(ts or now_ts())
    key = normalize_topic_key(topic_key)
    existing = _topic_row(conn, owner, topic_key=key, scope_type=scope_type, scope_id=scope_id)
    if existing is not None:
        return int(existing["id"]), False
    name = normalize_topic_name(topic_name, key)
    summary = str(summary or "").strip() or _short_summary(content)
    cur = conn.execute(
        "INSERT INTO memory_topics(owner_umo, scope_type, scope_id, topic_key, topic_name, content, "
        "summary, importance, confidence, status, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?, 'active', ?, ?)",
        (str(owner), scope_type, scope_id, key, name, str(content), summary,
         float(importance), float(confidence), ts, ts),
    )
    mid = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO memory_revisions(memory_id, old_content, new_content, change_reason, changed_by, changed_at, "
        "old_topic_name, new_topic_name) VALUES(?,?,?,?,?,?,?,?)",
        (mid, None, str(content), str(reason or "create")[:200], changed_by, ts, None, name),
    )
    conn.execute(
        "INSERT INTO memory_sources(memory_id, message_id, conversation_id, source_type, detail, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (mid, message_id, str(conversation_id or ""), source_type or "explicit", str(detail or "")[:500], ts),
    )
    _fts_upsert(conn, mid, owner, name, content, summary)
    return mid, True


def update_topic(conn, owner, topic_id, new_content, reason="update", changed_by="plugin",
                 source_type="explicit", message_id=None, conversation_id="", detail="",
                 summary=None, importance=None, confidence=None, topic_name=None, ts=None):
    """更新主题正文，旧版本写入 memory_revisions，并记录来源。返回是否发生变更。"""
    ts = int(ts or now_ts())
    row = _topic_row(conn, owner, topic_id=topic_id)
    if row is None or row.get("status") == "deleted":
        raise ValueError("Memory not found")
    new_content = str(new_content or "").strip()
    if not new_content:
        raise ValueError("Empty memory content")
    old_content = str(row.get("content") or "")
    new_summary = (_short_summary(new_content) if summary is None else str(summary))
    new_name = str(topic_name).strip()[:40] if topic_name else row.get("topic_name")
    new_importance = float(row.get("importance", 0.5) if importance is None else importance)
    new_confidence = float(row.get("confidence", 0.8) if confidence is None else confidence)
    if (old_content == new_content and new_summary == row.get("summary")
            and new_name == row.get("topic_name")
            and abs(new_importance - float(row.get("importance", 0.5))) < 1e-6
            and abs(new_confidence - float(row.get("confidence", 0.8))) < 1e-6):
        return False
    conn.execute(
        "INSERT INTO memory_revisions(memory_id, old_content, new_content, change_reason, changed_by, changed_at, "
        "old_topic_name, new_topic_name) VALUES(?,?,?,?,?,?,?,?)",
        (int(topic_id), old_content, new_content, str(reason or "update")[:200], changed_by, ts,
         row.get("topic_name"), new_name),
    )
    conn.execute(
        "UPDATE memory_topics SET content=?, summary=?, topic_name=?, importance=?, confidence=?, "
        "updated_at=? WHERE id=? AND owner_umo=?",
        (new_content, new_summary, new_name, new_importance, new_confidence, ts, int(topic_id), str(owner)),
    )
    conn.execute(
        "INSERT INTO memory_sources(memory_id, message_id, conversation_id, source_type, detail, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (int(topic_id), message_id, str(conversation_id or ""), source_type or "explicit", str(detail or "")[:500], ts),
    )
    _fts_upsert(conn, topic_id, owner, new_name, new_content, new_summary)
    # 内容变更后旧向量立即失效；新向量由后台/查询时惰性重建。
    try:
        conn.execute("DELETE FROM memory_embeddings WHERE topic_id=? AND owner_umo=?",
                     (int(topic_id), str(owner)))
    except Exception:
        pass
    return True


def append_to_topic(conn, owner, topic_id, line, source_type="observed", message_id=None,
                    conversation_id="", reason="append", detail="", ts=None):
    """向主题追加一条新信息（按行去重，已存在则不追加）。返回 'appended' | 'duplicate'。"""
    row = _topic_row(conn, owner, topic_id=topic_id)
    if row is None or row.get("status") == "deleted":
        raise ValueError("Memory not found")
    line = " ".join(str(line or "").split()).strip()
    if not line:
        return "duplicate"
    old = str(row.get("content") or "")
    if line in old:
        return "duplicate"
    new_content = (old + "\n- " + line) if old.strip() else line
    update_topic(conn, owner, topic_id, new_content, reason=reason, source_type=source_type,
                 message_id=message_id, conversation_id=conversation_id, detail=detail,
                 summary=_short_summary(new_content), ts=ts)
    return "appended"


def set_topic_status(conn, owner, topic_id, status, reason="", changed_by="plugin", ts=None):
    if status not in VALID_STATUSES:
        raise ValueError("Invalid status")
    ts = int(ts or now_ts())
    row = _topic_row(conn, owner, topic_id=topic_id)
    if row is None:
        raise ValueError("Memory not found")
    if row.get("status") == status:
        return False
    conn.execute(
        "UPDATE memory_topics SET status=?, updated_at=? WHERE id=? AND owner_umo=?",
        (status, ts, int(topic_id), str(owner)),
    )
    conn.execute(
        "INSERT INTO memory_revisions(memory_id, old_content, new_content, change_reason, changed_by, changed_at, "
        "old_topic_name, new_topic_name) VALUES(?,?,?,?,?,?,?,?)",
        (int(topic_id), row.get("content"), row.get("content"),
         ("status:%s->%s %s" % (row.get("status"), status, str(reason or ""))).strip()[:200],
         changed_by, ts, row.get("topic_name"), row.get("topic_name")),
    )
    if status != "active":
        _fts_delete(conn, topic_id)
        conn.execute(
            "DELETE FROM memory_relations WHERE owner_umo=? AND "
            "(source_memory_id=? OR target_memory_id=?)",
            (str(owner), int(topic_id), int(topic_id)),
        )
        try:
            conn.execute("DELETE FROM memory_embeddings WHERE topic_id=? AND owner_umo=?",
                         (int(topic_id), str(owner)))
        except Exception:
            pass
    else:
        _fts_upsert(conn, topic_id, owner, row.get("topic_name"), row.get("content"), row.get("summary"))
    return True


# ---------------- 来源 / 版本 / 关联 ----------------

def add_source(conn, memory_id, source_type="explicit", message_id=None, conversation_id="",
               detail="", ts=None):
    conn.execute(
        "INSERT INTO memory_sources(memory_id, message_id, conversation_id, source_type, detail, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (int(memory_id), message_id, str(conversation_id or ""), str(source_type or "explicit"),
         str(detail or "")[:500], int(ts or now_ts())),
    )


def list_sources(conn, memory_id, limit=50):
    cur = conn.execute(
        "SELECT * FROM memory_sources WHERE memory_id=? ORDER BY id DESC LIMIT ?",
        (int(memory_id), max(1, int(limit))),
    )
    return _rows_to_dicts(cur)


def list_revisions(conn, memory_id=None, owner=None, limit=100, with_topic=False):
    if memory_id is not None:
        cur = conn.execute(
            "SELECT r.*, t.topic_name, t.topic_key, t.owner_umo FROM memory_revisions r "
            "LEFT JOIN memory_topics t ON t.id = r.memory_id "
            "WHERE r.memory_id=? ORDER BY r.id DESC LIMIT ?",
            (int(memory_id), max(1, int(limit))),
        )
    else:
        cur = conn.execute(
            "SELECT r.*, t.topic_name, t.topic_key, t.owner_umo FROM memory_revisions r "
            "LEFT JOIN memory_topics t ON t.id = r.memory_id "
            "WHERE (? IS NULL OR t.owner_umo=?) ORDER BY r.id DESC LIMIT ?",
            (owner, owner, max(1, int(limit))),
        )
    rows = _rows_to_dicts(cur)
    if not with_topic:
        for r in rows:
            r.pop("owner_umo", None)
    return rows


def get_revision(conn, revision_id):
    cur = conn.execute(
        "SELECT r.*, t.topic_name, t.owner_umo, t.status FROM memory_revisions r "
        "LEFT JOIN memory_topics t ON t.id = r.memory_id WHERE r.id=?",
        (int(revision_id),),
    )
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([d[0] for d in cur.description], row))


def restore_revision(conn, owner, revision_id, ts=None):
    """把主题内容恢复到某个历史版本（当前内容先作为新版本保存，可再次恢复）。"""
    rev = get_revision(conn, revision_id)
    if rev is None or str(rev.get("owner_umo") or "") != str(owner):
        raise ValueError("Revision not found")
    old_content = rev.get("old_content")
    if old_content is None:
        # 初始版本（创建时的 new_content）
        target = str(rev.get("new_content") or "")
        target_name = rev.get("new_topic_name")
        reason = "restore:init#%d" % int(revision_id)
    else:
        target = str(old_content)
        target_name = rev.get("old_topic_name")
        reason = "restore:#%d" % int(revision_id)
    mid = int(rev["memory_id"])
    changed = update_topic(conn, owner, mid, target, reason=reason, changed_by="user",
                           source_type="explicit", detail="restored revision %s" % revision_id,
                           topic_name=target_name, ts=ts)
    return changed


def add_relation(conn, owner, source_id, target_id, relation_type="related", confidence=0.8, ts=None):
    """新增或刷新关系置信度；重复建立关系不会留下旧评分。"""
    if int(source_id) == int(target_id):
        return None
    confidence = max(0.0, min(1.0, float(confidence)))
    cur = conn.execute(
        "SELECT id, confidence FROM memory_relations WHERE owner_umo=? AND source_memory_id=? "
        "AND target_memory_id=? AND relation_type=? LIMIT 1",
        (str(owner), int(source_id), int(target_id), str(relation_type)),
    )
    row = cur.fetchone()
    if row is not None:
        if abs(float(row[1] or 0.0) - confidence) >= 0.0001:
            conn.execute("UPDATE memory_relations SET confidence=? WHERE id=?",
                         (confidence, int(row[0])))
        return int(row[0])
    cur = conn.execute(
        "INSERT INTO memory_relations(owner_umo, source_memory_id, target_memory_id, relation_type, confidence, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (str(owner), int(source_id), int(target_id), str(relation_type), confidence, int(ts or now_ts())),
    )
    return int(cur.lastrowid)


def delete_relation_pair(conn, owner, source_id, target_id, relation_type="related"):
    """删除一对双向关系（若存在）。"""
    cur = conn.execute(
        "DELETE FROM memory_relations WHERE owner_umo=? AND relation_type=? AND "
        "((source_memory_id=? AND target_memory_id=?) OR (source_memory_id=? AND target_memory_id=?))",
        (str(owner), str(relation_type), int(source_id), int(target_id), int(target_id), int(source_id)),
    )
    return int(cur.rowcount or 0)


def prune_inactive_relations(conn, owner):
    """移除指向已归档/删除主题或孤立主题的关系边。"""
    cur = conn.execute(
        "DELETE FROM memory_relations WHERE owner_umo=? AND ("
        "NOT EXISTS (SELECT 1 FROM memory_topics s WHERE s.id=memory_relations.source_memory_id "
        "AND s.owner_umo=memory_relations.owner_umo AND s.status='active') OR "
        "NOT EXISTS (SELECT 1 FROM memory_topics t WHERE t.id=memory_relations.target_memory_id "
        "AND t.owner_umo=memory_relations.owner_umo AND t.status='active'))",
        (str(owner),),
    )
    return int(cur.rowcount or 0)


def list_relations(conn, owner, limit=500):
    cur = conn.execute(
        "SELECT r.id, r.source_memory_id, r.target_memory_id, r.relation_type, r.confidence, r.created_at, "
        "s.topic_name AS source_name, s.topic_key AS source_key, "
        "t.topic_name AS target_name, t.topic_key AS target_key "
        "FROM memory_relations r "
        "LEFT JOIN memory_topics s ON s.id = r.source_memory_id "
        "LEFT JOIN memory_topics t ON t.id = r.target_memory_id "
        "WHERE r.owner_umo=? ORDER BY r.id DESC LIMIT ?",
        (str(owner), max(1, int(limit))),
    )
    return _rows_to_dicts(cur)

def list_topic_relations(conn, owner, topic_id, limit=20):
    """按主题 ID 直接读取邻接边，不受全局关系列表分页影响。"""
    cur = conn.execute(
        "SELECT r.id, r.source_memory_id, r.target_memory_id, r.relation_type, r.confidence, r.created_at, "
        "s.topic_name AS source_name, s.topic_key AS source_key, "
        "t.topic_name AS target_name, t.topic_key AS target_key "
        "FROM memory_relations r "
        "JOIN memory_topics s ON s.id=r.source_memory_id AND s.owner_umo=r.owner_umo AND s.status='active' "
        "JOIN memory_topics t ON t.id=r.target_memory_id AND t.owner_umo=r.owner_umo AND t.status='active' "
        "WHERE r.owner_umo=? AND (r.source_memory_id=? OR r.target_memory_id=?) "
        "ORDER BY r.confidence DESC, r.id DESC LIMIT ?",
        (str(owner), int(topic_id), int(topic_id), max(1, int(limit))),
    )
    return _rows_to_dicts(cur)


# ---------------- 候选队列 ----------------

def add_candidate(conn, owner, content, candidate_type="turn", importance=0.5, status="pending",
                  conversation_id="", message_id=None, payload="", ts=None):
    cur = conn.execute(
        "INSERT INTO memory_candidates(owner_umo, conversation_id, message_id, candidate_type, content, "
        "importance, status, payload, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (str(owner), str(conversation_id or ""), message_id, str(candidate_type), str(content),
         float(importance or 0.5), str(status), str(payload or ""), int(ts or now_ts())),
    )
    return int(cur.lastrowid)


def list_candidates(conn, owner, statuses=None, limit=100):
    sql = "SELECT * FROM memory_candidates WHERE owner_umo=?"
    args = [str(owner)]
    if statuses:
        ph = ",".join("?" for _ in statuses)
        sql += " AND status IN (%s)" % ph
        args.extend(list(statuses))
    sql += " ORDER BY id ASC LIMIT ?"
    args.append(max(1, int(limit)))
    cur = conn.execute(sql, args)
    return _rows_to_dicts(cur)


def count_candidates(conn, owner=None):
    if owner is None:
        row = conn.execute("SELECT COUNT(*) FROM memory_candidates").fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) FROM memory_candidates WHERE owner_umo=?", (str(owner),)
        ).fetchone()
    return int(row[0] or 0)


def pending_count(conn, owner, candidate_type=None):
    sql = "SELECT COUNT(*) FROM memory_candidates WHERE owner_umo=? AND status='pending'"
    args = [str(owner)]
    if candidate_type:
        sql += " AND candidate_type=?"
        args.append(str(candidate_type))
    row = conn.execute(sql, args).fetchone()
    return int(row[0] or 0)


def mark_candidate(conn, candidate_id, status, owner=None, ts=None):
    if status not in ("pending", "processing", "accepted", "rejected", "failed", "conflict"):
        raise ValueError("Invalid candidate status")
    sql = "UPDATE memory_candidates SET status=?, processed_at=? WHERE id=?"
    args = [status, int(ts or now_ts()), int(candidate_id)]
    if owner is not None:
        sql += " AND owner_umo=?"
        args.append(str(owner))
    cur = conn.execute(sql, args)
    return cur.rowcount > 0


def recover_stale_processing(conn, owner, ts=None, stale_seconds=300):
    """把长时间卡在 processing 的候选退回 pending（进程中断后的失败恢复）。"""
    cutoff = int(ts or now_ts()) - int(stale_seconds)
    cur = conn.execute(
        "UPDATE memory_candidates SET status='pending' "
        "WHERE owner_umo=? AND status='processing' AND (processed_at IS NULL OR processed_at < ?)",
        (str(owner), cutoff),
    )
    return cur.rowcount


# ---------------- 工作记忆 / 元信息 ----------------

def set_working(conn, owner, current_topic="", current_topic_key="", recent_events=None,
                unfinished=None, ts=None):
    """更新当前工作记忆（只保留最近 20 条事件 / 20 条未完成事项）。"""
    import json as _json
    ts = int(ts or now_ts())
    events = list(recent_events or [])[-20:]
    todo = list(unfinished or [])[-20:]
    conn.execute(
        "INSERT INTO memory_working(owner_umo, current_topic, current_topic_key, recent_events, unfinished, updated_at) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT(owner_umo) DO UPDATE SET "
        "current_topic=excluded.current_topic, current_topic_key=excluded.current_topic_key, "
        "recent_events=excluded.recent_events, unfinished=excluded.unfinished, updated_at=excluded.updated_at",
        (str(owner), str(current_topic or "")[:120], str(current_topic_key or "")[:60],
         _json.dumps(events, ensure_ascii=False), _json.dumps(todo, ensure_ascii=False), ts),
    )


def get_working(conn, owner):
    import json as _json
    row = conn.execute("SELECT * FROM memory_working WHERE owner_umo=?", (str(owner),)).fetchone()
    if row is None:
        return {"owner_umo": str(owner), "current_topic": "", "current_topic_key": "",
                "recent_events": [], "unfinished": [], "updated_at": 0}
    data = {
        "owner_umo": row[0], "current_topic": row[1], "current_topic_key": row[2],
        "updated_at": row[5],
    }
    try:
        data["recent_events"] = _json.loads(row[3] or "[]")
    except Exception:
        data["recent_events"] = []
    try:
        data["unfinished"] = _json.loads(row[4] or "[]")
    except Exception:
        data["unfinished"] = []
    return data


def get_meta(conn, owner, key, default=""):
    try:
        row = conn.execute(
            "SELECT value FROM memory_meta WHERE owner_umo=? AND key=?", (str(owner), str(key))
        ).fetchone()
        return row[0] if row is not None else default
    except Exception:
        return default


def set_meta(conn, owner, key, value):
    conn.execute(
        "INSERT OR REPLACE INTO memory_meta(owner_umo, key, value) VALUES(?,?,?)",
        (str(owner), str(key), str(value)),
    )


# ---------------- 语义索引 / 外部桥接状态 ----------------

def topic_content_hash(topic):
    """主题语义索引与外部同步共用的稳定内容指纹。"""
    import hashlib
    body = "\0".join([
        str(topic.get("topic_name") or ""),
        str(topic.get("topic_key") or ""),
        str(topic.get("summary") or ""),
        str(topic.get("content") or ""),
        str(topic.get("importance") or ""),
        str(topic.get("confidence") or ""),
    ])
    return hashlib.sha256(body.encode("utf-8", "replace")).hexdigest()


def list_embedding_records(conn, owner, provider_id, model_fingerprint, limit=None):
    sql = (
        "SELECT e.topic_id, e.dimension, e.content_hash, e.vector_json FROM memory_embeddings e "
        "JOIN memory_topics t ON t.id=e.topic_id AND t.owner_umo=e.owner_umo AND t.status='active' "
        "WHERE e.owner_umo=? AND e.provider_id=? AND e.model_fingerprint=? "
        "ORDER BY t.importance DESC, t.updated_at DESC, e.indexed_at DESC"
    )
    args = [str(owner), str(provider_id), str(model_fingerprint)]
    if limit is not None:
        sql += " LIMIT ?"
        args.append(max(1, min(5000, int(limit))))
    return _rows_to_dicts(conn.execute(sql, args))


def upsert_embedding(conn, owner, topic_id, provider_id, model_fingerprint,
                     dimension, content_hash, vector, ts=None):
    import json as _json
    values = [float(v) for v in vector]
    if not values or len(values) > 8192:
        raise ValueError("invalid embedding dimension")
    if any(not (v == v and abs(v) != float("inf")) for v in values):
        raise ValueError("embedding contains non-finite values")
    conn.execute(
        "INSERT INTO memory_embeddings(topic_id, owner_umo, provider_id, model_fingerprint, "
        "dimension, content_hash, vector_json, indexed_at) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT(topic_id) DO UPDATE SET owner_umo=excluded.owner_umo, "
        "provider_id=excluded.provider_id, model_fingerprint=excluded.model_fingerprint, "
        "dimension=excluded.dimension, content_hash=excluded.content_hash, "
        "vector_json=excluded.vector_json, indexed_at=excluded.indexed_at",
        (int(topic_id), str(owner), str(provider_id), str(model_fingerprint),
         len(values), str(content_hash), _json.dumps(values, separators=(",", ":")),
         int(ts or now_ts())),
    )


def list_pending_companion_topics(conn, owner, limit=12):
    """只返回新增/修改过的 active 主题；归档项不向外部恢复。"""
    import json as _json
    topics = list_topics(conn, owner, statuses=("active",), limit=5000)
    now = now_ts()
    synced = {
        int(r[0]): (str(r[1] or ""), int(r[2] or 0), str(r[3] or ""))
        for r in conn.execute(
            "SELECT topic_id, content_hash, synced_at, last_error "
            "FROM memory_companion_sync WHERE owner_umo=?",
            (str(owner),),
        ).fetchall()
    }
    pending = []
    for topic in topics:
        tid = int(topic.get("id") or 0)
        digest = topic_content_hash(topic)
        if not tid:
            continue
        previous = synced.get(tid)
        if previous and previous[0] == digest:
            # Permission/configuration failures are retried slowly instead of
            # calling the external bridge on every 60-second maintenance tick.
            if previous[2] and now - previous[1] >= 600:
                pending.append((topic, digest))
            else:
                continue
        else:
            pending.append((topic, digest))
        if len(pending) >= max(1, min(100, int(limit))):
            break
    return pending


def mark_companion_synced(conn, owner, topic_id, content_hash, memory_id="", error="", ts=None):
    conn.execute(
        "INSERT INTO memory_companion_sync(topic_id, owner_umo, content_hash, memory_id, synced_at, last_error) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT(topic_id) DO UPDATE SET owner_umo=excluded.owner_umo, "
        "content_hash=excluded.content_hash, memory_id=excluded.memory_id, "
        "synced_at=excluded.synced_at, last_error=excluded.last_error",
        (int(topic_id), str(owner), str(content_hash), str(memory_id or ""),
         int(ts or now_ts()), str(error or "")[:300]),
    )


def topic_ids_with_sources_in_window(conn, owner, start_ts, end_ts):
    """返回指定时间窗内确有来源消息的 active 主题 ID，避免只按 min/max 产生时间假阳性。"""
    rows = conn.execute(
        "SELECT DISTINCT s.memory_id FROM memory_sources s "
        "JOIN memory_topics t ON t.id=s.memory_id AND t.owner_umo=? AND t.status='active' "
        "WHERE s.created_at>=? AND s.created_at<?",
        (str(owner), int(start_ts), int(end_ts)),
    ).fetchall()
    return {int(row[0]) for row in rows if row and row[0] is not None}


def topic_source_time_ranges(conn, owner, topic_ids):
    """返回主题来源记录时间范围；只读、owner 限定。"""
    ids = [int(x) for x in topic_ids if x is not None]
    if not ids:
        return {}
    out = {}
    for offset in range(0, len(ids), 400):
        chunk = ids[offset:offset + 400]
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT s.memory_id, MIN(s.created_at), MAX(s.created_at) "
            "FROM memory_sources s JOIN memory_topics t ON t.id=s.memory_id "
            "WHERE t.owner_umo=? AND s.memory_id IN (" + ph + ") "
            "GROUP BY s.memory_id",
            [str(owner)] + chunk,
        ).fetchall()
        for row in rows:
            out[int(row[0])] = (int(row[1] or 0), int(row[2] or 0))
    return out


# ---------------- 检索 ----------------

def search_topics(conn, owner, query, limit=10, statuses=("active",), scope_type=None):
    """按查询文本找相关主题，返回 topic dict 列表（未排序打分，由 retriever 排序）。"""
    q = str(query or "").strip()
    if not q:
        return []
    tokens = query_tokens(q, limit=32)
    ids = []
    if tokens and fts_available(conn):
        try:
            match = _fts_query(tokens)
            cur = conn.execute(
                "SELECT topic_id FROM memory_fts WHERE memory_fts MATCH ? AND owner_umo=? LIMIT ?",
                (match, str(owner), max(20, int(limit) * 5)),
            )
            ids = [int(r[0]) for r in cur.fetchall()]
        except Exception:
            ids = []
    if not ids:
        # 回退：直接在主题表上按 token 做 instr 匹配
        sql = "SELECT id FROM memory_topics WHERE owner_umo=?"
        args = [str(owner)]
        if statuses:
            sql += " AND status IN (%s)" % ",".join("?" for _ in statuses)
            args.extend(list(statuses))
        if scope_type:
            sql += " AND scope_type=?"
            args.append(str(scope_type))
        conds = []
        for t in tokens[:12]:
            conds.append("(instr(lower(topic_name), lower(?))>0 OR instr(lower(content), lower(?))>0 OR instr(lower(summary), lower(?))>0)")
            args.extend([t, t, t])
        if not conds:
            return []
        sql += " AND (" + " OR ".join(conds) + ") ORDER BY updated_at DESC LIMIT ?"
        args.append(max(20, int(limit) * 5))
        ids = [int(r[0]) for r in conn.execute(sql, args).fetchall()]
    if not ids:
        return []
    ph = ",".join("?" for _ in ids)
    sql = "SELECT * FROM memory_topics WHERE id IN (%s) AND owner_umo=?" % ph
    args = ids + [str(owner)]
    if statuses:
        sql += " AND status IN (%s)" % ",".join("?" for _ in statuses)
        args.extend(list(statuses))
    if scope_type:
        sql += " AND scope_type=?"
        args.append(str(scope_type))
    cur = conn.execute(sql, args)
    return _rows_to_dicts(cur)


def search_raw_messages(conn, query, limit=20):
    """在原始聊天记录（messages 表）中做字面子串搜索，用于「记忆搜索」页。"""
    q = str(query or "").strip()
    if not q:
        return []
    cur = conn.execute(
        "SELECT id, conversation_id, role, text, ts FROM messages "
        "WHERE instr(lower(text), lower(?)) > 0 ORDER BY ts DESC, id DESC LIMIT ?",
        (q.lower(), max(1, int(limit))),
    )
    return _rows_to_dicts(cur)