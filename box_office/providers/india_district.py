from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Iterator, Optional

from box_office.models import SeatTier, ShowRecord
from box_office.providers.base import BaseProvider
from box_office.registries.india_targets import DISTRICT_CITIES, infer_state
from box_office.registries.overseas_territories import INR_TO_USD

logger = logging.getLogger(__name__)

NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def _iter_cinema_lists(node: Any) -> Iterator[list[dict[str, Any]]]:
    """Yield every list in the Next.js state that holds cinema objects with sessions."""
    if isinstance(node, dict):
        for value in node.values():
            if isinstance(value, list) and value and isinstance(value[0], dict) and "sessions" in value[0] and "cinemaInfo" in value[0]:
                yield value
            else:
                yield from _iter_cinema_lists(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_cinema_lists(value)


class DistrictProvider(BaseProvider):
    """
    District (Zomato) India, parsed from each city's movie page.

    District server-renders its full showtime state into `__NEXT_DATA__`. Each session has
    `areas` with `price`, `sTotal` (capacity) and `sAvail` (remaining), so sold = sTotal - sAvail.
    """

    provider_name = "district"
    market = "india"

    def _parse_session(
        self,
        run_id: str,
        film_name: str,
        show_date: str,
        cinema: dict[str, Any],
        session: dict[str, Any],
        source_url: str,
    ) -> Optional[ShowRecord]:
        tiers: list[SeatTier] = []
        for area in session.get("areas", []) or []:
            total = int(area.get("sTotal") or 0)
            avail = int(area.get("sAvail") or 0)
            if total <= 0:
                continue
            avail = min(max(avail, 0), total)
            tiers.append(
                SeatTier(
                    tier_name=str(area.get("label") or area.get("code") or "Standard"),
                    price=float(area.get("price") or 0.0),
                    total_seats=total,
                    sold_seats=total - avail,
                    blocked_seats=0,
                    available_seats=avail,
                )
            )
        if not tiers:
            return None

        info = cinema.get("cinemaInfo", {}) or {}
        state = infer_state(str(info.get("state") or info.get("address") or ""), default="Unknown")
        city = str(info.get("city") or "Unknown")
        fmt = str(session.get("scrnFmt") or "2D")

        rec = ShowRecord(
            run_id=run_id,
            film_name=film_name,
            provider=self.provider_name,
            market="india",
            country="India",
            state_or_territory=state,
            city=city,
            theatre_name=str(info.get("name", "Unknown Cinema")),
            theatre_id=f"{cinema.get('id', '')}:{session.get('sid', '')}",
            screen_name=str(session.get("audi") or ""),
            show_date=show_date,
            show_time=str(session.get("showTimeText", "")),
            language=str(session.get("lang") or "Unknown"),
            format=fmt,
            currency="INR",
            tiers=tiers,
            source_url=source_url,
        )
        rec.compute_totals(fx_to_inr=1.0, fx_to_usd=INR_TO_USD, count_blocked_as_sold=self.count_blocked_as_sold)
        return rec

    async def _scrape_city(
        self,
        run_id: str,
        film_name: str,
        show_date: str,
        city_slug: str,
        movie_id: str,
        movie_slug: str,
    ) -> list[ShowRecord]:
        url = f"https://www.district.in/movies/{movie_slug}-movie-tickets-in-{city_slug}-{movie_id}"
        html = await self.fetch_html(url)
        if not html:
            return []
        match = NEXT_DATA_RE.search(html)
        if not match:
            logger.warning("[district] no __NEXT_DATA__ for %s", city_slug)
            return []
        try:
            state_tree = json.loads(match.group(1))
        except json.JSONDecodeError:
            return []

        records: list[ShowRecord] = []
        for cinema_list in _iter_cinema_lists(state_tree):
            for cinema in cinema_list:
                for session in cinema.get("sessions", []) or []:
                    if str(session.get("showDate", "")) != show_date:
                        continue
                    rec = self._parse_session(run_id, film_name, show_date, cinema, session, url)
                    if rec:
                        records.append(rec)
        return records

    async def track_film(
        self,
        run_id: str,
        film_name: str,
        show_date: str,
        states_filter: Optional[list[str]] = None,
    ) -> list[ShowRecord]:
        film_cfg = self.config.get("film", {})
        cfg = film_cfg.get("providers", {}).get("district", {})
        movie_id = cfg.get("movie_id", "")
        if not movie_id:
            logger.warning("[district] No movie_id configured; skipping District.")
            return []
        movie_slug = cfg.get("slug") or re.sub(r"[^a-z0-9]+", "-", film_name.lower()).strip("-")

        results = await asyncio.gather(
            *[
                self._scrape_city(run_id, film_name, show_date, city, movie_id, movie_slug)
                for city in DISTRICT_CITIES
            ],
            return_exceptions=True,
        )

        all_shows: list[ShowRecord] = []
        seen: set[str] = set()
        for res in results:
            if isinstance(res, Exception):
                logger.warning("[district] city task failed: %s", res)
                continue
            for rec in res:
                # Each city page also lists nearby cinemas; keep one record per session.
                if rec.theatre_id in seen:
                    continue
                seen.add(rec.theatre_id)
                if states_filter and rec.state_or_territory not in states_filter:
                    continue
                all_shows.append(rec)
        return all_shows
