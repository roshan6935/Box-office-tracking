from __future__ import annotations

import csv
import io
import os
from pathlib import Path
from typing import Any, Optional

import yaml
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse

from box_office.aggregator import aggregate_run
from box_office.breakdown import build_breakdown
from box_office.db import BoxOfficeDB
from box_office.films import film_runtime, find_film, get_films
from box_office.tracker import BoxOfficeTracker


def load_config(config_path: str = "config.yaml") -> dict[str, Any]:
    path = Path(config_path)
    if not path.exists():
        path = Path("config.example.yaml")
    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}


def create_app(config_path: str = "config.yaml") -> FastAPI:
    config = load_config(config_path)
    db_path = config.get("database", {}).get("path", "data/box_office.db")
    db = BoxOfficeDB(db_path)
    tracker = BoxOfficeTracker(config, db)

    app = FastAPI(title="Live Box Office Tracker — India & Worldwide")
    template_path = Path(__file__).parent / "templates" / "index.html"

    @app.get("/", response_class=HTMLResponse)
    async def dashboard() -> str:
        return template_path.read_text(encoding="utf-8")

    @app.get("/api/runs")
    async def list_runs(limit: int = 30) -> list[dict]:
        return db.list_runs(limit=limit)

    @app.get("/api/films")
    async def list_films() -> list[dict[str, Any]]:
        return [
            {
                "name": f.get("name"),
                "release_date": f.get("release_date"),
                "runtime_minutes": int(f.get("runtime_minutes", 151)),
            }
            for f in get_films(config)
        ]

    @app.get("/api/summary")
    async def get_summary(
        run_id: Optional[str] = Query(default=None),
        film: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        film_cfg = find_film(config, film)
        if film and film_cfg is None:
            raise HTTPException(status_code=404, detail=f"Unknown film: {film}")
        if film_cfg is None and get_films(config):
            film_cfg = get_films(config)[0]
        film_name = film_cfg.get("name") if film_cfg else None

        run = None
        if run_id:
            runs = [r for r in db.list_runs(limit=100) if r["run_id"] == run_id]
            run = runs[0] if runs else None
        elif film_name:
            # Latest run for the selected film (runs are stored per film).
            run = next((r for r in db.list_runs(limit=200) if r["film_name"] == film_name), None)
        else:
            run = db.get_latest_run()

        if not run:
            return {"run": None, "summary": None, "india_states": [], "overseas_territories": []}

        shows = db.get_shows_for_run(run["run_id"])
        agg = aggregate_run(shows)
        runtime = film_runtime(film_cfg) if film_cfg else 151
        # Cumulative India totals (latest snapshot per show across runs) for this film.
        # Statuses are computed at request time, so running/completed flip without a re-scrape.
        return {
            "run": run,
            "film": film_name,
            "breakdown": build_breakdown(db.get_latest_india_shows(film_name), runtime_min=runtime),
            **agg,
        }

    @app.get("/api/history")
    async def get_history(limit: int = 20, film: Optional[str] = Query(default=None)) -> list[dict[str, Any]]:
        runs = list(reversed(db.list_runs(limit=limit)))
        points = []
        for r in runs:
            if r["status"] != "completed":
                continue
            if film and r["film_name"] != film:
                continue
            shows = db.get_shows_for_run(r["run_id"])
            agg = aggregate_run(shows)
            s = agg["summary"]
            points.append(
                {
                    "run_id": r["run_id"],
                    "timestamp": r["started_at"],
                    "india_gross_cr": s["india_gross_cr"],
                    "overseas_gross_cr": s["overseas_gross_cr"],
                    "worldwide_gross_cr": s["worldwide_gross_cr"],
                    "worldwide_sold_seats": s["worldwide_sold_seats"],
                }
            )
        return points

    @app.post("/api/scrape")
    async def trigger_scrape(
        demo: bool = Query(default=False),
        growth_factor: float = Query(default=1.0),
        film: Optional[str] = Query(default=None),
    ) -> Any:
        if film:
            return await tracker.run_snapshot(film_name=film, demo=demo, growth_factor=growth_factor)
        return await tracker.run_all(demo=demo, growth_factor=growth_factor)

    @app.get("/api/export/csv")
    async def export_csv(run_id: Optional[str] = Query(default=None)) -> StreamingResponse:
        run = db.get_latest_run() if not run_id else {"run_id": run_id}
        if not run:
            raise HTTPException(status_code=404, detail="No snapshot runs found")
        shows = db.get_shows_for_run(run["run_id"])
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "market",
                "provider",
                "country",
                "state_or_territory",
                "city",
                "theatre_name",
                "show_date",
                "show_time",
                "format",
                "total_seats",
                "sold_seats",
                "occupancy_pct",
                "currency",
                "gross_local",
                "gross_inr",
                "gross_usd",
            ]
        )
        for s in shows:
            writer.writerow(
                [
                    s.market,
                    s.provider,
                    s.country,
                    s.state_or_territory,
                    s.city,
                    s.theatre_name,
                    s.show_date,
                    s.show_time,
                    s.format,
                    s.total_seats,
                    s.sold_seats,
                    s.occupancy_pct,
                    s.currency,
                    s.gross_local,
                    s.gross_inr,
                    s.gross_usd,
                ]
            )
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=box_office_{run['run_id']}.csv"},
        )

    return app
