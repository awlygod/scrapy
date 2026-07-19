"""
crawler.py
Priority-aware, same-domain crawler.

Instead of naive BFS (which drowns in filter/query-string permutations on
directory-style sites), this crawler:

1. Checks /sitemap.xml first — if the site publishes one, it's the
   authoritative list of real pages and gets crawled first.
2. Prioritizes bare paths and pagination-style links (?page=2) over
   filter/query permutations (?industry=X&vc=Y).
3. Caps how many query-variant URLs of the *same path* get crawled, so a
   combinatorial filter UI can't burn the entire page budget on near-duplicate
   views of the same underlying content.

Respects robots.txt and rate-limits requests. Yields pages one at a time so
the caller (main.py) can stream progress and do content-level deduplication.
"""

import asyncio
import itertools
import urllib.robotparser as robotparser
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlparse, urldefrag, parse_qs
from dataclasses import dataclass
from typing import AsyncGenerator, Optional

import httpx
from bs4 import BeautifulSoup

USER_AGENT = "ScraperAgent/1.0 (+personal research tool)"

# Query params that usually mean "real pagination" (new content) rather than
# a filter/facet permutation (likely-duplicate content already seen elsewhere).
PAGINATION_PARAMS = {"page", "p", "pg", "offset", "start"}

# How many distinct query-string variants of the *same path* we're willing
# to crawl before assuming further variants are just filter noise.
MAX_QUERY_VARIANTS_PER_PATH = 2


@dataclass
class CrawledPage:
    url: str
    status: int
    html: Optional[str]
    title: Optional[str]
    error: Optional[str] = None


def normalize_url(base: str, link: str) -> Optional[str]:
    """Resolve a relative link against base, strip fragments, drop non-http(s)."""
    try:
        joined = urljoin(base, link)
        joined, _frag = urldefrag(joined)
        parsed = urlparse(joined)
        if parsed.scheme not in ("http", "https"):
            return None
        path = parsed.path.rstrip("/") or "/"
        return f"{parsed.scheme}://{parsed.netloc}{path}" + (
            f"?{parsed.query}" if parsed.query else ""
        )
    except Exception:
        return None


def same_domain(url: str, root_domain: str) -> bool:
    return urlparse(url).netloc == root_domain


def canonical_path(url: str) -> str:
    """Same URL with the query string stripped — used to group filter variants."""
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def link_priority(url: str) -> int:
    """Lower = crawled sooner. Bare paths and pagination first, filter noise last."""
    parsed = urlparse(url)
    if not parsed.query:
        return 0
    params = set(parse_qs(parsed.query).keys())
    if params & PAGINATION_PARAMS:
        return 1
    return 2


class SiteCrawler:
    def __init__(
        self,
        start_url: str,
        max_pages: int = 200,
        max_depth: int = 6,
        requests_per_second: float = 2.0,
        timeout: float = 15.0,
    ):
        self.start_url = normalize_url(start_url, start_url) or start_url
        self.root_domain = urlparse(self.start_url).netloc
        self.max_pages = max_pages
        self.max_depth = max_depth
        self.min_interval = 1.0 / max(requests_per_second, 0.1)
        self.timeout = timeout

        self.visited: set[str] = set()
        self.queue: asyncio.PriorityQueue = asyncio.PriorityQueue()
        self._seq = itertools.count()  # tie-breaker so tuples never compare URLs
        self._variant_counts: dict[str, int] = {}
        self._robots: Optional[robotparser.RobotFileParser] = None
        self._last_request_time = 0.0

    async def _load_robots(self, client: httpx.AsyncClient):
        robots_url = f"{urlparse(self.start_url).scheme}://{self.root_domain}/robots.txt"
        rp = robotparser.RobotFileParser()
        rp.set_url(robots_url)
        try:
            resp = await client.get(robots_url, timeout=self.timeout)
            if resp.status_code == 200:
                rp.parse(resp.text.splitlines())
            else:
                rp.parse([])  # no robots.txt -> allow all
        except Exception:
            rp.parse([])
        self._robots = rp

    async def _load_sitemap(self, client: httpx.AsyncClient) -> list[str]:
        """Try /sitemap.xml — if present, it's the authoritative list of real pages."""
        sitemap_url = f"{urlparse(self.start_url).scheme}://{self.root_domain}/sitemap.xml"
        try:
            resp = await client.get(sitemap_url, timeout=self.timeout)
            if resp.status_code != 200:
                return []
            root = ET.fromstring(resp.content)
            urls = []
            for elem in root.iter():
                if elem.tag.endswith("loc") and elem.text:
                    normalized = normalize_url(sitemap_url, elem.text.strip())
                    if normalized and same_domain(normalized, self.root_domain):
                        urls.append(normalized)
            return urls
        except Exception:
            return []

    def _allowed(self, url: str) -> bool:
        if self._robots is None:
            return True
        try:
            return self._robots.can_fetch(USER_AGENT, url)
        except Exception:
            return True

    async def _throttle(self):
        now = asyncio.get_event_loop().time()
        wait = self.min_interval - (now - self._last_request_time)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_request_time = asyncio.get_event_loop().time()

    def _try_enqueue(self, url: str, depth: int, force_priority: Optional[int] = None):
        """Enqueue a URL if it's new and doesn't exceed the per-path variant cap."""
        if url in self.visited:
            return

        path = canonical_path(url)
        priority = force_priority if force_priority is not None else link_priority(url)

        # Filter/query-permutation URLs (priority 2) are capped per path so a
        # combinatorial filter UI can't eat the whole crawl budget.
        if priority == 2:
            count = self._variant_counts.get(path, 0)
            if count >= MAX_QUERY_VARIANTS_PER_PATH:
                return
            self._variant_counts[path] = count + 1

        self.visited.add(url)
        self.queue.put_nowait((priority, next(self._seq), url, depth))

    async def crawl(self) -> AsyncGenerator[CrawledPage, None]:
        """Yields CrawledPage objects as pages are fetched, priority order."""
        async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT}, follow_redirects=True
        ) as client:
            await self._load_robots(client)

            # Sitemap first: if it exists, it's the real page list — seed it
            # at top priority so it's crawled before any link-discovered URLs.
            sitemap_urls = await self._load_sitemap(client)
            for url in sitemap_urls:
                self._try_enqueue(url, depth=0, force_priority=0)

            self._try_enqueue(self.start_url, depth=0, force_priority=0)

            pages_fetched = 0
            while not self.queue.empty() and pages_fetched < self.max_pages:
                _priority, _seq, url, depth = await self.queue.get()

                if not self._allowed(url):
                    continue

                await self._throttle()

                try:
                    resp = await client.get(url, timeout=self.timeout)
                    resp.raise_for_status()
                    html = resp.text
                except Exception as e:
                    yield CrawledPage(url=url, status=0, html=None, title=None, error=str(e))
                    continue

                soup = BeautifulSoup(html, "html.parser")
                title = soup.title.string.strip() if soup.title and soup.title.string else url

                pages_fetched += 1
                yield CrawledPage(url=url, status=resp.status_code, html=html, title=title)

                if depth < self.max_depth:
                    for a in soup.find_all("a", href=True):
                        next_url = normalize_url(url, a["href"])
                        if next_url and same_domain(next_url, self.root_domain):
                            self._try_enqueue(next_url, depth + 1)