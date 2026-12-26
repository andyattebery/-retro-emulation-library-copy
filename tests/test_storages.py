"""Where a copy over adb puts each kind of file on an Android device, and whether it fits.

The plans are built from made-up documents; the device is a fake answering from made-up sizes."""

import json

import pytest
import yaml

from library import copy_plan, layouts, storages
from library.android_config import STORAGES, AndroidConfig
from library.copy_plan import NO_ROOM_FOR_MEDIA, PHASES
from library.layouts import open_layout
from library.selection import Selection
from library.source_config import SourceConfig
from library.systems import System
from library.transport import DestinationError, Measure

GB = 1_000_000_000
SD, INTERNAL = "/storage/6AA3-1574", "/storage/emulated/0"
CARD = {"internal": INTERNAL, "sd": SD}
NO_CARD = {"internal": INTERNAL}

SOURCE = {"source_bios_dir": "/bios", "source_roms_dir": "/roms",
          "source_batocera_artwork_dir": "/art/batocera", "source_esde_artwork_dir": "/art/esde",
          "source_host": "nas", "bios_subdirs": {"nintendo_snes": "SNES"},
          "roms_subdirs": {"nintendo_snes": "SNES", "sony_playstation": "PS"}}
SYSTEMS = {"nintendo_snes": {"rom_dirs": ["snes"]}, "sony_playstation": {"rom_dirs": ["psx"]}}
# ES-DE's shape, as android.json has it: media in ES-DE's own folder.
ESDE = {"format": layouts.FORMAT, "label": "Android", "roms": "{dst}/ROMs/{dir}",
        "media_source": "esde", "media": "{dst}/ES-DE/downloaded_media/{dir}",
        "default_bios_dir": "{dst}/BIOS/{system}", "systems": SYSTEMS}
# Batocera's shape: media in the ROM folders themselves.
BESIDE = {"format": layouts.FORMAT, "label": "Beside", "roms": "{dst}/roms/{dir}",
          "media_source": "batocera", "media": "{dst}/roms/{dir}",
          "default_bios_dir": "{dst}/bios", "systems": SYSTEMS}
SELECTION = Selection([System.NINTENDO_SNES, System.SONY_PLAYSTATION], {}, {})
SNES_ONLY = Selection([System.NINTENDO_SNES], {}, {})


@pytest.fixture(autouse=True)
def documents(tmp_path, monkeypatch):
    directory = tmp_path / "layouts"
    directory.mkdir()
    for name, document in (("esde-like", ESDE), ("beside", BESIDE)):
        (directory / f"{name}.json").write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(layouts, "LIBRARY_LAYOUT_DIR", directory)


@pytest.fixture
def source(tmp_path) -> SourceConfig:
    path = tmp_path / "source_config.yaml"
    path.write_text(yaml.safe_dump(SOURCE), encoding="utf-8")
    return SourceConfig.load(path)


def _config(esde_dir="internal", internal=10, sd=1) -> AndroidConfig:
    return AndroidConfig(esde_dir, {"internal": int(internal * GB), "sd": int(sd * GB)})


class Device:
    """Free space by storage root, what each destination folder already holds, which folders
    exist."""

    label = "Nova"

    def __init__(self, free, present=None, dirs=()):
        self.free, self.present, self.dirs = free, present or {}, set(dirs)

    def measure(self, paths):
        return {p: Measure(1, self.present[p]) if p in self.present else None for p in paths}

    def free_bytes(self, path):
        return self.free[path]

    def is_dir(self, path):
        return path in self.dirs


def _plan(source, layout="esde-like", found=CARD, config=None, phases=PHASES, under="",
          selection=SELECTION):
    on = storages.where(found, open_layout(layout, "/").media_source, config or _config(),
                        phases)
    roots = storages.roots(found, on, under)
    return storages.build(selection, layout, source, "p", phases, roots), on


def _measured(plan, sizes=None):
    """Every source the plan copies from, 1 GB unless `sizes` says otherwise."""
    return {t.source: Measure(1, (sizes or {}).get(t.source, GB)) for t in plan.transfers}


# --- where each kind goes -------------------------------------------------------------------


@pytest.mark.parametrize("destination, expected", [
    ("/", ""), ("/copylib-test/", "copylib-test"), ("Games/ES", "Games/ES"),
    (".", ""), ("./Games//ES/.", "Games/ES")])
def test_the_destination_is_a_folder_under_each_storage_s_root(destination, expected):
    """Spelled one way, however it was written: paths under it are compared, and reported."""
    assert storages.folder(destination) == expected


def test_a_destination_that_climbs_out_of_the_storage_is_refused():
    with pytest.raises(DestinationError):
        storages.folder("../outside")


def test_roms_and_bios_go_on_the_card_and_es_de_media_where_esde_dir_says():
    assert storages.where(CARD, "esde", _config(), PHASES) == {
        "bios": "sd", "roms": "sd", "media": "internal"}
    assert storages.where(CARD, "esde", _config(esde_dir="sd"), PHASES)["media"] == "sd"


def test_without_a_card_everything_goes_on_internal_storage():
    assert set(storages.where(NO_CARD, "esde", _config(), PHASES).values()) == {"internal"}


def test_es_de_s_folder_on_a_card_the_device_does_not_have_is_refused():
    with pytest.raises(DestinationError) as error:
        storages.where(NO_CARD, "esde", _config(esde_dir="sd"), PHASES)
    assert "esde_dir" in str(error.value)
    # A run that copies no media does not need it.
    assert storages.where(NO_CARD, "esde", _config(esde_dir="sd"), ("roms",))["roms"] == "internal"


def test_media_that_lives_beside_the_roms_goes_with_them():
    assert storages.where(CARD, "batocera", _config(), PHASES)["media"] == "sd"


def test_the_storages_are_the_ones_the_config_names():
    assert set(storages.LABELS) == set(STORAGES) == set(storages.SYMBOLIC)


def test_each_kind_is_planned_under_its_own_storage(source):
    plan, _on = _plan(source, under="copylib-test")
    destinations = {(t.phase, t.system): t.destination for t in plan.transfers}
    assert destinations[("roms", System.NINTENDO_SNES)] == f"{SD}/copylib-test/ROMs/snes"
    assert destinations[("bios", System.NINTENDO_SNES)] == f"{SD}/copylib-test/BIOS/nintendo_snes/"
    assert destinations[("media", System.NINTENDO_SNES)] == \
        f"{INTERNAL}/copylib-test/ES-DE/downloaded_media/snes/"
    assert plan.destination == f"{SD}/copylib-test"


def test_the_joined_plan_is_a_single_build_s_plan(source):
    """Media is the last phase, so the two halves joined are in a single build's order, and
    group what they skip the same way."""
    plan, _on = _plan(source, found=NO_CARD)
    single = copy_plan.build(SELECTION, open_layout("esde-like", INTERNAL), source, INTERNAL, "p")
    assert plan.transfers == single.transfers
    assert plan.skipped() == single.skipped()


@pytest.mark.parametrize("phases", [("media",), ("bios", "roms"), ("roms", "media")])
def test_only_splits_across_the_two_builds(source, phases):
    plan, _on = _plan(source, phases=phases)
    assert set(t.phase for t in plan.transfers) == set(phases)


def test_the_folder_must_exist_on_each_storage_the_run_writes_to():
    """As a card must be mounted: a mistyped folder would start a tree of its own."""
    roots = {"bios": f"{SD}/x", "roms": f"{SD}/x", "media": f"{INTERNAL}/x"}
    storages.check_folders(Device({}, dirs=[f"{SD}/x", f"{INTERNAL}/x"]), roots, PHASES)
    storages.check_folders(Device({}, dirs=[f"{SD}/x"]), roots, ("roms",))
    with pytest.raises(DestinationError) as error:
        storages.check_folders(Device({}, dirs=[f"{SD}/x"]), roots, PHASES)
    assert f"{INTERNAL}/x does not exist on Nova" in str(error.value)


# --- room -----------------------------------------------------------------------------------


def test_what_fits_is_copied_whole(source):
    plan, on = _plan(source)
    room = storages.room(plan, _measured(plan), Device({SD: 50 * GB, INTERNAL: 50 * GB}), CARD,
                         on, _config())
    assert room.plan == plan and room.fits
    assert room.roms_line.startswith("ROMs and BIOS -- Needs 3.0 GB; 50.0 GB free on the SD card"
                                     ", keeping 1.0 GB: fits")
    assert room.media_line.startswith("Media -- Needs 2.0 GB; 50.0 GB free on internal storage, "
                                      "keeping 10.0 GB: fits")


def test_media_that_does_not_all_fit_is_not_copied_at_all(source):
    """And the ROMs and BIOS still are."""
    plan, on = _plan(source)
    room = storages.room(plan, _measured(plan), Device({SD: 50 * GB, INTERNAL: 11 * GB}), CARD,
                         on, _config())
    assert room.fits
    assert [t.phase for t in room.plan.transfers] == ["bios", "roms", "roms"]
    assert room.plan.skipped()[NO_ROOM_FOR_MEDIA] == [System.NINTENDO_SNES,
                                                      System.SONY_PLAYSTATION]
    assert room.media_line.endswith("short by 1.0 GB. No media is copied.")


def test_roms_and_bios_take_their_room_first_on_a_storage_they_share_with_media(source):
    """No card: 13 GB free, 10 kept, 3 GB of ROMs and BIOS leave 0 for 2 GB of media."""
    plan, on = _plan(source, found=NO_CARD)
    room = storages.room(plan, _measured(plan), Device({INTERNAL: 13 * GB}), NO_CARD, on,
                         _config())
    assert room.fits and "after ROMs and BIOS" in room.media_line
    assert not any(t.phase == "media" for t in room.plan.transfers)


def test_roms_and_bios_that_do_not_fit_say_so(source):
    plan, on = _plan(source)
    room = storages.room(plan, _measured(plan), Device({SD: 2 * GB, INTERNAL: 50 * GB}), CARD,
                         on, _config())
    assert not room.fits and "short by 2.0 GB" in room.roms_line


def test_media_beside_the_roms_is_not_free_because_the_roms_are_already_there(source):
    """The ROM folder already holds its 5 GB of ROMs; 2 GB of media is still to come. Measured
    apart, the media's folder would seem to hold more than it needs."""
    plan, on = _plan(source, layout="beside", selection=SNES_ONLY)
    sizes = {"/roms/SNES/": 5 * GB, "/bios/SNES/": GB // 10, "/art/batocera/snes/": 2 * GB}
    device = Device({SD: int(2.5 * GB)}, present={f"{SD}/roms/snes": 5 * GB})
    room = storages.room(plan, _measured(plan, sizes), device, CARD, on, _config(sd=1))
    assert room.fits
    assert "Needs 2.0 GB" in room.media_line and "No media is copied." in room.media_line


def test_the_header_names_each_kind_s_storage():
    on = {"bios": "sd", "roms": "sd", "media": "internal"}
    roots = {"bios": SD, "roms": SD, "media": INTERNAL}
    assert storages.describe(on, roots, PHASES, media=True) == [
        f"  ROMs and BIOS: the SD card, {SD}", f"  media: internal storage, {INTERNAL}"]
    assert storages.describe(on, roots, ("media",), media=True) == [
        f"  media: internal storage, {INTERNAL}"]
    assert storages.describe(on, roots, PHASES, media=False) == [
        f"  ROMs and BIOS: the SD card, {SD}"]
