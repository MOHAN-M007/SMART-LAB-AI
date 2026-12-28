"""
SmartLab AI — database layer.
SQLite-backed event log + telemetry history shared by all agents.
"""
import sqlite3
import time
import os
import json

DB_PATH = os.path.join(os.path.dirname(__file__), "smartlab.db")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(reset=False):
    if reset and os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            machine_id TEXT NOT NULL,
            cpu_pct REAL,
            mem_pct REAL,
            disk_pct REAL,
            net_sent_kb REAL,
            net_recv_kb REAL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS machines (
            machine_id TEXT PRIMARY KEY,
            display_name TEXT,
            status TEXT DEFAULT 'online',
            last_seen REAL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS deployments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            machine_id TEXT NOT NULL,
            package TEXT NOT NULL,
            status TEXT NOT NULL,      -- queued, deploying, success, failed
            detail TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS security_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            machine_id TEXT NOT NULL,
            kind TEXT NOT NULL,        -- anomaly, unauthorized_software
            severity TEXT NOT NULL,    -- low, medium, high
            detail TEXT,
            metric_snapshot TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS predictions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            machine_id TEXT NOT NULL,
            failure_risk REAL NOT NULL,   -- 0..1 model output
            label TEXT NOT NULL,          -- healthy, at_risk, failure_likely
            top_features TEXT             -- JSON list of contributing features
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS recovery_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            machine_id TEXT NOT NULL,
            trigger_event TEXT NOT NULL,
            action TEXT NOT NULL,
            result TEXT NOT NULL,      -- success, failed
            detail TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            machine_id TEXT NOT NULL,
            level TEXT NOT NULL,        -- monitoring, warning, alert
            score REAL NOT NULL,
            reason TEXT
        )
    """)

    conn.commit()
    conn.close()


def insert(table, **fields):
    conn = get_conn()
    cols = ", ".join(fields.keys())
    qs = ", ".join(["?"] * len(fields))
    conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({qs})", tuple(fields.values()))
    conn.commit()
    row_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    conn.close()
    return row_id


def query(sql, params=()):
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    conn.close()
    return rows


def upsert_machine(machine_id, display_name, status="online"):
    conn = get_conn()
    conn.execute("""
        INSERT INTO machines (machine_id, display_name, status, last_seen)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(machine_id) DO UPDATE SET
            status=excluded.status, last_seen=excluded.last_seen
    """, (machine_id, display_name, status, time.time()))
    conn.commit()
    conn.close()
