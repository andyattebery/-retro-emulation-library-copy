"""`sizes` and the space check: what a selection needs, per system and in total, and whether it
fits a destination. The source machine is a fake that answers with made-up sizes; the destination
side of `needed` runs for real on made-up directories."""

import json

import pytest
import yaml

from library import copy_plan, layouts, space
from library.layouts import open_layout
from library.selection import Selection
from library.sizes import show
from library.source_config import SourceConfig
from library.systems import System
from library.transport import Measure, Place

GB = 1_000_000_000

SOURCE = {"source_bios_dir": "/bios", "source_roms_dir": "/roms",
          "source_batocera_artwork_dir": "/art/batocera", "source_esde_artwork_dir": "/art/esde",
          "source_host": "nas", "bios_subdirs": {"nintendo_snes": "SNES"},
          "roms_subdirs": {"nintendo_snes": "SNES", "sega_saturn": "Saturn",
                           "sony_playstation": {"default": "tiny",
                                                "variants": {"tiny": "PS", "minimal": "PS (M)"}}}}

LAYOUT = {"format": layouts.FORMAT, "label": "Made Up", "roms": "{dst}/roms/{dir}",
          "media_source": "esde", "media": "{dst}/media/{dir}",
          "default_bios_dir": "{dst}/bios",
          "systems": {"nintendo_snes": {"rom_dirs": ["snes"],
                                        "bios_dirs": ["{dst}/bios", "{dst}/roms/snes"]},
                      "sony_playstation": {"rom_dirs": ["psx"]}}}

ON_THE_NAS = {"/roms/SNES/": 2 * GB, "/roms/PS (M)/": 20 * GB, "/roms/PS/": 70 * GB,
              "/roms/Saturn/": 5 * GB, "/bios/SNES/": 1_000_000,
              "/art/esde/snes/": GB, "/art/esde/psx/": 3 * GB,
              "/roms/SNES": 2 * GB, "/roms/PS (M)": 20 * GB, "/roms/Saturn": 5 * GB,
              "/bios/SNES": 1_000_000}


@pytest.fixture
def source(tmp_path) -> SourceConfig:
    path = tmp_path / "source_config.yaml"
    path.write_text(yaml.safe_dump(SOURCE), encoding="utf-8")
    return SourceConfig.load(path)


@pytest.fixture
def nas(monkeypatch):
    """The source machine: answers `measure` from ON_THE_NAS, a path it lacks as missing."""
    real = Place.measure

    def measure(self, paths):
        if self.host != "nas":
            return real(self, paths)
        return {p: Measure(1, ON_THE_NAS[p]) if p in ON_THE_NAS else None for p in paths}
    monkeypatch.setattr(Place, "measure", measure)


@pytest.fixture
def layout(tmp_path, monkeypatch):
    directory = tmp_path / "layouts"
    directory.mkdir()
    (directory / "made-up.json").write_text(json.dumps(LAYOUT), encoding="utf-8")
    monkeypatch.setattr(layouts, "LIBRARY_LAYOUT_DIR", directory)
    return lambda destination: open_layout("made-up", destination)


SELECTION = Selection([System.NINTENDO_SNES, System.SONY_PLAYSTATION],
                      {System.SONY_PLAYSTATION: "minimal"},
                      {System.SONY_PLAYSTATION: "preset p"})


def _row(out: str, name: str) -> list[str]:
    return next(line for line in out.splitlines() if line.startswith(name)).split()


def test_without_a_layout_each_system_is_its_roms_and_its_bios_once(source, nas, capsys):
    assert show(SELECTION, source, Place("nas")) == 0
    out = capsys.readouterr().out
    assert _row(out, "nintendo_snes") == ["nintendo_snes", "curated", "2.0", "GB", "1.0", "MB",
                                          "2.0", "GB"]
    assert _row(out, "sony_playstation") == ["sony_playstation", "minimal*", "20.0", "GB", "-",
                                             "20.0", "GB"]
    assert _row(out, "total")[-2:] == ["22.0", "GB"]
    assert "* chosen by the preset or --rom-variant" in out


def test_with_a_layout_every_transfer_counts_and_media_is_added(source, nas, layout, capsys):
    """SNES's BIOS goes to two dirs in this layout, so it counts twice; media is the layout's."""
    plan = copy_plan.build(SELECTION, layout("/CARD"), source, "/CARD", "p")
    assert show(SELECTION, source, Place("nas"), plan) == 0
    out = capsys.readouterr().out
    assert _row(out, "nintendo_snes")[-6:] == ["2.0", "MB", "1.0", "GB", "3.0", "GB"]
    assert _row(out, "total")[-2:] == ["26.0", "GB"]


def test_a_source_the_nas_lacks_reads_missing_and_is_listed(source, monkeypatch, capsys):
    """Skipped, as a copy skips it: listed, not an error."""
    monkeypatch.setattr(Place, "measure", lambda self, paths: {
        p: None if p == "/bios/SNES/" else Measure(1, ON_THE_NAS[p]) for p in paths})
    assert show(SELECTION, source, Place("nas")) == 0
    out = capsys.readouterr().out
    assert "missing" in _row(out, "nintendo_snes")
    assert "Missing on the source: nintendo_snes BIOS" in out


def test_with_a_destination_its_fit_lines_follow_from_the_sources_measured(source, nas, layout,
                                                                          tmp_path, capsys):
    """`fit` is handed the sources as measured for the table, and its lines are printed."""
    card = tmp_path / "card"
    card.mkdir()
    plan = copy_plan.build(SELECTION, layout(str(card)), source, str(card), "p")
    show(SELECTION, source, Place("nas"), plan, lambda measured: [
        space.fit(space.needed(plan, measured, Place(None)), 30 * GB, str(card))[0]])
    assert f"Needs 26.0 GB; 30.0 GB free on {card}: fits, 4.0 GB spare." in capsys.readouterr().out


# --- what the space check counts ------------------------------------------------------------


def test_what_a_destination_already_holds_is_not_needed_again(source, nas, layout, tmp_path):
    """A re-run onto a card that already has the files needs almost nothing; a dir that several
    transfers fill counts once against what it holds."""
    card = tmp_path / "card"
    (card / "roms" / "psx").mkdir(parents=True)
    (card / "roms" / "psx" / "game.bin").write_bytes(b"x" * 1_000_000)
    plan = copy_plan.build(SELECTION, layout(str(card)), source, str(card), "p")
    sources = space.source_sizes(plan, Place("nas"))
    fresh = 26 * GB + 2 * 1_000_000          # SNES's BIOS lands in two dirs
    assert fresh - space.needed(plan, sources, Place(None)) >= 1_000_000


def test_the_fit_line():
    assert space.fit(GB, 3 * GB, "/CARD") == ("Needs 1.0 GB; 3.0 GB free on /CARD: fits, "
                                              "2.0 GB spare.", True)
    assert space.fit(3 * GB, GB, "/CARD") == ("Needs 3.0 GB; 1.0 GB free on /CARD: short by "
                                              "2.0 GB.", False)
