#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O1 血液存储与多租户部 — truemem_ops.db SQLite WAL 核心表结构初始化（阶段 1 底座）。
严格遵循 v7.0 蓝图：
1) 所有 ops 表强制 tenant_id NOT NULL；
2) usage_ledger 为 append-only（SQLite 触发器硬件级禁止 UPDATE/DELETE 篡改历史账本）；
3) 内置 client_request_id 幂等表与 leases 租约表（含 fencing_token）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;

CREATE TABLE IF NOT EXISTS kv_state (
    tenant_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, key)
);

CREATE TABLE IF NOT EXISTS heartbeats (
    tenant_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    open_count INTEGER NOT NULL DEFAULT 0,
    last_seen TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (tenant_id, agent)
);

CREATE TABLE IF NOT EXISTS schedules (
    tenant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    cron_expr TEXT NOT NULL DEFAULT '',
    target_agent TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, id)
);

CREATE TABLE IF NOT EXISTS bus_events (
    tenant_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    intent TEXT NOT NULL DEFAULT 'notify',
    thread_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (tenant_id, seq),
    UNIQUE (tenant_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_bus_tenant_created ON bus_events(tenant_id, created_at);

CREATE TABLE IF NOT EXISTS tickets (
    tenant_id TEXT NOT NULL,
    id TEXT NOT NULL,
    assignee TEXT NOT NULL,
    state TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'normal',
    ticket_ref TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    reviewer TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (tenant_id, id)
);
CREATE INDEX IF NOT EXISTS idx_tickets_tenant_state ON tickets(tenant_id, state, updated_at);
CREATE INDEX IF NOT EXISTS idx_tickets_tenant_assignee ON tickets(tenant_id, assignee, state);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    tenant_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    client_request_id TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, agent, tool_name, client_request_id)
);

CREATE TABLE IF NOT EXISTS leases (
    tenant_id TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    holder TEXT NOT NULL,
    fencing_token INTEGER NOT NULL DEFAULT 1,
    acquired_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, resource_id)
);

CREATE TABLE IF NOT EXISTS usage_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    day_str TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    duration_ms REAL NOT NULL DEFAULT 0.0,
    tokens_est INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_tenant_day ON usage_ledger(tenant_id, day_str, agent);

CREATE TRIGGER IF NOT EXISTS trg_usage_ledger_no_update
BEFORE UPDATE ON usage_ledger
BEGIN
    SELECT RAISE(ABORT, 'usage_ledger is append-only: UPDATE forbidden');
END;

CREATE TRIGGER IF NOT EXISTS trg_usage_ledger_no_delete
BEFORE DELETE ON usage_ledger
BEGIN
    SELECT RAISE(ABORT, 'usage_ledger is append-only: DELETE forbidden');
END;
"""


def init_ops_db(db_path: Path) -> sqlite3.Connection:
    """初始化或打开 truemem_ops.db 并启用 WAL 模式与全部核心表/触发器。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    con.executescript(SCHEMA_SQL)
    con.commit()
    return con
