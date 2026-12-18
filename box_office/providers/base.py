from __future__ import annotations

import asyncio
import itertools
import logging
import random
import time
from abc import ABC, abstractmethod
from typing import Any, Optional

import httpx

from box_office.models import ShowRecord

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}


# Process-wide cooldowns per provider name. Once a portal asks us to back off for longer than
# `max_retry_after_sec`, every film in this run skips that provider until the cooldown ends,
# instead of each film sleeping for the full Retry-After.
_COOLDOWN_UNTIL: dict[str, float] = {}


class BaseProvider(ABC):
    """Base class for all India and Overseas booking portal scrapers."""

    provider_name: str = "base"
    market: str = "india"  # "india" or "overseas"

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.max_retry_after_sec: float = float(
            (config.get("scraping", {}) or {}).get("max_retry_after_sec", 300)
        )
        scraping_cfg = config.get("scraping", {})
        self.max_concurrency: int = scraping_cfg.get("max_concurrency", 6)
        self.request_delay_ms: int = scraping_cfg.get("request_delay_ms", 350)
        self.timeout_seconds: int = scraping_cfg.get("timeout_seconds", 25)
        self.retry_attempts: int = scraping_cfg.get("retry_attempts", 3)
        self.retry_429_base_sec: float = float(scraping_cfg.get("retry_429_base_sec", 6.0))
        self.use_playwright_fallback: bool = scraping_cfg.get("use_playwright_fallback", True)
        self.headless: bool = scraping_cfg.get("headless", True)
        self.count_blocked_as_sold: bool = scraping_cfg.get("count_blocked_as_sold", False)
        proxies = scraping_cfg.get("proxies", []) or []
        self._proxy_cycle = itertools.cycle(proxies) if proxies else None
        self._sem_obj: Optional[asyncio.Semaphore] = None
        self._sem_loop: Optional[asyncio.AbstractEventLoop] = None

    def _sem(self) -> asyncio.Semaphore:
        """Create the semaphore on the running event loop (not at __init__, which is outside asyncio.run)."""
        loop = asyncio.get_running_loop()
        if self._sem_obj is None or self._sem_loop is not loop:
            self._sem_obj = asyncio.Semaphore(self.max_concurrency)
            self._sem_loop = loop
        return self._sem_obj

    def _next_proxy(self) -> Optional[str]:
        if not self._proxy_cycle:
            return None
        return next(self._proxy_cycle)

    async def _sleep_polite(self) -> None:
        jitter = random.uniform(0.7, 1.3)
        await asyncio.sleep((self.request_delay_ms / 1000.0) * jitter)

    def _in_cooldown(self) -> bool:
        until = _COOLDOWN_UNTIL.get(self.provider_name, 0.0)
        if time.time() < until:
            return True
        return False

    async def fetch_json(
        self,
        url: str,
        headers: Optional[dict[str, str]] = None,
        params: Optional[dict[str, Any]] = None,
    ) -> Optional[dict[str, Any]]:
        """Fetch JSON with concurrency limiting, proxy rotation, and retries."""
        merged_headers = {**DEFAULT_HEADERS, **(headers or {})}
        if self._in_cooldown():
            return None
        async with self._sem():
            await self._sleep_polite()
            proxy = self._next_proxy()
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                headers=merged_headers,
                proxy=proxy,
                follow_redirects=True,
            ) as client:
                for attempt in range(self.retry_attempts):
                    if self._in_cooldown():
                        return None
                    try:
                        resp = await client.get(url, params=params)
                        if resp.status_code == 200:
                            return resp.json()
                        if resp.status_code in (403, 429, 503):
                            retry_after = resp.headers.get("Retry-After")
                            if resp.status_code == 429 and retry_after and retry_after.isdigit():
                                wait_s = float(retry_after)
                            elif resp.status_code == 429:
                                wait_s = self.retry_429_base_sec * (attempt + 1)
                            else:
                                wait_s = 1.5 * (attempt + 1)
                            if resp.status_code == 429 and wait_s > self.max_retry_after_sec:
                                _COOLDOWN_UNTIL[self.provider_name] = time.time() + wait_s
                                logger.warning(
                                    "[%s] rate-limited for %.0fs (over the %.0fs cap); skipping %s for the rest of this run",
                                    self.provider_name,
                                    wait_s,
                                    self.max_retry_after_sec,
                                    self.provider_name,
                                )
                                return None
                            logger.warning(
                                "[%s] HTTP %s on %s (attempt %d/%d, sleeping %.1fs)",
                                self.provider_name,
                                resp.status_code,
                                url,
                                attempt + 1,
                                self.retry_attempts,
                                wait_s,
                            )
                            await asyncio.sleep(wait_s)
                        else:
                            return None
                    except Exception as exc:
                        logger.debug("[%s] Request error on %s: %s", self.provider_name, url, exc)
                        await asyncio.sleep(1.0 * (attempt + 1))
        return None

    async def fetch_html(self, url: str, headers: Optional[dict[str, str]] = None) -> Optional[str]:
        """Fetch a page's HTML with the same concurrency, politeness and retry rules."""
        merged_headers = {**DEFAULT_HEADERS, "Accept": "text/html,application/xhtml+xml"}
        merged_headers.update(headers or {})
        async with self._sem():
            await self._sleep_polite()
            proxy = self._next_proxy()
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                headers=merged_headers,
                proxy=proxy,
                follow_redirects=True,
            ) as client:
                for attempt in range(3):
                    try:
                        resp = await client.get(url)
                        if resp.status_code == 200:
                            return resp.text
                        if resp.status_code in (403, 429, 503):
                            await asyncio.sleep((6.0 if resp.status_code == 429 else 1.5) * (attempt + 1))
                        else:
                            return None
                    except Exception as exc:
                        logger.debug("[%s] HTML error on %s: %s", self.provider_name, url, exc)
                        await asyncio.sleep(1.0 * (attempt + 1))
        return None

    async def fetch_via_playwright(
        self,
        url: str,
        intercept_substring: str,
        wait_ms: int = 4000,
    ) -> list[dict[str, Any]]:
        """
        Launch a stealth Chromium page and capture XHR/fetch JSON responses
        whose URL contains `intercept_substring`. Useful when Cloudflare/Akamai
        blocks direct httpx requests.
        """
        if not self.use_playwright_fallback:
            return []
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            logger.warning("Playwright not installed; skipping browser fallback.")
            return []

        captured: list[dict[str, Any]] = []
        async with self._sem():
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=self.headless)
                context = await browser.new_context(
                    user_agent=DEFAULT_HEADERS["User-Agent"],
                    viewport={"width": 1366, "height": 768},
                )
                page = await context.new_page()

                async def handle_response(response):
                    if intercept_substring in response.url and response.status == 200:
                        try:
                            data = await response.json()
                            captured.append(data)
                        except Exception:
                            pass

                page.on("response", handle_response)
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_seconds * 1000)
                    await page.wait_for_timeout(wait_ms)
                except Exception as exc:
                    logger.debug("[%s] Playwright navigation error on %s: %s", self.provider_name, url, exc)
                finally:
                    await browser.close()
        return captured

    @abstractmethod
    async def track_film(
        self,
        run_id: str,
        film_name: str,
        show_date: str,
        states_filter: Optional[list[str]] = None,
    ) -> list[ShowRecord]:
        """Scrape all shows and seat-map grosses for a film on a given date."""
        raise NotImplementedError
