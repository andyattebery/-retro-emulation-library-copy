"""`source_config.yaml`: what the NAS holds, and every way the file can be wrong.

The failure this layer exists to prevent is silent: rsync reports a missing source per system and
carries on, and an empty source directory copies nothing *successfully*. So every refusal here is
asserted to name the system and what was actually on offer, not merely to be raised.

The case set these were written against is the real NAS listing of 2026-09-21: two roots, 42
systems, 30 of them with more than one directory, and nine directories that exist and are empty.
"""

import pytest
import yaml

from library.source_config import SourceConfig, SourceError
from library.systems import System

BASE = {
    "source_bios_dir": "/bios",
    "source_roms_dir": "/roms",
    "source_batocera_artwork_dir": "/art/batocera",
    "source_esde_artwork_dir": "/art/esde",
    "source_host": "nas",
    "bios_subdirs": {},
    "roms_subdirs": {},
}


def _load(tmp_path, **over) -> SourceConfig:
    return SourceConfig.load(_write(tmp_path, yaml.safe_dump({**BASE, **over})))


def _write(tmp_path, text: str):
    path = tmp_path / "source_config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


# --- the two YAML forms ------------------------------------------------------------


def test_a_bare_string_is_still_a_valid_entry(tmp_path):
    """It parses into a one-entry variant map rather than a special case, so nothing that reads
    the entries branches on which form the owner wrote."""
    config = _load(tmp_path, roms_subdirs={"nintendo_snes": "Nintendo - SNES"})
    assert config.rom_dir(System.NINTENDO_SNES) == "/roms/Nintendo - SNES"
    assert config.is_default_variant(System.NINTENDO_SNES, None)


def test_a_variant_map_resolves_its_default_and_its_alternatives(tmp_path):
    config = _load(tmp_path, roms_subdirs={"nintendo_gamecube": {
        "default": "best", "variants": {"best": "GC (Best)", "minimal": "GC (Minimal)"}}})
    assert config.rom_dir(System.NINTENDO_GAMECUBE) == "/roms/GC (Best)"
    assert config.rom_dir(System.NINTENDO_GAMECUBE, "minimal") == "/roms/GC (Minimal)"
    assert config.is_default_variant(System.NINTENDO_GAMECUBE, "best")
    assert not config.is_default_variant(System.NINTENDO_GAMECUBE, "minimal")


def test_a_variant_may_sit_under_another_named_root(tmp_path):
    """The reason roots exist: two entries named directories that are real, but in ROMs/Complete
    rather than ROMs/Curated, so they had never copied."""
    config = _load(tmp_path, source_roms_roots={"complete": "/elsewhere"},
                   roms_subdirs={"commodore_64": {
                       "default": "complete",
                       "variants": {"complete": {"root": "complete", "dir": "Commodore - 64"}}}})
    assert config.rom_dir(System.COMMODORE_64) == "/elsewhere/Commodore - 64"


def test_a_system_with_no_entry_is_none_not_an_error(tmp_path):
    """The copy prints `No source ROMS` and continues; that is load-bearing for `all`, which
    selects every System including the ones with no ROM directory anywhere. Asking for a variant
    of such a system is still None: it has no ROMs to choose between."""
    config = _load(tmp_path)
    assert config.rom_dir(System.SEGA_NAOMI) is None
    assert config.rom_dir(System.SEGA_NAOMI, "best") is None
    assert not config.has_roms(System.SEGA_NAOMI)


def test_bios_is_one_directory_under_the_bios_root(tmp_path):
    config = _load(tmp_path, bios_subdirs={"nintendo_snes": "SNES"})
    assert config.bios_dir(System.NINTENDO_SNES) == "/bios/SNES"
    assert config.bios_dir(System.SEGA_NAOMI) is None


# --- refusals --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "entry, roots, expected",
    [
        ({"variants": {"a": "A", "b": "B"}}, None, "has no `default:`"),
        ({"default": "c", "variants": {"a": "A"}}, None, "not one of its variants"),
        ({"default": "a", "variants": {}}, None, "has no `variants:`"),
        ({"default": "a", "variants": {"a": {"root": "nope", "dir": "A"}}},
         {"complete": "/c"}, "not in `source_roms_roots:`"),
        ({"default": "a", "variants": {"a": {"root": "complete"}}},
         {"complete": "/c"}, "has no `dir:`"),
        ({"default": "a", "variants": {"a": 3}}, None, "must be a directory name"),
        ("", None, "must name a directory"),
        ({"default": "a", "variants": {"a": ""}}, None, "must name a directory"),
    ],
)
def test_a_malformed_entry_names_the_system_and_the_problem(tmp_path, entry, roots, expected):
    over = {"roms_subdirs": {"nintendo_snes": entry}}
    if roots is not None:
        over["source_roms_roots"] = roots
    with pytest.raises(SourceError) as error:
        _load(tmp_path, **over)
    message = str(error.value)
    assert expected in message
    assert "nintendo_snes" in message, "a refusal that does not name the system is a puzzle"


@pytest.mark.parametrize("over", [
    {"roms_subdirs": {"atari_lynx": "."}},
    {"roms_subdirs": {"atari_lynx": "./"}},
    {"roms_subdirs": {"atari_lynx": "/"}},
    {"roms_subdirs": {"atari_lynx": "/mnt/elsewhere"}},
    {"roms_subdirs": {"atari_lynx": "../Complete/Atari - Lynx"}},
    {"roms_subdirs": {"atari_lynx": {"default": "a", "variants": {"a": {"dir": "a/../.."}}}}},
    {"bios_subdirs": {"nintendo_snes": "."}},
])
def test_a_directory_name_must_stay_under_its_root(tmp_path, over):
    """`.`, `/`, an absolute path or `..` names the root itself or somewhere outside it, and the
    copy would take all of it: `atari_lynx: "."` copied every curated system into one folder."""
    with pytest.raises(SourceError) as error:
        _load(tmp_path, **over)
    assert "not a directory under its root" in str(error.value)


def test_an_unknown_variant_at_lookup_lists_what_was_on_offer(tmp_path):
    config = _load(tmp_path, roms_subdirs={"nintendo_gamecube": {
        "default": "best", "variants": {"best": "A", "minimal": "B"}}})
    with pytest.raises(SourceError) as error:
        config.rom_dir(System.NINTENDO_GAMECUBE, "nope")
    message = str(error.value)
    assert "nintendo_gamecube" in message and "nope" in message
    assert "best" in message and "minimal" in message


def test_an_unknown_root_names_the_roots_that_are_declared(tmp_path):
    with pytest.raises(SourceError) as error:
        _load(tmp_path, source_roms_roots={"complete": "/c", "archive": "/a"},
              roms_subdirs={"nintendo_snes": {"default": "a",
                                              "variants": {"a": {"root": "typo", "dir": "A"}}}})
    assert "archive, complete" in str(error.value)


def _file(**over) -> str:
    return yaml.safe_dump({**BASE, **over})


@pytest.mark.parametrize(
    "text, expected",
    [
        ("bios_subdirs: [\n", "is not valid YAML"),
        ("- a list\n", "must be a mapping"),
        (_file(bios_subdirs=None), "`bios_subdirs:` must be a mapping"),
        (_file(roms_subdirs=["x"]), "`roms_subdirs:` must be a mapping"),
        (_file(bios_subdirs={"nintendo_snes": None}), "`nintendo_snes` must name a directory"),
        (_file(bios_subdirs={"nintendo_snes": ""}), "`nintendo_snes` must name a directory"),
        (_file(source_bios_dir=None), "`source_bios_dir:` must be a non-empty string"),
        (_file(source_host=""), "`source_host:` must be a host name"),
        (_file(remote_hostname="nas"), "`remote_hostname:` is now `source_host:`"),
        (_file(source_roms_roots={"complete": None}), "`complete` must be a non-empty string"),
    ],
)
def test_a_malformed_file_is_a_source_error_naming_the_file(tmp_path, text, expected):
    """Each of these was a bare AttributeError or TypeError, or no error at all."""
    path = _write(tmp_path, text)
    with pytest.raises(SourceError) as error:
        SourceConfig.load(path)
    assert expected in str(error.value)
    assert str(path) in str(error.value)


def test_a_missing_file_is_a_source_error(tmp_path):
    with pytest.raises(SourceError) as error:
        SourceConfig.load(tmp_path / "absent.yaml")
    assert "absent.yaml" in str(error.value)


def test_a_file_that_is_not_utf8_is_a_source_error(tmp_path):
    """A UnicodeDecodeError is itself a ValueError, so this once passed a looser test while the
    run crashed with a traceback."""
    path = tmp_path / "source_config.yaml"
    path.write_bytes(yaml.safe_dump(BASE).encode() + "# café\n".encode("latin-1"))
    with pytest.raises(SourceError) as error:
        SourceConfig.load(path)
    assert "not UTF-8" in str(error.value)


def test_a_directory_in_place_of_the_file_is_a_source_error(tmp_path):
    (tmp_path / "source_config.yaml").mkdir()
    with pytest.raises(SourceError) as error:
        SourceConfig.load(tmp_path / "source_config.yaml")
    assert "cannot be read" in str(error.value)


def test_with_no_source_host_the_sources_are_on_this_computer(tmp_path):
    """Run on the machine that holds the files, the config names no host."""
    data = {**BASE}
    del data["source_host"]
    assert SourceConfig.load(_write(tmp_path, yaml.safe_dump(data))).source_host is None
    assert _load(tmp_path).source_host == "nas"
