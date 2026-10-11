"""The library-layout documents, and the layout the copier reads.

Each test runs the code on a document made up inside it. None compares a shipped document with
what it holds (the owner, 2026-10-10: *"if you are doing the dumb 'golden' concept of saving what
you think is correct and then asserting against it then DO NOT DO THAT"*).
"""

import json

import pytest

from library.library_layouts import LibraryLayout
from library.library_layouts import documents
from library.systems import System
from library.copying import LibraryLayoutFactory

LIBRARY_LAYOUTS = sorted(documents.names())


# --- made-up documents --------------------------------------------------------------------


def _read(name="config-files", kind="config", **fields) -> dict:
    return {"name": name, "kind": kind, "paths": ["systems.cfg"], "rom_reader": "folder_listing",
            **fields}


def _document(**over) -> dict:
    """A valid, scanned document: two ROM dirs, a BIOS root and one BIOS subdir."""
    document = {
        "format": documents.FORMAT, "label": "Made Up", "roms": "{dst}/roms/{dir}",
        "source": {"repo": "someone/platform", "host": "github.com", "ref": "v1",
                   "commit": "0" * 40, "note": "", "reads": [_read()]},
        "rom_dirs": {"snes": {"at": "systems.cfg:1", "label": "SNES", "read": "config-files"},
                     "pce": {"at": "systems.cfg:2", "label": "PC Engine", "read": "config-files"}},
        "bios_dirs": {"{dst}/bios": {"from": "owner", "basis": "a person decided"},
                      "{dst}/bios/pce": {"from": "source", "at": "systems.cfg:2",
                                         "read": "config-files"}},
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

    def write(name: str, document: dict) -> None:
        (tmp_path / f"{name}.json").write_text(json.dumps(document), encoding="utf-8")
    return write


# --- every shipped document obeys the rules -------------------------------------------------


@pytest.mark.parametrize("name", LIBRARY_LAYOUTS)
def test_every_shipped_document_is_valid(name):
    """Whole, not first-error: a document is fixed once, not once per run. The rules are
    `problems_with`'s; this runs them over what is shipped, so a malformed hand edit fails."""
    assert documents.problems_with(name, documents.load(name)) == []


def test_a_library_layout_can_be_built_for_any_document():
    """One class serves every library layout."""
    for name in LIBRARY_LAYOUTS:
        built = LibraryLayoutFactory.create(name, "/sd")
        assert isinstance(built, LibraryLayout)
        assert built.name


def test_an_unknown_library_layout_is_none_not_a_crash():
    assert LibraryLayoutFactory.create("not-a-layout", "/sd") is None


def test_a_document_that_does_not_load_says_why(write_document):
    """Not None: that would report a layout listed as available as "not a library layout"."""
    write_document("old", _document(format=5))
    with pytest.raises(documents.DocumentError) as error:
        LibraryLayoutFactory.create("old", "/sd")
    assert "format 5" in str(error.value)


def test_a_document_with_problems_is_refused_when_built(write_document):
    """The rules the shipped documents are tested against, applied to the one being used."""
    write_document("made-up", _document(roms="{dst}/roms"))
    with pytest.raises(documents.DocumentError) as error:
        LibraryLayoutFactory.create("made-up", "/sd")
    assert "names no {dir}" in str(error.value)


@pytest.mark.parametrize("document, expected", [
    ([], "not a JSON object"),
    (_document(roms=5), "`roms` must be a string"),
    (_document(default_bios_dir=["{dst}/bios"]), "`default_bios_dir` must be a string"),
    (_document(systems=[{"nintendo_snes": {}}]), "`systems` must be an object"),
    (_document(rom_dirs={"snes": "x"}), "rom_dirs.snes must be an object"),
    (_document(systems={"nintendo_snes": ["snes"]}), "systems.nintendo_snes must be an object"),
])
def test_a_document_of_the_wrong_shape_is_refused_not_a_crash(write_document, document, expected):
    """Each of these was an AttributeError or TypeError from the rules that read the fields."""
    write_document("made-up", document)
    with pytest.raises(documents.DocumentError) as error:
        LibraryLayoutFactory.create("made-up", "/sd")
    assert expected in str(error.value)


def test_a_wrongly_typed_field_deep_in_source_is_refused_not_a_crash(write_document):
    """The scan's own fields are not checked one by one; a wrong type there is still a message."""
    document = _document()
    document["source"]["reads"][0]["exclude"] = 5
    write_document("made-up", document)
    with pytest.raises(documents.DocumentError) as error:
        LibraryLayoutFactory.create("made-up", "/sd")
    assert "wrong type" in str(error.value)


# --- what the copier asks -----------------------------------------------------------------


def test_a_system_the_layout_does_not_run_has_no_directory(write_document):
    """None, not the root. A layout that returned its ROM root for an unmapped system would put
    every such system's files in one heap; with no default BIOS dir, it gets no BIOS either."""
    write_document("made-up", _document(default_bios_dir=""))
    built = LibraryLayoutFactory.create("made-up", "/sd")
    assert built.roms_directories(System.SONY_PLAYSTATION_2) == []
    assert built.bios_directories(System.SONY_PLAYSTATION_2) == []


def test_a_system_that_names_no_bios_dir_gets_the_default(write_document):
    write_document("made-up", _document())
    built = LibraryLayoutFactory.create("made-up", "/sd")
    assert built.bios_directories(System.NINTENDO_SNES) == ["/sd/bios"]


def test_one_dir_can_hold_two_systems(write_document):
    """MinUI keeps TurboGrafx-16 and its CD in one dir, and both read its one BIOS dir."""
    write_document("made-up", _document())
    built = LibraryLayoutFactory.create("made-up", "/sd")
    for system in (System.NEC_TURBOGRAFX_16, System.NEC_TURBOGRAFX_CD):
        assert built.roms_directories(system) == ["/sd/roms/pce"]
        assert built.bios_directories(system) == ["/sd/bios/pce"]


def test_a_system_reads_bios_from_every_dir_it_names(write_document):
    """ROCKNIX files PlayStation 2's BIOS under both its emulators' folders; everything is copied
    to every dir. A system in two ROM dirs is copied into both."""
    document = _document()
    document["bios_dirs"]["{dst}/bios/a"] = {"from": "owner", "basis": "a person decided"}
    document["rom_dirs"]["sfc"] = {"at": "systems.cfg:3", "label": "", "read": "config-files"}
    document["systems"]["nintendo_snes"] = {"rom_dirs": ["snes", "sfc"],
                                            "bios_dirs": ["{dst}/bios/a", "{dst}/bios/pce"]}
    write_document("made-up", document)
    built = LibraryLayoutFactory.create("made-up", "/sd")
    assert built.bios_directories(System.NINTENDO_SNES) == ["/sd/bios/a", "/sd/bios/pce"]
    assert built.roms_directories(System.NINTENDO_SNES) == ["/sd/roms/snes", "/sd/roms/sfc"]


def test_a_based_on_document_takes_the_bases_rom_dirs_and_none_of_its_bios(write_document):
    """`android` is ES-DE's dirs with BIOS per system: the base's ROM mapping comes over, its
    BIOS dirs and default do not, because they are claims about the base's tree."""
    write_document("base", _document())
    write_document("child", {"format": documents.FORMAT, "label": "Child", "based_on": "base",
                      "bios_dirs": {"{dst}/BIOS/{system}": {"from": "owner", "basis": "per system"}},
                      "default_bios_dir": "{dst}/BIOS/{system}"})
    child = documents.load("child")
    assert documents.problems_with("child", child) == []
    assert documents.dirs_for(child) == documents.dirs_for(documents.load("base"))
    built = LibraryLayoutFactory.create("child", "/sd")
    assert built.bios_directories(System.NEC_TURBOGRAFX_16) == ["/sd/BIOS/nec_turbografx_16"]


def test_a_based_on_chain_is_refused(write_document):
    write_document("base", _document())
    write_document("child", {"format": documents.FORMAT, "based_on": "base"})
    write_document("grandchild", {"format": documents.FORMAT, "based_on": "child"})
    with pytest.raises(documents.DocumentError):
        documents.load("grandchild")


# --- what a document must say ---------------------------------------------------------------


def test_a_template_with_a_placeholder_fill_does_not_know_is_refused():
    """`fill` would leave it in the path literally: `{bios_subdir}`, retired on 2026-09-21, would
    copy into a folder called that."""
    document = _document()
    document["bios_dirs"]["{dst}/Bios/{bios_subdir}"] = {"from": "owner", "basis": "x"}
    assert any("{bios_subdir}" in p for p in documents.problems_with("made-up", document))


def test_a_claim_carries_the_evidence_its_kind_owes():
    """`owner` a basis; a hand-transcribed `docs` claim the repo, commit, page and sentence; a
    scanned claim the read it came from, and a docs read's the line it quotes."""
    hand = {"from": "docs", "repo": "someone/wiki", "commit": "026f4df", "at": "BIOS.md:6",
            "quote": "- DC: dc/dc_boot.bin (required)"}
    document = _document()
    document["bios_dirs"]["{dst}/bios/dc"] = hand
    assert documents.problems_with("made-up", document) == []
    for field in documents.DOCS_EVIDENCE:
        document["bios_dirs"]["{dst}/bios/dc"] = {k: v for k, v in hand.items() if k != field}
        assert any(f"`{field}`" in p for p in documents.problems_with("made-up", document)), field

    document["bios_dirs"]["{dst}/bios/dc"] = {"from": "source", "at": "x:1"}
    assert any("names no read" in p for p in documents.problems_with("made-up", document))
    document["bios_dirs"]["{dst}/bios/dc"] = {"from": "source", "at": "x:1", "read": "nope"}
    assert any("`nope`" in p for p in documents.problems_with("made-up", document))

    document["source"]["reads"].append(_read("pages", "docs", patterns=[
        {"regex": "bios/(\\w+)/", "dir": "{dst}/bios/{1}", "for": "bios"}],
        rom_reader="", repo="someone/wiki", ref="main", commit="1" * 40))
    document["bios_dirs"]["{dst}/bios/dc"] = {"from": "docs", "at": "BIOS.md:6", "read": "pages"}
    assert any("no `quote`" in p for p in documents.problems_with("made-up", document))
    document["bios_dirs"]["{dst}/bios/dc"] = {"from": "source", "at": "BIOS.md:6",
                                              "read": "pages", "quote": "x"}
    assert any("`from: docs`" in p for p in documents.problems_with("made-up", document))


def test_a_rom_dir_names_its_read_and_where():
    document = _document()
    document["rom_dirs"]["gb"] = {"at": "", "label": ""}
    problems = documents.problems_with("made-up", document)
    assert any("`gb` has no `at`" in p for p in problems)
    assert any("`gb` names no read" in p for p in problems)


def test_the_reads_are_checked_before_anything_is_fetched():
    def problems(*reads):
        return documents.source_problems("made-up", {"repo": "a/b", "host": "github.com",
                                                     "ref": "v1", "reads": list(reads)})
    assert problems(_read()) == []
    assert any("not a list of reads" in p for p in problems())
    assert any("named twice" in p for p in problems(_read(), _read()))
    assert any("lower-case" in p for p in problems(_read("Has Spaces")))
    assert any("`kind`" in p for p in problems(_read(kind="wiki")))
    assert any("after a" in p for p in problems(_read("a", "docs"), _read("b", "code")))
    assert any("nothing to read" in p for p in problems(_read(paths=[])))
    assert any("no way to read" in p for p in problems(_read(rom_reader="")))
    assert any("`bios_root`" in p for p in problems(_read(bios_reader="skeleton_bios")))
    assert any("`exclude`" in p for p in problems(_read(exclude="(")))

    def pattern(**fields):
        return problems(_read(rom_reader="", patterns=[{"regex": "x/(\\w+)", "dir": "{1}",
                                                        "for": "rom", **fields}]))
    assert pattern() == []
    assert any("does not compile" in p for p in pattern(regex="("))
    assert any("names {2}" in p for p in pattern(dir="{2}"))
    assert any("no `dir`" in p for p in pattern(dir=""))
    assert any("`for`" in p for p in pattern(**{"for": "both"}))
    assert any("a path under {dst}" in p for p in pattern(dir="bios/{1}", **{"for": "bios"}))
    assert any("takes no placeholder" in p for p in pattern(dir="{dst}/{1}"))


# --- the android layout keeps BIOS per system ----------------------------------------------


def test_the_android_layout_is_esde_apart_from_bios():
    """A whole library layout rather than a flag, so no other layout can be caught by
    it. Everything except BIOS is inherited: switching layout must not restage
    the ROM or scraped-media trees already on the card."""

    android = LibraryLayoutFactory.create("android", "/sd")
    esde = LibraryLayoutFactory.create("esde", "/sd")

    class Source:
        esde_artwork_dir, batocera_artwork_dir = "/nas/esde", "/nas/batocera"
    for system in System:
        assert android.roms_directories(system) == esde.roms_directories(system), system
        assert android.scraped_media_dirs(system, Source()) == \
            esde.scraped_media_dirs(system, Source()), system


def test_every_system_gets_its_own_android_bios_directory():
    """Keyed by System.value, so every system gets its own, whether or not ES-DE has a
    ROM folder for it — a ROM-folder-keyed layout would have nowhere to put one that does not.
    """

    android = LibraryLayoutFactory.create("android", "/sd")
    dirs = {d for s in System for d in android.bios_directories(s)}
    assert len(dirs) == len(list(System))
