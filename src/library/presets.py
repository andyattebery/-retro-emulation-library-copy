"""The named system sets: `config/system_presets.yaml`.

A preset is a list of systems, composed with `extends:`, and may choose a ROM variant per system.
The file is checked whole when it loads -- every preset, selected or not, resolved through its
`extends:` chain -- so a broken preset is found whoever picks it, not only by whoever happens to.
"""

from dataclasses import dataclass
from pathlib import Path

from library.errors import LibraryError, load_yaml
from library.systems import System, parse_system


class SystemPresetError(LibraryError):
    """A problem with system_presets.yaml, named precisely enough to fix without guessing."""


# The selector for every system. Not a preset: a preset is a hand-written list, and a
# hand-written list of all 49 would rot the moment a System is added.
ALL_SYSTEMS = "all"

# Every key a preset body may carry. Checked at load because the file used to accept anything:
# `rom_variant:` or `rom-variants:` was read by nobody and refused by nobody, so a preset could
# silently choose no variant at all.
PRESET_KEYS = ("description", "extends", "systems", "rom_variants")


@dataclass(frozen=True)
class Preset:
    """One preset, resolved: its parent's systems then its own, de-duplicated keeping the first
    position, and its variants merged parent first with its own winning."""

    name: str
    description: str
    systems: tuple[System, ...]
    rom_variants: dict[System, str]


class Presets:
    """Every preset in the file, in the order it declares them."""

    def __init__(self, presets: dict[str, Preset]):
        self._presets = presets

    @classmethod
    def load(cls, path: Path) -> "Presets":
        """Read, check and resolve the whole file; a SystemPresetError names the first problem."""
        data = load_yaml(path, SystemPresetError)
        raw = data.get("system_presets") if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            raise SystemPresetError(f"{path} has no `system_presets:` mapping")
        bodies = {name: _checked_body(name, body) for name, body in raw.items()}
        return cls({name: _resolve(name, bodies) for name in bodies})

    def __iter__(self):
        """Every preset, in declaration order."""
        return iter(self._presets.values())

    def names(self) -> list[str]:
        """Every preset's name, in declaration order. `all` is not a preset, so it is not here."""
        return list(self._presets)

    def match(self, selector: str) -> Preset | None:
        """The preset a selector names, or None.

        The selector is lower-cased and stripped, then tried exactly, then as a level alias: a bare
        digit `N` or `level_N` means `level-N`. Exact first, so a preset literally named
        `level_9` is never rewritten.
        """
        lowered = selector.strip().lower()
        candidates = [lowered]
        if lowered.isdigit():
            candidates.append(f"level-{lowered}")
        if lowered.startswith("level_"):
            candidates.append("level-" + lowered[len("level_"):])
        return next((self._presets[c] for c in candidates if c in self._presets), None)


def _checked_body(name: object, body: object) -> dict:
    """One preset as written, with every key the right type; raises naming the first that is not.

    Types are checked as written rather than through `or []`: `systems: 0` or `extends: ''` used to
    read as "none" and select nothing, silently.
    """
    if not isinstance(name, str):
        # YAML reads `512:` as a number.
        raise SystemPresetError(f"preset name `{name}` must be a string")
    if name != name.strip().lower():
        # Selectors are matched lower-cased and stripped, so this name could never be selected.
        raise SystemPresetError(f"preset name `{name}` must be lower-case with no surrounding spaces")
    if name == ALL_SYSTEMS:
        raise SystemPresetError(
            f"preset name `{name}` is reserved: `{ALL_SYSTEMS}` already means every system")
    if body is None:
        body = {}
    if not isinstance(body, dict):
        raise SystemPresetError(f"preset `{name}` must be a mapping")
    for key in body:
        if key not in PRESET_KEYS:
            raise SystemPresetError(
                f"preset `{name}` has an unknown key `{key}`; a preset may carry "
                f"{', '.join(PRESET_KEYS)}"
            )
    if "description" in body and not isinstance(body["description"], str):
        raise SystemPresetError(f"preset `{name}` `description:` must be text")
    if "extends" in body and (not isinstance(body["extends"], str) or not body["extends"]):
        raise SystemPresetError(f"preset `{name}` `extends:` must name one preset")
    if "systems" in body and not isinstance(body["systems"], list):
        raise SystemPresetError(f"preset `{name}` `systems:` must be a list of systems")
    for key in body.get("systems", []):
        parse_system(key, f"system_presets.yaml preset `{name}`", SystemPresetError)
    if "rom_variants" in body and not isinstance(body["rom_variants"], dict):
        raise SystemPresetError(
            f"preset `{name}` has a `rom_variants:` that is not a mapping of system to variant name")
    for key, variant in body.get("rom_variants", {}).items():
        parse_system(key, f"system_presets.yaml preset `{name}` rom_variants", SystemPresetError)
        if not isinstance(variant, str) or not variant:
            raise SystemPresetError(
                f"preset `{name}` rom_variants `{key}` must name a variant, "
                f"not {type(variant).__name__}")
    return body


def _walk(name: str, bodies: dict[str, dict], stack: list[str]
          ) -> tuple[list[System], dict[System, str]]:
    """A preset's systems and variants through its `extends:` chain, depth first.

    Systems keep their first position -- a parent's come first, and a repeat is dropped -- while
    variants merge parent first with the child winning, so a preset that extends another can
    change its mind. That difference is why variants are their own block rather than written
    inline in `systems:`.
    """
    if name in stack:
        raise SystemPresetError("preset `extends` cycle: " + " -> ".join(stack + [name]))
    body = bodies[name]
    systems: list[System] = []
    variants: dict[System, str] = {}
    parent = body.get("extends")
    if parent is not None:
        if parent not in bodies:
            raise SystemPresetError(f"preset `{name}` extends `{parent}`, which is not defined")
        systems, variants = _walk(parent, bodies, stack + [name])
    for key in body.get("systems", []):
        system = System(key)
        if system not in systems:
            systems.append(system)
    variants.update({System(key): variant for key, variant in body.get("rom_variants", {}).items()})
    return systems, variants


def _resolve(name: str, bodies: dict[str, dict]) -> Preset:
    systems, variants = _walk(name, bodies, [])
    if not systems:
        # Selecting it would run every phase over nothing, print nothing and report success.
        raise SystemPresetError(f"preset `{name}` selects no systems")
    for system in variants:
        if system not in systems:
            # It reads as a choice being made, and none is.
            raise SystemPresetError(
                f"preset `{name}` chooses a ROM variant for {system.value}, which it does not include")
    return Preset(name, bodies[name].get("description", ""), tuple(systems), variants)
