"""What changed between two texts, line by line, as the lab's show_changed_lines."""

import difflib

KINDS = {"+": "added", "-": "removed", " ": "same"}


def diff(old: str, new: str) -> list[dict[str, str]]:
    """Every line of the two texts, marked added, removed or the same."""
    lines = difflib.ndiff(old.splitlines(), new.splitlines())
    return [
        {"kind": KINDS[line[0]], "text": line[2:]} for line in lines if line[0] in KINDS
    ]
