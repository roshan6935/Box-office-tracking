from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Optional

import httpx
from bs4 import BeautifulSoup

from box_office.models import ShowRecord
from box_office.providers.base import DEFAULT_HEADERS
from box_office.registries.overseas_territories import INR_TO_USD

logger = logging.getLogger(__name__)

STATE_NAME_MAP: dict[str, str] = {
    "ncr": "Delhi NCR",
    "delhi": "Delhi NCR",
    "jammu and kashmir": "Jammu & Kashmir",
    "andaman and nicobar islands": "Andaman & Nicobar",
}


def _parse_inr_amount(text: str) -> float:
    """Parse '₹25.70 cr.', '₹2.38 L', or '₹70.77 K' into INR rupees."""
    cleaned = text.split("[")[0].replace("₹", "").replace(",", "").strip().lower()
    m = re.search(r"([\d.]+)", cleaned)
    if not m:
        return 0.0
    val = float(m.group(1))
    if "cr" in cleaned:
        return round(val * 1e7, 2)
    if "l" in cleaned or "lac" in cleaned or "lakh" in cleaned:
        return round(val * 1e5, 2)
    if "k" in cleaned:
        return round(val * 1e3, 2)
    return round(val, 2)


def _parse_int(text: str) -> int:
    cleaned = re.sub(r"[^\d]", "", text or "")
    return int(cleaned) if cleaned else 0


def _parse_float(text: str) -> float:
    m = re.search(r"([\d.]+)", text or "")
    return float(m.group(1)) if m else 0.0


def _normalize_state(name: str) -> str:
    key = name.strip().lower()
    return STATE_NAME_MAP.get(key, name.strip())


def fetch_past_tracked_records(
    url: str,
    run_id: str,
    film_name: str,
    show_date: str,
) -> list[ShowRecord]:
    """
    Extract past/completed day tracked numbers from TrackTollywood or Bollywood Hungama
    and return them as completed ShowRecord rows (state-wise when available).
    """
    resp = httpx.get(url, headers=DEFAULT_HEADERS, timeout=25, follow_redirects=True)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")

    if "bollywoodhungama.com" in url:
        return _parse_bollywood_hungama_states(soup, url, run_id, film_name, show_date)
    if "tracktollywood.com" in url:
        return _parse_track_tollywood(soup, url, run_id, film_name, show_date)
    if "sacnilk.com" in url:
        return _parse_sacnilk_states(soup, url, run_id, film_name, show_date)
    if "boxofficeindia24.com" in url:
        # BOI24 redirects unpublished Day_N pages (e.g. Day_2 right after midnight) back to
        # Day_1 or the movie hub. Reject the response if the final URL changed the Day_N.
        req_day = re.search(r"Day_(\d+)(?:/?$)", url)
        if req_day:
            final_day = re.search(r"Day_(\d+)(?:/?$)", str(resp.url))
            if not final_day or final_day.group(1) != req_day.group(1):
                return []
        return _parse_boi24_states(soup, url, run_id, film_name, show_date)

    raise ValueError(f"Unsupported past-tracking source URL: {url}")


def _parse_boi24_states(
    soup: BeautifulSoup,
    url: str,
    run_id: str,
    film_name: str,
    show_date: str,
) -> list[ShowRecord]:
    """
    Parse BoxOfficeIndia24's live/completed 'Top states' block.

    Each state appears as a 3-line triplet after 'Top states':
      <State Name>
      <tickets> tickets · <shows> shows · <occ>% occ
      ₹<amount> [Cr|L]
    """
    lines = [l.strip() for l in soup.get_text("\n", strip=True).splitlines() if l.strip()]
    try:
        idx = next(i for i, l in enumerate(lines) if l.lower() == "top states") + 1
    except StopIteration:
        return []

    meta_re = re.compile(
        r"([\d,]+)\s+tickets?\s*[·•]\s*([\d,]+)\s+shows?\s*[·•]\s*([\d.]+)%\s*occ",
        re.I,
    )
    records: list[ShowRecord] = []
    i = idx
    while i + 2 < len(lines):
        state = lines[i]
        m = meta_re.search(lines[i + 1])
        if not m:
            break
        gross_inr = _parse_inr_amount(lines[i + 2])
        sold = int(m.group(1).replace(",", ""))
        shows_count = int(m.group(2).replace(",", ""))
        occ = float(m.group(3))
        if gross_inr > 0:
            total_seats = int(round(sold / (occ / 100.0))) if occ > 0 else sold
            records.append(
                ShowRecord(
                    run_id=run_id,
                    film_name=film_name,
                    provider="boi24_tracked",
                    market="india",
                    country="India",
                    state_or_territory=state,
                    city="All Cities",
                    theatre_name=f"BoxOfficeIndia24 ({state} • {shows_count:,} shows)",
                    theatre_id=f"boi24:{show_date}:{state}",
                    screen_name="tracked_total",
                    show_date=show_date,
                    show_time="23:59",
                    language="All",
                    format="All",
                    currency="INR",
                    total_seats=total_seats,
                    sold_seats=sold,
                    available_seats=max(total_seats - sold, 0),
                    gross_local=round(gross_inr, 2),
                    gross_inr=round(gross_inr, 2),
                    gross_usd=round(gross_inr * INR_TO_USD, 2),
                    occupancy_pct=round(occ, 2),
                    source_url=url,
                    scraped_at=datetime.utcnow(),
                )
            )
        i += 3
    return records


def _parse_bollywood_hungama_states(
    soup: BeautifulSoup,
    url: str,
    run_id: str,
    film_name: str,
    show_date: str,
) -> list[ShowRecord]:
    """Parse Bollywood Hungama's 31-state geographic table."""
    records: list[ShowRecord] = []
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 10:
            continue
        hdr = [c.get_text(strip=True).lower() for c in rows[0].find_all(["th", "td"])]
        if not (len(hdr) >= 7 and "name" in hdr[1] and "gross" in hdr[2] and "tickets" in hdr[5]):
            continue
        # First row is Maharashtra for the state table (Bengaluru for city table)
        first_name = rows[1].find_all(["th", "td"])[1].get_text(strip=True).lower()
        if first_name != "maharashtra":
            continue

        for tr in rows[1:]:
            cols = [c.get_text(strip=True) for c in tr.find_all(["th", "td"])]
            if len(cols) < 8:
                continue
            state = _normalize_state(cols[1])
            gross_inr = _parse_inr_amount(cols[2])
            tickets = _parse_int(cols[5])
            shows = _parse_int(cols[6])
            occ = _parse_float(cols[8]) if len(cols) > 8 else 0.0
            total_seats = int(round(tickets / (occ / 100.0))) if occ > 0 else tickets

            records.append(
                ShowRecord(
                    run_id=run_id,
                    film_name=film_name,
                    provider="bh_tracked",
                    market="india",
                    country="India",
                    state_or_territory=state,
                    city="All Cities (Tracked)",
                    theatre_name=f"Tracked State Summary ({state})",
                    theatre_id=f"bh:{show_date}:{state}",
                    screen_name=f"tracked_shows:{shows}",
                    show_date=show_date,
                    show_time="00:00",
                    language="All",
                    format="All",
                    currency="INR",
                    total_seats=total_seats,
                    sold_seats=tickets,
                    available_seats=max(0, total_seats - tickets),
                    gross_local=gross_inr,
                    gross_inr=gross_inr,
                    gross_usd=round(gross_inr * INR_TO_USD, 2),
                    occupancy_pct=occ,
                    source_url=url,
                    scraped_at=datetime.utcnow(),
                )
            )
        if records:
            break
    return records


def _parse_track_tollywood(
    soup: BeautifulSoup,
    url: str,
    run_id: str,
    film_name: str,
    show_date: str,
) -> list[ShowRecord]:
    """Parse TrackTollywood's Day-wise Collection summary table."""
    records: list[ShowRecord] = []
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        hdr = [c.get_text(strip=True).lower() for c in rows[0].find_all(["th", "td"])]
        if not ("gross" in " ".join(hdr) and "shows" in " ".join(hdr)):
            continue
        for tr in rows[1:]:
            cols = [c.get_text(strip=True) for c in tr.find_all(["th", "td"])]
            if len(cols) < 8 or cols[0].lower() in ("total", "premiere"):
                continue
            gross_inr = _parse_inr_amount(cols[3])
            tickets = _parse_int(cols[5])
            shows = _parse_int(cols[6])
            occ = _parse_float(cols[7])
            total_seats = int(round(tickets / (occ / 100.0))) if occ > 0 else tickets

            records.append(
                ShowRecord(
                    run_id=run_id,
                    film_name=film_name,
                    provider="tracktollywood",
                    market="india",
                    country="India",
                    state_or_territory="All India (TrackTollywood)",
                    city="All Cities",
                    theatre_name=f"TrackTollywood {cols[0]} Summary",
                    theatre_id=f"tt:{show_date}:{cols[0]}",
                    screen_name=f"tracked_shows:{shows}",
                    show_date=show_date,
                    show_time="00:00",
                    language="All",
                    format="All",
                    currency="INR",
                    total_seats=total_seats,
                    sold_seats=tickets,
                    available_seats=max(0, total_seats - tickets),
                    gross_local=gross_inr,
                    gross_inr=gross_inr,
                    gross_usd=round(gross_inr * INR_TO_USD, 2),
                    occupancy_pct=occ,
                    source_url=url,
                    scraped_at=datetime.utcnow(),
                )
            )
            break
    return records


def fetch_track_tollywood_history(
    url: str,
    run_id: str,
    film_name: str,
) -> dict[str, list[ShowRecord]]:
    """
    Fetch every day's state-wise table from a TrackTollywood film page
    (from release day / premieres through today, or advance dates for upcoming films).
    Returns {show_date: [ShowRecord, ...]}.
    """
    resp = httpx.get(url, headers=DEFAULT_HEADERS, timeout=30, follow_redirects=True)
    if resp.status_code == 404:
        return {}
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")

    day_panels = [
        p for p in soup.select("div.tt-ac-day-panel")
        if p.get("data-date")
    ]
    if not day_panels:
        # Advance-only films (e.g. King) use data-show-date instead of data-date.
        day_panels = [
            p for p in soup.select("div.tt-ac-day-panel")
            if p.get("data-show-date")
        ]

    by_date: dict[str, list[ShowRecord]] = {}
    for panel in day_panels:
        show_date = str(panel.get("data-date") or panel.get("data-show-date") or "").strip()
        if not show_date or show_date in by_date:
            continue

        day_records: list[ShowRecord] = []
        for table in panel.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            hdr = [c.get_text(" ", strip=True).lower() for c in rows[0].find_all(["th", "td"])]
            if len(hdr) < 7 or hdr[0] != "state" or "gross" not in hdr[1]:
                continue

            for tr in rows[1:]:
                cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if len(cols) < 7:
                    continue
                state = _normalize_state(cols[0])
                if not state or state.lower() in ("total", "all india"):
                    continue
                gross_inr = _parse_inr_amount(cols[1])
                tickets = _parse_int(cols[3])
                shows = _parse_int(cols[5])
                occ = _parse_float(cols[6])
                if gross_inr <= 0 and tickets <= 0 and shows <= 0:
                    continue
                total_seats = int(round(tickets / (occ / 100.0))) if occ > 0 else tickets

                day_records.append(
                    ShowRecord(
                        run_id=run_id,
                        film_name=film_name,
                        provider="tracktollywood",
                        market="india",
                        country="India",
                        state_or_territory=state,
                        city="All Cities (Tracked)",
                        theatre_name=f"Tracked State Summary ({state})",
                        theatre_id=f"tt:{show_date}:{state}",
                        screen_name=f"tracked_shows:{shows}",
                        show_date=show_date,
                        show_time="00:00",
                        language="All",
                        format="All",
                        currency="INR",
                        total_seats=total_seats,
                        sold_seats=tickets,
                        available_seats=max(0, total_seats - tickets),
                        gross_local=gross_inr,
                        gross_inr=gross_inr,
                        gross_usd=round(gross_inr * INR_TO_USD, 2),
                        occupancy_pct=occ,
                        source_url=url,
                        scraped_at=datetime.utcnow(),
                    )
                )
            if day_records:
                break

        if day_records:
            by_date[show_date] = day_records

    return by_date


def _parse_sacnilk_states(
    soup: BeautifulSoup,
    url: str,
    run_id: str,
    film_name: str,
    show_date: str,
) -> list[ShowRecord]:
    """Parse Sacnilk's state-wise table (State | Gross | Tickets booked | Occupancy | Shows)."""
    records: list[ShowRecord] = []
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        hdr = [c.get_text(" ", strip=True).lower() for c in rows[0].find_all(["th", "td"])]
        if len(hdr) < 5 or "state" not in hdr[0] or "gross" not in hdr[1] or "shows" not in hdr[4]:
            continue

        for tr in rows[1:]:
            cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            if len(cols) < 5:
                continue
            raw_state = re.sub(r"[^\w\s&()-]", "", cols[0]).strip()
            if not raw_state or raw_state.lower() in ("total", "all india"):
                continue
            state = _normalize_state(raw_state)
            gross_inr = _parse_inr_amount(cols[1])
            tickets = _parse_int(cols[2].split("[")[0])
            occ = _parse_float(cols[3].split("[")[0])
            shows = _parse_int(cols[4])
            if gross_inr <= 0 and tickets <= 0 and shows <= 0:
                continue
            total_seats = int(round(tickets / (occ / 100.0))) if occ > 0 else tickets

            records.append(
                ShowRecord(
                    run_id=run_id,
                    film_name=film_name,
                    provider="sacnilk_tracked",
                    market="india",
                    country="India",
                    state_or_territory=state,
                    city="All Cities (Tracked)",
                    theatre_name=f"Sacnilk State Summary ({state})",
                    theatre_id=f"sacnilk:{show_date}:{state}",
                    screen_name=f"tracked_shows:{shows}",
                    show_date=show_date,
                    show_time="00:00",
                    language="All",
                    format="All",
                    currency="INR",
                    total_seats=total_seats,
                    sold_seats=tickets,
                    available_seats=max(0, total_seats - tickets),
                    gross_local=gross_inr,
                    gross_inr=gross_inr,
                    gross_usd=round(gross_inr * INR_TO_USD, 2),
                    occupancy_pct=occ,
                    source_url=url,
                    scraped_at=datetime.utcnow(),
                )
            )
        if records:
            break
    return records
