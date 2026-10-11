"""Library layouts: where a platform keeps BIOS, ROMs and artwork.

`LibraryLayout` answers, per System, which directories hold its ROMs, its BIOS and its artwork
under a root -- **one class driven by a document**, not twelve classes carrying hand-written
tables. The documents are `discovered/library_layouts/<name>.json` (`documents.py`); this module is
the behaviour that reads them.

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


class LibraryLayout:
    """One library layout, read from its document.

    Concrete, not abstract. It was an ABC with eleven subclasses when each layout carried its
    own table and its own path arithmetic; now the only thing that differs between layouts is
    data, so a subclass would be a class body with nothing in it.
    """

    def __init__(self, name: str, destination_dir: str, document: dict):
        self._name = name
        self._destination_dir = destination_dir
        self._document = document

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

