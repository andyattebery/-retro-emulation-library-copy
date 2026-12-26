"""Copying to an Android device over adb: which device, its storages, what each side holds, what
is sent, the stream's two commands -- printed as they run -- and what a failure leaves behind.

No device is contacted: adb's answers are fakes. The one real stream runs tar at both ends on this
computer, with `sh -c` playing the device's shell."""

import io
import os
import shlex
import signal
import subprocess
import sys
import threading

import pytest

from library import transport
from library.programs import SSH_OPTIONS, ProgramError, start
from library.transport import (AdbCopy, AdbPlace, DestinationError, Place, TransportError,
                               UnreachableError, adb_device, ready_device)

NOVA = "6624e18                device usb:1-1 product:kalama model:Retroid_Pocket_Nova " \
       "device:kalama transport_id:13\n"
LISTED = "List of devices attached\n"


def _whole(text: str) -> tuple[int, str]:
    """An answer that reached its end, as `_answering` gives one."""
    return 0, f"{text}{AdbPlace.END}\n"


def _answering(answers: dict[str, tuple[int, str]]):
    """A `subprocess.run` answering each command by the first key found in its argv or its
    script; anything else succeeds with nothing to say. It records every argv."""
    seen = []

    def run(command, *a, **k):
        seen.append(command)
        said = " ".join(command) + " " + (k.get("input") or "")
        for key, (code, out) in answers.items():
            if key in said:
                return subprocess.CompletedProcess(command, code, out, "")
        return subprocess.CompletedProcess(command, 0, "", "")
    return run, seen


@pytest.fixture(autouse=True)
def no_serial(monkeypatch):
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)


# --- which device ---------------------------------------------------------------------------


def test_the_one_device_adb_sees_is_named_by_model_and_serial(monkeypatch):
    run, _seen = _answering({"devices": (0, LISTED + NOVA)})
    monkeypatch.setattr(subprocess, "run", run)
    assert adb_device() == AdbPlace("Retroid_Pocket_Nova (6624e18)", "6624e18",
                                    "Retroid_Pocket_Nova")


@pytest.mark.parametrize("listing, expected, lost", [
    (LISTED, "adb sees no Android device", True),
    (LISTED + "6624e18 unauthorized usb:1-1 transport_id:13\n",
     "accept the USB debugging prompt", True),
    (LISTED + "6624e18 offline usb:1-1 transport_id:13\n", "is offline", True),
    # Both are there: which one is meant has to be said.
    (LISTED + NOVA + "R5CT1 device usb:2-1 model:Pixel transport_id:14\n", "set ANDROID_SERIAL",
     False),
])
def test_a_device_that_is_not_ready_says_what_to_do(monkeypatch, listing, expected, lost):
    run, _seen = _answering({"devices": (0, listing)})
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(TransportError) as error:
        adb_device()
    assert expected in str(error.value)
    assert isinstance(error.value, UnreachableError) is lost


def test_a_device_whose_model_adb_does_not_say_has_none(monkeypatch):
    run, _seen = _answering({"devices": (0, LISTED + "6624e18 device usb:1-1\n")})
    monkeypatch.setattr(subprocess, "run", run)
    assert adb_device() == AdbPlace("6624e18", "6624e18", None)


def test_android_serial_chooses_among_several_as_adb_itself_does(monkeypatch):
    run, _seen = _answering({"devices": (0, LISTED + NOVA + "R5CT1 device model:Pixel\n")})
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("ANDROID_SERIAL", "R5CT1")
    assert adb_device().label == "Pixel (R5CT1)"
    monkeypatch.setenv("ANDROID_SERIAL", "gone")
    with pytest.raises(UnreachableError) as error:
        adb_device()
    assert "ANDROID_SERIAL is gone" in str(error.value)


# --- what an adb copy needs -----------------------------------------------------------------


READY = {"adb version": (0, "Android Debug Bridge version 1.0.41\n"),
         "devices": (0, LISTED + NOVA),
         "features": (0, "shell_v2\ncmd\nstat_v2\n"),
         "command -v": _whole(""),
         "tar --version": (0, "tar (GNU tar) 1.34\n")}


def test_require_checks_the_device_and_the_source_and_names_the_device(monkeypatch):
    run, seen = _answering(READY)
    monkeypatch.setattr(subprocess, "run", run)
    copier = AdbCopy("nas")
    assert copier.require(contact=True) == "Retroid_Pocket_Nova (6624e18)"
    assert copier.tar_format == "--format=gnu"
    assert copier.device.label == "Retroid_Pocket_Nova (6624e18)"
    assert ["adb", "features"] in seen


def test_without_contact_only_this_computers_adb_is_asked(monkeypatch):
    run, seen = _answering(READY)
    monkeypatch.setattr(subprocess, "run", run)
    assert AdbCopy("nas").require(contact=False) is None
    assert seen == [["adb", "version"]]


def test_adb_that_is_not_installed_is_named(monkeypatch):
    def missing(command, *a, **k):
        raise FileNotFoundError(2, "No such file", command[0])
    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(ProgramError) as error:
        AdbCopy(None).require(contact=False)
    assert "`adb` is not installed" in str(error.value)


@pytest.mark.parametrize("override, expected", [
    ({"features": (0, "cmd\nstat_v2\n")}, "older than Android 7"),
    ({"command -v": _whole("stat\n")}, "has no stat"),
    ({"tar --version": (0, "tar (busybox) 1.36\n")}, "needs GNU tar or bsdtar"),
])
def test_what_an_adb_copy_needs_is_named_when_missing(monkeypatch, override, expected):
    run, _seen = _answering(READY | override)
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ProgramError) as error:
        AdbCopy("nas").require(contact=True)
    assert expected in str(error.value)


def test_the_device_is_asked_for_the_tools_that_are_needed(monkeypatch):
    run, _seen = _answering({"for c in find du rm;": _whole("rm\n")} | READY)
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ProgramError) as error:
        ready_device("find du rm")
    assert "has no rm; copy-library needs toybox's find, du, rm there" in str(error.value)
    assert ready_device("find du").serial == "6624e18"


def test_a_device_that_goes_while_it_is_checked_is_not_called_too_old(monkeypatch):
    run, _seen = _answering(READY | {"features": (1, ""), "get-state": (1, "")})
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(UnreachableError):
        AdbCopy("nas").require(contact=True)


def test_bsdtar_writes_gnu_format_under_its_own_spelling(monkeypatch):
    """toybox's tar reads GNU long names and large sizes, but not a pax archive's sizes."""
    run, _seen = _answering(READY | {"tar --version": (0, "bsdtar 3.5.3 - libarchive 3.7.4\n")})
    monkeypatch.setattr(subprocess, "run", run)
    copier = AdbCopy(None)
    copier.require(contact=True)
    assert copier.tar_format == "--format=gnutar"


# --- the device -----------------------------------------------------------------------------


def test_a_device_script_runs_in_its_shell_through_adb(monkeypatch):
    run, seen = _answering({})
    monkeypatch.setattr(subprocess, "run", run)
    AdbPlace().run_script("echo hi\n")
    assert seen == [["adb", "shell", "-T", "sh -s"]]


def test_a_device_that_cannot_be_read_is_a_message(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: subprocess.CompletedProcess(
        command, 1, "", "adb: no devices/emulators found"))
    with pytest.raises(TransportError) as error:
        AdbPlace("Nova").measure(["/storage/emulated/0/ROMs"])
    assert "Nova" in str(error.value) and "no devices" in str(error.value)


@pytest.mark.parametrize("output, expected", [
    ("/storage/6AA3-1574\n/storage/emulated/0\n",
     {"internal": "/storage/emulated/0", "sd": "/storage/6AA3-1574"}),
    ("/storage/emulated/0\n", {"internal": "/storage/emulated/0"}),
])
def test_the_storages_are_internal_and_the_card_when_there_is_one(monkeypatch, output, expected):
    run, _seen = _answering({"/storage/*": _whole(output)})
    monkeypatch.setattr(subprocess, "run", run)
    assert AdbPlace().storages() == expected


@pytest.mark.parametrize("state, lost", [("", True), ("offline\n", True), ("device\n", False)])
def test_a_script_that_failed_is_told_from_a_device_that_went(monkeypatch, state, lost):
    """`adb shell` ends 1 for either, so adb is asked whether the device is still there."""
    run, _seen = _answering({"get-state": (0, state), "sh -s": (1, "")})
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(TransportError) as error:
        AdbPlace("Nova").is_dir("/storage/emulated/0")
    assert isinstance(error.value, UnreachableError) is lost


def test_a_listing_cut_short_names_the_folder_it_was_in(monkeypatch):
    run, _seen = _answering({"stat -c": (0, ": /sd/ROMs/gb\n: /sd/ROMs/gc\n1000 ./a.rvz\n")})
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(UnreachableError) as error:
        AdbPlace("Nova").listings(["/sd/ROMs/gb", "/sd/ROMs/gc", "/sd/ROMs/snes"])
    assert "could not list /sd/ROMs/gc on Nova" in str(error.value)


def test_two_removable_volumes_are_refused_naming_both(monkeypatch):
    """A USB drive beside the card: which of them is the card is not something to guess."""
    run, _seen = _answering({"/storage/*": _whole("/storage/6AA3-1574\n/storage/1234-ABCD\n"
                                                  "/storage/emulated/0\n")})
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(DestinationError) as error:
        AdbPlace().storages()
    assert "/storage/6AA3-1574" in str(error.value) and "/storage/1234-ABCD" in str(error.value)


def test_the_device_lists_with_toybox_stat(monkeypatch):
    run, seen = _answering({"stat -c": _whole(": /storage/6AA3-1574/ROMs/segacd\n"
                                              "1000 ./a game.chd\n7 ./sub dir/inner.bin\n")})
    monkeypatch.setattr(subprocess, "run", run)
    assert AdbPlace().files("/storage/6AA3-1574/ROMs/segacd") == {"./a game.chd": 1000,
                                                                  "./sub dir/inner.bin": 7}


def test_free_space_on_the_device_is_dfs_available_column(monkeypatch):
    df = ("Filesystem     1024-blocks      Used Available Capacity Mounted on\n"
          "/dev/fuse        500471808 317557632 182914176      64% /storage/6AA3-1574\n")
    run, _seen = _answering({"df -Pk": _whole(df)})
    monkeypatch.setattr(subprocess, "run", run)
    assert AdbPlace().free_bytes("/storage/6AA3-1574") == 182914176 * 1024


def test_free_space_is_read_from_a_real_df_or_said_not_to_be(monkeypatch, tmp_path):
    """This computer's `df` and `sh` standing in for the device's."""
    monkeypatch.setattr(transport, "ADB_SHELL", ["sh", "-c"])
    monkeypatch.setattr(AdbPlace, "_lost", lambda self, code: False)
    assert AdbPlace("Nova").free_bytes(str(tmp_path)) > 0
    with pytest.raises(TransportError) as error:
        AdbPlace("Nova").free_bytes(str(tmp_path / "absent"))
    assert "No such file" in str(error.value)


def test_a_df_that_failed_after_its_heading_is_a_message(monkeypatch):
    run, _seen = _answering({"get-state": (0, "device\n"),
                             "df -Pk": (1, "Filesystem 1024-blocks\n")})
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(TransportError) as error:
        AdbPlace("Nova").free_bytes("/storage/6AA3-1574")
    assert "/storage/6AA3-1574" in str(error.value)
    assert not isinstance(error.value, UnreachableError)


@pytest.mark.parametrize("said", ["", "Filesystem 1024-blocks Used Available Capacity Mounted\n"])
def test_a_df_that_knows_no_filesystem_for_the_path_is_a_message(monkeypatch, said):
    """And ends well all the same: the heading alone, or nothing."""
    run, _seen = _answering({"df -Pk": _whole(said)})
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(TransportError) as error:
        AdbPlace("Nova").free_bytes("/storage/6AA3-1574")
    assert "what is free at /storage/6AA3-1574 on Nova" in str(error.value)


@pytest.mark.parametrize("said", ["", "/storage/6AA3-1574\n"])
@pytest.mark.parametrize("ask", [
    lambda device: device.storages(), lambda device: device.is_dir("/storage/6AA3-1574"),
    lambda device: device.free_bytes("/storage/6AA3-1574"),
    lambda device: device.files("/storage/6AA3-1574"),
    lambda device: device.droppings({"sd": "/storage/6AA3-1574"}, "")])
def test_a_device_that_goes_before_the_answer_ends_is_unreachable(monkeypatch, ask, said):
    """adb ending 0 all the same, and the device back by the time adb is asked about it. None of
    these is "no": no card, no such folder, no room, no files, nothing left by macOS."""
    run, _seen = _answering({"get-state": (0, "device\n"), "sh -s": (0, said)})
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(UnreachableError) as error:
        ask(AdbPlace("Nova"))
    assert "Nova" in str(error.value) and "the connection was lost" in str(error.value)


def test_folders_on_the_device_are_one_mkdir(monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: seen.append(k["input"])
                        or subprocess.CompletedProcess(command, 0, "", ""))
    AdbPlace().make_dirs(["/storage/x/ROMs/snes", "/storage/x/ROMs/a b", "/storage/x/ROMs/snes"])
    assert seen == ["mkdir -p -- /storage/x/ROMs/snes '/storage/x/ROMs/a b'\n"]


# --- what is sent ---------------------------------------------------------------------------


def _holding(monkeypatch, source: dict, device: dict):
    """The source machine and the device answer `files` from these, by directory."""
    monkeypatch.setattr(Place, "files", lambda self, directory: dict(source[directory]))
    monkeypatch.setattr(AdbPlace, "files", lambda self, directory: dict(device.get(directory, {})))


def _streams(monkeypatch, outcomes=None):
    """`_stream` recorded rather than run: each call's names and two argvs, answered in turn from
    `outcomes` (None: success)."""
    calls = []
    answers = iter(outcomes or [])

    def stream(names, reader, writer, total):
        calls.append((names, reader, writer))
        return next(answers, None)
    monkeypatch.setattr(transport, "_stream", stream)
    return calls


def _copier(source_host=None, **flags) -> AdbCopy:
    copier = AdbCopy(source_host, **flags)
    copier.tar_format = "--format=gnu"
    return copier


def test_what_the_device_lacks_or_holds_at_another_size_is_sent(monkeypatch):
    """rsync's --size-only: a file already there at the same size is not sent again."""
    _holding(monkeypatch, {"/roms/gc/": {"./a": 1, "./b": 2, "./c": 3}},
             {"/sd/ROMs/gc": {"./a": 1, "./b": 5, "./old": 9}})
    calls = _streams(monkeypatch)
    _copier().copy("/roms/gc/", "/sd/ROMs/gc")
    assert [names for names, _reader, _writer in calls] == [["./b", "./c"]]


def test_nothing_to_send_starts_no_stream(monkeypatch):
    _holding(monkeypatch, {"/roms/gc/": {"./a": 1}}, {"/sd/ROMs/gc": {"./a": 1}})
    calls = _streams(monkeypatch)
    copier = _copier()
    copier.copy("/roms/gc/", "/sd/ROMs/gc")
    assert calls == [] and copier.ran == 1 and copier.failed == []


AWKWARD = "/srv/games/ROMs/Nintendo - GameCube (Best Set)/"


@pytest.mark.parametrize("source_host", [None, "nas"])
def test_the_stream_s_commands(source_host):
    reader, writer = _copier(source_host).commands(AWKWARD, "/storage/6AA3-1574/ROMs/gc 2")
    tar = ["env", "COPYFILE_DISABLE=1", "tar", "-c", "-f", "-", "--format=gnu", "-C", AWKWARD,
           "--no-recursion", "--null", "-T", "-"]
    assert reader == (tar if source_host is None
                      else ["ssh", *SSH_OPTIONS, "nas", shlex.join(tar)])
    assert writer == ["adb", "shell", "-T", "tar -x -f - -C '/storage/6AA3-1574/ROMs/gc 2'"]


@pytest.mark.parametrize("source_host", [None, "nas"])
def test_with_verbose_the_printed_line_is_the_stream_that_runs(monkeypatch, capsys, source_host):
    """Pasted into a shell, it does the same transfer: printf feeds the names to the source's
    tar, which pipes into the device's."""
    names = {"./Super Mario Sunshine (USA).rvz": 5, "./Director's Cut.iso": 7}
    _holding(monkeypatch, {AWKWARD: names}, {})
    calls = _streams(monkeypatch)
    _copier(source_host, verbose=True).copy(AWKWARD, "/sd/ROMs/gc")
    tokens = shlex.split(capsys.readouterr().out.strip())
    bars = [i for i, token in enumerate(tokens) if token == "|"]
    printf, reader, writer = tokens[:bars[0]], tokens[bars[0] + 1:bars[1]], tokens[bars[1] + 1:]
    sent, ran_reader, ran_writer = calls[0]
    assert printf == ["printf", "%s\\0", *sent]
    assert (reader, writer) == (ran_reader, ran_writer)


def test_the_line_is_printed_before_the_stream_starts(monkeypatch):
    """The stream's own output goes straight to the descriptor; `print` goes through a buffer."""
    underneath = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(underneath, encoding="utf-8"))
    _holding(monkeypatch, {"/roms/gc/": {"./a": 1}}, {})
    printed = []
    monkeypatch.setattr(transport, "_stream",
                        lambda *a: printed.append(underneath.getvalue()) or None)
    _copier(verbose=True).copy("/roms/gc/", "/sd/ROMs/gc")
    assert printed[0].startswith(b"printf ")


def test_a_dry_run_lists_nothing_and_starts_nothing(monkeypatch, capsys):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("a dry run ran something"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("a dry run started one"))
    copier = AdbCopy("nas", dry_run=True, verbose=True)
    copier.copy("/roms/gc/", "/sd/ROMs/gc")
    assert copier.ran == 0 and capsys.readouterr().out == ""


def test_the_rsync_dry_run_lists_the_files_and_streams_nothing(monkeypatch, capsys):
    _holding(monkeypatch, {"/roms/gc/": {"./a": 1, "./sub/b": 2}}, {"/sd/ROMs/gc": {"./a": 1}})
    calls = _streams(monkeypatch)
    copier = _copier(rsync_dry_run=True)
    copier.copy("/roms/gc/", "/sd/ROMs/gc")
    assert calls == [] and copier.ran == 1
    assert capsys.readouterr().out.splitlines() == ["sub/b"]


def test_with_verbose_the_rsync_dry_run_also_shows_the_stream_it_would_run(monkeypatch, capsys):
    _holding(monkeypatch, {"/roms/gc/": {"./sub/b": 2}}, {})
    calls = _streams(monkeypatch)
    _copier(rsync_dry_run=True, verbose=True).copy("/roms/gc/", "/sd/ROMs/gc")
    first, files = capsys.readouterr().out.splitlines()
    assert calls == [] and first.startswith("printf ") and files == "sub/b"


def test_a_failed_stream_is_recorded_and_the_next_still_runs(monkeypatch):
    _holding(monkeypatch, {"/roms/a/": {"./x": 1}, "/roms/b/": {"./y": 1}}, {})
    calls = _streams(monkeypatch, ["exit 1 writing to the device"])
    copier = _copier()
    copier.copy("/roms/a/", "/sd/a")
    copier.copy("/roms/b/", "/sd/b")
    assert len(calls) == 2 and copier.ran == 2
    assert copier.failed == [("/sd/a", "exit 1 writing to the device")]


def test_a_listing_that_cannot_be_read_fails_that_transfer_only(monkeypatch):
    def files(self, directory):
        if directory == "/sd/a":
            raise TransportError("could not list /sd/a on the device: Permission denied")
        return {}
    monkeypatch.setattr(Place, "files", lambda self, directory: {"./x": 1})
    monkeypatch.setattr(AdbPlace, "files", files)
    calls = _streams(monkeypatch)
    copier = _copier()
    copier.copy("/roms/a/", "/sd/a")
    copier.copy("/roms/b/", "/sd/b")
    assert len(calls) == 1 and copier.ran == 2
    assert copier.failed == [("/sd/a", "could not list /sd/a on the device: Permission denied")]


def test_the_delete_listing_is_what_the_device_holds_that_the_source_does_not(monkeypatch):
    _holding(monkeypatch, {"/roms/snes/": {"./a.sfc": 1}},
             {"/sd/ROMs/snes": {"./a.sfc": 1, "./old/b.sfc": 2}})
    assert _copier().deletions("/roms/snes/", "/sd/ROMs/snes") == ["old/b.sfc"]


def test_a_program_a_stream_needs_that_is_not_installed_is_named():
    with pytest.raises(ProgramError) as error:
        start(["copy-library-no-such-program"])
    assert "`copy-library-no-such-program` is not installed" in str(error.value)


# --- what macOS left on the device ------------------------------------------------------------


@pytest.fixture
def device_here(tmp_path, monkeypatch):
    """A device whose shell is this computer's `sh`: an `AdbPlace` and its two storages' roots,
    each holding droppings, files that must stay, and an app's own folder."""
    monkeypatch.setattr(transport, "ADB_SHELL", ["sh", "-c"])
    monkeypatch.setattr(AdbPlace, "_lost", lambda self, code: False)
    found = {"internal": str(tmp_path / "emulated"), "sd": str(tmp_path / "6AA3-1574")}
    for root in found.values():
        for name in ("ROMs/snes/a.sfc", "ROMs/snes/._a.sfc", "ROMs/snes/systeminfo.txt",
                     "ROMs/Director's Cut/.DS_Store", ".Spotlight-V100/._index",
                     "Android/data/an.app/._its own"):
            path = tmp_path / root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
    return AdbPlace("Nova"), found


def test_what_macos_left_is_found_on_each_storage_and_the_apps_own_files_are_not(device_here):
    """A directory whole, without what is in it."""
    device, found = device_here
    names = [f"{root}/{name}" for root in found.values()
             for name in (".Spotlight-V100", "ROMs/Director's Cut/.DS_Store",
                          "ROMs/snes/._a.sfc")]
    held = device.droppings(found, "")
    assert sorted(path for path, _size in held) == sorted(names)
    assert all(size > 0 for _path, size in held)


def test_what_macos_left_can_be_looked_for_in_one_folder(device_here):
    device, found = device_here
    assert [path for path, _size in device.droppings(found, "ROMs/snes")] == [
        f"{root}/ROMs/snes/._a.sfc" for root in found.values()]
    assert device.droppings(found, "absent") == []


def test_what_macos_left_is_removed_and_nothing_else(device_here, tmp_path, monkeypatch):
    """However many `rm`s it takes."""
    monkeypatch.setattr(transport, "REMOVED_AT_ONCE", 2)
    device, found = device_here
    before = {p for p in tmp_path.rglob("*")}
    held = [path for path, _size in device.droppings(found, "")]
    assert device.remove(held) == ""
    assert device.droppings(found, "") == []
    gone = {str(p) for p in before - set(tmp_path.rglob("*"))}
    assert gone == set(held) | {f"{root}/.Spotlight-V100/._index" for root in found.values()}


def test_a_card_pulled_out_is_not_a_clean_one(device_here):
    """The device is still there, so it is not unreachable: the card is what is missing."""
    device, found = device_here
    os.rename(found["sd"], found["sd"] + " away")
    with pytest.raises(TransportError) as error:
        device.droppings(found, "")
    assert f"{found['sd']} is not there" in str(error.value)
    assert not isinstance(error.value, UnreachableError)


def test_what_is_removed_is_checked_again_whatever_the_search_said(monkeypatch):
    """It is all that stands between a mistake in the search and an `rm -rf`."""
    kept = ["/storage/emulated/0/ROMs/a.sfc", "/data/local/._x", "/storage/emulated/01/._x",
            "/storage/emulated/0/Android/data/an.app/._x", "/storage/emulated/0/android/._x"]
    said = "".join(f"4\t{path}\n" for path in [*kept, "/storage/emulated/0/ROMs/Android/._x"])
    run, _seen = _answering({"du -sk": _whole(said)})
    monkeypatch.setattr(subprocess, "run", run)
    assert AdbPlace("Nova").droppings({"internal": "/storage/emulated/0"}, "") == [
        ("/storage/emulated/0/ROMs/Android/._x", 4096)]


# --- one real stream ------------------------------------------------------------------------


def test_a_stream_lands_every_file_it_sends_and_a_second_pass_sends_nothing(tmp_path,
                                                                            monkeypatch):
    """tar at both ends on this computer, `sh -c` standing in for the device's shell. This
    computer's `stat` has no `-c`, so the device's listing uses wc here, as the source's does."""
    source = tmp_path / "Sega CD (Director's Cut)"
    (source / "sub dir").mkdir(parents=True)
    files = {"a game.chd": 3000, "sub dir/inner.bin": 7, "Pokémon.txt": 11,
             "x" * 120 + ".bin": 13}
    for name, size in files.items():
        (source / name).write_bytes(os.urandom(size))
    (source / ".DS_Store").write_text("never sent")
    destination = tmp_path / "card" / "ROMs" / "segacd"
    destination.mkdir(parents=True)
    monkeypatch.setattr(transport, "ADB_SHELL", ["sh", "-c"])
    monkeypatch.setattr(AdbPlace, "SIZE", Place.SIZE)
    version = subprocess.run(["tar", "--version"], capture_output=True, text=True).stdout
    copier = AdbCopy(None)
    copier.tar_format = "--format=gnutar" if "bsdtar" in version else "--format=gnu"
    copier.copy(f"{source}/", str(destination))
    assert copier.failed == [] and copier.ran == 1
    assert Place(None).files(str(destination)) == {f"./{n}": s for n, s in files.items()}
    assert not (destination / ".DS_Store").exists()
    calls = _streams(monkeypatch)
    copier.copy(f"{source}/", str(destination))
    assert calls == []


@pytest.mark.parametrize("reader, writer, expected", [
    # The source's tar fails part-way; the device's then fails on a cut-short archive.
    ("printf 'x' ; exit 2", "cat >/dev/null; exit 1", "exit 2 reading the source"),
    # The device's tar stops taking the archive; the source's is killed for it.
    ("head -c 50000000 /dev/zero", "exit 1", "exit 1 writing to the device"),
    ("printf 'x'", "cat >/dev/null", None),
])
def test_a_failed_stream_names_the_end_that_stopped_first(reader, writer, expected):
    assert transport._stream(["./a"], ["sh", "-c", reader], ["sh", "-c", writer], 1) == expected


def test_ctrl_c_stops_both_ends_of_a_stream(monkeypatch):
    """A stream whose source has gone quiet, interrupted as the terminal does it."""
    started = []
    monkeypatch.setattr(transport, "start",
                        lambda *a, **k: started.append(start(*a, **k)) or started[-1])
    # A shell starts what it runs in the background with Ctrl-C ignored, the tests included.
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    timer = threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGINT))
    timer.start()
    try:
        with pytest.raises(KeyboardInterrupt):
            transport._stream(["./a"], ["sleep", "20"], ["sh", "-c", "exec cat >/dev/null"], 1)
    finally:
        timer.cancel()
        signal.signal(signal.SIGINT, before)
    assert len(started) == 2
    assert [process.wait(timeout=5) for process in started] == [-signal.SIGKILL] * 2
