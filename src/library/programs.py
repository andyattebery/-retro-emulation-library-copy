"""Running another program: rsync, ssh, bash."""

import subprocess

from library.errors import LibraryError


class ProgramError(LibraryError):
    """A program copy-library runs is not installed, or cannot be executed."""


def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    """`subprocess.run`, with a program that is missing or not executable named rather than
    raised as a traceback. The caller reads the exit status."""
    try:
        return subprocess.run(command, check=False, **kwargs)
    except FileNotFoundError as error:
        raise ProgramError(
            f"`{error.filename or command[0]}` is not installed, or not on PATH.") from None
    except PermissionError as error:
        raise ProgramError(
            f"`{error.filename or command[0]}` is on PATH but cannot be executed.") from None
