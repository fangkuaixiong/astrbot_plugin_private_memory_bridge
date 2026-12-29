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
  memory_fts        主题预分词全文索引（FTS5，不可用时自动回退 instr 扫描）
  memory_items      原子记忆条目（主题仅作为目录，旧主题正文始终保留）
  memory_item_sources / memory_item_revisions  原子条目来源与版本
"""

import re
import time
import os
import sqlite3
import struct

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
    """CREATE TABLE IF NOT EXISTS memory_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_umo TEXT NOT NULL,
        scope_type TEXT NOT NULL DEFAULT 'user',
        scope_id TEXT NOT NULL DEFAULT '',
        topic_id INTEGER,
        topic_key TEXT NOT NULL DEFAULT 'other',
        item_type TEXT NOT NULL DEFAULT 'fact',
        content TEXT NOT NULL,
        normalized_key TEXT NOT NULL DEFAULT '',
        content_hash TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active',
        source_type TEXT NOT NULL DEFAULT 'explicit',
        importance REAL NOT NULL DEFAULT 0.5,
        confidence REAL NOT NULL DEFAULT 0.8,
        valid_from INTEGER,
        valid_to INTEGER,
        superseded_by INTEGER,
        pinned INTEGER NOT NULL DEFAULT 0,
        muted INTEGER NOT NULL DEFAULT 0,
        legacy INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS memory_item_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER NOT NULL,
        message_id INTEGER,
        conversation_id TEXT,
        source_type TEXT NOT NULL DEFAULT 'explicit',
        detail TEXT NOT NULL DEFAULT '',
        source_ts INTEGER,
        created_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS memory_item_revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER NOT NULL,
        old_content TEXT,
        new_content TEXT,
        change_reason TEXT NOT NULL DEFAULT '',
        changed_by TEXT NOT NULL DEFAULT 'plugin',
        changed_at INTEGER NOT NULL,
        old_valid_from INTEGER,
        old_valid_to INTEGER,
        new_valid_from INTEGER,
        new_valid_to INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS memory_retrieval_feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_umo TEXT NOT NULL,
        item_id INTEGER,
        topic_id INTEGER,
        query_hash TEXT NOT NULL DEFAULT '',
        query_text TEXT NOT NULL DEFAULT '',
        score REAL NOT NULL DEFAULT 0,
        feedback TEXT NOT NULL DEFAULT 'pending',
        source TEXT NOT NULL DEFAULT 'injection',
        created_at INTEGER NOT NULL,
        reviewed_at INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS memory_session_summaries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_umo TEXT NOT NULL,
        conversation_id TEXT NOT NULL,
        summary TEXT NOT NULL DEFAULT '',
        covered_until_message_id INTEGER NOT NULL DEFAULT 0,
        message_count INTEGER NOT NULL DEFAULT 0,
        content_hash TEXT NOT NULL DEFAULT '',
        updated_at INTEGER NOT NULL,
        UNIQUE(owner_umo, conversation_id)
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
    "CREATE INDEX IF NOT EXISTS idx_mem_items_owner_status ON memory_items(owner_umo, status, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_mem_items_topic ON memory_items(topic_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_mem_items_hash ON memory_items(owner_umo, content_hash)",
    "CREATE INDEX IF NOT EXISTS idx_mem_item_sources_item ON memory_item_sources(item_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_mem_item_revisions_item ON memory_item_revisions(item_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_mem_feedback_owner_time ON memory_retrieval_feedback(owner_umo, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_mem_feedback_item ON memory_retrieval_feedback(item_id, feedback)",
    "CREATE INDEX IF NOT EXISTS idx_mem_session_summary_owner ON memory_session_summaries(owner_umo, updated_at DESC)",
]



def _normalize_memory_item(text):
    value = str(text or '').strip().lower()
    value = re.sub(r'^[\s\-•*·\d.、]+', '', value)
    return re.sub(r'\s+', '', value)


def _insert_memory_item(conn, owner, scope_type, scope_id, topic_id, topic_key, content,
                        item_type='fact', source_type='explicit', importance=.5, confidence=.8,
                        legacy=0, created_at=None, updated_at=None, message_id=None,
                        conversation_id='', source_ts=None):
    content = str(content or '').strip()
    normalized = _normalize_memory_item(content)
    if not normalized:
        return None, False
    import hashlib
    digest = hashlib.sha256(normalized.encode('utf-8')).hexdigest()
    existing = conn.execute(
        "SELECT id FROM memory_items WHERE owner_umo=? AND scope_type=? AND scope_id=? AND topic_id IS ? AND content_hash=? AND status='active' LIMIT 1",
        (str(owner), str(scope_type or 'user'), str(scope_id or ''), topic_id, digest),
    ).fetchone()
    if existing:
        item_id = int(existing[0])
        if message_id is not None:
            conn.execute("INSERT INTO memory_item_sources(item_id,message_id,conversation_id,source_type,source_ts,created_at) VALUES(?,?,?,?,?,?)",
                         (item_id, message_id, str(conversation_id or ''), source_type, source_ts, now_ts()))
        return item_id, False
    ts = int(updated_at or created_at or now_ts())
    cur = conn.execute(
        "INSERT INTO memory_items(owner_umo,scope_type,scope_id,topic_id,topic_key,item_type,content,normalized_key,content_hash,status,source_type,importance,confidence,valid_from,legacy,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,'active',?,?,?,?,?,?,?)",
        (str(owner), str(scope_type or 'user'), str(scope_id or ''), topic_id, str(topic_key or 'other'),
         str(item_type or 'fact'), content, normalized, digest, str(source_type or 'explicit'),
         float(importance or .5), float(confidence or .8), int(source_ts or ts), int(legacy), ts, ts),
    )
    item_id = int(cur.lastrowid)
    conn.execute("INSERT INTO memory_item_revisions(item_id,old_content,new_content,change_reason,changed_by,changed_at) VALUES(?,NULL,?,'create','plugin',?)", (item_id, content, ts))
    conn.execute("INSERT INTO memory_item_sources(item_id,message_id,conversation_id,source_type,source_ts,created_at) VALUES(?,?,?,?,?,?)",
                 (item_id, message_id, str(conversation_id or ''), str(source_type or 'explicit'), source_ts, ts))
    try:
        conn.execute("INSERT INTO memory_item_fts(item_id,owner_umo,body) VALUES(?,?,?)", (item_id, str(owner), " ".join(fts_tokens(content))))
    except Exception:
        pass
    return item_id, True


def create_memory_item(conn, owner, topic_id, content, item_type='fact', source_type='explicit',
                       importance=.5, confidence=.8, message_id=None, conversation_id='',
                       source_ts=None, topic_key=None):
    topic = _topic_row(conn, owner, topic_id=topic_id) if topic_id else None
    if topic_id and topic is None:
        raise ValueError('Memory topic not found')
    return _insert_memory_item(
        conn, owner, (topic or {}).get('scope_type', 'user'), (topic or {}).get('scope_id', ''),
        topic_id, topic_key or (topic or {}).get('topic_key', 'other'), content,
        item_type=item_type, source_type=source_type, importance=importance, confidence=confidence,
        message_id=message_id, conversation_id=conversation_id, source_ts=source_ts,
    )


def search_memory_items(conn, owner, query, limit=30, statuses=('active',), scope_type=None):
    tokens = query_tokens(query, limit=32)
    if not tokens:
        return []
    ids = []
    try:
        match = _fts_query(tokens)
        candidate_cap = min(400, max(120, int(limit) * 8))
        rows = conn.execute("SELECT item_id, bm25(memory_item_fts) AS rank FROM memory_item_fts "
                            "WHERE memory_item_fts MATCH ? AND owner_umo=? ORDER BY rank LIMIT ?",
                            (match, str(owner), candidate_cap)).fetchall()
        # bm25() 在 SQLite FTS5 中越小越相关；这里保留 FTS 顺序，后面按 pinned + bm25 排序。
        ids = [int(r[0]) for r in rows]
    except Exception:
        pass
    if ids:
        ph = ','.join('?' for _ in ids)
        sql = "SELECT * FROM memory_items WHERE owner_umo=? AND id IN (" + ph + ")"
        args = [str(owner)] + ids
    else:
        sql = "SELECT * FROM memory_items WHERE owner_umo=?"
        args = [str(owner)]
        conds=[]
        for token in tokens[:12]:
            conds.append("instr(lower(content),lower(?))>0")
            args.append(token)
        if not conds:
            return []
        sql += " AND (" + ' OR '.join(conds) + ')'
    sql += " AND muted=0 AND (valid_from IS NULL OR valid_from<=?) AND (valid_to IS NULL OR valid_to>=?)"
    args.extend([now_ts(), now_ts()])
    if statuses:
        sql += " AND status IN (" + ','.join('?' for _ in statuses) + ')'
        args.extend(list(statuses))
    if scope_type:
        sql += " AND scope_type=?"
        args.append(str(scope_type))
    if ids:
        # 先取回全部满足状态/静音/有效期过滤的 FTS 候选，再按 pinned + BM25 排序截断，
        # 避免旧的“先按重要度 LIMIT 再算 BM25”把真正最相关的条目截掉。
        results = _rows_to_dicts(conn.execute(sql, args))
        bm25_rank = {item_id: rank for rank, item_id in enumerate(ids)}
        for item in results:
            item["_bm25_rank"] = bm25_rank.get(int(item.get("id") or 0), 10**9)
        results.sort(key=lambda item: (-int(item.get("pinned") or 0),
                                       int(item.get("_bm25_rank", 10**9)),
                                       -float(item.get("importance") or .5),
                                       -int(item.get("updated_at") or 0)))
        return results[:max(1, int(limit))]
    sql += " ORDER BY pinned DESC, importance DESC, updated_at DESC LIMIT ?"
    args.append(max(1, int(limit)))
    return _rows_to_dicts(conn.execute(sql, args))


def topic_ids_with_items(conn, owner, topic_ids):
    """返回已经拥有原子条目的主题 id 集合（只要有条目，整桶正文就不再直接注入）。"""
    ids = sorted({int(x) for x in topic_ids if x is not None})
    out = set()
    for offset in range(0, len(ids), 400):
        chunk = ids[offset:offset + 400]
        ph = ','.join('?' for _ in chunk)
        rows = conn.execute(
            "SELECT DISTINCT topic_id FROM memory_items WHERE owner_umo=? AND topic_id IN (" + ph + ")",
            [str(owner)] + chunk,
        ).fetchall()
        out.update(int(r[0]) for r in rows if r and r[0] is not None)
    return out


def active_items_for_topic(conn, owner, topic_id, limit=60):
    """读取主题下当前有效且未静音的原子条目。"""
    rows = list_memory_items(conn, owner, topic_id=topic_id, statuses=('active',),
                             limit=max(1, min(200, int(limit))))
    now = now_ts()
    out = []
    for row in rows:
        if int(row.get('muted') or 0):
            continue
        valid_from = row.get('valid_from')
        valid_to = row.get('valid_to')
        if valid_from is not None and int(valid_from) > now:
            continue
        if valid_to is not None and int(valid_to) < now:
            continue
        out.append(row)
    return out


def list_memory_items(conn, owner, topic_id=None, topic_key=None, statuses=('active',), limit=100, offset=0):
    sql = "SELECT * FROM memory_items WHERE owner_umo=?"
    args = [str(owner)]
    if topic_id is not None:
        sql += " AND topic_id=?"
        args.append(int(topic_id))
    if topic_key:
        sql += " AND topic_key=?"
        args.append(str(topic_key))
    if statuses:
        sql += " AND status IN (" + ','.join('?' for _ in statuses) + ')'
        args.extend(list(statuses))
    sql += " ORDER BY pinned DESC, importance DESC, updated_at DESC, id DESC LIMIT ? OFFSET ?"
    args.extend([max(1, min(500, int(limit))), max(0, int(offset))])
    return _rows_to_dicts(conn.execute(sql, args))


def replace_memory_item(conn, owner, item_id, content, source_type='explicit', message_id=None,
                        conversation_id='', source_ts=None, reason='fact_update'):
    """替换指定原子事实并保留 superseded_by 版本链。"""
    row = conn.execute("SELECT * FROM memory_items WHERE id=? AND owner_umo=? AND status='active'",
                       (int(item_id), str(owner))).fetchone()
    if row is None:
        return False
    cols = [d[0] for d in conn.execute("SELECT * FROM memory_items LIMIT 0").description]
    old = dict(zip(cols, row))
    topic = _topic_row(conn, owner, topic_id=old.get('topic_id')) if old.get('topic_id') else None
    new_id, created = create_memory_item(conn, owner, old.get('topic_id'), content,
                                         item_type=old.get('item_type') or 'fact',
                                         source_type=source_type, importance=old.get('importance', .5),
                                         confidence=old.get('confidence', .8), message_id=message_id,
                                         conversation_id=conversation_id, source_ts=source_ts,
                                         topic_key=old.get('topic_key'))
    if not created:
        return False
    ts = now_ts()
    conn.execute("UPDATE memory_items SET status='superseded',valid_to=?,superseded_by=?,updated_at=? WHERE id=? AND owner_umo=?",
                 (ts, int(new_id), ts, int(item_id), str(owner)))
    return True


def replace_topic_atom(conn, owner, topic_id, content, source_type='explicit', message_id=None,
                       conversation_id='', source_ts=None, reason='fact_update'):
    """仅在该主题恰有一个有效 atom 时建立替代链；多条事实时拒绝整桶替换。"""
    rows = list_memory_items(conn, owner, topic_id=topic_id, statuses=('active',), limit=3)
    if len(rows) > 1:
        return False
    topic = _topic_row(conn, owner, topic_id=topic_id)
    if topic is None:
        return False
    lines = [x.strip() for x in str(content or '').splitlines() if x.strip()]
    if len(lines) != 1:
        return False
    ts = now_ts()
    new_id, created = create_memory_item(conn, owner, topic_id, lines[0], source_type=source_type,
                                         message_id=message_id, conversation_id=conversation_id,
                                         source_ts=source_ts, topic_key=topic.get('topic_key'))
    if not created:
        return False
    if rows:
        old_id = int(rows[0]['id'])
        conn.execute("UPDATE memory_items SET status='superseded',valid_to=?,superseded_by=?,updated_at=? WHERE id=? AND owner_umo=?",
                     (ts, int(new_id), ts, old_id, str(owner)))
    return True


def update_memory_item(conn, owner, item_id, content, reason='edit', changed_by='user'):
    row = conn.execute("SELECT * FROM memory_items WHERE id=? AND owner_umo=?", (int(item_id), str(owner))).fetchone()
    if row is None:
        raise ValueError('Memory item not found')
    cols=[d[0] for d in conn.execute("SELECT * FROM memory_items LIMIT 0").description]
    item=dict(zip(cols,row))
    new=str(content or '').strip()
    if not new:
        raise ValueError('Empty memory item')
    if new == str(item.get('content') or ''):
        return False
    normalized=_normalize_memory_item(new)
    import hashlib
    digest=hashlib.sha256(normalized.encode('utf-8')).hexdigest()
    ts=now_ts()
    conn.execute("INSERT INTO memory_item_revisions(item_id,old_content,new_content,change_reason,changed_by,changed_at) VALUES(?,?,?,?,?,?)",
                 (int(item_id), item['content'], new, str(reason)[:200], str(changed_by)[:80], ts))
    conn.execute("UPDATE memory_items SET content=?,normalized_key=?,content_hash=?,updated_at=? WHERE id=? AND owner_umo=?",
                 (new, normalized, digest, ts, int(item_id), str(owner)))
    try:
        conn.execute("DELETE FROM memory_item_fts WHERE item_id=?", (int(item_id),))
        conn.execute("INSERT INTO memory_item_fts(item_id,owner_umo,body) VALUES(?,?,?)", (int(item_id),str(owner)," ".join(fts_tokens(new))))
    except Exception:
        pass
    return True


def ensure_schema(conn):
    """向前兼容创建记忆表；每次结构升级前先做 SQLite 在线备份。"""
    try:
        existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # v1.6.45 会新增原始聊天 FTS、情景摘要、反馈与向量 BLOB 列。
        # 已拥有 memory_items 的 1.6.44 数据库同样必须先备份，不能只依赖 1.6.33 旧备份。
        if existing.intersection({"messages", "memory_topics", "memory_items"}):
            marker = None
            if "memory_meta" in existing:
                try:
                    marker = conn.execute(
                        "SELECT value FROM memory_meta WHERE owner_umo='' AND key='__schema_v1645_backup__'"
                    ).fetchone()
                except Exception:
                    marker = None
            if not marker:
                db_rows = conn.execute("PRAGMA database_list").fetchall()
                db_path = str(db_rows[0][2] or '') if db_rows else ''
                if db_path and db_path != ':memory:':
                    backup_path = db_path + '.pre-1.6.45.bak'
                    if not os.path.exists(backup_path):
                        backup_conn = sqlite3.connect(backup_path)
                        try:
                            conn.backup(backup_conn)
                        finally:
                            backup_conn.close()
        if 'memory_topics' in existing and 'memory_items' not in existing:
            db_rows = conn.execute("PRAGMA database_list").fetchall()
            db_path = str(db_rows[0][2] or '') if db_rows else ''
            if db_path and db_path != ':memory:':
                backup_path = db_path + '.pre-1.6.33.bak'
                if not os.path.exists(backup_path):
                    backup_conn = sqlite3.connect(backup_path)
                    try:
                        conn.backup(backup_conn)
                    finally:
                        backup_conn.close()
    except Exception as exc:
        # 有磁盘数据库且存在聊天/记忆数据时，备份失败必须中止 schema 变更。
        try:
            existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            db_rows = conn.execute("PRAGMA database_list").fetchall()
            db_path = str(db_rows[0][2] or '') if db_rows else ''
            if db_path and db_path != ':memory:' and existing.intersection({"messages", "memory_topics", "memory_items"}):
                raise RuntimeError("1.6.45 数据库升级前备份失败，已停止 schema 变更：%s" % exc) from exc
            if 'memory_topics' in existing and 'memory_items' not in existing:
                raise RuntimeError('1.6.33 原子记忆迁移前备份失败，已停止 schema 变更') from exc
        except RuntimeError:
            raise
        except Exception:
            pass
    for stmt in _SCHEMA_STATEMENTS:
        conn.execute(stmt)
    # v1.6.1：版本历史补充主题名称前后值。只追加可空列，不改写旧记录。
    revision_columns = {row[1] for row in conn.execute("PRAGMA table_info(memory_revisions)")}
    if "old_topic_name" not in revision_columns:
        conn.execute("ALTER TABLE memory_revisions ADD COLUMN old_topic_name TEXT")
    if "new_topic_name" not in revision_columns:
        conn.execute("ALTER TABLE memory_revisions ADD COLUMN new_topic_name TEXT")
    item_revision_columns = {row[1] for row in conn.execute("PRAGMA table_info(memory_item_revisions)")}
    for col in ("old_valid_from", "old_valid_to", "new_valid_from", "new_valid_to"):
        if col not in item_revision_columns:
            conn.execute("ALTER TABLE memory_item_revisions ADD COLUMN " + col + " INTEGER")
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
    # 原子记忆 FTS5：与旧主题索引并存，失败时保留 SQL 兼容检索。
    item_fts_ok = 1
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memory_item_fts USING fts5(item_id UNINDEXED, owner_umo UNINDEXED, body)")
    except Exception:
        item_fts_ok = 0
    try:
        conn.execute("INSERT OR REPLACE INTO memory_meta(owner_umo,key,value) VALUES('', '__item_fts__', ?)", (str(item_fts_ok),))
    except Exception:
        pass
    # v1.6.45: float32 BLOB 向量列。保留 vector_json 作为回滚/兼容副本。
    # 只在本列首次新增时回填旧 JSON 向量（启动迁移一次），避免每次 _db 校验都全表扫描。
    try:
        emb_cols = {r[1] for r in conn.execute("PRAGMA table_info(memory_embeddings)")}
        if "vector_blob" not in emb_cols:
            conn.execute("ALTER TABLE memory_embeddings ADD COLUMN vector_blob BLOB")
            import json as _json
            for topic_id, dimension, vector_json in conn.execute(
                    "SELECT topic_id, dimension, vector_json FROM memory_embeddings WHERE vector_blob IS NULL").fetchall():
                try:
                    values = [float(x) for x in _json.loads(vector_json or "[]")]
                    if values and len(values) == int(dimension or 0):
                        conn.execute("UPDATE memory_embeddings SET vector_blob=? WHERE topic_id=?",
                                     (struct.pack("<%sf" % len(values), *values), int(topic_id)))
                except Exception:
                    continue
    except Exception:
        pass
    # v1.6.45: 原始聊天 FTS5。按 Python 预分词写入以改善中文检索；索引是可重建副本。
    # 注意：这里只创建表和补建摘要索引，不在每次 ensure_schema 后台/请求路径里同步聊天，
    # 原始聊天由 organize_tick 的 lifecycle 维护按批增量索引，搜索时再按需同步 200 条。
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS message_fts USING fts5(message_id UNINDEXED, conversation_id UNINDEXED, role UNINDEXED, body)")
        conn.execute("CREATE TABLE IF NOT EXISTS message_fts_state (id INTEGER PRIMARY KEY CHECK(id=1), last_id INTEGER NOT NULL DEFAULT 0)")
        conn.execute("INSERT OR IGNORE INTO message_fts_state(id,last_id) VALUES(1,0)")
        summary_fts_existed = "memory_session_summary_fts" in existing
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memory_session_summary_fts USING fts5(summary_id UNINDEXED, owner_umo UNINDEXED, body)")
        if not summary_fts_existed:
            for summary_id, summary_owner, summary in conn.execute(
                    "SELECT id,owner_umo,summary FROM memory_session_summaries").fetchall():
                if conn.execute("SELECT 1 FROM memory_session_summary_fts WHERE summary_id=? LIMIT 1", (str(summary_id),)).fetchone():
                    continue
                conn.execute("INSERT INTO memory_session_summary_fts(summary_id,owner_umo,body) VALUES(?,?,?)",
                             (str(summary_id), str(summary_owner), " ".join(fts_tokens(summary))))
        conn.execute("INSERT OR REPLACE INTO memory_meta(owner_umo,key,value) VALUES('', '__message_fts__', '1')")
    except Exception:
        try:
            conn.execute("INSERT OR REPLACE INTO memory_meta(owner_umo,key,value) VALUES('', '__message_fts__', '0')")
        except Exception:
            pass
    # 幂等、保守的旧数据迁移：仅将单行主题作为一个 legacy atom 建立索引；
    # 多行/复杂主题不猜测拆分，原文完整保留并继续由旧主题检索兜底。
    try:
        rows = conn.execute(
            "SELECT t.* FROM memory_topics t WHERE NOT EXISTS "
            "(SELECT 1 FROM memory_items i WHERE i.topic_id=t.id) AND t.status='active'"
        ).fetchall()
        cols = [d[0] for d in conn.execute("SELECT * FROM memory_topics LIMIT 0").description]
        for raw in rows:
            topic = dict(zip(cols, raw))
            body = str(topic.get('content') or '').strip()
            lines = [x.strip() for x in body.splitlines() if x.strip()]
            if len(lines) != 1:
                continue
            # 尽量保留原本的来源类型、原始消息链接与来源时间，不把 explicit 一律降级成 observed。
            src = conn.execute(
                "SELECT message_id, conversation_id, source_type, created_at FROM memory_sources "
                "WHERE memory_id=? ORDER BY id DESC LIMIT 1", (int(topic['id']),)
            ).fetchone()
            src_message_id = src[0] if src else None
            src_conv = str(src[1] or '') if src else ''
            src_type = str(src[2] or '').strip() if src and src[2] else 'observed'
            src_ts = None
            if src:
                try:
                    src_ts = int(src[3]) if src[3] else None
                except (TypeError, ValueError):
                    src_ts = None
            _insert_memory_item(
                conn, topic['owner_umo'], topic.get('scope_type') or 'user', topic.get('scope_id') or '',
                topic['id'], topic.get('topic_key') or 'other', lines[0],
                item_type='fact', source_type=src_type, importance=topic.get('importance', .5),
                confidence=topic.get('confidence', .8), legacy=1,
                created_at=topic.get('created_at'), updated_at=topic.get('updated_at'),
                message_id=src_message_id, conversation_id=src_conv, source_ts=src_ts,
            )
    except Exception:
        # 迁移失败不得影响原有主题库的可读性；下次 ensure_schema 可安全重试。
        pass
    # 只有完整执行到此处才写入备份标记；下一次启动可以识别迁移完成。
    try:
        conn.execute(
            "INSERT OR REPLACE INTO memory_meta(owner_umo,key,value) VALUES('', '__schema_v1645_backup__', '1')"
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
                 detail="", ts=None, source_ts=None):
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
        (mid, message_id, str(conversation_id or ""), source_type or "explicit",
         str(detail or "")[:500], int(source_ts or ts)),
    )
    _fts_upsert(conn, mid, owner, name, content, summary)
    # 新建的单条事实直接进入原子层；多行旧式主题不猜测拆分。
    _lines = [x.strip() for x in str(content or '').splitlines() if x.strip()]
    if len(_lines) == 1:
        _insert_memory_item(conn, owner, scope_type, scope_id, mid, key, _lines[0],
                            source_type=source_type, importance=importance, confidence=confidence,
                            message_id=message_id, conversation_id=conversation_id, source_ts=source_ts or ts)
    return mid, True


def _topic_content_lines(content):
    """把主题正文拆成去重后的行（仅按换行拆；插件自身追加的行都以 '- ' 开头）。"""
    out = []
    seen = set()
    for raw in str(content or '').splitlines():
        line = re.sub(r'^[\s\-•*·\d.、]+', '', raw).strip()
        if not line:
            continue
        norm = _normalize_memory_item(line)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append((line, norm))
    return out


def _sync_topic_atoms(conn, owner, topic_id, content, source_type="explicit", message_id=None,
                      conversation_id="", source_ts=None, importance=0.5, confidence=0.8,
                      ts=None, allow_split=True):
    """让主题正文与原子条目保持一致：新行建条目、消失的行标记 superseded、静音条目原样保留。

    返回 {"created": [...], "superseded": [...]}。任何主题正文写入（update_topic）都会经过这里，
    避免自动更新、冲突接受、版本恢复等路径出现“主题已改、原子层仍是旧内容”。
    """
    row = _topic_row(conn, owner, topic_id=topic_id)
    if row is None:
        return {"created": [], "superseded": []}
    ts = int(ts or now_ts())
    lines = _topic_content_lines(content)
    has_any = conn.execute(
        "SELECT 1 FROM memory_items WHERE owner_umo=? AND topic_id=? LIMIT 1",
        (str(owner), int(topic_id)),
    ).fetchone() is not None
    # 老的多行主题首次只在迁移时保持只读原文；一旦发生新的写入/编辑，就按插件自己的行边界完整转条目。
    if not has_any and len(lines) > 1 and not allow_split:
        return {"created": [], "superseded": []}
    if not lines and not has_any:
        return {"created": [], "superseded": []}

    active = list_memory_items(conn, owner, topic_id=topic_id, statuses=('active',), limit=500)
    active_by_norm = {}
    muted_norms = set()
    for atom in active:
        norm = _normalize_memory_item(atom.get('content'))
        if not norm:
            continue
        active_by_norm[norm] = atom
        if int(atom.get('muted') or 0):
            muted_norms.add(norm)
    line_norms = {norm for _line, norm in lines}

    superseded = []
    for norm, atom in active_by_norm.items():
        if norm in muted_norms:
            continue  # 用户静音的条目保持静音，不被正文同步复活或删除
        if norm in line_norms:
            continue
        cur = conn.execute(
            "UPDATE memory_items SET status='superseded', valid_to=?, updated_at=? "
            "WHERE id=? AND owner_umo=? AND status='active'",
            (ts, ts, int(atom['id']), str(owner)),
        )
        if cur.rowcount:
            superseded.append(int(atom['id']))

    kept_norms = muted_norms | (set(active_by_norm) & line_norms)
    created = []
    for line, norm in lines:
        if norm in kept_norms:
            continue
        item_id, made = _insert_memory_item(
            conn, owner, row.get('scope_type') or 'user', row.get('scope_id') or '',
            int(topic_id), row.get('topic_key') or 'other', line,
            source_type=source_type or 'explicit', importance=importance,
            confidence=confidence, message_id=message_id, conversation_id=conversation_id,
            source_ts=source_ts or ts, created_at=ts, updated_at=ts,
        )
        if item_id:
            kept_norms.add(norm)
            if made:
                created.append(int(item_id))
    if len(superseded) == 1 and len(created) == 1:
        conn.execute(
            "UPDATE memory_items SET superseded_by=? WHERE id=? AND owner_umo=?",
            (int(created[0]), int(superseded[0]), str(owner)),
        )
    return {"created": created, "superseded": superseded}


def refresh_topic_from_items(conn, owner, topic_id, changed_by='user', reason='item_sync', ts=None):
    """把主题正文镜像重建为当前 active 且未静音的原子条目（条目操作后的显示与后续同步都以此为准）。"""
    row = _topic_row(conn, owner, topic_id=topic_id)
    if row is None:
        return False
    ts = int(ts or now_ts())
    atoms = active_items_for_topic(conn, owner, topic_id, limit=500)
    content = "\n".join(str(a.get('content') or '').strip() for a in atoms if str(a.get('content') or '').strip())
    old_content = str(row.get('content') or '')
    if content == old_content:
        return False
    new_summary = _short_summary(content) if content else ''
    new_name = row.get('topic_name')
    conn.execute(
        "INSERT INTO memory_revisions(memory_id, old_content, new_content, change_reason, changed_by, changed_at, "
        "old_topic_name, new_topic_name) VALUES(?,?,?,?,?,?,?,?)",
        (int(topic_id), old_content, content, str(reason or 'item_sync')[:200], str(changed_by or 'user')[:80],
         ts, new_name, new_name),
    )
    conn.execute(
        "UPDATE memory_topics SET content=?, summary=?, updated_at=? WHERE id=? AND owner_umo=?",
        (content, new_summary, ts, int(topic_id), str(owner)),
    )
    _fts_upsert(conn, int(topic_id), owner, new_name, content, new_summary)
    try:
        conn.execute("DELETE FROM memory_embeddings WHERE topic_id=? AND owner_umo=?",
                     (int(topic_id), str(owner)))
    except Exception:
        pass
    return True


def update_topic(conn, owner, topic_id, new_content, reason="update", changed_by="plugin",
                 source_type="explicit", message_id=None, conversation_id="", detail="",
                 summary=None, importance=None, confidence=None, topic_name=None, ts=None, source_ts=None):
    """更新主题正文，旧版本写入 memory_revisions，并记录来源；同时同步原子条目层。返回是否发生变更。"""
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
        (int(topic_id), message_id, str(conversation_id or ""), source_type or "explicit",
         str(detail or "")[:500], int(source_ts or ts)),
    )
    _fts_upsert(conn, topic_id, owner, new_name, new_content, new_summary)
    # 内容变更后旧向量立即失效；新向量由后台/查询时惰性重建。
    try:
        conn.execute("DELETE FROM memory_embeddings WHERE topic_id=? AND owner_umo=?",
                     (int(topic_id), str(owner)))
    except Exception:
        pass
    # 单一写入口：所有主题正文变化（抽取更新、冲突接受、版本恢复、模型整理、手动编辑）都同步原子层。
    try:
        _sync_topic_atoms(
            conn, owner, int(topic_id), new_content,
            source_type=source_type or "explicit", message_id=message_id,
            conversation_id=conversation_id, source_ts=source_ts or ts,
            importance=new_importance, confidence=new_confidence, ts=ts,
        )
    except Exception:
        # 同步异常不能静默丢弃主题更新，但必须回滚到调用方决定；这里直接抛出交给事务处理。
        raise
    return True


def append_to_topic(conn, owner, topic_id, line, source_type="observed", message_id=None,
                    conversation_id="", reason="append", detail="", ts=None, source_ts=None):
    """向主题追加一条新信息（按行去重，已存在则不追加）。返回 'appended' | 'duplicate'。"""
    row = _topic_row(conn, owner, topic_id=topic_id)
    if row is None or row.get("status") == "deleted":
        raise ValueError("Memory not found")
    line = " ".join(str(line or "").split()).strip()
    if not line:
        return "duplicate"
    old = str(row.get("content") or "")
    # 先按行做规范化去重，避免空白、列表符号差异造成重复。
    target = _normalize_memory_item(line)
    existing_lines = [_normalize_memory_item(x) for x in old.splitlines() if _normalize_memory_item(x)]
    if target and target in existing_lines:
        return "duplicate"
    new_content = (old + "\n- " + line) if old.strip() else line
    # update_topic 内统一同步原子条目：已存在条目按行保留/新增，不会重复建条目。
    update_topic(conn, owner, topic_id, new_content, reason=reason, source_type=source_type,
                 message_id=message_id, conversation_id=conversation_id, detail=detail,
                 summary=_short_summary(new_content), ts=ts, source_ts=source_ts)
    return "appended"


def topic_source_quality(conn, owner, topic_ids):
    """批量统计主题来源数量与来源类型，作为二次排序的证据质量信号。"""
    ids = sorted({int(x) for x in topic_ids if x is not None})
    if not ids:
        return {}
    out = {}
    labels = ("explicit", "observed", "inferred")
    for offset in range(0, len(ids), 400):
        chunk = ids[offset:offset + 400]
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT s.memory_id, COUNT(*), "
            "SUM(CASE WHEN s.source_type='explicit' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN s.source_type='observed' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN s.source_type='inferred' THEN 1 ELSE 0 END) "
            "FROM memory_sources s JOIN memory_topics t ON t.id=s.memory_id "
            "WHERE t.owner_umo=? AND s.memory_id IN (" + ph + ") GROUP BY s.memory_id",
            [str(owner)] + chunk,
        ).fetchall()
        for row in rows:
            counts = {k: int(v or 0) for k, v in zip(labels, row[2:5])}
            total = int(row[1] or 0)
            quality = ((counts["explicit"] * 1.0 + counts["observed"] * 0.78
                        + counts["inferred"] * 0.42) / float(total)) if total else 0.35
            out[int(row[0])] = {"count": total, "types": counts, "quality": quality}
    return out


def _contexts_from_sources(conn, sources, limit=2, radius=1, max_chars=220):
    """来源列表 -> 原始消息与同会话相邻消息；严格按 conversation_id 限定，不跨会话拼接。"""
    out = []
    seen = set()
    radius = max(0, min(2, int(radius)))
    max_chars = max(80, min(600, int(max_chars)))
    for source in sources:
        raw_id = source.get("message_id")
        if raw_id is None:
            continue
        anchor = None
        try:
            anchor = conn.execute(
                "SELECT id, conversation_id, role, text, ts FROM messages WHERE id=?",
                (int(raw_id),),
            ).fetchone()
        except Exception:
            anchor = None
        if anchor is None:
            # 兼容早期保存的平台消息 ID。
            try:
                anchor = conn.execute(
                    "SELECT id, conversation_id, role, text, ts FROM messages "
                    "WHERE source_message_id=? ORDER BY id DESC LIMIT 1", (str(raw_id),),
                ).fetchone()
            except Exception:
                anchor = None
        if anchor is None:
            continue
        anchor_id, anchor_conv_id, _role, _text, _ts = anchor
        source_conv_id = str(source.get("conversation_id") or "")
        anchor_conv_id = str(anchor_conv_id or "")
        # 旧数据若出现来源行与来源会话不一致，宁可不展示上下文，也不跨会话拼接。
        if source_conv_id and anchor_conv_id and source_conv_id != anchor_conv_id:
            continue
        conv_id = anchor_conv_id or source_conv_id
        if not conv_id or int(anchor_id) in seen:
            continue
        seen.add(int(anchor_id))
        try:
            before = conn.execute(
                "SELECT id, conversation_id, role, text, ts FROM messages "
                "WHERE conversation_id=? AND id<? ORDER BY id DESC LIMIT ?",
                (conv_id, int(anchor_id), radius),
            ).fetchall() if radius else []
            after = conn.execute(
                "SELECT id, conversation_id, role, text, ts FROM messages "
                "WHERE conversation_id=? AND id>? ORDER BY id ASC LIMIT ?",
                (conv_id, int(anchor_id), radius),
            ).fetchall() if radius else []
        except Exception:
            before, after = [], []
        rows = list(reversed(before)) + [anchor] + list(after)
        messages = []
        used = 0
        for row in rows:
            msg_id, _cid, role, text, ts = row
            text = " ".join(str(text or "").split())
            if not text:
                continue
            text = text[:max_chars]
            role_label = "主人" if str(role or "") == "user" else "助手"
            line = {"message_id": int(msg_id), "role": str(role or ""),
                    "role_label": role_label, "text": text, "ts": ts,
                    "is_source": int(msg_id) == int(anchor_id)}
            cost = len(text) + 8
            if messages and used + cost > max_chars * (radius * 2 + 1):
                break
            messages.append(line)
            used += cost
        if messages:
            out.append({
                "source_id": source.get("id"), "message_id": int(anchor_id),
                "conversation_id": conv_id, "source_type": source.get("source_type"),
                "created_at": source.get("created_at"), "messages": messages,
            })
        if len(out) >= max(1, int(limit)):
            break
    return out


def source_contexts(conn, memory_id, limit=2, radius=1, max_chars=220):
    """读取主题来源消息及同一会话相邻消息。"""
    try:
        sources = list_sources(conn, memory_id, limit=max(1, min(20, int(limit) * 3)))
    except Exception:
        return []
    return _contexts_from_sources(conn, sources, limit=limit, radius=radius, max_chars=max_chars)


def item_source_contexts(conn, item_id, limit=2, radius=1, max_chars=220):
    """读取原子条目的来源消息及同会话相邻消息（证据回溯用）。"""
    try:
        rows = conn.execute(
            "SELECT id, message_id, conversation_id, source_type, source_ts, created_at "
            "FROM memory_item_sources WHERE item_id=? ORDER BY id DESC LIMIT ?",
            (int(item_id), max(1, min(20, int(limit) * 3))),
        ).fetchall()
    except Exception:
        return []
    sources = []
    for row in rows:
        sources.append({
            "id": row[0], "message_id": row[1], "conversation_id": row[2],
            "source_type": row[3], "created_at": row[5] if len(row) > 5 else None,
        })
    return _contexts_from_sources(conn, sources, limit=limit, radius=radius, max_chars=max_chars)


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
        "SELECT e.topic_id, e.dimension, e.content_hash, e.vector_json, e.vector_blob FROM memory_embeddings e "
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
    blob = struct.pack("<%sf" % len(values), *values)
    conn.execute(
        "INSERT INTO memory_embeddings(topic_id, owner_umo, provider_id, model_fingerprint, "
        "dimension, content_hash, vector_json, vector_blob, indexed_at) VALUES(?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(topic_id) DO UPDATE SET owner_umo=excluded.owner_umo, "
        "provider_id=excluded.provider_id, model_fingerprint=excluded.model_fingerprint, "
        "dimension=excluded.dimension, content_hash=excluded.content_hash, "
        "vector_json=excluded.vector_json, vector_blob=excluded.vector_blob, indexed_at=excluded.indexed_at",
        (int(topic_id), str(owner), str(provider_id), str(model_fingerprint),
         len(values), str(content_hash), _json.dumps(values, separators=(",", ":")), blob,
         int(ts or now_ts())),
    )


def decode_embedding_vector(row):
    """优先从 float32 BLOB 解码；兼容旧版 JSON 向量。"""
    blob = row.get("vector_blob") if isinstance(row, dict) else None
    dim = int(row.get("dimension") or 0) if isinstance(row, dict) else 0
    if blob:
        raw = bytes(blob)
        if dim > 0 and len(raw) == dim * 4:
            return list(struct.unpack("<%sf" % dim, raw))
        raise ValueError("embedding blob dimension mismatch")
    import json as _json
    return [float(x) for x in _json.loads((row or {}).get("vector_json") or "[]")]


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
        "LEFT JOIN messages m ON m.id=s.message_id AND "
        "(s.conversation_id IS NULL OR s.conversation_id='' OR m.conversation_id=s.conversation_id) "
        "WHERE COALESCE(NULLIF(m.ts, 0), s.created_at)>=? AND COALESCE(NULLIF(m.ts, 0), s.created_at)<?",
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
            "SELECT s.memory_id, MIN(COALESCE(NULLIF(m.ts, 0), s.created_at)), MAX(COALESCE(NULLIF(m.ts, 0), s.created_at)) "
            "FROM memory_sources s JOIN memory_topics t ON t.id=s.memory_id "
            "LEFT JOIN messages m ON m.id=s.message_id AND "
            "(s.conversation_id IS NULL OR s.conversation_id='' OR m.conversation_id=s.conversation_id) "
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


def sync_message_fts(conn, batch_size=500):
    """按递增 message id 惰性补建原始聊天 FTS5 索引；不扫描/重写聊天正文表。"""
    try:
        state = conn.execute("SELECT last_id FROM message_fts_state WHERE id=1").fetchone()
        last_id = int(state[0] or 0) if state else 0
        rows = conn.execute(
            "SELECT id, conversation_id, role, text FROM messages WHERE id>? ORDER BY id LIMIT ?",
            (last_id, max(1, min(5000, int(batch_size or 500)))),
        ).fetchall()
        if not rows:
            return 0
        records = []
        for mid, conv, role, body in rows:
            tokens = " ".join(fts_tokens(body))
            if not tokens:
                tokens = str(body or "")[:200]
            records.append((int(mid), str(conv or ""), str(role or ""), tokens))
        conn.executemany(
            "INSERT OR REPLACE INTO message_fts(message_id,conversation_id,role,body) VALUES(?,?,?,?)",
            records,
        )
        new_last = max(int(r[0]) for r in rows)
        conn.execute("UPDATE message_fts_state SET last_id=? WHERE id=1", (new_last,))
        return len(records)
    except Exception:
        return 0


def message_fts_progress(conn):
    try:
        row = conn.execute("SELECT last_id FROM message_fts_state WHERE id=1").fetchone()
        indexed = int(row[0] or 0) if row else 0
        total = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] or 0)
        maximum = int(conn.execute("SELECT COALESCE(MAX(id),0) FROM messages").fetchone()[0] or 0)
        return {"indexed_through": indexed, "total": total, "max_id": maximum,
                "complete": indexed >= maximum}
    except Exception:
        return {"indexed_through": 0, "total": 0, "max_id": 0, "complete": False}


def search_raw_messages(conn, query, limit=20):
    """用原始聊天 FTS5/BM25 搜索；尚未建索引的尾部消息临时用字面匹配兜底。"""
    q = str(query or "").strip()
    if not q:
        return []
    limit = max(1, min(100, int(limit)))
    sync_message_fts(conn, batch_size=200)
    tokens = query_tokens(q, limit=24)
    indexed_rows = []
    if tokens:
        try:
            match = _fts_query(tokens)
            indexed_rows = _rows_to_dicts(conn.execute(
                "SELECT m.id,m.conversation_id,m.role,m.text,m.ts,bm25(message_fts) AS rank "
                "FROM message_fts f JOIN messages m ON m.id=CAST(f.message_id AS INTEGER) "
                "WHERE message_fts MATCH ? ORDER BY rank,m.ts DESC,m.id DESC LIMIT ?",
                (match, max(limit * 4, limit)),
            ))
        except Exception:
            indexed_rows = []
    # 对尚未建立索引的后续消息做有界回退，索引完成后该分支为空。
    try:
        progress = message_fts_progress(conn)
        tail = []
        if not progress["complete"]:
            tail = _rows_to_dicts(conn.execute(
                "SELECT id,conversation_id,role,text,ts FROM messages WHERE id>? "
                "AND instr(lower(text),lower(?))>0 ORDER BY ts DESC,id DESC LIMIT ?",
                (progress["indexed_through"], q, limit),
            ))
    except Exception:
        tail = []
    combined = {int(x["id"]): x for x in indexed_rows}
    for item in tail:
        item.setdefault("rank", 999.0)
        combined.setdefault(int(item["id"]), item)
    if not combined:
        # FTS5 不可用或 query token 化失败时安全回退全文字面匹配。
        return _rows_to_dicts(conn.execute(
            "SELECT id,conversation_id,role,text,ts FROM messages "
            "WHERE instr(lower(text),lower(?))>0 ORDER BY ts DESC,id DESC LIMIT ?",
            (q.lower(), limit),
        ))
    return sorted(combined.values(), key=lambda x: (float(x.get("rank", 999.0)), -float(x.get("ts") or 0), -int(x.get("id") or 0)))[:limit]


def restore_memory_item_revision(conn, owner, revision_id):
    """恢复原子条目历史版本；写入反向修订记录，不覆盖审计历史。"""
    row = conn.execute(
        "SELECT r.*,i.owner_umo,i.topic_id,i.content AS current_content,i.valid_from AS current_valid_from,"
        "i.valid_to AS current_valid_to FROM memory_item_revisions r "
        "JOIN memory_items i ON i.id=r.item_id WHERE r.id=? AND i.owner_umo=?",
        (int(revision_id), str(owner)),
    ).fetchone()
    if row is None:
        return {"changed": False, "error": "原子记忆历史版本不存在"}
    cols = [d[0] for d in conn.execute(
        "SELECT r.*,i.owner_umo,i.topic_id,i.content AS current_content,i.valid_from AS current_valid_from,"
        "i.valid_to AS current_valid_to FROM memory_item_revisions r "
        "JOIN memory_items i ON i.id=r.item_id LIMIT 0").description]
    rec = dict(zip(cols, row))
    old_content = str(rec.get("old_content") or "").strip()
    if not old_content:
        return {"changed": False, "error": "该历史版本没有可恢复的正文"}
    reason = str(rec.get("change_reason") or "")
    current_start = rec.get("current_valid_from")
    current_end = rec.get("current_valid_to")
    target_start, target_end = current_start, current_end
    if reason == "validity_change":
        target_start = rec.get("old_valid_from")
        target_end = rec.get("old_valid_to")
    if target_start is not None and target_end is not None and int(target_end) < int(target_start):
        return {"changed": False, "error": "历史有效期不合法，拒绝恢复"}
    item_id = int(rec["item_id"])
    current_content = str(rec.get("current_content") or "")
    if current_content == old_content and current_start == target_start and current_end == target_end:
        return {"changed": False, "item_id": item_id, "topic_id": rec.get("topic_id")}
    ts = now_ts()
    conn.execute(
        "INSERT INTO memory_item_revisions(item_id,old_content,new_content,change_reason,changed_by,changed_at,"
        "old_valid_from,old_valid_to,new_valid_from,new_valid_to) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (item_id, current_content, old_content, "restore_revision:%s" % int(revision_id), "user", ts,
         current_start, current_end, target_start, target_end),
    )
    normalized = _normalize_memory_item(old_content)
    import hashlib
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    conn.execute(
        "UPDATE memory_items SET content=?,normalized_key=?,content_hash=?,valid_from=?,valid_to=?,updated_at=? "
        "WHERE id=? AND owner_umo=?",
        (old_content, normalized, digest, target_start, target_end, ts, item_id, str(owner)),
    )
    try:
        conn.execute("DELETE FROM memory_item_fts WHERE item_id=?", (item_id,))
        conn.execute("INSERT INTO memory_item_fts(item_id,owner_umo,body) VALUES(?,?,?)",
                     (item_id, str(owner), " ".join(fts_tokens(old_content))))
    except Exception:
        pass
    return {"changed": True, "item_id": item_id, "topic_id": rec.get("topic_id")}


def set_memory_item_validity(conn, owner, item_id, valid_from=None, valid_to=None, changed_by="user"):
    """设置单条记忆生效区间，并在条目版本表记录区间变更。"""
    start = int(valid_from) if valid_from not in (None, "") else None
    end = int(valid_to) if valid_to not in (None, "") else None
    if start is not None and end is not None and end < start:
        raise ValueError("valid_to 不能早于 valid_from")
    row = conn.execute(
        "SELECT content,valid_from,valid_to FROM memory_items WHERE id=? AND owner_umo=?",
        (int(item_id), str(owner)),
    ).fetchone()
    if row is None:
        return False
    old_content, old_start, old_end = row
    if old_start == start and old_end == end:
        return False
    ts = now_ts()
    conn.execute(
        "INSERT INTO memory_item_revisions(item_id,old_content,new_content,change_reason,changed_by,changed_at,"
        "old_valid_from,old_valid_to,new_valid_from,new_valid_to) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (int(item_id), str(old_content or ""), str(old_content or ""), "validity_change",
         str(changed_by or "user")[:80], ts, old_start, old_end, start, end),
    )
    cur = conn.execute(
        "UPDATE memory_items SET valid_from=?,valid_to=?,updated_at=? WHERE id=? AND owner_umo=?",
        (start, end, ts, int(item_id), str(owner)),
    )
    return cur.rowcount > 0


def merge_exact_duplicate_items(conn, owner, limit=50):
    """安全合并跨主题完全相同的原子事实；保留来源、修订和 superseded_by 链。"""
    groups = conn.execute(
        "SELECT scope_type,scope_id,content_hash,valid_from,valid_to,COUNT(*) FROM memory_items "
        "WHERE owner_umo=? AND status='active' AND muted=0 AND content_hash!='' "
        "AND (valid_from IS NULL OR valid_from<=?) AND (valid_to IS NULL OR valid_to>=?) "
        "GROUP BY scope_type,scope_id,content_hash,valid_from,valid_to HAVING COUNT(*)>1 LIMIT ?",
        (str(owner), now_ts(), now_ts(), max(1, min(200, int(limit)))),
    ).fetchall()
    merged = 0
    touched_topics = set()
    ts = now_ts()
    for scope_type, scope_id, digest, valid_from, valid_to, _count in groups:
        rows = _rows_to_dicts(conn.execute(
            "SELECT * FROM memory_items WHERE owner_umo=? AND scope_type=? AND scope_id=? "
            "AND content_hash=? AND valid_from IS ? AND valid_to IS ? AND status='active' AND muted=0 "
            "ORDER BY pinned DESC,importance DESC,confidence DESC,created_at ASC,id ASC",
            (str(owner), str(scope_type), str(scope_id), str(digest), valid_from, valid_to),
        ))
        if len(rows) < 2:
            continue
        canonical = rows[0]
        canonical_id = int(canonical["id"])
        for duplicate in rows[1:]:
            duplicate_id = int(duplicate["id"])
            if duplicate_id == canonical_id:
                continue
            # 来源证据合并到保留条目，旧来源行也继续留在原条目，避免审计断链。
            conn.execute(
                "INSERT INTO memory_item_sources(item_id,message_id,conversation_id,source_type,detail,source_ts,created_at) "
                "SELECT ?,message_id,conversation_id,source_type,detail,source_ts,created_at "
                "FROM memory_item_sources WHERE item_id=?",
                (canonical_id, duplicate_id),
            )
            conn.execute(
                "INSERT INTO memory_item_revisions(item_id,old_content,new_content,change_reason,changed_by,changed_at) "
                "VALUES(?,?,?,?,?,?)",
                (duplicate_id, duplicate.get("content"), duplicate.get("content"),
                 "exact_duplicate_merge", "plugin", ts),
            )
            conn.execute(
                "UPDATE memory_items SET status='superseded',superseded_by=?,updated_at=? "
                "WHERE id=? AND owner_umo=? AND status='active'",
                (canonical_id, ts, duplicate_id, str(owner)),
            )
            if canonical.get("topic_id") is not None:
                touched_topics.add(int(canonical["topic_id"]))
            if duplicate.get("topic_id") is not None:
                touched_topics.add(int(duplicate["topic_id"]))
            merged += 1
    for topic_id in touched_topics:
        refresh_topic_from_items(conn, owner, topic_id, changed_by="plugin", reason="exact_duplicate_merge", ts=ts)
    return {"merged": merged, "topics_updated": len(touched_topics)}


def record_retrieval_feedback(conn, owner, item_id=None, topic_id=None, query="", score=0,
                              feedback="pending", source="injection", ts=None):
    import hashlib
    feedback = str(feedback or "pending").lower()
    if feedback not in ("pending", "useful", "irrelevant", "corrected"):
        raise ValueError("invalid feedback")
    q = " ".join(str(query or "").split())[:300]
    qhash = hashlib.sha256(q.lower().encode("utf-8")).hexdigest() if q else ""
    cur = conn.execute(
        "INSERT INTO memory_retrieval_feedback(owner_umo,item_id,topic_id,query_hash,query_text,score,feedback,source,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (str(owner), int(item_id) if item_id is not None else None,
         int(topic_id) if topic_id is not None else None, qhash, q,
         float(score or 0), feedback, str(source or "injection")[:40], int(ts or now_ts())),
    )
    feedback_id = int(cur.lastrowid)
    if feedback_id % 128 == 0:
        conn.execute(
            "DELETE FROM memory_retrieval_feedback WHERE owner_umo=? AND id NOT IN "
            "(SELECT id FROM memory_retrieval_feedback WHERE owner_umo=? ORDER BY id DESC LIMIT 10000)",
            (str(owner), str(owner)),
        )
    return feedback_id


def review_retrieval_feedback(conn, owner, feedback_id, feedback):
    feedback = str(feedback or "").lower()
    if feedback not in ("useful", "irrelevant", "corrected"):
        raise ValueError("feedback 必须是 useful / irrelevant / corrected")
    cur = conn.execute(
        "UPDATE memory_retrieval_feedback SET feedback=?,reviewed_at=? WHERE id=? AND owner_umo=?",
        (feedback, now_ts(), int(feedback_id), str(owner)),
    )
    return cur.rowcount > 0


def topic_usage_strength(conn, owner, now=None, days=30):
    """把最近命中反馈折算成 0~1 的回想强度：被反复用到会加强，长期不用会自然衰减。

    不新增表或列，直接复用 memory_retrieval_feedback 的注入记录；用户明确标记
    irrelevant / corrected 的命中记为负权重。滚动天数之外的旧命中自动退出，避免旧话题永远占优。
    """
    now_i = int(now or now_ts())
    try:
        window_days = max(1, min(365, int(days or 30)))
    except (TypeError, ValueError):
        window_days = 30
    since = now_i - window_days * 86400
    try:
        rows = conn.execute(
            "SELECT topic_id, feedback, created_at FROM memory_retrieval_feedback "
            "WHERE owner_umo=? AND source='injection' AND topic_id IS NOT NULL AND created_at>=?",
            (str(owner), since),
        ).fetchall()
    except Exception:
        return {}
    net = {}
    recent = {}
    for row in rows:
        try:
            tid = int(row[0])
            fb = str(row[1] or "pending").lower()
            created = int(row[2] or 0)
        except (TypeError, ValueError, IndexError):
            continue
        weight = -1.0 if fb in ("irrelevant", "corrected") else 1.0
        net[tid] = net.get(tid, 0.0) + weight
        if created > recent.get(tid, 0):
            recent[tid] = created
    out = {}
    for tid, value in net.items():
        if value <= 0:
            continue
        age_days = max(0.0, (now_i - recent.get(tid, now_i)) / 86400.0)
        decay = 1.0 / (1.0 + age_days / float(window_days))
        strength = max(0.0, min(1.0, (value / 5.0) * decay))
        if strength >= 0.02:
            out[tid] = strength
    return out


def feedback_summary(conn, owner, limit=1000):
    rows = conn.execute(
        "SELECT feedback,COUNT(*) FROM memory_retrieval_feedback WHERE owner_umo=? "
        "GROUP BY feedback", (str(owner),),
    ).fetchall()
    out = {str(k): int(v or 0) for k, v in rows}
    out["total"] = sum(out.values())
    return out


def upsert_session_summary(conn, owner, conversation_id, summary, covered_until_message_id,
                            message_count, ts=None):
    import hashlib
    text = " ".join(str(summary or "").split()).strip()[:1200]
    if not text:
        return False
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    conn.execute(
        "INSERT INTO memory_session_summaries(owner_umo,conversation_id,summary,covered_until_message_id,message_count,content_hash,updated_at) "
        "VALUES(?,?,?,?,?,?,?) ON CONFLICT(owner_umo,conversation_id) DO UPDATE SET "
        "summary=excluded.summary,covered_until_message_id=excluded.covered_until_message_id,"
        "message_count=excluded.message_count,content_hash=excluded.content_hash,updated_at=excluded.updated_at",
        (str(owner), str(conversation_id), text, int(covered_until_message_id), int(message_count),
         digest, int(ts or now_ts())),
    )
    row = conn.execute("SELECT id FROM memory_session_summaries WHERE owner_umo=? AND conversation_id=?",
                       (str(owner), str(conversation_id))).fetchone()
    if row:
        try:
            conn.execute("DELETE FROM memory_session_summary_fts WHERE summary_id=?", (str(row[0]),))
            conn.execute("INSERT INTO memory_session_summary_fts(summary_id,owner_umo,body) VALUES(?,?,?)",
                         (str(row[0]), str(owner), " ".join(fts_tokens(text))))
        except Exception:
            pass
    return True


def search_session_summaries(conn, owner, query, limit=3):
    """优先通过摘要 FTS5/BM25 召回；旧数据库/FTS 不可用时回退 token overlap。"""
    tokens = query_tokens(query, limit=24)
    if not tokens:
        return []
    cap = max(1, min(10, int(limit)))
    try:
        match = _fts_query(tokens)
        rows = _rows_to_dicts(conn.execute(
            "SELECT s.*,bm25(memory_session_summary_fts) AS rank FROM memory_session_summary_fts f "
            "JOIN memory_session_summaries s ON s.id=CAST(f.summary_id AS INTEGER) "
            "WHERE memory_session_summary_fts MATCH ? AND f.owner_umo=? "
            "ORDER BY rank,s.updated_at DESC LIMIT ?",
            (match, str(owner), cap),
        ))
        if rows:
            return [dict(row, score=round(1.0 / (1.0 + abs(float(row.get("rank") or 0))), 4))
                    for row in rows]
    except Exception:
        pass
    qset = set(tokens)
    rows = _rows_to_dicts(conn.execute(
        "SELECT * FROM memory_session_summaries WHERE owner_umo=? ORDER BY updated_at DESC LIMIT 300",
        (str(owner),),
    ))
    ranked = []
    for row in rows:
        overlap = len(qset & set(fts_tokens(row.get("summary") or ""))) / float(max(1, len(qset)))
        if overlap >= 0.15:
            ranked.append((overlap, row))
    ranked.sort(key=lambda x: (-x[0], -int(x[1].get("updated_at") or 0)))
    return [dict(row, score=round(float(score), 4)) for score, row in ranked[:cap]]
