"""`copy-library leftovers`: what is on the card that the selection does not send.

A copy never deletes, so changing preset or variant leaves the old files in place: a smaller
variant's directory still holds the larger set's games, and a system dropped from the preset keeps
its folder. This lists them, and removes nothing on either side.
"""

import os
from collections.abc import Iterable

from library.copy_plan import CopyPlan
from library.systems import System
from library.transport import Place, Rsync, split_remote
from library.units import human


def report(plan: CopyPlan, rsync: Rsync, destination: Place) -> int:
    """Print the leftovers for a plan of ROM transfers. Always 0: a report, not a check."""
    users: dict[str, list[System]] = {}
    sources: dict[str, str] = {}
    for transfer in plan.transfers:
        users.setdefault(transfer.destination, [])
        if transfer.system not in users[transfer.destination]:
            users[transfer.destination].append(transfer.system)
        sources[transfer.destination] = transfer.source

    total = 0
    anything = False
    lines: list[str] = []

    # ROM dirs of this layout on the card that nothing in the selection fills.
    unfilled = [path for path in _layout_rom_dirs(plan) if path not in users]
    present = destination.measure([split_remote(path)[1] for path in unfilled])
    found = [(path, present[split_remote(path)[1]]) for path in unfilled]
    found = [(path, measure) for path, measure in found if measure and measure.files]
    if found:
        anything = True
        lines.append("ROM dirs this selection does not fill:")
        for path, measure in found:
            lines.append(f"  {path}: {measure.files} files, {human(measure.bytes)}")
            total += measure.bytes

    # Files in a filled ROM dir that its source does not have.
    extra: list[str] = []
    for path, systems in users.items():
        if len(systems) > 1:
            extra.append(f"  {path}: shared by {', '.join(s.value for s in systems)}, "
                         "not checked")
            continue
        names = rsync.deletions(sources[path], path)
        if not names:
            continue
        anything = True
        size = _local_size(path, names) if destination.host is None else None
        extra.append(f"  {path}: {len(names)} files" + (f", {human(size)}" if size is not None
                                                          else ""))
        extra += [f"    {name}" for name in names]
        total += size or 0
    if extra:
        lines.append("In filled ROM dirs, what their source does not have:")
        lines += extra

    header = (f"Leftovers on {plan.destination} for {plan.selector} in {plan.layout.name} "
              "(nothing is removed):")
    print(header)
    for line in lines:
        print(line)
    print(f"Total: {human(total)}." if anything else "No leftovers.")
    return 0


def _layout_rom_dirs(plan: CopyPlan) -> list[str]:
    """Every ROM dir the layout maps to any system, in System order, each once."""
    return list(dict.fromkeys(path for system in System
                              for path in plan.layout.roms_directories(system)))


def _local_size(directory: str, names: Iterable[str]) -> int:
    total = 0
    for name in names:
        try:
            total += os.path.getsize(os.path.join(directory, name))
        except OSError:
            pass
    return total
