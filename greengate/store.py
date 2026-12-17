"""SQLite run store for the GreenGate MVP."""

from __future__ import annotations

import json
import secrets
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from greengate.models import EvidenceBundle, FailureAssessment, WorkflowFailure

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
  evidence_digest TEXT,
  payload_json TEXT,
  patch_text TEXT,
  approval_status TEXT NOT NULL DEFAULT 'not_required',
  approval_note TEXT,
  approved_by TEXT,
  approved_at TEXT,
  run_attempt INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  message TEXT NOT NULL,
  detail_json TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_run_events_run ON run_events(run_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_workflow
  ON runs(repository, workflow_run_id);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _digest(evidence: dict[str, Any] | None) -> str | None:
    if not evidence:
        return None
    try:
        return EvidenceBundle(**evidence).digest()
    except (TypeError, ValueError):
        return None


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
    approval_status: str = "not_required"
    approval_note: str | None = None
    approved_by: str | None = None
    approved_at: str | None = None
    has_patch: bool = False
    run_attempt: int = 1
    evidence_digest: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RunStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.executescript(_SCHEMA)
            cols = {row[1] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
            for name, ddl in (
                ("patch_text", "TEXT"),
                ("evidence_digest", "TEXT"),
                ("approval_status", "TEXT NOT NULL DEFAULT 'not_required'"),
                ("approval_note", "TEXT"),
                ("approved_by", "TEXT"),
                ("approved_at", "TEXT"),
                ("run_attempt", "INTEGER NOT NULL DEFAULT 1"),
            ):
                if name not in cols:
                    conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {ddl}")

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
                existing_record = self._from_row(existing)
                if (
                    existing_record.status == "rerun_requested"
                    and failure.run_attempt > existing_record.run_attempt
                ):
                    conn.execute(
                        "UPDATE runs SET conclusion=?, run_attempt=?, status='received', "
                        "payload_json=?, evidence_json=NULL, evidence_digest=NULL, "
                        "patch_text=NULL, approval_status='not_required', approval_note=NULL, "
                        "approved_by=NULL, approved_at=NULL, updated_at=? WHERE id=?",
                        (
                            failure.conclusion,
                            failure.run_attempt,
                            json.dumps(payload, ensure_ascii=False) if payload else None,
                            now,
                            existing_record.id,
                        ),
                    )
                    conn.commit()
                    row = conn.execute(
                        "SELECT * FROM runs WHERE id=?", (existing_record.id,)
                    ).fetchone()
                    return self._from_row(row)
                return existing_record
            conn.execute(
                "INSERT INTO runs (id, repository, workflow_name, workflow_run_id, run_url, "
                "branch, sha, conclusion, status, failure_class, auto_fixable, rerun_first, "
                "evidence_json, payload_json, run_attempt, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                    int(getattr(failure, "run_attempt", 1) or 1),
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
                "evidence_json=COALESCE(?, evidence_json), "
                "evidence_digest=COALESCE(?, evidence_digest), updated_at=? WHERE id=?",
                (
                    status,
                    assessment.failure_class.value,
                    int(assessment.auto_fixable),
                    int(assessment.rerun_first),
                    json.dumps(evidence, ensure_ascii=False) if evidence else None,
                    _digest(evidence),
                    now,
                    run_id,
                ),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return self._from_row(row)

    def claim_run(self, run_id: str) -> bool:
        now = _now()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE runs SET status='processing', updated_at=? WHERE id=? "
                "AND status NOT IN ('processing', 'pr_opened', 'approval_required', "
                "'approved', 'resolved')",
                (now, run_id),
            )
            conn.commit()
            return cur.rowcount == 1

    def reset_for_retry(self, run_id: str) -> bool:
        now = _now()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE runs SET status='received', updated_at=? WHERE id=? "
                "AND status NOT IN ('processing', 'pr_opened', 'approval_required', "
                "'approved', 'resolved')",
                (now, run_id),
            )
            conn.commit()
            return cur.rowcount == 1

    def claim_approval(self, run_id: str) -> bool:
        now = _now()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE runs SET approval_status='publishing', updated_at=? "
                "WHERE id=? AND approval_status='pending'",
                (now, run_id),
            )
            conn.commit()
            return cur.rowcount == 1

    def set_patch(self, run_id: str, patch_text: str) -> None:
        now = _now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET patch_text=?, updated_at=? WHERE id=?",
                (patch_text, now, run_id),
            )
            conn.commit()

    def get_patch(self, run_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT patch_text FROM runs WHERE id=?", (run_id,)).fetchone()
        return None if row is None else row["patch_text"]

    def set_approval(
        self,
        run_id: str,
        *,
        approval_status: str,
        note: str | None = None,
        actor: str | None = None,
        status: str | None = None,
    ) -> RunRecord | None:
        now = _now()
        with self._connect() as conn:
            sets = ["approval_status=?", "approval_note=COALESCE(?, approval_note)", "updated_at=?"]
            params: list[Any] = [approval_status, note, now]
            if actor is not None:
                sets.append("approved_by=?")
                params.append(actor)
                sets.append("approved_at=?")
                params.append(now)
            if status is not None:
                sets.append("status=?")
                params.append(status)
            params.append(run_id)
            cur = conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE id=?", params)
            conn.commit()
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return self._from_row(row)

    def add_event(
        self,
        run_id: str,
        kind: str,
        message: str,
        *,
        detail: dict[str, Any] | None = None,
    ) -> None:
        now = _now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO run_events (run_id, kind, message, detail_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    run_id,
                    kind,
                    message,
                    json.dumps(detail, ensure_ascii=False) if detail else None,
                    now,
                ),
            )
            conn.commit()

    def list_events(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM run_events WHERE run_id=? ORDER BY id ASC", (run_id,)
            ).fetchall()
        events: list[dict[str, Any]] = []
        for row in rows:
            detail = None
            if row["detail_json"]:
                try:
                    detail = json.loads(row["detail_json"])
                except json.JSONDecodeError:
                    detail = None
            events.append(
                {
                    "id": int(row["id"]),
                    "run_id": str(row["run_id"]),
                    "kind": str(row["kind"]),
                    "message": str(row["message"]),
                    "detail": detail,
                    "created_at": str(row["created_at"]),
                }
            )
        return events

    def get_by_workflow(self, repository: str, workflow_run_id: int) -> RunRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM runs WHERE repository=? AND workflow_run_id=?",
                (repository, workflow_run_id),
            ).fetchone()
        return None if row is None else self._from_row(row)

    def update_from_webhook(
        self,
        run_id: str,
        *,
        conclusion: str,
        run_attempt: int,
        status: str,
        payload: dict[str, Any] | None = None,
    ) -> RunRecord | None:
        now = _now()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE runs SET conclusion=?, run_attempt=?, status=?, "
                "payload_json=COALESCE(?, payload_json), updated_at=? WHERE id=?",
                (
                    conclusion,
                    run_attempt,
                    status,
                    json.dumps(payload, ensure_ascii=False) if payload else None,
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

    def set_status(self, run_id: str, status: str) -> RunRecord | None:
        now = _now()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE runs SET status=?, updated_at=? WHERE id=?",
                (status, now, run_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return self._from_row(row)

    def list_all_runs(self, limit: int = 10000) -> list[RunRecord]:
        limit = max(1, min(int(limit), 10000))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._from_row(row) for row in rows]

    def list_runs(
        self,
        limit: int = 50,
        offset: int = 0,
        order: str = "desc",
        order_by: str = "created_at",
    ) -> list[RunRecord]:
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))
        order_by_column = "updated_at" if order_by == "updated_at" else "created_at"
        direction = "ASC" if order == "asc" else "DESC"
        # Interpolate only allowlisted identifiers/directions; caller values are bound.
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM runs ORDER BY {order_by_column} {direction} LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [self._from_row(row) for row in rows]

    def count_runs(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM runs").fetchone()
        return int(row[0])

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
            approval_status=str(row["approval_status"] or "not_required"),
            approval_note=row["approval_note"],
            approved_by=row["approved_by"],
            approved_at=row["approved_at"],
            has_patch=bool(row["patch_text"]),
            run_attempt=int(row["run_attempt"] or 1),
            evidence_digest=row["evidence_digest"],
        )
