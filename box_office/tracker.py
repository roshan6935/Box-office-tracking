from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Optional

from box_office.aggregator import aggregate_run
from box_office.breakdown import build_breakdown, now_ist
from box_office.db import BoxOfficeDB
from box_office.demo_data import generate_demo_shows
from box_office.films import film_config, film_runtime, find_film, get_films
from box_office.models import ShowRecord, SnapshotRun
from box_office.providers.india_bms import BookMyShowProvider
from box_office.providers.india_district import DistrictProvider
from box_office.providers.overseas import OverseasPortalProvider

logger = logging.getLogger(__name__)


class BoxOfficeTracker:
    """Coordinates live scraping (BMS + District, plus overseas portals) for every configured film."""

    def __init__(self, config: dict[str, Any], db: BoxOfficeDB) -> None:
        self.config = config
        self.db = db

    def films(self) -> list[dict[str, Any]]:
        return get_films(self.config)

    @staticmethod
    def _providers(fcfg: dict[str, Any]) -> list[Any]:
        # Providers are built per film: each one reads its own `film` block from the config.
        return [BookMyShowProvider(fcfg), DistrictProvider(fcfg), OverseasPortalProvider(fcfg)]

    def _show_dates(self, film: dict[str, Any], show_date: Optional[str]) -> list[str]:
        if show_date:
            return [show_date]
        dates = film.get("show_dates") or ["today"]
        resolved: list[str] = []
        for d in dates:
            # "today" = current IST date, so a long-running tracker rolls over at midnight.
            resolved.append(now_ist().date().isoformat() if str(d).lower() == "today" else str(d))
        return resolved

    async def run_snapshot(
        self,
        film_name: Optional[str] = None,
        show_date: Optional[str] = None,
        demo: bool = False,
        growth_factor: float = 1.0,
    ) -> dict[str, Any]:
        film = find_film(self.config, film_name)
        if film is None:
            names = ", ".join(f.get("name", "?") for f in self.films())
            raise ValueError(f"Unknown or ambiguous film {film_name!r}. Configured films: {names}")

        film_name = str(film.get("name", "Untitled Film"))
        fcfg = film_config(self.config, film)
        dates = self._show_dates(film, show_date)
        label_date = ",".join(dates)

        run_id = f"run_{uuid.uuid4().hex[:10]}"
        run = SnapshotRun(
            run_id=run_id,
            film_name=film_name,
            show_date=label_date,
            status="running",
            notes="demo" if demo else "live",
        )
        self.db.create_run(run)

        try:
            if demo:
                all_shows = generate_demo_shows(run_id, film_name, dates[0], growth_factor=growth_factor)
            else:
                providers = self._providers(fcfg)
                tasks = [p.track_film(run_id, film_name, d) for p in providers for d in dates]
                results = await asyncio.gather(*tasks, return_exceptions=True)
                all_shows: list[ShowRecord] = []
                for res in results:
                    if isinstance(res, list):
                        all_shows.extend(res)
                    elif isinstance(res, Exception):
                        logger.error("[%s] Provider failed: %s", film_name, res)

            self.db.insert_shows(all_shows)
            self.db.finish_run(run_id, "completed", len(all_shows), notes="demo" if demo else "live")
            agg = aggregate_run(all_shows)
            # Totals use the latest snapshot of every show for THIS film across all runs.
            breakdown = build_breakdown(
                self.db.get_latest_india_shows(film_name), runtime_min=film_runtime(film)
            )
            return {
                "run_id": run_id,
                "film_name": film_name,
                "show_date": label_date,
                "breakdown": breakdown,
                **agg,
            }
        except Exception as exc:
            self.db.finish_run(run_id, "failed", 0, notes=str(exc))
            raise

    async def run_all(
        self,
        show_date: Optional[str] = None,
        demo: bool = False,
        growth_factor: float = 1.0,
    ) -> list[dict[str, Any]]:
        """Track every configured film one after another (BookMyShow throttling is per process)."""
        results: list[dict[str, Any]] = []
        for film in self.films():
            name = str(film.get("name"))
            try:
                results.append(
                    await self.run_snapshot(
                        film_name=name, show_date=show_date, demo=demo, growth_factor=growth_factor
                    )
                )
            except Exception as exc:
                logger.error("[%s] snapshot failed: %s", name, exc)
                results.append({"film_name": name, "error": str(exc)})
        return results
