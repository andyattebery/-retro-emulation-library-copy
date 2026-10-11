"""`copy-library`: the owner's BIOS, ROMs and media, from the NAS into a library layout.

A parser and a dispatch over `library.copying`; nothing there imports this back.
"""

import argparse
import sys

from library.paths import SOURCE_CONFIG_FILE
from library.presets import ALL_SYSTEMS, SystemPresetCatalogue, SystemPresetError
from library.systems import System, parse_system
from library.copying import (
    COPY_PHASES,
    FileCopier,
    LibraryLayoutFactory,
    CardClean,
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
    selector: str, overrides: dict[System, str]
) -> tuple[dict[System, str], dict[System, str]]:
    """The preset's choices with any `--rom-variant` on top, and where each one came from.

    Precedence is flag > preset > the `default:` in source_config.yaml, which is the same
    owner-beats-shipped order the config layers use.
    """
    chosen = dict(SystemPresetCatalogue.rom_variants(selector)) if selector else {}
    origins = {system: f"preset {selector}" for system in chosen}
    chosen.update(overrides)
    origins.update({system: "--rom-variant" for system in overrides})
    return chosen, origins


def build_parser() -> argparse.ArgumentParser:
    """The CLI, split out so tests exercise the real parser rather than a copy of it.

    Matching retro-emulation-scripts' `provision_handheld.py`, which does the same. A test that rebuilt
    the arguments would keep passing if `--only` reverted to argparse's default
    `store`, which is the exact regression it is there to catch.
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

    remote_destination = ":" in (args.destination_dir or "")
    yaml_path = SOURCE_CONFIG_FILE
    try:
        source_config = SourceConfig.from_yaml(yaml_path, remote_source=not remote_destination)
        overrides = parse_rom_variants(args.rom_variant)
    except SourceError as error:
        print(error)
        return 1

    if layout_or_command in ("check", "check-sources", "check_sources"):
        return SourceCheck.run(source_config)

    if layout_or_command == "clean":
        if not args.destination_dir:
            print("clean needs the directory to clean, e.g. "
                  "`uv run copy-library clean /Volumes/CARD`.")
            return 1
        return CardClean.run(args.destination_dir, args.yes)

    # For sizes, destination_dir is unused; treat it as the level if provided.
    if layout_or_command in ("sizes", "rom-sizes", "rom_sizes"):
        selector = args.destination_dir or args.selector
        systems: list[System] = []
        if selector:
            resolved = _resolve_or_report(selector)
            if resolved is None:
                return 1
            systems = resolved
        try:
            chosen, _origins = variants_for(selector, overrides)
            RomSizeDisplay.display(systems, source_config, chosen)
        except (SourceError, SystemPresetError) as error:
            print(error)
            return 1
        return 0

    if not args.destination_dir:
        print("destination_dir is required.")
        parser.print_usage()
        return 1

    selector = args.selector
    systems: list[System] = []
    if selector:
        resolved = _resolve_or_report(selector)
        if resolved is None:
            return 1
        systems = resolved

    library_layout = LibraryLayoutFactory.create(layout_or_command, args.destination_dir)
    if not library_layout:
        print(f"{args.layout_or_command} is not a library layout.")
        print(f"Available: {', '.join(LibraryLayoutFactory.available_library_layouts())}")
        return 1

    try:
        chosen, origins = variants_for(selector, overrides)
    except (SourceError, SystemPresetError) as error:
        print(error)
        return 1

    copier = FileCopier(library_layout, source_config, rom_variants=chosen,
                        dry_run=args.dry_run, rsync_dry_run=args.rsync_dry_run)
    copier.name_the_variant_origins(origins)
    for phase, method in COPY_PHASES.items():
        # `--only` absent means all three, which is what every existing invocation
        # does. Membership rather than equality so repeating the flag adds phases
        # instead of replacing them, and repeating one twice still runs it once.
        if args.only is None or phase in args.only:
            getattr(copier, method)(systems)

    return 0


if __name__ == "__main__":
    sys.exit(main())
