from __future__ import annotations

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


class SeatTier(BaseModel):
    """Represents a single price tier inside a show's seat map."""

    tier_name: str
    price: float
    total_seats: int = 0
    sold_seats: int = 0
    blocked_seats: int = 0
    available_seats: int = 0

    @property
    def gross_local(self) -> float:
        return round(self.sold_seats * self.price, 2)


class ShowRecord(BaseModel):
    """A single tracked showtime from any India or Overseas booking portal."""

    run_id: str
    film_name: str
    provider: str  # e.g., bms, district, fandango, cineplex, odeon, pathe, cinestar, hoyts, maoyan, kobis, vox
    market: str  # "india" or "overseas"
    country: str  # e.g., "India", "USA", "Canada", "UK", "France", "Germany", "Australia", "China", "South Korea", "UAE"
    state_or_territory: str  # Indian state/UT or Overseas territory name
    city: str
    theatre_name: str
    theatre_id: str = ""
    screen_name: str = ""
    show_date: str  # YYYY-MM-DD
    show_time: str  # HH:MM (24h local)
    language: str = "Unknown"
    format: str = "2D"  # 2D, 3D, IMAX, 4DX, Dolby, etc.
    currency: str = "INR"
    tiers: list[SeatTier] = Field(default_factory=list)
    total_seats: int = 0
    sold_seats: int = 0
    blocked_seats: int = 0
    available_seats: int = 0
    gross_local: float = 0.0
    gross_inr: float = 0.0
    gross_usd: float = 0.0
    occupancy_pct: float = 0.0
    source_url: str = ""
    scraped_at: datetime = Field(default_factory=datetime.utcnow)

    def compute_totals(self, fx_to_inr: float, fx_to_usd: float, count_blocked_as_sold: bool = False) -> None:
        """Compute seat counts, occupancy, and exact gross from tier seat-map data."""
        if self.tiers:
            self.total_seats = sum(t.total_seats for t in self.tiers)
            self.blocked_seats = sum(t.blocked_seats for t in self.tiers)
            self.available_seats = sum(t.available_seats for t in self.tiers)
            if count_blocked_as_sold:
                self.sold_seats = sum(t.sold_seats + t.blocked_seats for t in self.tiers)
                self.gross_local = round(
                    sum((t.sold_seats + t.blocked_seats) * t.price for t in self.tiers), 2
                )
            else:
                self.sold_seats = sum(t.sold_seats for t in self.tiers)
                self.gross_local = round(sum(t.sold_seats * t.price for t in self.tiers), 2)

        if self.total_seats > 0:
            self.occupancy_pct = round((self.sold_seats / self.total_seats) * 100.0, 2)
        else:
            self.occupancy_pct = 0.0

        self.gross_inr = round(self.gross_local * fx_to_inr, 2)
        self.gross_usd = round(self.gross_local * fx_to_usd, 2)


class SnapshotRun(BaseModel):
    """Metadata for a single tracking sweep."""

    run_id: str
    film_name: str
    show_date: str
    started_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: Optional[datetime] = None
    status: str = "running"  # running, completed, failed
    total_shows_scraped: int = 0
    notes: str = ""
