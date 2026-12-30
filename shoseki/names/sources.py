"""Clients for the online services that know English manga titles."""

import re
import time
import unicodedata
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import requests

from .matching import (
    SPINOFF_RE,
    base_title,
    contains_japanese,
    core_title,
    exact_keys,
    is_romaji,
    is_spinoff,
    is_western_european,
    title_key,
)

USER_AGENT = "ShosekiRankingFetcher/1.0 (manga ranking tool)"
WIKIPEDIA_API = "https://ja.wikipedia.org/w/api.php"
ANILIST_API = "https://graphql.anilist.co"
MANGADEX_API = "https://api.mangadex.org/manga"
OPENBD_API = "https://api.openbd.jp/v1/get"

WIKIPEDIA_BATCH_SIZE = 50
WIKIPEDIA_BATCH_DELAY = 0.5
ANILIST_BATCH_SIZE = 10
OPENBD_BATCH_SIZE = 500
MAX_ATTEMPTS = 2
# someone is waiting at the screen, so a slow service is skipped and asked again another day
MAX_RETRY_WAIT = 5
# Wikipedia allows ten requests a minute, enough for everything but a whole ranking of new books
MAX_WIKIPEDIA_WAIT = 60
TIMEOUT_SECONDS = (4, 10)
# MangaDex allows five requests a second
MANGADEX_WORKERS = 4
MANGADEX_INTERVAL = 0.22
# one lost answer is bad luck, several mean the service is down
MAX_LOST_ANSWERS = 3

MANGA_CATEGORY_RE = re.compile(r"漫画|ライトノベル|ウェブトゥーン")
PERSON_CATEGORY_RE = re.compile(r"漫画家|小説家|作家|イラストレーター|存命人物|原作者")
MANGA_PAGE_SUFFIX = " (漫画)"
REJECTED_ENGLISH_RE = re.compile(r"\((?:video )?game\)|\(disambiguation\)|^List of ", re.IGNORECASE)
# recolors, fan works and one-shots share the original's Japanese title
VARIANT_RECORD_RE = re.compile(r"\([^)]*(?:colou?red|doujinshi|serialization|one-?shot|pilot)[^)]*\)", re.IGNORECASE)
# common words like "ダブル" name several unrelated manga, so short titles need the author to agree
MIN_DISTINCTIVE_KEY_LENGTH = 6


class SourceUnavailable(Exception):
    """A title service is rate-limiting or unreachable."""


@dataclass
class TitleMatch:
    """The names a service lists for one manga."""

    english: str | None = None
    romaji: str | None = None


@dataclass
class AniListRecord:
    """One manga as described by AniList."""

    keys: set[str]
    authors: set[str]
    match: TitleMatch = field(default_factory=TitleMatch)


@dataclass
class BookRecord:
    """How a publisher registered one book."""

    title: str = ""
    title_reading: str = ""
    # each author's name, with its official pronunciation if there is one
    authors: dict[str, str] = field(default_factory=dict)

    def author_reading(self, author: str) -> str:
        """Find how an author's name is pronounced, or return "" if it isn't registered."""
        return next((kana for name, kana in self.authors.items() if person_key(name) == person_key(author)), "")


def new_session() -> requests.Session:
    """Create an HTTP session that identifies this tool."""
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def _request_json(
    session: requests.Session, method: str, url: str, max_wait: int = MAX_RETRY_WAIT, **kwargs
) -> dict | list:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = session.request(method, url, timeout=TIMEOUT_SECONDS, **kwargs)
            if response.status_code != 429:
                response.raise_for_status()
                return response.json()
            wait = _retry_wait(response)
            if wait > max_wait:
                break
        except (requests.RequestException, ValueError) as error:
            if attempt == MAX_ATTEMPTS:
                raise SourceUnavailable(str(error)) from error
            wait = 1
        if attempt < MAX_ATTEMPTS:
            time.sleep(wait)
    raise SourceUnavailable(f"{url} is rate-limiting requests")


def _retry_wait(response: requests.Response) -> int:
    # Retry-After may also be an HTTP date
    header = response.headers.get("Retry-After", "")
    return int(header) if header.isdigit() else 2


def _chunks(items: list, size: int) -> Iterable[list]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def likely_wikipedia_pages(title: str) -> list[str]:
    """List the page names a manga most often has on Japanese Wikipedia."""
    core = core_title(title)
    return _valid_page_names([core, core + MANGA_PAGE_SUFFIX])


def alternate_wikipedia_pages(title: str) -> list[str]:
    """List less common page names, worth asking for only when the likely ones miss."""
    names = [title, core_title(title).replace(" ", ""), base_title(title)]
    return [name for name in _valid_page_names(names) if name not in likely_wikipedia_pages(title)]


def _valid_page_names(names: list[str]) -> list[str]:
    # "|" separates titles in the API, and longer names are rejected outright
    return [name for name in dict.fromkeys(names) if "|" not in name and len(name.encode()) <= 255]


def find_on_wikipedia(
    session: requests.Session, pages: list[str], category_re: re.Pattern = MANGA_CATEGORY_RE
) -> dict[str, tuple[str, str]]:
    """Map each requested page to its (final page name, English title), for pages in a matching category."""
    found: dict[str, tuple[str, str]] = {}
    params = {
        "action": "query", "prop": "langlinks|categories", "lllang": "en", "lllimit": 500,
        "cllimit": 500, "clshow": "!hidden", "redirects": 1, "format": "json", "formatversion": 2,
    }
    english: dict[str, str] = {}
    matching_pages: set[str] = set()
    renamed: dict[str, str] = {}
    continuation: dict | None = {}
    while continuation is not None:
        reply = _request_json(
            session, "POST", WIKIPEDIA_API, MAX_WIKIPEDIA_WAIT,
            data={**params, **continuation, "titles": "|".join(pages)},
        )
        query = reply.get("query", {})
        for step in [*query.get("normalized", []), *query.get("redirects", [])]:
            renamed[step["from"]] = step["to"]
        for page in query.get("pages", []):
            for link in page.get("langlinks", []):
                english[page["title"]] = link["title"]
            if any(category_re.search(c["title"]) for c in page.get("categories", [])):
                matching_pages.add(page["title"])
        continuation = reply.get("continue")

    for page in pages:
        final = page
        for _ in range(3):
            final = renamed.get(final, final)
        name = english.get(final)
        if name and final in matching_pages and not REJECTED_ENGLISH_RE.search(name):
            found[page] = (final, name)
    return found


def is_same_work(title: str, page: str) -> bool:
    """Tell whether a Wikipedia page is about this title rather than its parent series."""
    page_key = title_key(page.removesuffix(MANGA_PAGE_SUFFIX))
    # a short title may redirect to its longer full name, but never the reverse:
    # "Iruma-kun <spinoff>" redirects to plain "Iruma-kun"
    return any(page_key == key or page_key.startswith(key) for key in exact_keys(title))


def find_on_anilist(
    session: requests.Session, titles: list[str], authors: dict[str, str]
) -> dict[str, TitleMatch]:
    """Look up a batch of titles, accepting exact matches and author-confirmed base titles."""
    matches: dict[str, TitleMatch] = {}
    # every search counts against the rate limit, so base titles are a second pass
    for simplify in (core_title, base_title):
        searches = {t: simplify(t) for t in titles if t not in matches}
        if simplify is base_title:
            searches = {t: text for t, text in searches.items() if text != core_title(t)}
        for chunk in _chunks(list(searches), ANILIST_BATCH_SIZE):
            for title, records in zip(chunk, _search_anilist(session, [searches[t] for t in chunk])):
                match = _pick_anilist_match(title, authors.get(title, ""), records)
                if match:
                    matches[title] = match
    return matches


def _search_anilist(session: requests.Session, texts: list[str]) -> list[list[AniListRecord]]:
    variables = ",".join(f"$s{i}:String" for i in range(len(texts)))
    fields = (
        "title{english romaji native} synonyms staff(perPage:6){nodes{name{native}}}"
    )
    pages = "".join(
        f"p{i}:Page(page:1,perPage:5){{media(search:$s{i},type:MANGA){{{fields}}}}}"
        for i in range(len(texts))
    )
    payload = {"query": f"query({variables}){{{pages}}}", "variables": {f"s{i}": t for i, t in enumerate(texts)}}
    reply = _request_json(session, "POST", ANILIST_API, json=payload)
    data = reply.get("data") or {}
    return [
        [_to_anilist_record(media) for media in (data.get(f"p{i}") or {}).get("media", [])]
        for i in range(len(texts))
    ]


def _to_anilist_record(media: dict) -> AniListRecord:
    title = media["title"]
    names = [title.get("native"), title.get("romaji"), title.get("english"), *media.get("synonyms", [])]
    staff = media.get("staff", {}).get("nodes", [])
    return AniListRecord(
        keys={key for name in names if name for key in exact_keys(name)},
        authors={title_key(person["name"]["native"]) for person in staff if person["name"]["native"]},
        match=TitleMatch(english=title.get("english"), romaji=title.get("romaji")),
    )


def _pick_anilist_match(title: str, author: str, records: list[AniListRecord]) -> TitleMatch | None:
    author_key = title_key(author)
    exact = [r for r in records if r.keys & exact_keys(title)]
    by_author = [r for r in exact if author_key and author_key in r.authors]
    if by_author:
        return _merge_matches(by_author)
    is_distinctive = len(title_key(core_title(title))) >= MIN_DISTINCTIVE_KEY_LENGTH
    if exact and (is_distinctive or not author_key):
        return _merge_matches(exact)

    # spin-offs also share the base title, but are drawn by someone else
    base_key = title_key(base_title(title))
    same_series = [r for r in records if base_key in r.keys and author_key and author_key in r.authors]
    return _merge_matches(same_series) if same_series else None


def _merge_matches(records: list[AniListRecord]) -> TitleMatch:
    return TitleMatch(
        english=next((r.match.english for r in records if r.match.english), None),
        romaji=next((r.match.romaji for r in records if r.match.romaji), None),
    )


def _search_mangadex(session: requests.Session, title: str) -> list[list[tuple[str, str]]]:
    """Find the (language, name) pairs of every manga resembling a title."""
    params = {
        "title": core_title(title), "limit": 10,
        "contentRating[]": ["safe", "suggestive", "erotica", "pornographic"],
    }
    reply = _request_json(session, "GET", MANGADEX_API, params=params)
    records = []
    for record in reply.get("data", []):
        names = [record["attributes"]["title"], *record["attributes"]["altTitles"]]
        all_names = [(language, name) for group in names for language, name in group.items()]
        if not any(VARIANT_RECORD_RE.search(name) for _, name in all_names):
            records.append(all_names)
    return records


def complete_on_mangadex(session: requests.Session, cut_title: str) -> str | None:
    """Find the full Japanese title that starts with a cut one, unless several manga could be meant."""
    cut_key = title_key(cut_title)
    found = []
    for names in _search_mangadex(session, cut_title):
        full_titles = [name for _, name in names if title_key(name).startswith(cut_key) and contains_japanese(name)]
        if full_titles:
            found.append(min(full_titles, key=len))
    return found[0] if len(found) == 1 else None


def find_on_mangadex(session: requests.Session, title: str) -> TitleMatch | None:
    """Look up one title, accepting only an exact Japanese name match."""
    if len(title_key(core_title(title))) < 2:
        return None
    matches = []
    for all_names in _search_mangadex(session, title):
        keys = {key for _, name in all_names for key in exact_keys(name)}
        # some records list a side story as just another name of the main series
        is_parent_record = is_spinoff(title) and title_key(SPINOFF_RE.sub("", title)) in keys
        if exact_keys(title) & keys and not is_parent_record:
            matches.append(_to_mangadex_match(all_names))

    is_distinctive = len(title_key(core_title(title))) >= MIN_DISTINCTIVE_KEY_LENGTH
    if not matches or (len(matches) > 1 and not is_distinctive):
        return None
    return matches[0]


def find_all_on_mangadex(session: requests.Session, titles: list[str]) -> tuple[dict[str, TitleMatch], set[str]]:
    """Look up many titles side by side, and list those that got no answer."""
    start = time.monotonic()
    lost: set[str] = set()

    def find(index: int, title: str) -> TitleMatch | None:
        if len(lost) >= MAX_LOST_ANSWERS:
            lost.add(title)
            return None
        time.sleep(max(0, start + index * MANGADEX_INTERVAL - time.monotonic()))
        try:
            return find_on_mangadex(session, title)
        except SourceUnavailable:
            lost.add(title)
            return None

    with ThreadPoolExecutor(MANGADEX_WORKERS) as pool:
        matches = dict(zip(titles, pool.map(find, range(len(titles)), titles)))
    return {title: match for title, match in matches.items() if match}, lost


def _to_mangadex_match(names: list[tuple[str, str]]) -> TitleMatch:
    latin_names = [(language, name) for language, name in names if not contains_japanese(name)]
    # romanized Japanese is often mislabeled as "en"
    english = [name for language, name in latin_names if language == "en" and not is_romaji(name) and is_western_european(name)]
    romaji = [name for language, name in latin_names if language in ("ja-ro", "en") and is_romaji(name)]
    romaji += [name for language, name in latin_names if language == "ja-ro"]
    return TitleMatch(english=next(iter(english), None), romaji=next(iter(romaji), None))


def find_book_records(session: requests.Session, isbns: list[str]) -> dict[str, BookRecord]:
    """Look up how publishers register each book, including how its names are pronounced."""
    records: dict[str, BookRecord] = {}
    for chunk in _chunks(isbns, OPENBD_BATCH_SIZE):
        books = _request_json(session, "POST", OPENBD_API, data={"isbn": ",".join(chunk)})
        records.update({isbn: _to_book_record(book) for isbn, book in zip(chunk, books) if book})
    return records


def _to_book_record(book: dict) -> BookRecord:
    description = book["onix"]["DescriptiveDetail"]
    title = description.get("TitleDetail", {}).get("TitleElement", {}).get("TitleText", {})
    people = [contributor.get("PersonName", {}) for contributor in description.get("Contributor", [])]
    return BookRecord(
        title=book["summary"].get("title") or "",
        title_reading=title.get("collationkey", ""),
        authors={_plain_person_name(p["content"]): p.get("collationkey", "") for p in people if p.get("content")},
    )


def _plain_person_name(name: str) -> str:
    # library-style names look like "青山, 剛昌, 1963-"
    name = re.sub(r",?\s*\d{4}-(?:\d{4})?\s*$", "", name)
    return re.sub(r"[\s,]+", "" if contains_japanese(name) else " ", name).strip()


def person_key(name: str) -> str:
    """Reduce a person's name to its letters, dropping spaces and birth years."""
    normalized = unicodedata.normalize("NFKC", name).casefold()
    return "".join(c for c in normalized if c.isalpha() or c == "々")
