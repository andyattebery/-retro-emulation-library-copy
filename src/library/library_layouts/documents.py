"""The library-layout documents: `discovered/library_layouts/<name>.json`, read and checked.

A document says where one platform keeps each system's ROMs, BIOS and artwork, and where in the
platform's own source that was read. Nothing in this repo writes one. It has three parts, kept
apart:

- **`source`**: everything the scan needed to read the platform -- its release (the repo, the host,
  the ref) and its `reads`, in order: the config files, then the source code, then the docs, each
  saying which files and how to read them -- and the commits the last scan read. Everything about
  reading a platform that can change is here, with a `note` saying why it is what it is, so
  moving to a new release is editing the JSON.
- **The facts**, which the scan wrote: `rom_dirs`, every ROM dir the reads state, each with the
  read and the line it was read from; and `bios_dirs`, every BIOS dir, each a claim saying how it
  was established:
  - `from: "source"` with a `read` and an `at`: read by the scan from the platform's config or code;
  - `from: "docs"` with a `read`, an `at` and the `quote`: read by the scan from the platform's
    documentation, which is edited without a release, so the sentence comes too;
  - `from: "docs"` with a `repo`, a `commit`, an `at` and the `quote`, and no `read`: transcribed
    by hand from documentation no read covers;
  - `from: "owner"` with a `basis`: a person decided it, because upstream states nothing.
- **The mapping**, `systems`, which `match` wrote: keyed by this repo's System, the ROM
  dirs its files go into and the BIOS dirs it reads. A judgement -- upstream says `snes`, only
  this repo knows that is `nintendo_snes` -- so it carries no claim. ROM dirs and BIOS dirs are
  mapped separately, because one BIOS dir can serve several systems (Batocera's `bios/dc` is
  Dreamcast's, NAOMI's and Atomiswave's) and a system can read several.

`copy-library` reads only the mapping and the templates beside it (`roms`, `media`,
`media_source`, `default_bios_dir`, `label`), asking per System through `LibraryLayout`
(`library_layout.py`), and checks only those. `source` and the facts are kept as written: they are
what a scan needs to read the platform again, and nothing here enforces their format.
"""

import json
import re
from pathlib import Path, PurePosixPath

from library.errors import LibraryError, read_text
from library.paths import LIBRARY_LAYOUT_DIR
from library.systems import System

# Bumped only for a change that would make an older reader *misread* a document; a new optional
# field is not one. 4 kept the facts (`rom_dirs`, `bios_dirs`) apart from the mapping
# (`systems`). 5 put everything `scan` reads into `source`, and lets a system name BIOS dirs
# without ROM dirs. 6 made `source` a list of reads -- config, code and docs -- and a scanned dir
# names the read it came from.
FORMAT = 6

# Where a library layout takes scraped media from. Three shapes, because the copier has three:
# ES-DE's own downloaded_media tree, Batocera's images-beside-the-ROMs convention, and nothing.
MEDIA_SOURCES = ("esde", "batocera")

# The placeholders a template may use, which `fill` replaces; anything else would be left in the
# path literally. The ROM and artwork templates take the root a person passes and the ROM dir's
# own name; a BIOS dir takes the root and the System value, because it is a path for systems, not
# for a ROM dir.
ROM_PLACEHOLDERS = ("{dst}", "{dir}")
BIOS_PLACEHOLDERS = ("{dst}", "{system}")

# The top-level fields copy-library reads that hold one string each.
STRING_FIELDS = ("label", "roms", "media", "media_source", "default_bios_dir", "based_on")


class DocumentError(LibraryError):
    """A library-layout document problem, named precisely enough to fix without guessing."""


def path_for(library_layout: str) -> Path:
    """The document file for a library layout. The file name is the layout's name."""
    return LIBRARY_LAYOUT_DIR / f"{library_layout}.json"


def names() -> list[str]:
    """Every library layout with a document, in the order `copy-library` offers them."""
    if not LIBRARY_LAYOUT_DIR.is_dir():
        return []
    return sorted(p.stem for p in LIBRARY_LAYOUT_DIR.glob("*.json") if p.is_file())


def load(library_layout: str) -> dict:
    """One library layout's document, checked, with its `based_on` base merged in.

    The base is checked as written, against its own file, before it is merged; the result is then
    checked against the document's file. Merging first meant a malformed base crashed the merge,
    and a base's problem was reported against the document that named it.

    A document `based_on` another takes the base's fields and each system's `rom_dirs`, under its
    own label, BIOS dirs and anything else it states. The base's BIOS dirs, its default and every
    system's `bios_dirs` are the base's claims about the base's tree, so none is carried over --
    `android` is ES-DE's dirs with BIOS per system, and ES-DE's arcade BIOS sitting with the ROMs is
    exactly what Android does not do.
    """
    document = _read(library_layout)
    base_name = document.get("based_on")
    if base_name is None:
        _check(library_layout, document)
        return document
    if not isinstance(base_name, str) or not base_name:
        raise DocumentError(f"{path_for(library_layout)} `based_on` must name a document")
    base = _read(base_name)
    if "based_on" in base:
        raise DocumentError(f"{path_for(library_layout)} is based on `{base_name}`, which is "
                            "itself based on another; one level only")
    _check(base_name, base)
    merged = {key: value for key, value in base.items()
              if key not in ("systems", "bios_dirs", "default_bios_dir")}
    merged["systems"] = {system: {"rom_dirs": list(entry["rom_dirs"])}
                         for system, entry in systems(base).items() if entry.get("rom_dirs")}
    merged.update(document)
    _check(library_layout, merged)
    return merged


def _read(library_layout: str) -> dict:
    """The document as written: a JSON object of this reader's format."""
    path = path_for(library_layout)
    try:
        document = json.loads(read_text(path, DocumentError))
    except json.JSONDecodeError as error:
        raise DocumentError(f"{path} is not valid JSON: {error}") from None
    if not isinstance(document, dict):
        raise DocumentError(f"{path} is not a JSON object")
    if document.get("format") != FORMAT:
        raise DocumentError(
            f"{path} is format {document.get('format')!r}; this reader is format {FORMAT}")
    return document


def _check(library_layout: str, document: dict) -> None:
    problems = problems_with(library_layout, document)
    if problems:
        raise DocumentError(f"{path_for(library_layout)} breaks the layout format's rules:\n  "
                            + "\n  ".join(problems))


# ---------------------------------------------------------------------------------------------
# Reading a document


def systems(document: dict) -> dict[str, dict]:
    """The mapping: System value -> its `rom_dirs` and its `bios_dirs`, either or both."""
    return document.get("systems") or {}


def dirs_for(document: dict) -> dict[str, list[str]]:
    """`System.value` -> the ROM dirs mapped to it, for every system mapped to one. The lookup
    the copier makes: a system goes into every dir mapped to it, and a dir takes every system
    mapped to it."""
    return {system: list(entry["rom_dirs"])
            for system, entry in systems(document).items() if entry.get("rom_dirs")}


def fill(template: str, destination_dir: str, dir: str = "", system: str = "") -> str:
    """One path template, filled.

    `str.format` is deliberately not used: a Windows-style destination or a dir name holding a
    brace would raise or be silently reinterpreted, and these strings come from upstream
    repositories rather than from this repo.
    """
    for placeholder, value in (("{dst}", destination_dir), ("{dir}", dir), ("{system}", system)):
        template = template.replace(placeholder, value)
    # Normalised through `PurePosixPath`, which collapses a "." component and a doubled slash.
    return str(PurePosixPath(template))


# ---------------------------------------------------------------------------------------------
# The rules for what copy-library reads


def problems_with(library_layout: str, document: dict) -> list[str]:
    """Everything wrong with the fields copy-library reads, all of it, rather than the first.

    A field of the wrong type is reported and its own rules skipped, so one problem does not hide
    another.
    """
    name = library_layout
    found: list[str] = []
    for key in STRING_FIELDS:
        if key in document and not isinstance(document[key], str):
            found.append(f"{name} `{key}` must be a string")

    roms = document.get("roms")
    if roms is None:
        found.append(f"{name} has no `roms` template")
    elif isinstance(roms, str):
        if "{dir}" not in roms:
            found.append(f"{name} `roms` names no {{dir}}, so every system would share a dir")
        _check_template(f"{name} `roms`", roms, ROM_PLACEHOLDERS, found)

    media_source = document.get("media_source")
    if isinstance(media_source, str) and media_source and media_source not in MEDIA_SOURCES:
        found.append(f"{name} `media_source` is {media_source!r}; "
                     f"expected one of {', '.join(MEDIA_SOURCES)} or empty")
    if isinstance(media_source, str) and media_source and not document.get("media"):
        found.append(f"{name} names a media source but no `media` destination template")
    if isinstance(document.get("media"), str):
        _check_template(f"{name} `media`", document["media"], ROM_PLACEHOLDERS, found)
    if isinstance(document.get("default_bios_dir"), str):
        _check_template(f"{name} `default_bios_dir`", document["default_bios_dir"],
                        BIOS_PLACEHOLDERS, found)

    mapping = document.get("systems")
    if mapping is not None and not isinstance(mapping, dict):
        found.append(f"{name} `systems` must be an object")
        mapping = {}
    known_systems = {system.value for system in System}
    for system, entry in (mapping or {}).items():
        where = f"{name} systems.{system}"
        if system not in known_systems:
            found.append(f"{where} is not a system")
        if not isinstance(entry, dict):
            found.append(f"{where} must be an object")
            continue
        if "rom_dirs" not in entry and "bios_dirs" not in entry:
            found.append(f"{where} names no ROM dir and no BIOS dir")
        for dir_name in _strings(f"{where}.rom_dirs", entry, "rom_dirs", found):
            path = PurePosixPath(dir_name)
            if path.is_absolute() or ".." in path.parts or not path.parts:
                found.append(f"{where}.rom_dirs names `{dir_name}`, which is not a dir under the "
                             "layout's root")
        for bios_dir in _strings(f"{where}.bios_dirs", entry, "bios_dirs", found):
            _check_template(f"{where}.bios_dirs `{bios_dir}`", bios_dir, BIOS_PLACEHOLDERS, found)
    return found


def _strings(where: str, entry: dict, key: str, found: list[str]) -> list[str]:
    """`entry[key]` when it is a non-empty list of non-empty strings; otherwise a problem and []."""
    if key not in entry:
        return []
    listed = entry[key]
    if (not isinstance(listed, list) or not listed
            or not all(isinstance(item, str) and item for item in listed)):
        found.append(f"{where} must be a non-empty list of names")
        return []
    return listed


def _check_template(where: str, template: str, allowed: tuple[str, ...],
                    found: list[str]) -> None:
    """A placeholder `fill` does not know, or one this kind of path cannot use, would be left in
    the path literally or filled with nothing."""
    unknown = sorted(set(re.findall(r"\{[^{}]*\}", template)) - set(allowed))
    if unknown:
        found.append(f"{where} uses {', '.join(unknown)}; it may use {', '.join(allowed)}")
