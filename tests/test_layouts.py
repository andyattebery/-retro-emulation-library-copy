"""The library-layout documents, and the layout the copier reads.

Each test runs the code on a document made up inside it, except where a rule must hold for what
is shipped. None compares a shipped document with what it holds (the owner, 2026-10-10: *"if you
are doing the dumb 'golden' concept of saving what you think is correct and then asserting
against it then DO NOT DO THAT"*).
"""

import json

import pytest

from library.library_layouts import LibraryLayout, documents, layout_names, open_layout
from library.systems import System


def _document(**over) -> dict:
    """A valid document: two ROM dirs, a BIOS root and one BIOS subdir. Its `source` and facts are
    the shape a scan writes; nothing here checks them."""
    document = {
        "format": documents.FORMAT, "label": "Made Up", "roms": "{dst}/roms/{dir}",
        "source": {"repo": "someone/platform", "host": "github.com", "ref": "v1", "reads": []},
        "rom_dirs": {"snes": {"at": "systems.cfg:1"}, "pce": {"at": "systems.cfg:2"}},
        "bios_dirs": {"{dst}/bios": {"from": "owner", "basis": "a person decided"}},
        "default_bios_dir": "{dst}/bios",
        "systems": {"nintendo_snes": {"rom_dirs": ["snes"]},
                    "nec_turbografx_16": {"rom_dirs": ["pce"], "bios_dirs": ["{dst}/bios/pce"]},
                    "nec_turbografx_cd": {"rom_dirs": ["pce"], "bios_dirs": ["{dst}/bios/pce"]}},
    }
    document.update(over)
    return document


@pytest.fixture
def write_document(tmp_path, monkeypatch):
    """A layout directory of made-up documents, written by the test."""
    monkeypatch.setattr(documents, "LIBRARY_LAYOUT_DIR", tmp_path)

    def write(name: str, document: object) -> None:
        (tmp_path / f"{name}.json").write_text(json.dumps(document), encoding="utf-8")
    return write


def _refusal(name: str) -> str:
    with pytest.raises(documents.DocumentError) as error:
        open_layout(name, "/sd")
    return str(error.value)


# --- every shipped document --------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(documents.names()))
def test_every_shipped_document_loads_and_builds(name):
    """Loading checks what copy-library reads, so a malformed hand edit fails here first."""
    built = open_layout(name, "/sd")
    assert isinstance(built, LibraryLayout) and built.name


def test_an_unknown_layout_names_the_ones_there_are():
    message = _refusal("not-a-layout")
    assert "is not a library layout" in message and "esde" in message


# --- what is checked, and how it is reported -------------------------------------------------


def test_a_document_that_does_not_load_says_why(write_document):
    """Not "is not a library layout": the name is listed as available."""
    write_document("old", _document(format=5))
    assert "format 5" in _refusal("old")


def test_a_document_with_problems_is_refused_when_built(write_document):
    write_document("made-up", _document(roms="{dst}/roms"))
    assert "names no {dir}" in _refusal("made-up")


@pytest.mark.parametrize("document, expected", [
    ([], "not a JSON object"),
    (_document(roms=5), "`roms` must be a string"),
    (_document(default_bios_dir=["{dst}/bios"]), "`default_bios_dir` must be a string"),
    (_document(systems=[{"nintendo_snes": {}}]), "`systems` must be an object"),
    (_document(systems={"nintendo_snes": ["snes"]}), "systems.nintendo_snes must be an object"),
    (_document(systems={"nintendo_snes": {"rom_dirs": "snes"}}), "must be a non-empty list"),
    (_document(systems={"nintendo_snes": {"rom_dirs": ["../snes"]}}), "not a dir under"),
    (_document(systems={"nintendo_snez": {"rom_dirs": ["snes"]}}), "is not a system"),
    (_document(media_source="ps3"), "`media_source` is 'ps3'"),
    (_document(media_source="esde"), "no `media` destination template"),
])
def test_a_document_of_the_wrong_shape_is_refused_not_a_crash(write_document, document, expected):
    """Each wrong-typed one was an AttributeError or TypeError from the rules that read it."""
    write_document("made-up", document)
    assert expected in _refusal("made-up")


def test_every_problem_is_reported_not_the_first(write_document):
    """A document is fixed once, not once per run."""
    write_document("made-up", _document(label=5, roms="{dst}/roms/{dir}/{nope}"))
    message = _refusal("made-up")
    assert "`label` must be a string" in message and "{nope}" in message


def test_a_template_with_a_placeholder_fill_does_not_know_is_refused(write_document):
    """`fill` would leave it in the path literally: `{bios_subdir}` would copy into a folder
    called that."""
    write_document("made-up", _document(default_bios_dir="{dst}/Bios/{bios_subdir}"))
    assert "{bios_subdir}" in _refusal("made-up")


def test_the_scan_fields_are_kept_but_not_enforced(write_document):
    """`source` and the facts are data for re-running a scan; copying never reads them, so a
    malformed one does not stop a copy."""
    write_document("made-up", _document(source=5, rom_dirs="x", bios_dirs=[]))
    assert open_layout("made-up", "/sd").roms_directories(System.NINTENDO_SNES) == ["/sd/roms/snes"]


def test_a_directory_named_like_a_document_is_not_a_layout(write_document, tmp_path):
    (tmp_path / "odd.json").mkdir()
    assert "odd" not in layout_names()


# --- based_on -------------------------------------------------------------------------------


def test_a_based_on_document_takes_the_bases_rom_dirs_and_none_of_its_bios(write_document):
    """`android` is ES-DE's dirs with BIOS per system: the base's ROM mapping comes over, its
    BIOS dirs and default do not, because they are claims about the base's tree."""
    write_document("base", _document())
    write_document("child", {"format": documents.FORMAT, "label": "Child", "based_on": "base",
                             "default_bios_dir": "{dst}/BIOS/{system}"})
    assert documents.dirs_for(documents.load("child")) == documents.dirs_for(documents.load("base"))
    built = open_layout("child", "/sd")
    assert built.bios_directories(System.NEC_TURBOGRAFX_16) == ["/sd/BIOS/nec_turbografx_16"]


def test_a_based_on_chain_is_refused(write_document):
    write_document("base", _document())
    write_document("child", {"format": documents.FORMAT, "based_on": "base"})
    write_document("grandchild", {"format": documents.FORMAT, "based_on": "child"})
    assert "one level only" in _refusal("grandchild")


@pytest.mark.parametrize("base", [
    _document(systems={"nintendo_snes": ["snes"]}),
    _document(systems={"nintendo_snes": {"rom_dirs": 5}}),
    _document(roms=5),
])
def test_a_malformed_base_is_reported_against_the_base(write_document, base):
    """The base is checked against its own file before it is merged: merging first crashed on a
    wrongly typed base, and reported a base's problem against the document that named it."""
    write_document("base", base)
    write_document("child", {"format": documents.FORMAT, "based_on": "base"})
    message = _refusal("child")
    assert "base.json" in message and "child.json" not in message


# --- what the copier asks -----------------------------------------------------------------


def test_a_system_the_layout_does_not_run_has_no_directory(write_document):
    """None, not the root. A layout that returned its ROM root for an unmapped system would put
    every such system's files in one heap; with no default BIOS dir, it gets no BIOS either."""
    document = _document()
    del document["default_bios_dir"]
    write_document("made-up", document)
    built = open_layout("made-up", "/sd")
    assert built.roms_directories(System.SONY_PLAYSTATION_2) == []
    assert built.bios_directories(System.SONY_PLAYSTATION_2) == []


def test_a_system_that_names_no_bios_dir_gets_the_default(write_document):
    write_document("made-up", _document())
    assert open_layout("made-up", "/sd").bios_directories(System.NINTENDO_SNES) == ["/sd/bios"]


def test_one_dir_can_hold_two_systems(write_document):
    """MinUI keeps TurboGrafx-16 and its CD in one dir, and both read its one BIOS dir."""
    write_document("made-up", _document())
    built = open_layout("made-up", "/sd")
    for system in (System.NEC_TURBOGRAFX_16, System.NEC_TURBOGRAFX_CD):
        assert built.roms_directories(system) == ["/sd/roms/pce"]
        assert built.bios_directories(system) == ["/sd/bios/pce"]


def test_a_system_reads_bios_from_every_dir_it_names(write_document):
    """ROCKNIX files PlayStation 2's BIOS under both its emulators' folders; everything is copied
    to every dir. A system in two ROM dirs is copied into both."""
    document = _document()
    document["systems"]["nintendo_snes"] = {"rom_dirs": ["snes", "sfc"],
                                            "bios_dirs": ["{dst}/bios/a", "{dst}/bios/pce"]}
    write_document("made-up", document)
    built = open_layout("made-up", "/sd")
    assert built.bios_directories(System.NINTENDO_SNES) == ["/sd/bios/a", "/sd/bios/pce"]
    assert built.roms_directories(System.NINTENDO_SNES) == ["/sd/roms/snes", "/sd/roms/sfc"]


def test_media_is_one_pair_per_rom_dir_and_none_without_a_media_source(write_document):
    write_document("with", _document(media_source="esde", media="{dst}/media/{dir}"))
    write_document("without", _document())
    assert open_layout("with", "/sd").media_dirs(System.NINTENDO_SNES) == [("snes", "/sd/media/snes")]
    assert open_layout("without", "/sd").media_dirs(System.NINTENDO_SNES) == []


# --- the android layout keeps BIOS per system ----------------------------------------------


def test_the_android_layout_is_esde_apart_from_bios():
    """A whole library layout rather than a flag, so no other layout can be caught by it.
    Everything except BIOS is inherited: switching layout must not restage the ROM or
    scraped-media trees already on the card."""
    android, esde = open_layout("android", "/sd"), open_layout("esde", "/sd")
    assert android.media_source == esde.media_source
    for system in System:
        assert android.roms_directories(system) == esde.roms_directories(system), system
        assert android.media_dirs(system) == esde.media_dirs(system), system


def test_every_system_gets_its_own_android_bios_directory():
    """Keyed by System.value, so every system gets its own, whether or not ES-DE has a ROM
    folder for it -- a ROM-folder-keyed layout would have nowhere to put one that does not."""
    android = open_layout("android", "/sd")
    assert len({d for s in System for d in android.bios_directories(s)}) == len(list(System))
