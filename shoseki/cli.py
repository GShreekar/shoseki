import argparse
import csv
import io
import json
import sys

from . import parser as post_parser
from . import scraper, titles
from .models import RankingEntry, RankingPost
from .sales import SalesEstimator

PERIODS = ["daily", "weekly", "monthly", "half-yearly", "yearly"]
CSV_FIELDS = [
    "rank", "title_en", "title_ja", "volume", "author",
    "publisher", "release_date", "isbn", "estimated_sales",
]


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shoseki",
        description="Fetch manga sales rankings from shosekiranking.blog.fc2.com",
        epilog=(
            "examples:\n"
            "  shoseki --period weekly --top 10\n"
            "  shoseki --period yearly --top 20 --format json -o yearly.json\n"
            "  shoseki --period monthly --list --count 12\n"
            "  shoseki --period daily --entry-id 5827 --top 5\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--period", "-p", choices=PERIODS, required=True, help="ranking period")
    parser.add_argument("--top", "-n", type=int, default=10, help="number of entries to show (default 10)")
    parser.add_argument("--entry-id", type=int, help="fetch a specific post by its blog entry id, instead of the latest")
    parser.add_argument("--list", action="store_true", help="list recent posts for the period instead of showing a ranking")
    parser.add_argument("--count", type=int, default=10, help="how many posts to list with --list (default 10)")
    parser.add_argument("--no-english", action="store_true", help="skip English title lookups (faster)")
    parser.add_argument("--format", "-f", choices=["table", "json", "csv"], default="table")
    parser.add_argument("--output", "-o", help="write output to a file instead of stdout")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    if args.list:
        _cmd_list(args)
    else:
        _cmd_rank(args)


def _cmd_list(args: argparse.Namespace) -> None:
    posts = scraper.list_posts(args.period, limit=args.count)
    if not posts:
        print(f"No posts found for period '{args.period}'", file=sys.stderr)
        sys.exit(1)
    for entry_id, title in posts:
        print(f"{entry_id}\t{title}")


def _cmd_rank(args: argparse.Namespace) -> None:
    entry_id = args.entry_id or _latest_entry_id(args.period)
    html, url = scraper.fetch_entry_html(entry_id)
    post = post_parser.parse_entry(html, entry_id, url, args.period)

    estimator = SalesEstimator(post.checkpoints)
    resolver = None if args.no_english else titles.TitleResolver()

    entries = post.entries[: args.top]
    for entry in entries:
        entry.estimated_sales = estimator.estimate(entry.rank)
        if resolver:
            entry.title_en = resolver.resolve(entry.series_ja)

    if resolver:
        resolver.save()

    _render(args, post, entries)


def _latest_entry_id(period: str) -> int:
    posts = scraper.list_posts(period, limit=1)
    if not posts:
        print(f"No posts found for period '{period}'", file=sys.stderr)
        sys.exit(1)
    return posts[0][0]


def _render(args: argparse.Namespace, post: RankingPost, entries: list[RankingEntry]) -> None:
    if args.format == "json":
        _render_json(args, post, entries)
    elif args.format == "csv":
        _render_csv(args, entries)
    else:
        _render_table(post, entries)


def _render_json(args: argparse.Namespace, post: RankingPost, entries: list[RankingEntry]) -> None:
    data = {
        "period": post.period,
        "label": post.label,
        "url": post.url,
        "entries": [e.to_dict() for e in entries],
    }
    _write_output(args, json.dumps(data, ensure_ascii=False, indent=2))


def _render_csv(args: argparse.Namespace, entries: list[RankingEntry]) -> None:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for entry in entries:
        row = entry.to_dict()
        writer.writerow({field: row[field] for field in CSV_FIELDS})
    _write_output(args, buf.getvalue())


def _render_table(post: RankingPost, entries: list[RankingEntry]) -> None:
    from rich.console import Console
    from rich.table import Table

    console = Console()
    console.print(f"[bold]{post.label}[/bold]")
    console.print(post.url, style="dim")

    table = Table(show_lines=False)
    table.add_column("#", justify="right")
    table.add_column("Title (EN)")
    table.add_column("Title (JA)")
    table.add_column("Vol", justify="right")
    table.add_column("Author")
    table.add_column("Publisher")
    table.add_column("Released")
    table.add_column("Est. sales", justify="right")

    for e in entries:
        sales_str = f"{e.estimated_sales:,}" if e.estimated_sales is not None else "—"
        table.add_row(
            str(e.rank), e.title_en or "—", e.series_ja, e.volume or "—",
            e.author, e.publisher, e.release_date, sales_str,
        )
    console.print(table)

    if post.checkpoints:
        console.print(
            "Est. sales are interpolated from this post's own published rank guide; "
            "ranks above the guide's lowest checkpoint are not disclosed by the source.",
            style="dim",
        )


def _write_output(args: argparse.Namespace, text: str) -> None:
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)


if __name__ == "__main__":
    main()
