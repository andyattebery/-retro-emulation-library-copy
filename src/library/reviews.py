"""A layout document's review: the release its mapping was reviewed against (`reviewed`), and
the mapped folders no source states (`not_in_source`).

Both are checked when a document loads, with the mapping itself checked as copy-library checks
it. `missing` is the test a scan must pass: every folder the mapping uses is found, or explained.
`record` writes `reviewed` and changes nothing else in the file.
"""

import json
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from library import layouts
from library.errors import LibraryError, read_text
from library.platform_scans import Folder, Found
from library.releases import Release


class ReviewError(LibraryError):
    """A `reviewed` or `not_in_source` that is not what a review needs, named by file and key."""


FULL_HASH = re.compile(r"[0-9a-f]{40}")

# The label for the BIOS folder a layout uses for every system that names none of its own.
DEFAULT = "(default)"


@dataclass(frozen=True)
class Review:
    """The release a mapping was reviewed against: its name, and each repository's commit."""

    release: str
    commits: dict[str, str]


@dataclass(frozen=True)
class LayoutReview:
    """What a scan of one layout checks against: its last review, and every folder its mapping
    uses, each with the systems that use it."""

    name: str
    reviewed: Review | None
    not_in_source: dict[str, str]
    roms: dict[str, list[str]]
    bios: dict[str, list[str]]


def load(name: str) -> LayoutReview:
    """A layout's review and mapping, checked; `reviewed` is None for a layout never reviewed."""
    document = layouts.load(name)
    path = layouts.path_for(name)
    raw = json.loads(read_text(path, ReviewError))
    roms, bios = _mapped(document)
    return LayoutReview(
        name,
        _reviewed(raw["reviewed"], path) if "reviewed" in raw else None,
        _not_in_source(raw.get("not_in_source", {}), path, roms, bios),
        roms, bios)


def missing(review: LayoutReview, found: Found) -> list[tuple[str, str, list[str]]]:
    """(kind, folder, systems) for each folder the mapping uses that the scan did not find and
    `not_in_source` does not explain."""
    return ([("ROM", name, systems) for name, systems in review.roms.items()
             if name not in found.roms and name not in review.not_in_source]
            + [("BIOS", folder, systems) for folder, systems in review.bios.items()
               if folder not in found.bios and folder not in review.not_in_source])


def compare(old: Found, new: Found) -> dict[str, list[tuple[str, Folder]]]:
    """Each kind of change -> the folders it holds, sorted, each with where it was seen: a new
    folder where the newer scan found it, a gone one where the older scan did."""
    def only(first: dict[str, Folder], second: dict[str, Folder]) -> list[tuple[str, Folder]]:
        return sorted(((name, first[name]) for name in first.keys() - second.keys()),
                      key=lambda item: item[0].casefold())
    return {"new ROM folders": only(new.roms, old.roms),
            "gone ROM folders": only(old.roms, new.roms),
            "new BIOS folders": only(new.bios, old.bios),
            "gone BIOS folders": only(old.bios, new.bios)}


def record(name: str, release: Release) -> None:
    """Write `release` as the layout's `reviewed`, in the format the documents are kept in, so
    the file's diff is that block alone."""
    path = layouts.path_for(name)
    document = json.loads(read_text(path, ReviewError))
    document["reviewed"] = {"release": release.name, "commits": dict(sorted(release.commits.items()))}
    text = json.dumps(document, indent=2, sort_keys=True) + "\n"
    # Written beside the file and moved over it, so an interrupted write leaves the old file.
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".json")
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        file.write(text)
    os.replace(temporary, path)


def _mapped(document: dict) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Every ROM folder and BIOS folder the mapping uses -> the systems that use it."""
    roms: dict[str, list[str]] = {}
    bios: dict[str, list[str]] = {}
    for system, entry in sorted(layouts.systems(document).items()):
        for name in entry.get("rom_dirs", []):
            roms.setdefault(_text(name), []).append(system)
        for folder in entry.get("bios_dirs", []):
            bios.setdefault(_text(folder), []).append(system)
    if document.get("default_bios_dir"):
        bios.setdefault(_text(document["default_bios_dir"]), []).append(DEFAULT)
    return roms, bios


def _reviewed(value: object, path: Path) -> Review:
    if not isinstance(value, dict) or set(value) != {"release", "commits"}:
        raise ReviewError(f"{path} `reviewed` must be {{release:, commits:}} and nothing else")
    release, commits = value["release"], value["commits"]
    if not isinstance(release, str) or not release:
        raise ReviewError(f"{path} `reviewed.release` must name the release")
    if not isinstance(commits, dict) or not commits:
        raise ReviewError(f"{path} `reviewed.commits` must map each repository to its commit")
    for repo, commit in commits.items():
        if not isinstance(commit, str) or not FULL_HASH.fullmatch(commit):
            raise ReviewError(f"{path} `reviewed.commits` `{repo}` must be a full commit hash")
    return Review(release, dict(commits))


def _not_in_source(value: object, path: Path, roms: dict, bios: dict) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ReviewError(f"{path} `not_in_source` must map each folder to why no source states it")
    explained = {}
    for folder, reason in value.items():
        if _text(folder) not in roms and _text(folder) not in bios:
            raise ReviewError(f"{path} `not_in_source` names `{folder}`, which is not a folder the "
                              "mapping uses")
        if not isinstance(reason, str) or not reason.strip():
            raise ReviewError(f"{path} `not_in_source` `{folder}` must give the reason")
        explained[_text(folder)] = reason
    return explained


def _text(name: str) -> str:
    return unicodedata.normalize("NFC", name)
