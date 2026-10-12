"""Reviews: a layout document's `reviewed` and `not_in_source`, checked when loaded; which mapped
folders a scan must find; what changed between two scans; and recording a review without touching
anything else in the file. Every document is made up in the test."""

import json

import pytest

from library import layouts, reviews
from library.platform_scans import Found
from library.releases import Release
from library.reviews import ReviewError

COMMIT = "a" * 40
LAYOUT = {
    "format": layouts.FORMAT, "label": "Made Up", "roms": "{dst}/roms/{dir}",
    "default_bios_dir": "{dst}/bios",
    "systems": {
        "nintendo_snes": {"rom_dirs": ["snes"]},
        "sega_dreamcast": {"rom_dirs": ["dreamcast"], "bios_dirs": ["{dst}/bios/dc"]},
        "sega_naomi": {"rom_dirs": ["naomi"], "bios_dirs": ["{dst}/bios/dc"]},
        "snk_neo_geo": {"rom_dirs": ["neogeo"], "bios_dirs": ["{dst}/roms/neogeo"]},
    },
    "source": {"note": "an earlier scanner's record, which nothing reads"},
    "reviewed": {"release": "v1", "commits": {"owner/repo": COMMIT}},
    "not_in_source": {"{dst}/roms/neogeo": "the owner's convention"},
}


@pytest.fixture
def layout_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(layouts, "LIBRARY_LAYOUT_DIR", tmp_path)
    return tmp_path


def write(directory, document, name="made-up") -> None:
    (directory / f"{name}.json").write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")


def test_a_review_holds_the_release_and_each_mapped_folder_with_its_systems(layout_dir):
    write(layout_dir, LAYOUT)
    review = reviews.load("made-up")
    assert review.reviewed == reviews.Review("v1", {"owner/repo": COMMIT})
    assert review.roms == {"snes": ["nintendo_snes"], "dreamcast": ["sega_dreamcast"],
                           "naomi": ["sega_naomi"], "neogeo": ["snk_neo_geo"]}
    assert review.bios == {"{dst}/bios/dc": ["sega_dreamcast", "sega_naomi"],
                           "{dst}/roms/neogeo": ["snk_neo_geo"], "{dst}/bios": ["(default)"]}
    assert review.not_in_source == {"{dst}/roms/neogeo": "the owner's convention"}


@pytest.mark.parametrize("reviewed, complaint", [
    ("v1", "`reviewed` must be"),
    ({"release": "v1"}, "`reviewed` must be"),
    ({"release": "", "commits": {"owner/repo": COMMIT}}, "release"),
    ({"release": "v1", "commits": {}}, "commits"),
    ({"release": "v1", "commits": {"owner/repo": "abc1234"}}, "full commit hash"),
    ({"release": "v1", "commits": {"owner/repo": COMMIT}, "date": "x"}, "`reviewed` must be"),
])
def test_a_reviewed_that_is_not_a_release_and_full_commits_is_named(layout_dir, reviewed,
                                                                    complaint):
    write(layout_dir, {**LAYOUT, "reviewed": reviewed})
    with pytest.raises(ReviewError, match=complaint) as error:
        reviews.load("made-up")
    assert "made-up.json" in str(error.value)


@pytest.mark.parametrize("not_in_source, complaint", [
    (["{dst}/bios"], "must map"),
    ({"{dst}/bios/nope": "a reason"}, "not a folder the mapping uses"),
    ({"{dst}/bios": ""}, "reason"),
])
def test_not_in_source_must_explain_a_mapped_folder(layout_dir, not_in_source, complaint):
    write(layout_dir, {**LAYOUT, "not_in_source": not_in_source})
    with pytest.raises(ReviewError, match=complaint):
        reviews.load("made-up")


def test_a_document_that_has_never_been_reviewed_loads_without_one(layout_dir):
    write(layout_dir, {key: value for key, value in LAYOUT.items() if key != "reviewed"})
    assert reviews.load("made-up").reviewed is None


def found(roms=(), bios=()) -> Found:
    scan = Found()
    for name in roms:
        scan.add_rom(name, name.upper(), f"es_systems.xml:{len(name)}")
    for template in bios:
        scan.add_bios(template, "label", "scripts/x.sh:1")
    return scan


def test_a_mapped_folder_neither_found_nor_explained_is_missing(layout_dir):
    write(layout_dir, LAYOUT)
    review = reviews.load("made-up")
    scan = found(roms=["snes", "dreamcast", "neogeo", "extra"], bios=["{dst}/bios"])
    assert reviews.missing(review, scan) == [("ROM", "naomi", ["sega_naomi"]),
                                             ("BIOS", "{dst}/bios/dc",
                                              ["sega_dreamcast", "sega_naomi"])]


def test_the_comparison_lists_new_and_gone_folders_of_each_kind():
    old = found(roms=["snes", "gb"], bios=["{dst}/bios", "{dst}/bios/dc"])
    new = found(roms=["snes", "gbc"], bios=["{dst}/bios", "{dst}/bios/ps2"])
    changes = reviews.compare(old, new)
    assert [name for name, _ in changes["new ROM folders"]] == ["gbc"]
    assert [name for name, _ in changes["gone ROM folders"]] == ["gb"]
    assert [name for name, _ in changes["new BIOS folders"]] == ["{dst}/bios/ps2"]
    assert [name for name, _ in changes["gone BIOS folders"]] == ["{dst}/bios/dc"]
    assert changes["gone ROM folders"][0][1].at == "es_systems.xml:2"   # where the old scan saw it


def test_recording_a_review_changes_reviewed_and_nothing_else(layout_dir):
    write(layout_dir, LAYOUT)
    before = (layout_dir / "made-up.json").read_text()
    reviews.record("made-up", Release("v2", {"owner/repo": "b" * 40, "owner/other": "c" * 40},
                                      {}))
    after = (layout_dir / "made-up.json").read_text()
    changed = json.loads(after)
    assert changed["reviewed"] == {"release": "v2",
                                   "commits": {"owner/other": "c" * 40, "owner/repo": "b" * 40}}
    assert after == json.dumps({**json.loads(before), "reviewed": changed["reviewed"]},
                               indent=2, sort_keys=True) + "\n"


def test_a_document_that_is_not_json_is_a_message(layout_dir):
    write(layout_dir, LAYOUT)
    reviews.load("made-up")   # loads; then the raw read of a broken file is refused by name
    (layout_dir / "made-up.json").write_text("{not json")
    with pytest.raises(layouts.DocumentError, match="made-up.json"):
        reviews.load("made-up")
