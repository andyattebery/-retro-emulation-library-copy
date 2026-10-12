"""`copy-library`: BIOS, ROMs and media, from the source machine into a library layout.

The parser and one function per subcommand. Every refusal anywhere below is a `LibraryError`,
printed here once: a message and exit 1, never a traceback.
"""

import argparse
import sys
import time

from library import check, clean, copy_plan, leftovers, sizes, space
from library.copy_plan import PHASES
from library.errors import LibraryError
from library.library_layouts import layout_names, open_layout
from library.paths import SOURCE_CONFIG_FILE, SYSTEM_PRESETS_FILE
from library.presets import ALL_SYSTEMS, Presets
from library.selection import select
from library.source_config import SourceConfig
from library.systems import System
from library.transport import DestinationError, Place, Rsync
from library.units import elapsed

SELECTOR_HELP = (f"a preset from config/system_presets.yaml (level-1..level-5, or 1-5 for short), "
                 f"`{ALL_SYSTEMS}` for every system, or one system (e.g. nintendo_snes); "
                 "`copy-library presets` lists the presets")
ROM_VARIANT_HELP = ("take one system's ROMs from a named variant in source_config.yaml, beating "
                    "the preset; repeat for several (e.g. nintendo_gamecube=minimal)")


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
        command.add_argument("--device", metavar="HOST",
                             help="the destination is on this machine, reached over ssh; "
                                  "without it, on this computer")

    def add_selection(command: argparse.ArgumentParser) -> None:
        command.add_argument("selector", help=SELECTOR_HELP)
        command.add_argument("--rom-variant", action="append", metavar="SYSTEM=VARIANT",
                             help=ROM_VARIANT_HELP)

    copy = commands.add_parser("copy", help="copy a selection into a library layout",
                               description="Copy a selection's BIOS, ROMs and media.")
    add_layout(copy)
    copy.add_argument("destination",
                      help="the root to fill: a mounted card, or a folder on the --device")
    add_selection(copy)
    add_device(copy)
    # Two different questions, and asking both at once is a contradiction rather than a
    # combination, so argparse refuses it and says so itself.
    previews = copy.add_mutually_exclusive_group()
    previews.add_argument("--dry-run", action="store_true",
                          help="show the plan -- what goes where -- and contact nothing")
    previews.add_argument("--rsync-dry-run", action="store_true",
                          help="run rsync with its own --dry-run: connect and list which files "
                               "would transfer")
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
    clean_command.add_argument("directory", help="the mounted card, or any local directory")
    clean_command.add_argument("--yes", action="store_true",
                               help="remove what it lists; without it, only list")
    clean_command.add_argument("--eject", action="store_true",
                               help="eject the card once it is clean")

    systems_command = commands.add_parser("systems", help="list every system value")
    systems_command.add_argument("--variants", action="store_true",
                                 help="with each system's ROM variants from source_config.yaml")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Main entry point."""
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except LibraryError as error:
        print(error)
        return 1


def _copy(args: argparse.Namespace) -> int:
    source_config = SourceConfig.load(SOURCE_CONFIG_FILE)
    presets = Presets.load(SYSTEM_PRESETS_FILE)
    layout = open_layout(args.layout, args.destination)
    selection = select(args.selector, args.rom_variant, presets, source_config)
    rsync = Rsync(source_config.source_host, args.device, dry_run=args.dry_run,
                  rsync_dry_run=args.rsync_dry_run, verbose=args.verbose)
    # A dry run contacts nothing: only this computer's rsync is asked, and a device is not asked
    # whether the destination exists.
    rsync.require(contact=not args.dry_run)
    destination = _destination(args.destination, args.device, contact=not args.dry_run)
    phases = tuple(phase for phase in PHASES if args.only is None or phase in args.only)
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

    done = rsync.ran - len(rsync.failed)
    print(f"\nDone in {elapsed(time.monotonic() - started)}: {done} of {len(plan.transfers)} "
          f"transfers {'listed' if args.rsync_dry_run else 'copied'}.")
    for line in copy_plan.not_copied(plan):
        print(line)
    if rsync.failed:
        print(f"{len(rsync.failed)} of {rsync.ran} rsync commands failed:")
        for path, code in rsync.failed:
            print(f"  exit {code}: {path}")
    if not args.rsync_dry_run and args.device is None:
        print(f"Next: copy-library clean {args.destination} --yes --eject")
    return 1 if rsync.failed else 0


def _sizes(args: argparse.Namespace) -> int:
    if args.destination and not args.layout:
        raise LibraryError("sizes --destination needs --layout: what lands on a card depends on "
                           "the layout.")
    source_config = SourceConfig.load(SOURCE_CONFIG_FILE)
    selection = select(args.selector, args.rom_variant, Presets.load(SYSTEM_PRESETS_FILE),
                       source_config)
    plan = destination = None
    if args.layout:
        layout = open_layout(args.layout, args.destination or "/")
        plan = copy_plan.build(selection, layout, source_config, args.destination or "",
                               args.selector)
    if args.destination:
        destination = _destination(args.destination, args.device, contact=True)
    return sizes.show(selection, source_config, Place(source_config.source_host), plan,
                      destination)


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
    rsync = Rsync(source_config.source_host, args.device)
    rsync.require(contact=True)
    destination = _destination(args.destination, args.device, contact=True)
    plan = copy_plan.build(selection, layout, source_config, args.destination, args.selector,
                           ("roms",))
    # A dir whose source is missing will be sent nothing, so it counts as unfilled -- and rsync is
    # not asked to compare it against a source that is not there.
    plan = copy_plan.without_missing(
        plan, space.source_sizes(plan, Place(source_config.source_host)))
    return leftovers.report(plan, rsync, destination)


def _check(_args: argparse.Namespace) -> int:
    return check.check(SourceConfig.load(SOURCE_CONFIG_FILE))


def _clean(args: argparse.Namespace) -> int:
    # Reads no config: `clean` uses none, so a mistake in one must not stop it.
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
