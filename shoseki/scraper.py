"""Fetches the ranking blog's pages."""

import html as html_lib
import re
from concurrent.futures import ThreadPoolExecutor

import requests

BASE_URL = "http://shosekiranking.blog.fc2.com"
USER_AGENT = "ShosekiRankingFetcher/1.0 (personal CLI tool; respects robots.txt)"
# (connect, read) limits, short enough that a dead connection never feels like a hang
TIMEOUT_SECONDS = (4, 15)

# yearly and half-yearly rankings share one category
CATEGORY_IDS = {"daily": 2, "weekly": 6, "monthly": 4, "yearly": 5, "half-yearly": 5}
POST_LINK_RE = re.compile(
    r"(\d{4})/(\d{2})/(\d{2}) : " + rf'<a href="{re.escape(BASE_URL)}/blog-entry-(\d+)\.html" title="([^"]*)">'
)
# how many listing pages to ask for at a time
PAGES_AT_ONCE = 4


def fetch(url: str) -> str:
    """Download one page."""
    response = requests.get(url, timeout=TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    return response.text


def list_posts(period: str, max_pages: int) -> list[tuple[int, str, str]]:
    """List (entry id, heading, day posted) for the posts in a period's category, newest first."""
    posts: dict[int, tuple[int, str, str]] = {}
    with ThreadPoolExecutor(PAGES_AT_ONCE) as pool:
        for start in range(0, max_pages, PAGES_AT_ONCE):
            pages = range(start, min(start + PAGES_AT_ONCE, max_pages))
            found = [_read_listing(html) for html in pool.map(lambda page: fetch(_listing_url(period, page)), pages)]
            posts.update({post[0]: post for page in found for post in page if post[0] not in posts})
            if not all(found):
                break  # past the last page
    return list(posts.values())


def fetch_entry_html(entry_id: int) -> tuple[str, str]:
    """Return a ranking post's page and its address."""
    url = f"{BASE_URL}/blog-entry-{entry_id}.html"
    return fetch(url), url


def _listing_url(period: str, page: int) -> str:
    suffix = f"-{page}" if page else ""
    return f"{BASE_URL}/blog-category-{CATEGORY_IDS[period]}{suffix}.html"


def _read_listing(html: str) -> list[tuple[int, str, str]]:
    # the sidebar also links recent posts from every other category
    start = html.find('<ul class="list_body">')
    listing = html[start : html.find("</ul>", start)] if start != -1 else ""
    return [
        (int(entry_id), html_lib.unescape(heading), f"{year}-{month}-{day}")
        for year, month, day, entry_id, heading in POST_LINK_RE.findall(listing)
    ]
