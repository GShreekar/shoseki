from typing import Optional

import questionary

PERIOD_CHOICES = [
    questionary.Choice("Weekly", value="weekly"),
    questionary.Choice("Monthly", value="monthly"),
    questionary.Choice("Yearly", value="yearly"),
    questionary.Choice("Half-yearly", value="half-yearly"),
    questionary.Choice("Daily", value="daily"),
]

ACTION_CHOICES = [
    questionary.Choice("Browse top N", value="top"),
    questionary.Choice("Search by title", value="search"),
    questionary.Choice("List recent posts", value="list"),
]

FORMAT_CHOICES = [
    questionary.Choice("Table (terminal)", value="table"),
    questionary.Choice("JSON", value="json"),
    questionary.Choice("CSV", value="csv"),
]


def _ask_count(message: str, default: str = "10") -> Optional[str]:
    # questionary pre-fills `default=` as editable text, so typing "3" would
    # land after it and submit "103" - showing the default in the message
    # and starting the field empty makes typing a number just work
    answer = questionary.text(
        f"{message} (default {default})",
        validate=lambda v: v.strip() == "" or v.strip().isdigit() or "Enter a number",
    ).ask()
    if answer is None:
        return None
    return answer.strip() or default


def run() -> Optional[list[str]]:
    """Walks the user through an interactive menu and returns the equivalent
    CLI argument list, or None if the user cancelled (Ctrl+C / Esc)."""
    print("shoseki - fetch manga sales rankings (Ctrl+C to cancel, or pass flags directly - see --help)\n")

    period = questionary.select("Which ranking period?", choices=PERIOD_CHOICES).ask()
    if period is None:
        return None

    action = questionary.select("What do you want to do?", choices=ACTION_CHOICES).ask()
    if action is None:
        return None

    args = ["--period", period]

    if action == "list":
        count = _ask_count("How many posts to list?")
        if count is None:
            return None
        return args + ["--list", "--count", count]

    if action == "search":
        query = questionary.text("Search query (English or Japanese, typos okay):").ask()
        if not query:
            print("No query entered - cancelled.")
            return None
        # a search should show every match, not just the first few - 500 is
        # every possible entry in a post, so this is effectively "no cap"
        args += ["--search", query, "--top", "500"]
    else:
        top = _ask_count("How many entries to show?")
        if top is None:
            return None
        args += ["--top", top]

    detailed = questionary.confirm("Show detailed columns (author, publisher, release date)?", default=False).ask()
    if detailed is None:
        return None
    if detailed:
        args.append("--detailed")

    # daily posts never publish a sales guide, so extrapolation is meaningless there
    if period != "daily":
        extrapolate = questionary.confirm(
            "Extrapolate sales estimates for ranks the source doesn't publish (1-29)?", default=False
        ).ask()
        if extrapolate is None:
            return None
        if extrapolate:
            args.append("--extrapolate")

    fmt = questionary.select("Output format?", choices=FORMAT_CHOICES).ask()
    if fmt is None:
        return None
    if fmt != "table":
        args += ["--format", fmt]
        out = questionary.text("Save to a file? (leave blank to print to the terminal)").ask()
        if out is None:
            return None
        if out.strip():
            args += ["--output", out.strip()]

    return args
