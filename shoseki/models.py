from dataclasses import asdict, dataclass, field
from typing import Optional


@dataclass
class RankingEntry:
    rank: int
    isbn: str
    title_ja: str
    series_ja: str
    volume: Optional[str]
    publisher: str
    author: str
    release_date: str
    edition: Optional[str] = None
    title_en: Optional[str] = None
    estimated_sales: Optional[int] = None
    is_extrapolated: bool = False
    match_score: Optional[int] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RankingPost:
    entry_id: int
    period: str
    label: str
    url: str
    label_en: Optional[str] = None
    entries: list[RankingEntry] = field(default_factory=list)
    # (rank, estimated_sales) checkpoints published in the post's own sales guide
    checkpoints: list[tuple[int, int]] = field(default_factory=list)
