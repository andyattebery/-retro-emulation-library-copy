"""How files move and where they are: rsync for copying, and `Place` for asking a machine -- this
one, or one over ssh -- what exists, how big it is and what is free.

The one place that knows how a copy happens, and so where copying over adb would go.

Where the files are is said, never inferred: the sources are on `source_host` (from
source_config.yaml) or this computer, and the destination on `--device` or this computer. rsync
connects two machines, one of them the one it runs on, so it runs here unless both are elsewhere,
and then on the source host.
"""

import os
import shlex
import shutil
from dataclasses import dataclass

from library.errors import LibraryError
from library.exclusions import find_args, rsync_args
from library.programs import SSH_OPTIONS, ProgramError, rsync_too_old, run, ssh


class TransportError(LibraryError):
    """A machine copy-library needs to ask could not be reached."""


class DestinationError(LibraryError):
    """A destination that is not there: most often a card that is not mounted."""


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

    def make_dirs(self, paths: list[str]) -> None:
        """Every folder in `paths`, with its parents, in one go. Made here rather than with rsync's
        `--mkpath`, which the far end's rsync would have to understand."""
        unique = list(dict.fromkeys(path.rstrip("/") for path in paths))
        if self.host is None:
            for path in unique:
                os.makedirs(path, exist_ok=True)
            return
        self.run_script(f"mkdir -p -- {' '.join(shlex.quote(path) for path in unique)}\n")


class Rsync:
    """Copies directories with rsync between the source machine and the destination's, keeping
    count of what ran and what failed."""

    def __init__(self, source_host: str | None, device: str | None, dry_run: bool = False,
                 rsync_dry_run: bool = False, verbose: bool = False):
        # Each None for this computer.
        self._source_host = source_host
        self._device = device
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

    @property
    def runs_on(self) -> str | None:
        """Where rsync runs: here, unless the sources and the destination are both elsewhere."""
        return self._source_host if self._source_host and self._device else None

    def _command(self, mode_args: list[str], source: str, destination: str,
                 tty: bool) -> list[str]:
        """rsync with these arguments, its ends addressed from wherever it runs, wrapped in ssh
        when it runs on the source host."""
        command = ["rsync", "-a", "--partial", "--size-only"]
        remote_end = (self._device if self.runs_on else self._source_host or self._device)
        if remote_end and remote_end != self.runs_on:
            command += ["-e", shlex.join(["ssh", *SSH_OPTIONS])]
        if self._source_host and not self.runs_on:
            source = f"{self._source_host}:{source}"
        if self._device and self._device != self.runs_on:
            destination = f"{self._device}:{destination}"
        command += mode_args + rsync_args() + [source, destination]
        if not self.runs_on:
            return command
        hop = self._device != self.runs_on
        return ssh(self.runs_on, tty=tty, agent=hop) + [shlex.join(command)]

    def command(self, source: str, destination: str) -> list[str]:
        """The exact argv for one copy. What is printed and what is run are this one list, and
        `tests/test_transport.py` asserts the printed line parses back to it."""
        if self._rsync_dry_run:
            # rsync's own, spelled long so the printed line says what it does; -v lists the files.
            output = ["--dry-run", "-v"]
        elif self._verbose:
            output = ["-v", "--progress"]
        else:
            output = ["--info=progress2"]
        return self._command(output, source, destination, tty=True)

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
        and nowhere else, always with `--dry-run`. Its output is captured, so it asks for no
        terminal: run on the source host, that host must reach the device without a password."""
        command = self._command(["--dry-run", "--delete", "--itemize-changes"], source,
                                destination.rstrip("/") + "/", tty=False)
        result = run(command, capture_output=True, text=True)
        if result.returncode != 0:
            raise TransportError(f"could not list {destination} against {source}: "
                                 f"{result.stderr.strip() or f'exit {result.returncode}'}")
        return [line[len("*deleting"):].strip() for line in result.stdout.splitlines()
                if line.startswith("*deleting") and not line.endswith("/")]

    def require(self, contact: bool) -> None:
        """Refuse before anything runs if an rsync is missing or too old: the machine that runs it
        needs 3.1 or later, each far end needs some rsync (it runs `rsync --server` there; ssh
        only carries the conversation). Without `contact`, only this computer is asked, and only
        when it is the one that runs rsync."""
        runner = Place(self.runs_on)
        if runner.host is None or contact:
            output = runner.run_script("rsync --version 2>/dev/null || true\n").stdout
            where = (f"`{runner.host}`" if runner.host
                     else f"this computer (`{shutil.which('rsync') or 'rsync'}`)")
            problem = rsync_too_old(output, where)
            if problem:
                raise ProgramError(problem)
        if not contact:
            return
        for far_end in dict.fromkeys(h for h in (self._source_host, self._device)
                                     if h and h != runner.host):
            if not Place(far_end).run_script("command -v rsync || true\n").stdout.strip():
                raise ProgramError(f"`{far_end}` has no rsync; copying to or from it needs one "
                                   "(any version).")
