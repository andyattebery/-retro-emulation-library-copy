"""System presets: how a preset resolves, and every way the preset file can be wrong.

A test that needs a particular preset writes its own file. The shipped file is never compared with
a copy of what it holds; it is asserted on only for rules it must keep -- each level extends the
one below, and every preset resolves.
"""

import pytest

from library.paths import SYSTEM_PRESETS_FILE
from library.presets import Presets, SystemPresetError
from library.systems import System


def _load(tmp_path, body: str) -> Presets:
    path = tmp_path / "system_presets.yaml"
    path.write_text(body, encoding="utf-8")
    return Presets.load(path)


def _systems(presets: Presets, selector: str) -> list[System]:
    return list(presets.match(selector).systems)


# --- the shipped file ----------------------------------------------------------------


def test_every_shipped_preset_resolves():
    """Loading resolves every preset through its `extends:` chain, so a broken one fails here
    whether or not anybody selects it."""
    presets = Presets.load(SYSTEM_PRESETS_FILE)
    assert presets.names(), "no presets at all would make this test vacuous"


def test_each_level_extends_the_one_below_at_the_end():
    """The definition of a level, so it is checked on the shipped file -- as a rule, not against
    a copy of what each level holds.

    Order is load-bearing: systems are copied in the order given, so a reordering would change
    the order files are copied and the order progress is printed. Asserting *prefix* rather than
    *superset* also pins where the additions land, which a set comparison would not.
    """
    presets = Presets.load(SYSTEM_PRESETS_FILE)
    levels = sorted((n for n in presets.names() if n.startswith("level-")),
                    key=lambda n: int(n.removeprefix("level-")))
    assert len(levels) > 1, "fewer than two levels would make this test vacuous"
    for lower_name, name in zip(levels, levels[1:]):
        lower, this = _systems(presets, lower_name), _systems(presets, name)
        assert this[: len(lower)] == lower, f"{name} does not start with {lower_name}"
        assert len(this) > len(lower), f"{name} adds nothing to {lower_name}"


# --- resolving -----------------------------------------------------------------------


@pytest.mark.parametrize("selector", ["3", "level-3", "level_3", "LEVEL-3", "Level_3", " level-3 "])
def test_level_selector_aliases(selector, tmp_path):
    """Matching lowercases and strips, and maps a bare digit and `level_` to `level-`."""
    presets = _load(tmp_path, "system_presets:\n  level-3: {systems: [nintendo_snes]}\n")
    assert _systems(presets, selector) == [System.NINTENDO_SNES]


def test_an_unknown_name_matches_nothing(tmp_path):
    presets = _load(tmp_path, "system_presets:\n  a: {systems: [nintendo_snes]}\n")
    assert presets.match("b") is None


def test_exact_name_wins_over_an_alias_rewrite(tmp_path):
    """A preset literally named `level_9` must not be rewritten to `level-9`."""
    presets = _load(tmp_path, "system_presets:\n"
                              "  level_9: {systems: [nintendo_snes]}\n"
                              "  level-9: {systems: [sega_genesis]}\n")
    assert _systems(presets, "level_9") == [System.NINTENDO_SNES]
    assert _systems(presets, "level-9") == [System.SEGA_GENESIS]


def test_two_parents_naming_one_system_deduplicates_keeping_first_position(tmp_path):
    """Concatenation could not repeat; a diamond of `extends` can."""
    presets = _load(tmp_path, "system_presets:\n"
                              "  base: {systems: [nintendo_snes]}\n"
                              "  mid: {extends: base, systems: [nintendo_nes]}\n"
                              "  top: {extends: mid, systems: [nintendo_snes, sega_genesis]}\n")
    assert [s.value for s in _systems(presets, "top")] == [
        "nintendo_snes", "nintendo_nes", "sega_genesis"]


def test_a_child_preset_overrides_its_parents_variant(tmp_path):
    """The opposite merge rule from `systems:`, and the whole reason variants are their own
    block: `systems:` keeps a system's *first* position, so a variant written inline there could
    never be overridden by a preset that extends another."""
    presets = _load(tmp_path, (
        "system_presets:\n"
        "  parent: {systems: [nintendo_gamecube], rom_variants: {nintendo_gamecube: minimal}}\n"
        "  child: {extends: parent, rom_variants: {nintendo_gamecube: best}}\n"
        "  quiet: {extends: parent}\n"
    ))
    assert presets.match("parent").rom_variants == {System.NINTENDO_GAMECUBE: "minimal"}
    assert presets.match("child").rom_variants == {System.NINTENDO_GAMECUBE: "best"}
    assert presets.match("quiet").rom_variants == {System.NINTENDO_GAMECUBE: "minimal"}


# --- a malformed file is refused at load, whole ------------------------------------------
#
# Every preset is checked and resolved when the file loads, selected or not: checking only what
# was selected meant a typo in a level nobody used shipped silently.


@pytest.mark.parametrize("text, expected", [
    ("system_presets: [\n", "is not valid YAML"),
    ("- a list\n", "`system_presets:`"),
    ("# nothing here\n", "`system_presets:`"),
    ("system_presets:\n  5: {systems: [nintendo_snes]}\n", "must be a string"),
    ("system_presets:\n  p: {systems: nintendo_snes}\n", "`systems:` must be a list"),
    ("system_presets:\n  p: {extends: [q]}\n  q: {systems: [nintendo_snes]}\n",
     "`extends:` must name"),
    # Selectors are matched lower-cased and stripped, so these could never be selected.
    ("system_presets:\n  MyPreset: {systems: [nintendo_snes]}\n", "lower-case"),
    ("system_presets:\n  ' p': {systems: [nintendo_snes]}\n", "lower-case"),
    ("system_presets:\n  all: {systems: [nintendo_snes]}\n", "reserved"),
    ("system_presets:\n  a: {systems: [nintendo_snes], rom_variant: {}}\n",
     "unknown key `rom_variant`"),
    ("system_presets:\n  a: {systems: [nintendo_snes], rom_variants: [x]}\n", "not a mapping"),
    ("system_presets:\n  a: {systems: [nintendo_snes], rom_variants: {nintendo_snez: best}}\n",
     "nintendo_snez"),
    ("system_presets:\n  a: {systems: [nintendo_snes], rom_variants: {nintendo_snes: 3}}\n",
     "must name a variant"),
    ("system_presets:\n  a: {systems: [nintendo_snes], rom_variants: {nintendo_nes: best}}\n",
     "does not include"),
    ("system_presets:\n  a: {extends: b, systems: []}\n  b: {extends: a, systems: []}\n",
     "a -> b -> a"),
    ("system_presets:\n  a: {extends: nope, systems: [nintendo_snes]}\n", "`a` extends `nope`"),
    ("system_presets:\n  a: {systems: [nintendo_snes, not_a_system]}\n", "`a` names `not_a_system`"),
])
def test_a_malformed_file_is_refused_at_load_with_a_message(tmp_path, text, expected):
    with pytest.raises(SystemPresetError) as error:
        _load(tmp_path, text)
    assert expected in str(error.value)


@pytest.mark.parametrize("body", [
    "{description: fill in later}",
    "",
    "{systems: 0}",
    "{systems: [nintendo_snes], extends: ''}",
    "{systems: [nintendo_snes], rom_variants: []}",
])
def test_a_preset_that_selects_nothing_or_is_mistyped_is_refused(tmp_path, body):
    """Each of these read as "nothing" and loaded: selecting it ran every phase over no systems,
    printed nothing and exited 0, or quietly dropped a parent's systems."""
    with pytest.raises(SystemPresetError):
        _load(tmp_path, f"system_presets:\n  todo: {body}\n")


def test_a_bad_system_in_an_unselected_preset_is_still_found(tmp_path):
    with pytest.raises(SystemPresetError) as error:
        _load(tmp_path, "system_presets:\n"
                        "  used: {systems: [nintendo_snes]}\n"
                        "  unused: {systems: [nintendo_snez]}\n")
    assert "unused" in str(error.value) and "nintendo_snez" in str(error.value)


def test_missing_and_unreadable_files_are_reported(tmp_path):
    with pytest.raises(SystemPresetError):
        Presets.load(tmp_path / "absent.yaml")
    path = tmp_path / "system_presets.yaml"
    path.write_bytes("system_presets:\n  p: {systems: [nintendo_snes]}\n# café\n".encode("latin-1"))
    with pytest.raises(SystemPresetError) as error:
        Presets.load(path)
    assert "not UTF-8" in str(error.value)
