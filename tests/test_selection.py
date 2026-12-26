"""Selecting: which systems a selector names, and which ROM variant each takes.

`source_config.yaml` says what the NAS holds; a preset chooses between the directories it offers;
`--rom-variant` overrides that for one run.
"""

import pytest
import yaml

from library.paths import SOURCE_CONFIG_FILE, SYSTEM_PRESETS_FILE
from library.presets import Presets
from library.selection import SelectionError, parse_rom_variants, select
from library.source_config import SourceConfig, SourceError
from library.systems import System

SOURCE = {
    "source_bios_dir": "/bios", "source_roms_dir": "/roms",
    "source_batocera_artwork_dir": "/art/batocera", "source_esde_artwork_dir": "/art/esde",
    "source_host": "nas", "bios_subdirs": {},
    "roms_subdirs": {
        "nintendo_snes": "SNES",
        "nintendo_gamecube": {"default": "best", "variants": {"best": "GC", "minimal": "GC (M)"}},
        "sony_playstation": {"default": "tiny", "variants": {"tiny": "PS", "minimal": "PS (M)"}},
    },
}


@pytest.fixture
def source(tmp_path) -> SourceConfig:
    path = tmp_path / "source_config.yaml"
    path.write_text(yaml.safe_dump(SOURCE), encoding="utf-8")
    return SourceConfig.load(path)


def _presets(tmp_path, body: str) -> Presets:
    path = tmp_path / "system_presets.yaml"
    path.write_text(body, encoding="utf-8")
    return Presets.load(path)


@pytest.fixture
def presets(tmp_path) -> Presets:
    return _presets(tmp_path, (
        "system_presets:\n"
        "  p:\n"
        "    systems: [nintendo_gamecube, sony_playstation]\n"
        "    rom_variants: {nintendo_gamecube: minimal, sony_playstation: minimal}\n"
    ))


# --- selectors -----------------------------------------------------------------------


def test_a_bare_system_value_selects_just_that_system(presets, source):
    assert select("nintendo_snes", None, presets, source).systems == [System.NINTENDO_SNES]


@pytest.mark.parametrize("spelling", ["all", "ALL", " All "])
def test_all_selects_every_system_and_chooses_no_variant(presets, source, spelling):
    """`all` is not a preset, so it can carry no choice -- every system takes its `default:`."""
    selection = select(spelling, None, presets, source)
    assert selection.systems == list(System)
    assert selection.variants == {}


def test_an_unknown_selector_names_what_was_on_offer(presets, source):
    """Presets and systems both: a mistyped preset name answered with system names alone told
    nobody the presets existed."""
    with pytest.raises(SelectionError) as error:
        select("definitely-not-a-preset", None, presets, source)
    message = str(error.value)
    assert "is not a supported preset or system" in message
    assert "Presets: p, all" in message and "nintendo_snes" in message


def test_selections_are_not_shared_state(presets, source):
    """Mutating a selection must not corrupt the preset for the rest of the process."""
    first = select("p", None, presets, source)
    first.systems.append(System.NINTENDO_SWITCH)
    first.variants[System.NINTENDO_SWITCH] = "x"
    again = select("p", None, presets, source)
    assert System.NINTENDO_SWITCH not in again.systems
    assert System.NINTENDO_SWITCH not in again.variants


def test_several_systems_are_one_selector_in_the_order_given(presets, source):
    """Each once: the order is the one they are copied in."""
    selection = select("sony_playstation, nintendo_snes,sega_saturn,atari_lynx,sony_playstation,"
                       "nintendo_gamecube,sega_cd", ["sony_playstation=minimal"], presets, source)
    assert selection.systems == [System.SONY_PLAYSTATION, System.NINTENDO_SNES,
                                 System.SEGA_SATURN, System.ATARI_LYNX, System.NINTENDO_GAMECUBE,
                                 System.SEGA_CD]
    assert selection.variants == {System.SONY_PLAYSTATION: "minimal"}


@pytest.mark.parametrize("selector, expected", [
    ("nintendo_snes,nintendo_gamecub", "Did you mean `nintendo_gamecube`"),
    ("nintendo_snes,", "names ``"),
    # Presets are chosen alone: which variants would two of them, or one and a system, take?
    ("nintendo_snes,p", "names `p`, which is not a system"),
    ("all,nintendo_snes", "names `all`, which is not a system"),
])
def test_only_systems_can_be_listed_together(presets, source, selector, expected):
    with pytest.raises(SelectionError) as error:
        select(selector, None, presets, source)
    assert expected in str(error.value)


# --- the flag ------------------------------------------------------------------------


def test_the_flag_beats_the_preset_and_each_choice_says_where_it_came_from(presets, source):
    selection = select("p", ["nintendo_gamecube=best"], presets, source)
    assert selection.variants == {System.NINTENDO_GAMECUBE: "best",
                                  System.SONY_PLAYSTATION: "minimal"}
    assert selection.origins == {System.NINTENDO_GAMECUBE: "--rom-variant",
                                 System.SONY_PLAYSTATION: "preset p"}


def test_the_flag_is_repeatable():
    assert parse_rom_variants(["nintendo_gamecube=minimal", "sega_saturn=complete"]) == {
        System.NINTENDO_GAMECUBE: "minimal", System.SEGA_SATURN: "complete"}


@pytest.mark.parametrize("pair", ["nintendo_gamecube", "nintendo_gamecube=", "=minimal"])
def test_a_malformed_flag_names_the_form_it_wanted(pair):
    with pytest.raises(SelectionError) as error:
        parse_rom_variants([pair])
    assert "<system>=<variant>" in str(error.value)


def test_an_unknown_system_in_the_flag_suggests_the_near_miss():
    with pytest.raises(SelectionError) as error:
        parse_rom_variants(["nintendo_gamecub=minimal"])
    assert "nintendo_gamecube" in str(error.value)


def test_a_flag_for_a_system_the_selector_does_not_select_is_refused(presets, source):
    """It read as a choice and was not one, so it is refused as a preset's would be."""
    with pytest.raises(SelectionError) as error:
        select("nintendo_snes", ["nintendo_gamecube=minimal"], presets, source)
    assert "nintendo_gamecube" in str(error.value) and "does not select" in str(error.value)


@pytest.mark.parametrize("flags, body", [
    (["nintendo_gamecube=nope"], None),
    (None, "system_presets:\n  q: {systems: [nintendo_gamecube], "
           "rom_variants: {nintendo_gamecube: nope}}\n"),
])
def test_a_variant_the_source_does_not_offer_is_refused_before_anything_runs(
        tmp_path, presets, source, flags, body):
    """Checked at selection, not when the ROM phase reaches the system: that was a traceback
    after the BIOS phase had already copied."""
    selector = "p" if body is None else "q"
    chosen_presets = presets if body is None else _presets(tmp_path, body)
    with pytest.raises(SourceError) as error:
        select(selector, flags, chosen_presets, source)
    assert "best, minimal" in str(error.value)


# --- the shipped files together --------------------------------------------------------


def test_every_shipped_preset_chooses_a_variant_that_exists():
    """The cross-file check: nothing but this -- or a real run -- joins a preset's variant name to
    the directories source_config.yaml offers."""
    source = SourceConfig.load(SOURCE_CONFIG_FILE)
    presets = Presets.load(SYSTEM_PRESETS_FILE)
    for name in presets.names():
        selection = select(name, None, presets, source)
        for system, variant in selection.variants.items():
            assert not source.is_default_variant(system, variant), (
                f"{name} names {system.value}={variant}, which is already the default")
