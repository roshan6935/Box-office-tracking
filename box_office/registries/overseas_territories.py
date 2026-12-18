from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TerritoryConfig:
    territory: str
    country: str
    region: str  # North America, Europe, APAC, MENA
    currency: str
    portals: tuple[str, ...]
    fx_to_usd: float
    fx_to_inr: float


# Baseline FX rates (can be refreshed dynamically via live FX API in fx_service)
OVERSEAS_TERRITORIES: dict[str, TerritoryConfig] = {
    "USA": TerritoryConfig(
        territory="USA",
        country="USA",
        region="North America",
        currency="USD",
        portals=("fandango", "amc", "regal", "cinemark"),
        fx_to_usd=1.0,
        fx_to_inr=86.5,
    ),
    "Canada": TerritoryConfig(
        territory="Canada",
        country="Canada",
        region="North America",
        currency="CAD",
        portals=("cineplex", "landmark_ca"),
        fx_to_usd=0.72,
        fx_to_inr=62.3,
    ),
    "UK & Ireland": TerritoryConfig(
        territory="UK & Ireland",
        country="UK",
        region="Europe",
        currency="GBP",
        portals=("odeon", "cineworld", "vue"),
        fx_to_usd=1.27,
        fx_to_inr=109.8,
    ),
    "France": TerritoryConfig(
        territory="France",
        country="France",
        region="Europe",
        currency="EUR",
        portals=("pathe_france", "ugc_france", "allocine"),
        fx_to_usd=1.08,
        fx_to_inr=93.4,
    ),
    "Germany": TerritoryConfig(
        territory="Germany",
        country="Germany",
        region="Europe",
        currency="EUR",
        portals=("cinestar_germany", "cinemaxx", "uci_germany"),
        fx_to_usd=1.08,
        fx_to_inr=93.4,
    ),
    "Australia": TerritoryConfig(
        territory="Australia",
        country="Australia",
        region="APAC",
        currency="AUD",
        portals=("hoyts_anz", "event_cinemas", "village_cinemas"),
        fx_to_usd=0.65,
        fx_to_inr=56.2,
    ),
    "New Zealand": TerritoryConfig(
        territory="New Zealand",
        country="New Zealand",
        region="APAC",
        currency="NZD",
        portals=("event_nz", "hoyts_nz"),
        fx_to_usd=0.59,
        fx_to_inr=51.0,
    ),
    "China": TerritoryConfig(
        territory="China",
        country="China",
        region="APAC",
        currency="CNY",
        portals=("maoyan_china", "taopiaopiao"),
        fx_to_usd=0.138,
        fx_to_inr=11.95,
    ),
    "South Korea": TerritoryConfig(
        territory="South Korea",
        country="South Korea",
        region="APAC",
        currency="KRW",
        portals=("kobis_korea", "cgv_korea", "megabox_korea"),
        fx_to_usd=0.00072,
        fx_to_inr=0.062,
    ),
    "UAE & GCC": TerritoryConfig(
        territory="UAE & GCC",
        country="UAE",
        region="MENA",
        currency="AED",
        portals=("vox_gcc", "reel_cinemas", "novo_cinemas"),
        fx_to_usd=0.272,
        fx_to_inr=23.55,
    ),
    "Singapore": TerritoryConfig(
        territory="Singapore",
        country="Singapore",
        region="APAC",
        currency="SGD",
        portals=("gv_singapore", "shaw_sg"),
        fx_to_usd=0.74,
        fx_to_inr=64.0,
    ),
    "Malaysia": TerritoryConfig(
        territory="Malaysia",
        country="Malaysia",
        region="APAC",
        currency="MYR",
        portals=("gsc_malaysia", "tgv_malaysia"),
        fx_to_usd=0.225,
        fx_to_inr=19.45,
    ),
    "Japan": TerritoryConfig(
        territory="Japan",
        country="Japan",
        region="APAC",
        currency="JPY",
        portals=("toho_japan", "aeon_japan"),
        fx_to_usd=0.0065,
        fx_to_inr=0.56,
    ),
}

INR_TO_USD = 1.0 / 86.5
