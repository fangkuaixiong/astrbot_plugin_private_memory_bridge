#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""记忆心 1.6.45 离线性能基准；不连接 AstrBot，不写入真实数据。"""
import argparse
import os
import sys
from pathlib import Path
import sqlite3
import statistics
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from memory import store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--messages", type=int, default=5000)
    parser.add_argument("--items", type=int, default=2000)
    parser.add_argument("--vectors", type=int, default=128)
    parser.add_argument("--repeats", type=int, default=20)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="memory-v1645-bench-") as td:
        db = os.path.join(td, "bench.db")
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT, role TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL)")
        store.ensure_schema(conn)
        now = time.time()
        conn.executemany(
            "INSERT INTO messages(conversation_id,role,text,ts) VALUES(?,?,?,?)",
            [("bench-%d" % (i // 100), "user" if i % 2 == 0 else "assistant",
              "用户讨论 Python 插件和 SQLite 记忆检索，性能测试编号 %d" % i, now - i)
             for i in range(max(0, args.messages))],
        )
        t0 = time.perf_counter()
        indexed = store.sync_message_fts(conn, batch_size=max(1, args.messages))
        conn.commit()
        index_ms = (time.perf_counter() - t0) * 1000
        samples = []
        for _ in range(max(1, args.repeats)):
            t1 = time.perf_counter()
            store.search_raw_messages(conn, "Python SQLite 记忆检索", limit=20)
            samples.append((time.perf_counter() - t1) * 1000)
        fts_ms = statistics.median(samples)
        topic_ids = []
        for i in range(max(0, args.items)):
            tid, _ = store.create_topic(conn, "bench-owner", "bench_%d" % i, "基准主题 %d" % i,
                                        "Python SQLite benchmark fact %d" % i, ts=int(now))
            topic_ids.append(tid)
        dims = 384
        vector = [0.01] * dims
        blob_t0 = time.perf_counter()
        for tid in topic_ids[:max(0, args.vectors)]:
            store.upsert_embedding(conn, "bench-owner", tid, "bench", "fp", dims,
                                   "hash-%d" % tid, vector, ts=int(now))
        conn.commit()
        blob_ms = (time.perf_counter() - blob_t0) * 1000
        rows = store.list_embedding_records(conn, "bench-owner", "bench", "fp", limit=args.vectors)
        decode_t0 = time.perf_counter()
        for row in rows:
            store.decode_embedding_vector(row)
        decode_ms = (time.perf_counter() - decode_t0) * 1000
        progress = store.message_fts_progress(conn)
        print("MemoryBridge v1.6.45 benchmark")
        print("messages=%d indexed=%d fts_complete=%s" % (args.messages, indexed, progress["complete"]))
        print("message_fts_build_ms=%.2f" % index_ms)
        print("message_fts_search_median_ms=%.2f repeats=%d" % (fts_ms, len(samples)))
        print("items=%d vector_rows=%d vector_blob_write_ms=%.2f vector_decode_ms=%.2f" %
              (args.items, len(rows), blob_ms, decode_ms))
        print("Note: timings depend on CPU, SQLite build, storage and dataset; no fixed pass threshold is assumed.")
        conn.close()


if __name__ == "__main__":
    main()
