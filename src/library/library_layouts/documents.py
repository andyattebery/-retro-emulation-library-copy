"""The library-layout documents: `discovered/library_layouts/<name>.json`, read, written and checked.

A document says where one platform keeps each system's ROMs, BIOS and artwork, and where in the
platform's own source that was read. It has three parts, kept apart:

- **`source`**: everything `scan` needs to read the platform -- its release (the repo, the host,
  the ref) and its `reads`, in order: the config files, then the source code, then the docs, each
  saying which files and how to read them -- and the commits the last scan read. Everything about
  reading a platform that can change is here, with a `note` saying why it is what it is, so
  moving to a new release is editing the JSON.
- **The facts**, which `scan` writes: `rom_dirs`, every ROM dir the reads state, each with the
  read and the line it was read from; and `bios_dirs`, every BIOS dir, each a claim saying how it
  was established:
  - `from: "source"` with a `read` and an `at`: read by `scan` from the platform's config or code;
  - `from: "docs"` with a `read`, an `at` and the `quote`: read by `scan` from the platform's
    documentation, which is edited without a release, so the sentence comes too;
  - `from: "docs"` with a `repo`, a `commit`, an `at` and the `quote`, and no `read`: transcribed
    by hand from documentation no read covers;
  - `from: "owner"` with a `basis`: a person decided it, because upstream states nothing.
- **The mapping**, `systems`, which only `match` writes: keyed by this repo's System, the ROM
  dirs its files go into and the BIOS dirs it reads. A judgement -- upstream says `snes`, only
  this repo knows that is `nintendo_snes` -- so it carries no claim. ROM dirs and BIOS dirs are
  mapped separately, because one BIOS dir can serve several systems (Batocera's `bios/dc` is
  Dreamcast's, NAOMI's and Atomiswave's) and a system can read several.

Every reader of a document -- `copy-library` and provisioning -- asks per System, through
`LibraryLayout` (`library_layout.py`). Nothing this module imports fetches anything.
"""

import json
import re
from pathlib import PurePosixPath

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

# How a claim was established. `source` must carry an `at`; `owner` must carry a `basis`; `docs`
# must carry `repo`, `commit`, `at` and the `quote` it was read from.
ORIGINS = ("source", "owner", "docs")

# What a `docs` claim carries beyond `from`. The `quote` is the load-bearing one: a documentation
# page is edited without a release note or a tag, so a claim that does not carry the words it was
# read from cannot be re-checked once the page moves. A `source` claim needs no quote because
# `source.commit` pins the repository and the `at` names a line in it. A docs claim `scan` wrote
# names its `read`, which holds the repo and the commit.
DOCS_EVIDENCE = ("repo", "commit", "at", "quote")

# What a document's `source` must name before `scan` can read it: the release, and what to read
# in it. A scanned one also has the `commit` the scan read.
SOURCE_REQUIRED = ("repo", "host", "ref")

# The kinds of read, in the order a document lists them. The order is the citation order: a dir
# several reads state is cited to the first, so what runs (config, code) is cited ahead of what
# describes it (docs). A docs read's dirs are `from: docs` and carry the line they were read from.
READ_KINDS = ("config", "code", "docs")

# What a pattern's `dir` is: a ROM dir's name, or a BIOS dir's path.
PATTERN_FOR = ("rom", "bios")

# A read's name is also its fixture folder, so it is a plain lower-case slug.
READ_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# The placeholders a template may use, which `fill` replaces; anything else would be left in the
# path literally. The ROM and artwork templates take the root a person passes and the ROM dir's
# own name; a BIOS dir takes the root and the System value, because it is a path for systems, not
# for a ROM dir.
ROM_PLACEHOLDERS = ("{dst}", "{dir}")
BIOS_PLACEHOLDERS = ("{dst}", "{system}")


class DocumentError(ValueError):
    """A library-layout document problem, named precisely enough to fix without guessing."""


def path_for(library_layout: str) -> "PurePosixPath | object":
    """The document file for a library layout. The file name is the layout's name."""
    return LIBRARY_LAYOUT_DIR / f"{library_layout}.json"


def names() -> list[str]:
    """Every library layout with a document, in the order `copy-library` offers them."""
    if not LIBRARY_LAYOUT_DIR.is_dir():
        return []
    return sorted(p.stem for p in LIBRARY_LAYOUT_DIR.glob("*.json"))


def load(library_layout: str, resolve: bool = True) -> dict:
    """One library layout's document, or a named error.

    With `resolve`, a document `based_on` another is returned whole: the base's ROM dirs, its
    `source` and each system's `rom_dirs`, under this document's own label, BIOS dirs and anything
    else it states. The base's BIOS dirs, its default and every system's `bios_dirs` are the
    base's claims about the base's tree, so none is carried over -- `android` is ES-DE's dirs with
    BIOS staged per system, and ES-DE's arcade BIOS sitting with the ROMs is exactly what Android
    does not do. Without `resolve` it is the file as written, which is what a writer must edit.
    """
    path = path_for(library_layout)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise DocumentError(
            f"no library-layout document at {path}; "
            f"known layouts: {', '.join(names()) or '(none)'}"
        ) from None
    except json.JSONDecodeError as error:
        raise DocumentError(f"{path} is not valid JSON: {error}") from None

    if document.get("format") != FORMAT:
        raise DocumentError(
            f"{path} is format {document.get('format')!r}; this reader is format {FORMAT}"
        )
    base_name = document.get("based_on")
    if not resolve or not base_name:
        return document
    base = load(base_name, resolve=False)
    if base.get("based_on"):
        raise DocumentError(f"{path} is based on `{base_name}`, which is itself based on "
                            "another; one level only")
    merged = {key: value for key, value in base.items()
              if key not in ("systems", "bios_dirs", "default_bios_dir")}
    merged["systems"] = {system: {"rom_dirs": list(entry["rom_dirs"])}
                         for system, entry in systems(base).items() if entry.get("rom_dirs")}
    merged.update(document)
    return merged


def save(library_layout: str, document: dict) -> None:
    """Write a document, sorted and newline-terminated so a rescan diffs as content only."""
    path = path_for(library_layout)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# What each field takes, carried in the skeleton `new` writes, because JSON has no comments. The
# person writing a document replaces each with why that document's values are what they are.
DOCUMENT_NOTE = (
    "Replace this note with anything a reader needs to know about this layout. The fields: "
    "label: the platform's name, as copy-library prints it. "
    "roms: where a ROM dir is, {dst} being the root passed to copy-library and {dir} a rom_dirs "
    "key, e.g. {dst}/roms/{dir}. "
    "media_source: which artwork tree on the NAS to copy, esde or batocera, or empty for none. "
    "media: where artwork lands, the same placeholders as roms. "
    "based_on: another layout whose ROM dirs and ROM mapping this one takes, as android takes "
    "esde's; such a document states no source or rom_dirs. "
    "rom_dirs: written by scan. "
    "bios_dirs: scan writes the ones its reads state; add one from docs no read covers "
    "({from: docs, repo, commit, at, quote}) or a person's decision ({from: owner, basis}) by "
    "hand. A path may use {dst} and {system}, the System value. "
    "default_bios_dir: the bios_dirs key a system that names none of its own gets; empty for "
    "none. "
    "systems: written by match, System value -> its rom_dirs and bios_dirs."
)
SOURCE_NOTE = (
    "Replace this note with why the source is read this way: why this release, why these reads, "
    "why each read's ref. The fields: "
    "repo: owner/name on the host, the platform's release. "
    "host: github.com, gitlab.com, or a Forgejo host. "
    "ref: the release's tag or branch; a tag stays put, a branch moves on every scan; "
    "`scan --ref` replaces it. "
    "commit: written by scan, what it read. "
    "reads: what scan reads, config files first, then source code, then docs; a dir several "
    "reads state is cited to the first. Each read: "
    "name: unique, and its fixture folder; "
    "kind: config, code or docs; "
    "repo, host, ref: only where the read is not in the release's repo, or not at its ref "
    "(scan writes that read's commit); "
    "paths: files to read, one ending in / meaning every file in that directory; "
    "trees: directories whose subdirectories' names are the dirs; "
    "tree_prefix and tree_suffix: walk the repository for files under the prefix ending in the "
    "suffix (either alone: a suffix alone walks the whole repository); exclude: a regex of paths "
    "to skip; "
    "rom_reader: a name in ROM_READERS (src/emulation/library_layouts/readers.py); "
    "bios_reader: a name in BIOS_READERS, with bios_root, where its dirs sit, e.g. {dst}/bios; "
    "patterns: [{regex, dir, for}], a regex run on every line, dir the folder it states built "
    "from the groups ({1}) or fixed, for rom or bios, and optionally section, a regex of the "
    "Markdown heading under which it applies. A ROM dir is a name; a BIOS dir is a path under "
    "{dst}."
)


def skeleton() -> dict:
    """A document with every field and nothing in it, which `new` writes. This is the schema."""
    return {
        "format": FORMAT,
        "label": "",
        "based_on": "",
        "roms": "",
        "media_source": "",
        "media": "",
        "source": {
            "repo": "", "host": "github.com", "ref": "", "commit": "",
            "note": SOURCE_NOTE,
            "reads": [{
                "name": "", "kind": "config",
                "paths": [], "trees": [], "tree_prefix": "", "tree_suffix": "", "exclude": "",
                "rom_reader": "", "bios_reader": "", "bios_root": "", "patterns": [],
            }],
        },
        "rom_dirs": {},
        "bios_dirs": {},
        "default_bios_dir": "",
        "systems": {},
        "note": DOCUMENT_NOTE,
    }


# ---------------------------------------------------------------------------------------------
# Reading a document


def rom_dirs(document: dict) -> dict[str, dict]:
    """Every ROM dir upstream declares, mapped or not."""
    return document.get("rom_dirs") or {}


def bios_dirs(document: dict) -> dict[str, dict]:
    """Every BIOS dir, keyed by its path, with the claim that established it."""
    return document.get("bios_dirs") or {}


def systems(document: dict) -> dict[str, dict]:
    """The mapping: System value -> its `rom_dirs` and its `bios_dirs`, either or both."""
    return document.get("systems") or {}


def reads(source: object) -> list[dict]:
    """A `source` block's reads, in the order `scan` runs them; `[]` for a malformed block."""
    listed = source.get("reads") if isinstance(source, dict) else None
    return [read for read in listed if isinstance(read, dict)] if isinstance(listed, list) else []


def is_scanned(claim: dict) -> bool:
    """Whether `scan` wrote a BIOS dir's claim, and so a rescan replaces it. A person's claim --
    `owner`, or `docs` transcribed by hand -- names no read, and only a person removes it."""
    return claim.get("from") == "source" or bool(claim.get("read"))


def dirs_for(document: dict) -> dict[str, list[str]]:
    """`System.value` -> the ROM dirs mapped to it, for every system mapped to one. The lookup
    the copier makes: a system goes into every dir mapped to it, and a dir takes every system
    mapped to it."""
    return {system: list(entry["rom_dirs"])
            for system, entry in systems(document).items() if entry.get("rom_dirs")}


def unmatched(document: dict) -> list[str]:
    """ROM dirs no system of ours is mapped to."""
    named = {name for entry in systems(document).values() for name in entry.get("rom_dirs") or ()}
    return sorted(name for name in rom_dirs(document) if name not in named)


def unmatched_bios(document: dict) -> list[str]:
    """BIOS dirs no system names, other than the default, which every unnamed system gets."""
    named = {path for entry in systems(document).values() for path in entry.get("bios_dirs") or ()}
    named.add(document.get("default_bios_dir") or "")
    return sorted(path for path in bios_dirs(document) if path not in named)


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
# Validation


def _check_read_named(where: str, row: dict, kinds: dict[str, str], problems: list[str]) -> None:
    """A row or claim `scan` wrote names one of the document's reads, and its origin is that
    read's: `docs` for a docs read, with the line it quotes; `source` for config and code."""
    name = row.get("read")
    if name not in kinds:
        problems.append(f"{where} names read `{name}`, which is not one of the document's reads")
        return
    wanted = "docs" if kinds[name] == "docs" else "source"
    if "from" in row and row["from"] != wanted:
        problems.append(f"{where} is `from: {row['from']}` from the {kinds[name]} read `{name}`; "
                        f"a {kinds[name]} read's claims are `from: {wanted}`")
    if wanted == "docs" and not row.get("quote"):
        problems.append(f"{where} was read from the docs read `{name}` with no `quote`: a page "
                        "changes without a release, so the line comes too")


def _check_claim(where: str, claim: dict, kinds: dict[str, str], problems: list[str]) -> None:
    """A claim states how it was established, and carries the evidence that kind requires."""
    origin = claim.get("from")
    if origin not in ORIGINS:
        problems.append(f"{where} has `from: {origin!r}`; expected one of {', '.join(ORIGINS)}")
        return
    if origin in ("source", "docs") and not claim.get("at"):
        problems.append(f"{where} is `from: {origin}` with no `at`: nothing says where it was read")
    if claim.get("read"):
        _check_read_named(where, claim, kinds, problems)
    elif origin == "source":
        problems.append(f"{where} is `from: source` and names no read: nothing says what scan "
                        "read it from")
    if origin == "owner" and not claim.get("basis"):
        problems.append(f"{where} is `from: owner` with no `basis`: nothing says who decided it")
    if origin == "docs" and not claim.get("read"):
        missing = [field for field in DOCS_EVIDENCE if not claim.get(field)]
        if missing:
            problems.append(
                f"{where} is `from: docs` with no {', '.join(f'`{f}`' for f in missing)}: a "
                "documented claim carries the repository, the commit, the page and the sentence"
            )


def _check_template(where: str, template: str, allowed: tuple[str, ...],
                    problems: list[str]) -> None:
    """A placeholder `fill` does not know, or one this kind of path cannot use, would be left in
    the path literally or filled with nothing."""
    unknown = sorted(set(re.findall(r"\{[^{}]*\}", template)) - set(allowed))
    if unknown:
        problems.append(f"{where} uses {', '.join(unknown)}; it may use {', '.join(allowed)}")


def _check_names(where: str, listed: object, known: dict, kind: str, problems: list[str]) -> None:
    """A list of keys into `rom_dirs` or `bios_dirs`, every one of which is there."""
    if not isinstance(listed, list) or not listed:
        problems.append(f"{where} is not a list of {kind}")
        return
    for missing in [n for n in listed if n not in known]:
        problems.append(f"{where} names `{missing}`, which is not one of the document's {kind}")


def _check_pattern(where: str, pattern: object, problems: list[str]) -> None:
    """A pattern compiles, has the groups its `dir` names, and says which kind of dir it states."""
    if not isinstance(pattern, dict):
        problems.append(f"{where} is not a {{regex, dir, for}} object")
        return
    try:
        groups = re.compile(pattern.get("regex") or "").groups
    except re.error as error:
        problems.append(f"{where} `regex` does not compile: {error}")
        return
    if not pattern.get("regex"):
        problems.append(f"{where} has no `regex`")
    if pattern.get("section"):
        try:
            re.compile(pattern["section"])
        except re.error as error:
            problems.append(f"{where} `section` does not compile: {error}")
    if pattern.get("for") not in PATTERN_FOR:
        problems.append(f"{where} `for` is {pattern.get('for')!r}; expected one of "
                        f"{', '.join(PATTERN_FOR)}")
    # A `dir` with no group is a fixed folder the line states: Onion's `system_directory =
    # "/mnt/SDCARD/BIOS"` is the BIOS root itself.
    target = pattern.get("dir") or ""
    numbered = sorted({int(n) for n in re.findall(r"\{(\d+)\}", target)})
    if not target:
        problems.append(f"{where} has no `dir`")
    elif numbered and numbered[-1] > groups:
        problems.append(f"{where} `dir` names {{{numbered[-1]}}}; its regex has {groups} groups")
    rest = re.sub(r"\{\d+\}", "", target)
    if pattern.get("for") == "bios":
        _check_template(f"{where} `dir`", rest, ("{dst}",), problems)
        if not rest.startswith("{dst}"):
            problems.append(f"{where} `dir` is a BIOS dir, a path under {{dst}}; it is {target!r}")
    elif "{" in rest:
        problems.append(f"{where} `dir` is a ROM dir's name, which takes no placeholder but the "
                        f"groups; it is {target!r}")


def _check_read(where: str, read: dict, problems: list[str]) -> None:
    """One read: what to fetch, and at least one way to read it."""
    if read.get("kind") not in READ_KINDS:
        problems.append(f"{where} `kind` is {read.get('kind')!r}; expected one of "
                        f"{', '.join(READ_KINDS)}")
    if not (read.get("paths") or read.get("trees") or read.get("tree_prefix")
            or read.get("tree_suffix")):
        problems.append(f"{where} names nothing to read: `paths`, `trees`, or a tree to walk "
                        "(`tree_prefix`, `tree_suffix`)")
    if read.get("exclude"):
        try:
            re.compile(read["exclude"])
        except re.error as error:
            problems.append(f"{where} `exclude` does not compile: {error}")
    if not (read.get("rom_reader") or read.get("bios_reader") or read.get("patterns")):
        problems.append(f"{where} says no way to read it: `rom_reader`, `bios_reader` or "
                        "`patterns`")
    if read.get("bios_reader"):
        if not read.get("bios_root"):
            problems.append(f"{where} names a `bios_reader` and no `bios_root` to put its dirs "
                            "under")
        else:
            _check_template(f"{where} `bios_root`", read["bios_root"], ("{dst}",), problems)
    patterns = read.get("patterns") or []
    if not isinstance(patterns, list):
        problems.append(f"{where} `patterns` is not a list")
        return
    for index, pattern in enumerate(patterns):
        _check_pattern(f"{where} pattern {index + 1}", pattern, problems)


def source_problems(name: str, source: object) -> list[str]:
    """Everything `scan` needs from a `source` block and does not find."""
    problems: list[str] = []
    if not isinstance(source, dict):
        return [f"{name} has no `source`: nothing says where its platform declares its dirs"]
    missing = [field for field in SOURCE_REQUIRED if not source.get(field)]
    if missing:
        problems.append(f"{name} `source` has no {', '.join(f'`{f}`' for f in missing)}")
    listed = reads(source)
    if not listed or len(listed) != len(source.get("reads") or ()):
        problems.append(f"{name} `source.reads` is not a list of reads: nothing says what to read")
    seen: set[str] = set()
    last_kind = 0
    for read in listed:
        read_name = read.get("name") or ""
        where = f"{name} read `{read_name}`"
        if not READ_NAME.match(read_name):
            problems.append(f"{where}: a read's name is its fixture folder, lower-case letters, "
                            "digits and `-`")
        if read_name in seen:
            problems.append(f"{where} is named twice")
        seen.add(read_name)
        _check_read(where, read, problems)
        if read.get("kind") in READ_KINDS:
            rank = READ_KINDS.index(read["kind"])
            if rank < last_kind:
                problems.append(f"{where} is a {read['kind']} read after a "
                                f"{READ_KINDS[last_kind]} one: reads run config, code, docs, so "
                                "a dir several state is cited to what runs")
            last_kind = max(last_kind, rank)
    return problems


def problems_with(library_layout: str, document: dict) -> list[str]:
    """Everything wrong with a resolved document, all of it, rather than the first thing found."""
    found: list[str] = []
    name = library_layout

    if not document.get("roms"):
        found.append(f"{name} has no `roms` template")
    elif "{dir}" not in document["roms"]:
        found.append(f"{name} `roms` names no {{dir}}, so every system would share a dir")
    else:
        _check_template(f"{name} `roms`", document["roms"], ROM_PLACEHOLDERS, found)

    media_source = document.get("media_source") or ""
    if media_source and media_source not in MEDIA_SOURCES:
        found.append(
            f"{name} `media_source` is {media_source!r}; "
            f"expected one of {', '.join(MEDIA_SOURCES)} or empty"
        )
    if media_source and not document.get("media"):
        found.append(f"{name} names a media source but no `media` destination template")
    if document.get("media"):
        _check_template(f"{name} `media`", document["media"], ROM_PLACEHOLDERS, found)

    kinds: dict[str, str] = {}
    if not document.get("based_on"):
        source = document.get("source")
        found += source_problems(name, source)
        if isinstance(source, dict) and not source.get("commit"):
            found.append(f"{name} `source` has no `commit`: no scan has read it, so no `at` names "
                         "a line in anything")
        for read in reads(source):
            kinds[read.get("name") or ""] = read.get("kind") or ""
            if (read.get("repo") or read.get("ref")) and not read.get("commit"):
                found.append(f"{name} read `{read.get('name')}` reads its own repo or ref and "
                             "has no `commit`: no scan has read it")
    else:
        # A based-on document's ROM dirs are its base's, read by its base's reads.
        base_source = document.get("source")
        kinds = {read.get("name") or "": read.get("kind") or "" for read in reads(base_source)}

    # The one fact a ROM dir must carry: where upstream declares it. That is the evidence for
    # what this layout supports; which of our systems it holds is the judgement in `systems`.
    for dir_name, row in rom_dirs(document).items():
        where = f"{name} ROM dir `{dir_name}`"
        if not row.get("at"):
            found.append(f"{where} has no `at`: nothing says where upstream declares it")
        if not row.get("read"):
            found.append(f"{where} names no read: nothing says what scan read it from")
        else:
            _check_read_named(where, row, kinds, found)

    known_bios = bios_dirs(document)
    for path, claim in known_bios.items():
        _check_claim(f"{name} BIOS dir `{path}`", claim, kinds, found)
        _check_template(f"{name} BIOS dir `{path}`", path, BIOS_PLACEHOLDERS, found)
    default = document.get("default_bios_dir")
    if default and default not in known_bios:
        found.append(f"{name} `default_bios_dir` is `{default}`, which is not one of its "
                     "`bios_dirs`")

    known_systems = {system.value for system in System}
    for system, entry in systems(document).items():
        where = f"{name} systems.{system}"
        if system not in known_systems:
            found.append(f"{where} is not a system")
        if "rom_dirs" not in entry and "bios_dirs" not in entry:
            found.append(f"{where} names no ROM dir and no BIOS dir")
        if "rom_dirs" in entry:
            _check_names(f"{where}.rom_dirs", entry["rom_dirs"], rom_dirs(document),
                         "ROM dirs", found)
        if "bios_dirs" in entry:
            _check_names(f"{where}.bios_dirs", entry["bios_dirs"], known_bios, "BIOS dirs", found)
    return found
