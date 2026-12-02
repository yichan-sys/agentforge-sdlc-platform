"""Shared Blackboard state store & persistence layer (SQLite + PostgreSQL adapters)."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol

from agentforge.config import Settings
from agentforge.models import BlackboardEntry, PipelineRun, TaskStatus, TraceSpan, utc_now_iso


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    ticket_json TEXT NOT NULL,
    status TEXT NOT NULL,
    current_stage TEXT NOT NULL,
    llm_provider TEXT NOT NULL,
    attempt_counts_json TEXT NOT NULL,
    total_tokens_in INTEGER NOT NULL DEFAULT 0,
    total_tokens_out INTEGER NOT NULL DEFAULT 0,
    total_cost_usd REAL NOT NULL DEFAULT 0.0,
    error TEXT,
    approval_note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blackboard_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    entry_key TEXT NOT NULL,
    stage TEXT NOT NULL,
    author_agent TEXT NOT NULL,
    version INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_blackboard_run_key ON blackboard_entries(run_id, entry_key);

CREATE TABLE IF NOT EXISTS trace_spans (
    span_id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    agent_name TEXT NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    latency_ms REAL NOT NULL,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_spans_run ON trace_spans(run_id);

CREATE TABLE IF NOT EXISTS eval_reports (
    eval_id TEXT PRIMARY KEY,
    summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class StateStore(Protocol):
    def create_run(self, run: PipelineRun) -> None: ...
    def update_run(self, run: PipelineRun) -> None: ...
    def get_run(self, run_id: str) -> Optional[PipelineRun]: ...
    def list_runs(self, limit: int = 25) -> List[PipelineRun]: ...
    def write_blackboard(self, run_id: str, key: str, stage: str, author_agent: str, payload: Dict[str, Any]) -> BlackboardEntry: ...
    def read_blackboard(self, run_id: str) -> Dict[str, BlackboardEntry]: ...
    def read_blackboard_history(self, run_id: str) -> List[BlackboardEntry]: ...
    def append_span(self, span: TraceSpan) -> None: ...
    def list_spans(self, run_id: str) -> List[TraceSpan]: ...
    def save_eval_report(self, eval_id: str, summary: Dict[str, Any]) -> None: ...
    def get_latest_eval_report(self) -> Optional[Dict[str, Any]]: ...


class SQLiteBlackboardStore:
    """Thread-safe SQLite-backed shared blackboard, task lifecycle, and trace store."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.executescript(SCHEMA_SQL)
            self._conn.commit()

    def create_run(self, run: PipelineRun) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO pipeline_runs (
                    run_id, trace_id, ticket_json, status, current_stage, llm_provider,
                    attempt_counts_json, total_tokens_in, total_tokens_out, total_cost_usd,
                    error, approval_note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.run_id,
                    run.trace_id,
                    json.dumps(run.ticket, ensure_ascii=False),
                    run.status.value,
                    run.current_stage,
                    run.llm_provider,
                    json.dumps(run.attempt_counts),
                    run.total_tokens_in,
                    run.total_tokens_out,
                    run.total_cost_usd,
                    run.error,
                    run.approval_note,
                    run.created_at,
                    run.updated_at,
                ),
            )
            self._conn.commit()

    def update_run(self, run: PipelineRun) -> None:
        run.updated_at = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                UPDATE pipeline_runs
                SET status = ?, current_stage = ?, attempt_counts_json = ?,
                    total_tokens_in = ?, total_tokens_out = ?, total_cost_usd = ?,
                    error = ?, approval_note = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (
                    run.status.value,
                    run.current_stage,
                    json.dumps(run.attempt_counts),
                    run.total_tokens_in,
                    run.total_tokens_out,
                    run.total_cost_usd,
                    run.error,
                    run.approval_note,
                    run.updated_at,
                    run.run_id,
                ),
            )
            self._conn.commit()

    def _row_to_run(self, row: sqlite3.Row) -> PipelineRun:
        return PipelineRun(
            run_id=row["run_id"],
            trace_id=row["trace_id"],
            ticket=json.loads(row["ticket_json"]),
            status=TaskStatus(row["status"]),
            current_stage=row["current_stage"],
            llm_provider=row["llm_provider"],
            attempt_counts=json.loads(row["attempt_counts_json"]),
            total_tokens_in=row["total_tokens_in"],
            total_tokens_out=row["total_tokens_out"],
            total_cost_usd=row["total_cost_usd"],
            error=row["error"],
            approval_note=row["approval_note"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_run(self, run_id: str) -> Optional[PipelineRun]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM pipeline_runs WHERE run_id = ?", (run_id,)).fetchone()
            return self._row_to_run(row) if row else None

    def list_runs(self, limit: int = 25) -> List[PipelineRun]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM pipeline_runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._row_to_run(r) for r in rows]

    def write_blackboard(
        self, run_id: str, key: str, stage: str, author_agent: str, payload: Dict[str, Any]
    ) -> BlackboardEntry:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS max_ver FROM blackboard_entries WHERE run_id = ? AND entry_key = ?",
                (run_id, key),
            ).fetchone()
            version = int(row["max_ver"]) + 1
            entry = BlackboardEntry(
                run_id=run_id,
                key=key,
                stage=stage,
                author_agent=author_agent,
                version=version,
                payload=payload,
            )
            self._conn.execute(
                """
                INSERT INTO blackboard_entries (run_id, entry_key, stage, author_agent, version, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.run_id,
                    entry.key,
                    entry.stage,
                    entry.author_agent,
                    entry.version,
                    json.dumps(entry.payload, ensure_ascii=False),
                    entry.created_at,
                ),
            )
            self._conn.commit()
            return entry

    def read_blackboard(self, run_id: str) -> Dict[str, BlackboardEntry]:
        """Returns the latest version of every blackboard key for a run."""
        latest: Dict[str, BlackboardEntry] = {}
        for entry in self.read_blackboard_history(run_id):
            latest[entry.key] = entry
        return latest

    def read_blackboard_history(self, run_id: str) -> List[BlackboardEntry]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM blackboard_entries WHERE run_id = ? ORDER BY id ASC", (run_id,)
            ).fetchall()
            return [
                BlackboardEntry(
                    run_id=r["run_id"],
                    key=r["entry_key"],
                    stage=r["stage"],
                    author_agent=r["author_agent"],
                    version=r["version"],
                    payload=json.loads(r["payload_json"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def append_span(self, span: TraceSpan) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO trace_spans (
                    span_id, trace_id, run_id, stage, agent_name, kind, name, status,
                    latency_ms, tokens_in, tokens_out, cost_usd, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    span.span_id,
                    span.trace_id,
                    span.run_id,
                    span.stage,
                    span.agent_name,
                    span.kind,
                    span.name,
                    span.status,
                    span.latency_ms,
                    span.tokens_in,
                    span.tokens_out,
                    span.cost_usd,
                    json.dumps(span.metadata, ensure_ascii=False),
                    span.created_at,
                ),
            )
            self._conn.commit()

    def list_spans(self, run_id: str) -> List[TraceSpan]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM trace_spans WHERE run_id = ? ORDER BY created_at ASC", (run_id,)
            ).fetchall()
            return [
                TraceSpan(
                    span_id=r["span_id"],
                    trace_id=r["trace_id"],
                    run_id=r["run_id"],
                    stage=r["stage"],
                    agent_name=r["agent_name"],
                    kind=r["kind"],
                    name=r["name"],
                    status=r["status"],
                    latency_ms=r["latency_ms"],
                    tokens_in=r["tokens_in"],
                    tokens_out=r["tokens_out"],
                    cost_usd=r["cost_usd"],
                    metadata=json.loads(r["metadata_json"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def save_eval_report(self, eval_id: str, summary: Dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO eval_reports (eval_id, summary_json, created_at) VALUES (?, ?, ?)",
                (eval_id, json.dumps(summary, ensure_ascii=False), utc_now_iso()),
            )
            self._conn.commit()

    def get_latest_eval_report(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT summary_json FROM eval_reports ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            return json.loads(row["summary_json"]) if row else None


class PostgresBlackboardStore:
    """Production PostgreSQL adapter sharing the same Blackboard schema & contracts."""

    def __init__(self, dsn: str) -> None:
        try:
            import psycopg  # type: ignore
            from psycopg.rows import dict_row  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "psycopg is required when AGENTFORGE_STATE_BACKEND=postgres. Install .[prod]."
            ) from exc
        self._psycopg = psycopg
        self._dict_row = dict_row
        self._dsn = dsn
        with self._connect() as conn:
            pg_schema = SCHEMA_SQL.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
            conn.execute(pg_schema)
            conn.commit()

    def _connect(self) -> Any:
        return self._psycopg.connect(self._dsn, row_factory=self._dict_row)

    def create_run(self, run: PipelineRun) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pipeline_runs (
                    run_id, trace_id, ticket_json, status, current_stage, llm_provider,
                    attempt_counts_json, total_tokens_in, total_tokens_out, total_cost_usd,
                    error, approval_note, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    run.run_id,
                    run.trace_id,
                    json.dumps(run.ticket, ensure_ascii=False),
                    run.status.value,
                    run.current_stage,
                    run.llm_provider,
                    json.dumps(run.attempt_counts),
                    run.total_tokens_in,
                    run.total_tokens_out,
                    run.total_cost_usd,
                    run.error,
                    run.approval_note,
                    run.created_at,
                    run.updated_at,
                ),
            )
            conn.commit()

    def update_run(self, run: PipelineRun) -> None:
        run.updated_at = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE pipeline_runs
                SET status = %s, current_stage = %s, attempt_counts_json = %s,
                    total_tokens_in = %s, total_tokens_out = %s, total_cost_usd = %s,
                    error = %s, approval_note = %s, updated_at = %s
                WHERE run_id = %s
                """,
                (
                    run.status.value,
                    run.current_stage,
                    json.dumps(run.attempt_counts),
                    run.total_tokens_in,
                    run.total_tokens_out,
                    run.total_cost_usd,
                    run.error,
                    run.approval_note,
                    run.updated_at,
                    run.run_id,
                ),
            )
            conn.commit()

    def get_run(self, run_id: str) -> Optional[PipelineRun]:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM pipeline_runs WHERE run_id = %s", (run_id,)).fetchone()
            if not r:
                return None
            return PipelineRun(
                run_id=r["run_id"],
                trace_id=r["trace_id"],
                ticket=json.loads(r["ticket_json"]),
                status=TaskStatus(r["status"]),
                current_stage=r["current_stage"],
                llm_provider=r["llm_provider"],
                attempt_counts=json.loads(r["attempt_counts_json"]),
                total_tokens_in=r["total_tokens_in"],
                total_tokens_out=r["total_tokens_out"],
                total_cost_usd=r["total_cost_usd"],
                error=r["error"],
                approval_note=r["approval_note"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
            )

    def list_runs(self, limit: int = 25) -> List[PipelineRun]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM pipeline_runs ORDER BY created_at DESC LIMIT %s", (limit,)).fetchall()
            return [
                PipelineRun(
                    run_id=r["run_id"],
                    trace_id=r["trace_id"],
                    ticket=json.loads(r["ticket_json"]),
                    status=TaskStatus(r["status"]),
                    current_stage=r["current_stage"],
                    llm_provider=r["llm_provider"],
                    attempt_counts=json.loads(r["attempt_counts_json"]),
                    total_tokens_in=r["total_tokens_in"],
                    total_tokens_out=r["total_tokens_out"],
                    total_cost_usd=r["total_cost_usd"],
                    error=r["error"],
                    approval_note=r["approval_note"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                )
                for r in rows
            ]

    def write_blackboard(
        self, run_id: str, key: str, stage: str, author_agent: str, payload: Dict[str, Any]
    ) -> BlackboardEntry:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS max_ver FROM blackboard_entries WHERE run_id = %s AND entry_key = %s",
                (run_id, key),
            ).fetchone()
            entry = BlackboardEntry(
                run_id=run_id,
                key=key,
                stage=stage,
                author_agent=author_agent,
                version=int(row["max_ver"]) + 1,
                payload=payload,
            )
            conn.execute(
                """
                INSERT INTO blackboard_entries (run_id, entry_key, stage, author_agent, version, payload_json, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    entry.run_id,
                    entry.key,
                    entry.stage,
                    entry.author_agent,
                    entry.version,
                    json.dumps(entry.payload, ensure_ascii=False),
                    entry.created_at,
                ),
            )
            conn.commit()
            return entry

    def read_blackboard(self, run_id: str) -> Dict[str, BlackboardEntry]:
        latest: Dict[str, BlackboardEntry] = {}
        for entry in self.read_blackboard_history(run_id):
            latest[entry.key] = entry
        return latest

    def read_blackboard_history(self, run_id: str) -> List[BlackboardEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM blackboard_entries WHERE run_id = %s ORDER BY id ASC", (run_id,)
            ).fetchall()
            return [
                BlackboardEntry(
                    run_id=r["run_id"],
                    key=r["entry_key"],
                    stage=r["stage"],
                    author_agent=r["author_agent"],
                    version=r["version"],
                    payload=json.loads(r["payload_json"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def append_span(self, span: TraceSpan) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO trace_spans (
                    span_id, trace_id, run_id, stage, agent_name, kind, name, status,
                    latency_ms, tokens_in, tokens_out, cost_usd, metadata_json, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    span.span_id,
                    span.trace_id,
                    span.run_id,
                    span.stage,
                    span.agent_name,
                    span.kind,
                    span.name,
                    span.status,
                    span.latency_ms,
                    span.tokens_in,
                    span.tokens_out,
                    span.cost_usd,
                    json.dumps(span.metadata, ensure_ascii=False),
                    span.created_at,
                ),
            )
            conn.commit()

    def list_spans(self, run_id: str) -> List[TraceSpan]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trace_spans WHERE run_id = %s ORDER BY created_at ASC", (run_id,)
            ).fetchall()
            return [
                TraceSpan(
                    span_id=r["span_id"],
                    trace_id=r["trace_id"],
                    run_id=r["run_id"],
                    stage=r["stage"],
                    agent_name=r["agent_name"],
                    kind=r["kind"],
                    name=r["name"],
                    status=r["status"],
                    latency_ms=r["latency_ms"],
                    tokens_in=r["tokens_in"],
                    tokens_out=r["tokens_out"],
                    cost_usd=r["cost_usd"],
                    metadata=json.loads(r["metadata_json"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def save_eval_report(self, eval_id: str, summary: Dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO eval_reports (eval_id, summary_json, created_at) VALUES (%s, %s, %s)",
                (eval_id, json.dumps(summary, ensure_ascii=False), utc_now_iso()),
            )
            conn.commit()

    def get_latest_eval_report(self) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT summary_json FROM eval_reports ORDER BY created_at DESC LIMIT 1").fetchone()
            return json.loads(row["summary_json"]) if row else None


def create_state_store(settings: Settings) -> StateStore:
    if settings.state_backend == "postgres":
        return PostgresBlackboardStore(settings.database_url)
    return SQLiteBlackboardStore(settings.sqlite_path)
