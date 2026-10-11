"""System presets: how a selector resolves, what a malformed preset file reports, `all`, and the
phases `--only` selects.

A test that needs a particular preset writes its own file. The shipped file is never compared with
a copy of what it holds; it is asserted on only for rules it must keep — each level extends the
one below, and every preset resolves.
"""

import sys

import pytest

from library import copy_library
from library.copying import COPY_PHASES, FileCopier, resolve_systems
from library.presets import ALL_SYSTEMS, SystemPresetCatalogue, SystemPresetError
from library.systems import System


def _write(tmp_path, body):
    path = tmp_path / "system_presets.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def _levels() -> list[str]:
    """The shipped `level-N` presets, lowest first."""
    names = [name for name in SystemPresetCatalogue.names() if name.startswith("level-")]
    return sorted(names, key=lambda name: int(name.removeprefix("level-")))


# --- the levels --------------------------------------------------------------------


def test_each_level_extends_the_one_below_at_the_end():
    """The definition of a level, so it is checked on the shipped file — as a rule, not against
    a copy of what each level holds.

    Order is load-bearing: FileCopier iterates `systems` in the order it is given, so a
    reordering would change the order files are copied and the order progress is printed.
    Asserting *prefix* rather than *superset* also pins where the additions land, which a set
    comparison would not.
    """
    levels = _levels()
    assert len(levels) > 1, "fewer than two levels would make this test vacuous"
    for lower_name, name in zip(levels, levels[1:]):
        lower = SystemPresetCatalogue.resolve(lower_name)
        this = SystemPresetCatalogue.resolve(name)
        assert this[: len(lower)] == lower, f"{name} does not start with {lower_name}"
        assert len(this) > len(lower), f"{name} adds nothing to {lower_name}"


# --- selectors ---------------------------------------------------------------------


@pytest.mark.parametrize("selector", ["3", "level-3", "level_3", "LEVEL-3", "Level_3"])
def test_level_selector_aliases(selector, tmp_path):
    """Normalisation lowercases, and maps a bare digit and `level_` to `level-`."""
    path = _write(tmp_path, "system_presets:\n  level-3: {systems: [nintendo_snes]}\n")
    assert SystemPresetCatalogue.resolve(selector, path) == [System.NINTENDO_SNES]


def test_single_system_selector():
    """A bare System value resolves to just that system."""
    assert resolve_systems("nintendo_snes") == [System.NINTENDO_SNES]


def test_unknown_selector_never_resolves_silently():
    """An unrecognised selector is None, never a system set: the caller prints what was on offer
    (`_resolve_or_report`)."""
    assert resolve_systems("definitely-not-a-preset-or-system") is None


# --- regressions ------------------------------------------------------------------


def test_resolved_systems_are_not_shared_state():
    """Mutating a resolved list must not corrupt the preset for the rest of the process.

    Regression: `_LEVELS["1"] is _LEVEL_1_SYSTEMS` was True, so level 1 handed out the
    very list it stored. The catalogue builds a fresh list per call.
    """
    first = resolve_systems("1")
    count = len(first)
    first.append(System.NINTENDO_SWITCH)
    assert len(resolve_systems("1")) == count


# --- malformed preset files ---------------------------------------------------------
#
# A malformed *file* raises; an unrecognised *name* returns None. The split matters: one
# is something to fix, the other is something to correct, and they deserve different
# messages. Every error below names the offending value, because "invalid preset file"
# sends you reading YAML by eye.


def test_extends_cycle_is_reported_with_the_path(tmp_path):
    """Impossible with list concatenation; reachable the moment `extends` exists."""
    path = _write(
        tmp_path,
        "system_presets:\n"
        "  a: {extends: b, systems: []}\n"
        "  b: {extends: a, systems: []}\n",
    )
    with pytest.raises(SystemPresetError) as error:
        SystemPresetCatalogue.resolve("a", path)
    assert "cycle" in str(error.value)
    assert "a -> b -> a" in str(error.value)


def test_unknown_extends_target_names_both(tmp_path):
    path = _write(tmp_path, "system_presets:\n  a: {extends: nope, systems: []}\n")
    with pytest.raises(SystemPresetError) as error:
        SystemPresetCatalogue.resolve("a", path)
    assert "`a` extends `nope`" in str(error.value)


def test_unknown_system_names_the_preset_and_the_value(tmp_path):
    path = _write(tmp_path, "system_presets:\n  a: {systems: [nintendo_snes, not_a_system]}\n")
    with pytest.raises(SystemPresetError) as error:
        SystemPresetCatalogue.resolve("a", path)
    assert "`a` names `not_a_system`" in str(error.value)


def test_colon_in_a_preset_name_is_rejected(tmp_path):
    """`sizes` decides the source is remote by finding a colon in its selector slot."""
    path = _write(tmp_path, "system_presets:\n  'nas-01:level-3': {systems: []}\n")
    with pytest.raises(SystemPresetError) as error:
        SystemPresetCatalogue.load(path)
    assert "colon" in str(error.value)


@pytest.mark.parametrize("text, expected", [
    ("system_presets: [\n", "is not valid YAML"),
    ("- a list\n", "`system_presets:`"),
    ("system_presets:\n  5: {systems: [nintendo_snes]}\n", "must be a string"),
    ("system_presets:\n  p: {systems: nintendo_snes}\n", "`systems:` must be a list"),
    ("system_presets:\n  p: {extends: [q]}\n  q: {systems: []}\n", "`extends:` must name"),
    # Selectors are matched lower-cased, so a capital letter or a space makes a preset that
    # nothing can select.
    ("system_presets:\n  MyPreset: {systems: [nintendo_snes]}\n", "lower-case"),
    ("system_presets:\n  ' p': {systems: [nintendo_snes]}\n", "lower-case"),
])
def test_a_malformed_file_is_refused_at_load_with_a_message(tmp_path, text, expected):
    """Each of these was a bare AttributeError or TypeError, or a preset nobody could select."""
    with pytest.raises(SystemPresetError) as error:
        SystemPresetCatalogue.load(_write(tmp_path, text))
    assert expected in str(error.value)


def test_missing_and_empty_files_are_reported_not_silently_empty(tmp_path):
    with pytest.raises(SystemPresetError):
        SystemPresetCatalogue.load(tmp_path / "absent.yaml")
    with pytest.raises(SystemPresetError) as error:
        SystemPresetCatalogue.load(_write(tmp_path, "# nothing here\n"))
    assert "system_presets:" in str(error.value)


def test_two_parents_naming_one_system_deduplicates_keeping_first_position(tmp_path):
    """Concatenation could not repeat; a diamond of `extends` can."""
    path = _write(
        tmp_path,
        "system_presets:\n"
        "  base: {systems: [nintendo_snes]}\n"
        "  mid: {extends: base, systems: [nintendo_nes]}\n"
        "  top: {extends: mid, systems: [nintendo_snes, sega_genesis]}\n",
    )
    resolved = [s.value for s in SystemPresetCatalogue.resolve("top", path)]
    assert resolved == ["nintendo_snes", "nintendo_nes", "sega_genesis"]


def test_exact_name_wins_over_an_alias_rewrite(tmp_path):
    """A preset literally named `level_9` must not be rewritten to `level-9`."""
    path = _write(
        tmp_path,
        "system_presets:\n"
        "  level_9: {systems: [nintendo_snes]}\n"
        "  level-9: {systems: [sega_genesis]}\n",
    )
    assert SystemPresetCatalogue.resolve("level_9", path) == [System.NINTENDO_SNES]
    assert SystemPresetCatalogue.resolve("level-9", path) == [System.SEGA_GENESIS]


# --- `all`, and the phases `--only` selects -------------------------------------------


def test_all_is_case_insensitive_and_beats_any_preset(tmp_path):
    """Resolved before the file is consulted, so a preset cannot shadow it — which is
    why declaring one is a load error rather than a silent no-op."""
    for spelling in ("all", "ALL", " All "):
        assert SystemPresetCatalogue.resolve(spelling) == list(System)

    path = _write(tmp_path, "system_presets:\n  all: {systems: [nintendo_snes]}\n")
    with pytest.raises(SystemPresetError) as error:
        SystemPresetCatalogue.load(path)
    assert "reserved" in str(error.value)


def test_resolve_systems_accepts_all_like_any_other_selector():
    assert resolve_systems(ALL_SYSTEMS) == list(System)


def test_the_phase_map_matches_the_methods_it_names():
    """The flag's choices come from this map, so they cannot drift from what it
    controls — but only if every name in it is a real method."""
    for phase, method in COPY_PHASES.items():
        assert callable(getattr(FileCopier, method)), phase


def _phases_run(argv, monkeypatch):
    """Which copy phases `main` runs for these arguments, each phase method replaced by a
    recorder so nothing is copied.

    Through `main` itself, not a copy of its loop: a helper that re-implemented the loop would
    keep passing if `main` ran a repeated phase twice. And through the real `build_parser()`,
    which is what catches `--only` reverting to argparse's default `store`.
    """
    ran = []
    for phase, method in COPY_PHASES.items():
        monkeypatch.setattr(FileCopier, method,
                            lambda self, systems, phase=phase: ran.append(phase))
    monkeypatch.setattr(sys, "argv",
                        ["copy-library", "esde", "/dest", "level-1", "--dry-run", *argv])
    assert copy_library.main() == 0
    return ran


def test_omitting_the_flag_runs_all_three_phases(monkeypatch):
    """Every invocation that exists today omits it, so this is the path that must not
    change."""
    assert _phases_run([], monkeypatch) == list(COPY_PHASES)


def test_one_flag_selects_one_phase(monkeypatch):
    assert _phases_run(["--only", "bios"], monkeypatch) == ["bios"]
    assert _phases_run(["--only", "media"], monkeypatch) == ["media"]


def test_repeating_the_flag_adds_phases_rather_than_replacing(monkeypatch):
    """With argparse's default `store`, `--only bios --only roms` keeps `roms` and
    drops the bios request silently. `append` is what makes repetition mean both."""
    assert _phases_run(["--only", "bios", "--only", "roms"], monkeypatch) == ["bios", "roms"]
    # Declaration order, not argument order: the phases have a fixed sequence.
    assert _phases_run(["--only", "media", "--only", "bios"], monkeypatch) == ["bios", "media"]


def test_a_repeated_value_runs_its_phase_once(monkeypatch):
    assert _phases_run(["--only", "bios", "--only", "bios"], monkeypatch) == ["bios"]


def test_every_shipped_preset_resolves():
    """`load` checks every preset's name, keys, `systems:` and `rom_variants:`, but not its
    `extends:` target or a cycle: those are found only by `_expand`, which runs for a preset
    somebody resolves. So this resolves every shipped preset, and a broken `extends:` in one
    nobody selects still fails here."""
    names = SystemPresetCatalogue.names()
    assert names, "no presets at all would make this test vacuous"
    for name in names:
        assert SystemPresetCatalogue.resolve(name), f"preset `{name}` resolves to nothing"


def test_a_bad_system_in_an_unselected_preset_is_still_found(tmp_path):
    """Validation is eager, so a preset nobody resolves is still checked.

    It used to happen inside `_expand`, which only runs for a preset you actually
    select. A typo in a level you never used shipped silently — verified before the
    change: `resolve("used")` returned its systems happily with a broken `unused:`
    sitting in the same file.
    """
    path = _write(
        tmp_path,
        "system_presets:\n"
        "  used: {systems: [nintendo_snes]}\n"
        "  unused: {systems: [nintendo_snez]}\n",
    )
    with pytest.raises(SystemPresetError) as excinfo:
        SystemPresetCatalogue.resolve("used", path)
    assert "unused" in str(excinfo.value)
    assert "nintendo_snez" in str(excinfo.value)
