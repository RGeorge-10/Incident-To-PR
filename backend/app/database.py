from __future__ import annotations

import json
import sqlite3
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from .config import settings

_CURRENT_OWNER: ContextVar[str | None] = ContextVar("incident_to_pr_owner", default=None)


def set_current_owner(owner: str | None):
    """Set the authenticated account scope for this request and return its reset token."""
    return _CURRENT_OWNER.set(owner.lower() if owner else None)


def reset_current_owner(token) -> None:
    _CURRENT_OWNER.reset(token)


def current_owner() -> str | None:
    return _CURRENT_OWNER.get()


def _setting_key(key: str) -> str:
    owner = current_owner()
    return f"user:{owner}:{key}" if owner else key


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _connect() -> sqlite3.Connection:
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(settings.database_path, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def init_db() -> None:
    with _connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS incidents (
            id TEXT PRIMARY KEY, status TEXT NOT NULL, service TEXT NOT NULL,
            summary TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            payload TEXT NOT NULL, owner TEXT
        )""")
        incident_columns = {row[1] for row in db.execute("PRAGMA table_info(incidents)")}
        if "owner" not in incident_columns:
            db.execute("ALTER TABLE incidents ADD COLUMN owner TEXT")
        db.execute("CREATE INDEX IF NOT EXISTS idx_incidents_owner_updated ON incidents(owner, updated_at DESC)")
        db.execute("""CREATE TABLE IF NOT EXISTS audit_events (
            id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, occurred_at TEXT NOT NULL,
            actor TEXT NOT NULL, event_type TEXT NOT NULL, details TEXT NOT NULL,
            FOREIGN KEY(incident_id) REFERENCES incidents(id)
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS idx_incidents_updated ON incidents(updated_at DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_events_incident ON audit_events(incident_id, occurred_at)")
        db.execute("""CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS model_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT, occurred_at TEXT NOT NULL, incident_id TEXT NOT NULL,
            stage TEXT NOT NULL, model TEXT NOT NULL, prompt_tokens INTEGER NOT NULL,
            completion_tokens INTEGER NOT NULL, cost_usd REAL
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS idx_model_usage_time ON model_usage(occurred_at)")
        monitor_columns = {row[1] for row in db.execute("PRAGMA table_info(monitor_state)")}
        monitor_pk = [row[1] for row in sorted(db.execute("PRAGMA table_info(monitor_state)"), key=lambda item: item[5]) if row[5]]
        if monitor_columns and monitor_pk != ["owner", "service"]:
            db.execute("ALTER TABLE monitor_state RENAME TO monitor_state_legacy")
            db.execute("""CREATE TABLE monitor_state (
                owner TEXT NOT NULL DEFAULT '', service TEXT NOT NULL, unhealthy_polls INTEGER NOT NULL DEFAULT 0,
                active_incident_id TEXT, recovery_noted INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
                PRIMARY KEY(owner, service)
            )""")
            legacy_columns = {row[1] for row in db.execute("PRAGMA table_info(monitor_state_legacy)")}
            if legacy_columns:
                db.execute("""INSERT OR REPLACE INTO monitor_state(owner,service,unhealthy_polls,active_incident_id,recovery_noted,updated_at)
                    SELECT '',service,unhealthy_polls,active_incident_id,recovery_noted,updated_at FROM monitor_state_legacy""")
                db.execute("DROP TABLE monitor_state_legacy")
        elif not monitor_columns:
            db.execute("""CREATE TABLE monitor_state (
                owner TEXT NOT NULL DEFAULT '', service TEXT NOT NULL, unhealthy_polls INTEGER NOT NULL DEFAULT 0,
                active_incident_id TEXT, recovery_noted INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
                PRIMARY KEY(owner, service)
            )""")
        db.execute("""CREATE TABLE IF NOT EXISTS github_install_states (
            state TEXT PRIMARY KEY, expires_at TEXT NOT NULL
        )""")


def get_app_setting(key: str, default: str = "") -> str:
    with _connect() as db:
        row = db.execute("SELECT value FROM app_settings WHERE key=?", (_setting_key(key),)).fetchone()
    return row["value"] if row else default


def get_global_setting(key: str, default: str = "") -> str:
    """A setting shared by every account, such as the kill switch."""
    with _connect() as db:
        row = db.execute("SELECT value FROM app_settings WHERE key=?", (f"global:{key}",)).fetchone()
    return row["value"] if row else default


def set_global_setting(key: str, value: str) -> None:
    with _connect() as db:
        db.execute("INSERT INTO app_settings(key,value,updated_at) VALUES(?,?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                   (f"global:{key}", value, now_iso()))


def record_model_usage(incident_id: str, stage: str, model: str, prompt_tokens: int, completion_tokens: int,
                       cost_usd: float | None) -> None:
    with _connect() as db:
        db.execute("INSERT INTO model_usage(occurred_at,incident_id,stage,model,prompt_tokens,completion_tokens,cost_usd) "
                   "VALUES(?,?,?,?,?,?,?)", (now_iso(), incident_id, stage, model, prompt_tokens, completion_tokens, cost_usd))


def model_usage_totals(incident_id: str | None = None, model: str | None = None, since: str | None = None) -> dict[str, Any]:
    """Requests, tokens and known cost of recorded model calls, optionally narrowed."""
    clauses, values = ["1=1"], []
    for column, value, operator in (("incident_id", incident_id, "="), ("model", model, "="), ("occurred_at", since, ">=")):
        if value is not None:
            clauses.append(f"{column} {operator} ?")
            values.append(value)
    with _connect() as db:
        row = db.execute("SELECT COUNT(*) AS requests, COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS tokens, "
                         f"SUM(cost_usd) AS cost_usd FROM model_usage WHERE {' AND '.join(clauses)}", values).fetchone()
    return {"requests": row["requests"], "tokens": row["tokens"], "cost_usd": row["cost_usd"]}


def set_app_settings(values: dict[str, str]) -> None:
    timestamp = now_iso()
    with _connect() as db:
        db.executemany("INSERT INTO app_settings(key,value,updated_at) VALUES(?,?,?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                       [(_setting_key(key), value, timestamp) for key, value in values.items()])


def create_github_install_state(state: str, expires_at: str) -> None:
    with _connect() as db:
        db.execute("DELETE FROM github_install_states WHERE expires_at < ?", (now_iso(),))
        db.execute("INSERT INTO github_install_states(state, expires_at) VALUES(?, ?)", (state, expires_at))


def consume_github_install_state(state: str) -> bool:
    with _connect() as db:
        row = db.execute("SELECT expires_at FROM github_install_states WHERE state=?", (state,)).fetchone()
        db.execute("DELETE FROM github_install_states WHERE state=?", (state,))
    return bool(row and row["expires_at"] >= now_iso())


def get_monitor_state(service: str) -> dict[str, Any]:
    owner = current_owner() or ""
    with _connect() as db:
        row = db.execute("SELECT * FROM monitor_state WHERE owner=? AND service=?", (owner, service)).fetchone()
    return dict(row) if row else {"service": service, "unhealthy_polls": 0, "active_incident_id": None,
                                  "recovery_noted": 0, "updated_at": now_iso()}


def list_monitor_states() -> list[dict[str, Any]]:
    owner = current_owner() or ""
    with _connect() as db:
        rows = db.execute("SELECT * FROM monitor_state WHERE owner=?", (owner,)).fetchall()
    return [dict(row) for row in rows]


def save_monitor_state(state: dict[str, Any]) -> None:
    state["updated_at"] = now_iso()
    owner = current_owner() or ""
    with _connect() as db:
        db.execute("""INSERT INTO monitor_state(owner,service,unhealthy_polls,active_incident_id,recovery_noted,updated_at)
            VALUES(:owner,:service,:unhealthy_polls,:active_incident_id,:recovery_noted,:updated_at)
            ON CONFLICT(owner,service) DO UPDATE SET unhealthy_polls=excluded.unhealthy_polls,
            active_incident_id=excluded.active_incident_id,recovery_noted=excluded.recovery_noted,
            updated_at=excluded.updated_at""", {**state, "owner": owner})


def active_monitor_owners() -> list[str | None]:
    """Accounts that opted into automated monitoring, plus an optional local global profile."""
    with _connect() as db:
        rows = db.execute("SELECT key FROM app_settings WHERE key LIKE 'user:%' AND value='true'").fetchall()
        global_enabled = db.execute("SELECT 1 FROM app_settings WHERE key='auto_monitor_enabled' AND value='true'").fetchone()
    owners: list[str | None] = [key[len("user:"):-len(":auto_monitor_enabled")]
              for row in rows if (key := str(row["key"])).endswith(":auto_monitor_enabled")]
    if global_enabled:
        owners.append(None)
    return owners


def create_incident(service: str, summary: str, source: str, labels: dict[str, Any] | None = None,
                    repository_context: dict[str, Any] | None = None) -> dict[str, Any]:
    incident_id = str(uuid4())
    timestamp = now_iso()
    incident: dict[str, Any] = {
        "id": incident_id, "service": service, "summary": summary, "source": source,
        "labels": labels or {}, "status": "open", "created_at": timestamp,
        "updated_at": timestamp, "evidence": [], "diagnosis": None, "decision": None,
        "proposal": None, "policy": None, "review": None, "pull_request": None,
        "verification": None, "failure": None, "repository_context": repository_context or {},
        "owner": current_owner(),
    }
    with _connect() as db:
        db.execute("INSERT INTO incidents(id,status,service,summary,created_at,updated_at,payload,owner) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (incident_id, incident["status"], service, summary, timestamp, timestamp, json.dumps(incident), current_owner()))
    add_event(incident_id, "system", "incident.created", {"service": service, "source": source})
    return incident


def get_incident(incident_id: str) -> dict[str, Any] | None:
    owner = current_owner()
    with _connect() as db:
        if owner:
            row = db.execute("SELECT payload FROM incidents WHERE id=? AND owner=?", (incident_id, owner)).fetchone()
        else:
            row = db.execute("SELECT payload FROM incidents WHERE id=? AND owner IS NULL", (incident_id,)).fetchone()
    return json.loads(row["payload"]) if row else None


def list_incidents(limit: int = 50) -> list[dict[str, Any]]:
    owner = current_owner()
    with _connect() as db:
        if owner:
            rows = db.execute("SELECT payload FROM incidents WHERE owner=? ORDER BY updated_at DESC LIMIT ?", (owner, limit)).fetchall()
        else:
            rows = db.execute("SELECT payload FROM incidents WHERE owner IS NULL ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
    return [json.loads(row["payload"]) for row in rows]


def save_incident(incident: dict[str, Any]) -> dict[str, Any]:
    incident["updated_at"] = now_iso()
    with _connect() as db:
        db.execute("UPDATE incidents SET status=?, updated_at=?, payload=? WHERE id=? AND owner IS ?",
                   (incident["status"], incident["updated_at"], json.dumps(incident), incident["id"], current_owner()))
    return incident


def add_event(incident_id: str, actor: str, event_type: str, details: dict[str, Any]) -> dict[str, Any]:
    event = {"id": str(uuid4()), "incident_id": incident_id, "occurred_at": now_iso(),
             "actor": actor, "event_type": event_type, "details": details}
    with _connect() as db:
        cursor = db.execute("""INSERT INTO audit_events(id,incident_id,occurred_at,actor,event_type,details)
            SELECT ?, ?, ?, ?, ?, ? WHERE EXISTS (
                SELECT 1 FROM incidents WHERE id=? AND owner IS ?
            )""", (event["id"], incident_id, event["occurred_at"], actor, event_type,
                  json.dumps(details), incident_id, current_owner()))
        if cursor.rowcount != 1:
            raise LookupError("Incident was not found in the current account scope")
    return event


def list_events(incident_id: str) -> list[dict[str, Any]]:
    with _connect() as db:
        rows = db.execute("""SELECT event.* FROM audit_events AS event
            INNER JOIN incidents AS incident ON incident.id=event.incident_id
            WHERE event.incident_id=? AND incident.owner IS ? ORDER BY event.occurred_at""",
                          (incident_id, current_owner())).fetchall()
    return [{"id": r["id"], "incident_id": r["incident_id"], "occurred_at": r["occurred_at"],
             "actor": r["actor"], "event_type": r["event_type"], "details": json.loads(r["details"])} for r in rows]


# Statuses in which an incident needs no further automated or human workflow step.
TERMINAL_STATUSES = frozenset({"verified", "denied", "rejected", "failed", "escalated", "policy_denied"})


def count_open_incidents() -> int:
    marks = ",".join("?" for _ in TERMINAL_STATUSES)
    with _connect() as db:
        owner = current_owner()
        if owner:
            row = db.execute(f"SELECT COUNT(*) AS n FROM incidents WHERE owner=? AND status NOT IN ({marks})",
                             (owner, *TERMINAL_STATUSES)).fetchone()
        else:
            row = db.execute(f"SELECT COUNT(*) AS n FROM incidents WHERE owner IS NULL AND status NOT IN ({marks})",
                             tuple(TERMINAL_STATUSES)).fetchone()
    return int(row["n"])


def find_open_incident(service: str, source: str | None = None) -> dict[str, Any] | None:
    """Return the newest non-terminal incident for a service (optionally from one source)."""
    marks = ",".join("?" for _ in TERMINAL_STATUSES)
    with _connect() as db:
        owner = current_owner()
        if owner:
            rows = db.execute(f"SELECT payload FROM incidents WHERE service=? AND owner=? AND status NOT IN ({marks}) "
                              "ORDER BY created_at DESC", (service, owner, *TERMINAL_STATUSES)).fetchall()
        else:
            rows = db.execute(f"SELECT payload FROM incidents WHERE service=? AND owner IS NULL AND status NOT IN ({marks}) "
                              "ORDER BY created_at DESC", (service, *TERMINAL_STATUSES)).fetchall()
    for row in rows:
        incident = json.loads(row["payload"])
        if source is None or incident.get("source") == source:
            return incident
    return None


def recover_interrupted_analyses() -> int:
    """An analysis cannot survive a process restart; fail those incidents closed so they can be retried."""
    with _connect() as db:
        rows = db.execute("SELECT payload FROM incidents WHERE status='analyzing'").fetchall()
    for row in rows:
        incident = json.loads(row["payload"])
        incident["status"] = "failed"
        incident["failure"] = "Analysis was interrupted by an API restart. No change was proposed; run the analysis again."
        token = set_current_owner(incident.get("owner"))
        try:
            save_incident(incident)
            add_event(incident["id"], "system", "analysis.interrupted", {"reason": "api_restart"})
        finally:
            reset_current_owner(token)
    return len(rows)
