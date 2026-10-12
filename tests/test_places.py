"""Places: this machine or an ssh host, asked what exists, how big it is, and what is free.

The local tests run the real script with bash, du, find and df on made-up directories."""

import subprocess

import pytest

from library.programs import SSH_OPTIONS
from library.transport import Place, TransportError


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
    with pytest.raises(TransportError) as error:
        Place("nas").measure(["/roms/x"])
    assert "nas" in str(error.value) and "Connection refused" in str(error.value)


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
