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

CREATE TABLE IF NOT EXISTS films (
    name TEXT PRIMARY KEY,
    priority INTEGER DEFAULT 100,
    release_date TEXT DEFAULT '',
    runtime_minutes INTEGER DEFAULT 151,
    industry TEXT DEFAULT '',
    show_dates_json TEXT DEFAULT '["today"]',
    providers_json TEXT DEFAULT '{}',
    active INTEGER DEFAULT 1,
    discovered_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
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

    def get_latest_overseas_shows(self, film_name: str) -> list[ShowRecord]:
        """
        Latest overseas territory rows for a film merged across runs.

        Takes the latest captured row per (provider, state_or_territory) so a transient
        failure from one source (e.g. The Numbers or BOM timing out on a single cron run)
        never wipes out previously captured territories, then picks the highest gross_usd
        per territory across providers.
        """
        with self._connect() as conn:
            cur = conn.execute(
                """
                SELECT s.* FROM show_records s
                INNER JOIN (
                    SELECT provider, state_or_territory, MAX(id) AS max_id
                    FROM show_records
                    WHERE market = 'overseas' AND film_name = ?
                    GROUP BY provider, state_or_territory
                ) latest ON s.id = latest.max_id
                """,
                (film_name,),
            )
            latest_rows: list[ShowRecord] = []
            for row in cur.fetchall():
                d = dict(row)
                d.pop("id", None)
                d["tiers"] = json.loads(d.pop("tiers_json", "[]"))
                latest_rows.append(ShowRecord(**d))

        has_the_numbers = any(r.provider == "the_numbers" for r in latest_rows)
        best_by_territory: dict[str, ShowRecord] = {}
        for r in latest_rows:
            if (
                has_the_numbers
                and r.provider == "boxofficemojo"
                and r.state_or_territory == "Other Overseas (Unallocated)"
            ):
                continue
            prev = best_by_territory.get(r.state_or_territory)
            if prev is None or r.gross_usd > prev.gross_usd:
                best_by_territory[r.state_or_territory] = r
        return sorted(best_by_territory.values(), key=lambda r: -r.gross_usd)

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

    def upsert_film(self, film: dict) -> None:
        """Insert or update a film entry in the DB-backed catalog."""
        now = datetime.utcnow().isoformat()
        name = str(film["name"]).strip()
        priority = int(film.get("priority", 100))
        release_date = str(film.get("release_date") or "").strip()
        runtime_minutes = int(film.get("runtime_minutes", 151))
        industry = str(film.get("industry") or "").strip()
        show_dates_json = json.dumps(film.get("show_dates") or ["today"])
        providers_json = json.dumps(film.get("providers") or {})
        active = 1 if film.get("active", True) else 0
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO films (
                    name, priority, release_date, runtime_minutes, industry,
                    show_dates_json, providers_json, active, discovered_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    priority = excluded.priority,
                    release_date = CASE WHEN excluded.release_date != '' THEN excluded.release_date ELSE films.release_date END,
                    runtime_minutes = excluded.runtime_minutes,
                    industry = CASE WHEN excluded.industry != '' THEN excluded.industry ELSE films.industry END,
                    show_dates_json = excluded.show_dates_json,
                    providers_json = excluded.providers_json,
                    active = excluded.active,
                    updated_at = excluded.updated_at
                """,
                (
                    name,
                    priority,
                    release_date,
                    runtime_minutes,
                    industry,
                    show_dates_json,
                    providers_json,
                    active,
                    now,
                    now,
                ),
            )

    def list_films(self, active_only: bool = True) -> list[dict]:
        """Return all films from the DB ordered by priority, then name."""
        clause = "WHERE active = 1" if active_only else ""
        with self._connect() as conn:
            cur = conn.execute(
                f"SELECT * FROM films {clause} ORDER BY priority ASC, name ASC"
            )
            out: list[dict] = []
            for row in cur.fetchall():
                d = dict(row)
                entry: dict = {
                    "name": d["name"],
                    "priority": int(d.get("priority", 100)),
                    "release_date": d.get("release_date") or "",
                    "runtime_minutes": int(d.get("runtime_minutes", 151)),
                    "show_dates": json.loads(d.get("show_dates_json") or '["today"]'),
                    "providers": json.loads(d.get("providers_json") or "{}"),
                    "active": bool(d.get("active", 1)),
                }
                if d.get("industry"):
                    entry["industry"] = d["industry"]
                out.append(entry)
            return out

    def seed_films_from_config(self, config: dict) -> int:
        """One-time seed: if the films table is empty, import entries from config.yaml."""
        if self.list_films(active_only=False):
            return 0
        seed = config.get("films") or ([config["film"]] if config.get("film") else [])
        for f in seed:
            if f and f.get("name"):
                self.upsert_film(dict(f))
        return len(seed)

