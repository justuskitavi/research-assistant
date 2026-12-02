"""Shared outbound HTTP client with harvesting etiquette.

- Descriptive User-Agent with a contact address (CONTACT_EMAIL).
- Per-host rate limiting (minimum interval between requests to the same host).
- robots.txt checks (cached per host) for crawling-type requests.
- Retries with exponential backoff on connection errors, 429 and 5xx; honours Retry-After.

Rate limiting is per process. With several worker processes the effective rate is
multiplied; harvest tasks are routed to a dedicated single-concurrency queue for this
reason (see app/worker/celery_app.py).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.settings import get_settings

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class RobotsDisallowed(Exception):
    pass


class _HostLimiter:
    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}
        self._rates: dict[str, float] = {}

    def set_rate(self, host: str, per_sec: float) -> None:
        self._rates[host] = per_sec

    async def wait(self, host: str, default_rate: float) -> None:
        rate = self._rates.get(host, default_rate)
        if rate <= 0:
            return
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            interval = 1.0 / rate
            now = time.monotonic()
            wait_for = self._last.get(host, 0.0) + interval - now
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last[host] = time.monotonic()


def _retry_after_seconds(resp: httpx.Response) -> float | None:
    value = resp.headers.get("Retry-After")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError):
            return None


class PoliteClient:
    """Async HTTP client shared by connectors. Use as an async context manager."""

    def __init__(
        self,
        *,
        timeout: float | None = None,
        max_retries: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        backoff_base: float = 1.0,
        max_backoff: float = 60.0,
    ) -> None:
        s = get_settings()
        self.settings = s
        self.max_retries = s.http_max_retries if max_retries is None else max_retries
        self.backoff_base = backoff_base
        self.max_backoff = max_backoff
        self._client = httpx.AsyncClient(
            timeout=timeout or s.http_timeout_seconds,
            headers={"User-Agent": s.user_agent},
            follow_redirects=True,
            transport=transport,
        )
        self._limiter = _HostLimiter()
        self._robots: dict[str, tuple[float, RobotFileParser | None]] = {}

    async def __aenter__(self) -> PoliteClient:
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    @property
    def raw(self) -> httpx.AsyncClient:
        return self._client

    def set_rate_limit(self, url_or_host: str, per_sec: float) -> None:
        host = urlsplit(url_or_host).netloc or url_or_host
        self._limiter.set_rate(host, per_sec)

    async def allowed_by_robots(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        cached = self._robots.get(origin)
        if cached is None or time.monotonic() - cached[0] > self.settings.robots_cache_ttl_seconds:
            parser: RobotFileParser | None = RobotFileParser()
            try:
                resp = await self._client.get(f"{origin}/robots.txt")
                if resp.status_code in (401, 403):
                    # RFC 9309: an authorization error is treated as "disallow all".
                    parser.parse(["User-agent: *", "Disallow: /"])
                elif resp.status_code >= 400:
                    parser = None  # no robots.txt -> everything allowed
                else:
                    parser.parse(resp.text.splitlines())
            except httpx.HTTPError as exc:
                log.warning("robots.txt fetch failed for %s: %s (assuming allowed)", origin, exc)
                parser = None
            cached = (time.monotonic(), parser)
            self._robots[origin] = cached
        parser = cached[1]
        if parser is None:
            return True
        return parser.can_fetch(self.settings.http_user_agent_name, url)

    async def request(
        self,
        method: str,
        url: str,
        *,
        check_robots: bool = False,
        **kwargs,
    ) -> httpx.Response:
        if check_robots and not await self.allowed_by_robots(url):
            raise RobotsDisallowed(f"robots.txt disallows fetching {url}")
        host = urlsplit(url).netloc
        attempt = 0
        while True:
            await self._limiter.wait(host, self.settings.http_default_rate_limit_per_sec)
            try:
                resp = await self._client.request(method, url, **kwargs)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    raise
                delay = self._backoff(attempt)
                log.info("%s %s failed (%s); retrying in %.1fs", method, url, exc, delay)
            else:
                if resp.status_code not in RETRY_STATUS or attempt >= self.max_retries:
                    return resp
                delay = _retry_after_seconds(resp)
                if delay is None:
                    delay = self._backoff(attempt)
                delay = min(delay, self.max_backoff)
                log.info("%s %s -> %s; retrying in %.1fs", method, url, resp.status_code, delay)
            attempt += 1
            await asyncio.sleep(delay)

    def _backoff(self, attempt: int) -> float:
        return min(self.max_backoff, self.backoff_base * (2**attempt)) * (0.5 + random.random() / 2)

    async def get(self, url: str, **kwargs) -> httpx.Response:
        return await self.request("GET", url, **kwargs)
