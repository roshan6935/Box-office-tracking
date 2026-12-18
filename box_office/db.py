from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from typing import Optional

from box_office.models import ShowRecord, SnapshotRun


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS snapshot_runs (
    run_id TEXT PRIMARY KEY,
    film_name TEXT NOT NULL,
    show_date TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    status TEXT NOT NULL,
    total_shows_scraped INTEGER DEFAULT 0,
    notes TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS show_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    film_name TEXT NOT NULL,
    provider TEXT NOT NULL,
    market TEXT NOT NULL,
    country TEXT NOT NULL,
    state_or_territory TEXT NOT NULL,
    city TEXT NOT NULL,
    theatre_name TEXT NOT NULL,
    theatre_id TEXT DEFAULT '',
    screen_name TEXT DEFAULT '',
    show_date TEXT NOT NULL,
    show_time TEXT NOT NULL,
    language TEXT DEFAULT 'Unknown',
    format TEXT DEFAULT '2D',
    currency TEXT DEFAULT 'INR',
    tiers_json TEXT DEFAULT '[]',
    total_seats INTEGER DEFAULT 0,
    sold_seats INTEGER DEFAULT 0,
    blocked_seats INTEGER DEFAULT 0,
    available_seats INTEGER DEFAULT 0,
    gross_local REAL DEFAULT 0.0,
    gross_inr REAL DEFAULT 0.0,
    gross_usd REAL DEFAULT 0.0,
    occupancy_pct REAL DEFAULT 0.0,
    source_url TEXT DEFAULT '',
    scraped_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES snapshot_runs(run_id)
);

CREATE INDEX IF NOT EXISTS idx_show_records_run_market ON show_records(run_id, market);
CREATE INDEX IF NOT EXISTS idx_show_records_state ON show_records(run_id, state_or_territory);
CREATE INDEX IF NOT EXISTS idx_show_records_provider ON show_records(run_id, provider);
"""


class BoxOfficeDB:
    """SQLite persistence layer for tracking snapshots and historical growth."""

    def __init__(self, db_path: str = "data/box_office.db") -> None:
        self.db_path = db_path
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def create_run(self, run: SnapshotRun) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO snapshot_runs (run_id, film_name, show_date, started_at, completed_at, status, total_shows_scraped, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.run_id,
                    run.film_name,
                    run.show_date,
                    run.started_at.isoformat(),
                    run.completed_at.isoformat() if run.completed_at else None,
                    run.status,
                    run.total_shows_scraped,
                    run.notes,
                ),
            )

    def finish_run(self, run_id: str, status: str, total_shows: int, notes: str = "") -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE snapshot_runs
                SET completed_at = ?, status = ?, total_shows_scraped = ?, notes = ?
                WHERE run_id = ?
                """,
                (datetime.utcnow().isoformat(), status, total_shows, notes, run_id),
            )

    def insert_shows(self, shows: list[ShowRecord]) -> None:
        if not shows:
            return
        rows = [
            (
                s.run_id,
                s.film_name,
                s.provider,
                s.market,
                s.country,
                s.state_or_territory,
                s.city,
                s.theatre_name,
                s.theatre_id,
                s.screen_name,
                s.show_date,
                s.show_time,
                s.language,
                s.format,
                s.currency,
                json.dumps([t.model_dump() for t in s.tiers]),
                s.total_seats,
                s.sold_seats,
                s.blocked_seats,
                s.available_seats,
                s.gross_local,
                s.gross_inr,
                s.gross_usd,
                s.occupancy_pct,
                s.source_url,
                s.scraped_at.isoformat(),
            )
            for s in shows
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO show_records (
                    run_id, film_name, provider, market, country, state_or_territory,
                    city, theatre_name, theatre_id, screen_name, show_date, show_time,
                    language, format, currency, tiers_json, total_seats, sold_seats,
                    blocked_seats, available_seats, gross_local, gross_inr, gross_usd,
                    occupancy_pct, source_url, scraped_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

    def list_runs(self, limit: int = 30) -> list[dict]:
        with self._connect() as conn:
            cur = conn.execute(
                "SELECT * FROM snapshot_runs ORDER BY started_at DESC LIMIT ?",
                (limit,),
            )
            return [dict(r) for r in cur.fetchall()]

    def get_latest_run(self) -> Optional[dict]:
        runs = self.list_runs(limit=1)
        return runs[0] if runs else None

    def latest_overseas_run(self, film_name: str) -> Optional[dict]:
        """Most recent run for this film that stored overseas territory rows."""
        with self._connect() as conn:
            cur = conn.execute(
                """
                SELECT r.* FROM snapshot_runs r
                WHERE r.film_name = ?
                  AND r.run_id IN (SELECT DISTINCT run_id FROM show_records WHERE market = 'overseas' AND film_name = ?)
                ORDER BY r.started_at DESC LIMIT 1
                """,
                (film_name, film_name),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def get_shows_for_run(self, run_id: str) -> list[ShowRecord]:
        with self._connect() as conn:
            cur = conn.execute(
                "SELECT * FROM show_records WHERE run_id = ?",
                (run_id,),
            )
            records: list[ShowRecord] = []
            for row in cur.fetchall():
                d = dict(row)
                d.pop("id", None)
                tiers_raw = json.loads(d.pop("tiers_json", "[]"))
                d["tiers"] = tiers_raw
                records.append(ShowRecord(**d))
            return records

    def get_latest_india_shows(self, film_name: Optional[str] = None) -> list[ShowRecord]:
        """
        Latest snapshot of every India show across ALL runs, optionally for one film.

        A show is identified by (film, provider, theatre_id, show_date, show_time). Once a show
        stops appearing on the portals, its last captured numbers remain here, so completed
        shows keep their final values instead of disappearing from the totals.
        """
        film_clause = "AND film_name = ?" if film_name else ""
        params: tuple = (film_name,) if film_name else ()
        with self._connect() as conn:
            cur = conn.execute(
                f"""
                SELECT * FROM show_records
                WHERE id IN (
                    SELECT MAX(id) FROM show_records
                    WHERE market = 'india' {film_clause}
                    GROUP BY film_name, provider, theatre_id, show_date, show_time
                )
                {film_clause}
                """,
                params + params,
            )
            records: list[ShowRecord] = []
            for row in cur.fetchall():
                d = dict(row)
                d.pop("id", None)
                d["tiers"] = json.loads(d.pop("tiers_json", "[]"))
                records.append(ShowRecord(**d))
            return records
