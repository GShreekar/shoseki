"""Completes the rows of older posts, which cut long titles and author names short."""

import re
import unicodedata
from difflib import SequenceMatcher

from ..models import RankingEntry
from ..parser import split_volume_and_edition
from .matching import title_key
from .sources import BookRecord, person_key

# every post before July 2023 stops at these lengths
TITLE_LIMIT = 22
EARLIEST_CUT = 18
AUTHOR_LIMIT = 9
MIN_DISTINCTIVE_KEY_LENGTH = 8

# readings and translations in brackets, e.g. "聖闘士(セイント)星矢"
BRACKETED_READING_RE = re.compile(r"\s*\((?:[ぁ-ヶー・]+|[A-Za-z ]+)\)\s*(?=\S)")
# a second title in English after the Japanese one, e.g. "ヴィジランテ = VIGILANTE"
PARALLEL_TITLE_RE = re.compile(r"\s=\s[^:]*")
REGISTERED_VOLUME_RE = re.compile(r"(?:^|(?<=編)|[\s(]|(?<!\d)\.)0*(\d{1,3})\)?\s*(?:\([^)]*\))?$")
# what is left in front of a volume number, e.g. "巻ノ18", "vol. 3" or "(002"
VOLUME_LABEL_RE = re.compile(r"[\s.,(]*(?:巻ノ|巻之|第|vol(?:ume)?\.?|lv\.?)?[\s.,(]*$", re.IGNORECASE)
GLUED_VOLUME_RE = re.compile(r"(?<=[^\W\d])[０-９]{1,2}$")
EDITION_AT_END_RE = re.compile(r"[\s:]*(?:特装版|限定版|通常版)\s*$")
WAVE_RE = re.compile(r"[〜～~]")
UNFINISHED_SUBTITLE_RE = re.compile(r"\s*[〜～~][^〜～~]*$")
UNFINISHED_NOTE_RE = re.compile(r"[（(「『【][^）)」』】]*$")
# a volume number followed by an edition note that was cut, e.g. "　３５　限定版（アニメ原案コ"
CUT_EDITION_RE = re.compile(r"^(.+)　([０-９]{1,3})　(?:(特装|限定|特別)|描き下ろし).*$")
# the ISBN settles which book it is, so the names only need to be recognizably alike
MIN_SHARED_LETTERS = 0.5


def restore_cut_rows(
    entries: list[RankingEntry], records: dict[str, BookRecord], known_authors: dict[str, str]
) -> list[RankingEntry]:
    """Complete every row that was cut short, and return those whose title can't be completed.

    Titles already known, given with their authors, help where a book has no publisher record.
    """
    if not is_cut_post(entries):
        return []
    for entry in entries:
        _split_cut_edition(entry)
        if not _is_cut_title(entry):
            _restore_early_cut(entry, records.get(entry.isbn))
    unfinished = [e for e in entries if _is_cut_title(e) and not _restore_title(e, records.get(e.isbn))]
    complete = {e.series_ja: e.author for e in entries if e not in unfinished}
    for entry in entries:
        if len(entry.author) >= AUTHOR_LIMIT:
            entry.author = _restore_author(entry.author, records.get(entry.isbn))
    return [e for e in unfinished if not _complete_without_record(e, {**known_authors, **complete})]


def is_cut_post(entries: list[RankingEntry]) -> bool:
    """Tell whether a post is old enough to cut long titles short."""
    return max((len(e.title_ja) for e in entries), default=0) == TITLE_LIMIT


def _is_cut_title(entry: RankingEntry) -> bool:
    return len(entry.title_ja) == TITLE_LIMIT


def _split_cut_edition(entry: RankingEntry) -> None:
    match = CUT_EDITION_RE.match(entry.series_ja) if _is_cut_title(entry) and not entry.volume else None
    if match:
        series, volume, edition = match.groups()
        entry.series_ja, entry.volume = series, unicodedata.normalize("NFKC", volume)
        entry.edition = entry.edition or (f"{edition}版" if edition else None)


def _restore_title(entry: RankingEntry, record: BookRecord | None) -> bool:
    if not record or not record.title:
        return False
    registered = unicodedata.normalize("NFKC", record.title).strip(" .")
    volume = entry.volume or _find_volume(entry.series_ja, registered)
    title = _without_volume(registered, volume)
    if _shared_letters(entry.series_ja, title) < MIN_SHARED_LETTERS:
        return False
    entry.series_ja, entry.volume = title, volume
    return True


def _restore_early_cut(entry: RankingEntry, record: BookRecord | None) -> None:
    # some titles stop a little before the limit, e.g. "公式ファンブックＥＹ" for "EYES ONLY"
    is_box_set = "–" in (entry.volume or "")
    if len(entry.title_ja) < EARLIEST_CUT or not record or is_box_set:
        return
    full_title = _without_volume(unicodedata.normalize("NFKC", record.title), entry.volume)
    full_key, cut_key = title_key(full_title), title_key(entry.series_ja)
    if full_key.startswith(cut_key) and full_key != cut_key:
        _restore_title(entry, record)


def _find_volume(cut: str, registered: str) -> str | None:
    match = REGISTERED_VOLUME_RE.search(registered)
    if match:
        return match.group(1)
    # "ＢＯＲＵＴＯ　Ｇ１８" is volume 18 if the full title ends the same way
    glued = re.search(r"(?<![\d.])\d+$", unicodedata.normalize("NFKC", cut))
    return glued.group() if glued and re.search(rf"(?<!\d){glued.group()}$", registered) else None


def _without_volume(title: str, volume: str | None) -> str:
    if volume and volume.isdigit():
        # anything after the last mention of the volume is that volume's own subtitle
        title = re.sub(rf"^(.*(?<!\d))0*{volume}(?!\d)\s*(?:巻|集|\))?\s*(?:[(:].*)?$", r"\1", title)
        title = VOLUME_LABEL_RE.sub("", title)
    elif volume:
        title = REGISTERED_VOLUME_RE.sub("", title)
    title = PARALLEL_TITLE_RE.sub("", BRACKETED_READING_RE.sub("", title))
    title = EDITION_AT_END_RE.sub("", title).strip(" .")
    head, separator, subtitle = title.partition(" : ")
    return f"{head.strip(' .')} 〜{subtitle.strip()}〜" if separator else title


def _shared_letters(cut: str, title: str) -> float:
    cut_key, full_key = title_key(cut), title_key(title)
    if not cut_key or not full_key:
        return 0
    blocks = SequenceMatcher(None, cut_key, full_key, autojunk=False).get_matching_blocks()
    return sum(block.size for block in blocks) / min(len(cut_key), len(full_key))


def _complete_without_record(entry: RankingEntry, known_authors: dict[str, str]) -> bool:
    """Complete a title from another volume of the series, or drop a subtitle that was cut."""
    glued = GLUED_VOLUME_RE.search(entry.series_ja) if not entry.volume else None
    if glued:
        entry.series_ja = entry.series_ja[: glued.start()]
        entry.volume = unicodedata.normalize("NFKC", glued.group())
    if _has_closed_subtitle(entry.series_ja):
        return True
    # a volume number after the title shows that the title itself may be whole
    full_title = _find_known_title(entry, known_authors, may_be_whole=bool(glued))
    if full_title:
        entry.series_ja = full_title
        return True
    return _drop_cut_subtitle(entry)


def _has_closed_subtitle(title: str) -> bool:
    wave_count = len(WAVE_RE.findall(title))
    return wave_count > 0 and wave_count % 2 == 0 and bool(WAVE_RE.match(title[-1]))


def _find_known_title(entry: RankingEntry, known_authors: dict[str, str], may_be_whole: bool) -> str | None:
    cut_key = title_key(entry.series_ja)
    if len(cut_key) < MIN_DISTINCTIVE_KEY_LENGTH:
        return None
    # spin-offs often share words with the main series, but are drawn by someone else
    matches = [
        title for title, author in known_authors.items()
        if cut_key in title_key(title) and person_key(author) == person_key(entry.author)
        and (may_be_whole or title_key(title) != cut_key)
    ]
    shortest = min(matches, key=len, default="")
    # one series can be registered in several spellings, some with more words than others
    is_one_series = all(title_key(shortest) in title_key(title) for title in matches)
    return shortest if shortest and is_one_series else None


def _drop_cut_subtitle(entry: RankingEntry) -> bool:
    shortened = UNFINISHED_SUBTITLE_RE.sub("", entry.series_ja)
    if not shortened or shortened == entry.series_ja:
        return False
    # a volume number can sit right before the subtitle
    series, volume, _ = split_volume_and_edition(shortened)
    entry.series_ja, entry.volume = series, entry.volume or volume
    return True


def _restore_author(cut: str, record: BookRecord | None) -> str:
    cut_key = person_key(cut)
    for name in record.authors if record else []:
        key = person_key(name)
        if key == cut_key:
            return cut
        if key and (key.startswith(cut_key) or cut_key.startswith(key)):
            return name
    return UNFINISHED_NOTE_RE.sub("", cut).rstrip("・＆&")
