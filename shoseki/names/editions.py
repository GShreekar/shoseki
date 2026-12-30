"""English names for the edition notes attached to Japanese titles."""

import re
import unicodedata

from .matching import contains_japanese

EDITION_NAMES = {
    "初回限定特装版": "First-Print Special Edition",
    "限定特装版": "Limited Special Edition",
    "特装版": "Special Edition",
    "初回限定版": "First-Print Limited Edition",
    "限定版": "Limited Edition",
    "通常版": "Regular Edition",
    "特別版": "Special Edition",
    "新装再編版": "New Rearranged Edition",
    "新装版": "New Edition",
    "新装": "New Edition",
    "永久愛蔵版": "Permanent Collector's Edition",
    "愛蔵版": "Collector's Edition",
    "完全版": "Complete Edition",
    "復刻版": "Reprint Edition",
    "フルカラー版": "Full Color Edition",
    "セミカラー版": "Semi-Color Edition",
    "ワイド版": "Wide Edition",
    "ジュニア版": "Junior Edition",
    "青版": "Blue Edition",
    "能登半島地震応援版": "Noto Earthquake Support Edition",
}
BONUS_ITEMS = {
    "小冊子": "Booklet",
    "アドベントカレンダー": "Advent Calendar",
    "カレンダー": "Calendar",
    "ポストカード": "Postcards",
    "レターブック": "Letter Book",
    "メモリアルブック": "Memorial Book",
    "エコバッグ": "Tote Bag",
    "フィギュア": "Figures",
    "シール": "Stickers",
    "かるた": "Karuta Cards",
    "ノート": "Notebook",
    "画集": "Art Book",
    "イラスト集": "Art Book",
    "CD": "CD",
    "DVD": "DVD",
}
BUNDLE_NAMES = {"バリューパック": "Value Pack", "プライスパック": "Value Pack", "セット": "Box Set"}
BONUS_RE = re.compile(r"付き?(?!録)|つき|付録")


def translate_edition(edition_ja: str) -> str:
    """Describe a Japanese edition note in English."""
    text = unicodedata.normalize("NFKC", edition_ja)
    names = []
    for name_ja, name_en in EDITION_NAMES.items():
        if name_ja in text:
            names.append(name_en)
            text = text.replace(name_ja, " ")

    if BONUS_RE.search(text):
        item = next((name for item_ja, name in BONUS_ITEMS.items() if item_ja in text), "Bonus Item")
        return " ".join([*names, f"with {item}"])

    bundle = next((name for bundle_ja, name in BUNDLE_NAMES.items() if bundle_ja in text), None)
    if bundle:
        return " ".join([*names, bundle])
    # e.g. "特装版 Beginning" and "特装版 Ending" are two different releases
    extra = re.sub(r"[<>()【】\[\]\s]+", " ", text).strip()
    if extra and not contains_japanese(extra):
        names.append(extra)
    # an unlisted "＜…版＞" is still some special edition
    return " ".join(names) or "Special Edition"
