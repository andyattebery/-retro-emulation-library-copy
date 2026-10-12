"""The copy, planned: every transfer a run makes, in order, and every system a phase skips and why.

`build` is pure -- it reads the selection, the layout and the source config and touches nothing --
so the same plan is what a dry run shows, what the space check measures, what `sizes` adds up and
what a run copies. `run` is the one reader that copies.
"""

from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath

from library.exclusions import EXCLUDED
from library.layouts import LibraryLayout
from library.selection import Selection
from library.source_config import SourceConfig
from library.systems import System
from library.transport import AdbCopy, Measure, Rsync

# The three phases, in the order they run, keyed by the name `--only` accepts.
PHASES = ("bios", "roms", "media")

# Why a phase skips a system, in the order they are reported.
NO_BIOS_SOURCE = "no BIOS source"
NO_BIOS_DIR = "no BIOS dir in this layout"
NO_ROMS = "no source ROMs"
NOT_IN_LAYOUT = "not in this layout"
# A source the config names that is not on the source machine, by phase: found when a run
# measures its sources, so a dry run, which contacts nothing, cannot know.
MISSING = {"bios": "BIOS missing on the source", "roms": "ROMs missing on the source",
           "media": "media missing on the source"}
# Over adb: media whose storage cannot take all of it is not copied at all (see `storages`).
NO_ROOM_FOR_MEDIA = "no room for media"
REASONS = (NO_BIOS_SOURCE, NO_BIOS_DIR, NO_ROMS, NOT_IN_LAYOUT, *MISSING.values(),
           NO_ROOM_FOR_MEDIA)


@dataclass(frozen=True)
class Transfer:
    """One rsync, or over adb one stream: the contents of `source` (a path on the source machine,
    ending in `/`) into `destination`."""

    phase: str
    system: System
    source: str
    destination: str


@dataclass(frozen=True)
class Skip:
    phase: str
    system: System
    reason: str


@dataclass(frozen=True)
class CopyPlan:
    selector: str
    layout: LibraryLayout
    destination: str
    systems: list[System]
    transfers: list[Transfer] = field(default_factory=list)
    skips: list[Skip] = field(default_factory=list)
    # System -> (variant, where the choice came from), for non-default choices only.
    variants: dict[System, tuple[str, str]] = field(default_factory=dict)

    def skipped(self) -> dict[str, list[System]]:
        """Reason -> the systems skipped for it, reasons in report order, each system once.

        A system the layout does not hold is listed only as that: that it also has no BIOS
        source, or no BIOS dir, says nothing more about it.
        """
        absent = {skip.system for skip in self.skips if skip.reason == NOT_IN_LAYOUT}
        grouped: dict[str, list[System]] = {}
        for reason in REASONS:
            for skip in self.skips:
                if skip.reason != reason or (reason != NOT_IN_LAYOUT and skip.system in absent):
                    continue
                if skip.system not in grouped.setdefault(reason, []):
                    grouped[reason].append(skip.system)
        return {reason: systems for reason, systems in grouped.items() if systems}


def build(selection: Selection, layout: LibraryLayout, source_config: SourceConfig,
          destination: str, selector: str, phases: tuple[str, ...] = PHASES) -> CopyPlan:
    """The plan for copying a selection into a layout, for the phases asked for."""
    plan = CopyPlan(selector, layout, destination, list(selection.systems))
    for system, variant in selection.variants.items():
        if not source_config.is_default_variant(system, variant):
            plan.variants[system] = (variant, selection.origins.get(system, "chosen"))
    for phase in PHASES:
        if phase not in phases:
            continue
        for system in selection.systems:
            _plan_phase(plan, phase, system, selection.variants.get(system), layout,
                        source_config)
    return plan


def _plan_phase(plan: CopyPlan, phase: str, system: System, variant: str | None,
                layout: LibraryLayout, source_config: SourceConfig) -> None:
    def skip(reason: str) -> None:
        plan.skips.append(Skip(phase, system, reason))

    def transfer(source: str, destination: str) -> None:
        plan.transfers.append(Transfer(phase, system, source, destination))

    if phase == "bios":
        source = source_config.bios_dir(system)
        if source is None:
            return skip(NO_BIOS_SOURCE)
        destinations = layout.bios_directories(system)
        if not destinations:
            return skip(NO_BIOS_DIR)
        # Every directory, not the first. ROCKNIX reads PlayStation 2's BIOS from both
        # `pcsx2/bios` and `aethersx2/bios`, so copying to one leaves the other emulator without.
        for destination in destinations:
            transfer(source + "/", destination + "/")
        return

    source = source_config.rom_dir(system, variant)
    if source is None:
        # Artwork too: it would be for games that are not on the card.
        return skip(NO_ROMS)
    if phase == "roms":
        destinations = layout.roms_directories(system)
        if not destinations:
            return skip(NOT_IN_LAYOUT)
        # One folder can take several systems (rsync without --delete leaves the others' files
        # alone), and one system can go to several folders.
        for destination in destinations:
            transfer(source + "/", destination)
        return

    if not layout.media_source:
        return
    if not layout.roms_directories(system):
        return skip(NOT_IN_LAYOUT)
    root = source_config.artwork_root(layout.media_source)
    for name, destination in layout.media_dirs(system):
        transfer(str(PurePosixPath(root) / name) + "/", destination + "/")


def without_missing(plan: CopyPlan, measured: dict[str, Measure | None]) -> CopyPlan:
    """The plan less every transfer whose source the source machine does not have, each listed as
    skipped for that reason. Skipped, not failed: it is not a transfer that went wrong."""
    missing = [t for t in plan.transfers if measured.get(t.source) is None]
    if not missing:
        return plan
    return replace(plan, transfers=[t for t in plan.transfers if t not in missing],
                   skips=plan.skips + [Skip(t.phase, t.system, MISSING[t.phase]) for t in missing])


# ---------------------------------------------------------------------------------------------
# Reading a plan


def header(plan: CopyPlan, source_label: str, device: str | None = None,
           where: str | None = None) -> list[str]:
    """What a run is, and what it leaves out: printed before anything else. `where` is the
    destination as given, when the plan's own is one of several (over adb, one per storage)."""
    on = f" on {device}" if device else ""
    lines = [f"{plan.selector} from {source_label} into {plan.layout.name} at "
             f"{where or plan.destination}{on}: {len(plan.systems)} systems, "
             f"{len(plan.transfers)} transfers."]
    return lines + not_copied(plan)


def not_copied(plan: CopyPlan) -> list[str]:
    skipped = plan.skipped()
    if not skipped:
        return []
    return ["Not copied:"] + [
        f"  {reason} ({len(systems)}): {', '.join(s.value for s in systems)}"
        for reason, systems in skipped.items()
    ]


def variant_line(plan: CopyPlan, system: System) -> str:
    variant, origin = plan.variants[system]
    return f"{system.value}: `{variant}` set ({origin})"


def describe(plan: CopyPlan) -> list[str]:
    """The dry run's view: the excludes once, then each system with its transfers."""
    lines = [f"Excluded everywhere: {' '.join(EXCLUDED)}"]
    for system in plan.systems:
        transfers = [t for t in plan.transfers if t.system == system]
        if not transfers:
            continue
        lines.append("")
        lines.append(variant_line(plan, system) if system in plan.variants else system.value)
        lines += [f"  {t.phase:<6} {t.source} -> {t.destination}" for t in transfers]
    return lines


def run(plan: CopyPlan, copier: Rsync | AdbCopy, announce: bool) -> None:
    """Every transfer, in order. `announce` prints `[n/m] phase system -> destination` before
    each one; a dry run's printed commands need no announcement."""
    noted: set[System] = set()
    for number, transfer in enumerate(plan.transfers, start=1):
        if transfer.phase == "roms" and transfer.system in plan.variants \
                and transfer.system not in noted:
            noted.add(transfer.system)
            # Flushed: it must land beside the transfer it describes, ahead of the copy's output.
            print(variant_line(plan, transfer.system), flush=True)
        if announce:
            print(f"[{number}/{len(plan.transfers)}] {transfer.phase} {transfer.system.value} "
                  f"-> {transfer.destination}", flush=True)
        copier.copy(transfer.source, transfer.destination)
