"""The copy plan: every transfer a run makes, in order, and every system a phase skips and why.
Built from a made-up source config and a made-up layout, so each reason is produced on purpose."""

import json

import pytest
import yaml

from library import copy_plan
from library.copy_plan import (NO_BIOS_DIR, NO_BIOS_SOURCE, NO_ROMS, NOT_IN_LAYOUT, PHASES,
                               Transfer)
from library.library_layouts import documents, open_layout
from library.selection import Selection
from library.source_config import SourceConfig
from library.systems import System

SOURCE = {"source_bios_dir": "/bios", "source_roms_dir": "/roms",
          "source_batocera_artwork_dir": "/art/batocera", "source_esde_artwork_dir": "/art/esde",
          "remote_hostname": "nas",
          "bios_subdirs": {"nintendo_snes": "SNES", "sony_playstation": "PS",
                           "sony_playstation_3": "PS3"},
          "roms_subdirs": {"nintendo_snes": "SNES", "sega_saturn": "Saturn",
                           "sony_playstation": {"default": "tiny",
                                                "variants": {"tiny": "PS", "minimal": "PS (M)"}}}}

# SNES: BIOS dir and ROM dir. PlayStation: ROM dir, no BIOS dir and no default, so its BIOS has
# nowhere to go. PS3: BIOS, and a ROM dir but no ROMs on the source. Saturn: ROMs, and no dir in
# the layout.
LAYOUT = {"format": documents.FORMAT, "label": "Made Up", "roms": "{dst}/roms/{dir}",
          "media_source": "esde", "media": "{dst}/media/{dir}",
          "systems": {"nintendo_snes": {"rom_dirs": ["snes"], "bios_dirs": ["{dst}/bios/snes"]},
                      "sony_playstation": {"rom_dirs": ["psx"]},
                      "sony_playstation_3": {"rom_dirs": ["ps3"], "bios_dirs": ["{dst}/bios/ps3"]}}}


@pytest.fixture
def source(tmp_path) -> SourceConfig:
    path = tmp_path / "source_config.yaml"
    path.write_text(yaml.safe_dump(SOURCE), encoding="utf-8")
    return SourceConfig.load(path)


@pytest.fixture(autouse=True)
def layout(tmp_path, monkeypatch):
    directory = tmp_path / "layouts"
    directory.mkdir()
    (directory / "made-up.json").write_text(json.dumps(LAYOUT), encoding="utf-8")
    monkeypatch.setattr(documents, "LIBRARY_LAYOUT_DIR", directory)


def _plan(source, systems, phases=PHASES, variants=None, origins=None):
    selection = Selection(systems, variants or {}, origins or {})
    return copy_plan.build(selection, open_layout("made-up", "/CARD"), source, "/CARD", "p",
                           phases)


def test_transfers_run_phase_by_phase_with_the_old_slashes(source):
    """BIOS for every system, then ROMs, then media; a source always ends in `/` (its contents),
    and the destinations keep the forms the copy has always used."""
    plan = _plan(source, [System.NINTENDO_SNES, System.SONY_PLAYSTATION])
    assert plan.transfers == [
        Transfer("bios", System.NINTENDO_SNES, "/bios/SNES/", "/CARD/bios/snes/"),
        Transfer("roms", System.NINTENDO_SNES, "/roms/SNES/", "/CARD/roms/snes"),
        Transfer("roms", System.SONY_PLAYSTATION, "/roms/PS/", "/CARD/roms/psx"),
        Transfer("media", System.NINTENDO_SNES, "/art/esde/snes/", "/CARD/media/snes/"),
        Transfer("media", System.SONY_PLAYSTATION, "/art/esde/psx/", "/CARD/media/psx/"),
    ]


def test_every_skip_is_grouped_by_its_reason_in_report_order(source):
    """A system the layout holds no ROM dir for is listed only as that: that it also has no BIOS
    source, or no BIOS dir, says nothing more."""
    plan = _plan(source, [System.NINTENDO_SNES, System.SONY_PLAYSTATION,
                          System.SONY_PLAYSTATION_3, System.SEGA_SATURN, System.SEGA_GENESIS])
    assert plan.skipped() == {
        NO_BIOS_SOURCE: [System.SEGA_GENESIS],
        NO_BIOS_DIR: [System.SONY_PLAYSTATION],
        NO_ROMS: [System.SONY_PLAYSTATION_3, System.SEGA_GENESIS],
        NOT_IN_LAYOUT: [System.SEGA_SATURN],
    }


def test_only_the_chosen_phases_are_planned_or_skipped(source):
    plan = _plan(source, [System.NINTENDO_SNES, System.SEGA_SATURN], phases=("roms",))
    assert [t.phase for t in plan.transfers] == ["roms"]
    assert plan.skipped() == {NOT_IN_LAYOUT: [System.SEGA_SATURN]}


def test_no_media_for_a_system_with_no_rom_source(source):
    """Artwork for games that are not on the card."""
    plan = _plan(source, [System.SONY_PLAYSTATION_3], phases=("media",))
    assert plan.transfers == []
    assert plan.skipped() == {NO_ROMS: [System.SONY_PLAYSTATION_3]}


def test_a_chosen_variant_is_its_source_and_is_noted(source):
    plan = _plan(source, [System.SONY_PLAYSTATION], phases=("roms",),
                 variants={System.SONY_PLAYSTATION: "minimal"},
                 origins={System.SONY_PLAYSTATION: "--rom-variant"})
    assert [t.source for t in plan.transfers] == ["/roms/PS (M)/"]
    assert plan.variants == {System.SONY_PLAYSTATION: ("minimal", "--rom-variant")}


def test_a_default_variant_is_not_noted(source):
    plan = _plan(source, [System.SONY_PLAYSTATION], variants={System.SONY_PLAYSTATION: "tiny"})
    assert plan.variants == {}


def test_the_header_and_the_not_copied_block(source):
    plan = _plan(source, [System.NINTENDO_SNES, System.SONY_PLAYSTATION_3])
    assert copy_plan.header(plan, "nas") == [
        "p from nas into Made Up at /CARD: 2 systems, 4 transfers.",
        "Not copied:",
        "  no source ROMs (1): sony_playstation_3",
    ]


def test_the_dry_run_view_lists_each_system_s_transfers(source):
    plan = _plan(source, [System.NINTENDO_SNES, System.SONY_PLAYSTATION],
                 variants={System.SONY_PLAYSTATION: "minimal"},
                 origins={System.SONY_PLAYSTATION: "preset p"})
    lines = copy_plan.describe(plan)
    assert lines[0].startswith("Excluded everywhere: ._* .DS_Store")
    assert lines[lines.index("nintendo_snes") + 1] == "  bios   /bios/SNES/ -> /CARD/bios/snes/"
    assert "  roms   /roms/SNES/ -> /CARD/roms/snes" in lines
    assert "sony_playstation: `minimal` set (preset p)" in lines


# --- sources the NAS does not have -----------------------------------------------------------


def test_a_source_the_nas_lacks_is_dropped_and_listed_by_phase(source):
    """Skipped, not failed: it is reported once, in the Not copied block, under its phase."""
    from library.copy_plan import MISSING
    from library.transport import Measure
    plan = _plan(source, [System.NINTENDO_SNES, System.SONY_PLAYSTATION])
    measured = {t.source: Measure(1, 1) for t in plan.transfers}
    measured["/art/esde/psx/"] = None
    measured["/bios/SNES/"] = None
    kept = copy_plan.without_missing(plan, measured)
    assert [t.source for t in kept.transfers] == ["/roms/SNES/", "/roms/PS/", "/art/esde/snes/"]
    assert kept.skipped()[MISSING["bios"]] == [System.NINTENDO_SNES]
    assert kept.skipped()[MISSING["media"]] == [System.SONY_PLAYSTATION]
    assert plan.transfers != kept.transfers, "the original plan is left as it was"
