"""Writes Japanese names in English letters, guided by the publisher's own readings."""

import json
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

import cutlet
import jaconv
import pykakasi
from cutlet.cutlet import normalize_text

from .matching import COMIC_SUFFIX_RE, contains_japanese

KANJI_RE = re.compile(r"[㐀-鿿豈-﫿々〆ヶ]")
KANA_RE = re.compile(r"[ァ-ヶ]")
# "〜subtitle〜" or "－subtitle－" at the end of a title
SUBTITLE_RE = re.compile(r"\s*[〜～~]\s*([^〜～~]+?)\s*[〜～~]\s*$|\s*[〜～~]\s*([^〜～~]{6,})$|(?<=\S)\s*[－―]\s*([^－―]+?)\s*[－―]\s*$")
# a reading printed beside its kanji, e.g. "記録者－レコーダー－" or "禍＜わざわい＞"
PRINTED_READING_RE = re.compile(r"[㐀-鿿々]+(?:[－―]([ぁ-ヶー・]+)[－―]|[＜<（(]([ぁ-ヶー・]+)[＞>）)])")
# a pronunciation printed beside a Latin word, e.g. "Talent－タレント－"
LATIN_GLOSS_RE = re.compile(r"(?<=[A-Za-zＡ-Ｚａ-ｚα-ωΑ-Ω])(?:[－―-][ァ-ヶー・]+[－―-]|[（(][ぁ-ヶー・]+[）)])")
KATAKANA_RE = re.compile(r"[ァ-ヺー]+")
READING_SEPARATOR_RE = re.compile(r"\s*[:/：／]\s*")
# the same sound is typed in several ways, and long vowels are often left out
READING_VARIANTS = str.maketrans({"ヂ": "ジ", "ヅ": "ズ", "ヲ": "オ", "ー": None})
SMALL_KANA = str.maketrans("ァィゥェォッャュョヮ", "アイウエオツヤユヨワ")
# each kanji is read as at most four kana, so a longer stretch means the readings are misaligned
MAX_KANA_PER_KANJI = 4
MIN_CERTAIN_LOANWORD_LENGTH = 4
# conjunctions written as separate words, unlike the endings "te" and "ba"
SEPARATE_CONJUNCTIONS = ("が", "けど", "けれど", "ので", "から", "のに", "し", "と")
# words the dictionary reads in a way manga titles practically never do
USUAL_READINGS = {"転生": "テンセイ", "私": "ワタシ", "国": "クニ"}
HONORIFICS = ("さん", "ちゃん", "くん", "君", "様", "さま", "殿", "たん")
PUNCTUATION = str.maketrans(
    {"「": '"', "」": '"', "『": '"', "』": '"', "“": '"', "”": '"', "【": "[", "】": "]", "〔": "[", "〕": "]", "〈": "<", "〉": ">", "《": "<", "》": ">",
     "、": ", ", "。": ". ", "・": " ", "　": " ", "…": "...", "〜": "~", "～": "~", "゛": "", "’": "'", "‘": "'"}
)
KANA_NAME_RE = re.compile(r"[ぁ-ヿ]+")
# a change of script marks the split in names like "坂月さかな" and "しげの秀一"
MIXED_NAME_RE = re.compile(r"([㐀-鿿々]{2,3})[ぁ-ヿ]{2,}|([ぁ-ヿ]{2,})[㐀-鿿々]{2,3}")
ALL_KANJI_NAME_RE = re.compile(r"[㐀-鿿々]{3,5}")
ONES = ("", "イチ", "ニ", "サン", "(?:ヨン|シ)", "ゴ", "ロク", "(?:ナナ|シチ)", "ハチ", "(?:キュウ|ク)")
LOANWORDS: dict[str, str] = json.loads((Path(__file__).parent / "loanwords.json").read_text(encoding="utf-8"))


def strip_volume_reading(reading: str, volume: str | None) -> str:
    """Drop the spoken volume number that official title readings often end with."""
    reading = re.sub(r"[\s(]*\d+\)?\s*$", "", unicodedata.normalize("NFKC", reading))
    if not volume or not volume.isdigit() or not 0 < int(volume) < 100:
        return reading
    tens, ones = divmod(int(volume), 10)
    spoken = (ONES[tens] if tens > 1 else "") + ("ジュウ" if tens else "") + ONES[ones]
    # "ニ" (2) is also a common particle, so mid-title only longer numbers are certain
    end = r"(?=$|[:/])" if spoken == "ニ" else r"(?=$|[:/\s])"
    return re.sub(rf"\s*(?:ダイ)?{spoken}(?:カン)?\s*{end}", "", reading)


@dataclass
class Romanized:
    """A name in English letters, and whether its kanji readings were confirmed."""

    text: str
    is_confirmed: bool


MIN_DICTIONARY_WORD_LENGTH = 4
# name spellings the dictionary doesn't know
KANJI_VARIANTS = str.maketrans("髙﨑𠮷", "高崎吉")
# a note after a name, e.g. "(漫画家)" (manga artist)
PERSON_NOTE_RE = re.compile(r"\s*\([^)]*[ぁ-ヿ一-龯][^)]*\)$")


class Romanizer:
    """Romanizes titles and people's names in one consistent style."""

    def __init__(self, phrases: dict[str, str] | None = None) -> None:
        # names with one accepted spelling, longest first so that "艦隊これくしょん" wins over "艦隊"
        self._phrases = dict(sorted((phrases or {}).items(), key=lambda item: -len(item[0])))
        self._cutlet = cutlet.Cutlet(use_foreign_spelling=False, ensure_ascii=False)
        # knows more rare kanji than the main dictionary, though not how words are formed
        self._rare_kanji = pykakasi.kakasi()
        self._cutlet.use_tch = False  # "Bocchi", as English editions spell it, not "Botchi"

    def title(self, title_ja: str, reading: str = "") -> Romanized:
        """Romanize a manga title, correcting kanji with the official reading if there is one."""
        text = COMIC_SUFFIX_RE.sub("", unicodedata.normalize("NFKC", _prefer_printed_readings(title_ja)))
        for phrase, spelling in self._phrases.items():
            text = text.replace(phrase, f" {spelling} ")
        text = _mark_subtitle(text).translate(PUNCTUATION)
        # the dictionary only knows words such as "時々" when no punctuation touches them
        nodes = self._cutlet.tagger(normalize_text(re.sub(r"々(?=[^\w\s])", "々 ", text)))
        words, is_confirmed = self._spell(nodes, reading)
        name = _tidy("".join(words))
        return Romanized(name, is_confirmed and not contains_japanese(name))

    def _spell(self, nodes: list, reading: str) -> tuple[list[str], bool]:
        tokens = self._cutlet.romaji_tokens(nodes, title=True)
        corrections, is_confirmed = _compare_readings([_node_reading(n) for n in nodes], reading)
        katakana = self._spell_katakana(nodes)
        words: list[str] = []
        for index, (node, token) in enumerate(zip(nodes, tokens)):
            previous = nodes[index - 1] if index else None
            has_space = token.space
            if index in katakana:
                spelling = katakana[index]
                has_space = tokens[_last_of_run(index, katakana)].space
            elif index in corrections:
                spelling = _attach(node, previous, _capitalize(self.kana(corrections[index])))
            elif node.surface == "々" and previous:
                spelling = self.kana(self._spoken(previous))
            else:
                spelling = _attach(node, previous, self._spell_word(node, token.surface))
            starts_new_word = _starts_new_word(node, previous) or index in katakana and _is_word(previous)
            if starts_new_word and spelling and words and not words[-1].endswith(" "):
                words.append(" ")
            elif words and words[-1][-1:].isalpha() and not node.surface.isascii():
                spelling = spelling[:1].lower() + spelling[1:]
            words.append(f"{spelling} " if has_space and spelling else spelling)
        return words, is_confirmed

    def _spell_word(self, node, dictionary_spelling: str) -> str:
        if node.surface in LOANWORDS:
            return _capitalize(LOANWORDS[node.surface])
        if node.surface in USUAL_READINGS:
            return _capitalize(self.kana(USUAL_READINGS[node.surface]))
        if KANJI_RE.search(node.surface) and (node.is_unk or contains_japanese(dictionary_spelling)):
            return _capitalize(self.kana(self._spoken(node)))
        if node.surface.isascii():
            return node.surface  # Latin words stay exactly as printed
        if not dictionary_spelling:
            return "っ" if node.surface in "っッ" else "" if KANA_RE.search(jaconv.hira2kata(node.surface)) else node.surface
        return re.sub(r"'[A-Z]", lambda match: match.group().lower(), dictionary_spelling)

    def _spell_katakana(self, nodes: list) -> dict[int, str]:
        """Spell each unbroken katakana stretch as a whole, since the dictionary often splits foreign words."""
        spellings: dict[int, str] = {}
        start = 0
        while start < len(nodes):
            end = start
            while end < len(nodes) and KATAKANA_RE.fullmatch(nodes[end].surface):
                if end > start and nodes[end].white_space:
                    break
                end += 1
            # a lone character such as "ツ" or "ノ" belongs to the Japanese word around it
            if len("".join(n.surface for n in nodes[start:end])) > 1:
                spellings[start] = self._spell_foreign_words(nodes[start:end])
                spellings.update({index: "" for index in range(start + 1, end)})
            start = max(end, start + 1)
        return spellings

    def _spell_foreign_words(self, nodes: list) -> str:
        parts = _split_loanwords("".join(node.surface for node in nodes))
        words = [LOANWORDS.get(part) for part in parts]
        if not all(words):
            words = [_original_spelling(node) for node in nodes]
        if not all(words):
            words = [LOANWORDS.get(part) or self.kana(part) for part in parts]
        return " ".join(_capitalize_words(word) for word in words)

    def person(self, name_ja: str, reading: str = "") -> Romanized:
        """Romanize an author's name, given name first when the family name is recognizable."""
        name = unicodedata.normalize("NFKC", name_ja).translate(KANJI_VARIANTS)
        name = PERSON_NOTE_RE.sub("", name).strip(" 。、")
        name = re.sub(r"[「」『』]", '"', re.sub(r"(.)々", r"\1\1", name))
        if not contains_japanese(name):
            return Romanized(name, True)
        words, has_family_name = self._split_person(name, reading)
        is_confirmed = bool(_plain_kana(reading)) or not KANJI_RE.search(name)
        # only foreign names use English words: "まい" is a given name, not "my"
        loanwords = LOANWORDS if "・" in name or name in LOANWORDS else {}
        spelled = [_capitalize(loanwords.get(w) or _shorten_long_vowels(self.kana(w))) for w in words]
        if has_family_name and len(spelled) == 2:
            spelled.reverse()
        text = _tidy(" ".join(word for word in spelled if word))
        return Romanized(text, is_confirmed and not contains_japanese(text))

    def _split_person(self, name: str, reading: str) -> tuple[list[str], bool]:
        if re.search(r"[・/]", name):
            parts = [part for part in re.split(r"[・/]", name) if part]
            return [self._speak(part) if KANJI_RE.search(part) else part for part in parts], False
        # library-style readings mark the split themselves: "アオヤマ, ゴウショウ, 1963-"
        marked = [w for w in re.split(r"[,\s]+", unicodedata.normalize("NFKC", reading)) if KANA_RE.search(w)]
        if len(marked) == 2:
            return marked, True
        kana = marked[0] if len(marked) == 1 else ""
        nodes = self._cutlet.tagger(normalize_text(name))
        family_length = _family_name_length(name, nodes)
        if not family_length:
            return [kana or self._speak(name)], False
        family, given = self._speak(name[:family_length]), self._speak(name[family_length:])
        return (_split_name_reading(kana, family, given) if kana else [family, given]), True

    def _speak(self, text: str) -> str:
        return "".join(self._spoken(node) for node in self._cutlet.tagger(normalize_text(text)))

    def kana(self, reading: str) -> str:
        """Spell out a kana reading in English letters."""
        return "".join(
            self._cutlet.map_kana(part) if "ぁ" <= part[0] <= "ヿ" else part
            for part in re.findall(r"[ぁ-ヿ]+|[^ぁ-ヿ]+", jaconv.kata2hira(reading))
        )

    def _spoken(self, node) -> str:
        if node.feature.kana and KANA_RE.search(node.feature.kana):
            return node.feature.kana
        return jaconv.hira2kata("".join(part["hira"] for part in self._rare_kanji.convert(node.surface)))


def _family_name_length(name: str, nodes: list) -> int:
    """Guess how many characters of a name are the family name, or 0 if it's a one-word pen name."""
    is_tagged = len(nodes) > 1 and nodes[0].feature.pos4 == "姓"
    if KANA_NAME_RE.fullmatch(name):
        family_length = len(nodes[0].surface)
        is_clear = family_length > 2 or len(nodes) == 2 and nodes[1].feature.pos4 == "名"
        return family_length if is_tagged and is_clear and len(name) > family_length + 1 else 0
    if is_tagged:
        return len(nodes[0].surface)
    mixed = MIXED_NAME_RE.fullmatch(name)
    if mixed:
        return len(mixed.group(1) or mixed.group(2))
    return 2 if ALL_KANJI_NAME_RE.fullmatch(name) else 0


def _split_name_reading(reading: str, family: str, given: str) -> list[str]:
    if reading.startswith(family) and len(reading) > len(family):
        return [family, reading.removeprefix(family)]

    def closeness(size: int) -> float:
        return (
            SequenceMatcher(None, reading[:size], family).ratio() + SequenceMatcher(None, reading[size:], given).ratio()
        )

    sizes = [size for size in range(1, len(reading)) if reading[size] not in "ァィゥェォッャュョンー"]
    best = max(sizes, key=closeness, default=len(reading))
    return [word for word in (reading[:best], reading[best:]) if word]


def _shorten_long_vowels(name: str) -> str:
    # names are printed as "Gosho" rather than "Goushou", but "Inoue" keeps its vowels
    return re.sub(r"ou(?!e)|oo", "o", re.sub(r"uu(?!ra|chi)", "u", name))


def _split_loanwords(katakana: str) -> list[str]:
    """Split a katakana stretch into loanwords, or leave it whole if that would be a guess."""
    if katakana in LOANWORDS:
        return [katakana]
    for size in range(len(katakana) - 1, 1, -1):
        for word, rest in ((katakana[:size], katakana[size:]), (katakana[-size:], katakana[:-size])):
            if word not in LOANWORDS:
                continue
            parts = _split_loanwords(rest)
            # a short match can be chance: "フリーレン" is the name Frieren, not "free" and "ren"
            is_certain = all(part in LOANWORDS for part in parts)
            if is_certain or size >= MIN_CERTAIN_LOANWORD_LENGTH and len(rest) >= MIN_CERTAIN_LOANWORD_LENGTH:
                return [word, *parts] if katakana.startswith(word) else [*parts, word]
    return [katakana]


def _capitalize(word: str) -> str:
    return word[:1].upper() + word[1:]


def _capitalize_words(words: str) -> str:
    return " ".join(_capitalize(word) for word in words.split(" "))


def _last_of_run(index: int, spellings: dict[int, str]) -> int:
    # only the first word of a katakana stretch carries its spelling
    last = index
    while last + 1 in spellings and not spellings[last + 1]:
        last += 1
    return last


def _original_spelling(node) -> str | None:
    """Find how a foreign word is spelled in its own language, e.g. "strategy" for "ストラテジー"."""
    if node.surface in LOANWORDS:
        return LOANWORDS[node.surface]
    # the dictionary often mistakes short words, names and German words for something else
    spelling = (node.feature.lemma or "").partition("-")[2]
    if len(node.surface) < MIN_DICTIONARY_WORD_LENGTH or not re.fullmatch(r"[a-z]+", spelling):
        return None
    if node.surface.endswith("ズ") and not spelling.endswith("s"):
        return re.sub(r"(?<=[^aeiou])y$", "ie", spelling) + "s"
    return spelling


def _attach(node, previous, spelling: str) -> str:
    """Fit a suffix to the word it belongs to."""
    if previous is None or node.white_space or not spelling:
        return spelling
    if node.feature.pos1 == "接尾辞" and previous.feature.pos1 != "助詞":
        is_latin = previous.surface.isascii() and previous.surface.isalpha()
        is_foreign = previous.surface in LOANWORDS or bool(KATAKANA_RE.fullmatch(previous.surface))
        is_honorific = node.surface in HONORIFICS and not previous.surface.endswith("っ")
        needs_hyphen = is_honorific or is_latin or is_foreign or previous.surface.isdigit()
        return f"-{spelling.lower()}" if needs_hyphen else spelling.lower()
    return _capitalize(spelling) if node.feature.pos1 == "接尾辞" else spelling


def _is_word(node) -> bool:
    return node is not None and bool(re.search(r"\w", node.surface))


def _starts_new_word(node, previous) -> bool:
    if previous is None:
        return False
    if node.white_space or node.surface.isdigit() and not previous.surface.isascii():
        return True
    follows_particle = node.feature.pos1 == "接尾辞" and previous.feature.pos1 == "助詞"
    return follows_particle or node.feature.pos2 == "接続助詞" and node.surface in SEPARATE_CONJUNCTIONS


@dataclass
class NodeReading:
    """How the dictionary reads one word, and whether that could be wrong."""

    kana: str
    kanji_count: int
    # Latin letters and digits, whose reading the dictionary doesn't give
    is_silent: bool


def _node_reading(node) -> NodeReading:
    kana = USUAL_READINGS.get(node.surface) or node.feature.kana or jaconv.hira2kata(node.surface)
    is_silent = any(c.isascii() and (c.isalnum() or c in "&+") for c in node.surface)
    return NodeReading(_plain_kana(kana), len(KANJI_RE.findall(node.surface)), is_silent)


def _plain_kana(text: str) -> str:
    kana = jaconv.hira2kata(unicodedata.normalize("NFKC", text)).translate(READING_VARIANTS)
    return "".join(KANA_RE.findall(kana))


def _compare_readings(nodes: list[NodeReading], official: str) -> tuple[dict[int, str], bool]:
    """Find the words the official reading disagrees on, and tell whether every kanji is settled."""
    if not any(node.kanji_count for node in nodes):
        return {}, True
    expected = "".join(node.kana for node in nodes)
    # some readings continue with a subtitle that the ranking leaves out
    versions = {_plain_kana(official), _plain_kana(READING_SEPARATOR_RE.split(official)[0])}
    actual = min(versions, key=lambda kana: abs(len(kana) - len(expected)))
    if not actual:
        return {}, False

    # position in the dictionary reading -> position in the official one
    position: dict[int, int] = {}
    folded = (expected.translate(SMALL_KANA), actual.translate(SMALL_KANA))
    for block in SequenceMatcher(None, *folded, autojunk=False).get_matching_blocks():
        position.update({block.a + offset: block.b + offset for offset in range(block.size)})

    starts = [0]
    for node in nodes:
        starts.append(starts[-1] + len(node.kana))
    corrections: dict[int, str] = {}
    is_confirmed = True
    for first, last in _disputed_runs(nodes, starts, position):
        stretch = _official_stretch(nodes, first, last, starts, position, actual)
        shares = _share_out(stretch, nodes[first : last + 1])
        corrections.update({first + offset: share for offset, share in enumerate(shares)})
        is_confirmed = is_confirmed and bool(shares)
    return corrections, is_confirmed


def _disputed_runs(nodes: list[NodeReading], starts: list[int], position: dict[int, int]) -> list[tuple[int, int]]:
    # neighbouring disputed words are settled together, e.g. 血契 read as one word "chigiri"
    runs: list[tuple[int, int]] = []
    for index, node in enumerate(nodes):
        if not node.kanji_count or _is_same_stretch(position, starts[index], starts[index + 1]):
            continue
        if runs and runs[-1][1] == index - 1:
            runs[-1] = (runs[-1][0], index)
        else:
            runs.append((index, index))
    return runs


def _share_out(stretch: str, nodes: list[NodeReading]) -> list[str]:
    """Divide an official reading between the words it covers, or return nothing if it can't fit."""
    kanji_count = sum(node.kanji_count for node in nodes)
    if not kanji_count <= len(stretch) <= kanji_count * MAX_KANA_PER_KANJI:
        return []
    if len(nodes) == 1:
        return [stretch]
    # single kanji in a row are one compound word that the dictionary split up
    if not all(node.kana for node in nodes) or all(node.kanji_count == 1 for node in nodes):
        return [stretch] + [""] * (len(nodes) - 1)

    first, rest = nodes[0], nodes[1:]
    options = []
    for size in range(first.kanji_count, first.kanji_count * MAX_KANA_PER_KANJI + 1):
        shares = _share_out(stretch[size:], rest)
        if shares and stretch[size] not in "ァィゥェォッャュョン":
            options.append([stretch[:size], *shares])
    return max(options, key=lambda shares: _similarity(shares, nodes), default=[])


def _similarity(shares: list[str], nodes: list[NodeReading]) -> float:
    return sum(SequenceMatcher(None, share, node.kana).ratio() for share, node in zip(shares, nodes))


def _official_stretch(
    nodes: list[NodeReading], first: int, last: int, starts: list[int], position: dict[int, int], actual: str
) -> str:
    # only a stretch pinned down on both sides is certain to belong to these words
    begin = 0
    end = len(actual) if starts[last + 1] == starts[-1] else position.get(starts[last + 1])
    if starts[first]:
        before = position.get(starts[first] - 1)
        if before is None or _touches_silent_word(nodes[:first][::-1]):
            return ""
        begin = before + 1
    if end is None or _touches_silent_word(nodes[last + 1 :]):
        return ""
    return actual[begin:end]


def _touches_silent_word(neighbours: list[NodeReading]) -> bool:
    for node in neighbours:
        if node.is_silent:
            return True
        if node.kana:
            return False
    return False


def _is_same_stretch(position: dict[int, int], start: int, end: int) -> bool:
    places = [position.get(index) for index in range(start, end)]
    return bool(places) and None not in places and places[-1] - places[0] == len(places) - 1


def _prefer_printed_readings(title: str) -> str:
    title = PRINTED_READING_RE.sub(lambda match: match.group(1) or match.group(2), title)
    title = LATIN_GLOSS_RE.sub("", title)
    # a long-vowel mark typed as a hyphen, e.g. "ＨＩＫＡＲＩーＭＡＮ"
    return re.sub(r"(?<=[A-Za-zＡ-Ｚａ-ｚ\d])ー(?=[A-Za-zＡ-Ｚａ-ｚ\d])", "-", title)


def _mark_subtitle(title: str) -> str:
    match = SUBTITLE_RE.search(title)
    if not match or not match.start():
        return title
    head = title[: match.start()]
    separator = " " if head.endswith(tuple("。.!?！？")) else ": "
    return f"{head}{separator}{next(filter(None, match.groups()))}"


def _tidy(text: str) -> str:
    # "っ" doubles the consonant after it, even across words, and is silent anywhere else
    text = re.sub(r"っ\s*([b-df-hj-np-tv-z])", r"\1\1", text, flags=re.IGNORECASE).replace("っ", "")
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text))
    text = re.sub(r"\s+([,.!?:;)\]>+])", r"\1", text)
    text = re.sub(r"([(\[<])\s+", r"\1", text)
    text = re.sub(r"(?<=[\w!?])([(\[<])", r" \1", text)
    text = re.sub(r"([)\]>+,:;!?])(?=[^\W\d_])", r"\1 ", text)
    text = re.sub(r'\s*"\s*([^"]*?)\s*"\s*(?=(\W)|$|)', lambda m: f' "{m.group(1)}"' + ("" if m.group(2) else " "), text)
    text = re.sub(r"\s*&\s*", " & ", text)
    return re.sub(r"\s+", " ", text).strip(" ,;:")
