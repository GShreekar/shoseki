"""Finds the name each manga series should be shown under."""

import re
import time
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from . import sources
from .checks import find_name_problem
from .matching import (
    MACRON_RE,
    base_title,
    clean_english_title,
    contains_japanese,
    exact_keys,
    is_spinoff,
    title_key,
)
from .romanize import Romanizer, strip_volume_reading
from .sources import SourceUnavailable, TitleMatch, person_key

SPINOFF_TERMS: dict[str, str] = {
    "キャラクターリミックス": "Character Remix",
    "リミックス": "Remix",
    "公式アンソロジー": "Official Anthology",
    "公式アンソロジーコミック": "Official Anthology Comic",
    "アンソロジー": "Anthology",
    "アンソロジーコミック": "Anthology Comic",
    "公式ファンブック": "Official Fan Book",
    "公式ガイドブック": "Official Guidebook",
    "キャラクターブック": "Character Book",
    "公式キャラクターブック": "Official Character Book",
    "エピローグ": "Epilogue",
    "短編集": "Short Stories",
    "外伝": "Side Story",
    "スピンオフ": "Spin-Off",
    "特別編": "Special Edition",
    "番外編": "Extra Edition",
    "総集編": "Omnibus Edition",
}
# Japanese grammar words that give away a romanized title listed as English
PARTICLES = {"no", "wa", "ga", "wo", "ni", "de", "hen"}
MIN_ROMAJI_LIKENESS = 0.7


@dataclass
class Series:
    """One series as it appears in a ranking row."""

    title_ja: str
    author_ja: str = ""
    volume: str | None = None
    reading: str = ""


@dataclass
class Name:
    """The name chosen for a series or person, and where it came from."""

    text: str
    source: str


class SeriesNamer:
    """Names series from the most trustworthy source that knows them."""

    def __init__(self, corrections: dict[str, str], romanizer: Romanizer) -> None:
        self.corrections = {series_key(title): name for title, name in corrections.items()}
        self.romanizer = romanizer
        self.session = sources.new_session()
        # titles some service gave no answer for, so they are worth asking about again
        self.unanswered: set[str] = set()
        self._is_wikipedia_down = False

    def name_all(self, series: list[Series]) -> dict[str, Name]:
        """Name every series: its English title if there is one, otherwise its title in English letters."""
        self.unanswered.clear()
        self._is_wikipedia_down = False
        titles = [s.title_ja for s in series]
        names = {t: Name(self.corrections[series_key(t)], "correction") for t in titles if series_key(t) in self.corrections}

        def pending() -> list[str]:
            return [title for title in titles if title not in names]

        # long-vowel marks mean the article itself is filed under a romanized title
        wikipedia = {t: name for t, name in self._from_wikipedia(pending()).items() if not MACRON_RE.search(name)}
        self._accept(names, wikipedia, "Wikipedia")
        mangadex = self._from_mangadex(pending())
        self._accept(names, _drop_mislabeled(mangadex, self.romanizer), "MangaDex")
        # AniList allows only 30 lookups a minute, so it gets just what MangaDex can't answer
        anilist = self._from_anilist(pending(), {s.title_ja: s.author_ja for s in series})
        self._accept(names, _drop_mislabeled(anilist, self.romanizer), "AniList")
        self._accept(names, {t: self._compose_spinoff_title(t) for t in pending()}, "spin-off")
        names.update({t: Name(clean_english_title(_normalize(t)), "original") for t in pending() if not contains_japanese(_normalize(t))})
        by_title = {s.title_ja: s for s in series}
        names.update({title: self.romanize(by_title[title]) for title in pending()})
        return names

    def romanize(self, series: Series) -> Name:
        """Write a title in English letters."""
        romanized = self.romanizer.title(series.title_ja, strip_volume_reading(series.reading, series.volume))
        return Name(
            clean_english_title(romanized.text, trim_subtitle=not is_spinoff(series.title_ja)),
            "official reading" if romanized.is_confirmed else "dictionary reading",
        )

    def _accept(self, names: dict[str, Name], found: dict[str, str | None], source: str) -> None:
        for title, text in found.items():
            # the subtitle is what tells a spin-off from its parent series
            cleaned = clean_english_title(text, trim_subtitle=not is_spinoff(title)) if text else ""
            if cleaned and not find_name_problem(cleaned):
                names[title] = Name(cleaned, source)

    def _from_wikipedia(self, titles: list[str]) -> dict[str, str]:
        results: dict[str, str] = {}
        for list_pages in (sources.likely_wikipedia_pages, sources.alternate_wikipedia_pages):
            pages_by_title = {t: list_pages(t) for t in titles if t not in results}
            found = self._fetch_wikipedia_pages(pages_by_title)
            for title, pages in pages_by_title.items():
                for final_page, english in (found[page] for page in pages if page in found):
                    if sources.is_same_work(title, final_page):
                        results[title] = english
                        break
        return results

    def _fetch_wikipedia_pages(self, pages_by_title: dict[str, list[str]]) -> dict[str, tuple[str, str]]:
        found: dict[str, tuple[str, str]] = {}
        if self._is_wikipedia_down:
            self.unanswered.update(pages_by_title)
            return found
        pages = list(dict.fromkeys(page for names in pages_by_title.values() for page in names))
        try:
            for start in range(0, len(pages), sources.WIKIPEDIA_BATCH_SIZE):
                if start:
                    time.sleep(sources.WIKIPEDIA_BATCH_DELAY)
                found.update(sources.find_on_wikipedia(self.session, pages[start : start + sources.WIKIPEDIA_BATCH_SIZE]))
        except SourceUnavailable:
            self._is_wikipedia_down = True
            self.unanswered.update(pages_by_title)
        return found

    def _from_mangadex(self, titles: list[str]) -> dict[str, TitleMatch]:
        matches, lost = sources.find_all_on_mangadex(self.session, titles)
        self.unanswered |= lost
        return matches

    def _from_anilist(self, titles: list[str], authors: dict[str, str]) -> dict[str, TitleMatch]:
        matches: dict[str, TitleMatch] = {}
        for start in range(0, len(titles), sources.ANILIST_BATCH_SIZE):
            batch = titles[start : start + sources.ANILIST_BATCH_SIZE]
            try:
                matches.update(sources.find_on_anilist(self.session, batch, authors))
            except SourceUnavailable:
                self.unanswered.update(titles[start:])
                break
        return matches

    def _compose_spinoff_title(self, title: str) -> str | None:
        # e.g. "<series>　公式アンソロジー" -> "<Series>: Official Anthology"
        parent, tail = _split_spinoff(title)
        words = [SPINOFF_TERMS.get(w) or _latin_title(w) for w in re.split(r"[　・！]+", tail) if w]
        if not words or not all(words):
            return None
        parent_en = self.corrections.get(series_key(parent)) or self._from_wikipedia([parent]).get(parent)
        if not parent_en and (match := self._from_mangadex([parent]).get(parent)):
            parent_en = _drop_mislabeled({parent: match}, self.romanizer).get(parent)
        return f"{clean_english_title(parent_en)}: {' '.join(words)}" if parent_en else None


def series_key(title: str) -> str:
    """Reduce a title to a form that survives differences in spacing and character width."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", title))


def separate_lookalikes(names: dict[str, Name], series: dict[str, Series], namer: SeriesNamer) -> dict[str, Name]:
    """Rename series that share an English name with a different series."""
    owners: dict[str, str] = {}
    renamed: dict[str, Name] = {}
    for title, name in names.items():
        owner = owners.setdefault(name.text.casefold(), title)
        if owner == title or _is_same_series(series[owner], series[title], name.text):
            continue
        # the longer title is the offshoot, so it gives up the shared name
        offshoot = title if len(title) >= len(owner) else owner
        if names[offshoot].source != "correction":
            renamed[offshoot] = namer.romanize(series[offshoot])
    return renamed


def _is_same_series(one: Series, other: Series, shared_name: str) -> bool:
    if exact_keys(one.title_ja) & exact_keys(other.title_ja):
        return True
    if not _is_same_author(one.author_ja, other.author_ja):
        return False
    shorter, longer = sorted((base_title(one.title_ja), base_title(other.title_ja)), key=len)
    # one spelling can add the title in English, e.g. "銀の匙" and "銀の匙　Ｓｉｌｖｅｒ　Ｓｐｏｏｎ"
    extra = longer.removeprefix(shorter)
    return title_key(shorter) == title_key(longer) or extra != longer and title_key(extra) == title_key(shared_name)


def _is_same_author(one: str, other: str) -> bool:
    # older posts sometimes name only the first of several authors
    first, second = person_key(one), person_key(other)
    return first == second or bool(first and second) and (first in second or second in first)


def _drop_mislabeled(matches: dict[str, TitleMatch], romanizer: Romanizer) -> dict[str, str | None]:
    # databases sometimes list a romanized title as the English one
    return {
        title: match.english
        for title, match in matches.items()
        if match.english and not _looks_romanized(match.english, title, romanizer)
    }


def _looks_romanized(name: str, title_ja: str, romanizer: Romanizer) -> bool:
    if not PARTICLES & set(re.findall(r"\w+", name.casefold())):
        return False
    romaji = romanizer.title(title_ja).text
    likeness = SequenceMatcher(None, title_key(name), title_key(romaji), autojunk=False).ratio()
    return likeness >= MIN_ROMAJI_LIKENESS


def _split_spinoff(title: str) -> tuple[str, str]:
    parent, separator, tail = title.partition("　")
    if separator:
        return parent, tail
    # the suffix is sometimes stuck to the name, e.g. "メダリスト公式ファンブック"
    term = max((t for t in SPINOFF_TERMS if title.endswith(t)), key=len, default="")
    return (title.removesuffix(term), term) if term else (title, "")


def _normalize(title: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", title)).strip()


def _latin_title(title: str) -> str | None:
    return None if contains_japanese(title) else unicodedata.normalize("NFKC", title)
