"""Fetch a selected paper's PDF from its original host.

Safety:
- http/https only. Every hop, redirects included, is resolved and rejected if it points
  at a private, loopback, link-local, reserved or multicast address (SSRF guard).
  Redirects are followed manually so each hop is checked.
- Streamed with a hard size cap and a timeout.
- The content must be a PDF: the `%PDF-` magic bytes are required, and Content-Type
  is only a hint because many repositories send application/octet-stream.
- An HTML response (login wall, landing page) is searched once for a
  <meta name="citation_pdf_url"> tag (Highwire Press tags, which DSpace and EPrints
  emit). If there isn't one, acquisition fails with a message that points the user
  to the landing page.

robots.txt is not checked here: this is a single user-initiated download, like a
browser fetch, not crawling. Bulk harvesting does check robots.txt (app/sources/http.py).

Known limitation: DNS is resolved for validation and then again by httpx, so a
DNS-rebinding attacker could race the check. Run workers with egress restricted to
the public internet in production.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
from lxml import html as lxml_html

from app.settings import Settings

log = logging.getLogger(__name__)


class AcquireError(Exception):
    pass


@dataclass
class Acquired:
    data: bytes
    final_url: str


async def resolve_host(host: str, port: int) -> list[str]:
    """Resolve to IP strings (module-level so tests can substitute it)."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


async def _check_host(url: str, settings: Settings) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise AcquireError(f"unsupported URL: {url}")
    if settings.allow_private_network_downloads:
        return
    try:
        addresses = await resolve_host(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise AcquireError(f"cannot resolve host {parts.hostname}") from exc
    for addr in addresses:
        ip = ipaddress.ip_address(addr)
        if not ip.is_global or ip.is_multicast:
            raise AcquireError(f"refusing to download from non-public address ({parts.hostname})")


def _find_citation_pdf(html_bytes: bytes, base_url: str) -> str | None:
    try:
        tree = lxml_html.fromstring(html_bytes)
    except (ValueError, lxml_html.etree.ParserError):
        return None
    for meta in tree.xpath('//meta[@name="citation_pdf_url"]/@content'):
        if meta.strip():
            return urljoin(base_url, meta.strip())
    return None


async def _fetch(client: httpx.AsyncClient, url: str, settings: Settings) -> tuple[httpx.Response, bytes, str]:
    """GET with manual, validated redirects and a streamed size cap."""
    for _ in range(settings.download_max_redirects + 1):
        await _check_host(url, settings)
        async with client.stream("GET", url, follow_redirects=False) as resp:
            if resp.is_redirect:
                location = resp.headers.get("location")
                if not location:
                    raise AcquireError("redirect without Location header")
                url = urljoin(url, location)
                continue
            if resp.status_code in (401, 403):
                raise AcquireError(f"the host requires login or denied access (HTTP {resp.status_code})")
            if resp.status_code >= 400:
                raise AcquireError(f"download failed with HTTP {resp.status_code}")
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > settings.max_upload_bytes:
                raise AcquireError(f"file is larger than the {settings.max_upload_mb} MB limit")
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                buf.extend(chunk)
                if len(buf) > settings.max_upload_bytes:
                    raise AcquireError(f"file is larger than the {settings.max_upload_mb} MB limit")
            return resp, bytes(buf), url
    raise AcquireError("too many redirects")


async def download_pdf(
    candidate_urls: list[str],
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Acquired:
    """Try candidate URLs in order. Returns the first real PDF, or raises AcquireError."""
    errors: list[str] = []
    seen: set[str] = set()
    queue = [u for u in candidate_urls if u]
    async with httpx.AsyncClient(
        timeout=settings.download_timeout_seconds,
        headers={"User-Agent": settings.user_agent, "Accept": "application/pdf,*/*;q=0.5"},
        transport=transport,
    ) as client:
        while queue:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            try:
                resp, body, final_url = await _fetch(client, url, settings)
            except AcquireError as exc:
                errors.append(f"{url}: {exc}")
                continue
            except httpx.HTTPError as exc:
                errors.append(f"{url}: {type(exc).__name__}")
                continue
            if body.lstrip()[:5] == b"%PDF-":
                return Acquired(data=body.lstrip(), final_url=final_url)
            ctype = resp.headers.get("content-type", "").lower()
            if "html" in ctype:
                pdf_link = _find_citation_pdf(body, final_url)
                if pdf_link and pdf_link not in seen:
                    queue.insert(0, pdf_link)
                    continue
                errors.append(f"{url}: got an HTML page (login wall or landing page), not a PDF")
            else:
                errors.append(f"{url}: response is not a PDF ({ctype or 'unknown type'})")
    raise AcquireError("; ".join(errors) or "no download URL available")
