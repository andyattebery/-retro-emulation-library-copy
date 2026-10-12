"""The rsync layer: the command that is printed is the command that runs, its flags in each mode,
where the host goes, what a failed transfer leaves behind, and the read-only delete listing."""

import io
import shlex
import subprocess
import sys

import pytest

from library.programs import SSH_OPTIONS
from library.transport import Place, Rsync, source_place

# A path of the shape every directory on this NAS has: spaces, a dash, and parentheses.
AWKWARD = "/mnt/storage/Games/ROMs/Curated/Nintendo - GameCube (Retro ROMs Best Set)/"


def test_with_verbose_the_printed_line_parses_back_to_the_executed_argv(capsys):
    """The invariant, and the whole point of building the command once: a printed f-string once
    named four flags while the run passed six, so pasting the line shown gave another transfer."""
    rsync = Rsync("nas", dry_run=True, verbose=True)
    rsync.copy(AWKWARD, "/CARD/ROMs/gc")
    assert shlex.split(capsys.readouterr().out.strip()) == rsync.command(AWKWARD, "/CARD/ROMs/gc")


def test_the_command_is_printed_before_it_runs(monkeypatch):
    """rsync inherits this process's stdout and writes to the descriptor directly, while `print`
    goes through a buffer that is block-buffered whenever output is piped. So the line must have
    reached the bytes underneath stdout by the time rsync starts."""
    underneath = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(underneath, encoding="utf-8"))
    seen_by_rsync = []

    def run(command, *a, **k):
        seen_by_rsync.append(underneath.getvalue())
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(subprocess, "run", run)
    Rsync("nas", verbose=True).copy(AWKWARD, "/CARD/ROMs/gc")
    assert len(seen_by_rsync) == 1
    assert seen_by_rsync[0].startswith(b"rsync ")


def test_without_verbose_nothing_is_printed(monkeypatch, capsys):
    monkeypatch.setattr(subprocess, "run", lambda c, *a, **k: subprocess.CompletedProcess(c, 0))
    Rsync("nas").copy(AWKWARD, "/CARD/ROMs/gc")
    assert capsys.readouterr().out == ""


def test_dry_run_executes_nothing(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("--dry-run executed rsync"))
    Rsync("nas", dry_run=True, verbose=True).copy(AWKWARD, "/CARD/ROMs/gc")


@pytest.mark.parametrize("flags, has, lacks", [
    ({}, ["--info=progress2"], ["-v", "--progress", "--dry-run"]),
    ({"verbose": True}, ["-v", "--progress"], ["--info=progress2", "--dry-run"]),
    ({"rsync_dry_run": True}, ["--dry-run", "-v"], ["--info=progress2"]),
])
def test_rsync_s_output_flags_follow_the_mode(flags, has, lacks):
    """One progress line per transfer by default; the file list with --verbose; rsync's own
    --dry-run lists what would move, long-spelled so the printed line says what it does."""
    command = Rsync("nas", **flags).command(AWKWARD, "/x")
    assert command[:5] == ["rsync", "-a", "--partial", "--mkpath", "--size-only"]
    for flag in has:
        assert flag in command
    for flag in lacks:
        assert flag not in command


def test_a_host_brings_the_shared_ssh_connection():
    """Every rsync of a run reuses one ssh connection rather than handshaking for each."""
    command = Rsync("nas").command(AWKWARD, "/x")
    assert command[command.index("-e") + 1] == shlex.join(["ssh", *SSH_OPTIONS])
    assert "-e" not in Rsync(None).command("/roms/x/", "/x")


def test_the_source_is_on_the_host_unless_the_destination_is_remote():
    """rsync cannot copy between two remote hosts: a remote destination means copy-library is
    running on the NAS, where the source paths are local."""
    assert source_place("/CARD", "nas") == Place("nas")
    assert source_place("deck:/sdcard", "nas") == Place(None)
    assert Rsync("nas").command("/roms/x/", "/CARD/x")[-2] == "nas:/roms/x/"
    assert Rsync(None).command("/roms/x/", "deck:/sdcard/x")[-2] == "/roms/x/"


def test_a_failed_transfer_is_recorded_and_the_next_still_runs(monkeypatch):
    codes = iter([23, 0])
    monkeypatch.setattr(subprocess, "run",
                        lambda command, *a, **k: subprocess.CompletedProcess(command, next(codes)))
    rsync = Rsync("nas")
    rsync.copy("/roms/a/", "/CARD/a")
    rsync.copy("/roms/b/", "/CARD/b")
    assert rsync.ran == 2 and rsync.failed == [("/CARD/a", 23)]


# --- the delete listing --------------------------------------------------------------------


def test_the_delete_listing_can_only_ever_be_a_dry_run(monkeypatch):
    """It is the one rsync with --delete in this repo: it lists, and must never remove."""
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: seen.append(command)
                        or subprocess.CompletedProcess(command, 0, "", ""))
    Rsync("nas").deletions("/roms/x/", "/CARD/x")
    assert "--delete" in seen[0] and "--dry-run" in seen[0]
    assert seen[0][-2:] == ["nas:/roms/x/", "/CARD/x/"]


def test_the_delete_listing_reports_files_not_directories(monkeypatch):
    listing = ("*deleting   old/game (USA).zip\n*deleting   old/\n"
               ">f+++++++++ new.zip\n*deleting   other.chd\n")
    monkeypatch.setattr(subprocess, "run",
                        lambda command, *a, **k: subprocess.CompletedProcess(command, 0, listing, ""))
    assert Rsync("nas").deletions("/roms/x/", "/CARD/x") == ["old/game (USA).zip", "other.chd"]
