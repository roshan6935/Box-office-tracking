from __future__ import annotations

from typing import Any

# Demand-scaled walk-in ratio (fraction of pre-sales occupancy added via daytime walk-ins).
# Multiplex-heavy metros are more pre-sales driven (~0.18-0.20); mass/single-screen markets
# see proportionally more walk-ins (~0.24-0.28).
DEFAULT_STATE_WALKIN_RATIO: dict[str, float] = {
    "Andhra Pradesh": 0.28,
    "Telangana": 0.26,
    "Tamil Nadu": 0.26,
    "Bihar": 0.26,
    "Uttar Pradesh": 0.25,
    "Rajasthan": 0.24,
    "Madhya Pradesh": 0.24,
    "Gujarat": 0.23,
    "Odisha": 0.24,
    "Chhattisgarh": 0.24,
    "Jharkhand": 0.24,
    "Assam": 0.22,
    "Kerala": 0.22,
    "Punjab": 0.22,
    "West Bengal": 0.20,
    "Maharashtra": 0.19,
    "Haryana": 0.19,
    "Delhi NCR": 0.18,
    "Karnataka": 0.18,
}


def estimate_state_walkins(
    state_row: dict[str, Any],
    walkin_cfg: dict[str, Any],
) -> dict[str, Any]:
    """
    Demand-scaled daytime walk-in estimation for a single state row:
      raw_lift = presales_occ_pct * state_walkin_ratio
      walkin_occ_lift_pct = min(raw_lift, max_daily_lift_pct, max_final_occ_pct - presales_occ_pct)
    """
    default_ratio = float(walkin_cfg.get("default_ratio", 0.22))
    max_daily_lift = float(walkin_cfg.get("max_daily_lift_pct", 8.0))
    max_final_occ = float(walkin_cfg.get("max_final_occ_pct", 92.0))
    overrides = walkin_cfg.get("state_ratio", {}) or {}

    state = state_row["state"]
    presales_occ = float(state_row.get("occupancy_pct", 0.0))
    total_seats = int(state_row.get("total_seats", 0))
    atp_inr = float(state_row.get("atp_inr", 0.0))
    tracked_gross_inr = float(state_row.get("gross_inr", 0.0))

    ratio = float(overrides.get(state, DEFAULT_STATE_WALKIN_RATIO.get(state, default_ratio)))
    raw_lift = presales_occ * ratio
    headroom = max(0.0, max_final_occ - presales_occ)
    walkin_lift = round(min(raw_lift, max_daily_lift, headroom), 2)
    est_final_occ = round(presales_occ + walkin_lift, 2)

    est_walkin_tickets = int(round(total_seats * (walkin_lift / 100.0)))
    est_walkin_gross_inr = round(est_walkin_tickets * atp_inr, 2)
    est_total_gross_inr = round(tracked_gross_inr + est_walkin_gross_inr, 2)

    return {
        "presales_occ_pct": presales_occ,
        "walkin_occ_lift_pct": walkin_lift,
        "est_final_occ_pct": est_final_occ,
        "est_walkin_tickets": est_walkin_tickets,
        "est_walkin_gross_inr": est_walkin_gross_inr,
        "est_walkin_gross_cr": round(est_walkin_gross_inr / 1e7, 2),
        "est_total_gross_inr": est_total_gross_inr,
        "est_total_gross_cr": round(est_total_gross_inr / 1e7, 2),
    }


def apply_walkins_to_scope(
    states: list[dict[str, Any]],
    totals: dict[str, Any],
    walkin_cfg: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Enrich every state row and aggregate totals with walk-in estimates."""
    enriched: list[dict[str, Any]] = []
    tot_walkin_tickets = 0
    tot_walkin_gross_inr = 0.0

    for row in states:
        w = estimate_state_walkins(row, walkin_cfg)
        enriched.append({**row, **w})
        tot_walkin_tickets += w["est_walkin_tickets"]
        tot_walkin_gross_inr += w["est_walkin_gross_inr"]

    tot_seats = int(totals.get("total_seats", 0))
    presales_occ = float(totals.get("occupancy_pct", 0.0))
    walkin_lift = round((tot_walkin_tickets / tot_seats) * 100.0, 2) if tot_seats else 0.0
    est_final_occ = round(presales_occ + walkin_lift, 2)
    est_total_gross_inr = round(float(totals.get("gross_inr", 0.0)) + tot_walkin_gross_inr, 2)

    enriched_totals = {
        **totals,
        "presales_occ_pct": presales_occ,
        "walkin_occ_lift_pct": walkin_lift,
        "est_final_occ_pct": est_final_occ,
        "est_walkin_tickets": tot_walkin_tickets,
        "est_walkin_gross_inr": round(tot_walkin_gross_inr, 2),
        "est_walkin_gross_cr": round(tot_walkin_gross_inr / 1e7, 2),
        "est_total_gross_inr": est_total_gross_inr,
        "est_total_gross_cr": round(est_total_gross_inr / 1e7, 2),
    }
    return enriched, enriched_totals
