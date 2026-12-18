from __future__ import annotations

import re
from collections import defaultdict
from difflib import SequenceMatcher
from typing import Any

from box_office.models import ShowRecord


def _normalize_theatre(name: str) -> str:
    """Normalize theatre names for cross-portal (BMS vs District) deduplication."""
    cleaned = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
    for noise in ("cinemas", "cinema", "multiplex", "theatres", "theatre", "mall"):
        cleaned = re.sub(rf"\b{noise}\b", "", cleaned).strip()
    return re.sub(r"\s+", " ", cleaned)


def _theatre_similarity(a: str, b: str) -> float:
    na, nb = _normalize_theatre(a), _normalize_theatre(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if min(len(na), len(nb)) >= 6 and (na in nb or nb in na):
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


def deduplicate_india_shows(shows: list[ShowRecord], min_similarity: float = 0.8) -> list[ShowRecord]:
    """
    Reconcile the same physical show listed on both BookMyShow and District.

    Two records are the same show when they share state, date and showtime, come from
    different providers, and have similar theatre names. Shows on different screens of
    one cinema are never merged, because both providers list them under one theatre.
    For each matched pair, the record with more tickets sold is kept.
    """
    by_slot: dict[tuple[str, str, str], list[ShowRecord]] = defaultdict(list)
    for s in shows:
        by_slot[(s.state_or_territory, s.show_date, s.show_time)].append(s)

    kept: list[ShowRecord] = []
    for slot_shows in by_slot.values():
        survivors: list[ShowRecord] = []
        for cand in sorted(slot_shows, key=lambda x: (x.provider != "bms", -x.sold_seats)):
            match_idx = None
            for idx, kept_show in enumerate(survivors):
                if kept_show.provider == cand.provider:
                    continue
                if _theatre_similarity(kept_show.theatre_name, cand.theatre_name) >= min_similarity:
                    match_idx = idx
                    break
            if match_idx is None:
                survivors.append(cand)
            elif cand.sold_seats > survivors[match_idx].sold_seats:
                survivors[match_idx] = cand
        kept.extend(survivors)
    return kept


def aggregate_run(shows: list[ShowRecord]) -> dict[str, Any]:
    """Build India state-wise, Overseas territory-wise, and Worldwide summaries."""
    india_raw = [s for s in shows if s.market == "india"]
    overseas_raw = [s for s in shows if s.market == "overseas"]

    # Track per-provider raw counts for transparency
    bms_by_state: dict[str, int] = defaultdict(int)
    district_by_state: dict[str, int] = defaultdict(int)
    for s in india_raw:
        if s.provider == "bms":
            bms_by_state[s.state_or_territory] += 1
        elif s.provider == "district":
            district_by_state[s.state_or_territory] += 1

    india_deduped = deduplicate_india_shows(india_raw)

    # India State-wise aggregation
    state_buckets: dict[str, dict[str, Any]] = {}
    for s in india_deduped:
        st = s.state_or_territory
        if st not in state_buckets:
            state_buckets[st] = {
                "state": st,
                "shows": 0,
                "bms_shows": bms_by_state.get(st, 0),
                "district_shows": district_by_state.get(st, 0),
                "total_seats": 0,
                "sold_seats": 0,
                "gross_inr": 0.0,
                "gross_usd": 0.0,
            }
        b = state_buckets[st]
        b["shows"] += 1
        b["total_seats"] += s.total_seats
        b["sold_seats"] += s.sold_seats
        b["gross_inr"] = round(b["gross_inr"] + s.gross_inr, 2)
        b["gross_usd"] = round(b["gross_usd"] + s.gross_usd, 2)

    india_states = []
    for b in state_buckets.values():
        b["occupancy_pct"] = round((b["sold_seats"] / b["total_seats"]) * 100.0, 2) if b["total_seats"] else 0.0
        b["atp_inr"] = round(b["gross_inr"] / b["sold_seats"], 2) if b["sold_seats"] else 0.0
        b["gross_cr"] = round(b["gross_inr"] / 1e7, 2)
        india_states.append(b)
    india_states.sort(key=lambda x: x["gross_inr"], reverse=True)

    # Overseas Territory-wise aggregation
    terr_buckets: dict[str, dict[str, Any]] = {}
    for s in overseas_raw:
        t = s.state_or_territory
        if t not in terr_buckets:
            terr_buckets[t] = {
                "territory": t,
                "country": s.country,
                "currency": s.currency,
                "portals": set(),
                "shows": 0,
                "total_seats": 0,
                "sold_seats": 0,
                "gross_local": 0.0,
                "gross_usd": 0.0,
                "gross_inr": 0.0,
            }
        b = terr_buckets[t]
        b["portals"].add(s.provider)
        b["shows"] += 1
        b["total_seats"] += s.total_seats
        b["sold_seats"] += s.sold_seats
        b["gross_local"] = round(b["gross_local"] + s.gross_local, 2)
        b["gross_usd"] = round(b["gross_usd"] + s.gross_usd, 2)
        b["gross_inr"] = round(b["gross_inr"] + s.gross_inr, 2)

    overseas_territories = []
    for b in terr_buckets.values():
        b["portals"] = sorted(b["portals"])
        b["occupancy_pct"] = round((b["sold_seats"] / b["total_seats"]) * 100.0, 2) if b["total_seats"] else 0.0
        b["atp_usd"] = round(b["gross_usd"] / b["sold_seats"], 2) if b["sold_seats"] else 0.0
        b["gross_cr"] = round(b["gross_inr"] / 1e7, 2)
        overseas_territories.append(b)
    overseas_territories.sort(key=lambda x: x["gross_usd"], reverse=True)

    # Totals
    india_gross_inr = round(sum(x["gross_inr"] for x in india_states), 2)
    india_gross_usd = round(sum(x["gross_usd"] for x in india_states), 2)
    india_shows = sum(x["shows"] for x in india_states)
    india_sold = sum(x["sold_seats"] for x in india_states)
    india_total_seats = sum(x["total_seats"] for x in india_states)

    overseas_gross_inr = round(sum(x["gross_inr"] for x in overseas_territories), 2)
    overseas_gross_usd = round(sum(x["gross_usd"] for x in overseas_territories), 2)
    overseas_shows = sum(x["shows"] for x in overseas_territories)
    overseas_sold = sum(x["sold_seats"] for x in overseas_territories)
    overseas_total_seats = sum(x["total_seats"] for x in overseas_territories)

    ww_gross_inr = round(india_gross_inr + overseas_gross_inr, 2)
    ww_gross_usd = round(india_gross_usd + overseas_gross_usd, 2)
    ww_shows = india_shows + overseas_shows
    ww_sold = india_sold + overseas_sold
    ww_seats = india_total_seats + overseas_total_seats

    return {
        "summary": {
            "india_gross_inr": india_gross_inr,
            "india_gross_cr": round(india_gross_inr / 1e7, 2),
            "india_gross_usd": india_gross_usd,
            "india_shows": india_shows,
            "india_sold_seats": india_sold,
            "india_occupancy_pct": round((india_sold / india_total_seats) * 100.0, 2) if india_total_seats else 0.0,
            "overseas_gross_inr": overseas_gross_inr,
            "overseas_gross_cr": round(overseas_gross_inr / 1e7, 2),
            "overseas_gross_usd": overseas_gross_usd,
            "overseas_shows": overseas_shows,
            "overseas_sold_seats": overseas_sold,
            "overseas_occupancy_pct": round((overseas_sold / overseas_total_seats) * 100.0, 2) if overseas_total_seats else 0.0,
            "worldwide_gross_inr": ww_gross_inr,
            "worldwide_gross_cr": round(ww_gross_inr / 1e7, 2),
            "worldwide_gross_usd": ww_gross_usd,
            "worldwide_shows": ww_shows,
            "worldwide_sold_seats": ww_sold,
            "worldwide_occupancy_pct": round((ww_sold / ww_seats) * 100.0, 2) if ww_seats else 0.0,
            "india_raw_records": len(india_raw),
            "india_deduplicated_records": len(india_deduped),
        },
        "india_states": india_states,
        "overseas_territories": overseas_territories,
    }
