import html as html_lib
import re
import unicodedata
from datetime import date, timedelta

from .models import RankingEntry, RankingPost

# a ranking row looks like: 1   <a href="...affiliate-link...950</a> Title  Publisher Author 2026.09.08<br>
# rank 500 has no trailing <br> on daily posts, so rest just stops at the next tag;
# 2020-2022 posts put an Amazon tracking <img> between the link and the title,
# and one 2015 post has tabs instead of links
ROW_RE = re.compile(
    r"(?P<rank>\d{1,3})(?:\s*<a[^>]*>\s*|\t)(?P<isbn>[\dXx]{9,13})\s*(?:</a>)?\s*(?:<img[^>]*>\s*)*(?P<rest>[^<]*)"
)
# the sales guide footer looks like: 30位10350/50位7200/... or 100位17.8万/...
GUIDE_RE = re.compile(r"(\d+)位([\d\.]+)(万)?")
DATE_RE = re.compile(r"\s(\d{4})[./](\d{1,2})[./](\d{1,2})\s*$")
# the 2017 post publishes dates as raw Excel day numbers, e.g. 42769
EXCEL_DATE_RE = re.compile(r"\s([34]\d{4})\s*$")
EXCEL_EPOCH = date(1899, 12, 30)
HEADER_RE = re.compile(r'<h2 id="e(\d+)" class="entry_header">([^<]*)</h2>')
POSTED_RE = re.compile(r'dc:date="(\d{4}-\d{2}-\d{2})')

FULLWIDTH_SPACE = "　"
VOLUME_RE = re.compile(r"^(\d+(?:\+\d+)?)巻?$")
VOLUME_RANGE_RE = re.compile(r"(プライスパック)?\(?(\d+)巻?[〜～~](\d+)巻\)?(.*)$")
GLUED_VOLUME_RE = re.compile(r"^(.*\D)(\d+)$")
GLUED_VOLUME_SUFFIX_RE = re.compile(r"^(.*\D)(\d+)巻$")
# series whose own name ends in digits, so "ａｃｔ２３３" is act2 volume 33
DIGIT_ENDED_SERIES = ("ダイヤのＡ　ａｃｔ２", "ゴルゴ１３", "モブサイコ１００", "アイシールド２１", "デストロ０１６")
YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")

_EDITION_NAMES = (
    "(?:初回)?限定特装版|特装版|(?:初回)?限定版|通常版|愛蔵版|特別版|完全版"
    "|新装再編版|新装版|ワイド版|ジュニア版|フルカラー版"
)
# "＜劇場版＞" (the movie) is part of a title, every other "＜…版＞" names an edition
BRACKETED_EDITION_RE = re.compile(
    rf"[<＜](?!劇場版)(?:[^<＜>＞]{{1,12}}版|新装)　?[>＞]|[(（【\[](?:{_EDITION_NAMES}|小冊子付き)[)）】\]]"
)
# a word naming an edition, e.g. "特装版", "４特装版", "２０巻ポストカードセット付き特装版" or "特装版４"
EDITION_TOKEN_RE = re.compile(rf"^(?:(\d+)巻?)?((?:.*付き?)?(?:{_EDITION_NAMES})(?:小冊子付き)?)(\d+)?$")
# an edition stuck to the title itself, e.g. "長瀞さん７特装版"
GLUED_EDITION_RE = re.compile(rf"^(.*?[^\d付き])(\d+)?({_EDITION_NAMES})$")
GLUED_BONUS_VOLUME_RE = re.compile(r"^(.*付き?)(\d+)$")
BONUS_RE = re.compile(r"(?:付き?|つき)$")
BONUS_ITEM_RE = re.compile(r"小冊子|画集|付録|メダル")


def parse_entry(html: str, entry_id: int, url: str, period: str) -> RankingPost:
    """Parse a blog entry page into a ranking post."""
    body_start = html.find('<div class="entry_body">')
    if body_start == -1:
        raise ValueError(f"could not find ranking content in entry {entry_id}")
    body_end = html.find("fc2_footer", body_start)
    body = html[body_start : body_end if body_end != -1 else body_start + 200_000]

    entries = [_parse_row(m) for m in ROW_RE.finditer(body)]
    _split_glued_volumes(entries)
    _number_three_part_series(entries)

    return RankingPost(
        entry_id=entry_id, period=period, url=url,
        entries=entries, checkpoints=_parse_guide(body),
    )


def parse_heading(html: str) -> str:
    """Read a post's heading, or "" if it has none."""
    match = HEADER_RE.search(html)
    return html_lib.unescape(match.group(2)) if match else ""


def parse_posted_date(html: str) -> str:
    """Read the day a post was published, or "" if it isn't given."""
    match = POSTED_RE.search(html)
    return match.group(1) if match else ""


def _parse_row(m: re.Match) -> RankingEntry:
    row = html_lib.unescape(m.group("rest")).strip()
    title_ja, publisher, author, release_date = _split_tabbed_row(row) if "\t" in row else _split_row(row)
    series_ja, volume, edition = split_volume_and_edition(title_ja)
    return RankingEntry(
        rank=int(m.group("rank")), isbn=m.group("isbn"), title_ja=title_ja, series_ja=series_ja,
        volume=volume, edition=edition, publisher=publisher, author=author, release_date=release_date,
    )


def _split_row(row: str) -> tuple[str, str, str, str]:
    rest, release_date = _split_release_date(row)
    # "Title Publisher Author" is separated by half-width spaces, while the title's
    # own words use full-width ones; some anthologies have no author
    parts = rest.rsplit(" ", 2)
    title, publisher, author = parts + [""] * (3 - len(parts))
    return title.strip(), publisher.strip(), author.strip(), release_date


def _split_tabbed_row(row: str) -> tuple[str, str, str, str]:
    # 2012-2014 posts separate columns with tabs and pad them with full-width spaces
    columns = [re.sub(r"　+", FULLWIDTH_SPACE, c).strip(" 　") for c in row.split("\t")]
    title, publisher, author, released = (columns + [""] * 4)[:4]
    if not released:
        author, released = _split_release_date(author)
    else:
        released = _split_release_date(f" {released}")[1]
    return title, publisher, author.strip(" 　"), released


def _split_release_date(rest: str) -> tuple[str, str]:
    match = DATE_RE.search(rest)
    if match:
        year, month, day = match.groups()
        return rest[: match.start()].strip(), f"{year}.{int(month):02}.{int(day):02}"
    match = EXCEL_DATE_RE.search(rest)
    if match:
        released = EXCEL_EPOCH + timedelta(days=int(match.group(1)))
        return rest[: match.start()].strip(), released.strftime("%Y.%m.%d")
    return rest, ""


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
# to trust unwrapped, so they only count parenthesized or as a word of their own
_ALL_KANJI_VOL_ALT = "|".join(re.escape(k) for k in sorted(KANJI_VOL_MAP, key=len, reverse=True))
_MULTI_CHAR_VOL_ALT = "|".join(
    re.escape(k) for k in sorted((k for k in KANJI_VOL_MAP if len(k) > 1), key=len, reverse=True)
)
KANJI_VOL_RE = re.compile(rf"(?:[（(]({_ALL_KANJI_VOL_ALT})[）)]|({_MULTI_CHAR_VOL_ALT})|^({_ALL_KANJI_VOL_ALT}))$")
MIDDLE_PART_RE = re.compile(r"(?:[（(]中巻?[）)]|　中)$")
LAST_PART_RE = re.compile(r"(?:[（(]下巻?[）)]|　下)$")


def split_volume_and_edition(title_ja: str) -> tuple[str, str | None, str | None]:
    """Splits a Japanese title into clean series name, volume, and edition note."""
    tokens = _split_words(title_ja)
    tokens, volume = _take_number_volume(tokens)
    tokens, editions, edition_volume = _take_editions(tokens)
    volume = volume or edition_volume
    tokens, volume, set_name = _take_volume_range(tokens, volume)
    if set_name:
        editions.append(set_name)
    tokens, volume = _take_kanji_volume(tokens, volume)
    tokens, volume = _take_glued_volume_suffix(tokens, volume)

    series = FULLWIDTH_SPACE.join(tokens) if tokens else title_ja
    return series, volume, " ".join(editions) or None


def _split_words(title_ja: str) -> list[str]:
    tokens = [t.strip() for t in re.sub(r"　(?=[>＞])", "", title_ja).split(FULLWIDTH_SPACE) if t.strip()]
    # "描き下ろし小冊子付き１３" - the volume lost its space
    glued = GLUED_BONUS_VOLUME_RE.match(tokens[-1]) if len(tokens) > 1 else None
    if glued:
        tokens = [*tokens[:-1], glued.group(1), glued.group(2)]
    has_repeated_volume = len(tokens) > 2 and tokens[-1] == tokens[-2] and VOLUME_RE.match(tokens[-1])
    return tokens[:-1] if has_repeated_volume else tokens


def _take_number_volume(tokens: list[str]) -> tuple[list[str], str | None]:
    # "０巻" or a number before an edition note can sit mid-title, so search from the end
    for index in range(len(tokens) - 1, 0, -1):
        token = unicodedata.normalize("NFKC", tokens[index])
        match = VOLUME_RE.match(token)
        is_last = index == len(tokens) - 1
        following = "" if is_last else tokens[index + 1]
        is_before_edition = bool(EDITION_TOKEN_RE.match(following) or BONUS_RE.search(following))
        if match and (is_last or is_before_edition or token.endswith("巻")):
            return tokens[:index] + tokens[index + 1 :], match.group(1)
    return tokens, None


def _is_bonus_item(token: str) -> bool:
    return bool(BONUS_ITEM_RE.search(token) and (BONUS_RE.search(token) or token.startswith("付録")))


def _take_editions(tokens: list[str]) -> tuple[list[str], list[str], str | None]:
    if tokens and tokens[0].startswith("特装版"):
        return [tokens[0].removeprefix("特装版"), *tokens[1:]], ["特装版"], None

    if len(tokens) > 1 and re.fullmatch(_EDITION_NAMES, tokens[0]):
        return tokens[1:], [tokens[0]], None

    for index, token in enumerate(tokens):
        bracketed = BRACKETED_EDITION_RE.search(token)
        if bracketed:
            return _split_at_bracketed_edition(tokens, index, bracketed)
        plain = EDITION_TOKEN_RE.match(token)
        if index > 0 and plain:
            series, bonuses = _split_trailing_bonus(tokens[:index])
            volume = _to_ascii_digits(plain.group(1) or plain.group(3))
            return series, [*bonuses, plain.group(2), *tokens[index + 1 :]], volume

    glued = GLUED_EDITION_RE.match(tokens[-1]) if tokens else None
    if glued:
        return [*tokens[:-1], glued.group(1)], [glued.group(3)], _to_ascii_digits(glued.group(2))
    # without an edition name only known items count, since ordinary titles also end in つき
    if len(tokens) > 1 and _is_bonus_item(tokens[-1]):
        return tokens[:-1], [tokens[-1]], None
    return tokens, [], None


def _split_at_bracketed_edition(
    tokens: list[str], index: int, match: re.Match
) -> tuple[list[str], list[str], str | None]:
    token = tokens[index]
    before, after = token[: match.start()].strip(), token[match.end() :].strip()
    trailing = [t for t in [after, *tokens[index + 1 :]] if t]
    # everything up to a closing "付き" describes the bonus item, even across several words
    bonus_ends = [i + 1 for i, t in enumerate(trailing) if BONUS_RE.search(t) or _is_bonus_item(t)]
    bonus_end = max(bonus_ends, default=0)

    if before and _is_bonus_item(before) and index > 0:
        return tokens[:index] + trailing[bonus_end:], [before, match.group(0), *trailing[:bonus_end]], None
    series = tokens[:index] + ([before] if before else [])
    if after and bonus_end == 0:
        # a part marker such as "＜新装版＞（上）" stays attached to the title
        series = tokens[:index] + [before + after]
        trailing = trailing[1:]
    return series + trailing[bonus_end:], [match.group(0), *trailing[:bonus_end]], None


def _split_trailing_bonus(tokens: list[str]) -> tuple[list[str], list[str]]:
    if len(tokens) > 1 and BONUS_RE.search(tokens[-1]):
        return tokens[:-1], [tokens[-1]]
    return tokens, []


def _take_glued_volume_suffix(tokens: list[str], volume: str | None) -> tuple[list[str], str | None]:
    # e.g. "月刊少女野崎くん１３巻"
    match = GLUED_VOLUME_SUFFIX_RE.match(tokens[-1]) if tokens and volume is None else None
    if not match:
        return tokens, volume
    return [*tokens[:-1], match.group(1)], unicodedata.normalize("NFKC", match.group(2))


def _take_volume_range(
    tokens: list[str], volume: str | None
) -> tuple[list[str], str | None, str | None]:
    # boxed sets, e.g. "薬屋のひとりごと　１巻〜３巻お買い得バリューパック"
    for index, token in enumerate(tokens):
        match = VOLUME_RANGE_RE.search(unicodedata.normalize("NFKC", token))
        if not match:
            continue
        pack_name, first, last, set_name = match.groups()
        set_parts = [pack_name, set_name, *tokens[index + 1 :]]
        base = unicodedata.normalize("NFKC", token)[: match.start()].strip()
        kept = tokens[:index] + ([base] if base else [])
        return kept, f"{first}–{last}", " ".join(p for p in set_parts if p) or None
    return tokens, volume, None


def _take_kanji_volume(tokens: list[str], volume: str | None) -> tuple[list[str], str | None]:
    if not tokens:
        return tokens, volume
    is_only_word = len(tokens) == 1
    match = KANJI_VOL_RE.search(tokens[-1])
    if not match or (is_only_word and match.start() == 0):
        return tokens, volume
    part = KANJI_VOL_MAP[match.group(1) or match.group(2) or match.group(3)]
    base = tokens[-1][: match.start()].strip()
    kept = tokens[:-1] + ([base] if base else [])
    if volume is None or part == f"Part {volume}":
        return kept, part
    if YEAR_RE.match(volume):
        # "公式ストーリーガイド（上）　２０２６" - the number is a year, not a volume
        return [*kept, _to_fullwidth(volume)], part
    return tokens, volume


def _to_ascii_digits(digits: str | None) -> str | None:
    return unicodedata.normalize("NFKC", digits) if digits else None


def _to_fullwidth(digits: str) -> str:
    return "".join(chr(ord(digit) + 0xFEE0) for digit in digits)


def _split_glued_volumes(entries: list[RankingEntry]) -> None:
    # one 2023 post glues every volume to its title ("呪術廻戦２２"); elsewhere it is a
    # one-off, only safe to split when the shorter name is a series in the same post
    unnumbered = [e for e in entries if e.volume is None]
    is_glued_post = len(unnumbered) > len(entries) * 0.9
    known_series = {e.series_ja for e in entries if e.volume}
    for entry in unnumbered:
        series, volume = _split_glued_volume(entry.series_ja)
        if volume and (is_glued_post or series in known_series):
            entry.series_ja, entry.volume = series, volume


def _split_glued_volume(title: str) -> tuple[str, str | None]:
    for series in DIGIT_ENDED_SERIES:
        if title.startswith(series):
            digits = title.removeprefix(series)
            return series, unicodedata.normalize("NFKC", digits) if digits.isdigit() else None
    match = GLUED_VOLUME_RE.match(title)
    if not match:
        return title, None
    return match.group(1).strip(), unicodedata.normalize("NFKC", match.group(2))


def _number_three_part_series(entries: list[RankingEntry]) -> None:
    # 下 is part 2 of a two-part series but part 3 when a 中 (middle) part exists
    three_part_series = {e.series_ja for e in entries if MIDDLE_PART_RE.search(e.title_ja)}
    for entry in entries:
        if entry.series_ja in three_part_series and LAST_PART_RE.search(entry.title_ja):
            entry.volume = "Part 3"


def _parse_guide(body: str) -> list[tuple[int, int]]:
    marker = body.find("目安")
    if marker == -1:
        return []
    guide_text = body[marker : marker + 500]
    checkpoints = []
    for rank_str, num_str, man in GUIDE_RE.findall(guide_text):
        rank = int(rank_str)
        if man:
            sales = round(float(num_str) * 10000)
        else:
            sales = int(num_str)
        checkpoints.append((rank, sales))
    return checkpoints
