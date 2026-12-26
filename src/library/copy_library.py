"""`copy-library`: BIOS, ROMs and media, from the source machine into a library layout.

The parser and one function per subcommand. Every refusal anywhere below is a `LibraryError`,
printed here once: a message and exit 1, never a traceback. Ctrl-C ends any of them the same way,
with one line.
"""

import argparse
import sys
import time

from library import check, clean, copy_plan, leftovers, report, sizes, space, storages
from library.android_config import STORAGES, AndroidConfig
from library.copy_plan import PHASES, CopyPlan
from library.errors import LibraryError
from library.layouts import layout_names, open_layout
from library.paths import ANDROID_CONFIG_FILE, SOURCE_CONFIG_FILE, SYSTEM_PRESETS_FILE
from library.presets import ALL_SYSTEMS, Presets
from library.selection import Selection, select
from library.source_config import SourceConfig
from library.systems import System
from library.transport import AdbCopy, DestinationError, Place, Rsync, ready_device
from library.units import elapsed

SELECTOR_HELP = (f"a preset from config/system_presets.yaml (level-1..level-5, or 1-5 for short), "
                 f"`{ALL_SYSTEMS}` for every system, or one or more systems, separated by commas "
                 "(e.g. nintendo_snes,sega_saturn); `copy-library presets` lists the presets")
ROM_VARIANT_HELP = ("take one system's ROMs from a named variant in source_config.yaml, beating "
                    "the preset; repeat for several (e.g. nintendo_gamecube=minimal)")

# The exit code when Ctrl-C ends a run, as a shell gives for a program SIGINT ended.
STOPPED = 130


def build_parser() -> argparse.ArgumentParser:
    """The CLI, split out so tests exercise the real parser rather than a copy of it.

    A test that rebuilt the arguments would keep passing if `--only` reverted to argparse's
    default `store`, which is the exact regression it is there to catch.
    """
    parser = argparse.ArgumentParser(
        prog="copy-library",
        description="Copy BIOS, ROMs and media from the source machine into a library layout.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")
    layouts = layout_names()

    def add_layout(command: argparse.ArgumentParser) -> None:
        command.add_argument("layout", type=str.lower, choices=layouts, metavar="layout",
                             help=f"the library layout: {', '.join(layouts)}")

    def add_device(command: argparse.ArgumentParser) -> None:
        where = command.add_mutually_exclusive_group()
        where.add_argument("--device", metavar="HOST",
                           help="the destination is on this machine, reached over ssh; "
                                "without it, on this computer")
        where.add_argument("--adb", action="store_true",
                           help="the destination is the Android device adb reaches (with "
                                "several, the one ANDROID_SERIAL names): ROMs and BIOS on its "
                                "SD card, media where config/android.yaml says")

    def add_android(command: argparse.ArgumentParser) -> None:
        """What config/android.yaml says, said for one run."""
        command.add_argument("--esde-dir", choices=STORAGES,
                             help="with --adb: the storage that holds ES-DE's own folder, where "
                                  "its media goes, instead of the one config/android.yaml names")
        command.add_argument("--keep-free-gb", action="append", metavar="STORAGE=GB",
                             help="with --adb: leave this many GB free on `internal` or `sd`, "
                                  "instead of what config/android.yaml says; repeat for both "
                                  "(e.g. sd=10)")

    def add_selection(command: argparse.ArgumentParser) -> None:
        command.add_argument("selector", help=SELECTOR_HELP)
        command.add_argument("--rom-variant", action="append", metavar="SYSTEM=VARIANT",
                             help=ROM_VARIANT_HELP)

    copy = commands.add_parser("copy", help="copy a selection into a library layout",
                               description="Copy a selection's BIOS, ROMs and media.")
    add_layout(copy)
    copy.add_argument("destination",
                      help="the root to fill: a mounted card, a folder on the --device, or with "
                           "--adb a folder on each of the device's storages (/ for their roots)")
    add_selection(copy)
    add_device(copy)
    add_android(copy)
    # Two different questions, and asking both at once is a contradiction rather than a
    # combination, so argparse refuses it and says so itself.
    previews = copy.add_mutually_exclusive_group()
    previews.add_argument("--dry-run", action="store_true",
                          help="show the plan -- what goes where -- and contact nothing")
    previews.add_argument("--rsync-dry-run", action="store_true",
                          help="run rsync with its own --dry-run: connect and list which files "
                               "would transfer")
    copy.add_argument("--json", action="store_true",
                      help="with --adb --rsync-dry-run: print what a copy would do as one JSON "
                           "document (docs/report.md), for another program to read")
    copy.add_argument("--only", choices=PHASES, action="append",
                      help="copy only this kind of file; repeat to select several")
    copy.add_argument("--verbose", action="store_true",
                      help="print each exact rsync command, and rsync's file list")
    copy.add_argument("--force", action="store_true",
                      help="copy even if the selection does not fit the destination")

    sizes_command = commands.add_parser(
        "sizes", help="what a selection needs, per system, measured on the source machine")
    add_selection(sizes_command)
    sizes_command.add_argument("--layout", type=str.lower, choices=layouts, metavar="LAYOUT",
                               help="count what this layout receives, media included")
    sizes_command.add_argument("--destination",
                               help="a mounted card, or a folder on the --device: say whether "
                                    "the selection fits it (needs --layout)")
    add_device(sizes_command)
    add_android(sizes_command)

    commands.add_parser("presets", help="list the presets, their systems and variants")

    leftovers_command = commands.add_parser(
        "leftovers", help="what is on a card that a selection does not send (removes nothing)")
    add_layout(leftovers_command)
    leftovers_command.add_argument("destination", help="the card's root, or a folder on the --device")
    add_selection(leftovers_command)
    add_device(leftovers_command)

    commands.add_parser(
        "check", help="does every directory source_config.yaml names exist, and hold files?")

    clean_command = commands.add_parser("clean", help="remove what macOS left on a card")
    clean_command.add_argument("directory",
                               help="the mounted card, or any local directory; with --adb, a "
                                    "folder on each of the device's storages (/ for their roots)")
    clean_command.add_argument("--yes", action="store_true",
                               help="remove what it lists; without it, only list")
    # There is no card to eject from a device adb reaches, so argparse refuses the pair.
    card_or_device = clean_command.add_mutually_exclusive_group()
    card_or_device.add_argument("--eject", action="store_true",
                                help="eject the card once it is clean")
    card_or_device.add_argument("--adb", action="store_true",
                                help="clean the Android device adb reaches, card and internal "
                                     "storage, apart from the apps' own `Android` folders")

    systems_command = commands.add_parser("systems", help="list every system value")
    systems_command.add_argument("--variants", action="store_true",
                                 help="with each system's ROM variants from source_config.yaml")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Main entry point."""
    args = build_parser().parse_args(argv)
    # What reads the JSON reads all of stdout, so nothing but the document goes there.
    as_json = getattr(args, "json", False)
    try:
        return COMMANDS[args.command](args)
    except LibraryError as error:
        if as_json:
            report.refuse(error)
        else:
            print(error)
        return 1
    except KeyboardInterrupt:
        copying = args.command == "copy" and not (args.dry_run or args.rsync_dry_run)
        print("Stopped." + (" Every file already copied stays; the same command again copies the "
                            "rest." if copying else ""),
              file=sys.stderr if as_json else sys.stdout)
        return STOPPED


def _copy(args: argparse.Namespace) -> int:
    if args.json and not (args.adb and args.rsync_dry_run):
        raise LibraryError("copy --json needs --adb and --rsync-dry-run: it reports what a copy "
                           "onto an Android device would do.")
    _only_with_adb(args)
    source_config = SourceConfig.load(SOURCE_CONFIG_FILE)
    presets = Presets.load(SYSTEM_PRESETS_FILE)
    layout = open_layout(args.layout, args.destination)
    selection = select(args.selector, args.rom_variant, presets, source_config)
    phases = tuple(phase for phase in PHASES if args.only is None or phase in args.only)
    if args.adb:
        return _copy_over_adb(args, source_config, selection, layout.media_source, phases)
    rsync = Rsync(source_config.source_host, args.device, dry_run=args.dry_run,
                  rsync_dry_run=args.rsync_dry_run, verbose=args.verbose)
    # A dry run contacts nothing: only this computer's rsync is asked, and a device is not asked
    # whether the destination exists.
    rsync.require(contact=not args.dry_run)
    destination = _destination(args.destination, args.device, contact=not args.dry_run)
    plan = copy_plan.build(selection, layout, source_config, args.destination, args.selector,
                           phases)
    source = Place(source_config.source_host)
    measured = {}
    if not args.dry_run:
        # Measured before anything is shown, so a source that is not there is skipped and listed
        # with the rest, and the space check counts only what will be sent.
        print(f"Measuring the sources on {source.label}...", flush=True)
        measured = space.source_sizes(plan, source)
        plan = copy_plan.without_missing(plan, measured)
    for line in copy_plan.header(plan, source.label, args.device):
        print(line)

    if args.dry_run:
        if args.verbose:
            copy_plan.run(plan, rsync, announce=False)
        else:
            print()
            for line in copy_plan.describe(plan):
                print(line)
        return 0

    if not args.rsync_dry_run:
        needs = space.needed(plan, measured, destination)
        line, fits = space.fit(needs, destination.free_bytes(args.destination),
                               _where(args.destination, args.device))
        if not fits and not args.force:
            raise DestinationError(f"{line} --force to copy anyway.")
        print(line + ("" if fits else " Copying anyway (--force)."))
        # Made here, in one go, rather than by rsync's --mkpath, which the far end's rsync
        # would have to understand.
        destination.make_dirs([transfer.destination for transfer in plan.transfers])

    started = time.monotonic()
    print()
    copy_plan.run(plan, rsync, announce=True)
    return _ending(args, plan, rsync, started, clean_next=args.device is None)


def _copy_over_adb(args: argparse.Namespace, source_config: SourceConfig, selection: Selection,
                   media_source: str, phases: tuple[str, ...]) -> int:
    """`copy --adb`: `_copy`'s steps, with each kind on its storage of the device (`storages`)."""
    under = storages.folder(args.destination)
    android = _android(args)
    copier = AdbCopy(source_config.source_host, dry_run=args.dry_run,
                     rsync_dry_run=args.rsync_dry_run, verbose=args.verbose)
    device = copier.require(contact=not args.dry_run)
    # A dry run asks the device nothing, so it names the storages, assuming a card.
    found = storages.SYMBOLIC if args.dry_run else copier.device.storages()
    on, roots = _placed(found, media_source, android, phases, under)
    if not args.dry_run:
        storages.check_folders(copier.device, roots, phases)
    plan = storages.build(selection, args.layout, source_config, args.selector, phases, roots)
    source = Place(source_config.source_host)
    if args.json:
        return report.show(plan, selection, source_config, source, copier.device, found, on, under,
                           android)
    room = None
    if not args.dry_run:
        print(f"Measuring the sources on {source.label}...", flush=True)
        measured = space.source_sizes(plan, source)
        plan = copy_plan.without_missing(plan, measured)
        room = storages.room(plan, measured, copier.device, found, on, android)
        plan = room.plan
    lines = copy_plan.header(plan, source.label, f"{device or 'an Android device'} over adb",
                             where=args.destination)
    lines[1:1] = storages.describe(on, roots, phases, bool(media_source), offline=args.dry_run)
    for line in lines:
        print(line)

    if args.dry_run:
        # No commands, even with --verbose: they need the device's paths, and a dry run does not
        # ask for them.
        print()
        for line in copy_plan.describe(plan):
            print(line)
        return 0

    if room.roms_line and not args.rsync_dry_run:
        if not room.fits and not args.force:
            raise DestinationError(f"{room.roms_line} --force to copy anyway.")
        print(room.roms_line + ("" if room.fits else " Copying anyway (--force)."))
    if room.media_line:
        print(room.media_line)
    if not args.rsync_dry_run:
        copier.device.make_dirs([transfer.destination for transfer in plan.transfers])

    started = time.monotonic()
    print()
    copy_plan.run(plan, copier, announce=True)
    return _ending(args, plan, copier, started, clean_next=False)


def _only_with_adb(args: argparse.Namespace) -> None:
    """The flags that stand in for config/android.yaml, which only a run with --adb reads."""
    if (args.esde_dir or args.keep_free_gb) and not args.adb:
        raise LibraryError("--esde-dir and --keep-free-gb are about an Android device's storages: "
                           "they need --adb.")


def _android(args: argparse.Namespace) -> AndroidConfig:
    return AndroidConfig.load(ANDROID_CONFIG_FILE).for_this_run(args.esde_dir, args.keep_free_gb)


def _placed(found: dict[str, str], media_source: str, android: AndroidConfig,
            phases: tuple[str, ...], under: str):
    """Where each phase goes on the device, and the `{dst}` it is filled with there."""
    on = storages.where(found, media_source, android, phases)
    return on, storages.roots(found, on, under)


def _ending(args: argparse.Namespace, plan: CopyPlan, copier: Rsync | AdbCopy, started: float,
            clean_next: bool) -> int:
    """The summary, and the exit code: 1 if anything failed."""
    done = copier.ran - len(copier.failed)
    print(f"\nDone in {elapsed(time.monotonic() - started)}: {done} of {len(plan.transfers)} "
          f"transfers {'listed' if args.rsync_dry_run else 'copied'}.")
    for line in copy_plan.not_copied(plan):
        print(line)
    if copier.failed:
        print(f"{len(copier.failed)} of {copier.ran} {copier.what} failed:")
        for path, reason in copier.failed:
            print(f"  {reason}: {path}")
    if clean_next and not args.rsync_dry_run:
        print(f"Next: copy-library clean {args.destination} --yes --eject")
    return 1 if copier.failed else 0


def _sizes(args: argparse.Namespace) -> int:
    if args.destination and not args.layout:
        raise LibraryError("sizes --destination needs --layout: what lands on a card depends on "
                           "the layout.")
    if args.adb and not args.destination:
        raise LibraryError("sizes --adb needs --destination: the folder on each of the device's "
                           "storages, / for their roots.")
    _only_with_adb(args)
    source_config = SourceConfig.load(SOURCE_CONFIG_FILE)
    selection = select(args.selector, args.rom_variant, Presets.load(SYSTEM_PRESETS_FILE),
                       source_config)
    source = Place(source_config.source_host)
    plan = fit = None
    if args.adb:
        under = storages.folder(args.destination)
        android = _android(args)
        copier = AdbCopy(source_config.source_host)
        copier.require(contact=True)
        found = copier.device.storages()
        on, roots = _placed(found, open_layout(args.layout, "/").media_source, android, PHASES,
                            under)
        storages.check_folders(copier.device, roots, PHASES)
        plan = storages.build(selection, args.layout, source_config, args.selector, PHASES,
                              roots)

        def fit(measured):
            room = storages.room(plan, measured, copier.device, found, on, android)
            return [line for line in (room.roms_line, room.media_line) if line]
        return sizes.show(selection, source_config, source, plan, fit)

    if args.layout:
        layout = open_layout(args.layout, args.destination or "/")
        plan = copy_plan.build(selection, layout, source_config, args.destination or "",
                               args.selector)
    if args.destination:
        destination = _destination(args.destination, args.device, contact=True)

        def fit(measured):
            needs = space.needed(plan, measured, destination)
            return [space.fit(needs, destination.free_bytes(plan.destination),
                              plan.destination)[0]]
    return sizes.show(selection, source_config, source, plan, fit)


def _presets(_args: argparse.Namespace) -> int:
    presets = Presets.load(SYSTEM_PRESETS_FILE)
    width = max(len(name) for name in presets.names())
    for preset in presets:
        print(f"{preset.name:<{width}}  {len(preset.systems):>2} systems  {preset.description}")
        if preset.rom_variants:
            chosen = ", ".join(f"{s.value}={v}" for s, v in preset.rom_variants.items())
            print(f"{'':<{width}}  {'':>10}  variants: {chosen}")
    return 0


def _leftovers(args: argparse.Namespace) -> int:
    source_config = SourceConfig.load(SOURCE_CONFIG_FILE)
    layout = open_layout(args.layout, args.destination)
    selection = select(args.selector, args.rom_variant, Presets.load(SYSTEM_PRESETS_FILE),
                       source_config)
    if args.adb:
        under = storages.folder(args.destination)
        android = AndroidConfig.load(ANDROID_CONFIG_FILE)
        copier = AdbCopy(source_config.source_host)
        copier.require(contact=True)
        on, roots = _placed(copier.device.storages(), layout.media_source, android, ("roms",),
                            under)
        storages.check_folders(copier.device, roots, ("roms",))
        plan = storages.build(selection, args.layout, source_config, args.selector, ("roms",),
                              roots)
        lister, destination = copier, copier.device
    else:
        lister = Rsync(source_config.source_host, args.device)
        lister.require(contact=True)
        destination = _destination(args.destination, args.device, contact=True)
        plan = copy_plan.build(selection, layout, source_config, args.destination, args.selector,
                               ("roms",))
    # A dir whose source is missing will be sent nothing, so it counts as unfilled -- and rsync is
    # not asked to compare it against a source that is not there.
    plan = copy_plan.without_missing(
        plan, space.source_sizes(plan, Place(source_config.source_host)))
    return leftovers.report(plan, lister, destination)


def _check(_args: argparse.Namespace) -> int:
    return check.check(SourceConfig.load(SOURCE_CONFIG_FILE))


def _clean(args: argparse.Namespace) -> int:
    # Reads no config: `clean` uses none, so a mistake in one must not stop it.
    if args.adb:
        if not args.directory:
            # An unset variable in a script, which must not mean all of both storages.
            raise LibraryError("clean --adb needs a folder on the device's storages, or / for all "
                               "of both.")
        under = storages.folder(args.directory)
        return clean.clean_device(ready_device("find du rm"), under, args.yes)
    return clean.clean(args.directory, args.yes, args.eject)


def _systems(args: argparse.Namespace) -> int:
    if not args.variants:
        for value in sorted(s.value for s in System):
            print(value)
        return 0
    entries = SourceConfig.load(SOURCE_CONFIG_FILE).roms_subdirs
    width = max(len(s.value) for s in System)
    for system in sorted(System, key=lambda s: s.value):
        entry = entries.get(system)
        variants = ("no ROM source" if entry is None else
                    ", ".join(f"{n} (default)" if n == entry.default else n for n in entry.names))
        print(f"{system.value:<{width}}  {variants}")
    return 0


def _destination(destination: str, device: str | None, contact: bool) -> Place:
    """The destination's machine, once its root is known to exist. On this computer it is always
    checked; on a device only when `contact` allows asking it."""
    place = Place(device)
    if (device is None or contact) and not place.is_dir(destination):
        where = _where(destination, device)
        raise DestinationError(f"{where} does not exist" + (" -- is the card mounted?"
                                                            if device is None else "."))
    return place


def _where(destination: str, device: str | None) -> str:
    return f"{destination} on {device}" if device else destination


COMMANDS = {"copy": _copy, "sizes": _sizes, "presets": _presets, "leftovers": _leftovers,
            "check": _check, "clean": _clean, "systems": _systems}


if __name__ == "__main__":
    sys.exit(main())
