"""Text rules for comparing Japanese titles and judging English ones."""

import re
import unicodedata

# kana, kanji and hangul, plus the full-width letters and punctuation typed with them
JAPANESE_RE = re.compile(
    "[\u1100-\u11ff\u2e80-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef\U00020000-\U0003ffff]"
)
# 2017 posts type the long-vowel mark as a hyphen, e.g. "オ－バ－ロ－ド"
HYPHEN_AS_LONG_VOWEL_RE = re.compile(r"(?<=[ァ-ヶ])[－-](?=[ァ-ヶ])")
# a kana reading printed beside the title, e.g. "工房主－アトリエマイスター－"
READING_GLOSS_RE = re.compile(r"[－-][ぁ-ヶー・]+[－-]|[〜～][ァ-ヶー・]+[〜～]|(?<=[^\W\d_])[（(][ぁ-ヶー・]+[)）]")
COMIC_SUFFIX_RE = re.compile(
    r"\s*(?:[@＠]\s*COMIC|THE\s+COMIC|[（(](?:コミック|COMIC|漫画|manga)[）)])\s*$", re.IGNORECASE
)
SUBTITLE_RE = re.compile(r"\s*[〜～].*$")

DISAMBIGUATION_RE = re.compile(
    r"\s*\((?:[^()]*\b(?:manga|comics?|series|novels?|franchise|anime|webtoon|manhwa)\b[^()]*)\)\s*$",
    re.IGNORECASE,
)
# an artist's name added to tell two manga apart, e.g. "(NAGATA Masami)"
ARTIST_NOTE_RE = re.compile(r"\s*\([A-Z]{2,} [A-Z][a-z]+\)$")
# words marking a book as an offshoot of another series
SPINOFF_RE = re.compile(r"外伝|アンソロジー|スピンオフ|番外編|ファンブック|ガイドブック")
REPEATED_SUBTITLE_RE = re.compile(r"(: [^:]+)\1$")
PLAIN_PUNCTUATION = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "‐": "-"})
# Cyrillic letters the blog sometimes types inside Latin words, e.g. "Vоl"
MACRON_RE = re.compile(r"[āīūēōĀĪŪĒŌ]")
WITHOUT_MACRONS = str.maketrans("āīūēōĀĪŪĒŌ", "aiueoAIUEO")
LOOKALIKE_LETTERS = str.maketrans("аеорсухАВЕКМНОРСТХ", "aeopcyxABEKMHOPCTX")
MAX_TITLE_LENGTH = 80
MIN_COMPLETE_HEAD_LENGTH = 20

_ROMAJI_WORD_RE = re.compile(
    r"(?:(?:kk?y?|gg?y?|ss?h?|zz?|jj?y?|tt?s?|t?ch|cch|dd?|nn?y?|hy?|bb?y?|pp?y?|my?|ry?|y|w|f|v)?"
    r"[aiueoâêîôûāīūēō]|n(?![aiueo]))+",
    re.IGNORECASE,
)


def contains_japanese(text: str) -> bool:
    """Tell whether any kana or kanji appears in the text."""
    return bool(JAPANESE_RE.search(text))


def is_western_european(text: str) -> bool:
    """Tell whether every letter could appear in English, unlike Vietnamese, Turkish or Thai ones."""
    return all(ord(c) < 0x100 for c in text.translate(WITHOUT_MACRONS) if c.isalpha())


def title_key(title: str) -> str:
    """Reduce a title to its letters and digits so spacing and punctuation don't affect matching."""
    title = HYPHEN_AS_LONG_VOWEL_RE.sub("ー", title)
    normalized = unicodedata.normalize("NFKC", title).casefold()
    # "+" is kept because it marks a sequel, e.g. "もやしもん＋"
    return "".join(c for c in normalized if c.isalnum() or c == "+")


def core_title(title: str) -> str:
    """Drop reading glosses and "the comic" suffixes, which databases leave out."""
    normalized = unicodedata.normalize("NFKC", HYPHEN_AS_LONG_VOWEL_RE.sub("ー", title))
    without_suffix = COMIC_SUFFIX_RE.sub("", normalized)
    return READING_GLOSS_RE.sub(" ", without_suffix).strip() or normalized


def base_title(title: str) -> str:
    """Drop a trailing "〜subtitle〜" from the core title."""
    core = core_title(title)
    return SUBTITLE_RE.sub("", core).strip() or core


def exact_keys(title: str) -> set[str]:
    """Return every key that counts as an exact match for a title."""
    return {key for key in (title_key(title), title_key(core_title(title))) if key}


def is_romaji(text: str) -> bool:
    """Guess whether Latin text is romanized Japanese rather than English."""
    words = re.findall(r"[^\W\d_]+", text)
    romaji_words = [w for w in words if _ROMAJI_WORD_RE.fullmatch(w)]
    return bool(words) and len(romaji_words) / len(words) > 0.75


def is_spinoff(title_ja: str) -> bool:
    """Tell whether a Japanese title names an offshoot of another series."""
    return bool(SPINOFF_RE.search(title_ja))


def clean_english_title(title: str, trim_subtitle: bool = True) -> str:
    """Strip disambiguation suffixes and trim unwieldy light-novel subtitles."""
    title = unicodedata.normalize("NFKC", title).translate(PLAIN_PUNCTUATION).translate(LOOKALIKE_LETTERS)
    title = title.translate(WITHOUT_MACRONS).strip()
    title = DISAMBIGUATION_RE.sub("", title).strip()
    title = ARTIST_NOTE_RE.sub("", title)
    title = REPEATED_SUBTITLE_RE.sub(r"\1", title)
    if not trim_subtitle:
        return title
    head, separator, _ = title.partition(": ")
    # a short lead-in like "Drawing: The Greatest Mangaka..." isn't a title by itself
    if len(title) > MAX_TITLE_LENGTH and separator and len(head) >= MIN_COMPLETE_HEAD_LENGTH:
        return head.strip()
    return title
