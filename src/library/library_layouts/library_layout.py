"""Library layouts: where a platform keeps BIOS, ROMs and artwork.

`LibraryLayout` answers, per System, which directories hold its ROMs, its BIOS and its artwork
under a root -- **one class driven by a document**, not twelve classes carrying hand-written
tables. The documents are `discovered/library_layouts/<name>.json` (`documents.py`); this module is
the behaviour that reads them.

Why this is data: as twelve hand-written classes, nothing checked any table against the platforms
themselves. Three were aliases upstream contradicts -- Knulli reusing Batocera's table object,
Rocknix and RetroDeck reaching for ES-DE's -- and Onion and Spruce were a copy of each other
differing in two values.
"""

from library.library_layouts import documents
from library.library_layouts.documents import DocumentError
from library.systems import System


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

    @property
    def media_source(self) -> str:
        """The artwork tree on the source this layout takes media from, `esde` or `batocera`;
        empty for none."""
        return self._document.get("media_source") or ""

    def media_dirs(self, system: System) -> list[tuple[str, str]]:
        """(the dir's name in the artwork tree, where its media lands), one pair per ROM dir
        mapped to the system; empty when this layout takes no media.

        The tree's dir is looked up by this layout's own name for the ROM dir. That is right for
        `esde` and `batocera`, whose trees these are; a layout borrowing a tree assumes it names
        its dirs the same way, which nothing checks.
        """
        if not self.media_source:
            return []
        return [(name, self._fill(self._document["media"], system, dir=name))
                for name in self._dirs.get(system, [])]


def layout_names() -> list[str]:
    """Every library layout with a document."""
    return documents.names()


def open_layout(name: str, destination_dir: str) -> LibraryLayout:
    """The layout a name names, its document loaded and checked, filling paths under
    `destination_dir`. Adding a layout means adding a document, not a class."""
    key = name.lower()
    if key not in documents.names():
        raise DocumentError(f"{name} is not a library layout.\n"
                            f"Available: {', '.join(documents.names())}")
    return LibraryLayout(key, destination_dir, documents.load(key))

