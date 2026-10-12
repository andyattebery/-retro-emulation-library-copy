"""`copy-library`: the owner's BIOS, ROMs and media, from the NAS into a library layout.

The parser and one function per subcommand. Every refusal anywhere below is a `LibraryError`,
printed here once: a message and exit 1, never a traceback.
"""

import argparse
import sys

from library import check, clean, sizes
from library.copier import PHASES, FileCopier
from library.errors import LibraryError
from library.library_layouts import layout_names, open_layout
from library.paths import SOURCE_CONFIG_FILE, SYSTEM_PRESETS_FILE
from library.presets import ALL_SYSTEMS, Presets
from library.selection import select
from library.source_config import SourceConfig
from library.systems import System
from library.transport import Rsync

SELECTOR_HELP = (f"a preset from config/system_presets.yaml (level-1..level-5, or 1-5 for short), "
                 f"`{ALL_SYSTEMS}` for every system, or one system (e.g. nintendo_snes)")
ROM_VARIANT_HELP = ("take one system's ROMs from a named variant in source_config.yaml, beating "
                    "the preset; repeat for several (e.g. nintendo_gamecube=minimal)")


def build_parser() -> argparse.ArgumentParser:
    """The CLI, split out so tests exercise the real parser rather than a copy of it.

    A test that rebuilt the arguments would keep passing if `--only` reverted to argparse's
    default `store`, which is the exact regression it is there to catch.
    """
    parser = argparse.ArgumentParser(
        prog="copy-library",
        description="Copy BIOS, ROMs and media from the NAS into a library layout.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    copy = commands.add_parser("copy", help="copy a selection into a library layout",
                               description="Copy a selection's BIOS, ROMs and media.")
    copy.add_argument("layout", type=str.lower, choices=layout_names(), metavar="layout",
                      help=f"the library layout to fill: {', '.join(layout_names())}")
    copy.add_argument("destination",
                      help="the root to fill, e.g. a mounted card; host:path for a remote one")
    copy.add_argument("selector", help=SELECTOR_HELP)
    copy.add_argument("--rom-variant", action="append", metavar="SYSTEM=VARIANT",
                      help=ROM_VARIANT_HELP)
    # Two different questions, and asking both at once is a contradiction rather than a
    # combination, so argparse refuses it and says so itself.
    previews = copy.add_mutually_exclusive_group()
    previews.add_argument("--dry-run", action="store_true",
                          help="print each rsync command and copy nothing")
    previews.add_argument("--rsync-dry-run", action="store_true",
                          help="run rsync with its own --dry-run: connect and report which "
                               "files would transfer")
    copy.add_argument("--only", choices=tuple(PHASES), action="append",
                      help="copy only this kind of file; repeat to select several")

    sizes_command = commands.add_parser(
        "sizes", help="how big a selection's ROM directories are, measured on the NAS")
    sizes_command.add_argument("selector", help=SELECTOR_HELP)
    sizes_command.add_argument("--rom-variant", action="append", metavar="SYSTEM=VARIANT",
                               help=ROM_VARIANT_HELP)

    check_command = commands.add_parser(
        "check", help="does every directory source_config.yaml names exist, and hold files?")
    check_command.add_argument("--local", action="store_true",
                               help="check here rather than over ssh, when running on the NAS")

    clean_command = commands.add_parser("clean", help="remove what macOS left on a card")
    clean_command.add_argument("directory", help="the mounted card, or any local directory")
    clean_command.add_argument("--yes", action="store_true",
                               help="remove what it lists; without it, only list")

    commands.add_parser("systems", help="list every system value")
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
    rsync = Rsync.to(args.destination, source_config.remote_hostname,
                     dry_run=args.dry_run, rsync_dry_run=args.rsync_dry_run)
    copier = FileCopier(layout, source_config, rsync, selection.variants, selection.origins)
    for phase, copy_phase in PHASES.items():
        # `--only` absent means all three. Membership rather than equality so repeating the flag
        # adds phases instead of replacing them, and repeating one twice still runs it once.
        if args.only is None or phase in args.only:
            copy_phase(copier, selection.systems)
    if rsync.failed:
        print(f"\n{len(rsync.failed)} of {rsync.ran} rsync commands failed:")
        for destination, code in rsync.failed:
            print(f"  exit {code}: {destination}")
        return 1
    return 0


def _sizes(args: argparse.Namespace) -> int:
    source_config = SourceConfig.load(SOURCE_CONFIG_FILE)
    selection = select(args.selector, args.rom_variant, Presets.load(SYSTEM_PRESETS_FILE),
                       source_config)
    return sizes.show(selection, source_config)


def _check(args: argparse.Namespace) -> int:
    return check.check(SourceConfig.load(SOURCE_CONFIG_FILE), local=args.local)


def _clean(args: argparse.Namespace) -> int:
    # Reads no config: `clean` uses none, so a mistake in one must not stop it.
    return clean.clean(args.directory, args.yes)


def _systems(_args: argparse.Namespace) -> int:
    for value in sorted(s.value for s in System):
        print(value)
    return 0


COMMANDS = {"copy": _copy, "sizes": _sizes, "check": _check, "clean": _clean,
            "systems": _systems}


if __name__ == "__main__":
    sys.exit(main())
