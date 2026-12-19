from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Optional

from bs4 import BeautifulSoup

from box_office.models import ShowRecord
from box_office.providers.base import BaseProvider
from box_office.registries.overseas_territories import INR_TO_USD

USD_TO_INR = 1.0 / INR_TO_USD
KRW_TO_USD = 0.00070
FR_ATP_USD = 9.50   # Avg France ticket price (~€8.50) for admissions -> USD
DE_ATP_USD = 11.50  # Avg Germany ticket price (~€10.50) for admissions -> USD

# UK (Picturehouse) & USA (Alamo Drafthouse) advance estimates.
# When direct grosses aren't available yet, estimate from scheduled shows x avg seats x assumed occ x ATP
# (and for Picturehouse, take max with sold-out shows x avg seats x ATP).
PH_BASE = "https://www.picturehouses.com"
PH_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
PH_SOLD_OUT_STATUS = "2"       # SoldoutStatus value the Picturehouse site renders as "SOLD OUT"
UK_AVG_SEATS_PER_SCREEN = 150  # assumption: average UK screen capacity
UK_ADVANCE_OCC = 0.25          # assumption: 25% avg occupancy across scheduled advance shows
UK_ATP_GBP = 9.00              # assumption: average UK cinema admission price (GBP)
GBP_TO_USD = 1.27              # matches fx_to_usd for UK in registries/overseas_territories.py

ALAMO_SCHEDULE_URL = "https://drafthouse.com/s/mother/v2/schedule/market/austin"
US_AVG_SEATS_PER_SCREEN = 140  # assumption: average US screen capacity
US_ADVANCE_OCC = 0.25          # assumption: 25% avg occupancy across scheduled advance shows
US_ATP_USD = 11.50             # assumption: average US cinema admission price (USD)

# Known Korean titles on KOBIS (Korean Film Council) for live South Korea advances.
KOBIS_TITLES: dict[str, str] = {
    "Avengers: Doomsday": "어벤져스: 둠스데이",
    "Dune: Part Three": "듄: 파트 3",
}

logger = logging.getLogger(__name__)

# Canonical mapping from Box Office Mojo Area names to the 23 overseas territories.
# India is explicitly excluded here because India is reported separately.
BOM_TERRITORY_MAP: dict[str, str] = {
    "domestic": "USA & Canada",
    "united states": "USA & Canada",
    "usa": "USA & Canada",
    "canada": "USA & Canada",
    "united kingdom": "United Kingdom",
    "uk": "United Kingdom",
    "germany": "Germany",
    "france": "France",
    "italy": "Italy",
    "spain": "Spain",
    "russia": "Russia/CIS",
    "russia/cis": "Russia/CIS",
    "china": "China",
    "japan": "Japan",
    "south korea": "South Korea",
    "hong kong": "Hong Kong",
    "taiwan": "Taiwan",
    "indonesia": "Indonesia",
    "malaysia": "Malaysia",
    "philippines": "Philippines",
    "thailand": "Thailand",
    "singapore": "Singapore",
    "united arab emirates": "UAE",
    "uae": "UAE",
    "mexico": "Mexico",
    "brazil": "Brazil",
    "argentina": "Argentina",
    "australia": "Australia",
    "new zealand": "New Zealand",
}

# The 23 requested overseas markets. Anything else BOM reports (South Africa, Portugal, ...)
# and BOM's own "Other areas" are rolled into one unallocated bucket.
REQUESTED_TERRITORIES: set[str] = {
    "USA & Canada", "United Kingdom", "Germany", "France", "Italy", "Spain", "Russia/CIS",
    "China", "Japan", "South Korea", "Hong Kong", "Taiwan", "Indonesia", "Malaysia",
    "Philippines", "Thailand", "Singapore", "UAE", "Mexico", "Brazil", "Argentina",
    "Australia", "New Zealand",
}
UNALLOCATED = "Other Overseas (Unallocated)"


def _parse_usd(text: str) -> float:
    cleaned = re.sub(r"[^\d.]", "", text or "")
    return float(cleaned) if cleaned else 0.0


class OverseasPortalProvider(BaseProvider):
    """
    Overseas territory-wise box office tracker backed by Box Office Mojo.

    Covers all 23 requested overseas markets (North America, Europe, Asia ex-India,
    Latin America, Oceania) plus any unallocated international gross ("Other areas").
    India is explicitly excluded because India is tracked separately.
    """

    provider_name = "boxofficemojo"
    market = "overseas"

    async def _fetch_bom_territories(
        self,
        film_name: str,
        imdb_id: str,
    ) -> dict[str, float]:
        url = f"https://www.boxofficemojo.com/title/{imdb_id}/"
        html = await self.fetch_html(url)
        if not html:
            logger.warning("[bom] Failed to fetch %s for %s", url, film_name)
            return {}

        soup = BeautifulSoup(html, "lxml")
        # Sum per territory first, so unrequested markets and "Other areas" fold into one bucket.
        totals: dict[str, float] = {}

        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            hdr = [c.get_text(" ", strip=True).lower() for c in rows[0].find_all(["th", "td"])]
            if not hdr or hdr[0] != "area":
                continue
            gross_idx = next((i for i, h in enumerate(hdr) if "gross" in h), -1)
            if gross_idx < 0:
                continue

            for tr in rows[1:]:
                cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if len(cols) <= gross_idx:
                    continue
                raw_area = cols[0].strip()
                key = raw_area.lower()
                if key == "india" or key == "worldwide":
                    continue  # India is reported separately; skip summary rows

                gross_usd = _parse_usd(cols[gross_idx])
                if gross_usd <= 0:
                    continue
                if key == "other areas":
                    territory = UNALLOCATED
                else:
                    mapped = BOM_TERRITORY_MAP.get(key)
                    territory = mapped if mapped in REQUESTED_TERRITORIES else UNALLOCATED
                totals[territory] = totals.get(territory, 0.0) + gross_usd
            if totals:
                break

        # Fallback: if Domestic (USA & Canada) wasn't in the Area table, check the linked
        # Domestic release page from the title's region dropdown.
        if "USA & Canada" not in totals:
            dom_opt = soup.find("option", string=re.compile(r"^\s*Domestic\s*$", re.I))
            dom_path = dom_opt.get("value", "").strip() if dom_opt else ""
            if dom_path.startswith("/release/"):
                dom_html = await self.fetch_html(f"https://www.boxofficemojo.com{dom_path}")
                if dom_html:
                    dom_soup = BeautifulSoup(dom_html, "lxml")
                    money = dom_soup.select_one(
                        "div.mojo-performance-summary-table span.money, "
                        "span.mojo-area-banner-value span.money"
                    )
                    if money:
                        dom_usd = _parse_usd(money.get_text(" ", strip=True))
                        if dom_usd > 0:
                            totals["USA & Canada"] = dom_usd

        return totals

    async def _fetch_thenumbers_territories(
        self,
        film_name: str,
        release_year: str,
    ) -> dict[str, float]:
        """Fetch territory-by-territory international grosses from The Numbers."""
        slug = re.sub(r"[^A-Za-z0-9]+", "-", film_name).strip("-")
        url = f"https://www.the-numbers.com/movie/{slug}-({release_year})#tab=international"
        html = await self.fetch_html(url)
        if not html:
            return {}

        soup = BeautifulSoup(html, "lxml")
        totals: dict[str, float] = {}
        domestic_usd = 0.0
        intl_total_usd = 0.0
        india_usd = 0.0

        # 1. Read Domestic & International Box Office totals from The Numbers' key-figures / summary block.
        page_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
        m_dom = re.search(r"Domestic Box Office[^$]{0,80}\$([\d,]+)", page_text, re.I)
        if not m_dom:
            m_dom = re.search(r"\$([\d,]+)\s+The domestic total", page_text, re.I)
        if m_dom:
            domestic_usd = _parse_usd(m_dom.group(1))
        m_intl = re.search(r"International Box Office[^$]{0,80}\$([\d,]+)", page_text, re.I)
        if m_intl:
            intl_total_usd = _parse_usd(m_intl.group(1))

        # 2. Read territory-by-territory table.
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            hdr = [c.get_text(" ", strip=True).lower() for c in rows[0].find_all(["th", "td"])]
            if not hdr or hdr[0] != "territory":
                continue
            # The Numbers labels the column 'Total Box Office' (older pages use 'Total Gross').
            gross_idx = next((i for i, h in enumerate(hdr) if "total box office" in h), -1)
            if gross_idx < 0:
                gross_idx = next((i for i, h in enumerate(hdr) if "total" in h and "gross" in h), -1)
            if gross_idx < 0:
                gross_idx = next((i for i, h in enumerate(hdr) if "gross" in h or "box office" in h), -1)
            if gross_idx < 0:
                continue

            for tr in rows[1:]:
                cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if not cols:
                    continue
                raw_area = cols[0].strip()
                key = raw_area.lower()
                # International Total uses colspan, so its row has fewer cells than gross_idx.
                if key == "international total":
                    for c in cols[1:]:
                        v = _parse_usd(c)
                        if v > intl_total_usd:
                            intl_total_usd = v
                    continue
                if len(cols) <= gross_idx:
                    continue
                gross_usd = _parse_usd(cols[gross_idx])
                if key == "india":
                    if gross_usd > 0:
                        india_usd += gross_usd
                    continue
                if key in ("worldwide", "total"):
                    continue
                if gross_usd <= 0:
                    continue
                mapped = BOM_TERRITORY_MAP.get(key)
                territory = mapped if mapped in REQUESTED_TERRITORIES else UNALLOCATED
                totals[territory] = totals.get(territory, 0.0) + gross_usd
            if totals:
                break

        # 3. Add Domestic (USA & Canada) and any unallocated international residual (e.g. Spain,
        # Malaysia, Singapore, Thailand, Taiwan, etc. before Disney breaks them out individually).
        if domestic_usd > 0:
            totals["USA & Canada"] = max(totals.get("USA & Canada", 0.0), domestic_usd)
        if intl_total_usd > 0:
            named_intl = sum(v for k, v in totals.items() if k != "USA & Canada") + india_usd
            residual = round(intl_total_usd - named_intl, 2)
            if residual > 0:
                totals[UNALLOCATED] = round(totals.get(UNALLOCATED, 0.0) + residual, 2)

        # Also check the summary table for Domestic Box Office -> USA & Canada.
        if "USA & Canada" not in totals:
            for table in soup.find_all("table"):
                for tr in table.find_all("tr"):
                    cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                    if len(cols) >= 2 and "domestic box office" in cols[0].lower() and "$" in cols[1]:
                        dom_usd = _parse_usd(cols[1])
                        if dom_usd > 0:
                            totals["USA & Canada"] = dom_usd
                            break
                if "USA & Canada" in totals:
                    break
        return totals

    async def _fetch_kobis_south_korea(self, film_name: str, kobis_title: str) -> float:
        """Fetch live South Korea advance/cumulative gross (USD) from KOBIS."""
        import httpx

        # An empty title matches every row ("" is in any string), which would return another film's gross.
        if not kobis_title:
            return 0.0
        url = "https://www.kobis.or.kr/kobis/business/stat/boxs/findRealTicketList.do"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=True) as client:
                resp = await client.post(
                    url,
                    data="loadEnd=0&repNationCd=&totIssuCnt=&wideAreaCd=&sRepNationCd=&sWideAreaCd=",
                    headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "Mozilla/5.0"},
                )
            if resp.status_code != 200:
                return 0.0
        except Exception as exc:
            logger.debug("[kobis] request failed for %s: %s", film_name, exc)
            return 0.0

        soup = BeautifulSoup(resp.text, "lxml")
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) < 3:
                continue
            for tr in rows[1:]:
                cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if len(cols) < 6:
                    continue
                if kobis_title in cols[1]:
                    adv_krw = _parse_usd(cols[4])
                    cum_krw = _parse_usd(cols[5])
                    # Use the higher of live advance or cumulative gross so we never undercount.
                    return round(max(adv_krw, cum_krw) * KRW_TO_USD, 2)
        return 0.0

    async def _fetch_jpbox_france(self, film_name: str) -> float:
        """Fetch France weekly box office gross (USD) from JPBox-Office."""
        import httpx

        url = "https://www.jpbox-office.com/v9_tophebdo.php?idpays=2"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=True) as client:
                resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
            if resp.status_code != 200:
                return 0.0
        except Exception:
            return 0.0

        needle = re.sub(r"[^a-z0-9]+", " ", film_name.lower()).strip()
        soup = BeautifulSoup(resp.content.decode("latin-1", errors="ignore"), "lxml")
        for tr in soup.find_all("tr"):
            cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            if len(cols) < 4:
                continue
            title_norm = re.sub(r"[^a-z0-9]+", " ", cols[1].lower()).strip()
            if needle and needle in title_norm:
                # cols[3] is either USD gross or admissions count
                val = _parse_usd(cols[3])
                if "$" in cols[3]:
                    return round(val, 2)
                if val > 0:
                    return round(val * FR_ATP_USD, 2)
        return 0.0

    async def _fetch_insidekino_germany(self, film_name: str) -> float:
        """Fetch Germany weekly admissions -> USD from InsideKino's latest Top 10."""
        import httpx

        base = "https://www.insidekino.com/"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=True) as client:
                home = await client.get(base, headers={"User-Agent": "Mozilla/5.0"})
                if home.status_code != 200:
                    return 0.0
                links = re.findall(r'href="(DTop10/[^"]+\.htm)"', home.content.decode("latin-1", errors="ignore"))
                if not links:
                    return 0.0
                page = await client.get(base + links[0], headers={"User-Agent": "Mozilla/5.0"})
                if page.status_code != 200:
                    return 0.0
        except Exception:
            return 0.0

        needle = re.sub(r"[^a-z0-9]+", " ", film_name.lower()).strip()
        soup = BeautifulSoup(page.content.decode("latin-1", errors="ignore"), "lxml")
        for tr in soup.find_all("tr"):
            cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            if len(cols) < 5:
                continue
            row_norm = re.sub(r"[^a-z0-9]+", " ", " ".join(cols[:3]).lower()).strip()
            if needle and needle in row_norm:
                # Last numeric column with >= 3 digits is cumulative admissions
                nums = [_parse_usd(c.replace(".", "").replace(",", "")) for c in cols[3:]]
                best = max((n for n in nums if n >= 100), default=0.0)
                if best > 0:
                    return round(best * DE_ATP_USD, 2)
        return 0.0

    async def _fetch_picturehouse_uk(self, film_name: str, movie_id: str = "") -> dict:
        """
        Live UK advance estimate from Picturehouse showtimes.

        Counts sold-out showtimes across all upcoming dates and estimates gross as
        sold_out_shows x UK_AVG_SEATS_PER_SCREEN x UK_ATP_GBP x GBP_TO_USD.
        Returns counts and gross_usd (0.0 when the film is not listed or nothing is sold out).
        """
        import httpx

        empty = {"shows_total": 0, "sold_out_shows": 0, "seats_left": 0, "gross_usd": 0.0, "movie_id": ""}
        slug = re.sub(r"[^a-z0-9]+", "-", film_name.lower()).strip("-")
        headers = {"User-Agent": PH_UA}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=True, headers=headers) as client:
                if not movie_id:
                    listing = await client.get(f"{PH_BASE}/whats-on")
                    if listing.status_code != 200:
                        return empty
                    found = re.findall(r"movie-details/\d+/(HO\d+)/([a-z0-9-]+)", listing.text)
                    movie_id = next((mid for mid, s in found if s == slug), "")
                    if not movie_id:
                        return empty

                page_url = f"{PH_BASE}/movie-details/000/{movie_id}/{slug}?filter="
                page = await client.get(page_url)
                token_match = re.search(r'var token = "([^"]+)"', page.text)
                if page.status_code != 200 or not token_match:
                    return {**empty, "movie_id": movie_id}

                # The timings endpoint is occasionally slow (large JSON); allow a longer read and one retry.
                data = None
                for _attempt in range(2):
                    try:
                        resp = await client.post(
                            f"{PH_BASE}/api/get-movie-timings-cinema-wise-ajax",
                            data={"start_date": "show_all_dates", "movie_id": movie_id},
                            headers={
                                "X-XSRF-TOKEN": token_match.group(1),
                                "X-Requested-With": "XMLHttpRequest",
                                "Accept": "application/json",
                                "Referer": page_url,
                            },
                            timeout=20,
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            break
                    except httpx.TimeoutException:
                        logger.debug("[picturehouse] timings request timed out for %s, retrying", film_name)
                if data is None:
                    return {**empty, "movie_id": movie_id}
        except Exception as exc:
            logger.warning("[picturehouse] request failed for %s: %r", film_name, exc)
            return empty

        shows = [s for c in data.get("cinema_list", []) for s in c.get("showtimes", [])]
        sold_out = [s for s in shows if str(s.get("SoldoutStatus")) == PH_SOLD_OUT_STATUS]
        seats_left = sum(int(s.get("SeatsAvailable") or 0) for s in shows)
        sold_out_gbp = len(sold_out) * UK_AVG_SEATS_PER_SCREEN * UK_ATP_GBP
        show_est_gbp = len(shows) * UK_AVG_SEATS_PER_SCREEN * UK_ADVANCE_OCC * UK_ATP_GBP
        gross_gbp = max(sold_out_gbp, show_est_gbp)
        return {
            "shows_total": len(shows),
            "sold_out_shows": len(sold_out),
            "seats_left": seats_left,
            "gross_usd": round(gross_gbp * GBP_TO_USD, 2),
            "movie_id": movie_id,
        }

    async def _fetch_alamo_us(self, film_name: str) -> dict:
        """
        Live US advance estimate from Alamo Drafthouse scheduled showtimes.

        Alamo exposes scheduled sessions per film slug without seat counts, so gross is
        estimated as shows_total x US_AVG_SEATS_PER_SCREEN x US_ADVANCE_OCC x US_ATP_USD.
        """
        import httpx

        empty = {"shows_total": 0, "gross_usd": 0.0}
        slug = re.sub(r"[^a-z0-9]+", "-", film_name.lower()).strip("-")
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=True) as client:
                resp = await client.get(ALAMO_SCHEDULE_URL, headers={"User-Agent": PH_UA})
                if resp.status_code != 200:
                    return empty
                data = resp.json()
        except Exception as exc:
            logger.debug("[alamo] request failed for %s: %r", film_name, exc)
            return empty

        sessions = (data.get("data") or {}).get("sessions") or []
        shows = sum(1 for s in sessions if s.get("presentationSlug") == slug)
        gross_usd = round(shows * US_AVG_SEATS_PER_SCREEN * US_ADVANCE_OCC * US_ATP_USD, 2)
        return {"shows_total": shows, "gross_usd": gross_usd}

    async def _fetch_sacnilk_usa_advance(self, film_name: str, release_year: str) -> float:
        """Fetch live USA advance booking gross (USD) from Sacnilk's USA Advance Booking page."""
        import httpx

        title = re.sub(r"[^A-Za-z0-9]+", "_", film_name).strip("_")
        url = f"https://www.sacnilk.com/quicknews/{title}_{release_year}_USA_Advance_Booking"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=True) as client:
                resp = await client.get(url, headers={"User-Agent": PH_UA})
                if resp.status_code != 200:
                    return 0.0
        except Exception:
            return 0.0

        soup = BeautifulSoup(resp.text, "lxml")
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            hdr = [c.get_text(" ", strip=True).lower() for c in rows[0].find_all(["th", "td"])]
            usd_idx = next((i for i, h in enumerate(hdr) if "us$" in h or "usd" in h), -1)
            if usd_idx < 0:
                continue
            # Prefer the 'Total' row; otherwise sum day rows.
            total_usd = 0.0
            for tr in rows[1:]:
                cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if len(cols) <= usd_idx:
                    continue
                if cols[0].strip().lower() == "total":
                    return round(_parse_usd(cols[usd_idx]), 2)
                total_usd += _parse_usd(cols[usd_idx])
            if total_usd > 0:
                return round(total_usd, 2)
        return 0.0

    async def _fetch_boi24_overseas(self, film_name: str, release_date: str, show_date: str) -> dict[str, float]:
        """Fetch live overseas territory totals (USD) from BOI24's Location-by-location table."""
        from datetime import date as _date
        import httpx
        from box_office.providers.past_tracked import _parse_inr_amount

        try:
            rel = _date.fromisoformat(release_date)
            day_num = max(1, (_date.fromisoformat(show_date) - rel).days + 1)
        except Exception:
            return {}

        slug = re.sub(r"[^a-z0-9]+", "-", film_name.lower()).strip("-")
        title = re.sub(r"[^A-Za-z0-9]+", "_", film_name).strip("_")
        url = (
            f"https://www.boxofficeindia24.com/movie/{slug}"
            f"/box-office-collection/{title}_{rel.year}_Box_Office_Collection_Day_{day_num}"
        )
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=True) as client:
                resp = await client.get(url, headers={"User-Agent": PH_UA})
                if resp.status_code != 200:
                    return {}
        except Exception:
            return {}

        loc_map = {
            "gulf": "UAE",
            "uae": "UAE",
            "uk & ireland": "United Kingdom",
            "uk": "United Kingdom",
            "united kingdom": "United Kingdom",
            "usa": "USA & Canada",
            "north america": "USA & Canada",
            "usa & canada": "USA & Canada",
            "canada": "USA & Canada",
            "australia": "Australia",
            "new zealand": "New Zealand",
            "germany": "Germany",
            "france": "France",
            "singapore": "Singapore",
            "malaysia": "Malaysia",
        }
        soup = BeautifulSoup(resp.text, "lxml")

        # 1. Parse per-country sub-tables (`Country | Shows | Tickets | Local | ₹ | Occ.`) first
        #    so individual markets (Malaysia, Singapore, UAE, etc.) get their own rows.
        country_totals: dict[str, float] = {}
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            hdr = [c.get_text(" ", strip=True).lower() for c in rows[0].find_all(["th", "td"])]
            if not hdr or hdr[0] != "country":
                continue
            inr_idx = next((i for i, h in enumerate(hdr) if "₹" in h or "gross" in h), -1)
            if inr_idx < 0:
                continue
            for tr in rows[1:]:
                cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if len(cols) <= inr_idx:
                    continue
                c_clean = re.sub(r"^[^A-Za-z]+", "", cols[0]).strip().lower()
                if not c_clean or c_clean == "india":
                    continue
                inr = _parse_inr_amount(cols[inr_idx])
                if inr <= 0:
                    continue
                mapped = BOM_TERRITORY_MAP.get(c_clean) or loc_map.get(c_clean)
                territory = mapped if mapped in REQUESTED_TERRITORIES else UNALLOCATED
                country_totals[territory] = round(country_totals.get(territory, 0.0) + inr * INR_TO_USD, 2)

        # 2. Supplement with the top `Location` summary table for markets not in a Country sub-table
        #    (e.g. North America, UK & Ireland), without double-counting Gulf / Other Asia.
        totals: dict[str, float] = dict(country_totals)
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            hdr = [c.get_text(" ", strip=True).lower() for c in rows[0].find_all(["th", "td"])]
            if not hdr or "location" not in hdr[0]:
                continue
            tot_idx = next((i for i, h in enumerate(hdr) if "total" in h or "collection" in h), -1)
            if tot_idx < 0:
                continue
            for tr in rows[1:]:
                cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if len(cols) <= tot_idx:
                    continue
                loc_clean = re.sub(r"^[^A-Za-z]+", "", cols[0]).strip().lower()
                if not loc_clean or loc_clean == "india":
                    continue
                inr = _parse_inr_amount(cols[tot_idx])
                if inr <= 0:
                    continue
                territory = loc_map.get(loc_clean, UNALLOCATED)
                # Skip summary buckets already broken out by Country sub-tables
                if country_totals and territory in (UNALLOCATED, "UAE"):
                    continue
                if territory not in totals:
                    totals[territory] = round(inr * INR_TO_USD, 2)
            break
        return totals

    async def track_film(
        self,
        run_id: str,
        film_name: str,
        show_date: str,
        states_filter: Optional[list[str]] = None,
    ) -> list[ShowRecord]:
        film_cfg = self.config.get("film", {}) or {}
        providers_cfg = film_cfg.get("providers", {}) or {}
        bom_cfg = providers_cfg.get("bom", {}) or {}
        imdb_id = str(bom_cfg.get("imdb_id", "")).strip()
        rel_year = str(film_cfg.get("release_date", "2026"))[:4]
        kobis_title = str((providers_cfg.get("kobis", {}) or {}).get("title") or KOBIS_TITLES.get(film_name, "")).strip()

        bom_totals = await self._fetch_bom_territories(film_name, imdb_id) if imdb_id else {}
        # The Numbers is only used for Hollywood releases (flagged industry: "hollywood" in config.yaml).
        is_hollywood = str(film_cfg.get("industry", "")).strip().lower() == "hollywood"
        tn_totals = await self._fetch_thenumbers_territories(film_name, rel_year) if is_hollywood else {}
        # BOM's "Other areas" bucket already contains the named markets The Numbers breaks out,
        # so when The Numbers supplies territories, use its residual instead of BOM's bucket.
        if tn_totals:
            bom_totals.pop(UNALLOCATED, None)
        kobis_usd = await self._fetch_kobis_south_korea(film_name, kobis_title) if kobis_title else 0.0
        kobis_totals = {"South Korea": kobis_usd} if kobis_usd > 0 else {}
        fr_usd = await self._fetch_jpbox_france(film_name)
        fr_totals = {"France": fr_usd} if fr_usd > 0 else {}
        de_usd = await self._fetch_insidekino_germany(film_name)
        de_totals = {"Germany": de_usd} if de_usd > 0 else {}
        ph_movie_id = str(providers_cfg.get("picturehouse", {}).get("movie_id", "") or "").strip()
        ph = await self._fetch_picturehouse_uk(film_name, ph_movie_id)
        uk_totals = {"United Kingdom": ph["gross_usd"]} if ph["gross_usd"] > 0 else {}
        logger.info(
            "[picturehouse] %s: %d of %d showtimes sold out, %d seats left -> $%.2f est",
            film_name, ph["sold_out_shows"], ph["shows_total"], ph["seats_left"], ph["gross_usd"],
        )
        alamo = await self._fetch_alamo_us(film_name)
        us_totals = {"USA & Canada": alamo["gross_usd"]} if alamo["gross_usd"] > 0 else {}
        logger.info(
            "[alamo] %s: %d scheduled shows -> $%.2f est",
            film_name, alamo["shows_total"], alamo["gross_usd"],
        )
        sacnilk_usa_usd = await self._fetch_sacnilk_usa_advance(film_name, rel_year)
        sacnilk_us_totals = {"USA & Canada": sacnilk_usa_usd} if sacnilk_usa_usd > 0 else {}
        if sacnilk_usa_usd > 0:
            logger.info("[sacnilk_usa_advance] %s: $%.2f", film_name, sacnilk_usa_usd)
        rel_date = str(film_cfg.get("release_date", "") or "")
        boi_overseas = await self._fetch_boi24_overseas(film_name, rel_date, show_date) if rel_date else {}

        # Merge per territory across all overseas sources (take max to avoid double-counting).
        merged: dict[str, tuple[float, str]] = {}
        all_territories = (
            set(bom_totals) | set(tn_totals) | set(kobis_totals)
            | set(fr_totals) | set(de_totals) | set(uk_totals) | set(us_totals)
            | set(sacnilk_us_totals) | set(boi_overseas)
        )
        for territory in all_territories:
            if states_filter and territory not in states_filter:
                continue
            candidates = [
                (bom_totals.get(territory, 0.0), "boxofficemojo"),
                (tn_totals.get(territory, 0.0), "the_numbers"),
                (kobis_totals.get(territory, 0.0), "kobis_live"),
                (fr_totals.get(territory, 0.0), "jpbox_france"),
                (de_totals.get(territory, 0.0), "insidekino_germany"),
                (uk_totals.get(territory, 0.0), "picturehouse_uk_est"),
                (us_totals.get(territory, 0.0), "alamo_us_show_est"),
                (sacnilk_us_totals.get(territory, 0.0), "sacnilk_usa_advance"),
                (boi_overseas.get(territory, 0.0), "boi24_overseas"),
            ]
            best_val, best_src = max(candidates, key=lambda x: x[0])
            if best_val > 0:
                merged[territory] = (best_val, best_src)

        records: list[ShowRecord] = []
        for territory, (gross_usd, source) in merged.items():
            gross_usd = round(gross_usd, 2)
            gross_inr = round(gross_usd * USD_TO_INR, 2)
            src_url = (
                f"https://www.boxofficemojo.com/title/{imdb_id}/"
                if source == "boxofficemojo" and imdb_id
                else f"https://www.the-numbers.com/movie/{re.sub(r'[^A-Za-z0-9]+', '-', film_name).strip('-')}-({rel_year})#tab=international"
            )
            theatre_name = f"{source} ({territory})"
            if source == "picturehouse_uk_est":
                src_url = f"{PH_BASE}/movie-details/000/{ph['movie_id']}/" if ph["movie_id"] else PH_BASE
                theatre_name = (
                    f"Picturehouse UK: {ph['shows_total']} shows ({ph['sold_out_shows']} sold out, "
                    f"{ph['seats_left']} seats left)"
                )
            elif source == "alamo_us_show_est":
                src_url = ALAMO_SCHEDULE_URL
                theatre_name = (
                    f"Alamo US: {alamo['shows_total']} shows est "
                    f"({int(US_ADVANCE_OCC * 100)}% occ @ ${US_ATP_USD:.2f})"
                )
            records.append(
                ShowRecord(
                    run_id=run_id,
                    film_name=film_name,
                    provider=source,
                    market="overseas",
                    country=territory,
                    state_or_territory=territory,
                    city="All Cities",
                    theatre_name=theatre_name,
                    theatre_id=f"{source}:{imdb_id or film_name}:{territory}",
                    screen_name="overseas_territory",
                    show_date=show_date,
                    show_time="00:00",
                    language="Original",
                    format="All",
                    currency="USD",
                    total_seats=0,
                    sold_seats=0,
                    available_seats=0,
                    gross_local=gross_usd,
                    gross_inr=gross_inr,
                    gross_usd=gross_usd,
                    occupancy_pct=0.0,
                    source_url=src_url,
                    scraped_at=datetime.utcnow(),
                )
            )
        return records
