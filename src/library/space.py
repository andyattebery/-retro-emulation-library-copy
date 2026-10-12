"""Will a plan fit? What it needs on the destination, measured against what is free there."""

from library.copy_plan import CopyPlan
from library.transport import AdbPlace, Measure, Place
from library.units import human


def source_sizes(plan: CopyPlan, source: Place) -> dict[str, Measure | None]:
    """Every source the plan copies from, measured in one round trip to the source machine."""
    return source.measure([transfer.source for transfer in plan.transfers])


def needed(plan: CopyPlan, sources: dict[str, Measure | None],
           destination: Place | AdbPlace) -> int:
    """Bytes the plan adds to the destination.

    Per destination directory: everything copied into it, less what it already holds, never
    below zero. So a directory several transfers share -- the BIOS root, a ROM dir two systems
    use -- counts once, and a re-run onto a card that already has the files needs almost nothing.
    """
    into: dict[str, int] = {}
    for transfer in plan.transfers:
        path = transfer.destination.rstrip("/")
        size = sources.get(transfer.source)
        into[path] = into.get(path, 0) + (size.bytes if size else 0)
    present = destination.measure(list(into))
    return sum(max(0, total - (present[path].bytes if present[path] else 0))
               for path, total in into.items())


def fit(needs: int, free: int, destination: str, keep: int = 0) -> tuple[str, bool]:
    """The line the preflight and `sizes` print, and whether it fits: into what is free, less
    what the destination keeps free (an Android device's storages keep some)."""
    kept = f", keeping {human(keep)}" if keep else ""
    line = f"Needs {human(needs)}; {human(free)} free on {destination}{kept}"
    if needs <= free - keep:
        return f"{line}: fits, {human(free - keep - needs)} spare.", True
    return f"{line}: short by {human(needs - (free - keep))}.", False
