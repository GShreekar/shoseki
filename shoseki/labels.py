"""Reads what a ranking covers from the heading of its post."""

import re
import unicodedata
from datetime import date

MONTHS = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

FEATURED_RE = re.compile(r"【.*】")
WEEK_RE = re.compile(r"^(\d{4})年(\d{1,2})/(\d{1,2})-(?:(\d{4})年)?(\d{1,2})[/-](\d{1,2})")
HALF_YEAR_RE = re.compile(r"^(\d{4})年(上半期|下半期)")
MONTH_RE = re.compile(r"^(\d{4})年(\d{1,2})月")
DAY_RE = re.compile(r"^(?:(\d{4})年)?(\d{1,2})/(\d{1,2})")
YEAR_RE = re.compile(r"^(\d{4})年")


def read_heading(heading_ja: str, posted: date) -> tuple[str, str] | None:
    """Turn a heading into a period and its dates, e.g. ("weekly", "Dec 14–20, 2026"), or None if it isn't a ranking."""
    heading = FEATURED_RE.sub("", unicodedata.normalize("NFKC", heading_ja)).strip()
    if match := WEEK_RE.match(heading):
        return "weekly", _format_week(*match.groups())
    if match := HALF_YEAR_RE.match(heading):
        return "half-yearly", f"{'First' if match.group(2) == '上半期' else 'Second'} Half of {match.group(1)}"
    if match := MONTH_RE.match(heading):
        return "monthly", f"{MONTHS[int(match.group(2))]} {match.group(1)}"
    if match := DAY_RE.match(heading):
        return "daily", _format_day(*match.groups(), posted)
    if match := YEAR_RE.match(heading):
        return "yearly", match.group(1)
    return None


def _format_week(year: str, month: str, day: str, end_year: str | None, end_month: str, end_day: str) -> str:
    start = f"{MONTHS[int(month)]} {int(day)}"
    if end_year and end_year != year:
        return f"{start}, {year} – {MONTHS[int(end_month)]} {int(end_day)}, {end_year}"
    end = str(int(end_day)) if int(month) == int(end_month) else f"{MONTHS[int(end_month)]} {int(end_day)}"
    return f"{start}–{end}, {year}"


def _format_day(year: str | None, month: str, day: str, posted: date) -> str:
    if year is None:
        # daily headers leave the year out, and December's are posted in January
        year = str(posted.year - 1 if int(month) > posted.month else posted.year)
    return f"{MONTHS[int(month)]} {int(day)}, {year}"
