"""Running another program: rsync, ssh, bash, diskutil, adb, tar."""

import re
import shlex
import subprocess
from contextlib import contextmanager

from library.errors import LibraryError


class ProgramError(LibraryError):
    """A program copy-library runs is not installed, cannot be executed, or is too old."""


# One master connection per host, shared by every ssh a run starts -- rsync's included, through
# `-e` -- so a run of 59 transfers makes one handshake, not 59. It lingers a minute after the last
# use and then closes itself.
SSH_OPTIONS = ("-o", "ControlMaster=auto", "-o", "ControlPath=/tmp/copy-library-%C",
               "-o", "ControlPersist=60")

# `--info=progress2` arrived in rsync 3.1.0. Only the machine that starts rsync needs it; the far
# end runs `rsync --server` and needs only to be an rsync.
MINIMUM_RSYNC = (3, 1, 0)

# How long, in seconds, a program that has the terminal gets to end after Ctrl-C.
STOPPING = 10


def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    """`subprocess.run`, with a program that is missing, not executable or past its `timeout`
    named rather than raised as a traceback. The caller reads the exit status."""
    with _named(command):
        return subprocess.run(command, check=False, **kwargs)


def run_to_its_end(command: list[str]) -> int:
    """A program that has the terminal: its exit code. On Ctrl-C it is given time to end itself --
    the terminal sends it the Ctrl-C too -- before this process stops: `subprocess.run` kills it
    after a quarter of a second, and an rsync killed while a slow card is still writing leaves its
    temporary file there."""
    process = start(command)
    try:
        return process.wait()
    except KeyboardInterrupt:
        try:
            process.wait(timeout=STOPPING)
        except subprocess.TimeoutExpired:
            process.terminate()
        raise


def start(command: list[str], **kwargs) -> subprocess.Popen:
    """`subprocess.Popen`, with a program that is missing or not executable named as `run` names
    it."""
    with _named(command):
        return subprocess.Popen(command, **kwargs)


@contextmanager
def _named(command: list[str]):
    try:
        yield
    except FileNotFoundError as error:
        raise ProgramError(
            f"`{error.filename or command[0]}` is not installed, or not on PATH.") from None
    except PermissionError as error:
        raise ProgramError(
            f"`{error.filename or command[0]}` is on PATH but cannot be executed.") from None
    except subprocess.TimeoutExpired as error:
        raise ProgramError(
            f"`{shlex.join(command[:3])} ...` did not finish in {error.timeout:.0f}s.") from None


def ssh(host: str, tty: bool = False, agent: bool = False) -> list[str]:
    """The ssh command line for `host`, sharing the run's connection. `tty` gives a password
    question from a further ssh on that host a terminal to ask on; `agent` forwards this
    computer's ssh agent, so its key works one hop further."""
    return ["ssh", *(["-t"] if tty else []), *(["-A"] if agent else []), *SSH_OPTIONS, host]


def rsync_too_old(version_output: str, where: str) -> str | None:
    """Why the rsync that printed `version_output` cannot start a copy, or None if it can.

    macOS's own `/usr/bin/rsync` is openrsync, which reports itself as "rsync version 2.6.9
    compatible".
    """
    match = re.search(r"version (\d+)\.(\d+)\.(\d+)", version_output)
    found = tuple(int(part) for part in match.groups()) if match else None
    if found is not None and found >= MINIMUM_RSYNC:
        return None
    what = ("openrsync" if "openrsync" in version_output
            else f"rsync {'.'.join(map(str, found))}" if found else "no rsync it can read")
    needed = ".".join(map(str, MINIMUM_RSYNC))
    return (f"{where} has {what}; the machine that runs rsync needs rsync {needed} or later "
            f"(`brew install rsync` on a Mac, ahead of /usr/bin on PATH).")
