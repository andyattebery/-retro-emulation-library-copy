"""`copy --json`: what a copy onto an Android device would do, as one JSON document for another
program to read. `docs/report.md` describes it field by field; `FORMAT` counts its versions.

It is a view of the same plan a copy runs, and compares the two sides as a copy does (`lacking`), so
what it says is still to send is what a copy sends. Whether that fits is left to the reader: the
document holds what each storage has free and keeps free, and no media is left out for room.
"""

import json

from library import copy_plan
from library.android_config import AndroidConfig
from library.copy_plan import CopyPlan, Transfer
from library.errors import LibraryError
from library.selection import Selection
from library.source_config import SourceConfig
from library.transport import AdbPlace, Measure, Place, UnreachableError, lacking

FORMAT = 1


def show(plan: CopyPlan, selection: Selection, source_config: SourceConfig, source: Place,
         device: AdbPlace, storages: dict[str, str], on: dict[str, str], under: str,
         android: AndroidConfig) -> int:
    """Print the report. Each side's folders are listed in one round trip, however many there are;
    the device is then asked what each storage has free, and what macOS left on it."""
    variants = {t.system: _variants(t, source_config) for t in plan.transfers if t.phase == "roms"}
    sources = [t.source for t in plan.transfers] + [
        path for directories in variants.values() for path in directories.values()]
    held = source.listings(sources)
    plan = copy_plan.without_missing(plan, {path: _measured(files)
                                            for path, files in held.items()})
    present = device.listings([t.destination for t in plan.transfers])

    def transfer(t: Transfer) -> dict:
        wanted = held[t.source]
        send = lacking(wanted, present[t.destination] or {})
        entry = {"kind": t.phase, "system": t.system.value, "storage": on[t.phase],
                 "to": t.destination.rstrip("/")}
        if t.phase == "roms":
            entry["variant"] = _chosen(t, selection, source_config)
            entry["variants"] = {name: _bytes(held[path])
                                 for name, path in variants[t.system].items()}
        entry |= {"files": len(wanted), "bytes": _bytes(wanted),
                  "send": {"files": len(send), "bytes": sum(wanted[name] for name in send)}}
        if t.phase == "bios":
            entry["names"] = {name.removeprefix("./"): size for name, size in wanted.items()}
        return entry

    skipped = dict.fromkeys((skip.phase, skip.system.value, skip.reason) for skip in plan.skips)
    _print({
        "format": FORMAT,
        "device": {"serial": device.serial, "model": device.model},
        "storages": {name: {"root": root, "free": device.free_bytes(root),
                            "keep_free": android.keep_free[name]}
                     for name, root in storages.items()},
        "transfers": [transfer(t) for t in plan.transfers],
        "not_copied": [{"kind": kind, "system": system, "reason": reason}
                       for kind, system, reason in skipped],
        "macos_files": len(device.droppings(storages, under)),
    })
    return 0


def refuse(error: LibraryError) -> None:
    """Print, in place of the report, why there is none: `unreachable` when a machine could not be
    reached, and the same command can work once it is back; `refused` when something has to be put
    right first."""
    why = "unreachable" if isinstance(error, UnreachableError) else "refused"
    _print({"format": FORMAT, "refused": {"why": why, "message": str(error)}})


def _print(document: dict) -> None:
    print(json.dumps(document, indent=2))


def _variants(transfer: Transfer, source_config: SourceConfig) -> dict[str, str]:
    """Every variant the source config offers of a system's ROMs, and its directory, spelled as the
    plan spells a source."""
    return {name: source_config.rom_dir(transfer.system, name) + "/"
            for name in source_config.roms_subdirs[transfer.system].names}


def _chosen(transfer: Transfer, selection: Selection, source_config: SourceConfig) -> str:
    return (selection.variants.get(transfer.system)
            or source_config.roms_subdirs[transfer.system].default)


def _measured(files: dict[str, int] | None) -> Measure | None:
    return None if files is None else Measure(len(files), sum(files.values()))


def _bytes(files: dict[str, int] | None) -> int | None:
    return None if files is None else sum(files.values())
