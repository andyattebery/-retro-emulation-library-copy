"""How files move and where they are: rsync for copying, and `Place` for asking a machine -- this
one, or one over ssh -- what exists, how big it is and what is free.

The one place that knows how a copy happens, and so where copying to a device over the network or
over adb would go.

Where the source is: the NAS's paths are given to rsync as `host:path`, unless the destination is
itself remote (`host:path`). Then copy-library is running on the NAS and the paths are local,
because rsync cannot copy between two remote hosts.
"""

import os
import shlex
import shutil
from dataclasses import dataclass

from library.errors import LibraryError
from library.exclusions import find_args, rsync_args
from library.programs import SSH_OPTIONS, run, ssh


class TransportError(LibraryError):
    """A machine copy-library needs to ask could not be reached."""


class DestinationError(LibraryError):
    """A destination that is not there: most often a card that is not mounted."""


def is_remote(path: str) -> bool:
    """Whether a path names a host, read as a colon anywhere in it. Stricter than rsync, which
    only reads a colon before the first slash that way, so a local path holding a colon is
    taken for a remote one."""
    return ":" in path


def split_remote(path: str) -> tuple[str | None, str]:
    """(`host`, `path`) for `host:path`; (None, `path`) for a local one."""
    if not is_remote(path):
        return None, path
    host, _, rest = path.partition(":")
    return host, rest


def source_place(destination: str, source_host: str) -> "Place":
    """Where the source paths are: on `source_host`, or here when the destination is remote --
    rsync cannot copy between two remote hosts, so copy-library is then running on the NAS."""
    return Place(None if is_remote(destination) else source_host)


@dataclass(frozen=True)
class Measure:
    """What a directory holds: the files a copy would send, and its size on disk."""

    files: int
    bytes: int


@dataclass(frozen=True)
class Place:
    """This machine (`host` None) or one reached over the run's shared ssh connection."""

    host: str | None

    @property
    def label(self) -> str:
        return self.host or "here"

    def run_script(self, script: str):
        """A bash script run here or on the host, its output captured. A host that cannot be
        reached is a TransportError rather than an empty answer."""
        command = ["bash", "-s"] if self.host is None else ssh(self.host) + ["bash -s"]
        result = run(command, input=script, capture_output=True, text=True)
        if result.returncode != 0 and not result.stdout:
            raise TransportError(f"could not read {self.label}: "
                                 f"{result.stderr.strip() or f'exit {result.returncode}'}")
        return result

    def measure(self, paths: list[str]) -> dict[str, Measure | None]:
        """Each path's file count and size, from one `find` and one `du` each, in one round trip;
        None for a path that does not exist. Files are counted as `check` counts them."""
        listing = "\n".join(dict.fromkeys(paths))
        script = (
            "while IFS= read -r p; do\n"
            '  if [ -e "$p" ]; then\n'
            f'    n=$(find "$p" {find_args()} 2>/dev/null | wc -l | tr -d \' \')\n'
            '    k=$(du -sk "$p" 2>/dev/null | cut -f1)\n'
            '    printf "%s\\t%s\\t%s\\n" "$n" "${k:-0}" "$p"\n'
            "  fi\n"
            f"done <<'PATHS'\n{listing}\nPATHS\n"
        )
        found: dict[str, Measure | None] = {path: None for path in paths}
        for line in self.run_script(script).stdout.splitlines():
            files, _, rest = line.partition("\t")
            kilobytes, _, path = rest.partition("\t")
            found[path] = Measure(int(files), int(kilobytes) * 1024)
        return found

    def is_dir(self, path: str) -> bool:
        if self.host is None:
            return os.path.isdir(path)
        return self.run_script(f"[ -d {shlex.quote(path)} ] && echo yes || true").stdout.strip() \
            == "yes"

    def free_bytes(self, path: str) -> int:
        """Space available to a non-root user on the filesystem holding `path`."""
        if self.host is None:
            return shutil.disk_usage(path).free
        lines = self.run_script(f"df -Pk {shlex.quote(path)}").stdout.splitlines()
        return int(lines[-1].split()[3]) * 1024


class Rsync:
    """Copies directories with rsync, keeping count of what ran and what failed."""

    def __init__(self, source_host: str | None, dry_run: bool = False,
                 rsync_dry_run: bool = False, verbose: bool = False):
        # None when the source paths are local.
        self._source_host = source_host
        # Two different questions. `dry_run` runs nothing, so it answers "which directories would
        # this touch" offline. `rsync_dry_run` runs rsync with its own `--dry-run`, so rsync
        # connects and answers "which files would actually move".
        self._dry_run = dry_run
        self._rsync_dry_run = rsync_dry_run
        self._verbose = verbose
        # Every rsync that ran, and the destination and exit code of each that failed. A failure
        # does not stop the run -- one missing source should not cost every other system -- so
        # the caller reports them once the copying is done.
        self.ran = 0
        self.failed: list[tuple[str, int]] = []

    def _base(self, source: str, destination: str) -> tuple[list[str], str]:
        command = ["rsync", "-a", "--partial", "--mkpath", "--size-only"]
        if self._source_host or is_remote(destination):
            command += ["-e", shlex.join(["ssh", *SSH_OPTIONS])]
        if self._source_host:
            source = f"{self._source_host}:{source}"
        return command, source

    def command(self, source: str, destination: str) -> list[str]:
        """The exact argv for one copy from a source path. What is printed and what is run are
        this one list, and `tests/test_transport.py` asserts the printed line parses back to it."""
        command, source = self._base(source, destination)
        if self._rsync_dry_run:
            # rsync's own, spelled long so the printed line says what it does; -v lists the files.
            command += ["--dry-run", "-v"]
        elif self._verbose:
            command += ["-v", "--progress"]
        else:
            command += ["--info=progress2"]
        return command + rsync_args() + [source, destination]

    def copy(self, source: str, destination: str) -> None:
        """Run the command unless this is a dry run; with `verbose`, print it first."""
        command = self.command(source, destination)
        if self._verbose:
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

    def deletions(self, source: str, destination: str) -> list[str]:
        """The files a `--delete` would remove from `destination` -- what it holds that `source`
        does not -- as paths relative to it. Read-only on both sides: the listing is built here
        and nowhere else, always with `--dry-run`."""
        command, source = self._base(source, destination)
        command += ["--dry-run", "--delete", "--itemize-changes"]
        result = run(command + rsync_args() + [source, destination.rstrip("/") + "/"],
                     capture_output=True, text=True)
        if result.returncode != 0:
            raise TransportError(f"could not list {destination} against {source}: "
                                 f"{result.stderr.strip() or f'exit {result.returncode}'}")
        return [line[len("*deleting"):].strip() for line in result.stdout.splitlines()
                if line.startswith("*deleting") and not line.endswith("/")]
