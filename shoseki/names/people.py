"""Finds the name each author and publisher should be shown under."""

import re

import requests

from . import sources
from .checks import find_name_problem
from .matching import WITHOUT_MACRONS, contains_japanese
from .romanize import Romanizer
from .sources import PERSON_CATEGORY_RE, SourceUnavailable
from .titles import Name, series_key

NAME_NOTE_RE = re.compile(r"\s*\([^)]*\)$")


def name_authors(
    authors: dict[str, str], corrections: dict[str, str], romanizer: Romanizer, session: requests.Session
) -> tuple[dict[str, Name], bool]:
    """Name every author, given as a map from Japanese name to official reading (or "").

    Also tells whether Wikipedia answered.
    """
    pages = [author for author in authors if contains_japanese(author) and author not in corrections]
    found: dict[str, tuple[str, str]] = {}
    has_answered = True
    for start in range(0, len(pages), sources.WIKIPEDIA_BATCH_SIZE):
        try:
            batch = pages[start : start + sources.WIKIPEDIA_BATCH_SIZE]
            found.update(sources.find_on_wikipedia(session, batch, PERSON_CATEGORY_RE))
        except SourceUnavailable:
            has_answered = False
            break  # an author can always be romanized instead

    names: dict[str, Name] = {}
    for author, reading in authors.items():
        page, english = found.get(author, ("", ""))
        english = NAME_NOTE_RE.sub("", english).translate(WITHOUT_MACRONS)
        if author in corrections:
            names[author] = Name(corrections[author], "correction")
        elif series_key(page) == series_key(author) and not find_name_problem(english):
            names[author] = Name(english, "Wikipedia")
        else:
            romanized = romanizer.person(author, reading)
            names[author] = Name(romanized.text, "official reading" if romanized.is_confirmed else "dictionary reading")
    return names, has_answered


def name_publisher(publisher: str, corrections: dict[str, str], romanizer: Romanizer) -> Name:
    """Name a publisher, romanizing those not in the hand-checked list."""
    if publisher in corrections:
        return Name(corrections[publisher], "correction")
    romanized = romanizer.title(publisher)
    return Name(romanized.text, "official reading" if romanized.is_confirmed else "dictionary reading")
