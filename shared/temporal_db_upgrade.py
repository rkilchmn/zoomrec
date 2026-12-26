#!/usr/bin/env python3
"""Detect outdated Temporal SQLite schema at container startup and recreate.

Background: Temporal Server 1.31.0 (SQLite schema v1.11) added the
``current_chasm_executions`` table for CHASM, and later versions added
generated search-attribute columns to ``executions_visibility``, including
``TemporalPriorityKey`` and ``TemporalFairnessKey`` in Server 1.33.0.
``temporal server start-dev`` only initializes the schema on an empty
database; against an older file-backed DB the new binary starts but
schedule creation fails with "no such table: current_chasm_executions".
Per Temporal documentation, file-based SQLite schema upgrades are not
supported ("you must delete the database and create it again to
upgrade") and there is no SQLite ``update-schema`` tool.

This script runs at container startup (before the Temporal server):
- No DB file / empty file -> nothing (server creates a fresh schema).
- DB has all objects expected by the pinned version -> nothing.
- DB is missing expected objects (upgrade scenario detected) -> move the
  DB files (db + wal + shm) aside to timestamped ``.bak-pre-upgrade-*``
  backups so the server recreates a fresh schema on startup. Backups are
  preserved for manual restore.

Usage: temporal_db_upgrade.py <db-path> [<db-path> ...]
Idempotent: safe to run on every container start. When bumping the
pinned Temporal CLI version in Docker Compose, re-check the release
notes' schema changes and extend EXPECTED_OBJECTS accordingly.
"""

import os
import sqlite3
import sys
from datetime import datetime

PINNED_TEMPORAL_VERSION = "1.33.0 (CLI 1.11.0)"

# Objects a DB created/upgraded for the pinned version must contain.
EXPECTED_TABLES = {"current_chasm_executions"}
# Generated columns on executions_visibility (present via table_xinfo).
EXPECTED_GENERATED_COLUMNS = {"TemporalBool01", "TemporalPriorityKey", "TemporalFairnessKey"}


def log(msg):
    print(f"[temporal-upgrade] {msg}", flush=True)


def detect_outdated(con):
    """Return list of missing expected objects, or None if not a temporal DB."""
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "executions" not in tables and "namespaces" not in tables:
        return None  # not a Temporal database
    missing = []
    missing += [f"table:{t}" for t in sorted(EXPECTED_TABLES - tables)]
    if "executions_visibility" in tables:
        cols = {r[1] for r in con.execute("PRAGMA table_xinfo(executions_visibility)")}
        missing += [f"generated-column:{c}" for c in sorted(EXPECTED_GENERATED_COLUMNS - cols)]
    return missing


def upgrade_db(db_path):
    if not os.path.exists(db_path) or os.path.getsize(db_path) == 0:
        log(f"{db_path}: no existing database (server will create a fresh schema); nothing to do")
        return True

    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            missing = detect_outdated(con)
        finally:
            con.close()
    except Exception as e:
        log(f"ERROR: {db_path}: could not inspect database: {e}")
        return False

    if missing is None:
        log(f"{db_path}: not a Temporal database; left untouched")
        return True
    if not missing:
        log(f"{db_path}: schema up to date for Temporal {PINNED_TEMPORAL_VERSION}")
        return True

    suffix = ".bak-pre-upgrade-" + datetime.now().strftime("%Y%m%d%H%M%S")
    moved = []
    for path in (db_path, db_path + "-wal", db_path + "-shm"):
        if os.path.exists(path):
            os.replace(path, path + suffix)
            moved.append(path + suffix)
    log(f"{db_path}: outdated schema detected (missing: {', '.join(missing)}); "
        f"backed up to {', '.join(moved)}; database will be recreated fresh by the server")
    return True


def main(argv):
    if len(argv) < 2:
        print("usage: temporal_db_upgrade.py <db-path> [<db-path> ...]", file=sys.stderr)
        return 2
    all_ok = True
    for db_path in argv[1:]:
        all_ok = upgrade_db(db_path) and all_ok
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
