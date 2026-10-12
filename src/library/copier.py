"""The copy: BIOS, then ROMs, then media, for each selected system, into one library layout."""

from collections.abc import Callable
from pathlib import PurePosixPath

from library.library_layouts import LibraryLayout
from library.source_config import SourceConfig
from library.systems import System
from library.transport import Rsync


class FileCopier:
    """Copies a selection's BIOS, ROMs and media from the NAS into a library layout."""

    def __init__(self, layout: LibraryLayout, source_config: SourceConfig, rsync: Rsync,
                 variants: dict[System, str] | None = None,
                 origins: dict[System, str] | None = None):
        self._layout = layout
        self._source = source_config
        self._rsync = rsync
        # Which source directory each system is taken from, where its entry offers more than one,
        # and where each choice came from -- per system, because a preset can choose for one
        # system while `--rom-variant` chooses for another in the same run.
        self._variants = variants or {}
        self._origins = origins or {}

    def copy_bios(self, systems: list[System]) -> None:
        """Every BIOS directory the layout's platform reads, for each system with BIOS."""
        for system in systems:
            source = self._source.bios_dir(system)
            if source is None:
                continue
            # Every directory, not the first. ROCKNIX reads PlayStation 2's BIOS from both
            # `pcsx2/bios` and `aethersx2/bios`, so copying to one leaves the other emulator
            # without it.
            for destination in self._layout.bios_directories(system):
                self._rsync.copy(source + "/", destination + "/")

    def copy_roms(self, systems: list[System]) -> None:
        """Each system's chosen ROM directory, into every folder the layout maps to it."""
        for system in systems:
            variant = self._variants.get(system)
            source = self._source.rom_dir(system, variant)
            if source is None:
                print(f"No source ROMS for {system.value}.")
                continue
            # Report a choice, never a default. The rsync line below names the directory; this
            # names why it was picked, and is flushed to land beside it.
            if not self._source.is_default_variant(system, variant):
                origin = self._origins.get(system, "chosen")
                print(f"{system.value}: `{variant}` set ({origin})", flush=True)
            destinations = self._layout.roms_directories(system)
            if not destinations:
                print(f"No destination directory for {system.value} on {self._layout.name}.")
                continue
            # One folder can take several systems (rsync without --delete leaves the others'
            # files alone), and one system can go to several folders.
            for destination in destinations:
                self._rsync.copy(source + "/", destination)

    def copy_media(self, systems: list[System]) -> None:
        """Each system's scraped media, from the artwork tree the layout names."""
        if not self._layout.media_source:
            return
        root = self._source.artwork_root(self._layout.media_source)
        for system in systems:
            # Artwork for games that are not on the card, so nothing to show it beside.
            if not self._source.has_roms(system):
                continue
            for name, destination in self._layout.media_dirs(system):
                self._rsync.copy(str(PurePosixPath(root) / name) + "/", destination + "/")


# The three phases, in the order they run, keyed by the name `--only` accepts, so the flag's
# choices cannot drift from what it controls.
PHASES: dict[str, Callable[[FileCopier, list[System]], None]] = {
    "bios": FileCopier.copy_bios,
    "roms": FileCopier.copy_roms,
    "media": FileCopier.copy_media,
}
