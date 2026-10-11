"""The named system sets: `config/system_presets.yaml`.

A preset is a list of systems, composed with `extends:`, and may choose a ROM variant per system;
`ALL_SYSTEMS` is the selector for every member of `System`.
"""

from pathlib import Path

import yaml

from library.paths import SYSTEM_PRESETS_FILE
from library.systems import System, parse_system


class SystemPresetError(ValueError):
    """A problem with system_presets.yaml, named precisely enough to fix without guessing."""


# Resolves to every system. Not a preset: a preset is a hand-written list, and a hand-written
# list of all 49 would rot the moment a System is added.
ALL_SYSTEMS = "all"

# Every key a preset body may carry. Checked at load because the file used to accept anything:
# `rom_variant:` or `rom-variants:` was read by nobody and refused by nobody, so a preset could
# silently choose no variant at all.
PRESET_KEYS = ("description", "extends", "systems", "rom_variants")


class SystemPresetCatalogue:
    """Named system sets from system_presets.yaml.

    Loaded lazily rather than at import: the test suite imports this module to reach the
    System enum, so reading the file at import time would turn a malformed
    system_presets.yaml into a collection error for every test in the repo instead of a
    preset failure.

    Lazily *loaded*, but validated whole. Every preset's systems are checked at load
    even if nothing resolves that preset, because the alternative — validating during
    `_expand` — meant a bad name in an unselected preset was never found.
    """

    _cache: dict[str, dict] | None = None
    _path: Path | None = None

    @classmethod
    def load(cls, path: Path | None = None) -> dict[str, dict]:
        """Parse and validate the preset file, once per path."""
        path = path or SYSTEM_PRESETS_FILE
        if cls._cache is not None and cls._path == path:
            return cls._cache

        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except FileNotFoundError:
            raise SystemPresetError(f"no preset file at {path}") from None
        except yaml.YAMLError as error:
            raise SystemPresetError(
                f"{path} is not valid YAML: {' '.join(str(error).split())}") from None

        presets = data.get("system_presets") if isinstance(data, dict) else None
        if not isinstance(presets, dict):
            raise SystemPresetError(f"{path} has no `system_presets:` mapping")

        for name, body in presets.items():
            if not isinstance(name, str):
                # YAML reads `512:` as a number.
                raise SystemPresetError(f"preset name `{name}` must be a string")
            if name != name.strip().lower():
                # A selector is matched lower-cased and stripped, so this name could never be
                # selected by any spelling.
                raise SystemPresetError(
                    f"preset name `{name}` must be lower-case with no surrounding spaces"
                )
            if ":" in name:
                # The copy script decides the source is remote by finding a colon in its
                # destination argument, so a colon here would flip that for `sizes`.
                raise SystemPresetError(f"preset name `{name}` may not contain a colon")
            if name.strip().lower() == ALL_SYSTEMS:
                # Same shape of problem as the colon: a name that changes how a
                # selector is read. `all` resolves to every system before any preset
                # is consulted, so a preset called that could never be selected.
                raise SystemPresetError(
                    f"preset name `{name}` is reserved: `{ALL_SYSTEMS}` already means "
                    "every system"
                )
            if not isinstance(body or {}, dict):
                raise SystemPresetError(f"preset `{name}` must be a mapping")
            for key in body or {}:
                if key not in PRESET_KEYS:
                    raise SystemPresetError(
                        f"preset `{name}` has an unknown key `{key}`; a preset may carry "
                        f"{', '.join(PRESET_KEYS)}"
                    )
            # A string here was read a letter at a time, and a list as `extends:` was unhashable.
            if not isinstance((body or {}).get("systems") or [], list):
                raise SystemPresetError(f"preset `{name}` `systems:` must be a list of systems")
            parent = (body or {}).get("extends")
            if parent is not None and not isinstance(parent, str):
                raise SystemPresetError(f"preset `{name}` `extends:` must name one preset")
            # Eagerly, not in `_expand`. Validating on expansion meant a bad system in
            # a preset nobody selected was never detected at all — the file could ship
            # broken and only fail for whoever happened to pick that level. This makes
            # system_presets.yaml validate whole.
            for key in (body or {}).get("systems") or []:
                parse_system(key, f"system_presets.yaml preset `{name}`", SystemPresetError)
            chosen = (body or {}).get("rom_variants") or {}
            if not isinstance(chosen, dict):
                raise SystemPresetError(
                    f"preset `{name}` has a `rom_variants:` that is not a mapping of "
                    "system to variant name"
                )
            for key, variant in chosen.items():
                parse_system(
                    key, f"system_presets.yaml preset `{name}` rom_variants", SystemPresetError
                )
                if not isinstance(variant, str) or not variant:
                    raise SystemPresetError(
                        f"preset `{name}` rom_variants `{key}` must name a variant, "
                        f"not {type(variant).__name__}"
                    )

        cls._cache, cls._path = presets, path
        return presets

    @classmethod
    def names(cls, path: Path | None = None) -> list[str]:
        """Every declared preset name, for listings and error messages. `all` is not a preset, so
        it is not here; a listing that offers it adds it."""
        return list(cls.load(path))

    @classmethod
    def _match(cls, selector: str, presets: dict) -> str | None:
        """Exact name first, then the documented level aliases.

        Exact-first matters: a user preset literally named `level_x` must win over an
        alias rewrite, and a preset named `my_preset` must never be silently renamed.
        """
        lowered = selector.strip().lower()
        candidates = [lowered]
        if lowered.isdigit():
            candidates.append(f"level-{lowered}")
        if lowered.startswith("level_"):
            candidates.append("level-" + lowered[len("level_") :])
        return next((c for c in candidates if c in presets), None)

    @classmethod
    def resolve(cls, selector: str, path: Path | None = None) -> list[System] | None:
        """Systems for a preset, parents first, de-duplicated. None if unrecognised.

        An unrecognised *name* returns None so the caller can offer the full list of
        presets and systems. A malformed *preset* raises, because that is a file to fix
        rather than a typo to correct.
        """
        if selector.strip().lower() == ALL_SYSTEMS:
            return list(System)

        presets = cls.load(path)
        name = cls._match(selector, presets)
        if name is None:
            return None
        return cls._expand(name, presets, [])

    @classmethod
    def rom_variants(cls, selector: str, path: Path | None = None) -> dict[System, str]:
        """Which source directory this preset wants for each system it names.

        Merged parent-first with the child winning — the opposite rule from `systems:`, which
        de-duplicates keeping the *first* position. That difference is the whole reason this is
        a separate block: a variant written inline in `systems:` could never be overridden by a
        preset that extends another, because the parent's mention would win.

        Empty for `all` and for an unrecognised name, matching `resolve`'s None-vs-raise split:
        a name nobody knows is the caller's to report.
        """
        if selector.strip().lower() == ALL_SYSTEMS:
            return {}

        presets = cls.load(path)
        name = cls._match(selector, presets)
        if name is None:
            return {}

        chosen = cls._expand_variants(name, presets, [])
        # A variant for a system the preset does not actually include is a mistake, not a
        # harmless leftover: it reads as a choice that is being made and it is not.
        systems = set(cls._expand(name, presets, []))
        for system in chosen:
            if system not in systems:
                raise SystemPresetError(
                    f"preset `{selector}` chooses a ROM variant for {system.value}, which it "
                    "does not include"
                )
        return chosen

    @classmethod
    def _expand_variants(
        cls, name: str, presets: dict, stack: list[str]
    ) -> dict[System, str]:
        """Flatten `extends` depth-first; a preset's own choice overrides its parent's."""
        if name in stack:
            raise SystemPresetError("preset `extends` cycle: " + " -> ".join(stack + [name]))

        body = presets.get(name) or {}
        resolved: dict[System, str] = {}

        parent = body.get("extends")
        if parent:
            if parent not in presets:
                raise SystemPresetError(
                    f"preset `{name}` extends `{parent}`, which is not defined"
                )
            resolved.update(cls._expand_variants(parent, presets, stack + [name]))

        for key, variant in (body.get("rom_variants") or {}).items():
            system = parse_system(
                key, f"system_presets.yaml preset `{name}` rom_variants", SystemPresetError
            )
            resolved[system] = variant

        return resolved

    @classmethod
    def _expand(cls, name: str, presets: dict, stack: list[str]) -> list[System]:
        """Flatten `extends` depth-first, keeping order and dropping repeats."""
        if name in stack:
            raise SystemPresetError("preset `extends` cycle: " + " -> ".join(stack + [name]))

        body = presets.get(name) or {}
        resolved: list[System] = []

        parent = body.get("extends")
        if parent:
            if parent not in presets:
                raise SystemPresetError(
                    f"preset `{name}` extends `{parent}`, which is not defined"
                )
            resolved.extend(cls._expand(parent, presets, stack + [name]))

        for key in body.get("systems") or []:
            system = parse_system(
                key, f"system_presets.yaml preset `{name}`", SystemPresetError
            )
            if system not in resolved:
                resolved.append(system)

        return resolved
