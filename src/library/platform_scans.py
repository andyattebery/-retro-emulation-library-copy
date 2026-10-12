"""The platforms scan-layouts knows: where each one's source is, how its newest release is found,
and how its folders are read from that source.

One scanner per platform, in plain Python with real parsers -- XML, YAML, JSON, INI, the git tree
-- and a targeted regex only where a platform states a folder in code alone. A platform that
restructures its source has its one scanner fixed, and the error names the file that went
missing.
"""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

import yaml

from library import checkouts, releases
from library.checkouts import Repo, Source
from library.errors import LibraryError
from library.releases import Release, ReleaseError


class ScannerProblem(LibraryError):
    """A scanner that could not read what it needs: a file that does not parse, or a scan that
    found no folders at all."""


@dataclass(frozen=True)
class Folder:
    """Where a scan found a folder: its label in the platform's source, and the file and line."""

    label: str
    at: str


class Found:
    """What one scan found: ROM folder name -> where, and BIOS folder (a `{dst}` path) -> where.
    A folder found twice keeps the first place it was found."""

    def __init__(self):
        self.roms: dict[str, Folder] = {}
        self.bios: dict[str, Folder] = {}

    def add_rom(self, name: str, label: str, at: str) -> None:
        self.roms.setdefault(_text(name), Folder(label, at))

    def add_bios(self, folder: str, label: str, at: str) -> None:
        self.bios.setdefault(_text(folder), Folder(label, at))


@dataclass(frozen=True)
class Platform:
    """A platform scan-layouts can scan: its repositories by path, the rule finding its newest
    release, and its scanner, which reads the folders from its sources at a release's commits."""

    name: str
    repos: dict[str, Repo]
    newest: Callable[[], Release]
    scan: Callable[[dict[str, Source]], Found]


def _text(name: str) -> str:
    """One Unicode form, so a name written on macOS matches the same name written on Linux."""
    return unicodedata.normalize("NFC", name)


# ---------------------------------------------------------------------------------------------
# Release rules: how each platform marks a release


def github_release(repo: Repo, exclude: str | None = None) -> Callable[[], Release]:
    """The newest published GitHub release that is not a draft or a prerelease."""
    def newest() -> Release:
        tag = releases.newest_github_release(repo, exclude=exclude)["tag_name"]
        return Release(tag, {repo.path: releases.tag_commit(repo, tag)},
                       {repo.path: f"refs/tags/{tag}"})
    return newest


def newest_tag(repo: Repo, pattern: str) -> Callable[[], Release]:
    """The tag matching `pattern` with the highest numbers."""
    def newest() -> Release:
        tag, commit = releases.newest_tag(repo, pattern)
        return Release(tag, {repo.path: commit}, {repo.path: f"refs/tags/{tag}"})
    return newest


def branch(repo: Repo, name: str) -> Callable[[], Release]:
    """A branch's head: a platform that installs from a branch, not from releases."""
    def newest() -> Release:
        return Release(name, {repo.path: releases.branch_head(repo, name)},
                       {repo.path: f"refs/heads/{name}"})
    return newest


RETRODECK = Repo("github.com", "RetroDECK/RetroDECK")
RETRODECK_ES_DE = Repo("github.com", "RetroDECK/ES-DE")
RETRODECK_COMPONENTS = Repo("github.com", "RetroDECK/components")


def retrodeck_newest() -> Release:
    """RetroDECK's newest release ships the newest `main-*` components build published before it
    (`cooker-*` builds are full releases too, and are not what ships). That build's
    `components_version_list.md`, attached to its release, names the ES-DE build it carries: a
    tag in RetroDECK's ES-DE fork, where its `es_systems.xml` is."""
    release = releases.newest_github_release(RETRODECK)
    components = releases.newest_github_release(RETRODECK_COMPONENTS, prefix="main-",
                                                before=release["published_at"])
    build = components["tag_name"]
    listing = next((asset for asset in components.get("assets", [])
                    if asset.get("name") == "components_version_list.md"), None)
    if listing is None:
        raise ReleaseError(f"RetroDECK/components {build} has no components_version_list.md")
    row = re.search(r"^\|\s*es-de\s*\|\s*([^\s|]+)\s*\|", releases.download(
        listing["browser_download_url"]), re.MULTILINE)
    if row is None:
        raise ReleaseError(f"RetroDECK/components {build}'s components_version_list.md names no "
                           "es-de build")
    es_de = row.group(1)
    return Release(release["tag_name"],
                   {RETRODECK_ES_DE.path: releases.tag_commit(RETRODECK_ES_DE, es_de),
                    RETRODECK_COMPONENTS.path: releases.tag_commit(RETRODECK_COMPONENTS, build)},
                   {RETRODECK_ES_DE.path: f"refs/tags/{es_de}",
                    RETRODECK_COMPONENTS.path: f"refs/tags/{build}"})


MUOS_SITE = Repo("github.com", "MustardOS/mustardos.github.io")
MUOS_INTERNAL = Repo("github.com", "MustardOS/internal")
MUOS_EXTRA = Repo("github.com", "MustardOS/extra")


def muos_newest() -> Release:
    """muOS tags nothing. Its site records each release (`_data/releases/*.yml`, one `type:
    current`), and every device's download for it is named `MustardOS_<DEVICE>_<ver>_<CODE>-
    <hash>`: the short hash of the MustardOS/internal commit the images were built from (checked
    for 2601.0 and 2601.1). MustardOS/extra, which holds the assign data up to 2601, is taken as
    it was when that commit was made."""
    site = checkouts.fetch(MUOS_SITE, releases.head(MUOS_SITE))
    current = []
    for path, text in site.read(site.files("_data/releases/")).items():
        try:
            record = yaml.safe_load(text)
        except yaml.YAMLError:
            raise ReleaseError(f"{MUOS_SITE.path} {path} is not valid YAML") from None
        if isinstance(record, dict) and record.get("type") == "current":
            current.append(str(record.get("ver")))
    if len(current) != 1:
        raise ReleaseError(f"{MUOS_SITE.path} marks {len(current)} releases current, not one: "
                           f"{', '.join(current) or 'none'}")
    version = current[0]
    named = re.compile(rf"MustardOS_[^/\s]*?_{re.escape(version)}_[^/\s]*?-([0-9a-f]{{7,40}})"
                       r"(?=\.|\s|$)", re.MULTILINE)
    builds: dict[str, list[str]] = {}
    for path, text in site.read(site.files("_data/devices/")).items():
        for build in named.findall(text):
            builds.setdefault(build, []).append(path.rsplit("/", 1)[-1])
    if len(builds) != 1:
        described = "; ".join(f"{build} ({', '.join(sorted(set(files)))})"
                              for build, files in sorted(builds.items()))
        raise ReleaseError(f"muOS {version}: its device downloads name "
                           f"{described or 'no build'}, not one build")
    internal, built = releases.github_commit(MUOS_INTERNAL, next(iter(builds)))
    return Release(version, {MUOS_INTERNAL.path: internal,
                             MUOS_EXTRA.path: releases.github_commit_before(MUOS_EXTRA, built)}, {})


# ---------------------------------------------------------------------------------------------
# The platforms


def _unwritten(name: str) -> Callable[[dict[str, Source]], Found]:
    def scan(_sources: dict[str, Source]) -> Found:
        raise ScannerProblem(f"{name} has no scanner yet")
    return scan


def _platform(name: str, repos: list[Repo], newest: Callable[[], Release],
              scan: Callable[[dict[str, Source]], Found]) -> Platform:
    return Platform(name, {repo.path: repo for repo in repos}, newest, scan)


BATOCERA = Repo("github.com", "batocera-linux/batocera.linux")
EMUDECK = Repo("github.com", "dragoonDorise/EmuDeck")
ES_DE = Repo("gitlab.com", "es-de/emulationstation-de")
KNULLI = Repo("github.com", "knulli-cfw/knulli-linux")
MINUI = Repo("github.com", "shauninman/MinUI")
NEXTUI = Repo("github.com", "LoveRetro/NextUI")
ONION = Repo("github.com", "OnionUI/Onion")
ROCKNIX = Repo("github.com", "ROCKNIX/distribution")
SPRUCE = Repo("github.com", "spruceUI/spruceOS")

PLATFORMS: dict[str, Platform] = {platform.name: platform for platform in (
    # GitHub's own "latest" Batocera release is a 2021 bootloader tag; its versions are tags.
    _platform("batocera", [BATOCERA], newest_tag(BATOCERA, r"batocera-(\d+)(?:\.(\d+))?"),
              _unwritten("batocera")),
    # EmuDeck installs `main`; its release tags are early-access builds behind it.
    _platform("emudeck", [EMUDECK], branch(EMUDECK, "main"), _unwritten("emudeck")),
    _platform("esde", [ES_DE], newest_tag(ES_DE, r"v(\d+)\.(\d+)\.(\d+)"), _unwritten("esde")),
    _platform("knulli", [KNULLI], github_release(KNULLI), _unwritten("knulli")),
    _platform("minui", [MINUI], github_release(MINUI), _unwritten("minui")),
    _platform("muos", [MUOS_EXTRA, MUOS_INTERNAL], muos_newest, _unwritten("muos")),
    _platform("nextui", [NEXTUI], github_release(NEXTUI), _unwritten("nextui")),
    _platform("onion", [ONION], github_release(ONION), _unwritten("onion")),
    _platform("retrodeck", [RETRODECK_ES_DE, RETRODECK_COMPONENTS], retrodeck_newest,
              _unwritten("retrodeck")),
    _platform("rocknix", [ROCKNIX], github_release(ROCKNIX), _unwritten("rocknix")),
    _platform("spruce", [SPRUCE], github_release(SPRUCE), _unwritten("spruce")),
)}
