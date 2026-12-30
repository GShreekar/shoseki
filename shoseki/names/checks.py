"""Decides whether a name is fit to be shown."""

import re
import unicodedata

from .matching import contains_japanese

VOLUME_RE = re.compile(r"\d+(?:[+–]\d+)?|Part \d|Final Part")
CUT_OFF_RE = re.compile(r"(?<=.)[,:;(\[<&]$")
MAX_NAME_LENGTH = 300
# Greek letters appear in real titles, e.g. "Alpha" and "Omega" signs
READABLE_LETTERS = ("LATIN", "GREEK", "FEMININE", "MASCULINE")


def find_name_problem(name: str) -> str | None:
    """Say what is wrong with a name, or return None if it's fine."""
    if not re.search(r"[\w&]", name):
        return "missing"
    if contains_japanese(name):
        return "contains Japanese script"
    if any(c.isalpha() and not unicodedata.name(c, "").startswith(READABLE_LETTERS) for c in name):
        return "contains letters of another script"
    if CUT_OFF_RE.search(name) or len(name) > MAX_NAME_LENGTH:
        return "looks cut off"
    if "�" in name or "?" * 3 in name:
        return "contains unreadable characters"
    return None


def find_volume_problem(volume: str | None) -> str | None:
    """Say what is wrong with a volume label, or return None if it's fine."""
    return None if volume is None or VOLUME_RE.fullmatch(volume) else f"unknown volume {volume!r}"
