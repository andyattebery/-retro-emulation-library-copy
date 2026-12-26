"""Where a copy over adb puts each kind of file on an Android device, and whether it fits.

A device has internal storage and, maybe, an SD card. ROMs and BIOS go on the card, or on internal
storage when there is none; ES-DE's media goes on the storage `config/android.yaml` names as
`esde_dir`. ES-DE reads one ROM folder and one media folder, so a kind is never split between the
two. The destination argument is a folder under each storage's root.

Each kind is planned under its own storage, and the halves joined: media is the last phase, so the
joined plan is in a single build's order and groups what it skips the same way. Then the room on
each storage decides whether the media goes at all.
"""

from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from library import copy_plan, space
from library.android_config import AndroidConfig
from library.copy_plan import NO_ROOM_FOR_MEDIA, CopyPlan, Skip
from library.layouts import open_layout
from library.selection import Selection
from library.source_config import SourceConfig
from library.transport import AdbPlace, DestinationError, Measure

LABELS = {"internal": "internal storage", "sd": "the SD card"}
# A dry run's storages: it does not ask the device, so it names them instead of their roots.
SYMBOLIC = {"internal": "<internal>", "sd": "<sd>"}


@dataclass(frozen=True)
class Room:
    """Whether a plan fits the device. `plan` is the plan less its media when the media has no
    room; `fits` is whether the ROMs and BIOS do, which a run refuses without (unless --force)."""

    plan: CopyPlan
    roms_line: str | None
    media_line: str | None
    fits: bool


def folder(destination: str) -> str:
    """The destination argument as a folder under each storage's root, spelled one way, without a
    slash at either end: `/` is the root itself, and `./ROMs//snes/` is `ROMs/snes`. `..` would
    climb out of the storage."""
    if ".." in PurePosixPath(destination).parts:
        raise DestinationError(f"{destination} climbs out of the storage: give a folder under its "
                               "root, or / for the root itself.")
    return "/".join(PurePosixPath(destination.strip("/")).parts)


def where(found: dict[str, str], media_source: str, config: AndroidConfig,
          phases: tuple[str, ...]) -> dict[str, str]:
    """Phase -> the storage it goes on: ROMs and BIOS on the card, or on internal storage when
    there is none; ES-DE's media on the storage `esde_dir` names; any other layout's media, which
    lives beside the ROMs, with them."""
    roms = "sd" if "sd" in found else "internal"
    media = config.esde_dir if media_source == "esde" else roms
    if media_source and "media" in phases and media not in found:
        raise DestinationError("ES-DE's folder is said to be on the SD card (`esde_dir: sd` in "
                               "config/android.yaml, or --esde-dir), and the device has none.")
    return {"bios": roms, "roms": roms, "media": media}


def roots(found: dict[str, str], on: dict[str, str], under: str) -> dict[str, str]:
    """Phase -> `{dst}` for it: its storage's root, and the destination folder under that."""
    return {phase: found[storage] + (f"/{under}" if under else "")
            for phase, storage in on.items() if storage in found}


def check_folders(device: AdbPlace, roots: dict[str, str], phases: tuple[str, ...]) -> None:
    """The destination folder must exist on each storage the run writes to, as a card must be
    mounted: a mistyped folder would otherwise start a tree of its own."""
    for root in dict.fromkeys(roots[phase] for phase in phases if phase in roots):
        if not device.is_dir(root):
            raise DestinationError(f"{root} does not exist on {device.label}: make it first, or "
                                   "give / for the storage's root.")


def build(selection: Selection, layout_name: str, source_config: SourceConfig, selector: str,
          phases: tuple[str, ...], roots: dict[str, str]) -> CopyPlan:
    """The plan for these phases: BIOS and ROMs filled under their root, media under its own, as
    two builds joined. The plan's layout and destination are the ROMs', which `leftovers`
    reads."""
    first = tuple(phase for phase in phases if phase != "media")
    plan = copy_plan.build(selection, open_layout(layout_name, roots["roms"]), source_config,
                           roots["roms"], selector, first)
    if "media" not in phases:
        return plan
    media = copy_plan.build(selection, open_layout(layout_name, roots["media"]), source_config,
                            roots["media"], selector, ("media",))
    return replace(plan, transfers=plan.transfers + media.transfers,
                   skips=plan.skips + media.skips)


def describe(on: dict[str, str], roots: dict[str, str], phases: tuple[str, ...], media: bool,
             offline: bool = False) -> list[str]:
    """The header's lines naming each kind's storage. Offline, the card is assumed: a dry run
    does not ask whether there is one."""
    lines = []
    if "bios" in phases or "roms" in phases:
        lines.append(f"  ROMs and BIOS: {LABELS[on['roms']]}, {roots['roms']}"
                     + (" (internal storage on a device without one)" if offline else ""))
    if media and "media" in phases:
        lines.append(f"  media: {LABELS[on['media']]}, {roots['media']}")
    return lines


def room(plan: CopyPlan, measured: dict[str, Measure | None], device: AdbPlace,
         found: dict[str, str], on: dict[str, str], config: AndroidConfig) -> Room:
    """Whether the plan fits. ROMs and BIOS are measured first, against their storage's free
    space less what it keeps free. Media gets the room they leave on its storage: when not all
    of it fits, none of it is copied, and each of its transfers is skipped as `no room for
    media`."""
    def needed(transfers):
        return space.needed(replace(plan, transfers=transfers), measured, device) \
            if transfers else 0

    kept = [t for t in plan.transfers if t.phase != "media"]
    media = [t for t in plan.transfers if t.phase == "media"]
    roms_line, fits, taken = None, True, 0
    if kept:
        storage = on["roms"]
        taken = needed(kept)
        line, fits = space.fit(taken, device.free_bytes(found[storage]), LABELS[storage],
                               config.keep_free[storage])
        roms_line = f"ROMs and BIOS -- {line}"
    if not media:
        return Room(plan, roms_line, None, fits)

    storage = on["media"]
    shared = storage == on["roms"]
    # Measured together with what shares its storage, less that measured alone: where media goes
    # into the ROM folders (Batocera's way), what a folder already holds is subtracted once.
    together = [t for t in plan.transfers if on[t.phase] == storage]
    need = needed(together) - needed([t for t in together if t.phase != "media"])
    free = max(0, device.free_bytes(found[storage]) - (taken if shared else 0))
    line, media_fits = space.fit(need, free, LABELS[storage] + (" after ROMs and BIOS"
                                                                  if shared else ""),
                                 config.keep_free[storage])
    if media_fits:
        return Room(plan, roms_line, f"Media -- {line}", fits)
    dropped = replace(plan, transfers=kept,
                      skips=plan.skips + [Skip(t.phase, t.system, NO_ROOM_FOR_MEDIA)
                                          for t in media])
    return Room(dropped, roms_line, f"Media -- {line} No media is copied.", fits)
