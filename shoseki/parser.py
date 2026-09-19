import re
import unicodedata

from .models import RankingEntry, RankingPost

# a ranking row looks like: 1   <a href="...affiliate-link...950</a> Title  Publisher Author 2026.09.08<br>
# note: rank 500's row has no trailing <br> when a post has no sales-guide
# footer (daily posts), so the terminator isn't consumed - rest just stops
# at the next tag boundary, whatever it is
ROW_RE = re.compile(r"(?P<rank>\d{1,3})\s*<a[^>]*>\s*(?P<isbn>[\dXx]{9,13})\s*</a>\s*(?P<rest>[^<]*)")
# the sales guide footer looks like: 30位10350/50位7200/... or 100位17.8万/...
GUIDE_RE = re.compile(r"(\d+)位([\d\.]+)(万)?")
DATE_RE = re.compile(r"(\d{4}\.\d{2}\.\d{2})\s*$")
HEADER_RE = re.compile(r'<h2 id="e(\d+)" class="entry_header">([^<]*)</h2>')

FULLWIDTH_SPACE = "　"
VOL_NUM_RE = re.compile(r"^[0-9０-９]+$")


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
    series_ja, volume, edition = _split_volume_and_edition(title_ja)

    return RankingEntry(
        rank=rank, isbn=isbn, title_ja=title_ja, series_ja=series_ja,
        volume=volume, edition=edition, publisher=publisher.strip(),
        author=author.strip(), release_date=release_date,
    )


KANJI_VOL_MAP = {
    "上": "Part 1",
    "上巻": "Part 1",
    "前": "Part 1",
    "前編": "Part 1",
    "中": "Part 2",
    "中巻": "Part 2",
    "下": "Part 2",
    "下巻": "Part 2",
    "後": "Part 2",
    "後編": "Part 2",
    "完結編": "Final Part",
}

# single kanji (上/中/下/前/後) are far too common as ordinary word endings
# (e.g. "...編" in a story-arc subtitle) to trust unwrapped, so they only
# count as a volume marker when explicitly parenthesized, e.g. "（上）";
# multi-character compounds like "前編"/"完結編" are distinctive enough to
# match even without brackets
_ALL_KANJI_VOL_ALT = "|".join(re.escape(k) for k in sorted(KANJI_VOL_MAP, key=len, reverse=True))
_MULTI_CHAR_VOL_ALT = "|".join(
    re.escape(k) for k in sorted((k for k in KANJI_VOL_MAP if len(k) > 1), key=len, reverse=True)
)
KANJI_VOL_RE = re.compile(rf"(?:[（(]({_ALL_KANJI_VOL_ALT})[）)]|({_MULTI_CHAR_VOL_ALT}))$")


def _split_volume_and_edition(title_ja: str) -> tuple[str, str | None, str | None]:
    """Splits a Japanese title into clean series name, volume, and edition note.

    Handles full-width spaces, special editions (＜特装版＞, 小冊子付き),
    and kanji volume indicators (上, 中, 下 converted to Part 1, Part 2).
    """
    volume = None
    edition_parts: list[str] = []

    tokens = [t.strip() for t in title_ja.split(FULLWIDTH_SPACE) if t.strip()]
    if tokens:
        last = tokens[-1]
        if VOL_NUM_RE.match(last):
            volume = unicodedata.normalize("NFKC", last)
            tokens = tokens[:-1]
        else:
            m = KANJI_VOL_RE.search(last)
            if m:
                raw_vol = m.group(1) or m.group(2)
                volume = KANJI_VOL_MAP.get(raw_vol, raw_vol)
                base = last[: m.start()].strip()
                if base:
                    tokens[-1] = base
                else:
                    tokens = tokens[:-1]

    cleaned_tokens = []
    for t in tokens:
        if t in ("小冊子付き", "限定版", "特装版", "特装版小冊子付き", "通常版"):
            edition_parts.append(t)
            continue
        m = re.search(r"[<＜(（【\[](特装版|限定版|小冊子付き|通常版)[>＞)）】\]]", t)
        if m:
            edition_parts.append(m.group(0))
            t = t[: m.start()] + t[m.end() :]
        if t.strip():
            cleaned_tokens.append(t.strip())

    clean_series = FULLWIDTH_SPACE.join(cleaned_tokens) if cleaned_tokens else title_ja
    edition = " ".join(edition_parts) if edition_parts else None
    return clean_series, volume, edition


def _split_volume(title_ja: str) -> tuple[str, str | None]:
    """Legacy helper for backward compatibility."""
    series, vol, _ = _split_volume_and_edition(title_ja)
    return series, vol


def _parse_guide(body: str) -> list[tuple[int, int]]:
    marker = body.find("目安")
    if marker == -1:
        return []
    guide_text = body[marker : marker + 500]
    checkpoints = []
    for rank_str, num_str, man in GUIDE_RE.findall(guide_text):
        rank = int(rank_str)
        if man:
            sales = int(float(num_str) * 10000)
        else:
            sales = int(num_str)
        checkpoints.append((rank, sales))
    return checkpoints
