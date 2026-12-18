"""Live / final / per-date breakdowns for India box office.

Each show is classified against the current IST time:
  upcoming  : start time is still in the future
  running   : started, and still inside runtime + post-show buffer
  completed : runtime + buffer has passed; numbers are the last snapshot taken
  unknown   : start time could not be parsed (included in "all" only)

Views per scope (overall, or one show date):
  all   : every show
  live  : running + upcoming
  final : completed
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from box_office.aggregator import deduplicate_india_shows
from box_office.models import ShowRecord

IST = ZoneInfo("Asia/Kolkata")
DEFAULT_RUNTIME_MIN = 151  # Avengers: Doomsday is 2h 31m on BookMyShow
POST_SHOW_BUFFER_MIN = 20  # ads, cleaning and exit time after the film ends
LIVE_STATUSES = ("running", "upcoming")


def now_ist() -> datetime:
    return datetime.now(IST)


def parse_show_start(show_date: str, show_time: str) -> Optional[datetime]:
    """Parse 'YYYY-MM-DD' + '04:25 PM' (or '16:25') into an aware IST datetime."""
    try:
        day = datetime.strptime(show_date, "%Y-%m-%d").date()
    except ValueError:
        return None
    raw = (show_time or "").strip().upper()
    for fmt in ("%I:%M %p", "%H:%M"):
        try:
            clock = datetime.strptime(raw, fmt).time()
        except ValueError:
            continue
        return datetime.combine(day, clock, tzinfo=IST)
    return None


def show_status(show: ShowRecord, now: datetime, runtime_min: int = DEFAULT_RUNTIME_MIN) -> str:
    start = parse_show_start(show.show_date, show.show_time)
    if start is None:
        return "unknown"
    end = start + timedelta(minutes=runtime_min + POST_SHOW_BUFFER_MIN)
    if now < start:
        return "upcoming"
    if now < end:
        return "running"
    return "completed"


def _show_count(show: ShowRecord) -> int:
    if show.screen_name.startswith("tracked_shows:"):
        try:
            return int(show.screen_name.split(":", 1)[1])
        except ValueError:
            return 1
    return 1


def _totals(shows: list[ShowRecord]) -> dict[str, Any]:
    total = sum(s.total_seats for s in shows)
    sold = sum(s.sold_seats for s in shows)
    gross_inr = round(sum(s.gross_inr for s in shows), 2)
    gross_usd = round(sum(s.gross_usd for s in shows), 2)
    return {
        "shows": sum(_show_count(s) for s in shows),
        "total_seats": total,
        "sold_seats": sold,
        "occupancy_pct": round(sold / total * 100.0, 2) if total else 0.0,
        "gross_inr": gross_inr,
        "gross_cr": round(gross_inr / 1e7, 2),
        "gross_usd": gross_usd,
        "atp_inr": round(gross_inr / sold, 2) if sold else 0.0,
    }


def _state_rows(shows: list[ShowRecord]) -> list[dict[str, Any]]:
    by_state: dict[str, list[ShowRecord]] = defaultdict(list)
    for s in shows:
        by_state[s.state_or_territory].append(s)
    rows = [{"state": state, **_totals(group)} for state, group in by_state.items()]
    rows.sort(key=lambda r: r["gross_inr"], reverse=True)
    return rows


def _view(shows: list[ShowRecord]) -> dict[str, Any]:
    return {"totals": _totals(shows), "states": _state_rows(shows)}


def _scope(pairs: list[tuple[ShowRecord, str]]) -> dict[str, Any]:
    everything = [s for s, _ in pairs]
    live = [s for s, st in pairs if st in LIVE_STATUSES]
    final = [s for s, st in pairs if st == "completed"]
    counts = Counter(st for _, st in pairs)
    return {
        "all": _view(everything),
        "live": _view(live),
        "final": _view(final),
        "status_counts": {
            "upcoming": counts.get("upcoming", 0),
            "running": counts.get("running", 0),
            "completed": counts.get("completed", 0),
            "unknown": counts.get("unknown", 0),
        },
    }


TRACKED_PROVIDERS = {"bh_tracked", "tracktollywood", "sacnilk_tracked", "boi24_tracked"}


def build_breakdown(
    shows: list[ShowRecord],
    now: Optional[datetime] = None,
    runtime_min: int = DEFAULT_RUNTIME_MIN,
) -> dict[str, Any]:
    """
    Return overall + per-date India breakdowns, each split into all / live / final.

    Date totals policy:
      - If a date has both a tracked-source total (BOI24 / Bollywood Hungama / TrackTollywood / Sacnilk)
        and live BMS/District rows, use whichever total gross is higher so a frozen advance
        report never caps live sales.
      - When the tracked total wins, every tracked row counts as completed and the live pull
        is kept only as `reference_live` (not summed).
      - Otherwise, the date uses the live BMS/District pull with time-based status.
    """
    now = now or now_ist()
    today = now.strftime("%Y-%m-%d")
    # Future-dated tracked rows (Track Tollywood / Sacnilk advance tables stored under an upcoming
    # release date) are backups only: they are used when live BMS/District has nothing for that
    # date, and never override live advances (see the rule below).
    tracked = [s for s in shows if s.market == "india" and s.provider in TRACKED_PROVIDERS]
    live_src = deduplicate_india_shows(
        [s for s in shows if s.market == "india" and s.provider not in TRACKED_PROVIDERS]
    )

    live_pairs = [(s, show_status(s, now, runtime_min)) for s in live_src]
    tracked_pairs = [(s, "completed") for s in tracked]
    dates = sorted({s.show_date for s in tracked} | {s.show_date for s in live_src})

    # Pick the single highest-grossing tracked provider per date (so multiple tracked sources
    # for the same day never double-count), then compare against live BMS/District.
    best_tracked_provider: dict[str, str] = {}
    for day in dates:
        by_prov: dict[str, float] = {}
        for s in tracked:
            if s.show_date == day:
                by_prov[s.provider] = by_prov.get(s.provider, 0.0) + s.gross_inr
        l_gross = sum(s.gross_inr for s in live_src if s.show_date == day)
        if by_prov:
            top_prov, top_gross = max(by_prov.items(), key=lambda kv: kv[1])
            if day > today:
                # Upcoming date: live BMS/District is primary; tracked is only a backup when live is empty.
                if top_gross > 0 and l_gross == 0:
                    best_tracked_provider[day] = top_prov
            elif top_gross > 0 and top_gross >= l_gross:
                best_tracked_provider[day] = top_prov

    pairs = (
        [p for p in tracked_pairs if best_tracked_provider.get(p[0].show_date) == p[0].provider]
        + [p for p in live_pairs if p[0].show_date not in best_tracked_provider]
    )

    scopes: dict[str, Any] = {"overall": _scope(pairs)}
    for day in dates:
        scope = _scope([p for p in pairs if p[0].show_date == day])
        if day in best_tracked_provider:
            scope["reference_live"] = _view([s for s, _ in live_pairs if s.show_date == day])
        scopes[day] = scope

    return {
        "as_of": now.strftime("%Y-%m-%d %H:%M IST"),
        "runtime_min": runtime_min,
        "dates": dates,
        "scopes": scopes,
    }
