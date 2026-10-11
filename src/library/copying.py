"""Copy BIOS, ROMs and artwork from the NAS into a library layout.

The copier behind `copy-library` (`library/copy_library.py` is its parser and dispatch): the
source configuration, the rsync layer and the size report.

**The library layouts are not here.** Until 2026-09-21 this file carried ten layout classes and
`emulation/library_layouts.py` carried two more; each held a hand-written system-to-folder table and its
own path arithmetic, and nothing checked any of them against the platforms themselves. All twelve
are now documents under `discovered/library_layouts/`, read by the one `LibraryLayout` in
`library.library_layouts`.
"""

import os
import shlex
import shutil
import subprocess
from pathlib import Path, PurePosixPath

import yaml

from library.systems import System, parse_system
from library.library_layouts import LibraryLayout, documents
from library.presets import ALL_SYSTEMS, SystemPresetCatalogue, SystemPresetError


# Everything macOS leaves on a volume. **One list, used three ways** -- the copier excludes it,
# `check` does not count it, and `clean` deletes it -- so "what counts as an Apple dropping" is
# answered in one place and cannot drift between copying and cleaning.
#
# Matched by name, so a pattern covers a file or a directory: `.DS_Store` is always a file,
# `.Spotlight-V100` always a directory, and rsync's `--exclude`, `find`'s `-name` and a walk over
# `os.walk` all take the same nine strings.
#
# Measured on this NAS 2026-09-21: 92 `.DS_Store` and zero of the other eight. So on the copy side
# this is mostly preventative -- it stops them spreading if a source tree is ever touched from
# macOS -- and on the clean side it is what Finder has already written to the cards.
MACOS_DROPPINGS = (
    "._*", ".DS_Store", ".apdisk",                        # files, anywhere
    ".Spotlight-V100", ".fseventsd", ".Trashes",          # directories, usually the volume root
    "._.Trashes", ".TemporaryItems", "__MACOSX",
)

# EmuDeck ships one of these per ROM folder; the trees this copier reads have none. Excluded from
# a copy, and not counted by `check`, because it is a platform's own metadata rather than content.
# **Not in MACOS_DROPPINGS, so `clean` never deletes it** -- it is somebody's file, not Apple's.
NOT_CONTENT = ("systeminfo.txt",)


class SourceError(ValueError):
    """A source_config.yaml problem, named precisely enough to fix."""


class MissingProgramError(ValueError):
    """A program copy-library runs -- rsync, ssh, bash -- is not installed."""


def _run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    """`subprocess.run`, with a program that is not installed named rather than raised as a
    traceback. The caller reads the exit status."""
    try:
        return subprocess.run(command, check=False, **kwargs)
    except FileNotFoundError as error:
        raise MissingProgramError(
            f"`{error.filename or command[0]}` is not installed, or not on PATH.") from None


# The name a bare-string `roms_subdirs` entry's one directory is given. A system with a single
# directory still has a variant, so the three readers below never branch on which YAML form the
# owner wrote.
ONLY_VARIANT = "curated"


class RomDir:
    """One source directory: a named root (or the default one) and a subdirectory under it."""

    def __init__(self, subdir: str, root: str | None = None):
        self.subdir = subdir
        self.root = root

    def __repr__(self) -> str:
        return f"RomDir({self.subdir!r}, root={self.root!r})"

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, RomDir)
            and (self.subdir, self.root) == (other.subdir, other.root)
        )


class RomVariants:
    """The directories one system can be copied from, and which is taken when nobody chooses.

    `default` is written out rather than inferred from position: a positional default means
    reordering source_config.yaml silently changes what a card receives.
    """

    def __init__(self, default: str, variants: dict[str, RomDir]):
        self.default = default
        self.variants = variants

    @property
    def names(self) -> list[str]:
        return list(self.variants)

    def get(self, variant: str | None) -> RomDir | None:
        return self.variants.get(variant or self.default)


class SourceConfig:
    """Source directory configuration."""

    def __init__(
        self,
        source_bios_dir: str,
        source_roms_dir: str,
        source_batocera_artwork_dir: str,
        source_esde_artwork_dir: str,
        remote_hostname: str,
        remote_source: bool,
        bios_subdirs: dict[System, str],
        roms_subdirs: dict[System, RomVariants],
        roms_roots: dict[str, str] | None = None,
    ):
        self.source_bios_dir = source_bios_dir
        self.source_roms_dir = source_roms_dir
        self.source_batocera_artwork_dir = source_batocera_artwork_dir
        self.source_esde_artwork_dir = source_esde_artwork_dir
        self.remote_hostname = remote_hostname
        self._remote_source = remote_source
        self.bios_subdirs = bios_subdirs
        self.roms_subdirs = roms_subdirs
        self.roms_roots = roms_roots or {}

    @staticmethod
    def _require(data: dict, key: str, path: object) -> object:
        """A named error for a missing section, not a bare KeyError: a renamed or absent
        `bios_subdirs:` surfaced as `KeyError: 'bios_subdirs'` with no mention of the file."""
        if key not in data:
            raise SourceError(f"{path} has no `{key}:`")
        return data[key]

    @classmethod
    def _require_text(cls, data: dict, key: str, path: object) -> str:
        """A required path or host name: a null or a number here would surface later as a
        TypeError from path arithmetic, or as a path called `None`."""
        value = cls._require(data, key, path)
        if not isinstance(value, str) or not value:
            raise SourceError(f"{path} `{key}:` must be a non-empty string")
        return value

    @classmethod
    def _require_mapping(cls, data: dict, key: str, path: object) -> dict:
        """A required section keyed by system. `bios_subdirs:` with every entry commented out is
        a null, which used to surface as `AttributeError: 'NoneType' object has no attribute
        'items'`."""
        value = cls._require(data, key, path)
        if not isinstance(value, dict):
            raise SourceError(f"{path} `{key}:` must be a mapping of system to directory")
        return value

    @classmethod
    def _parse_rom_dir(
        cls, value: object, roots: dict[str, str], where: str
    ) -> RomDir:
        """One variant's value: a bare subdirectory, or `{root:, dir:}` naming another root."""
        if isinstance(value, str):
            # An empty name is the root itself, which holds every system's directory.
            if not value:
                raise SourceError(f"{where} names no directory")
            return RomDir(value)
        if not isinstance(value, dict):
            raise SourceError(
                f"{where} must be a directory name or a `{{root:, dir:}}` mapping, "
                f"not {type(value).__name__}"
            )
        subdir = value.get("dir")
        if not isinstance(subdir, str) or not subdir:
            raise SourceError(f"{where} has no `dir:`")
        root = value.get("root")
        if root is not None:
            if not isinstance(root, str):
                raise SourceError(f"{where} has a `root:` that is not a name")
            if root not in roots:
                known = ", ".join(sorted(roots)) or "(none declared)"
                raise SourceError(
                    f"{where} names root `{root}`, which is not in `source_roms_roots:`. "
                    f"Known roots: {known}"
                )
        return RomDir(subdir, root)

    @classmethod
    def _parse_variants(
        cls, value: object, roots: dict[str, str], where: str
    ) -> RomVariants:
        """A system's entry: one directory, or a `default:`/`variants:` mapping."""
        if isinstance(value, str):
            return RomVariants(ONLY_VARIANT, {ONLY_VARIANT: cls._parse_rom_dir(value, roots, where)})
        if not isinstance(value, dict):
            raise SourceError(
                f"{where} must be a directory name or a mapping with `default:` and "
                f"`variants:`, not {type(value).__name__}"
            )

        raw = value.get("variants")
        if not isinstance(raw, dict) or not raw:
            raise SourceError(f"{where} has no `variants:` mapping")
        variants = {
            name: cls._parse_rom_dir(entry, roots, f"{where} variant `{name}`")
            for name, entry in raw.items()
        }

        default = value.get("default")
        if not isinstance(default, str) or not default:
            raise SourceError(
                f"{where} has no `default:`; one of {', '.join(variants)} must be named"
            )
        if default not in variants:
            raise SourceError(
                f"{where} defaults to `{default}`, which is not one of its variants: "
                f"{', '.join(variants)}"
            )
        return RomVariants(default, variants)

    @classmethod
    def from_yaml(cls, path: str | Path, remote_source: bool = True) -> "SourceConfig":
        """Load source configuration from a YAML file."""
        try:
            with open(path, encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        except FileNotFoundError:
            raise SourceError(f"no source config at {path}") from None
        except yaml.YAMLError as error:
            raise SourceError(f"{path} is not valid YAML: {' '.join(str(error).split())}") from None
        if not isinstance(data, dict):
            raise SourceError(f"{path} must be a mapping of setting to value")

        bios_subdirs: dict[System, str] = {}
        for key, subdir in cls._require_mapping(data, "bios_subdirs", path).items():
            system = parse_system(key, f"{path} bios_subdirs", SourceError)
            if not isinstance(subdir, str) or not subdir:
                raise SourceError(f"{path} bios_subdirs `{key}` must name a directory")
            bios_subdirs[system] = subdir
        # Optional: a source_config.yaml naming one root is still valid, and is what every
        # checkout had before roots existed.
        roots = data.get("source_roms_roots") or {}
        if not isinstance(roots, dict):
            raise SourceError(f"{path} `source_roms_roots:` must be a mapping of name to path")
        for name, root in roots.items():
            if not isinstance(root, str) or not root:
                raise SourceError(f"{path} source_roms_roots `{name}` must name a directory")
        roms_subdirs = {
            parse_system(k, f"{path} roms_subdirs", SourceError): cls._parse_variants(
                v, roots, f"{path} roms_subdirs `{k}`"
            )
            for k, v in cls._require_mapping(data, "roms_subdirs", path).items()
        }
        return cls(
            source_bios_dir=cls._require_text(data, "source_bios_dir", path),
            source_roms_dir=cls._require_text(data, "source_roms_dir", path),
            source_batocera_artwork_dir=cls._require_text(data, "source_batocera_artwork_dir", path),
            source_esde_artwork_dir=cls._require_text(data, "source_esde_artwork_dir", path),
            remote_hostname=cls._require_text(data, "remote_hostname", path),
            remote_source=remote_source,
            bios_subdirs=bios_subdirs,
            roms_subdirs=roms_subdirs,
            roms_roots=roots,
        )

    @property
    def remote_source(self) -> bool:
        """Whether the source is reached over ssh, which `check` needs to know."""
        return self._remote_source

    def _prefix(self, path: str) -> str:
        if self._remote_source:
            return f"{self.remote_hostname}:{path}"
        return path

    def _root_path(self, root: str | None) -> str:
        """The absolute, unprefixed path of a named root; the default root when unnamed."""
        if root is None:
            return self.source_roms_dir
        return self.roms_roots[root]

    def rom_source_raw(self, system: System, variant: str | None = None) -> str | None:
        """Where this system's ROMs are, unprefixed. None when the system has no entry.

        Unprefixed because the size report runs the whole `du` under `ssh` and must not
        repeat the hostname inside the command.
        """
        entry = self.roms_subdirs.get(system)
        if entry is None:
            return None
        rom_dir = entry.get(variant)
        if rom_dir is None:
            raise SourceError(
                f"{system.value} has no `{variant}` ROM directory; "
                f"source_config.yaml offers {', '.join(entry.names)}"
            )
        return str(PurePosixPath(self._root_path(rom_dir.root)) / rom_dir.subdir)

    def rom_source(self, system: System, variant: str | None = None) -> str | None:
        """Where this system's ROMs are, ready for rsync. None when the system has no entry."""
        raw = self.rom_source_raw(system, variant)
        return None if raw is None else self._prefix(raw)

    def is_default_variant(self, system: System, variant: str | None) -> bool:
        entry = self.roms_subdirs.get(system)
        return entry is None or variant is None or variant == entry.default

    @property
    def bios_dir(self) -> str:
        """BIOS directory path."""
        return self._prefix(self.source_bios_dir)

    @property
    def roms_dir(self) -> str:
        """ROMs directory path, for the default root."""
        return self._prefix(self.source_roms_dir)

    @property
    def batocera_artwork_dir(self) -> str:
        """Batocera scraped media directory path."""
        return self._prefix(self.source_batocera_artwork_dir)

    @property
    def esde_artwork_dir(self) -> str:
        """ES-DE scraped media directory path."""
        return self._prefix(self.source_esde_artwork_dir)


class FileCopier:
    """Service for copying BIOS and ROM files into a library layout."""

    def __init__(
        self,
        library_layout: LibraryLayout,
        source_config: SourceConfig,
        dry_run: bool = False,
        rom_variants: dict[System, str] | None = None,
        rsync_dry_run: bool = False,
    ):
        self._library_layout = library_layout
        self._source_config = source_config
        # Two different questions. `dry_run` prints the command and runs nothing, so it answers
        # "which directories would this touch" offline. `rsync_dry_run` runs rsync with its own
        # `--dry-run`, so rsync connects and answers "which files would actually move".
        self._dry_run = dry_run
        self._rsync_dry_run = rsync_dry_run
        # Which source directory each system is taken from, where its entry offers more than
        # one. Held on the copier rather than passed per phase so the three phase methods keep
        # one signature and `COPY_PHASES` can stay a plain name-to-method map.
        self._rom_variants = rom_variants or {}
        self._variant_origins: dict[System, str] = {}
        # Every rsync that ran, and the destination and exit code of each that failed. A failure
        # does not stop the run -- one missing source should not cost every other system -- so
        # the caller reports them once the phases are done.
        self.ran = 0
        self.failed: list[tuple[str, int]] = []

    def name_the_variant_origins(self, origins: dict[System, str]) -> None:
        """Where each variant choice came from, for the line printed beside the rsync.

        Per system rather than per run: a preset can choose for one system while
        `--rom-variant` chooses for another in the same invocation, and reporting a single
        origin for both would be wrong about one of them.
        """
        self._variant_origins = dict(origins)

    def copy_bios_files(self, systems: list[System]) -> None:
        """Copy BIOS files for the given systems."""
        for system in systems:
            source_subdir = self._source_config.bios_subdirs.get(system)
            if not source_subdir:
                continue

            # Every directory, not the first. ROCKNIX reads PlayStation 2's BIOS from both
            # `pcsx2/bios` and `aethersx2/bios`, so copying to one leaves the other emulator
            # without it.
            destinations = self._library_layout.bios_directories(system)
            if not destinations:
                continue

            source_path = str(PurePosixPath(self._source_config.bios_dir) / source_subdir) + "/"
            for destination_dir in destinations:
                self._rsync(source_path, destination_dir + "/")

    def copy_rom_files(self, systems: list[System]) -> None:
        """Copy ROM files for the given systems, into every folder mapped to each."""
        for system in systems:
            variant = self._rom_variants.get(system)
            source_path = self._source_config.rom_source(system, variant)

            if not source_path:
                print(f"No source ROMS for {system.value}.")
                continue

            # Report a choice, never a default. The rsync line below names the directory; this
            # names why it was picked.
            if not self._source_config.is_default_variant(system, variant):
                origin = self._variant_origins.get(system, "chosen")
                # Same reason as the rsync line below: it must land beside the transfer it
                # describes, not in a batch at the end.
                print(f"{system.value}: `{variant}` set ({origin})", flush=True)

            destinations = self._library_layout.roms_directories(system)
            if not destinations:
                print(
                    f"No destination directory for {system.value} on {self._library_layout.name}."
                )
                continue

            # Every folder mapped to the system, as BIOS goes to every directory: one folder can
            # take several systems (rsync without --delete leaves the others' files alone), and
            # one system can go to several folders.
            for destination_dir in destinations:
                self._rsync(source_path + "/", destination_dir)

    def copy_scraped_media_files(self, systems: list[System]) -> None:
        """Copy scraped media files for the given systems, one pair per folder mapped to each."""
        for system in systems:
            # Artwork for games that are not on the card, so nothing to show it beside.
            if self._source_config.rom_source_raw(system, self._rom_variants.get(system)) is None:
                continue
            for source_dir, destination_dir in self._library_layout.scraped_media_dirs(
                    system, self._source_config):
                self._rsync(source_dir + "/", destination_dir + "/")

    def _command(self, source: str, destination: str) -> list[str]:
        """The exact argv. What is printed and what is run are this one list.

        They were two separate pieces of text until 2026-09-21 -- a printed f-string naming four
        flags and a `subprocess.run` passing six -- so the line a person was shown was not the
        line that ran, and pasting it into a shell gave a different transfer. Building it once is
        the only fix that cannot come apart again, and `tests/test_copying.py` asserts the printed
        line parses back to exactly this list.
        """
        command = ["rsync", "-avP", "--mkpath", "--size-only"]
        if self._rsync_dry_run:
            # rsync's own, spelled long so the printed line says what it does.
            command.append("--dry-run")
        command += [f"--exclude={pattern}" for pattern in MACOS_DROPPINGS + NOT_CONTENT]
        return command + [source, destination]

    def _rsync(self, source: str, destination: str) -> None:
        """Print the command, then run that same command unless this is a dry run."""
        command = self._command(source, destination)
        # Flushed, or the line is attributed to the wrong transfer. rsync inherits this
        # process's stdout and writes to the file descriptor directly, while `print` goes
        # through Python's buffer -- which is block-buffered whenever output is piped or
        # redirected, exactly how anyone captures a long copy. Measured 2026-09-21: rsync's
        # 150 lines of output arrived before the command that produced them.
        print(shlex.join(command), flush=True)

        if self._dry_run:
            return

        self.ran += 1
        result = _run(command)
        if result.returncode != 0:
            self.failed.append((destination, result.returncode))


class RomSizeDisplay:
    """Utility for displaying ROM directory sizes."""

    @staticmethod
    def display(
        systems: list[System],
        source_config: SourceConfig,
        rom_variants: dict[System, str] | None = None,
    ) -> int:
        """Display sizes of source ROM directories; 1 if ssh or du failed, which have said why on
        stderr."""
        rom_variants = rom_variants or {}
        sorted_systems = sorted(systems, key=lambda s: s.value)
        rom_directories: list[str] = []

        for system in sorted_systems:
            variant = rom_variants.get(system)
            path = source_config.rom_source_raw(system, variant)
            if not path:
                continue
            if not source_config.is_default_variant(system, variant):
                print(f"{system.value}: `{variant}` set")
            rom_directories.append(f"'{path}/'")


        if not rom_directories:
            return 0

        directories_str = " ".join(rom_directories)
        command = f"du --total --summarize --human-readable {directories_str}"

        result = _run(["ssh", source_config.remote_hostname, command])
        return 0 if result.returncode == 0 else 1


def _find_excludes() -> str:
    """The `find` form of the exclusion list, so `check` counts exactly what would copy.

    Built from the same constants the copier passes to rsync rather than restated, because they
    disagreed until 2026-09-21: the copier excluded `.DS_Store` and `check` skipped it too, but
    neither knew about `._*`, so a directory holding nothing but AppleDouble companions reported
    as holding files while copying nothing -- the class of silent failure `check` exists for.
    """
    return " ".join(f'! -name "{pattern}"' for pattern in MACOS_DROPPINGS + NOT_CONTENT)


class SourceCheck:
    """Does every directory source_config.yaml names still exist, and hold anything?

    Existence alone is not the test. On 2026-09-21 nine directories named or nearly named by
    this repo were present and empty, and three entries pointed at names that had never
    existed -- one of them differing only by an invisible U+202D. Both classes are silent:
    rsync reports a missing source per-system and carries on, and an empty one copies nothing
    successfully. So this counts files.
    """

    @staticmethod
    def paths(source_config: SourceConfig) -> list[tuple[str, str]]:
        """Every source directory the file names, as (label, unprefixed path) in report order."""
        found: list[tuple[str, str]] = []
        for system, subdir in sorted(source_config.bios_subdirs.items(), key=lambda kv: kv[0].value):
            found.append(
                (f"bios {system.value}", str(PurePosixPath(source_config.source_bios_dir) / subdir))
            )
        for system, entry in sorted(source_config.roms_subdirs.items(), key=lambda kv: kv[0].value):
            for name in entry.names:
                marker = "" if name == entry.default else " (not the default)"
                found.append(
                    (f"roms {system.value} `{name}`{marker}",
                     source_config.rom_source_raw(system, name) or "")
                )
        found.append(("media es-de", source_config.source_esde_artwork_dir))
        found.append(("media batocera", source_config.source_batocera_artwork_dir))
        return found

    @staticmethod
    def script(paths: list[str]) -> str:
        """One shell script counting files per directory, so the whole check is one round trip."""
        listing = "\n".join(paths)
        return (
            "while IFS= read -r p; do\n"
            '  if [ ! -d "$p" ]; then printf "MISSING\\t0\\t%s\\n" "$p";\n'
            "  else\n"
            f'    n=$(find "$p" -type f {_find_excludes()} '
            "2>/dev/null | wc -l | tr -d ' ');\n"
            '    if [ "$n" -eq 0 ]; then printf "EMPTY\\t0\\t%s\\n" "$p";\n'
            '    else printf "ok\\t%s\\t%s\\n" "$n" "$p"; fi\n'
            "  fi\n"
            f"done <<'SOURCECHECK'\n{listing}\nSOURCECHECK\n"
        )

    @classmethod
    def run(cls, source_config: SourceConfig) -> int:
        """Report every directory; return 1 if any is missing or empty."""
        entries = cls.paths(source_config)
        command = ["bash", "-s"]
        if source_config.remote_source:
            command = ["ssh", source_config.remote_hostname, "bash -s"]

        result = _run(
            command,
            input=cls.script([path for _label, path in entries]),
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 and not result.stdout:
            print(f"could not read the source: {result.stderr.strip() or result.returncode}")
            return 1

        counts = {}
        for line in result.stdout.splitlines():
            state, _, rest = line.partition("\t")
            number, _, path = rest.partition("\t")
            counts[path] = (state, number)

        problems = 0
        for label, path in entries:
            state, number = counts.get(path, ("UNREPORTED", "0"))
            if state == "ok":
                print(f"  {label:<44} {number:>6} files")
            else:
                problems += 1
                print(f"  {label:<44} {state:>6}  {path}")

        print(f"\n{len(entries) - problems} of {len(entries)} directories hold files.")
        if problems:
            print(f"{problems} missing or empty — source_config.yaml names something that is not there.")
        return 1 if problems else 0


class CardClean:
    """Remove what macOS left on a card.

    Excluding these on copy does not help with the ones already there: Finder writes them every
    time a card is mounted to copy onto.

    It deletes exactly `MACOS_DROPPINGS` -- the same nine patterns the copier excludes and `check`
    ignores -- because the owner's rule is that copying and cleaning must agree about what an
    Apple dropping is. `systeminfo.txt` is deliberately not in that list and is never deleted: it
    is a platform's own metadata, not Apple's.

    Lists by default and removes nothing without `--yes`: the safe default is the one you get by
    not thinking about it.
    """

    @staticmethod
    def _matches(name: str) -> str | None:
        """The pattern this name is an instance of, or None. `._*` is the only glob."""
        for pattern in MACOS_DROPPINGS:
            if pattern.endswith("*"):
                stem = pattern[:-1]
                # `._.Trashes` is its own pattern and also matches `._*`; naming the more
                # specific one first would need ordering, so the generic answer is fine --
                # both are deleted either way and the report groups by what matched.
                if name.startswith(stem) and name != stem:
                    return pattern
            elif name == pattern:
                return pattern
        return None

    @classmethod
    def find(cls, root: str) -> list[tuple[str, str, int]]:
        """Every dropping under `root`, as (pattern, path, bytes), deepest last.

        A matched *directory* is reported whole and not descended into: `.Spotlight-V100` holds
        thousands of index files and its size is what a person wants to see, not its contents.
        """
        found: list[tuple[str, str, int]] = []
        for parent, directories, files in os.walk(root):
            keep = []
            for name in directories:
                pattern = cls._matches(name)
                path = os.path.join(parent, name)
                if pattern:
                    found.append((pattern, path, _tree_bytes(path)))
                else:
                    keep.append(name)
            # Pruning in place is what stops os.walk descending into a directory being removed.
            directories[:] = keep
            for name in files:
                pattern = cls._matches(name)
                if pattern:
                    path = os.path.join(parent, name)
                    found.append((pattern, path, _size(path)))
        return found

    @classmethod
    def run(cls, root: str, confirmed: bool) -> int:
        """List what would go; delete it only with `--yes`."""
        if ":" in root:
            print(f"`{root}` names a remote path. `clean` is local-only: it deletes, and a "
                  "delete walk over ssh is the one place a mistyped path is expensive.\n"
                  "Mount the card and give it a local path.")
            return 1
        if os.path.abspath(root) == os.sep:
            print("refusing to clean the root of the filesystem.")
            return 1
        if not os.path.isdir(root):
            print(f"`{root}` is not a directory.")
            return 1

        found = cls.find(root)
        if not found:
            print(f"{root}: nothing macOS left behind.")
            return 0

        by_pattern: dict[str, list[int]] = {}
        for pattern, _path, size in found:
            by_pattern.setdefault(pattern, []).append(size)
        total = sum(size for _p, _path, size in found)

        print(f"{root} holds {len(found)} things macOS left behind, {_human(total)}:")
        for pattern in MACOS_DROPPINGS:
            sizes = by_pattern.get(pattern)
            if sizes:
                print(f"  {pattern:<18} {len(sizes):>5}  {_human(sum(sizes))}")

        if not confirmed:
            # Every path, not a sample: this is the only chance to see what would go, and a
            # truncated list is how a surprise gets through.
            print()
            for _pattern, path, _size in found:
                print(f"  {path}")
            print("\nAdd --yes to remove them.")
            return 1

        removed = failed = 0
        for _pattern, path, _size in found:
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
                removed += 1
            except FileNotFoundError:
                # Already gone -- a directory removed above may have carried it.
                removed += 1
            except OSError as error:
                failed += 1
                print(f"  could not remove {path}: {error}")
        print(f"{root}: removed {removed} of {len(found)}, {_human(total)}"
              + (f"; {failed} failed" if failed else ""))
        return 1 if failed else 0


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _tree_bytes(path: str) -> int:
    total = 0
    for parent, _directories, files in os.walk(path):
        total += sum(_size(os.path.join(parent, name)) for name in files)
    return total


def _human(count: int) -> str:
    """Bytes as a person reads them. Decimal, to match `du -h --si` and the card's label."""
    size = float(count)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1000 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000
    return f"{size:.1f} GB"


class LibraryLayoutFactory:
    """Every library layout with a document under `discovered/library_layouts/`.

    A registry of classes until 2026-09-21. Nothing is left to register: a library layout is a
    document, and adding one means adding a file, not a class.
    """

    @classmethod
    def create(cls, name: str, destination_dir: str) -> LibraryLayout | None:
        """Build a library layout by name, or None for a name with no document.

        A document that is there but does not load, or breaks the format's rules, raises
        DocumentError saying what is wrong. Returning None for it too reported a layout listed
        as available as "not a library layout".
        """
        key = name.lower()
        if key not in documents.names():
            return None
        document = documents.load(key)
        try:
            problems = documents.problems_with(key, document)
        except (TypeError, AttributeError) as error:
            # The fields `LibraryLayout` reads are type-checked by name; the scan's own fields
            # under `source` are not, and one of the wrong type surfaces here.
            raise documents.DocumentError(
                f"{documents.path_for(key)} has a field of the wrong type: {error}") from None
        if problems:
            raise documents.DocumentError(
                f"{documents.path_for(key)} breaks the layout format's rules:\n  "
                + "\n  ".join(problems))
        return LibraryLayout(key, destination_dir, document)

    @classmethod
    def available_library_layouts(cls) -> list[str]:
        """Every library layout's name, for the help text and the unknown-layout message."""
        return documents.names()


def resolve_systems(selector: str) -> list[System] | None:
    """Resolve a selector to systems: a preset name or a single System value."""
    systems = SystemPresetCatalogue.resolve(selector)
    if systems is not None:
        return systems
    try:
        return [System(selector)]
    except ValueError:
        return None


def _resolve_or_report(selector: str) -> list[System] | None:
    """Resolve a selector, printing what was on offer when it does not match.

    Both call sites had their own copy of this message and both listed only systems, so a
    mistyped preset name was answered with 50 system names and no presets.
    """
    resolved = resolve_systems(selector)
    if resolved is None:
        print(f"{selector} is not a supported preset or system.")
        try:
            print(f"Presets: {', '.join(SystemPresetCatalogue.names())}, {ALL_SYSTEMS}")
        except SystemPresetError as error:
            print(f"Presets: unavailable ({error})")
        print(f"Systems: {', '.join(s.value for s in System)}")
    return resolved


# The three copy phases, in the order they have always run, keyed by the name `--only`
# accepts. A map rather than three calls so the phases stay visibly parallel and the
# flag's choices cannot drift from what it actually controls.
COPY_PHASES: dict[str, str] = {
    "bios": "copy_bios_files",
    "roms": "copy_rom_files",
    "media": "copy_scraped_media_files",
}
