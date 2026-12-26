#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Restore a pre-1.6.33 SQLite snapshot. Stop AstrBot before running."""
import argparse
import os
import shutil
import sqlite3
import sys
import time


def integrity(path):
    conn = sqlite3.connect(path)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return bool(row and row[0] == "ok")
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Restore the automatic .pre-1.6.33.bak database snapshot")
    parser.add_argument("database", help="Path to the user's history_*.db file")
    args = parser.parse_args()
    db = os.path.abspath(args.database)
    backup = db + ".pre-1.6.33.bak"
    if not os.path.isfile(db) or not os.path.isfile(backup):
        print("Database or automatic backup not found", file=sys.stderr)
        return 2
    if not integrity(backup):
        print("Backup integrity check failed; refusing to restore", file=sys.stderr)
        return 3
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safety = db + ".before-rollback-" + stamp
    shutil.copy2(db, safety)
    if not integrity(safety):
        print("Current database snapshot failed integrity check; refusing to restore", file=sys.stderr)
        return 4
    shutil.copy2(backup, db)
    if not integrity(db):
        shutil.copy2(safety, db)
        print("Restored file failed integrity check; original database was put back", file=sys.stderr)
        return 5
    print("Restored:", db)
    print("Pre-rollback safety copy:", safety)
    print("Note: writes made after the pre-1.6.33 backup are not in the restored database.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
