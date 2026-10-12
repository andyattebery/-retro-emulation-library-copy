"""`check`: every directory the source config names, counted as a copy would see it."""

import yaml

from library.check import check, paths
from library.source_config import SourceConfig


def _config(tmp_path, **over) -> SourceConfig:
    data = {"source_bios_dir": "/bios", "source_roms_dir": "/roms",
            "source_batocera_artwork_dir": "/art/batocera", "source_esde_artwork_dir": "/art/esde",
            "source_host": "nas", "bios_subdirs": {}, "roms_subdirs": {}, **over}
    data = {key: value for key, value in data.items() if value is not None}
    path = tmp_path / "source_config.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return SourceConfig.load(path)


def test_check_covers_every_directory_the_file_names(tmp_path):
    """Including the non-default variants: a variant nobody has selected yet is exactly the one
    whose directory will have been renamed or emptied without anybody noticing."""
    entries = paths(_config(
        tmp_path,
        source_roms_roots={"complete": "/elsewhere"},
        bios_subdirs={"nintendo_snes": "SNES"},
        roms_subdirs={"nintendo_snes": "Nintendo - SNES",
                      "nintendo_gamecube": {"default": "best", "variants": {
                          "best": "GC (Best)",
                          "minimal": {"root": "complete", "dir": "GC (Minimal)"}}}},
    ))
    assert sorted(path for _, path in entries) == sorted([
        "/bios/SNES", "/roms/Nintendo - SNES", "/roms/GC (Best)", "/elsewhere/GC (Minimal)",
        "/art/esde", "/art/batocera",
    ])
    labels = {path: label for label, path in entries}
    assert "(not the default)" in labels["/elsewhere/GC (Minimal)"]
    assert "(not the default)" not in labels["/roms/GC (Best)"]


def test_files_inside_an_excluded_directory_are_not_counted(tmp_path, capsys):
    """rsync drops `__MACOSX/` whole, so a source holding nothing else copies nothing; `find`
    once skipped only files of that name and counted everything inside, reading `ok`. Run for
    real, locally, with bash and find."""
    bios = tmp_path / "bios"
    (bios / "SNES" / "__MACOSX").mkdir(parents=True)
    (bios / "SNES" / "__MACOSX" / "bios.bin").write_text("x")
    (bios / "GBA").mkdir()
    (bios / "GBA" / "gba_bios.bin").write_text("x")
    (bios / "GBA" / ".DS_Store").write_text("x")
    config = _config(tmp_path, source_bios_dir=str(bios), source_esde_artwork_dir=str(tmp_path),
                     source_batocera_artwork_dir=str(tmp_path),
                     bios_subdirs={"nintendo_snes": "SNES", "nintendo_game_boy_advance": "GBA"},
                     source_host=None)
    assert check(config) == 1
    lines = capsys.readouterr().out.splitlines()
    assert "EMPTY" in next(l for l in lines if "bios nintendo_snes" in l)
    assert next(l for l in lines if "bios nintendo_game_boy_advance" in l).endswith(" 1 files")
