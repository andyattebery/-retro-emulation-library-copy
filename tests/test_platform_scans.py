"""Each platform's scanner, on a made-up tree in its platform's shape: which folders it finds,
and that a tree it needs and cannot find is named. No test reads a platform's real source; the
live check is `scan-layouts scan <platform> --reviewed` against the mapping."""

import pytest

from library import platform_scans
from library.checkouts import NotInTree


class FakeTree:
    """A commit's files, as `checkouts.Source` answers for them."""

    def __init__(self, files: dict[str, str], commit: str = "0" * 40):
        self.files_by_path = files
        self.commit = commit
        self.label = f"made-up at {commit[:8]}"

    def files(self, prefix: str = "") -> list[str]:
        return sorted(path for path in self.files_by_path if path.startswith(prefix))

    def folders(self, tree: str) -> list[str]:
        names = {path[len(tree):].split("/", 1)[0] for path in self.files(tree)
                 if "/" in path[len(tree):]}
        if not names and not self.files(tree):
            raise NotInTree(f"{tree} is not in {self.label}")
        return sorted(names)

    def read(self, paths: list[str]) -> dict[str, str]:
        for path in paths:
            if path not in self.files_by_path:
                raise NotInTree(f"{path} is not in {self.label}")
        return {path: self.files_by_path[path] for path in paths}


def scan(platform: str, trees: dict[str, dict[str, str]]):
    return platform_scans.PLATFORMS[platform].scan(
        {path: FakeTree(files) for path, files in trees.items()})


# --- MinUI and NextUI: the skeleton is the card --------------------------------------------

SKELETON = {
    "skeleton/BASE/Roms/Game Boy (GB)/.keep": "",
    "skeleton/BASE/Roms/Pokémon mini (PKM)/.keep": "",
    "skeleton/BASE/Bios/GB/.keep": "",
    "skeleton/BASE/README.txt": "not a folder",
    "skeleton/EXTRAS/Roms/Sega 32X (32X)/.keep": "",
    "skeleton/EXTRAS/Bios/PS/.keep": "",
}


@pytest.mark.parametrize("platform, repo", [("minui", "shauninman/MinUI"),
                                            ("nextui", "LoveRetro/NextUI")])
def test_a_skeleton_gives_its_roms_folders_and_a_bios_folder_per_tag(platform, repo):
    found = scan(platform, {repo: SKELETON})
    assert sorted(found.roms) == ["Game Boy (GB)", "Pokémon mini (PKM)", "Sega 32X (32X)"]
    assert found.roms["Sega 32X (32X)"].label == "Sega 32X"
    # A Bios/<TAG> folder the skeleton ships, and one for every Roms folder's tag.
    assert sorted(found.bios) == ["{dst}/Bios/32X", "{dst}/Bios/GB", "{dst}/Bios/PKM",
                                  "{dst}/Bios/PS"]
    assert found.bios["{dst}/Bios/GB"].at == "skeleton/BASE/Bios/GB"


def test_a_skeleton_without_its_roms_tree_is_named():
    with pytest.raises(NotInTree, match="skeleton/BASE/Roms/"):
        scan("minui", {"shauninman/MinUI": {"skeleton/BASE/Bios/GB/.keep": ""}})


# --- ES-DE: es_systems.xml ------------------------------------------------------------------

ES_SYSTEMS = """<?xml version="1.0"?>
<systemList>
    <system>
        <name>3do</name>
        <fullname>3DO Interactive Multiplayer</fullname>
        <path>%ROMPATH%/3do</path>
        <command label="Opera">%EMULATOR_RETROARCH% %ROM%</command>
    </system>
    <system>
        <name>arcade</name>
        <fullname>Arcade</fullname>
        <path>%ROMPATH%/arcade</path>
        <command label="MAME4droid Current (Standalone)">%EMULATOR_MAME4DROID-CURRENT% %EXTRA_cli_params%="-rompath '%GAMEDIRRAW%;%ROMPATHRAW%/arcade'" %DATA%=%ROMPROVIDER%</command>
    </system>
</systemList>
"""
ESDE_PATH = "resources/systems/android/es_systems.xml"


def test_es_de_gives_each_system_path_and_mames_rom_path_as_a_bios_folder():
    found = scan("esde", {"es-de/emulationstation-de": {ESDE_PATH: ES_SYSTEMS}})
    assert sorted(found.roms) == ["3do", "arcade"]
    assert found.roms["3do"].label == "3DO Interactive Multiplayer"
    assert found.roms["3do"].at == f"{ESDE_PATH}:6"
    assert sorted(found.bios) == ["{dst}/ROMs/arcade"]
    assert found.bios["{dst}/ROMs/arcade"].at == f"{ESDE_PATH}:13"


def test_rocknix_gives_system_paths_the_systems_tables_bios_and_start_scripts_bios():
    found = scan("rocknix", {"ROCKNIX/distribution": {
        "config/emulators/3do.conf": 'SYSTEM_NAME="3do"\nSYSTEM_FULLNAME="3DO"\n'
                                     'SYSTEM_PATH="/storage/roms/3do"\n',
        "config/emulators/tools.conf": 'SYSTEM_FULLNAME="Tools"\nSYSTEM_PATH="/storage/.config/tools"\n',
        "projects/ROCKNIX/packages/rocknix/sources/scripts/rocknix-systems": (
            "#!/usr/bin/env python\nsystems = {\n"
            '    "gamecube": { "name": "Nintendo GameCube", "biosFiles": [\n'
            '        { "md5": "x", "file": "bios/GC/EUR/IPL.bin" } ] },\n'
            '    "nds": { "name": "Nintendo DS", "biosFiles": [ { "md5": "x", "file": "bios/firmware.bin" } ] },\n'
            "}\n"),
        "projects/ROCKNIX/packages/emulators/standalone/cemu-sa/scripts/start_cemu.sh": (
            '# CEMU_BIOS="/storage/roms/bios/commented"\nCEMU_BIOS="/storage/roms/bios/cemu"\n'
            'cp /storage/roms/bios/dc/dc_boot.bin "$HOME"\n'),
    }})
    assert sorted(found.roms) == ["3do"]   # a menu outside /storage/roms is no ROM folder
    assert found.roms["3do"].label == "3DO"
    # Every folder between a BIOS file and the BIOS root is one the platform uses; a commented
    # line is not read, and a file (dc_boot.bin) is not a folder.
    assert sorted(found.bios) == ["{dst}/bios", "{dst}/bios/GC", "{dst}/bios/GC/EUR",
                                  "{dst}/bios/cemu", "{dst}/bios/dc"]
    assert found.bios["{dst}/bios/GC"].label == "gamecube"


BATOCERA_FILES = {
    "package/batocera/emulationstation/batocera-es-system/es_systems.yml": (
        "3do:\n  name: 3DO Interactive Multiplayer\n  extensions: [iso]\n"
        "videopacplus:\n  name: Videopac+\n  path: videopacplus\n"
        "imageviewer:\n  name: Screenshots\n  path: /userdata/screenshots\n"),
    "package/batocera/core/batocera-scripts/scripts/batocera-systems": (
        'systems = {\n    "dreamcast": { "name": "Dreamcast", "biosFiles": [\n'
        '        { "md5": "x", "file": "bios/dc/dc_boot.bin" } ] },\n}\n'),
    "package/batocera/core/batocera-configgen/configgen/configgen/generators/cemu/cemuPaths.py": (
        "CEMU_BIOS: Final = BIOS / 'cemu'\n"
        'PICO8_BIN_PATH: Final = BIOS / "pico-8" / "pico8"\n'
        '# OLD: Final = BIOS / "commented"\n'
        'ARTWORK = "/userdata/bios/mame/artwork/"\n'),
}


def test_batocera_gives_es_systems_folders_the_table_and_configgens_bios():
    found = scan("batocera", {"batocera-linux/batocera.linux": BATOCERA_FILES})
    # A system's folder is its key, or its relative `path:`; an absolute path is no ROM folder.
    assert sorted(found.roms) == ["3do", "videopacplus"]
    assert found.roms["3do"].label == "3DO Interactive Multiplayer"
    assert found.roms["3do"].at.endswith("es_systems.yml:1")
    # `BIOS / "pico-8" / "pico8"` names the binary pico8 in the folder pico-8.
    assert sorted(found.bios) == ["{dst}/bios", "{dst}/bios/cemu", "{dst}/bios/dc",
                                  "{dst}/bios/mame", "{dst}/bios/mame/artwork",
                                  "{dst}/bios/pico-8"]


def test_es_systems_that_does_not_parse_is_a_problem():
    with pytest.raises(platform_scans.ScannerProblem, match="does not parse"):
        scan("esde", {"es-de/emulationstation-de": {ESDE_PATH: ES_SYSTEMS[:200]}})
    with pytest.raises(NotInTree, match="es_systems.xml"):
        scan("esde", {"es-de/emulationstation-de": {"resources/systems/linux/es_systems.xml": ""}})
