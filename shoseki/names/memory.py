"""Remembers every name already found, so each is looked up only once."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from .titles import Name

# names found before the release; a head start that never needs updating
STARTER_PATH = Path(__file__).parent / "starter.json"


@dataclass
class KnownName:
    """A name that has been settled on."""

    ja: str
    name: str
    source: str
    # the day it was looked up, or "" if a better source was unreachable at the time
    checked: str
    author_ja: str = ""

    def as_name(self) -> Name:
        """Return just the name and its source."""
        return Name(self.name, self.source)


@dataclass
class Memory:
    """The names this computer knows."""

    titles: dict[str, KnownName] = field(default_factory=dict)
    authors: dict[str, KnownName] = field(default_factory=dict)
    # full versions of titles that older posts cut short
    completed: dict[str, str] = field(default_factory=dict)


def load_memory(path: Path, starter_path: Path = STARTER_PATH) -> Memory:
    """Load the names found on this computer on top of the ones the tool came with."""
    memory = _read(starter_path)
    learned = _read(path)
    memory.titles.update(learned.titles)
    memory.authors.update(learned.authors)
    memory.completed.update(learned.completed)
    return memory


def save_memory(memory: Memory, path: Path, starter_path: Path = STARTER_PATH) -> None:
    """Save the names the tool didn't come with."""
    starter = _read(starter_path)
    learned = {
        "titles": _pack(memory.titles, starter.titles),
        "authors": _pack(memory.authors, starter.authors),
        "completed": {cut: full for cut, full in memory.completed.items() if cut not in starter.completed},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    # written under another name first, so an interrupted save can't leave a damaged file
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(learned, ensure_ascii=False), encoding="utf-8")
    partial.replace(path)


def _pack(names: dict[str, KnownName], starter: dict[str, KnownName]) -> dict[str, list[str]]:
    # corrections come with the tool, so an update must be able to change them
    return {
        key: list(vars(known).values()) for key, known in names.items()
        if known.source != "correction" and starter.get(key) != known
    }


def _read(path: Path) -> Memory:
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return Memory(
            titles={key: KnownName(*values) for key, values in saved["titles"].items()},
            authors={key: KnownName(*values) for key, values in saved["authors"].items()},
            completed=dict(saved["completed"]),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return Memory()  # a missing or damaged file only means looking the names up again
