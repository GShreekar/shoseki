"""The shapes of data passed around the package."""

from dataclasses import dataclass, field


@dataclass
class RankingEntry:
    """One row of a ranking post, as the blog prints it."""

    rank: int
    isbn: str
    title_ja: str
    series_ja: str
    volume: str | None
    publisher: str
    author: str
    release_date: str
    edition: str | None = None
    # older posts cut long titles short, and a few can't be completed
    is_cut: bool = False


@dataclass
class RankingPost:
    """One ranking post, as the blog prints it."""

    entry_id: int
    period: str
    url: str
    entries: list[RankingEntry] = field(default_factory=list)
    # (rank, estimated_sales) checkpoints published in the post's own sales guide
    checkpoints: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class RankingSummary:
    """A ranking on the blog, before its books are loaded."""

    entry_id: int
    period: str
    dates: str
    # the day it was posted, e.g. "2026-12-28"
    posted: str


@dataclass
class RankedBook:
    """One ranked book with every name ready to display."""

    rank: int
    title: str
    volume: str | None
    edition: str | None
    author: str
    publisher: str
    release_date: str
    isbn: str
    series_ja: str
    estimated_sales: int | None = None
    is_extrapolated: bool = False
    match_score: int | None = None

    @property
    def full_title(self) -> str:
        """The title together with its edition note."""
        return f"{self.title} [{self.edition}]" if self.edition else self.title


@dataclass
class Ranking:
    """A ranking, ready to display."""

    entry_id: int
    period: str
    dates: str
    url: str
    books: list[RankedBook]
    checkpoints: list[tuple[int, int]]
