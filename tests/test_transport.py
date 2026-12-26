"""The rsync layer: where rsync runs for each pair of source and destination machines, the command
that is printed is the command that runs, its flags in each mode, what a failed transfer leaves
behind, the read-only delete listing, and what is required of rsync on each machine."""

import io
import shlex
import subprocess
import sys

import pytest

from library import programs, transport
from library.programs import SSH_OPTIONS, ProgramError
from library.transport import Place, Rsync

# A path of the shape every directory on the owner's source has: spaces, a dash, parentheses.
AWKWARD = "/srv/games/ROMs/Nintendo - GameCube (Best Set)/"
SSH = shlex.join(["ssh", *SSH_OPTIONS])


# --- where rsync runs ------------------------------------------------------------------------


def test_both_here_is_a_plain_local_rsync():
    command = Rsync(None, None).command("/src/", "/dst")
    assert command[0] == "rsync" and "-e" not in command
    assert command[-2:] == ["/src/", "/dst"]


def test_sources_on_a_host_are_pulled_from_it_here():
    command = Rsync("nas", None).command("/src/", "/dst")
    assert command[0] == "rsync" and command[command.index("-e") + 1] == SSH
    assert command[-2:] == ["nas:/src/", "/dst"]


def test_a_device_is_pushed_to_from_here():
    command = Rsync(None, "deck").command("/src/", "/dst")
    assert command[0] == "rsync" and command[command.index("-e") + 1] == SSH
    assert command[-2:] == ["/src/", "deck:/dst"]


def test_sources_and_device_on_the_same_host_copy_there():
    command = Rsync("nas", "nas").command("/src/", "/dst")
    assert command[:2] == ["ssh", "-t"] and command[-2] == "nas"
    inner = shlex.split(command[-1])
    assert inner[0] == "rsync" and "-e" not in inner and inner[-2:] == ["/src/", "/dst"]


def test_sources_on_a_host_and_a_device_elsewhere_copy_from_the_source_host():
    """rsync connects two machines, one of them the one it runs on: here it runs on the source
    host. -t lets the device's password question reach the terminal; -A forwards an ssh agent so a
    key on this computer works for the device too."""
    command = Rsync("nas", "deck").command("/src/", "/dst")
    assert command[:3] == ["ssh", "-t", "-A"] and command[-2] == "nas"
    inner = shlex.split(command[-1])
    assert inner[0] == "rsync" and inner[inner.index("-e") + 1] == SSH
    assert inner[-2:] == ["/src/", "deck:/dst"]


# --- what is printed, and how it runs ---------------------------------------------------------


@pytest.mark.parametrize("source_host, device", [(None, None), ("nas", None), ("nas", "deck")])
def test_with_verbose_the_printed_line_parses_back_to_the_executed_argv(capsys, source_host,
                                                                        device):
    """The invariant, and the whole point of building the command once: a printed f-string once
    named four flags while the run passed six, so pasting the line shown gave another transfer."""
    rsync = Rsync(source_host, device, dry_run=True, verbose=True)
    rsync.copy(AWKWARD, "/CARD/ROMs/gc")
    assert shlex.split(capsys.readouterr().out.strip()) == rsync.command(AWKWARD, "/CARD/ROMs/gc")


def test_the_command_is_printed_before_it_runs(monkeypatch):
    """rsync inherits this process's stdout and writes to the descriptor directly, while `print`
    goes through a buffer that is block-buffered whenever output is piped."""
    underneath = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(underneath, encoding="utf-8"))
    seen_by_rsync = []

    monkeypatch.setattr(transport, "run_to_its_end",
                        lambda command: seen_by_rsync.append(underneath.getvalue()) or 0)
    Rsync("nas", None, verbose=True).copy(AWKWARD, "/CARD/ROMs/gc")
    assert len(seen_by_rsync) == 1
    assert seen_by_rsync[0].startswith(b"rsync ")


def test_without_verbose_nothing_is_printed(monkeypatch, capsys):
    monkeypatch.setattr(transport, "run_to_its_end", lambda command: 0)
    Rsync("nas", None).copy(AWKWARD, "/CARD/ROMs/gc")
    assert capsys.readouterr().out == ""


def test_dry_run_executes_nothing(monkeypatch):
    monkeypatch.setattr(transport, "run_to_its_end",
                        lambda command: pytest.fail("--dry-run executed rsync"))
    Rsync("nas", None, dry_run=True, verbose=True).copy(AWKWARD, "/CARD/ROMs/gc")


@pytest.mark.parametrize("flags, has, lacks", [
    ({}, ["--info=progress2"], ["-v", "--progress", "--dry-run", "--mkpath"]),
    ({"verbose": True}, ["-v", "--progress"], ["--info=progress2", "--dry-run"]),
    ({"rsync_dry_run": True}, ["--dry-run", "-v"], ["--info=progress2"]),
])
def test_rsync_s_flags_follow_the_mode(flags, has, lacks):
    """One progress line per transfer by default; the file list with --verbose; rsync's own
    --dry-run lists what would move. No --mkpath: folders are made beforehand, so the far end
    need not understand it."""
    command = Rsync("nas", None, **flags).command(AWKWARD, "/x")
    assert command[:4] == ["rsync", "-a", "--partial", "--size-only"]
    for flag in has:
        assert flag in command
    for flag in lacks:
        assert flag not in command


def test_a_failed_transfer_is_recorded_and_the_next_still_runs(monkeypatch):
    codes = iter([23, 0])
    monkeypatch.setattr(transport, "run_to_its_end", lambda command: next(codes))
    rsync = Rsync("nas", None)
    rsync.copy("/roms/a/", "/CARD/a")
    rsync.copy("/roms/b/", "/CARD/b")
    assert rsync.ran == 2 and rsync.failed == [("/CARD/a", "exit 23")]


# --- Ctrl-C ----------------------------------------------------------------------------------


def test_an_rsync_that_was_told_to_stop_ends_the_run(monkeypatch):
    """With `ssh -t`, Ctrl-C reaches the rsync on the source host and not this process: taken for a
    failed transfer, the run would go on to the next, and need a Ctrl-C for each."""
    monkeypatch.setattr(transport, "run_to_its_end", lambda command: 20)
    rsync = Rsync("nas", "deck")
    with pytest.raises(KeyboardInterrupt):
        rsync.copy("/roms/a/", "/sd/a")
    assert rsync.failed == []


class _Interrupted:
    """A program whose first wait Ctrl-C interrupts, and that then ends, or does not in time."""

    def __init__(self, ends: bool):
        self.ends, self.waits, self.terminated = ends, [], False

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if len(self.waits) == 1:
            raise KeyboardInterrupt
        if not self.ends:
            raise subprocess.TimeoutExpired("rsync", timeout)
        return 20

    def terminate(self):
        self.terminated = True


@pytest.mark.parametrize("ends", [True, False])
def test_on_ctrl_c_a_program_gets_time_to_end_itself(monkeypatch, ends):
    """Killed at once, rsync leaves its temporary file on the card."""
    process = _Interrupted(ends)
    monkeypatch.setattr(programs, "start", lambda command: process)
    with pytest.raises(KeyboardInterrupt):
        programs.run_to_its_end(["rsync"])
    assert process.waits == [None, programs.STOPPING]
    assert process.terminated is not ends


# --- the delete listing --------------------------------------------------------------------


@pytest.mark.parametrize("source_host, device", [("nas", None), (None, "deck"), ("nas", "deck")])
def test_the_delete_listing_can_only_ever_be_a_dry_run(monkeypatch, source_host, device):
    """It is the one rsync with --delete in this repo: it lists, and must never remove. Wherever it
    runs, --dry-run is in the rsync command itself."""
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: seen.append(command)
                        or subprocess.CompletedProcess(command, 0, "", ""))
    Rsync(source_host, device).deletions("/roms/x/", "/CARD/x")
    rsync = seen[0] if seen[0][0] == "rsync" else shlex.split(seen[0][-1])
    assert "--delete" in rsync and "--dry-run" in rsync
    assert "-t" not in seen[0][:3], "its output is captured, so no terminal is asked for"


def test_the_delete_listing_reports_files_not_directories(monkeypatch):
    listing = ("*deleting   old/game (USA).zip\n*deleting   old/\n"
               ">f+++++++++ new.zip\n*deleting   other.chd\n")
    monkeypatch.setattr(subprocess, "run",
                        lambda command, *a, **k: subprocess.CompletedProcess(command, 0, listing, ""))
    assert Rsync("nas", None).deletions("/roms/x/", "/CARD/x") == ["old/game (USA).zip",
                                                                   "other.chd"]


# --- what each machine needs ------------------------------------------------------------------


@pytest.fixture
def machines(monkeypatch):
    """What `rsync --version` and `command -v rsync` answer on each machine (None: this one)."""
    answers = {None: "rsync  version 3.5.1  protocol version 33\n"}
    asked = []

    def run_script(self, script):
        asked.append((self.host, script))
        output = answers.get(self.host, "")
        if "command -v" in script:
            output = "/usr/bin/rsync\n" if output else ""
        return subprocess.CompletedProcess(["bash"], 0, output, "")
    monkeypatch.setattr(Place, "run_script", run_script)
    return answers, asked


@pytest.mark.parametrize("output, ok", [
    ("rsync  version 3.5.1  protocol version 33\n", True),
    ("rsync  version 3.1.3  protocol version 31\n", True),
    ("rsync  version 3.0.9  protocol version 30\n", False),
    ("openrsync: protocol version 29\nrsync version 2.6.9 compatible\n", False),
])
def test_the_machine_that_runs_rsync_needs_3_1(machines, output, ok):
    answers, _asked = machines
    answers[None] = output
    if ok:
        Rsync(None, None).require(contact=True)
        return
    with pytest.raises(ProgramError) as error:
        Rsync(None, None).require(contact=True)
    assert "3.1" in str(error.value) and "brew install rsync" in str(error.value)
    if "openrsync" in output:
        assert "openrsync" in str(error.value)


def test_when_rsync_runs_on_the_source_host_its_version_is_the_one_checked(machines):
    answers, _asked = machines
    answers["nas"] = "rsync  version 3.0.9  protocol version 30\n"
    answers["deck"] = "rsync  version 2.6.9  protocol version 29\n"
    with pytest.raises(ProgramError) as error:
        Rsync("nas", "deck").require(contact=True)
    assert "nas" in str(error.value)


def test_a_far_end_needs_some_rsync_but_any_version(machines):
    """It runs `rsync --server` there; ssh only carries the conversation."""
    answers, _asked = machines
    answers["deck"] = "rsync  version 2.6.9  protocol version 29\n"
    Rsync(None, "deck").require(contact=True)
    del answers["deck"]
    with pytest.raises(ProgramError) as error:
        Rsync(None, "deck").require(contact=True)
    assert "deck" in str(error.value) and "has no rsync" in str(error.value)


def test_without_contact_only_this_computer_is_asked(machines):
    _answers, asked = machines
    Rsync("nas", None).require(contact=False)
    Rsync("nas", "deck").require(contact=False)
    assert [host for host, _script in asked] == [None]
