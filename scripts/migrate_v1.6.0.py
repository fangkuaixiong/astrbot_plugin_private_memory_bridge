# -*- coding: utf-8 -*-
"""记忆心 v1.6.0 离线迁移 / 校验脚本（可选工具）。

正常情况下升级到 v1.6.0 后首次打开本地库会自动迁移，**不需要运行本脚本**。
本脚本用于：
  1) 升级前先备份每个用户库，再离线补建 v1.6.0 新表并校验（不启动 AstrBot、不调模型）；
  2) 只检查（--dry-run）：看看哪些库会被迁移、旧数据有多少条、当前是否已有新表。

用法示例（在插件目录下）：
  python scripts/migrate_v1.6.0.py --data-dir /root/data/plugin_data/astrbot_plugin_private_memory_bridge
  python scripts/migrate_v1.6.0.py --data-dir /root/data/plugin_data/astrbot_plugin_private_memory_bridge --dry-run
  python scripts/migrate_v1.6.0.py --data-dir /opt/astrbot/data/plugin_data/astrbot_plugin_private_memory_bridge --no-backup

说明：
- 只做 CREATE TABLE/INDEX IF NOT EXISTS 与 FTS5 探测，不改动 messages / facts 旧表与旧数据；
- 备份为同目录下的 <db>.bak-v1.5.20-<时间戳>（SQLite 在线备份 API，安全可回退）；
- 可重复执行，不会重复建表或破坏已有长期记忆；
- 若数据库被 AstrBot 占用，脚本会等待最多 5 秒，建议低峰期或在停服时执行。
"""
import argparse
import os
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
if PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, PLUGIN_ROOT)

try:
    from memory import store  # noqa: E402
except Exception as exc:  # pragma: no cover
    print("[错误] 无法导入 memory.store：%s" % exc)
    print("       请确认本脚本位于插件目录的 scripts/ 下，且 memory/ 子包完整。")
    sys.exit(2)

NEW_TABLES = ("memory_topics", "memory_sources", "memory_revisions", "memory_candidates",
              "memory_relations", "memory_working", "memory_meta")
OLD_TABLES = ("messages", "facts")


def resolve_histories_dir(data_dir):
    if not data_dir or not os.path.isdir(data_dir):
        return None
    cand = os.path.join(data_dir, "histories")
    if os.path.isdir(cand):
        return cand
    if os.path.basename(os.path.normpath(data_dir)) == "histories":
        return data_dir
    # 直接传入了 histories 目录的父目录之外的路径：若目录里就是 history_*.db 也接受
    for fn in os.listdir(data_dir):
        if fn.startswith("history_") and fn.endswith(".db"):
            return data_dir
    return None


def table_counts(conn, names):
    out = {}
    for t in names:
        try:
            out[t] = int(conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0])
        except Exception:
            out[t] = None
    return out


def backup_db(src_path, ts_tag):
    dst = src_path + ".bak-v1.5.20-" + ts_tag
    if os.path.exists(dst):
        dst = dst + "-%d" % int(time.time() % 100000)
    src = sqlite3.connect(src_path, timeout=5)
    try:
        dst_conn = sqlite3.connect(dst)
        try:
            src.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src.close()
    return dst


def migrate_one(path, dry_run=False, backup=True, ts_tag=""):
    name = os.path.basename(path)
    result = {"file": name, "ok": False, "old": {}, "new_before": {}, "new_after": {}, "backup": "",
              "fts": None, "error": ""}
    conn = None
    try:
        conn = sqlite3.connect(path, timeout=5)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        result["old"] = table_counts(conn, OLD_TABLES)
        result["new_before"] = table_counts(conn, NEW_TABLES)
        if dry_run:
            missing = [t for t in NEW_TABLES if result["new_before"].get(t) is None]
            result["ok"] = True
            result["fts"] = store.fts_available(conn) if not missing else None
            result["error"] = ("待新增表: " + ", ".join(missing)) if missing else "已是最新结构，无需迁移"
            return result
        conn.close()
        conn = None
        if backup:
            result["backup"] = os.path.basename(backup_db(path, ts_tag))
        conn = sqlite3.connect(path, timeout=5)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        fts_flag = store.ensure_schema(conn)
        result["new_after"] = table_counts(conn, NEW_TABLES)
        result["fts"] = bool(store.fts_available(conn)) and str(fts_flag) == "1"
        result["ok"] = all(result["new_after"].get(t) is not None for t in NEW_TABLES)
        if not result["ok"]:
            result["error"] = "迁移后仍缺少新表"
        return result
    except Exception as exc:
        result["error"] = str(exc)
        return result
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="记忆心 v1.6.0 离线迁移/校验脚本（可选；运行时会自动迁移）")
    ap.add_argument("--data-dir", required=True,
                    help="插件数据目录（含 histories/）或 histories 目录本身，例如 .../plugin_data/astrbot_plugin_private_memory_bridge")
    ap.add_argument("--dry-run", action="store_true", help="只检查并列出将要做的事，不写入")
    ap.add_argument("--no-backup", action="store_true", help="迁移前不备份旧库（默认备份）")
    args = ap.parse_args(argv)

    hdir = resolve_histories_dir(args.data_dir)
    if not hdir:
        print("[错误] 在 %s 下找不到 histories 目录或 history_*.db 文件。" % args.data_dir)
        print("       请传插件数据目录（plugin_data/astrbot_plugin_private_memory_bridge），不是插件代码目录。")
        return 2

    files = sorted(f for f in os.listdir(hdir) if f.startswith("history_") and f.endswith(".db"))
    print("== 记忆心 v1.6.0 长期记忆迁移/校验 ==")
    print("数据目录: %s" % hdir)
    print("发现 %d 个用户库文件%s" % (len(files), "（试运行，不写入）" if args.dry_run else ""))
    if not files:
        print("没有需要迁移的库（首次使用时会自动创建）。")
        return 0

    ts_tag = time.strftime("%Y%m%d-%H%M%S")
    failed = 0
    for fn in files:
        path = os.path.join(hdir, fn)
        r = migrate_one(path, dry_run=args.dry_run, backup=not args.no_backup, ts_tag=ts_tag)
        print("\n[%s] %s" % ("OK" if r["ok"] else "FAIL", r["file"]))
        print("  旧表行数: messages=%s, facts=%s" % (r["old"].get("messages"), r["old"].get("facts")))
        if args.dry_run:
            print("  新表状态: %s" % ", ".join("%s=%s" % (t, r["new_before"].get(t)) for t in NEW_TABLES))
            print("  → %s" % r["error"])
            continue
        if r["backup"]:
            print("  已备份: %s" % r["backup"])
        print("  迁移后新表行数: %s" % ", ".join("%s=%s" % (t, r["new_after"].get(t)) for t in NEW_TABLES))
        print("  FTS5 可用: %s；旧 messages 未改动: %s" % ("是" if r["fts"] else "否（已回退字面匹配）",
                                                r["old"].get("messages") == _old_counts(path).get("messages")))
        if not r["ok"]:
            print("  错误: %s" % r["error"])
            failed += 1

    if args.dry_run:
        print("\n试运行完成：未修改任何文件。去掉 --dry-run 即执行迁移（默认会先备份）。")
        return 0
    print("\n完成：%d 个库，成功 %d，失败 %d。" % (len(files), len(files) - failed, failed))
    if failed:
        return 1
    print("提示：插件运行时首次打开旧库也会自动迁移，本脚本只是可选的离线预迁移/校验。")
    return 0


def _old_counts(path):
    """重新打开库读取旧表行数（用于校验迁移没有改动旧数据）。"""
    conn = None
    try:
        conn = sqlite3.connect(path, timeout=5)
        return table_counts(conn, OLD_TABLES)
    except Exception:
        return {}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())