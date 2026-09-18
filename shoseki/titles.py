import json
import time
import unicodedata
from pathlib import Path
from typing import Optional

import requests

WIKI_API = "https://ja.wikipedia.org/w/api.php"
USER_AGENT = "ShosekiRankingFetcher/1.0 (personal CLI tool; manga title lookups)"
DEFAULT_CACHE_PATH = Path(__file__).resolve().parent.parent / "cache" / "title_cache.json"


class TitleResolver:
    """Resolves a Japanese manga series title to its official English title
    by following the interlanguage link from the Japanese Wikipedia article
    to the English one. Results are cached locally since lookups are slow
    and the same series appears across many ranking posts.
    """

    def __init__(self, cache_path: Path = DEFAULT_CACHE_PATH, delay: float = 0.3):
        self.cache_path = cache_path
        self.delay = delay
        self.cache: dict[str, Optional[str]] = self._load_cache()
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def _load_cache(self) -> dict:
        if self.cache_path.exists():
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        return {}

    def save(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(self.cache, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def resolve(self, series_ja: str) -> Optional[str]:
        if series_ja in self.cache:
            return self.cache[series_ja]
        title_en = self._lookup(series_ja)
        self.cache[series_ja] = title_en
        return title_en

    def _lookup(self, series_ja: str) -> Optional[str]:
        try:
            # try the series name as an exact article title first - this is
            # by far the most reliable match and avoids full-text search
            # occasionally landing on an unrelated page (e.g. a same-named
            # person or song) that happens to have an English langlink
            found, title_en = self._english_langlink(series_ja)
            if not found:
                candidate = self._search(series_ja)
                # only trust the fuzzy search hit if the series name is
                # actually contained in the page title it found; compare
                # NFKC-normalized so full-width/half-width punctuation
                # differences (e.g. "！" vs "!") don't cause a false reject
                if candidate and _normalize(series_ja) in _normalize(candidate):
                    _, title_en = self._english_langlink(candidate)
            time.sleep(self.delay)
            return title_en
        except requests.RequestException:
            return None

    def _search(self, query: str) -> Optional[str]:
        resp = self.session.get(
            WIKI_API,
            params={"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 1},
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json().get("query", {}).get("search", [])
        return results[0]["title"] if results else None

    def _english_langlink(self, ja_title: str) -> tuple[bool, Optional[str]]:
        """Returns (article_found, english_title_or_none)."""
        resp = self.session.get(
            WIKI_API,
            params={
                "action": "query", "titles": ja_title, "prop": "langlinks",
                "lllang": "en", "format": "json", "redirects": 1,
            },
            timeout=10,
        )
        resp.raise_for_status()
        pages = resp.json().get("query", {}).get("pages", {})
        for page in pages.values():
            if "missing" in page:
                return False, None
            langlinks = page.get("langlinks")
            return True, (langlinks[0]["*"] if langlinks else None)
        return False, None


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text)
