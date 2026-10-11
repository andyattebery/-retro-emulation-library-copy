"""The systems: the one vocabulary both programs are keyed on.

`System` is the join key: `copy-library`'s folders, the presets and `source_config.yaml` are keyed
on it here, and every per-system file the provisioner (retro-emulation-scripts) writes is keyed on
it there. `System.value` is the wire format for YAML keys, CLI selectors and directory names.
Beside it, the parser that turns an owner's spelling into a member.

One `System` object, ever: a second enum would make every dict keyed on a System miss
silently, which reads as "install nothing and report success". The provisioner imports this one.
"""

import difflib
from enum import Enum


class System(Enum):
    """Gaming system identifiers."""

    ARCADE_FINALBURNNEO = "arcade_finalburnneo"
    ARCADE_MAME2003PLUS = "arcade_mame2003plus"
    ATARI_2600 = "atari_2600"
    ATARI_5200 = "atari_5200"
    ATARI_7800 = "atari_7800"
    ATARI_JAGUAR = "atari_jaguar"
    ATARI_LYNX = "atari_lynx"
    CBS_COLECOVISION = "cbs_colecovision"
    COMMODORE_64 = "commodore_64"
    MICROSOFT_XBOX = "microsoft_xbox"
    MICROSOFT_XBOX_360 = "microsoft_xbox_360"
    NEC_SUPERGRAFX = "nec_supergrafx"
    NEC_TURBOGRAFX_16 = "nec_turbografx_16"
    NEC_TURBOGRAFX_CD = "nec_turbografx_cd"
    NINTENDO_3DS = "nintendo_3ds"
    NINTENDO_64 = "nintendo_64"
    NINTENDO_DS = "nintendo_ds"
    NINTENDO_FAMICOM_DISK_SYSTEM = "nintendo_famicom_disk_system"
    NINTENDO_GAME_BOY_ADVANCE = "nintendo_game_boy_advance"
    NINTENDO_GAME_BOY_COLOR = "nintendo_game_boy_color"
    NINTENDO_GAME_BOY = "nintendo_game_boy"
    NINTENDO_GAMECUBE = "nintendo_gamecube"
    NINTENDO_NES = "nintendo_nes"
    NINTENDO_POKEMON_MINI = "nintendo_pokemon_mini"
    NINTENDO_SNES = "nintendo_snes"
    NINTENDO_SUPER_GAME_BOY = "nintendo_super_game_boy"
    NINTENDO_SWITCH = "nintendo_switch"
    NINTENDO_VIRTUAL_BOY = "nintendo_virtual_boy"
    NINTENDO_WIIU = "nintendo_wiiu"
    NINTENDO_WII = "nintendo_wii"
    PICO_8 = "pico_8"
    SEGA_32X = "sega_32x"
    SEGA_CD = "sega_cd"
    SEGA_DREAMCAST = "sega_dreamcast"
    SEGA_GAME_GEAR = "sega_game_gear"
    SEGA_GENESIS = "sega_genesis"
    SEGA_MASTER_SYSTEM = "sega_master_system"
    SEGA_NAOMI = "sega_naomi"
    SEGA_SATURN = "sega_saturn"
    SEGA_SG_1000 = "sega_sg_1000"
    SNK_NEO_GEO = "snk_neo_geo"
    SNK_NEO_GEO_CD = "snk_neo_geo_cd"
    SNK_NEO_GEO_POCKET = "snk_neo_geo_pocket"
    SNK_NEO_GEO_POCKET_COLOR = "snk_neo_geo_pocket_color"
    SONY_PLAYSTATION_2 = "sony_playstation_2"
    SONY_PLAYSTATION_3 = "sony_playstation_3"
    SONY_PLAYSTATION_PORTABLE = "sony_playstation_portable"
    SONY_PLAYSTATION_VITA = "sony_playstation_vita"
    SONY_PLAYSTATION = "sony_playstation"


def parse_system(key: object, where: str, error: type[ValueError] = ValueError) -> System:
    """One System value, or an error naming the file, the key path and the value.

    There were six places parsing a system name and four different answers to "what
    happens when it is wrong": two raised a bare
    `ValueError: 'nintendo_snez' is not a valid System` naming neither the file nor the
    key, one named the preset, one named the emulator, and one of the six had no test
    at all. This is the one answer.

    `where` is the location spelled as you would grep for it — "system_presets.yaml
    preset `level-3`", "source_config.yaml bios_subdirs".

    `error` keeps each caller's own exception type. That is not politeness: the CLI and
    twenty-odd tests distinguish `SystemPresetError` from `SourceError` from
    `InstallError`, and all of them subclass ValueError, so the default keeps the two
    bare-ValueError sites behaving as they did.
    """
    try:
        return System(key)
    except ValueError:
        pass
    close = difflib.get_close_matches(str(key), [s.value for s in System], n=3, cutoff=0.6)
    hint = f" Did you mean {', '.join(f'`{c}`' for c in close)}?" if close else ""
    raise error(
        f"{where} names `{key}`, which is not a system.{hint}"
        f" `uv run copy-library systems` lists all {len(System)}."
    ) from None
