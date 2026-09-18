import re
import time

import requests

BASE_URL = "http://shosekiranking.blog.fc2.com"
USER_AGENT = "ShosekiRankingFetcher/1.0 (personal CLI tool; respects robots.txt)"

# category IDs used by the blog; yearly and half-yearly share one category
# and are told apart by their post title (see is_yearly_title / is_half_yearly_title)
CATEGORY_IDS = {
    "daily": 2,
    "weekly": 6,
    "monthly": 4,
    "yearly": 5,
    "half-yearly": 5,
}

ENTRY_LINK_RE = re.compile(
    r'<a href="' + re.escape(BASE_URL) + r'/blog-entry-(\d+)\.html" title="([^"]*)">'
)

_session = None


def _get_session() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update({"User-Agent": USER_AGENT})
    return _session


def fetch(url: str, delay: float = 0.5) -> str:
    resp = _get_session().get(url, timeout=15)
    resp.raise_for_status()
    time.sleep(delay)
    return resp.text


def category_page_url(category_id: int, page: int = 0) -> str:
    if page == 0:
        return f"{BASE_URL}/blog-category-{category_id}.html"
    return f"{BASE_URL}/blog-category-{category_id}-{page}.html"


def is_half_yearly_title(title: str) -> bool:
    return "半期" in title


def is_yearly_title(title: str) -> bool:
    return re.match(r"^\d{4}年漫画ランキング", title) is not None


def list_posts(period: str, limit: int = 10) -> list[tuple[int, str]]:
    """Return (entry_id, title) tuples for a period, newest first."""
    category_id = CATEGORY_IDS[period]
    seen: set[int] = set()
    results: list[tuple[int, str]] = []
    page = 0
    while len(results) < limit and page < 50:
        html = fetch(category_page_url(category_id, page))
        links = ENTRY_LINK_RE.findall(html)
        if not links:
            break
        for entry_id_str, title in links:
            entry_id = int(entry_id_str)
            if entry_id in seen:
                continue
            seen.add(entry_id)
            if period == "yearly" and not is_yearly_title(title):
                continue
            if period == "half-yearly" and not is_half_yearly_title(title):
                continue
            results.append((entry_id, title))
            if len(results) >= limit:
                break
        page += 1
    return results


def fetch_entry_html(entry_id: int) -> tuple[str, str]:
    url = f"{BASE_URL}/blog-entry-{entry_id}.html"
    return fetch(url), url
