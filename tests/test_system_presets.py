"""ROM-pack level membership, pinned before the hardcoded lists are replaced by YAML.

`copy-library` has had no test coverage, and `LevelConfig._LEVEL_N_SYSTEMS` is
its only content selector. These tests characterise today's behaviour exactly — membership,
*order*, and the cumulative structure — so that moving the levels into `system_presets.yaml` with
`extends:` is provably a refactor and not a silent change to what gets copied.

Everything here goes through `resolve_systems`, the stable entry point, rather than the
`LevelConfig` internals it used to have — which is why every one of these passed unchanged
across the port, and why that is evidence rather than luck.
"""

import pytest

from library.paths import SOURCE_CONFIG_FILE
from library import copy_library


def _sibling():
    from library import copying as copy_bios_rom_files

    return copy_bios_rom_files


# --- the case set ------------------------------------------------------------------
#
# Level 1 in full, then only what each later level adds. The levels are built by list
# concatenation today, so this decomposition is exactly the `extends:` chain the YAML
# will encode — writing it this way means a faithful port reproduces it by construction.

LEVEL_1 = [
    "arcade_finalburnneo",
    "arcade_mame2003plus",
    "pico_8",
    "nec_turbografx_16",
    "nec_turbografx_cd",
    "nintendo_game_boy",
    "nintendo_game_boy_advance",
    "nintendo_game_boy_color",
    "nintendo_nes",
    "nintendo_snes",
    "nintendo_super_game_boy",
    "sega_32x",
    "sega_cd",
    "sega_game_gear",
    "sega_genesis",
    "snk_neo_geo_pocket_color",
]

ADDS = {
    "2": ["sony_playstation"],
    "3": [
        "nintendo_64",
        "sega_dreamcast",
        "sega_saturn",
        "snk_neo_geo_cd",
        "sony_playstation_portable",
    ],
    "4": ["nintendo_gamecube", "nintendo_wii", "sony_playstation_2"],
    "5": ["nintendo_switch", "nintendo_wiiu", "sony_playstation_3"],
}

EXPECTED = {"1": list(LEVEL_1)}
for _level in ("2", "3", "4", "5"):
    EXPECTED[_level] = EXPECTED[str(int(_level) - 1)] + ADDS[_level]

COUNTS = {"1": 16, "2": 17, "3": 22, "4": 25, "5": 28}


# --- membership --------------------------------------------------------------------


@pytest.mark.parametrize("level", ["1", "2", "3", "4", "5"])
def test_level_membership_and_order(level):
    """Exact list, in order — not just the set.

    Order is load-bearing: FileCopier iterates `systems` in the order it is given, so a
    reordering would change the order files are copied and the order progress is printed.
    """
    sib = _sibling()
    assert [s.value for s in sib.resolve_systems(level)] == EXPECTED[level]


@pytest.mark.parametrize("level,count", sorted(COUNTS.items()))
def test_level_counts(level, count):
    """The counts the design is scoped against, asserted rather than remembered."""
    sib = _sibling()
    assert len(sib.resolve_systems(level)) == count


@pytest.mark.parametrize("level", ["2", "3", "4", "5"])
def test_levels_are_cumulative_prefixes(level):
    """Each level extends the one below it, and extends it at the end.

    This is the property `extends:` has to preserve. Asserting *prefix* rather than
    *superset* also pins where the additions land, which a set comparison would not.
    """
    sib = _sibling()
    lower = [s.value for s in sib.resolve_systems(str(int(level) - 1))]
    this = [s.value for s in sib.resolve_systems(level)]
    assert this[: len(lower)] == lower
    assert this[len(lower) :] == ADDS[level]


def test_no_level_repeats_a_system():
    """Concatenation cannot produce duplicates today; `extends:` with two parents can."""
    sib = _sibling()
    for level in COUNTS:
        values = [s.value for s in sib.resolve_systems(level)]
        assert len(values) == len(set(values)), f"level {level} repeats a system"


# --- selectors ---------------------------------------------------------------------


@pytest.mark.parametrize("selector", ["3", "level-3", "level_3", "LEVEL-3", "Level_3"])
def test_level_selector_aliases(selector):
    """Normalisation lowercases and strips `level-`/`level_`."""
    sib = _sibling()
    assert [s.value for s in sib.resolve_systems(selector)] == EXPECTED["3"]


def test_single_system_selector():
    """A bare System value resolves to just that system."""
    sib = _sibling()
    assert sib.resolve_systems("nintendo_snes") == [sib.System.NINTENDO_SNES]


def test_unknown_selector_never_resolves_silently():
    """An unrecognised selector must not quietly produce a system set.

    Today this returns None and the caller prints an error. The preset work replaces that
    with distinct typed errors (unknown name / unknown parent / cycle), so this accepts
    either contract — what it will not accept is a selector that silently resolves.
    """
    sib = _sibling()
    try:
        result = sib.resolve_systems("definitely-not-a-preset-or-system")
    except (ValueError, KeyError):
        return
    assert result is None


# --- the cross-script trap ---------------------------------------------------------


def test_only_level_5_contains_a_system_with_no_esde_dir():
    """Levels 1-4 are fully mapped; level 5 alone carries `sony_playstation_3`.

    `microsoft_xbox` and `microsoft_xbox_360` left this set on 2026-09-18, when the owner
    gave them ES-DE folders (`xbox`, `xbox360`).

    This is the exact boundary where the two scripts disagree: copy-library
    prints "No source ROMS" and continues, while provision-handheld's
    content_dir_for raises. Sharing one preset file gives both the same input, so install
    selection must never call content_dir_for.
    """
    sib = _sibling()
    unmapped = {s for s in sib.System if s not in sib.EsDeLibraryLayout.ROMS_SUBDIRS}
    # Empty since 2026-10-09, when ES-DE's `naomi` and `ps3` folders were mapped; level 5's PS3
    # was the one system a preset named with no ES-DE folder.
    assert unmapped == set()


# --- regressions ------------------------------------------------------------------


def test_resolved_systems_are_not_shared_state():
    """Mutating a resolved list must not corrupt the preset for the rest of the process.

    Regression: `_LEVELS["1"] is _LEVEL_1_SYSTEMS` was True, so level 1 handed out the
    very list it stored. The catalogue builds a fresh list per call.
    """
    sib = _sibling()
    first = sib.resolve_systems("1")
    first.append(sib.System.NINTENDO_SWITCH)
    assert len(sib.resolve_systems("1")) == COUNTS["1"]


# --- malformed preset files ---------------------------------------------------------
#
# A malformed *file* raises; an unrecognised *name* returns None. The split matters: one
# is something to fix, the other is something to correct, and they deserve different
# messages. Every error below names the offending value, because "invalid preset file"
# sends you reading YAML by eye.


def _write(tmp_path, body):
    path = tmp_path / "system_presets.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def test_extends_cycle_is_reported_with_the_path(tmp_path):
    """Impossible with list concatenation; reachable the moment `extends` exists."""
    sib = _sibling()
    path = _write(
        tmp_path,
        "system_presets:\n"
        "  a: {extends: b, systems: []}\n"
        "  b: {extends: a, systems: []}\n",
    )
    with pytest.raises(sib.SystemPresetError) as error:
        sib.SystemPresetCatalogue.resolve("a", path)
    assert "cycle" in str(error.value)
    assert "a -> b -> a" in str(error.value)


def test_unknown_extends_target_names_both(tmp_path):
    sib = _sibling()
    path = _write(tmp_path, "system_presets:\n  a: {extends: nope, systems: []}\n")
    with pytest.raises(sib.SystemPresetError) as error:
        sib.SystemPresetCatalogue.resolve("a", path)
    assert "`a` extends `nope`" in str(error.value)


def test_unknown_system_names_the_preset_and_the_value(tmp_path):
    sib = _sibling()
    path = _write(tmp_path, "system_presets:\n  a: {systems: [nintendo_snes, not_a_system]}\n")
    with pytest.raises(sib.SystemPresetError) as error:
        sib.SystemPresetCatalogue.resolve("a", path)
    assert "`a` names `not_a_system`" in str(error.value)


def test_colon_in_a_preset_name_is_rejected(tmp_path):
    """`sizes` decides the source is remote by finding a colon in its selector slot."""
    sib = _sibling()
    path = _write(tmp_path, "system_presets:\n  'nas-01:level-3': {systems: []}\n")
    with pytest.raises(sib.SystemPresetError) as error:
        sib.SystemPresetCatalogue.load(path)
    assert "colon" in str(error.value)


def test_missing_and_empty_files_are_reported_not_silently_empty(tmp_path):
    sib = _sibling()
    with pytest.raises(sib.SystemPresetError):
        sib.SystemPresetCatalogue.load(tmp_path / "absent.yaml")
    with pytest.raises(sib.SystemPresetError) as error:
        sib.SystemPresetCatalogue.load(_write(tmp_path, "# nothing here\n"))
    assert "system_presets:" in str(error.value)


def test_two_parents_naming_one_system_deduplicates_keeping_first_position(tmp_path):
    """Concatenation could not repeat; a diamond of `extends` can."""
    sib = _sibling()
    path = _write(
        tmp_path,
        "system_presets:\n"
        "  base: {systems: [nintendo_snes]}\n"
        "  mid: {extends: base, systems: [nintendo_nes]}\n"
        "  top: {extends: mid, systems: [nintendo_snes, sega_genesis]}\n",
    )
    resolved = [s.value for s in sib.SystemPresetCatalogue.resolve("top", path)]
    assert resolved == ["nintendo_snes", "nintendo_nes", "sega_genesis"]


def test_exact_name_wins_over_an_alias_rewrite(tmp_path):
    """A preset literally named `level_9` must not be rewritten to `level-9`."""
    sib = _sibling()
    path = _write(
        tmp_path,
        "system_presets:\n"
        "  level_9: {systems: [nintendo_snes]}\n"
        "  level-9: {systems: [sega_genesis]}\n",
    )
    assert sib.SystemPresetCatalogue.resolve("level_9", path) == [sib.System.NINTENDO_SNES]
    assert sib.SystemPresetCatalogue.resolve("level-9", path) == [sib.System.SEGA_GENESIS]


# --- `all`, and the phases `--only` selects -------------------------------------------


def test_all_resolves_to_every_system():
    """The reason it exists: `level-5` is the widest preset and still misses four
    systems that have BIOS sources — 3DS, DS, Neo Geo and Vita, which is Azahar,
    melonDS and Vita3K. Staging BIOS to test every emulator needs a selector that
    means everything, and a hand-written preset listing all 49 would rot.
    """
    sib = _sibling()
    every = sib.SystemPresetCatalogue.resolve(sib.ALL_SYSTEMS)
    assert every == list(sib.System)
    assert len(every) == 49

    widest = sib.SystemPresetCatalogue.resolve("level-5")
    assert set(widest) < set(every), "level-5 should be a strict subset"

    import yaml

    bios = set(yaml.safe_load(SOURCE_CONFIG_FILE.read_text())["bios_subdirs"])
    assert bios - {s.value for s in widest}, "level-5 must be missing some BIOS systems"
    assert not bios - {s.value for s in every}, "`all` must cover every BIOS system"


def test_all_is_case_insensitive_and_beats_any_preset(tmp_path):
    """Resolved before the file is consulted, so a preset cannot shadow it — which is
    why declaring one is a load error rather than a silent no-op."""
    sib = _sibling()
    for spelling in ("all", "ALL", " All "):
        assert sib.SystemPresetCatalogue.resolve(spelling) == list(sib.System)

    path = _write(tmp_path, "system_presets:\n  all: {systems: [nintendo_snes]}\n")
    with pytest.raises(sib.SystemPresetError) as error:
        sib.SystemPresetCatalogue.load(path)
    assert "reserved" in str(error.value)


def test_all_is_not_listed_as_a_preset():
    """`names()` feeds `adopt`'s preset scoring against the ROM folders a card holds.
    "Everything" would never be the right guess for a card, and would outscore the
    preset that is."""
    sib = _sibling()
    assert sib.ALL_SYSTEMS not in sib.SystemPresetCatalogue.names()
    # Exact, and in declaration order, because `adopt` ranks with a stable sort over this list:
    # a card preset holding exactly a level's systems ties that level and must lose to it, which
    # only holds while the levels are declared first. See test_a_card_preset_loses_a_tie_to_its_level.
    assert sib.SystemPresetCatalogue.names() == [
        "level-1", "level-2", "level-3", "level-4", "level-5", "128gb", "256gb", "512gb",
    ]


def test_resolve_systems_accepts_all_like_any_other_selector():
    sib = _sibling()
    assert sib.resolve_systems(sib.ALL_SYSTEMS) == list(sib.System)


def test_the_phase_map_matches_the_methods_it_names():
    """The flag's choices come from this map, so they cannot drift from what it
    controls — but only if every name in it is a real method."""
    sib = _sibling()
    assert list(sib.COPY_PHASES) == ["bios", "roms", "media"]
    for phase, method in sib.COPY_PHASES.items():
        assert callable(getattr(sib.FileCopier, method)), phase


def _phases_run(argv):
    """Which copy phases `main` would run for these arguments, without copying.

    Goes through the real `build_parser()`. Rebuilding the argument here would leave
    these tests passing if `--only` ever reverted to argparse's default `store`,
    which is precisely the regression they exist to catch.
    """
    sib = _sibling()
    only = copy_library.build_parser().parse_args(["esde", "/dest", "level-1", *argv]).only
    return [p for p in sib.COPY_PHASES if only is None or p in only]


def test_omitting_the_flag_runs_all_three_phases():
    """Every invocation that exists today omits it, so this is the path that must not
    change."""
    assert _phases_run([]) == ["bios", "roms", "media"]


def test_one_flag_selects_one_phase():
    assert _phases_run(["--only", "bios"]) == ["bios"]
    assert _phases_run(["--only", "media"]) == ["media"]


def test_repeating_the_flag_adds_phases_rather_than_replacing():
    """With argparse's default `store`, `--only bios --only roms` keeps `roms` and
    drops the bios request silently. `append` is what makes repetition mean both."""
    assert _phases_run(["--only", "bios", "--only", "roms"]) == ["bios", "roms"]
    # Declaration order, not argument order: the phases have a fixed sequence.
    assert _phases_run(["--only", "media", "--only", "bios"]) == ["bios", "media"]


def test_a_repeated_value_runs_its_phase_once():
    assert _phases_run(["--only", "bios", "--only", "bios"]) == ["bios"]


def test_every_shipped_preset_resolves():
    """Body validation, made deliberate rather than incidental.

    `SystemPresetCatalogue.load` validates preset *names* only — colon, the reserved `all`,
    mapping-ness. The `systems:` values and the `extends:` target are validated lazily
    in `_expand`, so a preset nobody resolves is never checked at all: adding
    `level-6: {systems: [nintendo_snez]}` to the shipped file today fails only two
    `adopt` tests, and only because `match_system_presets` happens to resolve every preset to
    score a card. Narrow that call and the coverage disappears with nothing going red.
    """
    sib = _sibling()
    names = sib.SystemPresetCatalogue.names()
    assert names, "no presets at all would make this test vacuous"
    for name in names:
        systems = sib.SystemPresetCatalogue.resolve(name)
        assert systems, f"preset `{name}` resolves to nothing"
        assert len(systems) == len(set(systems)), f"preset `{name}` repeats a system"


def test_a_bad_system_in_an_unselected_preset_is_still_found(tmp_path):
    """Validation is eager, so a preset nobody resolves is still checked.

    It used to happen inside `_expand`, which only runs for a preset you actually
    select. A typo in a level you never used shipped silently — verified before the
    change: `resolve("used")` returned its systems happily with a broken `unused:`
    sitting in the same file. The only thing catching it was `match_presets` scoring
    every preset from two `adopt` tests, which is a coincidence, not a guard.
    """
    sib = _sibling()
    path = _write(
        tmp_path,
        "system_presets:\n"
        "  used: {systems: [nintendo_snes]}\n"
        "  unused: {systems: [nintendo_snez]}\n",
    )
    with pytest.raises(sib.SystemPresetError) as excinfo:
        sib.SystemPresetCatalogue.resolve("used", path)
    assert "unused" in str(excinfo.value)
    assert "nintendo_snez" in str(excinfo.value)
