"""Places: this machine or an ssh host, asked what exists, how big it is, and what is free.

The local tests run the real script with bash, du, find and df on made-up directories."""

import subprocess

import pytest

from library.programs import SSH_OPTIONS
from library.transport import Place, TransportError, UnreachableError


def test_measure_reports_bytes_and_counts_what_a_copy_would_send(tmp_path):
    """Files under an excluded name are not counted, as `check` counts: a directory holding only
    those reads as empty."""
    full = tmp_path / "full"
    full.mkdir()
    (full / "game.zip").write_bytes(b"x" * 5000)
    junk = tmp_path / "junk"
    (junk / "__MACOSX").mkdir(parents=True)
    (junk / "__MACOSX" / "a").write_text("x")
    (junk / ".DS_Store").write_text("x")
    measured = Place(None).measure([str(full), str(junk), str(tmp_path / "absent")])
    assert measured[str(full)].files == 1 and measured[str(full)].bytes >= 5000
    assert measured[str(junk)].files == 0
    assert measured[str(tmp_path / "absent")] is None


def test_a_path_with_a_quote_and_spaces_is_measured(tmp_path):
    odd = tmp_path / "Sega CD (Director's Cut)"
    odd.mkdir()
    (odd / "a").write_text("x")
    assert Place(None).measure([str(odd)])[str(odd)].files == 1


def test_is_dir_and_free_bytes_here(tmp_path):
    assert Place(None).is_dir(str(tmp_path))
    assert not Place(None).is_dir(str(tmp_path / "absent"))
    assert Place(None).free_bytes(str(tmp_path)) > 0


def test_a_remote_place_runs_its_script_over_the_shared_ssh_connection(monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: seen.append((command, k))
                        or subprocess.CompletedProcess(command, 0, "1\t4\t/roms/x\n", ""))
    measured = Place("nas").measure(["/roms/x"])
    command, kwargs = seen[0]
    assert command == ["ssh", *SSH_OPTIONS, "nas", "bash -s"]
    assert "/roms/x" in kwargs["input"]
    assert measured["/roms/x"].bytes == 4 * 1024


def test_an_unreachable_host_is_a_message(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: subprocess.CompletedProcess(
        command, 255, "", "ssh: connect to host nas port 22: Connection refused"))
    with pytest.raises(UnreachableError) as error:
        Place("nas").measure(["/roms/x"])
    assert "nas" in str(error.value) and "Connection refused" in str(error.value)


@pytest.mark.parametrize("host, code, lost", [("nas", 255, True), ("nas", 2, False),
                                              (None, 255, False)])
def test_ssh_s_own_exit_code_tells_a_lost_host_from_a_script_that_failed(monkeypatch, host, code,
                                                                         lost):
    """Whatever had already been said: half an answer read as a whole one would report the rest
    of the sources missing. This computer is never unreachable."""
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: subprocess.CompletedProcess(
        command, code, "1\t4\t/roms/x\n" if lost else "", "it broke"))
    with pytest.raises(TransportError) as error:
        Place(host).measure(["/roms/x", "/roms/y"])
    assert isinstance(error.value, UnreachableError) is lost


def test_a_name_that_is_not_utf_8_is_a_message_naming_it():
    """It was a traceback, and from any folder a report lists."""
    with pytest.raises(TransportError) as error:
        Place(None).run_script("printf ': /roms\\n  3 ./a\\n  7 ./Pok\\351mon.gb\\n  9 ./b\\n'\n")
    assert str(error.value).endswith(r"not UTF-8 text: 7 ./Pok\xe9mon.gb")


def test_make_dirs_here_makes_every_folder_once(tmp_path):
    """Folders are made before copying, so the far end's rsync need not understand --mkpath."""
    wanted = [str(tmp_path / "ROMs" / "snes"), str(tmp_path / "ROMs" / "snes"),
              str(tmp_path / "Sega CD (Director's Cut)" / "media")]
    Place(None).make_dirs(wanted)
    assert all((tmp_path / path).is_dir() for path in wanted)


def test_make_dirs_on_a_device_is_one_mkdir_over_the_shared_connection(monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: seen.append((command, k))
                        or subprocess.CompletedProcess(command, 0, "", ""))
    Place("deck").make_dirs(["/sd/ROMs/snes", "/sd/ROMs/a b"])
    command, kwargs = seen[0]
    assert len(seen) == 1 and command == ["ssh", *SSH_OPTIONS, "deck", "bash -s"]
    assert kwargs["input"].strip() == "mkdir -p -- /sd/ROMs/snes '/sd/ROMs/a b'"


# --- what a copy lists ------------------------------------------------------------------------


def test_files_lists_what_a_copy_would_send_with_sizes(tmp_path):
    """Named relative to the directory, as tar's -C reads them; excluded names pruned, as rsync's
    --exclude drops them; quotes and spaces kept; and a file named `total` is not wc's total."""
    root = tmp_path / "Sega CD (Director's Cut)"
    (root / "sub dir").mkdir(parents=True)
    (root / "a game.chd").write_bytes(b"x" * 3000)
    (root / "total").write_bytes(b"x" * 5)
    (root / "sub dir" / "inner.bin").write_bytes(b"x" * 7)
    (root / ".DS_Store").write_text("x")
    (root / "__MACOSX").mkdir()
    (root / "__MACOSX" / "a").write_text("x")
    assert Place(None).files(str(root)) == {"./a game.chd": 3000, "./total": 5,
                                            "./sub dir/inner.bin": 7}


def test_files_of_one_file_is_that_file(tmp_path):
    """wc prints no total line for a single file, so there is none to drop."""
    (tmp_path / "only.bin").write_bytes(b"x" * 5)
    assert Place(None).files(str(tmp_path)) == {"./only.bin": 5}


def test_a_listing_opens_no_file(tmp_path):
    """One nobody may read is listed all the same. Opening a hundred thousand files, and reading the
    end of many, took a report minutes."""
    (tmp_path / "shut.bin").write_bytes(b"x" * 8192)
    (tmp_path / "shut.bin").chmod(0)
    assert Place(None).files(str(tmp_path)) == {"./shut.bin": 8192}


# Each answers its own option and formats and no other, as that `stat` does.
SAYS_SIZES = 'shift 2; for f; do echo "$(($(wc -c < "$f"))) $f"; done'
STATS = {"GNU, toybox, BusyBox": f'case "$1 $2" in "-c %s") ;; "-c %s %n") {SAYS_SIZES} ;; '
                                 '*) exit 1 ;; esac',
         "BSD, macOS": f'case "$1 $2" in "-f %z") ;; "-f %z %N") {SAYS_SIZES} ;; *) exit 1 ;; esac',
         "neither": "exit 1"}


@pytest.mark.parametrize("kind", STATS)
def test_a_listing_is_the_same_whichever_stat_the_machine_has(tmp_path, monkeypatch, kind):
    """Its options differ from one system to the next; a machine whose `stat` takes neither form
    still has `wc`."""
    tools, folder = tmp_path / "bin", tmp_path / "Director's Cut"
    tools.mkdir()
    folder.mkdir()
    (tools / "stat").write_text(f"#!/bin/sh\n{STATS[kind]}\n")
    (tools / "stat").chmod(0o755)
    (folder / "a game.chd").write_bytes(b"x" * 3000)
    (folder / "total").write_bytes(b"x" * 5)
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    assert Place(None).files(str(folder)) == {"./a game.chd": 3000, "./total": 5}


def test_files_of_a_folder_that_is_not_there_is_empty(tmp_path):
    """A folder a copy has yet to make holds nothing; it is not an error."""
    assert Place(None).files(str(tmp_path / "absent")) == {}


def test_several_directories_are_listed_in_one_round_trip(tmp_path, monkeypatch):
    """None for one that is not there, which `files` calls empty; an empty one is empty."""
    for name in ("one", "Director's Cut", "empty"):
        (tmp_path / name).mkdir()
    (tmp_path / "one" / "a.bin").write_bytes(b"x" * 5)
    (tmp_path / "Director's Cut" / "a.bin").write_bytes(b"x" * 7)
    (tmp_path / "Director's Cut" / "b.bin").write_bytes(b"x" * 9)
    asked = []
    real = Place.run_script
    monkeypatch.setattr(Place, "run_script", lambda self, script: asked.append(script)
                        or real(self, script))
    paths = [f"{tmp_path}/{name}/" for name in ("one", "absent", "Director's Cut", "empty")]
    assert Place(None).listings(paths) == {
        paths[0]: {"./a.bin": 5}, paths[1]: None, paths[2]: {"./a.bin": 7, "./b.bin": 9},
        paths[3]: {}}
    assert len(asked) == 1
    # No here-document: where a shell cannot store one, every directory would read as not there.
    assert "<<" not in asked[0]
    assert Place(None).listings([]) == {}


def test_a_listing_that_fails_part_way_is_a_message_not_a_short_answer(monkeypatch):
    """A file missing from it would go unsent, or be reported as a leftover. It names the
    directory that could not be listed, not the first one asked about."""
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: subprocess.CompletedProcess(
        command, 1, ": /roms/w\n      3 ./a\n: /roms/x\n      3 ./a\n",
        "find: ./b: Permission denied"))
    with pytest.raises(TransportError) as error:
        Place("nas").listings(["/roms/w", "/roms/x", "/roms/y"])
    assert "/roms/x" in str(error.value) and "Permission denied" in str(error.value)
    assert not isinstance(error.value, UnreachableError)


def test_a_directory_that_cannot_be_read_stops_a_real_listing(tmp_path):
    shut = tmp_path / "shut" / "inner"
    shut.mkdir(parents=True)
    shut.chmod(0)
    try:
        with pytest.raises(TransportError) as error:
            Place(None).listings([str(tmp_path / "shut")])
    finally:
        shut.chmod(0o700)
    assert f"could not list {tmp_path}/shut" in str(error.value)
