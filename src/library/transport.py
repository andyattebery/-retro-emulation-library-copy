"""How files move and where they are: rsync for copying, and `Place` for asking a machine -- this
one, or one over ssh -- what exists, how big it is and what is free; and, for an Android device
over adb, `AdbPlace` and `AdbCopy`.

The one place that knows how a copy happens.

Where the files are is said, never inferred: the sources are on `source_host` (from
source_config.yaml) or this computer, and the destination on `--device`, on the device adb reaches
with `--adb`, or on this computer. rsync connects two machines, one of them the one it runs on, so
it runs here unless both are elsewhere, and then on the source host. Over adb there is no rsync:
each transfer streams a tar archive from the source machine through this computer into the
device's tar.
"""

import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

from library.errors import LibraryError
from library.exclusions import dropping, dropping_args, find_args, rsync_args
from library.programs import (SSH_OPTIONS, ProgramError, rsync_too_old, run, run_to_its_end, ssh,
                              start)
from library.units import human


class TransportError(LibraryError):
    """A machine copy-library asked did not give an answer it can use."""


class UnreachableError(TransportError):
    """A machine copy-library needs to ask could not be reached, or was lost part-way: the same run
    can work once it is back."""


class DestinationError(LibraryError):
    """A destination that is not there: most often a card that is not mounted."""


@dataclass(frozen=True)
class Measure:
    """What a directory holds: the files a copy would send, and its size on disk."""

    files: int
    bytes: int


class _Scripted:
    """What a run asks of a machine, each question one script its shell runs: `Place` here or
    over ssh, `AdbPlace` through adb. Each says what runs a script there, and what it is called."""

    # Sets the command that prints each file's size and name: `stat`, which does not open the file.
    # GNU's, toybox's and BusyBox's take `-c`, BSD's and macOS's `-f`. Where it takes neither, `wc
    # -c`, which opens every file, and in GNU's case reads the end of each whose size is a whole
    # number of pages.
    SIZES = ("if stat -c %s / >/dev/null 2>&1; then set -- stat -c '%s %n'\n"
             "elif stat -f %z / >/dev/null 2>&1; then set -- stat -f '%z %N'\n"
             "else set -- wc -c; fi\n")
    # The last line of an answer that has to be whole. Without it the script stopped short, whatever
    # the exit code: an `adb shell` whose device goes away part-way is not relied on to say so.
    END = "end of answer"
    label: str

    def _shell(self) -> list[str]:
        """The command that runs, on this machine, the script it is given on its stdin."""
        raise NotImplementedError

    def _lost(self, code: int) -> bool:
        """Whether a script that ended with this code, not 0, did so because the machine could not
        be reached."""
        raise NotImplementedError

    def run_script(self, script: str) -> subprocess.CompletedProcess:
        """A script run by the machine's shell, its output captured. A TransportError rather than an
        empty answer, or half of one, when the machine was not there to run it or it only failed;
        and when the answer is not UTF-8 text, which one file's name is enough for."""
        try:
            result = run(self._shell(), input=script, capture_output=True, text=True)
        except UnicodeDecodeError as error:
            # The line it is in: in a listing, the file whose name it is.
            line = (error.object[:error.start].rpartition(b"\n")[2]
                    + error.object[error.start:].partition(b"\n")[0])
            raise TransportError(f"could not read {self.label}: a name there is not UTF-8 text: "
                                 f"{line.decode(errors='backslashreplace').strip()}") from None
        if result.returncode != 0 and (not result.stdout or self._lost(result.returncode)):
            raise self._failure(f"could not read {self.label}", result)
        return result

    def _failure(self, what: str, result: subprocess.CompletedProcess) -> TransportError:
        """The error for a script that did not end as it should: an UnreachableError when it is the
        machine that went, which a script that stopped short without failing also means."""
        code = result.returncode
        lost = code == 0 or self._lost(code)
        why = result.stderr.strip() or (f"exit {code}" if code else "the connection was lost")
        return (UnreachableError if lost else TransportError)(f"{what}: {why}")

    def _ask(self, script: str, problem: str) -> list[str]:
        """The lines a script prints, once it is known to have run to its end: half an answer, or
        none, would be taken for a whole one. `problem` is what the error says went wrong."""
        result = self.run_script(f'{script}echo "{self.END}"\n')
        lines = result.stdout.splitlines()
        if lines[-1:] != [self.END]:
            raise self._failure(problem, result)
        return lines[:-1]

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

    def files(self, directory: str) -> dict[str, int]:
        """`listings` of one directory; empty when it is not there, as a folder a copy has yet to
        make."""
        return self.listings([directory])[directory] or {}

    def listings(self, directories: list[str]) -> dict[str, dict[str, int] | None]:
        """Every file under each directory that a copy would send, as `./name` -> bytes, from one
        `find` each, in one round trip: named as tar's `-C` reads them. None for a directory that
        is not there. A listing that fails part-way is a TransportError, never a short answer: a
        file missing from it would go unsent, or be reported as a leftover."""
        if not directories:
            return {}
        # A list of words, not a here-document: a shell keeps one of those in a temporary file, and
        # where it cannot make one it goes on without the loop, as if no directory were there.
        sized = find_args('-exec "$@" {} +')
        result = self.run_script(
            f"{self.SIZES}for d in {shlex.join(dict.fromkeys(directories))}; do\n"
            '  if [ -d "$d" ]; then\n'
            '    printf ": %s\\n" "$d"\n'
            f'    (cd "$d" && find . {sized}) || exit 1\n'
            "  fi\n"
            "done\n"
            f'echo "{self.END}"\n')
        found: dict[str, dict[str, int] | None] = {path: None for path in directories}
        here = directories[0]
        lines = result.stdout.splitlines()
        for line in lines:
            if line.startswith(": "):
                here = line[2:]
                found[here] = {}
                continue
            # `wc`, where it is used, pads its counts, and ends each batch of several files with a
            # `total` line. Every name starts `./`, so a bare `total` is only ever wc's.
            size, _, name = line.lstrip(" ").partition(" ")
            if name.startswith("./"):
                found[here][name] = int(size)
        if lines[-1:] != [self.END]:
            # The script stops at the first directory it cannot list: the last one it named.
            raise self._failure(f"could not list {here} on {self.label}", result)
        return found

    def is_dir(self, path: str) -> bool:
        return self._ask(f"[ -d {shlex.quote(path)} ] && echo yes\n",
                         f"could not look for {path} on {self.label}") == ["yes"]

    def free_bytes(self, path: str) -> int:
        """Space available to a non-root user on the filesystem holding `path`."""
        problem = f"could not read what is free at {path} on {self.label}"
        lines = self._ask(f"df -Pk {shlex.quote(path)} || exit 1\n", problem)
        # A heading, then the filesystem's line, whose fourth field is what is available. A `df` that
        # finds no filesystem for the path can print the heading alone, or nothing, and end well.
        available = lines[-1].split()[3:4] if lines else []
        if not available or not available[0].isdigit():
            raise TransportError(f"{problem}: df said {' '.join(lines) or 'nothing'}")
        return int(available[0]) * 1024

    def make_dirs(self, paths: list[str]) -> None:
        """Every folder in `paths`, with its parents, in one go. Made here rather than with rsync's
        `--mkpath`, which the far end's rsync would have to understand."""
        unique = list(dict.fromkeys(path.rstrip("/") for path in paths))
        if unique:
            self.run_script(f"mkdir -p -- {' '.join(shlex.quote(path) for path in unique)}\n")


@dataclass(frozen=True)
class Place(_Scripted):
    """This machine (`host` None) or one reached over the run's shared ssh connection."""

    host: str | None

    @property
    def label(self) -> str:
        return self.host or "here"

    @property
    def is_here(self) -> bool:
        return self.host is None

    def _shell(self) -> list[str]:
        return ["bash", "-s"] if self.host is None else ssh(self.host) + ["bash -s"]

    def _lost(self, code: int) -> bool:
        """ssh ends with the script's own exit code, or 255 when ssh itself failed."""
        return self.host is not None and code == 255

    def is_dir(self, path: str) -> bool:
        if self.host is None:
            return os.path.isdir(path)
        return super().is_dir(path)

    def free_bytes(self, path: str) -> int:
        """Space available to a non-root user on the filesystem holding `path`."""
        if self.host is None:
            return shutil.disk_usage(path).free
        return super().free_bytes(path)

    def make_dirs(self, paths: list[str]) -> None:
        if self.host is None:
            for path in dict.fromkeys(path.rstrip("/") for path in paths):
                os.makedirs(path, exist_ok=True)
            return
        super().make_dirs(paths)


# rsync's exit code when a signal told it to stop.
RSYNC_STOPPED = 20


class Rsync:
    """Copies directories with rsync between the source machine and the destination's, keeping
    count of what ran and what failed."""

    # How the summary counts what failed.
    what = "rsync commands"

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
        # Every rsync that ran, and the destination of each that failed, with its exit code. A
        # failure does not stop the run -- one missing source should not cost every other system
        # -- so the caller reports them once the copying is done.
        self.ran = 0
        self.failed: list[tuple[str, str]] = []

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
        code = run_to_its_end(command)
        if code == RSYNC_STOPPED:
            # Ctrl-C reached rsync and not this process: with `ssh -t`, the terminal is the source
            # host's. Going on to the next transfer would take a Ctrl-C for each.
            raise KeyboardInterrupt
        if code != 0:
            self.failed.append((destination, f"exit {code}"))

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


# ---------------------------------------------------------------------------------------------
# An Android device, over adb

# adb's shell on the device, with no `-s`: adb picks the one device connected, or the one
# ANDROID_SERIAL names. `-T` asks for no terminal, so data passes unaltered and the device's exit
# code comes back (Android 7's shell protocol).
ADB_SHELL = ["adb", "shell", "-T"]

# Android's own shared storage. A card is mounted beside it as /storage/<its volume id>.
INTERNAL = "/storage/emulated/0"

# A stream passes through this computer in pieces this big.
CHUNK = 1 << 20

# How many paths one `rm` on the device is given: well under Android's limit on a command's length.
REMOVED_AT_ONCE = 200


@dataclass(frozen=True)
class AdbPlace(_Scripted):
    """The Android device adb reaches, asked through its shell, which runs the same scripts a
    `Place` sends over ssh. It is never this computer, so none of `Place`'s shortcuts apply."""

    label: str = "the Android device"
    # As adb names them; the model is None for a device whose model adb does not say.
    serial: str | None = None
    model: str | None = None
    is_here = False

    def _shell(self) -> list[str]:
        return ADB_SHELL + ["sh -s"]

    def _lost(self, code: int) -> bool:
        """`adb shell` ends 1 for its own failures as a script may, so adb is asked whether the
        device is still there."""
        state = run(["adb", "get-state"], capture_output=True, text=True)
        return state.stdout.strip() != "device"

    def storages(self) -> dict[str, str]:
        """Each storage's root: `internal`, and `sd` when the device has a card. A second
        removable volume -- a USB drive beside the card -- is refused, naming both: which of them
        is the card is not something to guess."""
        found = self._ask('for d in /storage/*; do\n'
                          '  case "${d##*/}" in emulated|self) ;; '
                          '*) [ -d "$d" ] && echo "$d" ;; esac\n'
                          'done\n'
                          f'[ -d {INTERNAL} ] && echo {INTERNAL}\n',
                          f"could not read the storages of {self.label}")
        if INTERNAL not in found:
            raise TransportError(f"{self.label} has no {INTERNAL}.")
        removable = [root for root in found if root != INTERNAL]
        if len(removable) > 1:
            raise DestinationError(f"{self.label} has several removable volumes "
                                   f"({', '.join(removable)}); remove all but the SD card.")
        return {"internal": INTERNAL} | ({"sd": removable[0]} if removable else {})

    def droppings(self, storages: dict[str, str], under: str) -> list[tuple[str, int]]:
        """What macOS left in the folder `under` each storage's root ("" for the root itself), as
        (path, bytes on disk), a directory whole. Each storage's own `Android` folder is left out:
        it holds the apps' files, which nothing here copies or removes. A folder that cannot be
        read is passed over, as `clean` passes over one on this computer; a storage that is no
        longer there is an error, or a card pulled out would read as a clean one."""
        script = ""
        for root in storages.values():
            folder = shlex.quote(f"{root}/{under}" if under else root)
            script += (f"[ -d {shlex.quote(root)} ] || "
                       f"{{ echo {shlex.quote(f'{root} is not there')} >&2; exit 1; }}\n"
                       f"[ -d {folder} ] && find {folder} -path {shlex.quote(f'{root}/Android')} "
                       f"-prune -o {dropping_args('-exec du -sk {} +')} 2>/dev/null\n")
        lines = self._ask(script, f"could not search {self.label} for macOS files")
        # Checked again here, however `find` was asked: these paths are what `clean` removes. The
        # storages take `android` for `Android`, so the case does not count.
        inside = tuple(f"{root}/" for root in storages.values())
        apps = tuple(f"{root}/Android/".casefold() for root in storages.values())
        found = []
        for line in lines:
            kilobytes, _, path = line.partition("\t")
            if (path.startswith(inside) and not path.casefold().startswith(apps)
                    and dropping(path.rpartition("/")[2])):
                found.append((path, int(kilobytes) * 1024))
        return found

    def remove(self, paths: list[str]) -> str:
        """Remove these files and directories, and return what `rm` complained of. What could not
        be removed is still there for `droppings` to find."""
        script = "".join(f"rm -rf {shlex.join(paths[at:at + REMOVED_AT_ONCE])}\n"
                         for at in range(0, len(paths), REMOVED_AT_ONCE))
        return self.run_script(f"{script}true\n").stderr.strip()


def adb_device() -> AdbPlace:
    """The device adb reaches -- the one connected, or the one ANDROID_SERIAL names -- once it is
    ready; otherwise a TransportError saying what to do."""
    devices: dict[str, tuple[str, str | None]] = {}
    listing = run(["adb", "devices", "-l"], capture_output=True, text=True).stdout
    for line in listing.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 2:
            model = next((field.removeprefix("model:") for field in fields[2:]
                          if field.startswith("model:")), None)
            devices[fields[0]] = (fields[1], model)

    def name(serial: str) -> str:
        model = devices[serial][1]
        return f"{model} ({serial})" if model else serial
    seen = ", ".join(name(serial) for serial in devices)
    wanted = os.environ.get("ANDROID_SERIAL")
    if wanted and wanted not in devices:
        raise UnreachableError(f"ANDROID_SERIAL is {wanted}, which adb does not see"
                               + (f"; it sees {seen}." if seen else "."))
    if not wanted and not devices:
        raise UnreachableError("adb sees no Android device: connect one with USB debugging on, "
                               "or `adb connect <host>:<port>` one with wireless debugging.")
    if not wanted and len(devices) > 1:
        raise TransportError(f"adb sees several devices ({seen}); set ANDROID_SERIAL to the one "
                             "to copy to.")
    serial = wanted or next(iter(devices))
    state = devices[serial][0]
    if state == "unauthorized":
        raise UnreachableError(f"{name(serial)} has not authorized this computer: accept the USB "
                               "debugging prompt on the device.")
    if state != "device":
        raise UnreachableError(f"{name(serial)} is {state}: reconnect it.")
    return AdbPlace(name(serial), serial, devices[serial][1])


def ready_device(tools: str) -> AdbPlace:
    """`adb_device`, once it is known to be one these scripts can run on: with Android 7's shell
    protocol, and these toybox tools."""
    device = adb_device()
    asked = run(["adb", "features"], capture_output=True, text=True)
    if asked.returncode != 0:
        raise device._failure(f"could not read {device.label}", asked)
    if "shell_v2" not in asked.stdout.split():
        raise ProgramError(f"{device.label} is older than Android 7: its adb can neither carry a "
                           "copy's data unaltered nor say how it ended.")
    missing = device._ask(f"for c in {tools}; do\n"
                          '  command -v "$c" >/dev/null || echo "$c"\n'
                          "done\n", f"could not read {device.label}")
    if missing:
        raise ProgramError(f"{device.label} has no {', '.join(missing)}; copy-library needs "
                           f"toybox's {', '.join(tools.split())} there.")
    return device


def lacking(wanted: dict[str, int], held: dict[str, int]) -> list[str]:
    """The files a device lacks, or holds at another size: what a transfer sends it."""
    return [name for name, size in wanted.items() if held.get(name) != size]


class AdbCopy:
    """Copies directories into the Android device adb reaches. Each transfer lists both sides
    and streams what the device lacks, or holds at another size, as one tar archive: from the
    source machine's tar, through this computer, into the device's."""

    # How the summary counts what failed.
    what = "transfers"

    def __init__(self, source_host: str | None, dry_run: bool = False,
                 rsync_dry_run: bool = False, verbose: bool = False):
        self._source = Place(source_host)
        # Named once `require` has found it.
        self.device = AdbPlace()
        # As `Rsync`'s: `dry_run` runs nothing; `rsync_dry_run` lists what would be sent.
        self._dry_run = dry_run
        self._rsync_dry_run = rsync_dry_run
        self._verbose = verbose
        # GNU format, as the source machine's tar spells it; set by `require`. toybox's tar reads
        # GNU long names and sizes over 8 GiB, and of a pax archive's sizes nothing.
        self.tar_format: str | None = None
        # Every transfer that ran, and the destination of each that failed, with what failed.
        self.ran = 0
        self.failed: list[tuple[str, str]] = []

    def require(self, contact: bool) -> str | None:
        """Refuse before anything runs if something is missing: adb on this computer, always;
        with `contact`, a ready device with Android 7's shell protocol and toybox's tools, and
        GNU tar or bsdtar on the source machine. Returns the device's name when it was asked."""
        run(["adb", "version"], capture_output=True)
        if not contact:
            return None
        self.device = ready_device("tar find stat du df mkdir")
        version = self._source.run_script("tar --version 2>/dev/null | head -n 1\n").stdout
        if "GNU tar" in version:
            self.tar_format = "--format=gnu"
        elif "bsdtar" in version:
            self.tar_format = "--format=gnutar"
        else:
            where = f"`{self._source.host}`" if self._source.host else "this computer"
            raise ProgramError(f"{where} has {version.strip() or 'no tar'}; an adb copy needs "
                               "GNU tar or bsdtar there.")
        return self.device.label

    def commands(self, source: str, destination: str) -> tuple[list[str], list[str]]:
        """The stream's two commands, exactly as they run: the source machine's tar, reading the
        names to send on its stdin -- over ssh when that machine is another -- and the device's.
        COPYFILE_DISABLE keeps macOS's tar from adding `._` files."""
        reader = ["env", "COPYFILE_DISABLE=1", "tar", "-c", "-f", "-", self.tar_format, "-C",
                  source, "--no-recursion", "--null", "-T", "-"]
        if self._source.host:
            reader = ssh(self._source.host) + [shlex.join(reader)]
        return reader, ADB_SHELL + [f"tar -x -f - -C {shlex.quote(destination)}"]

    @staticmethod
    def line(names: list[str], reader: list[str], writer: list[str]) -> str:
        """What `--verbose` prints: the stream as one shell pipeline, `printf` feeding it the
        names. Pasted into a shell, it does the same transfer."""
        return " | ".join([shlex.join(["printf", "%s\\0", *names]), shlex.join(reader),
                           shlex.join(writer)])

    def copy(self, source: str, destination: str) -> None:
        """One transfer, unless this is a dry run: what the device lacks, streamed -- or, with
        `rsync_dry_run`, listed. A failure is recorded and the run goes on."""
        if self._dry_run:
            return
        self.ran += 1
        try:
            sizes = self._source.files(source)
            held = self.device.files(destination)
        except TransportError as error:
            self.failed.append((destination, str(error)))
            return
        names = lacking(sizes, held)
        if not names:
            return
        reader, writer = self.commands(source, destination)
        if self._verbose:
            # Flushed, so the line lands above the stream's own output, as `Rsync.copy`'s does.
            print(self.line(names, reader, writer), flush=True)
        if self._rsync_dry_run:
            for name in names:
                print(name.removeprefix("./"), flush=True)
            return
        problem = _stream(names, reader, writer, sum(sizes[name] for name in names))
        if problem:
            self.failed.append((destination, problem))

    def deletions(self, source: str, destination: str) -> list[str]:
        """The files under `destination` on the device that `source` does not have, as paths
        relative to it: what a `--delete` would remove. Read-only on both sides, and both
        listings leave out the excluded names, as rsync's `--exclude` keeps them from a
        `--delete`."""
        sent = self._source.files(source)
        return [name.removeprefix("./") for name in self.device.files(destination)
                if name not in sent]


def _stream(names: list[str], reader_argv: list[str], writer_argv: list[str],
            total: int) -> str | None:
    """One stream: `names` fed to the reader, its archive pumped into the writer, a progress line
    on a terminal. None when both ends succeed, or else what failed; each end's own errors go to
    the terminal, as rsync's do."""
    reader = start(reader_argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        writer = start(writer_argv, stdin=subprocess.PIPE)
    except ProgramError:
        reader.kill()
        reader.wait()
        raise
    # Fed from a thread: tar reads the names while it writes the archive, so writing them all
    # first would wait on a full pipe that nothing is reading yet.
    feeder = threading.Thread(target=_feed, args=(reader.stdin, names), daemon=True)
    feeder.start()
    progress = _Progress(total)
    stopped = False
    try:
        while chunk := reader.stdout.read(CHUNK):
            try:
                writer.stdin.write(chunk)
            except BrokenPipeError:
                # The device's tar has stopped, and said why on the terminal.
                stopped = True
                reader.kill()
                break
            progress.add(len(chunk))
    except BaseException:
        reader.kill()
        writer.kill()
        raise
    finally:
        progress.end()
        for pipe in (writer.stdin, reader.stdout):
            try:
                pipe.close()
            except BrokenPipeError:
                pass
    feeder.join()
    read, wrote = reader.wait(), writer.wait()
    # One end failing fails the other too, so the one that stopped first is named: the device's,
    # when it stopped taking the archive and the source's tar was killed for it.
    if read and not stopped:
        return f"exit {read} reading the source"
    if wrote or stopped:
        return f"exit {wrote} writing to the device"
    return None


def _feed(pipe, names: list[str]) -> None:
    """The names, NUL-separated, as tar's `--null -T -` reads them."""
    try:
        pipe.write(b"".join(os.fsencode(name) + b"\0" for name in names))
        pipe.close()
    except BrokenPipeError:
        pass   # the reader has stopped; its exit code says why


class _Progress:
    """How much of a stream has passed: one line, rewritten at most twice a second, and only on a
    terminal, as rsync's own progress is."""

    def __init__(self, total: int):
        self._total = total
        self._done = 0
        self._started = self._shown = time.monotonic()
        self._live = sys.stdout.isatty()
        self._printed = False

    def add(self, count: int) -> None:
        self._done += count
        now = time.monotonic()
        if not self._live or now - self._shown < 0.5:
            return
        self._shown = now
        rate = int(self._done / (now - self._started))
        # The archive's headers make it a little larger than the files it carries.
        share = min(100, self._done * 100 // max(self._total, 1))
        print(f"\r  {human(self._done)} of {human(self._total)} ({share}%), {human(rate)}/s  ",
              end="", flush=True)
        self._printed = True

    def end(self) -> None:
        if self._printed:
            print(flush=True)
