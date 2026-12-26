"""Our rule for keeping a new version, as in the lab: on the held-out scores."""

from typing import Any

RULE = (
    "A new version is kept when it meets the objectives, at least one measure "
    "improves by more than its noise and none gets worse by more than its tolerance"
)
DIFFERENCES = ("accuracy", "grade")  # compared as a difference
FRACTIONS = ("cost_per_claim", "seconds_per_claim")  # as a fraction of the old value


def compare(
    new: dict[str, Any], old: dict[str, Any], settings: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Which measures got better by more than the noise, and which got worse by
    more than the tolerance."""
    noise, tolerance = settings["noise"], settings["tolerance"]
    better, worse = [], []
    for name in DIFFERENCES:
        if new[name] > old[name] + noise[name]:
            better.append(name)
        if new[name] < old[name] - tolerance[name]:
            worse.append(name)
    for name in FRACTIONS:
        if new[name] < old[name] * (1 - noise[name]):
            better.append(name)
        if new[name] > old[name] * (1 + tolerance[name]):
            worse.append(name)
    return better, worse


def keep_or_roll_back(
    new: dict[str, Any], old: dict[str, Any], settings: dict[str, Any]
) -> tuple[bool, str]:
    """Whether to keep a new version, from its held-out scores and the current
    version's, and why."""
    if new.get("grade") is None:
        return False, "it has no grade, since the judge graded none of its claims"
    if old.get("grade") is None:
        old = old | {"grade": 0.0}
    missed = [n for n, floor in settings["objectives"].items() if new[n] < floor]
    if missed:
        return False, f"it missed the objectives on {', '.join(missed)}"
    better, worse = compare(new, old, settings)
    if worse:
        return False, f"{', '.join(worse)} got worse by more than the tolerance"
    if not better:
        return False, "no measure improved by more than its noise"
    return True, f"{', '.join(better)} improved by more than the noise"
