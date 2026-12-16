"""SQLite run store for the GreenGate MVP."""

from __future__ import annotations

import json
import secrets
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from greengate.models import FailureAssessment, WorkflowFailure

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  repository TEXT NOT NULL,
  workflow_name TEXT NOT NULL,
  workflow_run_id INTEGER NOT NULL,
  run_url TEXT,
  branch TEXT,
  sha TEXT,
  conclusion TEXT NOT NULL,
  status TEXT NOT NULL,
  failure_class TEXT NOT NULL,
  auto_fixable INTEGER NOT NULL DEFAULT 0,
  rerun_first INTEGER NOT NULL DEFAULT 0,
  evidence_json TEXT,
  payload_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_workflow
  ON runs(repository, workflow_run_id);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class RunRecord:
    id: str
    repository: str
    workflow_name: str
    workflow_run_id: int
    run_url: str | None
    branch: str | None
    sha: str | None
    conclusion: str
    status: str
    failure_class: str
    auto_fixable: bool
    rerun_first: bool
    evidence: dict[str, Any] | None
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RunStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def create_run(
        self,
        failure: WorkflowFailure,
        *,
        assessment: FailureAssessment | None = None,
        evidence: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> RunRecord:
        now = _now()
        run_id = f"run_{secrets.token_hex(8)}"
        failure_class = assessment.failure_class.value if assessment else "unknown"
        status = "classified" if assessment else "received"
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM runs WHERE repository=? AND workflow_run_id=?",
                (failure.repository, failure.workflow_run_id),
            ).fetchone()
            if existing is not None:
                return self._from_row(existing)
            conn.execute(
                "INSERT INTO runs (id, repository, workflow_name, workflow_run_id, run_url, "
                "branch, sha, conclusion, status, failure_class, auto_fixable, rerun_first, "
                "evidence_json, payload_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    failure.repository,
                    failure.workflow_name,
                    failure.workflow_run_id,
                    failure.run_url,
                    failure.branch,
                    failure.sha,
                    failure.conclusion,
                    status,
                    failure_class,
                    int(bool(assessment and assessment.auto_fixable)),
                    int(bool(assessment and assessment.rerun_first)),
                    json.dumps(evidence, ensure_ascii=False) if evidence else None,
                    json.dumps(payload, ensure_ascii=False) if payload else None,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return self._from_row(row)

    def update_assessment(
        self,
        run_id: str,
        assessment: FailureAssessment,
        *,
        evidence: dict[str, Any] | None = None,
        status: str = "classified",
    ) -> RunRecord | None:
        now = _now()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE runs SET status=?, failure_class=?, auto_fixable=?, rerun_first=?, "
                "evidence_json=COALESCE(?, evidence_json), updated_at=? WHERE id=?",
                (
                    status,
                    assessment.failure_class.value,
                    int(assessment.auto_fixable),
                    int(assessment.rerun_first),
                    json.dumps(evidence, ensure_ascii=False) if evidence else None,
                    now,
                    run_id,
                ),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return self._from_row(row)

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return None if row is None else self._from_row(row)

    def get_payload(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT payload_json FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None or not row["payload_json"]:
            return None
        try:
            data = json.loads(row["payload_json"])
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def list_runs(self, limit: int = 50) -> list[RunRecord]:
        limit = max(1, min(int(limit), 200))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._from_row(row) for row in rows]

    @staticmethod
    def _from_row(row: sqlite3.Row) -> RunRecord:
        evidence = None
        if row["evidence_json"]:
            try:
                parsed = json.loads(row["evidence_json"])
                evidence = parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                evidence = None
        return RunRecord(
            id=str(row["id"]),
            repository=str(row["repository"]),
            workflow_name=str(row["workflow_name"]),
            workflow_run_id=int(row["workflow_run_id"]),
            run_url=row["run_url"],
            branch=row["branch"],
            sha=row["sha"],
            conclusion=str(row["conclusion"]),
            status=str(row["status"]),
            failure_class=str(row["failure_class"]),
            auto_fixable=bool(row["auto_fixable"]),
            rerun_first=bool(row["rerun_first"]),
            evidence=evidence,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
