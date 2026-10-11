"""Choosing which source directory a system's ROMs come from.

`source_config.yaml` says what the NAS holds; `config/system_presets.yaml` chooses between the
directories it offers; `--rom-variant` overrides that for one run. The failure this whole layer
exists to prevent is silent: rsync reports a missing source per system and carries on, and an
empty source directory copies nothing *successfully*. So every refusal here is asserted to name
the system and what was actually on offer, not merely to be raised.

The case set these were written against is the real NAS listing of 2026-09-21, recorded in
retro-emulation-scripts' `tasks/source-dir-variants.md`: two roots, 42 systems, 30 of them with more than one directory,
and nine directories that exist and are empty.
"""

import pytest
import yaml

from library.paths import SOURCE_CONFIG_FILE
from library.presets import SystemPresetCatalogue, SystemPresetError
from library.systems import System
from library import copy_library
from library.copying import SourceCheck, SourceConfig, SourceError

BASE = {
    "source_bios_dir": "/bios",
    "source_roms_dir": "/roms",
    "source_batocera_artwork_dir": "/art/batocera",
    "source_esde_artwork_dir": "/art/esde",
    "remote_hostname": "nas",
    "bios_subdirs": {},
}


def _source(tmp_path, roms_subdirs, roots=None, name="source_config.yaml"):
    data = dict(BASE, roms_subdirs=roms_subdirs)
    if roots is not None:
        data["source_roms_roots"] = roots
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _presets(tmp_path, text, name="system_presets.yaml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    SystemPresetCatalogue._cache = SystemPresetCatalogue._path = None
    return path


# --- the two YAML forms ------------------------------------------------------------


def test_a_bare_string_is_still_a_valid_entry(tmp_path):
    """The form every source_config.yaml used before variants existed must keep working.

    It parses into a one-entry variant map rather than a special case, so the copier, the size
    report and `check` never branch on which form the owner wrote.
    """
    config = SourceConfig.from_yaml(
        _source(tmp_path, {"nintendo_snes": "Nintendo - SNES"}), remote_source=False
    )
    assert config.rom_source(System.NINTENDO_SNES) == "/roms/Nintendo - SNES"
    assert config.is_default_variant(System.NINTENDO_SNES, None)


def test_a_variant_map_resolves_its_default_and_its_alternatives(tmp_path):
    config = SourceConfig.from_yaml(
        _source(tmp_path, {"nintendo_gamecube": {
            "default": "best",
            "variants": {"best": "GC (Best)", "minimal": "GC (Minimal)"},
        }}),
        remote_source=False,
    )
    assert config.rom_source(System.NINTENDO_GAMECUBE) == "/roms/GC (Best)"
    assert config.rom_source(System.NINTENDO_GAMECUBE, "minimal") == "/roms/GC (Minimal)"
    assert config.is_default_variant(System.NINTENDO_GAMECUBE, "best")
    assert not config.is_default_variant(System.NINTENDO_GAMECUBE, "minimal")


def test_a_variant_may_sit_under_another_named_root(tmp_path):
    """The reason roots exist: two of this repo's entries named directories that are real, but
    in ROMs/Complete rather than ROMs/Curated, so they had never copied."""
    config = SourceConfig.from_yaml(
        _source(
            tmp_path,
            {"commodore_64": {
                "default": "complete",
                "variants": {"complete": {"root": "complete", "dir": "Commodore - 64"}},
            }},
            roots={"complete": "/elsewhere"},
        ),
        remote_source=False,
    )
    assert config.rom_source(System.COMMODORE_64) == "/elsewhere/Commodore - 64"


def test_the_remote_prefix_applies_to_every_root(tmp_path):
    config = SourceConfig.from_yaml(
        _source(
            tmp_path,
            {"commodore_64": {"default": "c", "variants": {"c": {"root": "complete", "dir": "C64"}}}},
            roots={"complete": "/elsewhere"},
        ),
        remote_source=True,
    )
    assert config.rom_source(System.COMMODORE_64) == "nas:/elsewhere/C64"
    # Unprefixed for the size report, which runs the whole `du` under one ssh already.
    assert config.rom_source_raw(System.COMMODORE_64) == "/elsewhere/C64"


def test_a_system_with_no_entry_is_none_not_an_error(tmp_path):
    """copy-library prints `No source ROMS` and continues; that is load-bearing for `all`,
    which resolves to every System including the seven with no ROM directory anywhere."""
    config = SourceConfig.from_yaml(_source(tmp_path, {}), remote_source=False)
    assert config.rom_source(System.SEGA_NAOMI) is None
    assert config.rom_source_raw(System.SEGA_NAOMI) is None
    # And asking for a variant of a system with no entry is still None, not a refusal: the
    # system has no ROMs at all, which `No source ROMS` already says.
    assert config.rom_source(System.SEGA_NAOMI, "best") is None


# --- source_config.yaml refusals ---------------------------------------------------


@pytest.mark.parametrize(
    "entry, roots, expected",
    [
        ({"variants": {"a": "A", "b": "B"}}, None, "has no `default:`"),
        ({"default": "c", "variants": {"a": "A"}}, None, "not one of its variants"),
        ({"default": "a", "variants": {}}, None, "has no `variants:`"),
        ({"default": "a", "variants": {"a": {"root": "nope", "dir": "A"}}},
         {"complete": "/c"}, "not in `source_roms_roots:`"),
        ({"default": "a", "variants": {"a": {"root": "complete"}}},
         {"complete": "/c"}, "has no `dir:`"),
        ({"default": "a", "variants": {"a": 3}}, None, "must be a directory name"),
    ],
)
def test_a_malformed_entry_names_the_system_and_the_problem(tmp_path, entry, roots, expected):
    with pytest.raises(SourceError) as error:
        SourceConfig.from_yaml(_source(tmp_path, {"nintendo_snes": entry}, roots))
    message = str(error.value)
    assert expected in message
    assert "nintendo_snes" in message, "a refusal that does not name the system is a puzzle"


def test_an_unknown_variant_at_lookup_lists_what_was_on_offer(tmp_path):
    config = SourceConfig.from_yaml(
        _source(tmp_path, {"nintendo_gamecube": {
            "default": "best", "variants": {"best": "A", "minimal": "B"}}}),
        remote_source=False,
    )
    with pytest.raises(SourceError) as error:
        config.rom_source(System.NINTENDO_GAMECUBE, "nope")
    message = str(error.value)
    assert "nintendo_gamecube" in message and "nope" in message
    assert "best" in message and "minimal" in message


def test_an_unknown_root_names_the_roots_that_are_declared(tmp_path):
    with pytest.raises(SourceError) as error:
        SourceConfig.from_yaml(
            _source(tmp_path,
                    {"nintendo_snes": {"default": "a",
                                       "variants": {"a": {"root": "typo", "dir": "A"}}}},
                    roots={"complete": "/c", "archive": "/a"}))
    assert "archive, complete" in str(error.value)


# --- presets choose ----------------------------------------------------------------


def test_a_child_preset_overrides_its_parents_variant(tmp_path):
    """The opposite merge rule from `systems:`, and the whole reason this is its own block.

    `_expand` de-duplicates systems keeping the *first* position, so a variant written inline in
    `systems:` could never be overridden by a preset that extends another.
    """
    path = _presets(tmp_path, (
        "system_presets:\n"
        "  parent: {systems: [nintendo_gamecube], rom_variants: {nintendo_gamecube: minimal}}\n"
        "  child: {extends: parent, rom_variants: {nintendo_gamecube: best}}\n"
        "  quiet: {extends: parent}\n"
    ))
    assert SystemPresetCatalogue.rom_variants("parent", path) == {System.NINTENDO_GAMECUBE: "minimal"}
    assert SystemPresetCatalogue.rom_variants("child", path) == {System.NINTENDO_GAMECUBE: "best"}
    assert SystemPresetCatalogue.rom_variants("quiet", path) == {System.NINTENDO_GAMECUBE: "minimal"}


def test_all_chooses_no_variant(tmp_path):
    """`all` resolves before any preset is consulted, so it can carry no choice — every system
    takes its `default:`."""
    assert SystemPresetCatalogue.rom_variants("all") == {}


def test_an_unrecognised_selector_yields_no_variants(tmp_path):
    """Matching `resolve`'s None-vs-raise split: an unknown *name* is the caller's to report."""
    assert SystemPresetCatalogue.rom_variants("not-a-preset") == {}


def test_a_variant_for_a_system_the_preset_excludes_is_refused(tmp_path):
    path = _presets(tmp_path, (
        "system_presets:\n"
        "  a: {systems: [nintendo_snes], rom_variants: {nintendo_nes: best}}\n"
    ))
    with pytest.raises(SystemPresetError) as error:
        SystemPresetCatalogue.rom_variants("a", path)
    assert "nintendo_nes" in str(error.value) and "does not include" in str(error.value)


@pytest.mark.parametrize(
    "body, expected",
    [
        ("{systems: [nintendo_snes], rom_variant: {}}", "unknown key `rom_variant`"),
        ("{systems: [nintendo_snes], rom_variants: [x]}", "not a mapping"),
        ("{systems: [nintendo_snes], rom_variants: {nintendo_snez: best}}", "nintendo_snez"),
        ("{systems: [nintendo_snes], rom_variants: {nintendo_snes: 3}}", "must name a variant"),
    ],
)
def test_a_malformed_preset_body_is_refused_at_load(tmp_path, body, expected):
    """Eagerly, like `systems:` — a bad choice in a preset nobody selected must still be found.

    The unknown-key arm is the one that matters most: preset bodies accepted any key until
    2026-09-21, so a misspelled `rom_variant:` was read by nobody and refused by nobody.
    """
    path = _presets(tmp_path, f"system_presets:\n  a: {body}\n")
    with pytest.raises(SystemPresetError) as error:
        SystemPresetCatalogue.load(path)
    assert expected in str(error.value)


# --- the shipped card presets ------------------------------------------------------


def test_the_card_presets_hold_the_systems_they_are_sized_for():
    """Sizes are a measurement and rot, so these assert composition, not gigabytes.

    `copy-library sizes 256gb` is the live size check. Measured 2026-09-21: 85.5 / 201.4 /
    447.8 GB of ROMs, against card budgets of 115 / 235 / 480.
    """
    assert SystemPresetCatalogue.resolve("256gb") == SystemPresetCatalogue.resolve("level-3")
    assert SystemPresetCatalogue.resolve("512gb") == SystemPresetCatalogue.resolve("level-4")

    # 128gb is level-3 minus the two systems with no smaller variant, either of which alone
    # overruns a 128 GB card: Neo Geo CD (33.8 GB) and PSP (82.1 GB).
    dropped = set(SystemPresetCatalogue.resolve("level-3")) - set(SystemPresetCatalogue.resolve("128gb"))
    assert dropped == {System.SNK_NEO_GEO_CD, System.SONY_PLAYSTATION_PORTABLE}


def test_every_card_preset_chooses_a_variant_that_exists():
    """The cross-file check: nothing but a test — or a real run — joins a preset's variant
    name to the directories source_config.yaml offers."""
    config = SourceConfig.from_yaml(SOURCE_CONFIG_FILE, remote_source=False)
    for name in ("128gb", "256gb", "512gb"):
        chosen = SystemPresetCatalogue.rom_variants(name)
        assert chosen, f"{name} is a card preset and chooses nothing"
        for system, variant in chosen.items():
            # Raises SourceError naming the alternatives if the variant is not offered.
            assert config.rom_source(system, variant)
            assert not config.is_default_variant(system, variant), (
                f"{name} names {system.value}={variant}, which is already the default"
            )


def test_the_shipped_levels_choose_nothing():
    """Every level must copy what it copied before variants existed."""
    for level in ("level-1", "level-2", "level-3", "level-4", "level-5"):
        assert SystemPresetCatalogue.rom_variants(level) == {}


# --- the flag ----------------------------------------------------------------------


def test_the_flag_is_repeatable_and_parsed_off_the_real_parser():
    args = copy_library.build_parser().parse_args(
        ["esde", "/DEST", "level-4",
         "--rom-variant", "nintendo_gamecube=minimal",
         "--rom-variant", "sega_saturn=complete"]
    )
    assert copy_library.parse_rom_variants(args.rom_variant) == {
        System.NINTENDO_GAMECUBE: "minimal",
        System.SEGA_SATURN: "complete",
    }


def test_the_flag_beats_the_preset_and_the_preset_beats_the_default():
    chosen, origins = copy_library.variants_for(
        "512gb", {System.NINTENDO_GAMECUBE: "best"}
    )
    assert chosen[System.NINTENDO_GAMECUBE] == "best"
    assert origins[System.NINTENDO_GAMECUBE] == "--rom-variant"
    # The preset's other choice survives, and says so.
    assert chosen[System.SONY_PLAYSTATION] == "minimal"
    assert origins[System.SONY_PLAYSTATION] == "preset 512gb"


@pytest.mark.parametrize("pair", ["nintendo_gamecube", "nintendo_gamecube=", "=minimal"])
def test_a_malformed_flag_names_the_form_it_wanted(pair):
    with pytest.raises(SourceError) as error:
        copy_library.parse_rom_variants([pair])
    assert "<system>=<variant>" in str(error.value)


def test_an_unknown_system_in_the_flag_suggests_the_near_miss():
    with pytest.raises(SourceError) as error:
        copy_library.parse_rom_variants(["nintendo_gamecub=minimal"])
    assert "nintendo_gamecube" in str(error.value)


# --- check -------------------------------------------------------------------------


def test_check_covers_every_directory_the_file_names():
    """Including the non-default variants: a variant nobody has selected yet is exactly the one
    whose directory will have been renamed or emptied without anybody noticing."""
    config = SourceConfig.from_yaml(SOURCE_CONFIG_FILE, remote_source=False)
    labels = [label for label, _ in SourceCheck.paths(config)]
    paths = [path for _, path in SourceCheck.paths(config)]

    expected = len(config.bios_subdirs) + sum(
        len(v.variants) for v in config.roms_subdirs.values()
    ) + 2  # the two artwork roots
    assert len(paths) == expected
    assert len(set(paths)) == len(paths), "a directory checked twice wastes a round trip"
    assert any("(not the default)" in label for label in labels)
    assert sum(label.startswith("bios ") for label in labels) == len(config.bios_subdirs)
