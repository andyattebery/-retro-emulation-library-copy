"""`sizes`: one `du` over ssh for a selection's ROM directories."""

import shlex
import subprocess

import yaml

from library.selection import Selection
from library.sizes import show
from library.source_config import SourceConfig
from library.systems import System


def _config(tmp_path, roms_subdirs) -> SourceConfig:
    path = tmp_path / "source_config.yaml"
    path.write_text(yaml.safe_dump({
        "source_bios_dir": "/bios", "source_roms_dir": "/roms",
        "source_batocera_artwork_dir": "/art/batocera", "source_esde_artwork_dir": "/art/esde",
        "remote_hostname": "nas", "bios_subdirs": {}, "roms_subdirs": roms_subdirs,
    }), encoding="utf-8")
    return SourceConfig.load(path)


def _sending(monkeypatch, code: int = 0) -> list:
    sent = []
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: sent.append(command)
                        or subprocess.CompletedProcess(command, code))
    return sent


def test_each_path_is_quoted_for_the_remote_shell(tmp_path, monkeypatch):
    """ssh hands `du`'s command line to a shell on the NAS: a quote in a directory name broke it,
    and anything else in one would have run there."""
    sent = _sending(monkeypatch)
    config = _config(tmp_path, {"sega_cd": "Sega CD (Director's Cut)", "nintendo_snes": "SNES"})
    assert show(Selection([System.SEGA_CD, System.NINTENDO_SNES], {}, {}), config) == 0
    assert sent[0][:2] == ["ssh", "nas"]
    assert shlex.split(sent[0][-1])[-2:] == ["/roms/SNES/", "/roms/Sega CD (Director's Cut)/"]


def test_a_failed_du_is_exit_1(tmp_path, monkeypatch):
    _sending(monkeypatch, code=1)
    assert show(Selection([System.NINTENDO_SNES], {}, {}),
                _config(tmp_path, {"nintendo_snes": "SNES"})) == 1


def test_no_rom_source_in_the_selection_runs_nothing(tmp_path, monkeypatch):
    sent = _sending(monkeypatch)
    assert show(Selection([System.SEGA_NAOMI], {}, {}), _config(tmp_path, {})) == 0
    assert sent == []
