from __future__ import annotations

import random
from datetime import datetime

from box_office.models import SeatTier, ShowRecord
from box_office.registries.india_states import INDIA_STATES_REGISTRY
from box_office.registries.overseas_territories import INR_TO_USD, OVERSEAS_TERRITORIES

# Relative market weights for realistic demo simulation
STATE_WEIGHTS: dict[str, int] = {
    "Telangana": 26,
    "Andhra Pradesh": 24,
    "Maharashtra": 25,
    "Karnataka": 18,
    "Tamil Nadu": 16,
    "Delhi NCR": 15,
    "Gujarat": 12,
    "Uttar Pradesh": 12,
    "West Bengal": 11,
    "Kerala": 10,
    "Rajasthan": 8,
    "Madhya Pradesh": 8,
    "Punjab": 7,
    "Bihar": 7,
    "Haryana": 6,
    "Odisha": 6,
}

TERRITORY_SHOW_COUNTS: dict[str, tuple[int, float]] = {
    "USA": (42, 16.5),
    "Canada": (18, 17.0),
    "UK & Ireland": (16, 13.5),
    "France": (10, 12.5),
    "Germany": (10, 12.0),
    "Australia": (14, 21.0),
    "New Zealand": (6, 19.5),
    "China": (28, 46.0),
    "South Korea": (16, 14500.0),
    "UAE & GCC": (22, 48.0),
    "Singapore": (8, 15.0),
    "Malaysia": (10, 22.0),
    "Japan": (8, 1900.0),
}


def generate_demo_shows(
    run_id: str,
    film_name: str,
    show_date: str,
    growth_factor: float = 1.0,
) -> list[ShowRecord]:
    """Generate realistic India (BMS + District) and Overseas seat-map records."""
    rng = random.Random(hash(f"{run_id}-{growth_factor}") & 0xFFFFFFFF)
    shows: list[ShowRecord] = []
    times = ["09:30", "12:45", "16:00", "19:15", "22:30"]
    formats = ["2D", "2D", "IMAX 2D", "3D", "4DX"]

    # 1. India — every state in registry
    for state, cities in INDIA_STATES_REGISTRY.items():
        weight = STATE_WEIGHTS.get(state, 3)
        for idx in range(weight):
            city = cities[idx % len(cities)]
            theatre = f"PVR INOX {city.name} Mall {(idx % 4) + 1}"
            show_time = times[idx % len(times)]
            fmt = formats[idx % len(formats)]
            occ_base = min(0.96, rng.uniform(0.32, 0.85) * growth_factor)

            tiers = []
            for tier_name, base_price, cap in [("Recliner", 550.0, 24), ("Gold", 320.0, 96), ("Silver", 210.0, 120)]:
                sold = min(cap, int(cap * occ_base * rng.uniform(0.85, 1.1)))
                blocked = min(cap - sold, rng.randint(0, 4))
                avail = max(0, cap - sold - blocked)
                tiers.append(
                    SeatTier(
                        tier_name=tier_name,
                        price=base_price,
                        total_seats=cap,
                        sold_seats=sold,
                        blocked_seats=blocked,
                        available_seats=avail,
                    )
                )

            # BMS record
            bms_rec = ShowRecord(
                run_id=run_id,
                film_name=film_name,
                provider="bms",
                market="india",
                country="India",
                state_or_territory=state,
                city=city.name,
                theatre_name=theatre,
                screen_name=f"AUDI {(idx % 6) + 1}",
                show_date=show_date,
                show_time=show_time,
                language="Hindi",
                format=fmt,
                currency="INR",
                tiers=tiers,
                scraped_at=datetime.utcnow(),
            )
            bms_rec.compute_totals(fx_to_inr=1.0, fx_to_usd=INR_TO_USD)
            shows.append(bms_rec)

            # ~60% of shows also appear on District (exercises deduplication)
            if idx % 5 != 0:
                dist_rec = bms_rec.model_copy(update={"provider": "district"})
                shows.append(dist_rec)

    # 2. Overseas — all configured territories
    for territory, cfg in OVERSEAS_TERRITORIES.items():
        count, avg_price = TERRITORY_SHOW_COUNTS.get(territory, (6, 15.0))
        for idx in range(count):
            portal = cfg.portals[idx % len(cfg.portals)]
            occ_base = min(0.95, rng.uniform(0.28, 0.82) * growth_factor)
            cap = rng.choice([120, 160, 220, 300])
            sold = min(cap, int(cap * occ_base))
            avail = max(0, cap - sold)
            tiers = [
                SeatTier(
                    tier_name="Standard",
                    price=round(avg_price * rng.uniform(0.9, 1.25), 2),
                    total_seats=cap,
                    sold_seats=sold,
                    blocked_seats=0,
                    available_seats=avail,
                )
            ]
            rec = ShowRecord(
                run_id=run_id,
                film_name=film_name,
                provider=portal,
                market="overseas",
                country=cfg.country,
                state_or_territory=territory,
                city=territory,
                theatre_name=f"{portal.upper()} {territory} Flagship {(idx % 5) + 1}",
                screen_name=f"Screen {(idx % 8) + 1}",
                show_date=show_date,
                show_time=times[idx % len(times)],
                language="Original",
                format=formats[idx % len(formats)],
                currency=cfg.currency,
                tiers=tiers,
                scraped_at=datetime.utcnow(),
            )
            rec.compute_totals(fx_to_inr=cfg.fx_to_inr, fx_to_usd=cfg.fx_to_usd)
            shows.append(rec)

    return shows
