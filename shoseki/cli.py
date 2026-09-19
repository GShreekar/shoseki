import argparse
import csv
import io
import json
import sys

import requests

from . import parser as post_parser
from . import scraper, titles, wizard
from .models import RankingEntry, RankingPost
from .sales import SalesEstimator
from .search import search_entries

PERIODS = ["daily", "weekly", "monthly", "half-yearly", "yearly"]
CSV_FIELDS = [
    "rank", "title_en", "title_ja", "volume", "edition", "author",
    "publisher", "release_date", "isbn", "estimated_sales", "is_extrapolated",
    "match_score",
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
            "  shoseki --period weekly --search \"my hero\"\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--period", "-p", choices=PERIODS, required=True, help="ranking period")
    parser.add_argument("--top", "-n", type=int, default=10, help="number of entries to show (default 10)")
    parser.add_argument("--entry-id", type=int, help="fetch a specific post by its blog entry id, instead of the latest")
    parser.add_argument("--list", action="store_true", help="list recent posts for the period instead of showing a ranking")
    parser.add_argument("--count", type=int, default=10, help="how many posts to list with --list (default 10)")
    parser.add_argument("--search", "-s", help="fuzzy-search all 500 entries by title (English or Japanese) instead of taking the top N by rank; --top then caps the number of results shown")
    parser.add_argument("--min-score", type=int, default=60, help="minimum fuzzy match score 0-100 to include in --search results (default 60)")
    parser.add_argument("--no-english", action="store_true", help="skip English title lookups (faster)")
    parser.add_argument("--extrapolate", "-e", action="store_true", help="extrapolate sales for ranks above first checkpoint (e.g. ranks 1–29)")
    parser.add_argument("--detailed", "-d", action="store_true", help="show detailed columns (Author, Publisher, Released) in table output")
    parser.add_argument("--format", "-f", choices=["table", "json", "csv"], default="table")
    parser.add_argument("--output", "-o", help="write output to a file instead of stdout")
    return parser


def main(argv: list[str] | None = None) -> None:
    raw_argv = sys.argv[1:] if argv is None else argv
    if not raw_argv:
        # bare `shoseki` with no flags at all - walk the user through an
        # interactive wizard instead of failing on the required --period
        wizard_argv = wizard.run()
        if wizard_argv is None:
            print("Cancelled.")
            return
        raw_argv = wizard_argv

    args = build_arg_parser().parse_args(raw_argv)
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
    try:
        html, url = scraper.fetch_entry_html(entry_id)
        post = post_parser.parse_entry(html, entry_id, url, args.period)
    except requests.RequestException as exc:
        print(f"Could not fetch entry {entry_id}: {exc}", file=sys.stderr)
        sys.exit(1)
    except ValueError as exc:
        print(f"Could not parse entry {entry_id}: {exc}", file=sys.stderr)
        sys.exit(1)

    estimator = SalesEstimator(post.checkpoints)
    resolver = None if args.no_english else titles.TitleResolver()

    if args.search:
        entries = _search_rank(args, post, estimator, resolver)
    else:
        entries = post.entries[: args.top]
        for entry in entries:
            entry.estimated_sales, entry.is_extrapolated = estimator.estimate_with_meta(
                entry.rank, extrapolate=args.extrapolate
            )
        if resolver:
            resolver.resolve_entries(entries)

    if resolver:
        resolver.save()

    post.label_en = titles.translate_post_title(post.label, resolver)

    _render(args, post, entries)


def _search_rank(
    args: argparse.Namespace, post: RankingPost, estimator: SalesEstimator, resolver: titles.TitleResolver | None
) -> list[RankingEntry]:
    # a search can match anything in the ranking, so every entry needs its
    # sales estimate and (unless skipped) its English title before scoring
    for entry in post.entries:
        entry.estimated_sales, entry.is_extrapolated = estimator.estimate_with_meta(
            entry.rank, extrapolate=args.extrapolate
        )

    if resolver:
        # a full 500-entry resolve with the slow per-title fallback chain
        # (MangaDex/AniList/translation) can take minutes, so the initial
        # scan only uses the fast tier (cache + known titles + a batched
        # Wikipedia lookup) - entries without a Wikipedia article are left
        # without an English title and can only be found by a Japanese query
        print(f"Resolving English titles for all {len(post.entries)} entries to search...", file=sys.stderr)
        resolver.resolve_entries(post.entries, slow_fallback=False)

    matches = search_entries(post.entries, args.search, min_score=args.min_score)
    if not matches:
        print(f"No matches for '{args.search}' (try --min-score lower than {args.min_score})", file=sys.stderr)
        sys.exit(1)
    results = matches[: args.top]

    if resolver:
        # polish only the handful of results actually shown with the full,
        # slower resolution chain in case the fast pass missed their title
        still_unresolved = [e for e in results if not e.title_en]
        if still_unresolved:
            resolver.resolve_entries(still_unresolved, slow_fallback=True)

    return results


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
        _render_table(post, entries, detailed=args.detailed, show_score=bool(args.search))


def _render_json(args: argparse.Namespace, post: RankingPost, entries: list[RankingEntry]) -> None:
    data = {
        "period": post.period,
        "label": post.label,
        "label_en": post.label_en or post.label,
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
        writer.writerow({field: row.get(field) for field in CSV_FIELDS})
    _write_output(args, buf.getvalue())


def _render_table(
    post: RankingPost, entries: list[RankingEntry], detailed: bool = False, show_score: bool = False
) -> None:
    from rich.console import Console
    from rich.table import Table

    console = Console()
    title_text = post.label_en or post.label
    console.print(f"[bold]{title_text}[/bold]")
    console.print(post.url, style="dim")

    # the source never publishes a sales guide for daily posts, so every
    # estimate would just be a dash - drop the column entirely instead
    show_sales = bool(post.checkpoints)

    table = Table(show_lines=False)
    table.add_column("#", justify="right", no_wrap=True)
    table.add_column("Title", style="cyan")
    table.add_column("Vol", justify="right", no_wrap=True)

    if detailed:
        table.add_column("Author")
        table.add_column("Publisher")
        table.add_column("Released", justify="center", no_wrap=True)

    if show_sales:
        table.add_column("Est. sales", justify="right", no_wrap=True)
    if show_score:
        table.add_column("Match", justify="right", no_wrap=True)

    for e in entries:
        # fall back to the Japanese title if no English title was found,
        # since there's no separate Japanese column to show it in otherwise
        title_display = e.title_en or e.series_ja
        if e.edition:
            title_display = f"{title_display} [{e.edition}]"

        if detailed:
            row_data = (
                str(e.rank),
                title_display,
                e.volume or "—",
                e.author,
                e.publisher,
                e.release_date,
            )
        else:
            row_data = (
                str(e.rank),
                title_display,
                e.volume or "—",
            )

        if show_sales:
            if e.estimated_sales is not None:
                sales_str = f"~{e.estimated_sales:,}*" if e.is_extrapolated else f"{e.estimated_sales:,}"
            else:
                sales_str = "—"
            row_data += (sales_str,)

        if show_score:
            row_data += (f"{e.match_score}%" if e.match_score is not None else "—",)

        table.add_row(*row_data)

    console.print(table)

    if post.checkpoints:
        min_cp_rank = post.checkpoints[0][0]
        has_extrapolated = any(e.is_extrapolated for e in entries)
        notes = [
            f"Est. sales for ranks {min_cp_rank}+ are interpolated from published checkpoints."
        ]
        if has_extrapolated:
            notes.append(
                f"* Ranks 1–{min_cp_rank - 1} (~*) are power-law (Zipf) extrapolated from checkpoints."
            )
        console.print(" ".join(notes), style="dim")


def _write_output(args: argparse.Namespace, text: str) -> None:
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)


if __name__ == "__main__":
    main()
