"""`clean`: what macOS left on a card, listed, and removed only with `--yes`."""

import pytest

from library.clean import clean, clean_device, find
from library.transport import DestinationError


@pytest.fixture
def card(tmp_path):
    """A card holding one of every pattern plus files that must survive."""
    (tmp_path / "ROMs" / "snes").mkdir(parents=True)
    (tmp_path / "ROMs" / "snes" / "Super Mario World.sfc").write_text("game")
    (tmp_path / "ROMs" / "snes" / "systeminfo.txt").write_text("metadata")
    (tmp_path / "ROMs" / "snes" / "._Super Mario World.sfc").write_text("x")
    (tmp_path / ".DS_Store").write_text("x")
    (tmp_path / ".apdisk").write_text("x")
    for directory in (".Spotlight-V100", ".fseventsd", ".Trashes", "._.Trashes",
                      ".TemporaryItems"):
        (tmp_path / directory).mkdir()
    (tmp_path / ".Spotlight-V100" / "index.db").write_text("x" * 5000)
    (tmp_path / "ROMs" / "__MACOSX").mkdir()
    return tmp_path


def test_clean_lists_and_removes_nothing_without_yes(card, capsys):
    assert clean(str(card), confirmed=False) == 1
    assert "Add --yes to remove them." in capsys.readouterr().out
    assert (card / ".DS_Store").exists()
    assert (card / ".Spotlight-V100").is_dir()


def test_clean_removes_every_pattern_and_keeps_every_real_file(card):
    assert clean(str(card), confirmed=True) == 0
    survivors = {str(p.relative_to(card)) for p in card.rglob("*")}
    assert survivors == {"ROMs", "ROMs/snes", "ROMs/snes/Super Mario World.sfc",
                         "ROMs/snes/systeminfo.txt"}


def test_clean_reports_the_size_of_a_directory_it_removes(card, capsys):
    """`.Spotlight-V100` is the one that takes real space, and its size is the point of the
    listing -- a card browsed in Finder can carry hundreds of megabytes of index."""
    clean(str(card), confirmed=False)
    line = [l for l in capsys.readouterr().out.splitlines() if ".Spotlight-V100" in l][0]
    assert "KB" in line


def test_clean_does_not_descend_into_a_directory_it_is_removing(card):
    """Reporting `.Spotlight-V100/index.db` separately would double-count and promise a deletion
    that already happened."""
    found = {path for _pattern, path, _size in find(str(card))}
    assert str(card / ".Spotlight-V100") in found
    assert str(card / ".Spotlight-V100" / "index.db") not in found


def test_clean_refuses_the_filesystem_root(capsys):
    assert clean("/", confirmed=True) == 1
    assert "root of the filesystem" in capsys.readouterr().out


def test_a_colon_in_the_path_is_just_part_of_it(tmp_path, capsys):
    """`clean` is local by construction: there is no remote form for a colon to mean."""
    odd = tmp_path / "card:one"
    odd.mkdir()
    (odd / ".DS_Store").write_text("x")
    assert clean(str(odd), confirmed=True) == 0
    assert not (odd / ".DS_Store").exists()


def test_clean_refuses_something_that_is_not_a_directory(tmp_path, capsys):
    target = tmp_path / "a.sfc"
    target.write_text("game")
    assert clean(str(target), confirmed=True) == 1
    assert "not a directory" in capsys.readouterr().out


def test_clean_says_so_when_a_card_is_already_clean(tmp_path, capsys):
    (tmp_path / "ROMs").mkdir()
    assert clean(str(tmp_path), confirmed=True) == 0
    assert "nothing macOS left behind" in capsys.readouterr().out


# --- --eject ---------------------------------------------------------------------------------


@pytest.fixture
def diskutil(monkeypatch):
    """A recorded `diskutil`, and every directory taken for a mount point."""
    import os
    import subprocess
    calls, code = [], {"value": 0}
    monkeypatch.setattr(os.path, "ismount", lambda path: True)
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: calls.append(command)
                        or subprocess.CompletedProcess(command, code["value"]))
    return calls, code


def test_eject_runs_once_the_card_is_clean(card, diskutil):
    calls, _code = diskutil
    assert clean(str(card), confirmed=True, eject=True) == 0
    assert calls == [["diskutil", "eject", str(card)]]


def test_eject_runs_when_there_was_nothing_to_clean(tmp_path, diskutil):
    calls, _code = diskutil
    assert clean(str(tmp_path), confirmed=False, eject=True) == 0
    assert calls == [["diskutil", "eject", str(tmp_path)]]


def test_eject_does_not_run_when_droppings_were_only_listed(card, diskutil):
    calls, _code = diskutil
    assert clean(str(card), confirmed=False, eject=True) == 1
    assert calls == []


def test_a_failed_eject_is_exit_1(tmp_path, diskutil):
    _calls, code = diskutil
    code["value"] = 1
    assert clean(str(tmp_path), confirmed=True, eject=True) == 1


def test_eject_is_refused_up_front_for_a_directory_that_is_not_a_mount_point(card, capsys):
    """Refused before anything is removed: ejecting the wrong thing is the one way this could
    surprise anybody."""
    assert clean(str(card), confirmed=True, eject=True) == 1
    assert "not a mounted volume" in capsys.readouterr().out
    assert (card / ".DS_Store").exists()


# --- an Android device -------------------------------------------------------------------------


class Device:
    """What macOS left on a made-up device; `stuck` is what `rm` cannot remove."""

    label = "Nova (6624e18)"

    def __init__(self, held=(), stuck=()):
        self.held, self.stuck, self.asked, self.removed = dict(held), set(stuck), [], []

    def storages(self):
        return {"internal": "/storage/emulated/0", "sd": "/storage/6AA3-1574"}

    def is_dir(self, path):
        return path == "/storage/6AA3-1574/ROMs"

    def droppings(self, storages, under):
        self.asked.append(under)
        return [(path, size) for path, size in self.held.items()
                if path.startswith(tuple(f"{root}/" for root in storages.values()))]

    def remove(self, paths):
        self.removed += paths
        self.held = {path: size for path, size in self.held.items() if path in self.stuck}
        return "rm: Permission denied" if self.stuck else ""


HELD = {"/storage/emulated/0/ROMs/snes/._a.sfc": 4096, "/storage/6AA3-1574/.Spotlight-V100": 9000}


def test_a_device_s_are_listed_and_kept_without_yes(capsys):
    device = Device(HELD)
    assert clean_device(device, "", confirmed=False) == 1
    out = capsys.readouterr().out
    assert "Nova (6624e18) holds 2 things macOS left behind, 13.1 KB:" in out
    assert all(f"  {path}" in out.splitlines() for path in HELD)
    assert "Add --yes to remove them." in out and device.removed == []


def test_a_device_s_are_removed_with_yes(capsys):
    device = Device(HELD)
    assert clean_device(device, "", confirmed=True) == 0
    assert device.removed == list(HELD)
    assert "removed 2 of 2, 13.1 KB" in capsys.readouterr().out


def test_what_a_device_would_not_remove_is_named_and_is_exit_1(capsys):
    device = Device(HELD, stuck={"/storage/6AA3-1574/.Spotlight-V100"})
    assert clean_device(device, "", confirmed=True) == 1
    out = capsys.readouterr().out
    assert "could not remove /storage/6AA3-1574/.Spotlight-V100" in out
    assert "rm: Permission denied" in out and "removed 1 of 2, 4.1 KB; 1 failed" in out


def test_a_clean_device_says_so(capsys):
    assert clean_device(Device(), "", confirmed=True) == 0
    assert "nothing macOS left behind" in capsys.readouterr().out


@pytest.mark.parametrize("under", ["Android", "Android/data", "android/data/an.app", "ANDROID",
                                   "Android./data"])
def test_the_apps_own_folder_is_refused_however_it_is_spelled(under):
    """The storages read each of these as the same folder."""
    device = Device(HELD)
    with pytest.raises(DestinationError) as error:
        clean_device(device, under, confirmed=True)
    assert "the apps' own files" in str(error.value) and device.removed == []


def test_a_name_with_a_character_that_does_not_show_is_refused():
    """Internal storage can read it as the name without it: here, as the apps' own folder."""
    device = Device(HELD)
    with pytest.raises(DestinationError) as error:
        clean_device(device, "An\u200bdroid/data", confirmed=True)
    assert r"An\u200bdroid" in str(error.value) and device.removed == []


def test_a_folder_to_clean_must_be_on_one_of_the_storages():
    device = Device()
    assert clean_device(device, "ROMs", confirmed=False) == 0 and device.asked == ["ROMs"]
    with pytest.raises(DestinationError) as error:
        clean_device(device, "nope", confirmed=False)
    assert "nope" in str(error.value)
