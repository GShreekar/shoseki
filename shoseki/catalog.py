"""Finds rankings on the blog and loads them, keeping a local copy of each."""

import json
import time
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from . import scraper
from .config import CACHE_FOLDER
from .labels import read_heading
from .models import Ranking, RankingEntry, RankingPost, RankingSummary
from .names.naming import BookNamer
from .parser import parse_entry, parse_heading, parse_posted_date

LISTING_MAX_AGE_SECONDS = 60 * 60
# the newest rankings are all on the first page; older ones are only listed when asked for
RECENT_PAGES = 1
ALL_PAGES = {"daily": 8, "weekly": 40, "monthly": 12, "half-yearly": 4, "yearly": 4}
# the blog sometimes edits a post soon after publishing it
EDITS_STOP_AFTER = timedelta(days=2)
MAX_SAVED_RANKINGS = 60


class RankingUnavailable(Exception):
    """A ranking can't be shown right now, with a message fit for the user."""


class EmptyPost(RankingUnavailable):
    """A post holds no ranking, for example because it is still being written."""


class Catalog:
    """The rankings that can be shown, and their books."""

    def __init__(self, cache_folder: Path = CACHE_FOLDER) -> None:
        self.cache_folder = cache_folder
        self.namer = BookNamer(cache_folder / "names.json")

    def summaries(self, period: str, has_older: bool = False) -> list[RankingSummary]:
        """List the rankings of a period, newest first: the recent ones, or every one."""
        saved = _read_json(self._listing_path(period))
        is_enough = bool(saved) and (saved["has_older"] or not has_older)
        if is_enough and _age_in_seconds(self._listing_path(period)) < LISTING_MAX_AGE_SECONDS:
            return _to_summaries(saved)
        try:
            posts = scraper.list_posts(period, ALL_PAGES[period] if has_older else RECENT_PAGES)
        except requests.RequestException as error:
            if saved:
                return _to_summaries(saved)
            raise RankingUnavailable(_explain(error)) from error
        found = [_summarize(*post) for post in posts]
        listing = {"has_older": has_older, "rankings": [vars(s) for s in found if s and s.period == period]}
        self._save(self._listing_path(period), listing)
        return _to_summaries(listing)

    def find(self, entry_id: int) -> RankingSummary:
        """Find one ranking by its blog entry id."""
        saved = _read_json(self._ranking_path(entry_id))
        return RankingSummary(**saved["summary"]) if saved else self._download(entry_id)[0]

    def load_latest(self, period: str, rows: int | None = None) -> Ranking:
        """Load the newest ranking of a period, or the newest saved one when offline."""
        summaries = self.summaries(period)
        if not summaries:
            raise RankingUnavailable(f"No {period} rankings are available right now.")
        for summary in summaries:
            try:
                return self.load(summary, rows)
            except EmptyPost:
                continue
            except RankingUnavailable:
                saved = next((s for s in summaries if self._ranking_path(s.entry_id).exists()), None)
                if saved is None:
                    raise
                return self.load(saved, rows)
        raise RankingUnavailable(f"No {period} rankings are available right now.")

    def load(self, summary: RankingSummary, rows: int | None = None) -> Ranking:
        """Load one ranking and name its first rows, or all of them."""
        post = self._load_post(summary)
        books = self.namer.name_books(post.entries[:rows])
        return Ranking(summary.entry_id, summary.period, summary.dates, post.url, books, post.checkpoints)

    def _load_post(self, summary: RankingSummary) -> RankingPost:
        path = self._ranking_path(summary.entry_id)
        saved = _read_json(path)
        if saved and _is_current(summary, path):
            return _to_post(saved["post"])
        try:
            return self._download(summary.entry_id, summary)[1]
        except RankingUnavailable:
            if saved:
                return _to_post(saved["post"])
            raise

    def _download(self, entry_id: int, summary: RankingSummary | None = None) -> tuple[RankingSummary, RankingPost]:
        try:
            html, url = scraper.fetch_entry_html(entry_id)
        except requests.RequestException as error:
            if getattr(error.response, "status_code", None) == 404:
                raise _unknown_ranking(entry_id) from error
            raise RankingUnavailable(_explain(error)) from error
        summary = summary or _summarize(entry_id, parse_heading(html), parse_posted_date(html))
        if summary is None:
            raise _unknown_ranking(entry_id)
        try:
            post = parse_entry(html, entry_id, url, summary.period)
        except ValueError as error:
            raise EmptyPost("This ranking can't be read right now. Please try again later.") from error
        if not post.entries:
            raise EmptyPost("This ranking is empty. Please try another one.")
        # without the publishers' records the titles may still be cut, so that copy isn't kept
        if self.namer.restore_cut_titles(post.entries):
            self._save(self._ranking_path(entry_id), {"summary": vars(summary), "post": asdict(post)})
            self._remove_oldest_rankings()
        return summary, post

    def _listing_path(self, period: str) -> Path:
        return self.cache_folder / "listings" / f"{period}.json"

    def _ranking_path(self, entry_id: int) -> Path:
        return self.cache_folder / "posts" / f"{entry_id}.json"

    def _save(self, path: Path, content: dict) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # written under another name first, so an interrupted save can't leave a damaged file
            partial = path.with_suffix(".partial")
            partial.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
            partial.replace(path)
        except OSError:
            return  # a read-only or full disk only means downloading again next time

    def _remove_oldest_rankings(self) -> None:
        saved = sorted((self.cache_folder / "posts").glob("*.json"), key=lambda path: path.stat().st_mtime)
        for path in saved[:-MAX_SAVED_RANKINGS]:
            path.unlink(missing_ok=True)


def _summarize(entry_id: int, heading: str, posted: str) -> RankingSummary | None:
    found = read_heading(heading, date.fromisoformat(posted)) if posted else None
    return RankingSummary(entry_id, *found, posted) if found else None


def _is_current(summary: RankingSummary, path: Path) -> bool:
    saved_on = datetime.fromtimestamp(path.stat().st_mtime).date()
    is_final = saved_on - date.fromisoformat(summary.posted) > EDITS_STOP_AFTER
    return is_final or _age_in_seconds(path) < LISTING_MAX_AGE_SECONDS


def _age_in_seconds(path: Path) -> float:
    return time.time() - path.stat().st_mtime


def _to_summaries(listing: dict) -> list[RankingSummary]:
    return [RankingSummary(**summary) for summary in listing["rankings"]]


def _to_post(saved: dict) -> RankingPost:
    entries = [RankingEntry(**entry) for entry in saved["entries"]]
    checkpoints = [(rank, sales) for rank, sales in saved["checkpoints"]]
    return RankingPost(saved["entry_id"], saved["period"], saved["url"], entries, checkpoints)


def _read_json(path: Path) -> dict | None:
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return content if isinstance(content, dict) else None


def _unknown_ranking(entry_id: int) -> RankingUnavailable:
    return RankingUnavailable(f"There is no ranking {entry_id}. Use --list to see what's available.")


def _explain(error: requests.RequestException) -> str:
    if isinstance(error, requests.ConnectionError):
        return "Couldn't connect. Check your internet connection and try again."
    return "The ranking blog isn't responding right now. Please try again later."
