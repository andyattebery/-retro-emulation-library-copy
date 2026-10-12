"""How files move: one rsync command per directory, printed before it runs.

The one place that knows how a copy happens, and so where copying to a device over the network or
over adb would go.

Where the source is: the NAS's paths are given to rsync as `host:path`, unless the destination is
itself remote (`host:path`). Then copy-library is running on the NAS and the paths are local,
because rsync cannot copy between two remote hosts.
"""

import shlex

from library.exclusions import rsync_args
from library.programs import run


def is_remote(path: str) -> bool:
    """Whether a path names a host, read as a colon anywhere in it. Stricter than rsync, which
    only reads a colon before the first slash that way, so a local path holding a colon is
    taken for a remote one."""
    return ":" in path


class Rsync:
    """Copies directories with rsync, keeping count of what ran and what failed."""

    def __init__(self, source_host: str | None, dry_run: bool = False,
                 rsync_dry_run: bool = False):
        # None when the source paths are local.
        self._source_host = source_host
        # Two different questions. `dry_run` prints the command and runs nothing, so it answers
        # "which directories would this touch" offline. `rsync_dry_run` runs rsync with its own
        # `--dry-run`, so rsync connects and answers "which files would actually move".
        self._dry_run = dry_run
        self._rsync_dry_run = rsync_dry_run
        # Every rsync that ran, and the destination and exit code of each that failed. A failure
        # does not stop the run -- one missing source should not cost every other system -- so
        # the caller reports them once the copying is done.
        self.ran = 0
        self.failed: list[tuple[str, int]] = []

    @classmethod
    def to(cls, destination: str, source_host: str, **flags) -> "Rsync":
        """An Rsync for copying from `source_host` to `destination`, a local or remote root."""
        return cls(None if is_remote(destination) else source_host, **flags)

    def command(self, source: str, destination: str) -> list[str]:
        """The exact argv for one copy from a NAS path. What is printed and what is run are this
        one list, and `tests/test_transport.py` asserts the printed line parses back to it."""
        if self._source_host:
            source = f"{self._source_host}:{source}"
        command = ["rsync", "-avP", "--mkpath", "--size-only"]
        if self._rsync_dry_run:
            # rsync's own, spelled long so the printed line says what it does.
            command.append("--dry-run")
        return command + rsync_args() + [source, destination]

    def copy(self, source: str, destination: str) -> None:
        """Print the command, then run that same command unless this is a dry run."""
        command = self.command(source, destination)
        # Flushed, or the line is attributed to the wrong transfer. rsync inherits this
        # process's stdout and writes to the file descriptor directly, while `print` goes
        # through Python's buffer -- which is block-buffered whenever output is piped or
        # redirected, exactly how anyone captures a long copy.
        print(shlex.join(command), flush=True)
        if self._dry_run:
            return
        self.ran += 1
        result = run(command)
        if result.returncode != 0:
            self.failed.append((destination, result.returncode))
