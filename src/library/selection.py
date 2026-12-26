"""Which systems a run covers, and which ROM variant each one takes.

A selector names `all`, a preset, or one or more systems. `--rom-variant` flags choose a variant for
a selected system, beating the preset's choice, which beats the `default:` in source_config.yaml.
Everything here is checked before a run copies anything.
"""

from dataclasses import dataclass

from library.errors import LibraryError
from library.presets import ALL_SYSTEMS, Presets
from library.source_config import SourceConfig
from library.systems import System, parse_system


class SelectionError(LibraryError):
    """A selector or a `--rom-variant` that does not name what it should."""


@dataclass(frozen=True)
class Selection:
    """The systems in the order they are copied, the variant chosen for each that has one, and
    where each choice came from (`preset <selector>` or `--rom-variant`)."""

    systems: list[System]
    variants: dict[System, str]
    origins: dict[System, str]


def select(selector: str, flags: list[str] | None, presets: Presets,
           source_config: SourceConfig) -> Selection:
    """The selection a selector and the `--rom-variant` flags make, checked whole."""
    systems, chosen = _systems_for(selector, presets)
    origins = {system: f"preset {selector}" for system in chosen}
    for system, variant in parse_rom_variants(flags).items():
        if system not in systems:
            raise SelectionError(
                f"--rom-variant chooses for {system.value}, which `{selector}` does not select")
        chosen[system] = variant
        origins[system] = "--rom-variant"
    # Every choice looked up now rather than when its phase reaches the system: a variant the
    # source does not offer stopped a run with a traceback after the BIOS phase had copied.
    for system, variant in chosen.items():
        source_config.rom_dir(system, variant)
    return Selection(systems, chosen, origins)


def parse_rom_variants(pairs: list[str] | None) -> dict[System, str]:
    """`--rom-variant <system>=<name>` into a map, or a SelectionError naming the bad one."""
    chosen: dict[System, str] = {}
    for pair in pairs or []:
        system_name, separator, variant = pair.partition("=")
        # Both halves, not just the separator: `=minimal` otherwise reached parse_system with an
        # empty name and was answered with "names ``, which is not a system".
        if not separator or not variant.strip() or not system_name.strip():
            raise SelectionError(
                f"--rom-variant `{pair}` must be <system>=<variant>, e.g. nintendo_gamecube=minimal")
        chosen[parse_system(system_name.strip(), "--rom-variant", SelectionError)] = variant.strip()
    return chosen


def _systems_for(selector: str, presets: Presets) -> tuple[list[System], dict[System, str]]:
    """The systems a selector names and the preset's variant choices, each a fresh copy."""
    if selector.strip().lower() == ALL_SYSTEMS:
        return list(System), {}
    preset = presets.match(selector)
    if preset is not None:
        return list(preset.systems), dict(preset.rom_variants)
    if "," in selector:
        # Each once, in the order given: it is the order they are copied in.
        return list(dict.fromkeys(parse_system(name.strip(), "the selector", SelectionError)
                                  for name in selector.split(","))), {}
    try:
        return [System(selector)], {}
    except ValueError:
        raise SelectionError(
            f"{selector} is not a supported preset or system.\n"
            f"Presets: {', '.join(presets.names())}, {ALL_SYSTEMS}\n"
            f"Systems: {', '.join(s.value for s in System)}"
        ) from None
