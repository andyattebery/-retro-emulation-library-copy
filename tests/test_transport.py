"""The rsync layer: the command that is printed is the command that runs, where the host goes,
and what a failed transfer leaves behind."""

import io
import shlex
import subprocess
import sys

import pytest

from library.transport import Rsync

# A path of the shape every directory on this NAS has: spaces, a dash, and parentheses.
AWKWARD = "/mnt/storage/Games/ROMs/Curated/Nintendo - GameCube (Retro ROMs Best Set)/"


def test_the_printed_line_parses_back_to_the_executed_argv(capsys):
    """The invariant, and the whole point of building the command once: a printed f-string once
    named four flags while the run passed six, so pasting the line shown gave another transfer."""
    rsync = Rsync("nas", dry_run=True)
    rsync.copy(AWKWARD, "/CARD/ROMs/gc")
    assert shlex.split(capsys.readouterr().out.strip()) == rsync.command(AWKWARD, "/CARD/ROMs/gc")


def test_the_command_is_printed_before_it_runs(monkeypatch):
    """rsync inherits this process's stdout and writes to the descriptor directly, while `print`
    goes through a buffer that is block-buffered whenever output is piped. So the line must have
    reached the bytes underneath stdout by the time rsync starts. A TextIOWrapper over BytesIO
    holds unflushed text back the way a piped stdout does."""
    underneath = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(underneath, encoding="utf-8"))
    seen_by_rsync = []

    def run(command, *a, **k):
        seen_by_rsync.append(underneath.getvalue())
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(subprocess, "run", run)
    Rsync("nas").copy(AWKWARD, "/CARD/ROMs/gc")
    assert len(seen_by_rsync) == 1
    assert seen_by_rsync[0].startswith(b"rsync ")


def test_dry_run_prints_and_executes_nothing(monkeypatch, capsys):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("--dry-run executed rsync"))
    Rsync("nas", dry_run=True).copy(AWKWARD, "/CARD/ROMs/gc")
    assert capsys.readouterr().out.startswith("rsync ")


def test_rsync_dry_run_is_in_the_argv_and_so_is_printed():
    """rsync's own, which really connects. Long-spelled so the printed line says what it does."""
    assert "--dry-run" in Rsync("nas", rsync_dry_run=True).command(AWKWARD, "/x")
    assert "--dry-run" not in Rsync("nas").command(AWKWARD, "/x")


def test_the_source_is_on_the_host_unless_the_destination_is_remote():
    """rsync cannot copy between two remote hosts: a remote destination means copy-library is
    running on the NAS, where the source paths are local."""
    assert Rsync.to("/CARD", "nas").command("/roms/x/", "/CARD/x")[-2] == "nas:/roms/x/"
    assert Rsync.to("deck:/sdcard", "nas").command("/roms/x/", "deck:/sdcard/x")[-2] == "/roms/x/"


def test_a_failed_transfer_is_recorded_and_the_next_still_runs(monkeypatch):
    codes = iter([23, 0])
    monkeypatch.setattr(subprocess, "run",
                        lambda command, *a, **k: subprocess.CompletedProcess(command, next(codes)))
    rsync = Rsync("nas")
    rsync.copy("/roms/a/", "/CARD/a")
    rsync.copy("/roms/b/", "/CARD/b")
    assert rsync.ran == 2 and rsync.failed == [("/CARD/a", 23)]
