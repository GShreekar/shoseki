"""Writes rankings as tables, CSV or JSON."""

import csv
import io
import json

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .models import RankedBook, Ranking

FIELDS = [
    "rank", "title", "volume", "edition", "author", "publisher", "release_date", "isbn",
    "estimated_sales", "is_extrapolated", "match_score",
]
PERIOD_NAMES = {
    "daily": "Daily", "weekly": "Weekly", "monthly": "Monthly", "half-yearly": "Half-yearly", "yearly": "Yearly",
}
FILE_TABLE_WIDTH = 160
MISSING = "—"


def describe(ranking: Ranking) -> str:
    """Name a ranking in one line."""
    return f"{PERIOD_NAMES[ranking.period]} manga ranking: {ranking.dates}"


def to_json(ranking: Ranking, books: list[RankedBook]) -> str:
    """Write the chosen books as JSON."""
    content = {
        "period": ranking.period, "dates": ranking.dates, "url": ranking.url,
        "books": [_to_record(book) for book in books],
    }
    return json.dumps(content, ensure_ascii=False, indent=2) + "\n"


def to_csv(books: list[RankedBook]) -> str:
    """Write the chosen books as CSV."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(_to_record(book) for book in books)
    return buffer.getvalue()


def to_text_table(ranking: Ranking, books: list[RankedBook], detailed: bool) -> str:
    """Draw the table as plain text, for saving to a file."""
    buffer = io.StringIO()
    print_table(Console(file=buffer, width=FILE_TABLE_WIDTH), ranking, books, detailed)
    return buffer.getvalue()


def print_table(console: Console, ranking: Ranking, books: list[RankedBook], detailed: bool) -> None:
    """Draw the chosen books as a table."""
    # daily posts never publish a sales guide, so the column would hold nothing
    has_sales = bool(ranking.checkpoints)
    has_scores = any(book.match_score is not None for book in books)

    table = Table()
    table.add_column("#", justify="right", no_wrap=True)
    # fold rather than cut long words, so no title is ever shown incomplete
    table.add_column("Title", style="cyan", overflow="fold")
    table.add_column("Vol", justify="right", no_wrap=True)
    if detailed:
        table.add_column("Author", overflow="fold")
        table.add_column("Publisher", overflow="fold")
        table.add_column("Released", justify="center", no_wrap=True)
    if has_sales:
        table.add_column("Est. sales", justify="right", no_wrap=True)
    if has_scores:
        table.add_column("Match", justify="right", no_wrap=True)

    for book in books:
        # escaped because rich would swallow "[...]" as formatting
        cells = [str(book.rank), escape(book.full_title), book.volume or MISSING]
        if detailed:
            cells += [escape(book.author) or MISSING, escape(book.publisher), book.release_date or MISSING]
        if has_sales:
            cells.append(_format_sales(book))
        if has_scores:
            cells.append(f"{book.match_score}%")
        table.add_row(*cells)

    console.print(escape(describe(ranking)), style="bold", highlight=False)
    console.print(ranking.url, style="dim")
    console.print(table)
    if has_sales:
        console.print(_explain_sales(ranking, books), style="dim", highlight=False)


def _to_record(book: RankedBook) -> dict[str, str | int | bool | None]:
    return {field: getattr(book, field) for field in FIELDS}


def _format_sales(book: RankedBook) -> str:
    if book.estimated_sales is None:
        return MISSING
    return f"~{book.estimated_sales:,}*" if book.is_extrapolated else f"{book.estimated_sales:,}"


def _explain_sales(ranking: Ranking, books: list[RankedBook]) -> str:
    first_rank = ranking.checkpoints[0][0]
    note = f"Sales are estimates; the blog publishes none above rank {first_rank}."
    if any(book.is_extrapolated for book in books):
        note += " Figures marked ~* are a rougher guess."
    return note
