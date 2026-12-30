"""Remembers the user's display settings."""

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path


@dataclass
class Settings:
    """How rankings are displayed from the menu."""

    rows: int = 50
    detailed: bool = False
    extrapolate: bool = False


def _user_folder(variable: str, default: str) -> Path:
    configured = os.environ.get(variable)
    return (Path(configured) if configured else Path.home() / default) / "shoseki"


SETTINGS_PATH = _user_folder("XDG_CONFIG_HOME", ".config") / "settings.json"
CACHE_FOLDER = _user_folder("XDG_CACHE_HOME", ".cache")


def load_settings(path: Path = SETTINGS_PATH) -> Settings:
    """Load the saved settings, using the default for anything missing or damaged."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    settings = Settings()
    for field in fields(Settings):
        value = saved.get(field.name) if isinstance(saved, dict) else None
        if type(value) is field.type and value is not None:
            setattr(settings, field.name, value)
    return settings if settings.rows > 0 else Settings()


def save_settings(settings: Settings, path: Path = SETTINGS_PATH) -> None:
    """Save the settings for next time."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(settings), indent=2) + "\n", encoding="utf-8")
