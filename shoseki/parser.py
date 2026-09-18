import re
import unicodedata

from .models import RankingEntry, RankingPost

# a ranking row looks like: 1   <a href="...affiliate-link...950</a> Title  Publisher Author 2026.09.08<br>
ROW_RE = re.compile(r"(?P<rank>\d{1,3})\s*<a[^>]*>\s*(?P<isbn>[\dXx]{9,13})\s*</a>\s*(?P<rest>[^<]*)<br>")
# the sales guide footer looks like: 30位10350/50位7200/100位3950/...
GUIDE_RE = re.compile(r"(\d+)位(\d+)")
DATE_RE = re.compile(r"(\d{4}\.\d{2}\.\d{2})\s*$")
HEADER_RE = re.compile(r'<h2 id="e(\d+)" class="entry_header">([^<]*)</h2>')

FULLWIDTH_SPACE = "　"


def parse_entry(html: str, entry_id: int, url: str, period: str) -> RankingPost:
    body_start = html.find('<div class="entry_body">')
    if body_start == -1:
        raise ValueError(f"could not find ranking content in entry {entry_id}")
    body_end = html.find("fc2_footer", body_start)
    body = html[body_start : body_end if body_end != -1 else body_start + 200_000]

    header_match = HEADER_RE.search(html)
    label = header_match.group(2) if header_match else f"entry {entry_id}"

    entries = [_parse_row(m) for m in ROW_RE.finditer(body)]
    checkpoints = _parse_guide(body)

    return RankingPost(
        entry_id=entry_id, period=period, label=label, url=url,
        entries=entries, checkpoints=checkpoints,
    )


def _parse_row(m: re.Match) -> RankingEntry:
    rank = int(m.group("rank"))
    isbn = m.group("isbn")
    rest = m.group("rest").strip()

    date_match = DATE_RE.search(rest)
    release_date = date_match.group(1) if date_match else ""
    rest = rest[: date_match.start()].strip() if date_match else rest

    # remaining text is "Title Publisher Author" separated by single half-width
    # spaces; the title's own internal separator is a full-width space, so this
    # split is safe unless a publisher/author name itself contains a real space
    parts = rest.rsplit(" ", 2)
    if len(parts) == 3:
        title_ja, publisher, author = parts
    else:
        title_ja, publisher, author = rest, "", ""

    title_ja = title_ja.strip()
    series_ja, volume = _split_volume(title_ja)

    return RankingEntry(
        rank=rank, isbn=isbn, title_ja=title_ja, series_ja=series_ja,
        volume=volume, publisher=publisher.strip(), author=author.strip(),
        release_date=release_date,
    )


def _split_volume(title_ja: str) -> tuple[str, str | None]:
    if FULLWIDTH_SPACE not in title_ja:
        return title_ja, None
    series, _, vol = title_ja.rpartition(FULLWIDTH_SPACE)
    if re.match(r"^[0-9０-９]+$", vol):
        return series.strip(), unicodedata.normalize("NFKC", vol)
    return title_ja, None


def _parse_guide(body: str) -> list[tuple[int, int]]:
    marker = body.find("目安")
    if marker == -1:
        return []
    guide_text = body[marker : marker + 500]
    return [(int(rank), int(sales)) for rank, sales in GUIDE_RE.findall(guide_text)]
