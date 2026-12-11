"""Lightweight SQLite persistence for AuditLedger sessions and alert qualifications."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path) -> None:
    """Create SQLite tables if they do not exist."""
    with _connect(db_path) as conn:
        conn.executescript(
            """
            PRAGMA journal_mode=WAL;

            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                analyzed_at TEXT NOT NULL,
                row_count INTEGER NOT NULL,
                schema_info_json TEXT NOT NULL,
                external_scope_json TEXT NOT NULL,
                drift_info_json TEXT NOT NULL,
                kpis_json TEXT NOT NULL,
                charts_json TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS session_records (
                session_id INTEGER NOT NULL,
                row_index INTEGER NOT NULL,
                alert_id TEXT NOT NULL,
                id_ecriture TEXT NOT NULL,
                record_json TEXT NOT NULL,
                PRIMARY KEY (session_id, row_index)
            );

            CREATE INDEX IF NOT EXISTS idx_records_alert_id
                ON session_records (session_id, alert_id);
            CREATE INDEX IF NOT EXISTS idx_records_id_ecriture
                ON session_records (session_id, id_ecriture);

            CREATE TABLE IF NOT EXISTS qualifications (
                session_id INTEGER NOT NULL,
                alert_id TEXT NOT NULL,
                id_ecriture TEXT NOT NULL,
                statut TEXT NOT NULL,
                motif_fp TEXT,
                commentaire TEXT NOT NULL,
                etape_controle TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (session_id, alert_id)
            );

            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                alert_id TEXT NOT NULL,
                id_ecriture TEXT NOT NULL,
                fournisseur TEXT NOT NULL,
                montant REAL NOT NULL,
                old_statut TEXT NOT NULL,
                new_statut TEXT NOT NULL,
                motif_fp TEXT,
                commentaire TEXT NOT NULL,
                changed_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_audit_events_session_alert
                ON audit_events (session_id, alert_id, id DESC);
            """
        )


def save_session(
    db_path: Path,
    *,
    filename: str,
    analyzed_at: str,
    row_count: int,
    schema_info: Dict[str, Any],
    external_scope: Dict[str, Any],
    drift_info: Dict[str, Any],
    kpis: Dict[str, Any],
    charts: Dict[str, Any],
    records: List[Dict[str, Any]],
) -> int:
    """Persist a newly analyzed session as the active session."""
    init_db(db_path)
    with _connect(db_path) as conn:
        conn.execute("UPDATE sessions SET is_active = 0 WHERE is_active = 1")
        cur = conn.execute(
            """
            INSERT INTO sessions (
                filename, analyzed_at, row_count,
                schema_info_json, external_scope_json, drift_info_json,
                kpis_json, charts_json, is_active
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                filename,
                analyzed_at,
                int(row_count),
                json.dumps(schema_info, ensure_ascii=False),
                json.dumps(external_scope, ensure_ascii=False),
                json.dumps(drift_info, ensure_ascii=False),
                json.dumps(kpis, ensure_ascii=False),
                json.dumps(charts, ensure_ascii=False),
            ),
        )
        session_id = int(cur.lastrowid)
        conn.executemany(
            """
            INSERT INTO session_records (
                session_id, row_index, alert_id, id_ecriture, record_json
            ) VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    session_id,
                    int(r["row_index"]),
                    str(r["alert_id"]),
                    str(r["id_ecriture"]),
                    json.dumps(r, ensure_ascii=False),
                )
                for r in records
            ],
        )
        return session_id


def persist_qualifications(
    db_path: Path,
    *,
    session_id: int,
    updated_records: List[Dict[str, Any]],
    kpis: Dict[str, Any],
    charts: Dict[str, Any],
) -> None:
    """Persist one or more alert qualification updates and updated session aggregates."""
    init_db(db_path)
    with _connect(db_path) as conn:
        for rec in updated_records:
            conn.execute(
                """
                INSERT INTO qualifications (
                    session_id, alert_id, id_ecriture,
                    statut, motif_fp, commentaire, etape_controle, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, alert_id) DO UPDATE SET
                    statut = excluded.statut,
                    motif_fp = excluded.motif_fp,
                    commentaire = excluded.commentaire,
                    etape_controle = excluded.etape_controle,
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    str(rec["alert_id"]),
                    str(rec["id_ecriture"]),
                    str(rec["statut_audit"]),
                    rec["motif_fp"],
                    str(rec.get("commentaire") or ""),
                    str(rec["etape_controle"]),
                    str(rec.get("date_qualification") or ""),
                ),
            )
            conn.execute(
                """
                UPDATE session_records
                SET record_json = ?
                WHERE session_id = ? AND alert_id = ?
                """,
                (
                    json.dumps(rec, ensure_ascii=False),
                    session_id,
                    str(rec["alert_id"]),
                ),
            )

        conn.execute(
            """
            UPDATE sessions
            SET kpis_json = ?, charts_json = ?
            WHERE id = ?
            """,
            (
                json.dumps(kpis, ensure_ascii=False),
                json.dumps(charts, ensure_ascii=False),
                session_id,
            ),
        )


def _hydrate_session_row(conn: Any, row: Any) -> Dict[str, Any]:
    """Hydrate a session DB row with ordered records and persisted qualifications."""
    session_id = int(row["id"])
    rec_rows = conn.execute(
        """
        SELECT record_json FROM session_records
        WHERE session_id = ?
        ORDER BY row_index ASC
        """,
        (session_id,),
    ).fetchall()
    records = [json.loads(r["record_json"]) for r in rec_rows]

    qual_rows = conn.execute(
        """
        SELECT alert_id, statut, motif_fp, commentaire, etape_controle, updated_at
        FROM qualifications
        WHERE session_id = ?
        """,
        (session_id,),
    ).fetchall()
    qual_map = {q["alert_id"]: q for q in qual_rows}
    for rec in records:
        q = qual_map.get(rec["alert_id"])
        if q is not None:
            rec["statut_audit"] = q["statut"]
            rec["motif_fp"] = q["motif_fp"]
            rec["commentaire"] = q["commentaire"]
            rec["etape_controle"] = q["etape_controle"]
            rec["date_qualification"] = q["updated_at"]

    return {
        "session_id": session_id,
        "filename": row["filename"],
        "analyzed_at": row["analyzed_at"],
        "row_count": int(row["row_count"]),
        "schema_info": json.loads(row["schema_info_json"]),
        "external_scope": json.loads(row["external_scope_json"]),
        "drift_info": json.loads(row["drift_info_json"]),
        "kpis": json.loads(row["kpis_json"]),
        "charts": json.loads(row["charts_json"]),
        "records": records,
    }


def load_latest_session(db_path: Path) -> Optional[Dict[str, Any]]:
    """Restore the most recent active session and its records/qualifications, if present."""
    if not db_path.exists():
        return None
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM sessions
            WHERE is_active = 1
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM sessions ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return _hydrate_session_row(conn, row)


def list_sessions(db_path: Path, limit: int = 20) -> "list[Dict[str, Any]]":
    """Return compact metadata summaries for stored analysis sessions, newest first."""
    if not db_path.exists():
        return []
    init_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, filename, analyzed_at, row_count, external_scope_json,
                   drift_info_json, kpis_json, is_active
            FROM sessions
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        qual_rows = conn.execute(
            """
            SELECT session_id, COUNT(*) AS cnt
            FROM qualifications
            WHERE statut != 'À vérifier'
            GROUP BY session_id
            """
        ).fetchall()
        qual_counts = {int(q["session_id"]): int(q["cnt"]) for q in qual_rows}

        summaries = []
        for r in rows:
            sid = int(r["id"])
            kpis = json.loads(r["kpis_json"])
            ext = json.loads(r["external_scope_json"])
            drift = json.loads(r["drift_info_json"])
            summaries.append(
                {
                    "session_id": sid,
                    "filename": r["filename"],
                    "analyzed_at": r["analyzed_at"],
                    "row_count": int(r["row_count"]),
                    "alerts_50_plus": int(kpis.get("nb_critiques_elevees", 0)),
                    "alerts_30_plus": int(kpis.get("nb_alertes", 0)),
                    "qualified_count": int(qual_counts.get(sid, kpis.get("nb_qualifiees", 0))),
                    "montant_risque": float(kpis.get("montant_a_risque", 0.0)),
                    "is_external_scope": bool(ext.get("is_external_scope", False)),
                    "distribution_status": drift.get("distribution_status"),
                    "is_active": bool(r["is_active"]),
                }
            )
        return summaries


def activate_session(db_path: Path, session_id: int) -> Optional[Dict[str, Any]]:
    """Mark the requested session active and hydrate its full state from SQLite."""
    if not db_path.exists():
        return None
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE id = ?",
            (int(session_id),),
        ).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE sessions SET is_active = 0")
        conn.execute(
            "UPDATE sessions SET is_active = 1 WHERE id = ?",
            (int(session_id),),
        )
        hydrated = _hydrate_session_row(conn, row)
        conn.commit()
        return hydrated


def load_session_snapshot(db_path: Path, session_id: int) -> Optional[Dict[str, Any]]:
    """Read a stored session without changing which session is marked active."""
    if not db_path.exists():
        return None
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE id = ?",
            (int(session_id),),
        ).fetchone()
        if row is None:
            return None
        return _hydrate_session_row(conn, row)


def delete_session(db_path: Path, session_id: int) -> bool:
    """Delete a stored session and promote the latest remaining session if needed."""
    if not db_path.exists():
        return False
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT id, is_active FROM sessions WHERE id = ?",
            (int(session_id),),
        ).fetchone()
        if row is None:
            return False
        was_active = bool(row["is_active"])
        conn.execute("DELETE FROM audit_events WHERE session_id = ?", (int(session_id),))
        conn.execute("DELETE FROM qualifications WHERE session_id = ?", (int(session_id),))
        conn.execute("DELETE FROM session_records WHERE session_id = ?", (int(session_id),))
        conn.execute("DELETE FROM sessions WHERE id = ?", (int(session_id),))
        if was_active:
            latest = conn.execute(
                "SELECT id FROM sessions ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if latest is not None:
                conn.execute(
                    "UPDATE sessions SET is_active = 1 WHERE id = ?",
                    (int(latest["id"]),),
                )
        conn.commit()
        return True


def log_audit_events(
    db_path: Path,
    *,
    session_id: int,
    events: List[Dict[str, Any]],
) -> None:
    """Append chronological status transition records to the audit_events trail."""
    if not events:
        return
    init_db(db_path)
    with _connect(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO audit_events (
                session_id, alert_id, id_ecriture, fournisseur, montant,
                old_statut, new_statut, motif_fp, commentaire, changed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    int(session_id),
                    str(ev["alert_id"]),
                    str(ev["id_ecriture"]),
                    str(ev.get("fournisseur") or ""),
                    float(ev.get("montant") or 0.0),
                    str(ev["old_statut"]),
                    str(ev["new_statut"]),
                    ev.get("motif_fp"),
                    str(ev.get("commentaire") or ""),
                    str(ev["changed_at"]),
                )
                for ev in events
            ],
        )


def get_audit_trail(
    db_path: Path,
    *,
    session_id: int,
    alert_id: Optional[str] = None,
    limit: int = 40,
) -> "list[Dict[str, Any]]":
    """Fetch chronological status transition history for a session or single alert."""
    if not db_path.exists():
        return []
    init_db(db_path)
    with _connect(db_path) as conn:
        if alert_id:
            rows = conn.execute(
                """
                SELECT id, session_id, alert_id, id_ecriture, fournisseur, montant,
                       old_statut, new_statut, motif_fp, commentaire, changed_at
                FROM audit_events
                WHERE session_id = ? AND alert_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(session_id), str(alert_id), int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, session_id, alert_id, id_ecriture, fournisseur, montant,
                       old_statut, new_statut, motif_fp, commentaire, changed_at
                FROM audit_events
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(session_id), int(limit)),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "session_id": int(r["session_id"]),
                "alert_id": r["alert_id"],
                "id_ecriture": r["id_ecriture"],
                "fournisseur": r["fournisseur"],
                "montant": float(r["montant"]),
                "old_statut": r["old_statut"],
                "new_statut": r["new_statut"],
                "motif_fp": r["motif_fp"],
                "commentaire": r["commentaire"],
                "changed_at": r["changed_at"],
            }
            for r in rows
        ]
