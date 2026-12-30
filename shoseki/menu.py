"""The arrow-key menu shown by plain `shoseki`."""

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import questionary
from questionary import Choice
from rich.console import Console

from . import config, output
from .catalog import Catalog, RankingUnavailable
from .models import RankedBook, Ranking, RankingSummary
from .output import PERIOD_NAMES
from .sales import add_sales_estimates
from .search import search_books

ROW_CHOICES = [10, 25, 50, 100, 250, 500]
SAVE_FORMATS = {"csv": "Spreadsheet (CSV)", "txt": "Text table", "json": "JSON"}
BACK = "__back__"


class Menu:
    """Walks the user through every feature with the arrow keys."""

    def __init__(self, catalog: Catalog, console: Console) -> None:
        self.catalog = catalog
        self.console = console
        self.settings = config.load_settings(config.SETTINGS_PATH)
        self.last_shown: tuple[Ranking, list[RankedBook]] | None = None

    def run(self) -> None:
        """Show the menu until the user quits."""
        while True:
            action = _choose("What would you like to see?", self._main_choices())
            if action is None or action == "quit":
                return
            self.console.print()
            try:
                self._actions()[action]()
            except RankingUnavailable as error:
                self.console.print(str(error), style="yellow", highlight=False)
            self.console.print()

    def _main_choices(self) -> list[Choice]:
        rows = self.settings.rows
        choices = [Choice(f"Latest daily top {rows}", value="daily")]
        choices += [Choice(f"{PERIOD_NAMES[p]} top {rows}", value=p) for p in PERIOD_NAMES if p != "daily"]
        choices += [
            Choice("Search for a manga", value="search"),
            Choice("Browse older rankings", value="browse"),
        ]
        if self.last_shown:
            choices.append(Choice("Save the last ranking to a file", value="save"))
        return [*choices, Choice("Settings", value="settings"), Choice("Quit", value="quit")]

    def _actions(self) -> dict[str, Callable[[], None]]:
        actions: dict[str, Callable[[], None]] = {
            "search": self._search, "browse": self._browse, "save": self._save, "settings": self._change_settings,
        }
        for period in PERIOD_NAMES:
            actions[period] = lambda period=period: self._show(self._load_latest(period, self.settings.rows))
        return actions

    def _load_latest(self, period: str, rows: int | None = None) -> Ranking:
        with self._loading():
            return self.catalog.load_latest(period, rows)

    @contextmanager
    def _loading(self) -> Iterator[None]:
        with self.console.status("Loading...") as status:
            self.catalog.namer.notify = status.update
            yield

    def _show(self, ranking: Ranking, books: list[RankedBook] | None = None) -> None:
        chosen = ranking.books if books is None else books
        add_sales_estimates(chosen, ranking.checkpoints, self.settings.extrapolate)
        output.print_table(self.console, ranking, chosen, self.settings.detailed)
        self.last_shown = (ranking, chosen)

    def _search(self) -> None:
        query = questionary.text("Title to look for:").ask(kbi_msg="")
        if not query or not query.strip():
            return
        period = _choose("In which ranking?", [Choice(f"Latest {p}", value=p) for p in PERIOD_NAMES], can_go_back=True)
        if period is None:
            return
        ranking = self._load_latest(period)
        matches = search_books(ranking.books, query)
        if matches:
            self._show(ranking, matches)
        else:
            self.console.print(f'Nothing like "{query}" is in this ranking.', style="yellow", markup=False)

    def _browse(self) -> None:
        periods = [Choice(label, value=period) for period, label in PERIOD_NAMES.items()]
        period = _choose("Which kind of ranking?", periods, can_go_back=True)
        if period is None:
            return
        with self._loading():
            by_year = _group_by_year(self.catalog.summaries(period, has_older=True))
        if not by_year:
            raise RankingUnavailable(f"No {period} rankings are available right now.")
        year = next(iter(by_year))
        if len(by_year) > 1:
            year = _choose("Which year?", [Choice(year, value=year) for year in by_year], can_go_back=True)
        if year is None:
            return
        rankings = [Choice(summary.dates, value=summary) for summary in by_year[year]]
        summary = _choose("Which ranking?", rankings, can_go_back=True)
        if summary is not None:
            with self._loading():
                ranking = self.catalog.load(summary, self.settings.rows)
            self._show(ranking)

    def _save(self) -> None:
        ranking, books = self.last_shown
        formats = [Choice(label, value=extension) for extension, label in SAVE_FORMATS.items()]
        extension = _choose("Save as?", formats, can_go_back=True)
        if extension is None:
            return
        contents = {
            # the marker makes spreadsheet programs read accented letters correctly
            "csv": lambda: "\ufeff" + output.to_csv(books),
            "json": lambda: output.to_json(ranking, books),
            "txt": lambda: output.to_text_table(ranking, books, self.settings.detailed),
        }
        path = _unused_path(ranking, extension)
        try:
            path.write_text(contents[extension](), encoding="utf-8", newline="")
        except OSError as error:
            self.console.print(f"Couldn't save the file: {error.strerror}.", style="yellow", markup=False)
            return
        self.console.print(f"Saved to {path.resolve()}", markup=False, highlight=False, soft_wrap=True)

    def _change_settings(self) -> None:
        while True:
            settings = self.settings
            choices = [
                Choice(f"Rows to show: {settings.rows}", value="rows"),
                Choice(f"Author, publisher and release date: {_on_or_off(settings.detailed)}", value="detailed"),
                Choice(f"Rough sales guesses for the top ranks: {_on_or_off(settings.extrapolate)}", value="extrapolate"),
            ]
            setting = _choose("Settings (Enter to change)", choices, can_go_back=True)
            if setting is None:
                return
            if setting == "rows":
                rows = _choose("How many rows?", [Choice(str(count), value=count) for count in ROW_CHOICES])
                settings.rows = rows or settings.rows
            else:
                setattr(settings, setting, not getattr(settings, setting))
            try:
                config.save_settings(settings, config.SETTINGS_PATH)
            except OSError as error:
                self.console.print(f"Settings apply until you quit: {error.strerror}.", style="yellow", markup=False)


def _choose(question: str, choices: list[Choice], can_go_back: bool = False) -> object | None:
    options = [*choices, Choice("Back", value=BACK)] if can_go_back else choices
    # Ctrl+C answers None, the same as going back
    answer = questionary.select(question, choices=options, instruction="(arrow keys, Enter)").ask(kbi_msg="")
    return None if answer == BACK else answer


def _group_by_year(summaries: list[RankingSummary]) -> dict[str, list[RankingSummary]]:
    by_year: dict[str, list[RankingSummary]] = {}
    for summary in summaries:
        by_year.setdefault(re.findall(r"\d{4}", summary.dates)[-1], []).append(summary)
    return by_year


def _unused_path(ranking: Ranking, extension: str) -> Path:
    dates = re.sub(r"[^a-z0-9]+", "-", ranking.dates.lower())
    stem = f"shoseki-{ranking.period}-{dates}"
    path = Path(f"{stem}.{extension}")
    copy = 2
    while path.exists():
        path = Path(f"{stem}-{copy}.{extension}")
        copy += 1
    return path


def _on_or_off(is_on: bool) -> str:
    return "on" if is_on else "off"
