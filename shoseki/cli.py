"""The `shoseki` command."""

import argparse
import sys
from importlib.metadata import version

from rich.console import Console

from . import output
from .catalog import Catalog, RankingUnavailable
from .menu import Menu
from .models import RankedBook, Ranking
from .sales import add_sales_estimates
from .search import search_books

PERIODS = list(output.PERIOD_NAMES)
DEFAULT_ROWS = 50
EXAMPLES = """\
Run plain `shoseki` for a menu. The options below are for scripts.

examples:
  shoseki --period weekly --top 10
  shoseki --period yearly --format csv -o yearly.csv
  shoseki --period weekly --search "my hero"
  shoseki --period monthly --list
"""


def main(argv: list[str] | None = None) -> None:
    """Show the menu, or run the command given by the options."""
    arguments = sys.argv[1:] if argv is None else argv
    catalog = Catalog()
    try:
        if not arguments and sys.stdin.isatty() and sys.stdout.isatty():
            Menu(catalog, Console()).run()
            return
        _run_command(build_arg_parser().parse_args(arguments), catalog)
    except RankingUnavailable as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        # the reader, such as `head`, has seen enough
        sys.stderr.close()


def build_arg_parser() -> argparse.ArgumentParser:
    """Describe every command-line option."""
    parser = argparse.ArgumentParser(
        prog="shoseki", description="Japanese manga sales rankings, in English.",
        epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--period", "-p", choices=PERIODS, default="daily", help="kind of ranking (default: daily)")
    parser.add_argument("--top", "-n", type=_positive_int, help=f"number of books to show (default: {DEFAULT_ROWS})")
    parser.add_argument("--search", "-s", metavar="TITLE", help="show only books with a similar title")
    parser.add_argument("--min-score", type=int, default=70, help="how close a search match must be, 0-100 (default: 70)")
    parser.add_argument("--list", action="store_true", help="list the available rankings and their ids")
    parser.add_argument("--count", type=_positive_int, default=10, help="how many rankings to list (default: 10)")
    parser.add_argument("--entry-id", type=int, metavar="ID", help="show an older ranking, by its id from --list")
    parser.add_argument("--detailed", "-d", action="store_true", help="add author, publisher and release date")
    parser.add_argument("--extrapolate", "-e", action="store_true", help="guess sales for the top ranks too")
    parser.add_argument("--format", "-f", choices=["table", "json", "csv"], default="table")
    parser.add_argument("--output", "-o", metavar="FILE", help="write to a file instead of the screen")
    parser.add_argument("--version", action="version", version=f"shoseki {version('shoseki')}")
    return parser


def _positive_int(text: str) -> int:
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _run_command(args: argparse.Namespace, catalog: Catalog) -> None:
    if args.list:
        recent = catalog.summaries(args.period)
        summaries = recent if len(recent) >= args.count else catalog.summaries(args.period, has_older=True)
        for summary in summaries[: args.count]:
            print(f"{summary.entry_id}\t{summary.dates}")
        return
    # progress goes to stderr, so that it never ends up in a saved or piped ranking
    with Console(stderr=True).status("Loading...") as status:
        catalog.namer.notify = status.update
        ranking = _load(args, catalog)
    books = _choose_books(args, ranking)
    add_sales_estimates(books, ranking.checkpoints, args.extrapolate)
    _write(args, ranking, books)


def _load(args: argparse.Namespace, catalog: Catalog) -> Ranking:
    # a search has to know the name of every book, not just the first rows
    rows = None if args.search else args.top or DEFAULT_ROWS
    if args.entry_id:
        return catalog.load(catalog.find(args.entry_id), rows)
    return catalog.load_latest(args.period, rows)


def _choose_books(args: argparse.Namespace, ranking: Ranking) -> list[RankedBook]:
    if not args.search:
        return ranking.books
    matches = search_books(ranking.books, args.search, args.min_score)
    if not matches:
        raise RankingUnavailable(f'Nothing like "{args.search}" is in this ranking.')
    return matches[: args.top]


def _write(args: argparse.Namespace, ranking: Ranking, books: list[RankedBook]) -> None:
    if args.format == "table" and not args.output:
        output.print_table(Console(), ranking, books, args.detailed)
        return
    if args.format == "json":
        text = output.to_json(ranking, books)
    elif args.format == "csv":
        text = output.to_csv(books)
    else:
        text = output.to_text_table(ranking, books, args.detailed)
    if not args.output:
        sys.stdout.write(text)
        return
    try:
        # newline="" keeps the CSV line endings intact
        with open(args.output, "w", encoding="utf-8", newline="") as file:
            file.write(text)
    except OSError as error:
        sys.exit(f"Couldn't write {args.output}: {error.strerror}.")


if __name__ == "__main__":
    main()
