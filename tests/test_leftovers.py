"""`leftovers`: what is on the card that the selection does not send. Read-only on both sides;
the card is made up and real, rsync's delete listing is a fake."""

import json

import pytest
import yaml

from library import copy_plan, leftovers
from library.library_layouts import documents, open_layout
from library.selection import Selection
from library.source_config import SourceConfig
from library.systems import System
from library.transport import Place, Rsync

SOURCE = {"source_bios_dir": "/bios", "source_roms_dir": "/roms",
          "source_batocera_artwork_dir": "/art/batocera", "source_esde_artwork_dir": "/art/esde",
          "source_host": "nas", "bios_subdirs": {},
          "roms_subdirs": {"nintendo_snes": "SNES", "nec_turbografx_16": "PCE",
                           "nec_turbografx_cd": "PCECD", "sega_saturn": "Saturn"}}

# TurboGrafx-16 and its CD share one dir, as on MinUI.
LAYOUT = {"format": documents.FORMAT, "label": "Made Up", "roms": "{dst}/roms/{dir}",
          "systems": {"nintendo_snes": {"rom_dirs": ["snes"]},
                      "nec_turbografx_16": {"rom_dirs": ["pce"]},
                      "nec_turbografx_cd": {"rom_dirs": ["pce"]},
                      "sega_saturn": {"rom_dirs": ["saturn"]},
                      "sony_playstation": {"rom_dirs": ["psx"]}}}


@pytest.fixture
def card(tmp_path, monkeypatch):
    directory = tmp_path / "layouts"
    directory.mkdir()
    (directory / "made-up.json").write_text(json.dumps(LAYOUT), encoding="utf-8")
    monkeypatch.setattr(documents, "LIBRARY_LAYOUT_DIR", directory)
    root = tmp_path / "card"
    for name, files in {"snes": {"keep.sfc": 10, "old.sfc": 3000}, "pce": {"a.pce": 10},
                        "saturn": {"big.chd": 5000}, "psx": {}}.items():
        (root / "roms" / name).mkdir(parents=True)
        for file, size in files.items():
            (root / "roms" / name / file).write_bytes(b"x" * size)
    return root


@pytest.fixture
def source(tmp_path) -> SourceConfig:
    path = tmp_path / "source_config.yaml"
    path.write_text(yaml.safe_dump(SOURCE), encoding="utf-8")
    return SourceConfig.load(path)


def _report(card, source, systems, monkeypatch, capsys, deletions=None):
    asked = []

    def fake(self, src, dst):
        asked.append(dst)
        return (deletions or {}).get(dst, [])
    monkeypatch.setattr(Rsync, "deletions", fake)
    plan = copy_plan.build(Selection(systems, {}, {}), open_layout("made-up", str(card)), source,
                           str(card), "p", ("roms",))
    assert leftovers.report(plan, Rsync("nas", None), Place(None)) == 0
    return capsys.readouterr().out, asked


def test_a_rom_dir_the_selection_does_not_fill_is_listed_with_its_size(card, source,
                                                                       monkeypatch, capsys):
    """Saturn's dir holds files and this selection sends nothing there; PlayStation's is empty,
    so it is not a leftover."""
    out, _asked = _report(card, source, [System.NINTENDO_SNES], monkeypatch, capsys)
    assert f"{card}/roms/saturn" in out
    assert f"{card}/roms/psx" not in out


def test_files_a_filled_dir_holds_that_its_source_lacks_are_listed(card, source, monkeypatch,
                                                                   capsys):
    out, asked = _report(card, source, [System.NINTENDO_SNES], monkeypatch, capsys,
                         deletions={f"{card}/roms/snes": ["old.sfc"]})
    assert asked == [f"{card}/roms/snes"]
    assert f"{card}/roms/snes: 1 files, 3.0 KB" in out
    assert "    old.sfc" in out


def test_a_dir_several_selected_systems_share_is_not_checked(card, source, monkeypatch, capsys):
    """The other system's files would read as leftovers."""
    out, asked = _report(card, source, [System.NEC_TURBOGRAFX_16, System.NEC_TURBOGRAFX_CD],
                         monkeypatch, capsys)
    assert asked == []
    assert f"{card}/roms/pce: shared by nec_turbografx_16, nec_turbografx_cd, not checked" in out


def test_nothing_left_says_so(card, source, monkeypatch, capsys):
    for name in ("saturn", "pce"):
        for file in (card / "roms" / name).iterdir():
            file.unlink()
    out, _asked = _report(card, source, [System.NINTENDO_SNES], monkeypatch, capsys)
    assert "No leftovers." in out
