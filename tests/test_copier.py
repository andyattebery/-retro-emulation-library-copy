"""What each copy phase sends, and from where."""

import shlex

import pytest
import yaml

from library.copier import PHASES, FileCopier
from library.library_layouts import open_layout
from library.source_config import SourceConfig
from library.systems import System
from library.transport import Rsync

SOURCE = {"source_bios_dir": "/bios", "source_roms_dir": "/roms",
          "source_batocera_artwork_dir": "/art/batocera", "source_esde_artwork_dir": "/art/esde",
          "remote_hostname": "nas", "bios_subdirs": {"nintendo_snes": "SNES"},
          "roms_subdirs": {"nintendo_snes": "SNES"}}


@pytest.fixture
def source(tmp_path) -> SourceConfig:
    def load(**over) -> SourceConfig:
        path = tmp_path / "source_config.yaml"
        path.write_text(yaml.safe_dump({**SOURCE, **over}), encoding="utf-8")
        return SourceConfig.load(path)
    return load


def _sources_printed(out: str) -> list[str]:
    return [shlex.split(line)[-2] for line in out.splitlines() if line.startswith("rsync ")]


def test_the_phases_run_in_order_and_are_named_for_the_flag():
    assert list(PHASES) == ["bios", "roms", "media"]


def test_media_is_not_copied_for_a_system_with_no_rom_source(source, capsys):
    """Artwork for games that are not on the card."""
    config = source()
    layout = open_layout("esde", "/CARD")
    copier = FileCopier(layout, config, Rsync("nas", dry_run=True))
    copier.copy_media([System.SONY_PLAYSTATION_3, System.NINTENDO_SNES])
    printed = _sources_printed(capsys.readouterr().out)
    # Not vacuous: the system that has ROMs still gets every one of its media dirs.
    assert len(printed) == len(layout.media_dirs(System.NINTENDO_SNES)) > 0
    assert all(p.startswith("nas:/art/esde/") for p in printed)


def test_each_phase_takes_its_own_source(source, capsys):
    copier = FileCopier(open_layout("esde", "/CARD"), source(), Rsync("nas", dry_run=True))
    copier.copy_bios([System.NINTENDO_SNES])
    copier.copy_roms([System.NINTENDO_SNES])
    assert _sources_printed(capsys.readouterr().out) == ["nas:/bios/SNES/", "nas:/roms/SNES/"]


def test_a_chosen_variant_is_reported_with_where_it_came_from(source, capsys):
    config = source(roms_subdirs={"nintendo_snes": {
        "default": "a", "variants": {"a": "SNES", "b": "SNES (B)"}}})
    copier = FileCopier(open_layout("esde", "/CARD"), config, Rsync("nas", dry_run=True),
                        {System.NINTENDO_SNES: "b"}, {System.NINTENDO_SNES: "--rom-variant"})
    copier.copy_roms([System.NINTENDO_SNES])
    out = capsys.readouterr().out
    assert "nintendo_snes: `b` set (--rom-variant)" in out
    assert _sources_printed(out) == ["nas:/roms/SNES (B)/"]

