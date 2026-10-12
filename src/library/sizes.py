"""`copy-library sizes`: what a selection needs, per system and in total -- and, given a layout
and a mounted destination, whether it fits."""

from library import space
from library.copy_plan import CopyPlan, not_copied
from library.selection import Selection
from library.source_config import SourceConfig
from library.systems import System
from library.transport import Place, split_remote
from library.units import human

# A column's cell: bytes, None for "no source", or MISSING for a source that is not there.
MISSING = "missing"
LABELS = {"roms": "ROMs", "bios": "BIOS", "media": "media"}


def show(selection: Selection, source_config: SourceConfig, source: Place,
         plan: CopyPlan | None = None, destination: Place | None = None) -> int:
    """One row per system with something to copy, then the total; with a plan, every transfer
    counts and media is a column; with a destination, the fit. A source the NAS lacks reads
    `missing` and is listed, as a copy skips it: not an error."""
    columns = ("roms", "bios", "media") if plan else ("roms", "bios")
    sources = _sources(selection, source_config, plan)
    measured = source.measure([path for paths in sources.values()
                               for phase_paths in paths.values() for path in phase_paths])

    rows: list[list[str]] = []
    totals = dict.fromkeys(columns, 0)
    missing: list[str] = []
    for system in selection.systems:
        cells: dict[str, int | str | None] = {}
        for column in columns:
            paths = sources[system].get(column, [])
            if not paths:
                cells[column] = None
            elif any(measured[path] is None for path in paths):
                cells[column] = MISSING
                missing.append(f"{system.value} {LABELS[column]}")
            else:
                cells[column] = sum(measured[path].bytes for path in paths)
                totals[column] += cells[column]
        if all(cell is None for cell in cells.values()):
            continue
        variant = selection.variants.get(system)
        default = source_config.is_default_variant(system, variant)
        entry = source_config.roms_subdirs.get(system)
        name = (variant or entry.default) if entry else "-"
        row_total = sum(cell for cell in cells.values() if isinstance(cell, int))
        rows.append([system.value, name if default else f"{name}*"]
                    + [_cell(cells[column]) for column in columns] + [human(row_total)])

    width = max([len("system")] + [len(row[0]) for row in rows])
    heading = ["system", "variant"] + [LABELS[c] for c in columns] + ["total"]
    print(_format(heading, width))
    for row in rows:
        print(_format(row, width))
    print(_format(["total", ""] + [human(totals[c]) for c in columns]
                  + [human(sum(totals.values()))], width))
    if any(row[1].endswith("*") for row in rows):
        print("* chosen by the preset or --rom-variant")
    if missing:
        print(f"Missing on the source: {', '.join(missing)}")
    if plan:
        for line in not_copied(plan):
            print(line)
    if plan and destination:
        needs = space.needed(plan, measured, destination)
        free = destination.free_bytes(split_remote(plan.destination)[1])
        print(space.fit(needs, free, plan.destination)[0])
    return 0


def _sources(selection: Selection, source_config: SourceConfig, plan: CopyPlan | None
             ) -> dict[System, dict[str, list[str]]]:
    """System -> column -> the source paths it adds up."""
    found: dict[System, dict[str, list[str]]] = {system: {} for system in selection.systems}
    if plan:
        for transfer in plan.transfers:
            found[transfer.system].setdefault(transfer.phase, []).append(transfer.source)
        return found
    for system in selection.systems:
        rom_dir = source_config.rom_dir(system, selection.variants.get(system))
        bios_dir = source_config.bios_dir(system)
        if rom_dir:
            found[system]["roms"] = [rom_dir + "/"]
        if bios_dir:
            found[system]["bios"] = [bios_dir + "/"]
    return found


def _cell(value: int | str | None) -> str:
    if value is None:
        return "-"
    return value if isinstance(value, str) else human(value)


def _format(cells: list[str], width: int) -> str:
    system, variant, *sizes = cells
    return f"{system:<{width}}  {variant:<10}" + "".join(f"{size:>11}" for size in sizes)
