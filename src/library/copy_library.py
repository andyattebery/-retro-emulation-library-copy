"""`copy-library`: the owner's BIOS, ROMs and media, from the NAS into a library layout.

A parser and a dispatch over `library.copying`; nothing there imports this back.
"""

import argparse
import sys

from library.paths import SOURCE_CONFIG_FILE
from library.presets import ALL_SYSTEMS, SystemPresetCatalogue, SystemPresetError
from library.systems import System, parse_system
from library.library_layouts.documents import DocumentError
from library.copying import (
    COPY_PHASES,
    FileCopier,
    LibraryLayoutFactory,
    CardClean,
    MissingProgramError,
    RomSizeDisplay,
    SourceCheck,
    SourceConfig,
    SourceError,
    _resolve_or_report,
)


def parse_rom_variants(pairs: list[str] | None) -> dict[System, str]:
    """`--rom-variant <system>=<name>` into a map, or a SourceError naming the bad one."""
    chosen: dict[System, str] = {}
    for pair in pairs or []:
        system_name, separator, variant = pair.partition("=")
        # Both halves, not just the separator: `=minimal` otherwise reached parse_system with an
        # empty name and was answered with "names ``, which is not a system", which tells the
        # person nothing about the form the flag wanted.
        if not separator or not variant.strip() or not system_name.strip():
            raise SourceError(
                f"--rom-variant `{pair}` must be <system>=<variant>, e.g. "
                "nintendo_gamecube=minimal"
            )
        system = parse_system(system_name.strip(), "--rom-variant", SourceError)
        chosen[system] = variant.strip()
    return chosen


def variants_for(
    selector: str, overrides: dict[System, str], systems: list[System]
) -> tuple[dict[System, str], dict[System, str]]:
    """The preset's choices with any `--rom-variant` on top, and where each one came from.

    Precedence is flag > preset > the `default:` in source_config.yaml. A flag for a system the
    selector does not select is refused, as a preset's is: it reads as a choice being made, and
    none is.
    """
    for system in overrides:
        if system not in systems:
            raise SourceError(
                f"--rom-variant chooses for {system.value}, which `{selector}` does not select"
            )
    chosen = dict(SystemPresetCatalogue.rom_variants(selector))
    origins = {system: f"preset {selector}" for system in chosen}
    chosen.update(overrides)
    origins.update({system: "--rom-variant" for system in overrides})
    return chosen, origins


def select(
    selector: str, flags: list[str] | None, source_config: SourceConfig
) -> tuple[list[System], dict[System, str], dict[System, str]] | None:
    """The systems a selector names, the ROM variant each takes and where each choice came from,
    checked whole before anything runs. None when the selector names nothing; what was on offer
    has been printed.
    """
    systems = _resolve_or_report(selector)
    if systems is None:
        return None
    chosen, origins = variants_for(selector, parse_rom_variants(flags), systems)
    # Looked up now rather than when the ROM phase reaches the system: a variant the source does
    # not offer stopped the run with a traceback after the BIOS phase had already copied.
    for system, variant in chosen.items():
        source_config.rom_source_raw(system, variant)
    return systems, chosen, origins


def build_parser() -> argparse.ArgumentParser:
    """The CLI, split out so tests exercise the real parser rather than a copy of it.

    A test that rebuilt the arguments would keep passing if `--only` reverted to argparse's
    default `store`, which is the exact regression it is there to catch.
    """
    parser = argparse.ArgumentParser(
        description="Copy BIOS, ROMs and media from the NAS into a library layout."
    )
    parser.add_argument(
        "layout_or_command",
        metavar="layout",
        type=str,
        help=f"the library layout to fill ({', '.join(LibraryLayoutFactory.available_library_layouts())}), "
             "or one of sizes, systems, check, clean",
    )
    parser.add_argument(
        "destination_dir",
        type=str,
        nargs="?",
        default="",
        help="Destination root directory, e.g. the card (not needed for sizes, systems or check)",
    )
    parser.add_argument(
        "selector",
        type=str,
        nargs="?",
        default="",
        help=(
            "Preset from config/system_presets.yaml (level-1..level-5, or 1-5 for short), "
            f"`{ALL_SYSTEMS}` for every system, or a single system "
            "(e.g. nintendo_snes)"
        ),
    )
    parser.add_argument(
        "--rom-variant",
        action="append",
        metavar="SYSTEM=VARIANT",
        help=(
            "Take one system's ROMs from a named variant in source_config.yaml, beating the "
            "preset; repeat for several (e.g. nintendo_gamecube=minimal)"
        ),
    )
    # Two different questions, and asking both at once is a contradiction rather than a
    # combination, so argparse refuses it and says so itself.
    previews = parser.add_mutually_exclusive_group()
    previews.add_argument(
        "--dry-run",
        action="store_true",
        help="print each rsync command and copy nothing",
    )
    previews.add_argument(
        "--rsync-dry-run",
        action="store_true",
        help="run rsync with its own --dry-run: connect and report which files would transfer",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="for `clean`: actually remove what it lists",
    )
    parser.add_argument(
        "--only",
        choices=tuple(COPY_PHASES),
        action="append",
        help="Copy only this kind of file; repeat to select several",
    )

    return parser


def main() -> int:
    """Main entry point."""
    parser = build_parser()
    args = parser.parse_args()
    layout_or_command = args.layout_or_command.lower()

    if layout_or_command in ("systems", "list-systems", "list_systems"):
        for value in sorted(s.value for s in System):
            print(value)
        return 0

    # Before the source config is read: `clean` uses neither it nor `--rom-variant`, so a
    # mistake in either must not stop it.
    if layout_or_command == "clean":
        if not args.destination_dir:
            print("clean needs the directory to clean, e.g. "
                  "`uv run copy-library clean /Volumes/CARD`.")
            return 1
        return CardClean.run(args.destination_dir, args.yes)

    # Every refusal below is one of these, raised where it is found and reported here: a message
    # and exit 1, never a traceback.
    try:
        return _run_command(parser, args, layout_or_command)
    except (SourceError, SystemPresetError, DocumentError, MissingProgramError) as error:
        print(error)
        return 1


def _run_command(parser: argparse.ArgumentParser, args: argparse.Namespace,
                 layout_or_command: str) -> int:
    """`check`, `sizes` or a copy."""
    remote_destination = ":" in (args.destination_dir or "")
    source_config = SourceConfig.from_yaml(SOURCE_CONFIG_FILE, remote_source=not remote_destination)

    if layout_or_command in ("check", "check-sources", "check_sources"):
        return SourceCheck.run(source_config)

    # For sizes, destination_dir is unused; treat it as the selector if provided.
    if layout_or_command in ("sizes", "rom-sizes", "rom_sizes"):
        selector = args.destination_dir or args.selector
        if not selector:
            print("sizes needs a selector, e.g. `uv run copy-library sizes 256gb`.")
            return 1
        selection = select(selector, args.rom_variant, source_config)
        if selection is None:
            return 1
        systems, chosen, _origins = selection
        return RomSizeDisplay.display(systems, source_config, chosen)

    if not args.destination_dir:
        print("destination_dir is required.")
        parser.print_usage()
        return 1
    # Not optional: with no selector nothing was selected, nothing copied, and the run said
    # nothing and exited 0.
    if not args.selector:
        print("selector is required.")
        parser.print_usage()
        return 1

    library_layout = LibraryLayoutFactory.create(layout_or_command, args.destination_dir)
    if not library_layout:
        print(f"{args.layout_or_command} is not a library layout.")
        print(f"Available: {', '.join(LibraryLayoutFactory.available_library_layouts())}")
        return 1

    selection = select(args.selector, args.rom_variant, source_config)
    if selection is None:
        return 1
    systems, chosen, origins = selection

    copier = FileCopier(library_layout, source_config, rom_variants=chosen,
                        dry_run=args.dry_run, rsync_dry_run=args.rsync_dry_run)
    copier.name_the_variant_origins(origins)
    for phase, method in COPY_PHASES.items():
        # `--only` absent means all three, which is what every existing invocation
        # does. Membership rather than equality so repeating the flag adds phases
        # instead of replacing them, and repeating one twice still runs it once.
        if args.only is None or phase in args.only:
            getattr(copier, method)(systems)

    if copier.failed:
        print(f"\n{len(copier.failed)} of {copier.ran} rsync commands failed:")
        for destination, code in copier.failed:
            print(f"  exit {code}: {destination}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
