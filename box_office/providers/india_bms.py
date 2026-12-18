from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from box_office.models import SeatTier, ShowRecord
from box_office.providers.base import BaseProvider
from box_office.registries.india_targets import BMS_REGIONS, infer_state
from box_office.registries.overseas_territories import INR_TO_USD

logger = logging.getLogger(__name__)


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


class BookMyShowProvider(BaseProvider):
    """
    BookMyShow India, via the mobile `showtimes/byevent` endpoint.

    One request per BMS region returns every venue and showtime for the event on a date.
    Each showtime's `Categories` list gives price (`CurPrice`), capacity (`MaxSeats`) and
    remaining seats (`SeatsAvail`), so sold = MaxSeats - SeatsAvail with no per-seat calls.
    """

    provider_name = "bms"
    market = "india"

    SHOWTIMES_URL = "https://in.bookmyshow.com/api/v2/mobile/showtimes/byevent"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        scraping_cfg = config.get("scraping", {})
        # BMS aggressively rate-limits per IP; force sequential requests with a polite delay.
        self.max_concurrency = int(scraping_cfg.get("bms_max_concurrency", 1))
        self.request_delay_ms = int(scraping_cfg.get("bms_request_delay_ms", 4500))
        self.retry_attempts = int(scraping_cfg.get("bms_retry_attempts", 4))
        self.retry_429_base_sec = float(scraping_cfg.get("bms_retry_429_base_sec", 15.0))

    def _parse_show(
        self,
        run_id: str,
        film_name: str,
        show_date: str,
        home_state: str,
        venue: dict[str, Any],
        show: dict[str, Any],
        slug_url: str,
    ) -> Optional[ShowRecord]:
        tiers: list[SeatTier] = []
        for cat in show.get("Categories", []) or []:
            price = _to_float(cat.get("UpdatedPrice") or cat.get("CurPrice"))
            total = _to_int(cat.get("MaxSeats"))
            avail = _to_int(cat.get("SeatsAvail"))
            if total <= 0:
                continue
            avail = min(max(avail, 0), total)
            tiers.append(
                SeatTier(
                    tier_name=str(cat.get("PriceDesc") or cat.get("PriceCode") or "Standard"),
                    price=price,
                    total_seats=total,
                    sold_seats=total - avail,
                    blocked_seats=0,
                    available_seats=avail,
                )
            )
        if not tiers:
            return None

        venue_address = str(venue.get("VenueAdd", ""))
        state = infer_state(venue_address, default=home_state)
        city = str(venue.get("SubRegName") or venue.get("SubRegCode") or "Unknown")
        fmt = str(show.get("Attributes") or "2D").strip() or "2D"

        rec = ShowRecord(
            run_id=run_id,
            film_name=film_name,
            provider=self.provider_name,
            market="india",
            country="India",
            state_or_territory=state,
            city=city,
            theatre_name=str(venue.get("VenueName", "Unknown Theatre")),
            theatre_id=str(venue.get("VenueCode", "")),
            screen_name=str(show.get("SessionSubTitle") or ""),
            show_date=show_date,
            show_time=str(show.get("ShowTime", "")),
            language="Unknown",
            format=fmt,
            currency="INR",
            tiers=tiers,
            source_url=slug_url,
        )
        rec.compute_totals(fx_to_inr=1.0, fx_to_usd=INR_TO_USD, count_blocked_as_sold=self.count_blocked_as_sold)
        return rec

    async def _scrape_region(
        self,
        run_id: str,
        film_name: str,
        show_date: str,
        region_code: str,
        home_state: str,
        event_code: str,
        source_url: str,
    ) -> list[ShowRecord]:
        data = await self.fetch_json(
            self.SHOWTIMES_URL,
            params={"eventCode": event_code, "regionCode": region_code, "dateCode": show_date.replace("-", "")},
        )
        if not data:
            logger.warning("[bms] no data for region %s on %s", region_code, show_date)
            return []

        records: list[ShowRecord] = []
        for details in data.get("ShowDetails", []) or []:
            for venue in details.get("Venues", []) or []:
                if venue.get("AllowSales") == "N" or venue.get("isVenueDown"):
                    continue
                for show in venue.get("ShowTimes", []) or []:
                    # ShowDateTime looks like 202612181625; keep only shows on the requested date.
                    if str(show.get("ShowDateTime", ""))[:8] != show_date.replace("-", ""):
                        continue
                    rec = self._parse_show(run_id, film_name, show_date, home_state, venue, show, source_url)
                    if rec:
                        rec.theatre_id = f"{rec.theatre_id}:{show.get('SessionId', '')}"
                        records.append(rec)
        return records

    async def track_film(
        self,
        run_id: str,
        film_name: str,
        show_date: str,
        states_filter: Optional[list[str]] = None,
    ) -> list[ShowRecord]:
        bms_cfg = self.config.get("film", {}).get("providers", {}).get("bms", {})
        event_code = bms_cfg.get("event_code", "")
        if not event_code:
            logger.warning("[bms] No event_code configured; skipping BMS.")
            return []

        source_url = f"https://in.bookmyshow.com/movies/india/{bms_cfg.get('slug', 'event')}/{event_code}"
        tasks = [
            self._scrape_region(run_id, film_name, show_date, code, state, event_code, source_url)
            for code, state in BMS_REGIONS.items()
            if not states_filter or state in states_filter
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        all_shows: list[ShowRecord] = []
        seen: set[str] = set()
        for res in results:
            if isinstance(res, Exception):
                logger.warning("[bms] region task failed: %s", res)
                continue
            for rec in res:
                # The same session can be returned by overlapping regions; keep one.
                if rec.theatre_id in seen:
                    continue
                seen.add(rec.theatre_id)
                all_shows.append(rec)
        return all_shows
