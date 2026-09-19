from rapidfuzz import fuzz, utils

from .models import RankingEntry


def search_entries(
    entries: list[RankingEntry], query: str, min_score: int = 60
) -> list[RankingEntry]:
    """Fuzzy-searches ranking entries by title, scored 0-100.

    Matches against the English title (when resolved), the cleaned series
    name, and the raw Japanese title, taking the best score of the three -
    so an English query like "my hero" matches "My Hero Academia" and a
    Japanese query matches the original title directly. Results are sorted
    by score (best first), then by rank for ties.
    """
    scored: list[tuple[RankingEntry, int]] = []
    for entry in entries:
        candidates = [entry.title_en, entry.series_ja, entry.title_ja]
        score = max(
            (round(fuzz.WRatio(query, c, processor=utils.default_process)) for c in candidates if c),
            default=0,
        )
        if score >= min_score:
            entry.match_score = score
            scored.append((entry, score))

    scored.sort(key=lambda pair: (-pair[1], pair[0].rank))
    return [entry for entry, _ in scored]
