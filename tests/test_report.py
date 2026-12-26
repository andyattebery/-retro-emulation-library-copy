"""`copy --json`: the document, field by field, from a made-up plan and two made-up machines."""

import json

import pytest
import yaml

from library import layouts, report, storages
from library.android_config import AndroidConfig
from library.copy_plan import PHASES
from library.errors import LibraryError
from library.selection import Selection
from library.source_config import SourceConfig
from library.systems import System
from library.transport import DestinationError, TransportError, UnreachableError, lacking

GB = 1_000_000_000
SD, INTERNAL = "/storage/6AA3-1574", "/storage/emulated/0"
SOURCE = {"source_bios_dir": "/bios", "source_roms_dir": "/roms",
          "source_batocera_artwork_dir": "/art/batocera", "source_esde_artwork_dir": "/art/esde",
          "source_host": "nas", "bios_subdirs": {"sony_playstation": "PS"},
          "roms_subdirs": {"nintendo_snes": "SNES", "sega_saturn": "Saturn",
                           "sony_playstation": {"default": "tiny", "variants": {
                               "minimal": "PS (Minimal)", "tiny": "PS (Tiny)", "whole": "PS"}}}}
ANDROID = {"format": layouts.FORMAT, "label": "Android", "roms": "{dst}/ROMs/{dir}",
           "media_source": "esde", "media": "{dst}/ES-DE/downloaded_media/{dir}",
           "default_bios_dir": "{dst}/BIOS/{system}",
           "systems": {"nintendo_snes": {"rom_dirs": ["snes"]},
                       "sony_playstation": {"rom_dirs": ["psx"]},
                       "sega_saturn": {"rom_dirs": ["saturn", "saturnjp"]}}}
# What each side holds, by directory as the plan spells it.
LIBRARY = {"/bios/PS/": {"./scph5501.bin": 512, "./sub/x.bin": 8},
           "/roms/SNES/": {"./a.sfc": 10, "./b.sfc": 20},
           "/roms/PS (Tiny)/": {"./1.chd": 700, "./2.chd": 800},
           "/roms/PS (Minimal)/": {"./1.chd": 700},
           "/art/esde/snes/": {"./covers/a.png": 3}}
HELD = {f"{SD}/ROMs/snes": {"./a.sfc": 10, "./b.sfc": 7, "./mine.sfc": 5}}


class Machine:
    """Answers `listings` from what it holds, None for a directory that is not there."""

    def __init__(self, holds):
        self.holds, self.asked = holds, []

    def listings(self, directories):
        self.asked.append(directories)
        return {path: self.holds.get(path) for path in directories}


class Device(Machine):
    serial, model = "6624e18", "Retroid_Pocket_Nova"

    def free_bytes(self, path):
        return {SD: 40 * GB, INTERNAL: 5 * GB}[path]

    def droppings(self, found, under):
        assert found == {"internal": INTERNAL, "sd": SD}
        return {"": [(f"{SD}/._a", 4096), (f"{SD}/.DS_Store", 4096)],
                "Games": [(f"{SD}/Games/._b", 4096)]}[under]


@pytest.fixture
def shown(tmp_path, monkeypatch, capsys):
    """The document for these systems and phases, and the two machines asked for it."""
    (tmp_path / "layouts").mkdir()
    (tmp_path / "layouts" / "android.json").write_text(json.dumps(ANDROID), encoding="utf-8")
    monkeypatch.setattr(layouts, "LIBRARY_LAYOUT_DIR", tmp_path / "layouts")
    (tmp_path / "source_config.yaml").write_text(yaml.safe_dump(SOURCE), encoding="utf-8")
    source_config = SourceConfig.load(tmp_path / "source_config.yaml")

    def shown(systems, phases=PHASES, variants=None, under=""):
        found = {"internal": INTERNAL, "sd": SD}
        android = AndroidConfig("internal", {"internal": 10 * GB, "sd": GB})
        selection = Selection(systems, variants or {}, {})
        on = storages.where(found, "esde", android, phases)
        plan = storages.build(selection, "android", source_config, "p", phases,
                              storages.roots(found, on, under))
        source, device = Machine(LIBRARY), Device(HELD)
        assert report.show(plan, selection, source_config, source, device, found, on, under,
                           android) == 0
        return json.loads(capsys.readouterr().out), source, device
    return shown


def test_the_whole_document(shown):
    """Every field, exactly: another program is built against it."""
    document, _source, _device = shown([System.SONY_PLAYSTATION, System.NINTENDO_SNES,
                                        System.MICROSOFT_XBOX])
    assert document == {
        "format": 1,
        "device": {"serial": "6624e18", "model": "Retroid_Pocket_Nova"},
        "storages": {
            "internal": {"root": INTERNAL, "free": 5 * GB, "keep_free": 10 * GB},
            "sd": {"root": SD, "free": 40 * GB, "keep_free": GB}},
        "transfers": [
            {"kind": "bios", "system": "sony_playstation", "storage": "sd",
             "to": f"{SD}/BIOS/sony_playstation", "files": 2, "bytes": 520,
             "send": {"files": 2, "bytes": 520}, "names": {"scph5501.bin": 512, "sub/x.bin": 8}},
            {"kind": "roms", "system": "sony_playstation", "storage": "sd",
             "to": f"{SD}/ROMs/psx", "variant": "tiny",
             "variants": {"minimal": 700, "tiny": 1500, "whole": None},
             "files": 2, "bytes": 1500, "send": {"files": 2, "bytes": 1500}},
            # One file is there at the same size, one at another; the third is the person's own.
            {"kind": "roms", "system": "nintendo_snes", "storage": "sd",
             "to": f"{SD}/ROMs/snes", "variant": "curated", "variants": {"curated": 30},
             "files": 2, "bytes": 30, "send": {"files": 1, "bytes": 20}},
            # Listed although internal storage has less free than it keeps.
            {"kind": "media", "system": "nintendo_snes", "storage": "internal",
             "to": f"{INTERNAL}/ES-DE/downloaded_media/snes", "files": 1, "bytes": 3,
             "send": {"files": 1, "bytes": 3}}],
        "not_copied": [
            {"kind": "bios", "system": "nintendo_snes", "reason": "no BIOS source"},
            {"kind": "bios", "system": "microsoft_xbox", "reason": "no BIOS source"},
            {"kind": "roms", "system": "microsoft_xbox", "reason": "no source ROMs"},
            {"kind": "media", "system": "microsoft_xbox", "reason": "no source ROMs"},
            {"kind": "media", "system": "sony_playstation",
             "reason": "media missing on the source"}],
        "macos_files": 2}


def test_what_is_missing_from_the_source_is_said_once_however_many_folders_it_was_for(shown):
    document, _source, _device = shown([System.SEGA_SATURN])
    assert document["transfers"] == []
    assert document["not_copied"] == [
        {"kind": "bios", "system": "sega_saturn", "reason": "no BIOS source"},
        {"kind": "roms", "system": "sega_saturn", "reason": "ROMs missing on the source"},
        {"kind": "media", "system": "sega_saturn", "reason": "media missing on the source"}]


def test_each_machine_is_asked_once_and_the_device_not_about_what_is_not_sent(shown):
    _document, source, device = shown([System.SONY_PLAYSTATION])
    assert len(source.asked) == len(device.asked) == 1
    assert device.asked[0] == [f"{SD}/BIOS/sony_playstation/", f"{SD}/ROMs/psx"]


def test_the_variant_is_the_one_chosen_and_only_roms_have_one(shown):
    document, _source, _device = shown([System.SONY_PLAYSTATION],
                                       variants={System.SONY_PLAYSTATION: "minimal"})
    by_kind = {entry["kind"]: entry for entry in document["transfers"]}
    assert by_kind["roms"]["variant"] == "minimal" and by_kind["roms"]["bytes"] == 700
    assert "variant" not in by_kind["bios"] and "names" not in by_kind["roms"]


def test_a_folder_under_the_storages_is_where_everything_goes_and_is_searched(shown):
    document, _source, _device = shown([System.NINTENDO_SNES], under="Games")
    assert [entry["to"] for entry in document["transfers"]] == [
        f"{SD}/Games/ROMs/snes", f"{INTERNAL}/Games/ES-DE/downloaded_media/snes"]
    assert document["storages"]["sd"]["root"] == SD
    assert document["macos_files"] == 1


def test_a_bios_report_does_not_measure_any_rom_variant(shown):
    _document, source, _device = shown([System.SONY_PLAYSTATION], phases=("bios",))
    assert source.asked == [["/bios/PS/"]]


@pytest.mark.parametrize("error, why", [
    (UnreachableError("could not read nas"), "unreachable"),
    (TransportError("could not list /roms on nas"), "refused"),
    (DestinationError("several removable volumes"), "refused"),
    (LibraryError("anything else"), "refused"),
])
def test_a_refusal_says_which_of_the_two_it_is(capsys, error, why):
    report.refuse(error)
    assert json.loads(capsys.readouterr().out) == {
        "format": 1, "refused": {"why": why, "message": str(error)}}


def test_what_is_lacking_is_what_is_not_there_or_is_another_size():
    assert lacking({"./a": 1, "./b": 2, "./c": 3}, {"./a": 1, "./b": 5, "./old": 9}) == ["./b",
                                                                                      "./c"]

