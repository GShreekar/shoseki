"""Gives every book in a ranking its name, looking up only the ones not seen before."""

import json
import re
from collections.abc import Callable
from datetime import date, timedelta
from functools import cached_property
from pathlib import Path

from ..models import RankedBook, RankingEntry
from . import sources
from .checks import find_name_problem
from .editions import translate_edition
from .memory import KnownName, Memory, load_memory, save_memory
from .people import name_authors, name_publisher
from .restore import is_cut_post, restore_cut_rows
from .romanize import Romanizer
from .sources import BookRecord, SourceUnavailable
from .titles import Series, SeriesNamer, separate_lookalikes, series_key

CORRECTIONS_PATH = Path(__file__).parent / "corrections.json"
UNOFFICIAL_SOURCES = ("official reading", "dictionary reading")
# a series with no English title yet may get one later
RECHECK_AFTER = timedelta(days=30)
CUT_MARK = "…"
UNREADABLE_RE = re.compile(r"[^\u0000-\u024f\u0370-\u03ff\u2000-\u2bff]+")


class BookNamer:
    """Names books from memory first, and from the title services when they are new."""

    def __init__(self, memory_path: Path) -> None:
        self.memory_path = memory_path
        self.memory: Memory = load_memory(memory_path)
        self.corrections: dict[str, dict[str, str]] = json.loads(CORRECTIONS_PATH.read_text(encoding="utf-8"))
        self.records: dict[str, BookRecord] = {}
        self.notify: Callable[[str], None] = lambda message: None
        self._apply_corrections()

    @cached_property
    def romanizer(self) -> Romanizer:
        """The Japanese reader, loaded only when there is something new to read."""
        return Romanizer(self.corrections["phrases"])

    @cached_property
    def series_namer(self) -> SeriesNamer:
        """The title lookups, prepared only when there is something new to look up."""
        return SeriesNamer(self.corrections["titles"], self.romanizer)

    def name_books(self, entries: list[RankingEntry]) -> list[RankedBook]:
        """Name every given row; this always succeeds, even with no connection."""
        for entry in entries:
            if entry.is_cut:
                self._complete_title(entry)
        self._learn_names(entries)
        return [self._to_book(entry) for entry in entries]

    def restore_cut_titles(self, entries: list[RankingEntry]) -> bool:
        """Complete the rows an older post cut short, and tell whether the publishers' records were reachable."""
        if not is_cut_post(entries):
            return True
        is_reachable = self._find_records([entry.isbn for entry in entries])
        known_authors = {known.ja: known.author_ja for known in self.memory.titles.values()}
        for entry in restore_cut_rows(entries, self.records, known_authors):
            entry.is_cut = True
        return is_reachable

    def _complete_title(self, entry: RankingEntry) -> None:
        cut_title = entry.series_ja
        if cut_title not in self.memory.completed and cut_title not in self.corrections["titles"]:
            try:
                full_title = sources.complete_on_mangadex(self.series_namer.session, cut_title)
            except SourceUnavailable:
                return
            if not full_title:
                return
            self.memory.completed[cut_title] = full_title
        entry.series_ja = self.memory.completed.get(cut_title, cut_title)
        entry.is_cut = False

    def _learn_names(self, entries: list[RankingEntry]) -> None:
        new_series = {series_key(e.series_ja): e for e in entries if not e.is_cut and not self._is_settled(e.series_ja)}
        new_authors = {e.author: e for e in entries if e.author and not self._is_settled_author(e.author)}
        if not new_series and not new_authors:
            return
        if new_series:
            books = "1 new book" if len(new_series) == 1 else f"{len(new_series)} new books"
            self.notify(f"Finding names for {books}. Each is looked up only once...")
        has_records = self._find_records([e.isbn for e in [*new_series.values(), *new_authors.values()]])
        self._remember_authors(new_authors, has_records)
        self._remember_titles([
            Series(e.series_ja, e.author, e.volume, self._record(e).title_reading) for e in new_series.values()
        ], has_records)
        try:
            save_memory(self.memory, self.memory_path)
        except OSError:
            return  # a read-only or full disk only means looking the names up again next time

    def _find_records(self, isbns: list[str]) -> bool:
        unknown = sorted(set(isbns) - self.records.keys())
        try:
            self.records.update(sources.find_book_records(sources.new_session(), unknown) if unknown else {})
        except SourceUnavailable:
            return False
        return True

    def _record(self, entry: RankingEntry) -> BookRecord:
        return self.records.get(entry.isbn, BookRecord())

    def _remember_authors(self, new_authors: dict[str, RankingEntry], has_records: bool) -> None:
        readings = {author: self._record(e).author_reading(author) for author, e in new_authors.items()}
        names, has_wikipedia = name_authors(
            readings, self.corrections["authors"], self.romanizer, self.series_namer.session
        )
        checked = _today() if has_records and has_wikipedia else ""
        for author, name in names.items():
            self.memory.authors[author] = KnownName(author, name.text, name.source, checked)

    def _remember_titles(self, series: list[Series], has_records: bool) -> None:
        if not series:
            return
        names = self.series_namer.name_all(series)
        for one in series:
            key, name = series_key(one.title_ja), names[one.title_ja]
            known = self.memory.titles.get(key)
            # a title without an English name is looked up again next time if a service didn't answer
            has_every_answer = has_records and one.title_ja not in self.series_namer.unanswered
            checked = _today() if has_every_answer or name.source not in UNOFFICIAL_SOURCES else ""
            if _is_usable(known) and known.checked and name.source in UNOFFICIAL_SOURCES:
                known.checked = checked or known.checked  # the spelling already shown stays
            else:
                self.memory.titles[key] = KnownName(one.title_ja, name.text, name.source, checked, one.author_ja)
        self._separate_lookalikes()

    def _separate_lookalikes(self) -> None:
        known = self.memory.titles
        # without an author there is no telling whether two titles are the same series
        names = {k.ja: k.as_name() for k in known.values() if k.author_ja}
        series = {k.ja: Series(k.ja, k.author_ja) for k in known.values()}
        for title, name in separate_lookalikes(names, series, self.series_namer).items():
            known[series_key(title)].name = name.text
            known[series_key(title)].source = name.source

    def _is_settled(self, title_ja: str) -> bool:
        known = self.memory.titles.get(series_key(title_ja))
        if not _is_usable(known) or not known.checked:
            return False
        is_due = date.fromisoformat(known.checked) + RECHECK_AFTER < date.today()
        return known.source not in UNOFFICIAL_SOURCES or not is_due

    def _is_settled_author(self, author: str) -> bool:
        known = self.memory.authors.get(author)
        return _is_usable(known) and bool(known.checked)

    def _apply_corrections(self) -> None:
        for title, name in self.corrections["titles"].items():
            known = self.memory.titles.get(series_key(title))
            author_ja = known.author_ja if known else ""
            self.memory.titles[series_key(title)] = KnownName(title, name, "correction", _today(), author_ja)
        for author, name in self.corrections["authors"].items():
            self.memory.authors[author] = KnownName(author, name, "correction", _today())

    def _to_book(self, entry: RankingEntry) -> RankedBook:
        return RankedBook(
            rank=entry.rank, title=self._title(entry), volume=entry.volume,
            edition=_readable(translate_edition(entry.edition)) if entry.edition else None,
            author=_readable(self.memory.authors[entry.author].name) if entry.author else "",
            publisher=self._publisher(entry.publisher), release_date=entry.release_date,
            isbn=entry.isbn, series_ja=entry.series_ja,
        )

    def _title(self, entry: RankingEntry) -> str:
        if entry.is_cut:
            return _readable(self.romanizer.title(entry.series_ja).text) + CUT_MARK
        return _readable(self.memory.titles[series_key(entry.series_ja)].name) or f"Untitled ({entry.isbn})"

    def _publisher(self, publisher_ja: str) -> str:
        known = self.corrections["publishers"].get(publisher_ja)
        return known or _readable(name_publisher(publisher_ja, {}, self.romanizer).text)


def _is_usable(known: KnownName | None) -> bool:
    return known is not None and find_name_problem(known.name) is None


def _readable(name: str) -> str:
    # the last safeguard: a character nothing could read is left out rather than shown in Japanese
    return " ".join(UNREADABLE_RE.sub(" ", name).split()) if find_name_problem(name) else name


def _today() -> str:
    return date.today().isoformat()
