from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import settings


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connection():
    db = sqlite3.connect(settings.database_path)
    db.row_factory = sqlite3.Row
    try:
        yield db
        db.commit()
    finally:
        db.close()


def init_db() -> None:
    settings.prepare()
    with connection() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS projects (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL,
          spec_json TEXT, questions_json TEXT NOT NULL DEFAULT '[]', artifacts_json TEXT NOT NULL DEFAULT '{}',
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS messages (
          id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, role TEXT NOT NULL,
          content TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS revisions (
          id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, revision INTEGER NOT NULL,
          spec_json TEXT NOT NULL, summary TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(project_id, revision)
        );
        CREATE TABLE IF NOT EXISTS ai_logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT, provider TEXT, model TEXT,
          request_json TEXT, response_json TEXT, error TEXT, latency_ms INTEGER, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS plans (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL, status TEXT NOT NULL,
          brief_json TEXT NOT NULL, spec_json TEXT NOT NULL, confidence REAL NOT NULL,
          references_json TEXT NOT NULL DEFAULT '[]', notes_json TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS reference_items (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL, filename TEXT NOT NULL, path TEXT NOT NULL,
          source_url TEXT NOT NULL, provider TEXT NOT NULL, license TEXT NOT NULL, attribution TEXT NOT NULL,
          description TEXT NOT NULL, metadata_json TEXT NOT NULL, embedding_json TEXT NOT NULL DEFAULT '[]',
          approved INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS project_archives (
          project_id TEXT PRIMARY KEY, archived_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS planning_runs (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL, brief_id TEXT NOT NULL,
          brief_json TEXT NOT NULL, stage TEXT NOT NULL, status TEXT NOT NULL,
          current_attempt INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 3,
          planner_model TEXT NOT NULL, fallback_model TEXT NOT NULL,
          candidate_plan_id TEXT, diagnostics_json TEXT NOT NULL DEFAULT '[]',
          part_intent_json TEXT, preflight_json TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS capability_verdicts (
          id TEXT PRIMARY KEY, project_id TEXT, source TEXT NOT NULL,
          manifest_version TEXT NOT NULL, status TEXT NOT NULL,
          verdict_json TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS evaluation_runs (
          id TEXT PRIMARY KEY, suite_version TEXT NOT NULL, status TEXT NOT NULL,
          report_json TEXT NOT NULL, created_at TEXT NOT NULL
        );
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(projects)").fetchall()}
        if "requirements_json" not in columns:
            db.execute("ALTER TABLE projects ADD COLUMN requirements_json TEXT")
        log_columns = {row["name"] for row in db.execute("PRAGMA table_info(ai_logs)").fetchall()}
        if "usage_json" not in log_columns:
            db.execute("ALTER TABLE ai_logs ADD COLUMN usage_json TEXT NOT NULL DEFAULT '{}'")
        planning_columns = {row["name"] for row in db.execute("PRAGMA table_info(planning_runs)").fetchall()}
        if "capability_verdict_json" not in planning_columns:
            db.execute("ALTER TABLE planning_runs ADD COLUMN capability_verdict_json TEXT")
        if "strategies_json" not in planning_columns:
            db.execute("ALTER TABLE planning_runs ADD COLUMN strategies_json TEXT NOT NULL DEFAULT '[]'")


def project_row(project_id: str) -> dict[str, Any] | None:
    with connection() as db:
        row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if not row: return None
        data = dict(row)
        data["spec"] = json.loads(data.pop("spec_json")) if data["spec_json"] else None
        data["pending_questions"] = json.loads(data.pop("questions_json"))
        data["artifacts"] = json.loads(data.pop("artifacts_json"))
        raw_requirements = data.pop("requirements_json", None)
        data["requirements"] = json.loads(raw_requirements) if raw_requirements else None
        messages = db.execute("SELECT role, content, metadata_json, created_at FROM messages WHERE project_id=? ORDER BY id", (project_id,)).fetchall()
        data["messages"] = [{"role": m["role"], "content": m["content"], "metadata": json.loads(m["metadata_json"]), "created_at": m["created_at"]} for m in messages]
        return data


def add_message(project_id: str, role: str, content: str, metadata: dict | None = None) -> None:
    with connection() as db:
        db.execute("INSERT INTO messages(project_id,role,content,metadata_json,created_at) VALUES(?,?,?,?,?)", (project_id, role, content, json.dumps(metadata or {}), now()))
        db.execute("UPDATE projects SET updated_at=? WHERE id=?", (now(), project_id))


def update_project(project_id: str, **values) -> None:
    mapping = {"spec": "spec_json", "pending_questions": "questions_json", "artifacts": "artifacts_json",
               "requirements": "requirements_json"}
    cooked = {}
    for key, value in values.items(): cooked[mapping.get(key, key)] = json.dumps(value) if key in mapping else value
    cooked["updated_at"] = now()
    clause = ", ".join(f"{k}=?" for k in cooked)
    with connection() as db:
        db.execute(f"UPDATE projects SET {clause} WHERE id=?", (*cooked.values(), project_id))
