"""Thread-safe SQLite database for ONU remarks / notes (full CRUD)."""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "notes.db"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class NotesStore:
    """Persistent SQLite storage for customer / ONU remarks."""

    def __init__(self, db_path: Path | None = None) -> None:
        env_path = os.getenv("NOTES_DB_PATH", "").strip()
        self.db_path = Path(env_path) if env_path else (db_path or DEFAULT_DB_PATH)
        self._lock = threading.RLock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self) -> None:
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS onu_notes (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            olt_short TEXT NOT NULL,
                            onu_name TEXT NOT NULL,
                            onu_id TEXT NOT NULL DEFAULT '',
                            pon_port TEXT NOT NULL DEFAULT '',
                            note TEXT NOT NULL,
                            created_by TEXT NOT NULL DEFAULT '',
                            created_at TEXT NOT NULL,
                            updated_at TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE INDEX IF NOT EXISTS idx_onu_notes_lookup
                        ON onu_notes (olt_short, LOWER(onu_name))
                        """
                    )
            self._initialized = True

    def _ensure_init(self) -> None:
        if not self._initialized:
            self.init_db()

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "olt_short": str(row["olt_short"]),
            "onu_name": str(row["onu_name"]),
            "onu_id": str(row["onu_id"]),
            "pon_port": str(row["pon_port"]),
            "note": str(row["note"]),
            "created_by": str(row["created_by"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def list_notes(
        self,
        *,
        olt_short: str | None = None,
        onu_name: str | None = None,
        q: str | None = None,
    ) -> list[dict[str, Any]]:
        self._ensure_init()
        clauses: list[str] = []
        params: list[Any] = []

        if olt_short:
            clauses.append("olt_short = ?")
            params.append(olt_short.strip())
        if onu_name:
            clauses.append("LOWER(onu_name) = LOWER(?)")
            params.append(onu_name.strip())
        if q:
            like = f"%{q.strip().lower()}%"
            clauses.append(
                "(LOWER(onu_name) LIKE ? OR LOWER(onu_id) LIKE ? OR LOWER(note) LIKE ?)"
            )
            params.extend([like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM onu_notes {where_sql} ORDER BY updated_at DESC, id DESC"

        with self._lock:
            with closing(self._connect()) as conn:
                rows = conn.execute(sql, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_note_counts_by_olt(self, olt_short: str) -> dict[str, int]:
        """Return map of lowercase(onu_name) -> count of saved notes on an OLT."""
        self._ensure_init()
        with self._lock:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    """
                    SELECT LOWER(onu_name) AS key_name, COUNT(*) AS cnt
                    FROM onu_notes
                    WHERE olt_short = ?
                    GROUP BY LOWER(onu_name)
                    """,
                    (olt_short.strip(),),
                ).fetchall()
        return {str(r["key_name"]): int(r["cnt"]) for r in rows}

    def create_note(
        self,
        *,
        olt_short: str,
        onu_name: str,
        note: str,
        onu_id: str = "",
        pon_port: str = "",
        created_by: str = "",
    ) -> dict[str, Any]:
        self._ensure_init()
        now = _utc_now_iso()
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    cursor = conn.execute(
                        """
                        INSERT INTO onu_notes (olt_short, onu_name, onu_id, pon_port, note, created_by, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            olt_short.strip(),
                            onu_name.strip(),
                            onu_id.strip(),
                            pon_port.strip(),
                            note.strip(),
                            created_by.strip(),
                            now,
                            now,
                        ),
                    )
                    note_id = int(cursor.lastrowid)
                    row = conn.execute("SELECT * FROM onu_notes WHERE id = ?", (note_id,)).fetchone()
        return self._row_to_dict(row)

    def update_note(self, note_id: int, *, note: str) -> dict[str, Any] | None:
        self._ensure_init()
        now = _utc_now_iso()
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    cur = conn.execute(
                        "UPDATE onu_notes SET note = ?, updated_at = ? WHERE id = ?",
                        (note.strip(), now, note_id),
                    )
                    if cur.rowcount == 0:
                        return None
                    row = conn.execute("SELECT * FROM onu_notes WHERE id = ?", (note_id,)).fetchone()
        return self._row_to_dict(row)

    def delete_note(self, note_id: int) -> bool:
        self._ensure_init()
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    cur = conn.execute("DELETE FROM onu_notes WHERE id = ?", (note_id,))
                    return cur.rowcount > 0
