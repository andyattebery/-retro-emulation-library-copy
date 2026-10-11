"""Library layouts: where a platform keeps BIOS, ROMs and artwork.

`LibraryLayout` answers, per System, which directories hold its ROMs, its BIOS and its artwork
under a root -- **one class driven by a document**, not twelve classes carrying hand-written
tables. The documents are `discovered/library_layouts/<name>.json` (`documents.py`); this module is
the behaviour that reads them, and what `copy-library` and provisioning import.

`EsDeLibraryLayout` and `AndroidLibraryLayout` are named classes because both programs must
agree on them: `copy-library` creates these folders on a card and `provision-handheld` addresses
RetroArch's per-system overrides, shaders and remaps by the same folder names (`content_dir_for`),
so a mismatch means a file written somewhere RetroArch never looks. They are thin — a name and a
document — and the other ten layouts need no class at all.

Why this is data: until 2026-09-21 the tables were twelve classes across this module's
predecessor and `library/copying.py`, and nothing checked any against the platforms themselves. Three were aliases upstream contradicts —
Knulli reusing Batocera's table object, Rocknix and RetroDeck reaching for ES-DE's — and Onion and
Spruce were a copy of each other differing in two values.
"""

from pathlib import PurePosixPath
from typing import Protocol

from library.library_layouts import documents
from library.systems import System


class ArtworkSource(Protocol):
    """The one thing a library layout asks of a source configuration.

    A protocol rather than the concrete `SourceConfig`, which is built only in `copy-library`.
    Naming that class here would point an import from this module back at a program that imports
    it — exactly the arrow this file exists to remove — and leaving the annotation as an
    unresolvable string would tell a reader nothing.
    """

    @property
    def esde_artwork_dir(self) -> str: ...

    @property
    def batocera_artwork_dir(self) -> str: ...


class _SystemDirs:
    """`ROMS_SUBDIRS` on the class as well as on an instance: System -> its ROM dir names.

    A plain `@property` would serve `EsDeLibraryLayout("/card").ROMS_SUBDIRS` and hand back a
    property object for `EsDeLibraryLayout.ROMS_SUBDIRS` — and the class form is the one the
    provisioner uses: its `adopt.match_system_presets` scores a card's folders against
    `EsDeLibraryLayout.ROMS_SUBDIRS` without instantiating anything, and three tests read it the
    same way. It was a class constant until the tables moved into the store, so a descriptor is
    what keeps that spelling honest while the document stays the single source.
    """

    def __get__(self, instance, owner) -> dict[System, list[str]]:
        holder = instance if instance is not None else owner("/")
        return holder._dirs


class LibraryLayout:
    """One library layout, read from its document.

    Concrete, not abstract. It was an ABC with eleven subclasses when each layout carried its
    own table and its own path arithmetic; now the only thing that differs between layouts is
    data, so a subclass would be a class body with nothing in it.
    """

    def __init__(self, destination_dir: str, document: dict | None = None,
                 name: str | None = None):
        self._destination_dir = destination_dir
        self._name = name or self.NAME
        if document is None:
            document = documents.load(self._name)
        self._document = document

    # The subclasses that exist only to be named (the ES-DE and Android ones) say which document.
    NAME = ""

    @property
    def name(self) -> str:
        """The layout's own name, as `copy-library` prints it."""
        return self._document.get("label") or self._name

    @property
    def _dirs(self) -> dict[System, list[str]]:
        """System -> the ROM dirs mapped to it, for the systems this repo models.

        Keyed by `System` rather than by its value because that is what every caller wants, and
        because a value the enum does not know is a document that should have failed validation.
        """
        return {System(value): dirs
                for value, dirs in documents.dirs_for(self._document).items()}

    def _fill(self, template: str, system: System, dir: str = "") -> str:
        return documents.fill(template, self._destination_dir, dir=dir, system=system.value)

    def bios_directories(self, system: System) -> list[str]:
        """Every directory this layout's platform reads a system's BIOS from.

        A list, because one path cannot say what the sources say. ROCKNIX wants PlayStation 2's
        files under both `pcsx2/bios` and `aethersx2/bios` — two emulators each reading them, not
        a choice between them — and Onion wants Neo Geo's in its BIOS folder *and* with the ROMs.
        Everything is copied to every directory returned here.

        The system's own `bios_dirs` where it names any; otherwise the document's
        `default_bios_dir`. Empty when there is no default and the system names none: that is
        MinUI, whose `Bios/<TAG>` directories exist only for the systems it runs. A shared root
        would be wrong there — it would put every unlisted system's files in one heap.
        """
        entry = documents.systems(self._document).get(system.value) or {}
        default = self._document.get("default_bios_dir")
        named = entry.get("bios_dirs") or ([default] if default else [])
        found: list[str] = []
        for path in named:
            filled = self._fill(path, system)
            if filled not in found:
                found.append(filled)
        return found

    def roms_directories(self, system: System) -> list[str]:
        """Every dir this layout's platform reads a system's ROMs from; empty if it runs none.

        Several when several of the platform's dirs are mapped to the system: a copy goes into
        each, the way BIOS already goes to every directory `bios_directories` names.
        """
        return [self._fill(self._document["roms"], system, dir=name)
                for name in self._dirs.get(system, [])]

    def roms_directory(self, system: System) -> str | None:
        """The one dir a caller that can address only one gets, or None if there is none.

        Refuses a system mapped to several rather than picking: a caller that names one dir
        (RetroArch's per-system files, flycast's ROM path) would be right about one and silently
        wrong about the rest.
        """
        found = self.roms_directories(system)
        if len(found) > 1:
            raise ValueError(f"{system.value} has {len(found)} dirs on {self.name} "
                             f"({', '.join(found)}); this caller can address only one")
        return found[0] if found else None

    def scraped_media_dirs(self, system: System,
                           source_config: ArtworkSource) -> list[tuple[str, str]]:
        """(where the artwork comes from, where it lands), one pair per ROM dir mapped to the
        system; empty when this layout takes none."""
        source = self._document.get("media_source")
        if not source:
            return []
        # Both prefixed. The Batocera side read the *raw* field until 2026-09-21 while ES-DE read
        # the prefixed property, so with a remote source -- the default -- Batocera and Knulli
        # media copies were handed `/mnt/storage/...` with no `nas-01:`, and rsync looked for a
        # local path that does not exist. `SourceConfig.batocera_artwork_dir` had existed all
        # along with no callers.
        root = (source_config.esde_artwork_dir if source == "esde"
                else source_config.batocera_artwork_dir)
        # The NAS artwork tree is named by the platform's own dirs, so the dir's name is the key
        # on both sides.
        return [(str(PurePosixPath(root) / name),
                 self._fill(self._document["media"], system, dir=name))
                for name in self._dirs.get(system, [])]


class EsDeLibraryLayout(LibraryLayout):
    """ES-DE (https://www.es-de.org), the layout both programs address.

    Named rather than looked up by string because `provision-handheld` reaches for it directly:
    `adopt` scores a card's folders against `ROMS_SUBDIRS`, `apps/esde.py` writes `roms_root` into
    ES-DE's own `ROMDirectory` setting, and `configure.bios_source_dirs` instantiates it to find
    where `copy-library` left BIOS.
    """

    NAME = "esde"

    # System -> ES-DE ROM dirs. Upper-case, and readable on the class, because it was a class
    # constant until the tables moved into the store and the provisioner's `adopt.py` plus four tests
    # read it that way. Backed by the document, so nothing can hold a stale copy.
    ROMS_SUBDIRS = _SystemDirs()

    @property
    def roms_root(self) -> str:
        """The directory the per-system ROM dirs sit under.

        ES-DE's own `ROMDirectory` setting, and the value `%ROMPATH%` expands to —
        `es-app/src/SystemData.cpp:977-981` says an empty one falls back to a hardcoded default.
        Derived from the `roms` template by dropping its `{dir}`, so it cannot drift from the
        dirs `roms_directory` actually builds.
        """
        template = self._document["roms"]
        root = template.replace("/{dir}", "").replace("{dir}", "")
        return documents.fill(root, self._destination_dir)


class AndroidLibraryLayout(EsDeLibraryLayout):
    """ES-DE on Android, where BIOS is staged per system instead of shared.

    The ES-DE layout everywhere except BIOS, because that is the layout ES-DE on the device
    actually reads. BIOS differs because on Android nothing reads it: an app cannot see outside its
    own directories, so `provision-handheld` copies from here into each emulator's own BIOS folder.
    That makes this a staging area rather than something an emulator points at, and a staging area
    can be organised by system — after which only the systems an emulator runs need copying,
    instead of the whole 137M for an app that wants four megabytes of PS1 BIOS.

    No other layout can do this. Batocera, muOS, Onion, Rocknix and RetroDeck all read their
    BIOS directory directly, so subdividing it would hide every file from them. Hence a separate
    document rather than a change to `esde`.

    Its one BIOS dir, the default, is `{dst}/BIOS/{system}` — keyed by `System.value`, the wire
    format used for YAML keys, the CLI selector and `System(key)` round-trips — so it covers all 49
    systems whether or not ES-DE has a ROM dir for one. GameCube loses ES-DE's `GC` split for the
    same reason the rest is free: nothing reads this tree.
    """

    NAME = "android"


def content_dir_for(system: System) -> str:
    """The ROM folder name for a system, as the `esde` layout creates it.

    Reuses the ES-DE document rather than keeping a second table, so the two programs cannot
    disagree about where ROMs live. RetroArch addresses overrides, shaders and remaps by this
    folder name, so a mismatch means the file is written somewhere RetroArch never looks.

    The root passed to `EsDeLibraryLayout` is arbitrary: only the last path component is returned,
    so this does not reach for an Android storage constant it would otherwise have to import.
    """
    roms_dir = EsDeLibraryLayout("/").roms_directory(system)   # refuses a system with several
    if roms_dir is None:
        raise ValueError(
            f"{system.value} has no ES-DE ROM directory in discovered/library_layouts/esde.json, "
            "so it has no content directory to address"
        )
    return PurePosixPath(roms_dir).name
