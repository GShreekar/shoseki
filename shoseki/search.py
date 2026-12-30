"""Finds books in a ranking by title."""

from rapidfuzz import fuzz, utils

from .models import RankedBook


def search_books(books: list[RankedBook], query: str, min_score: int = 70) -> list[RankedBook]:
    """Find books whose English or Japanese title resembles the query, best match first."""
    matches = []
    for book in books:
        book.match_score = max(
            round(fuzz.WRatio(query, title, processor=utils.default_process))
            for title in (book.title, book.series_ja)
        )
        if book.match_score >= min_score:
            matches.append(book)
    return sorted(matches, key=lambda book: (-book.match_score, book.rank))
