"""The platforms scan-layouts knows: where each one's source is, how its newest release is found,
and how its folders are read from that source.

One scanner per platform, in plain Python with real parsers -- XML, YAML, JSON, INI, the git tree
-- and a targeted regex only where a platform states a folder in code alone. A platform that
restructures its source has its one scanner fixed, and the error names the file that went
missing.
"""

import ast
import configparser
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from xml.etree import ElementTree

import yaml

from library import checkouts, releases
from library.checkouts import NotInTree, Repo, Source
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
# Scanners


# MinUI's rule, which NextUI keeps: a Roms folder's `(TAG)` names its emulator pak, and the BIOS
# for that pak goes in `Bios/<TAG>` (MinUI's skeleton/BASE/README.txt).
TAG = re.compile(r"\s*\(([^()]+)\)$")


def skeleton(repo: Repo) -> Callable[[dict[str, Source]], Found]:
    """MinUI and NextUI ship the card itself as `skeleton/BASE` and `skeleton/EXTRAS`: an empty
    `Roms/` folder per system, and `Bios/<TAG>` folders. A Roms folder's tag is a BIOS folder
    too, whether or not the skeleton ships it."""
    def scan(sources: dict[str, Source]) -> Found:
        source = sources[repo.path]
        found = Found()
        editions = ("BASE", "EXTRAS")
        roms = {edition: source.folders(f"skeleton/{edition}/Roms/") for edition in editions}
        for edition in editions:
            tree = f"skeleton/{edition}/Bios/"
            for name in source.folders(tree):
                found.add_bios(f"{{dst}}/Bios/{name}", name, tree + name)
        for edition, names in roms.items():
            tree = f"skeleton/{edition}/Roms/"
            for name in names:
                found.add_rom(name, TAG.sub("", name), tree + name)
                tag = TAG.search(name)
                if tag:
                    found.add_bios(f"{{dst}}/Bios/{tag.group(1)}", tag.group(1), tree + name)
        return found
    return scan


# MAME told to look for BIOS in a system's ROM folder: `-rompath '%GAMEDIRRAW%;%ROMPATHRAW%/x'`
# on Android, `-rompath %GAMEDIR%\;%ROMPATH%/x` on Linux.
ROMPATH_BIOS = re.compile(r"-rompath\s+\S*?;%ROMPATH(?:RAW)?%/([\w.-]+)")
COMMAND_LABEL = re.compile(r'<command label="([^"]*)"')


def es_systems(repo: Repo, path: str, roms: str) -> Callable[[dict[str, Source]], Found]:
    """ES-DE and its forks declare each system in `es_systems.xml`: its ROM folder in `<path>`,
    and, in a MAME command, a ROM folder MAME also reads BIOS from. `roms` is where the layout
    keeps ROM folders, so such a BIOS folder can be named as the layout names it."""
    def scan(sources: dict[str, Source]) -> Found:
        found = Found()
        es_systems_into(found, sources[repo.path].read([path])[path], path, roms)
        return found
    return scan


def es_systems_into(found: Found, text: str, path: str, roms: str) -> None:
    try:
        systems = ElementTree.fromstring(text)
    except ElementTree.ParseError as error:
        raise ScannerProblem(f"{path} does not parse: {error}") from None
    lines = text.splitlines()
    path_lines: dict[str, int] = {}
    for number, line in enumerate(lines, start=1):
        for value in re.findall(r"<path>([^<]*)</path>", line):
            path_lines.setdefault(value.strip(), number)
        label = COMMAND_LABEL.search(line)
        for folder in ROMPATH_BIOS.findall(line):
            found.add_bios(f"{roms}/{folder}", label.group(1) if label else "MAME",
                           f"{path}:{number}")
    for system in systems.iter("system"):
        rom_path = (system.findtext("path") or "").strip()
        if not rom_path.startswith("%ROMPATH%/"):
            continue
        name = rom_path[len("%ROMPATH%/"):].strip("/")
        found.add_rom(name, (system.findtext("fullname") or name).strip(),
                      f"{path}:{path_lines.get(rom_path, 0)}")


def add_bios_folders(found: Found, root: str, relative: str, label: str, at: str) -> None:
    """A BIOS folder `relative` to the BIOS `root`, and every folder between them: a file at
    `bios/GC/EUR/IPL.bin` means the card has `bios/GC/EUR`, `bios/GC` and `bios`."""
    found.add_bios(root, label, at)
    parts = [part for part in relative.split("/") if part]
    for depth in range(1, len(parts) + 1):
        found.add_bios("/".join([root, *parts[:depth]]), label, at)


SHELL_VALUE = re.compile(r"""^\s*(?:export\s+)?([A-Za-z_]\w*)=(?:"([^"]*)"|'([^']*)'|(\S*))""")


def shell_values(text: str) -> dict[str, tuple[str, int]]:
    """`NAME="value"` lines -> (value, line number): a config file written as shell."""
    values: dict[str, tuple[str, int]] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        match = SHELL_VALUE.match(line)
        if match:
            value = next(group for group in match.groups()[1:] if group is not None)
            values.setdefault(match.group(1), (value, number))
    return values


def systems_table_into(found: Found, text: str, path: str) -> None:
    """The BIOS checker Batocera, Knulli and ROCKNIX ship: a Python `systems = {...}` table
    whose `biosFiles` name each file as `bios/...`, relative to the card's root. Read with
    Python's own parser, so a reshaped table is a problem rather than a silent miss."""
    try:
        module = ast.parse(text)
    except SyntaxError as error:
        raise ScannerProblem(f"{path} does not parse: {error.msg} at line {error.lineno}") from None
    table = next((node.value for node in module.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == "systems"
                          for target in node.targets)), None)
    if not isinstance(table, ast.Dict):
        raise ScannerProblem(f"{path} has no `systems = {{...}}` table")
    for key, value in zip(table.keys, table.values):
        system = key.value if isinstance(key, ast.Constant) else "?"
        for node in ast.walk(value):
            if not isinstance(node, ast.Dict):
                continue
            for name, item in zip(node.keys, node.values):
                if (isinstance(name, ast.Constant) and name.value == "file"
                        and isinstance(item, ast.Constant) and isinstance(item.value, str)
                        and item.value.startswith("bios/")):
                    folder = item.value[len("bios/"):].rpartition("/")[0]
                    add_bios_folders(found, "{dst}/bios", folder, system, f"{path}:{item.lineno}")


Finder = re.Pattern | Callable[[str], list[str]]


def references_into(found: Found, source: Source, files: list[str], root: str,
                    *finders: Finder) -> None:
    """BIOS folders a platform states only in code. Each finder gives the folders, under the
    BIOS `root`, that a line names: a pattern's group, or a function's answer. Comment lines are
    not read; a folder is labelled by its file."""
    for path, text in source.read(files).items():
        label = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        for number, line in enumerate(text.splitlines(), start=1):
            if line.lstrip().startswith(("#", "//")):
                continue
            for finder in finders:
                folders = finder.findall(line) if isinstance(finder, re.Pattern) else finder(line)
                for folder in folders:
                    add_bios_folders(found, root, folder, label, f"{path}:{number}")


def es_systems_yaml_into(found: Found, text: str, path: str) -> None:
    """Batocera's and Knulli's `es_systems.yml`, keyed by system: the ROM folder is the key, or
    the system's `path` when it is relative. An absolute path (screenshots, recordings) is a menu,
    not a ROM folder. Composed rather than loaded, so each system keeps its line."""
    try:
        document = yaml.compose(text)
    except yaml.YAMLError as error:
        raise ScannerProblem(f"{path} does not parse: {' '.join(str(error).split())}") from None
    if not isinstance(document, yaml.MappingNode):
        raise ScannerProblem(f"{path} is not a mapping of systems")
    for key, value in document.value:
        fields = ({item.value: field.value for item, field in value.value
                   if isinstance(field, yaml.ScalarNode)}
                  if isinstance(value, yaml.MappingNode) else {})
        folder = fields.get("path", key.value)
        if folder.startswith("/"):
            continue
        found.add_rom(folder.strip("/"), fields.get("name", key.value),
                      f"{path}:{key.start_mark.line + 1}")


PATHLIB_BIOS = re.compile(r"""\bBIOS((?:\s*/\s*["'][^"']+["'])+)""")


def pathlib_bios(line: str) -> list[str]:
    """Configgen's `BIOS / "pico-8" / "pico8"`: the folders it joins. Of several parts the last
    may be a file (pico8 is the binary), so it is dropped; a single part is a folder."""
    folders = []
    for joined in PATHLIB_BIOS.findall(line):
        parts = re.findall(r"""["']([^"']+)["']""", joined)
        folders.append("/".join(parts[:-1] if len(parts) > 1 else parts))
    return folders


# A folder under a path: the components up to the last one followed by `/`, a quote, a space or
# the end -- so `.../bios/dc/dc_boot.bin` is the folder `dc`, not a file.
def _folders_under(prefix: str) -> re.Pattern:
    return re.compile(re.escape(prefix) + r"""/((?:[\w.+-]+/)*[\w+-]+)(?=/|["'\s;,:)}\]]|$)""")


ROCKNIX_BIOS = _folders_under("/storage/roms/bios")
USERDATA_BIOS = _folders_under("/userdata/bios")


def rocknix(repo: Repo) -> Callable[[dict[str, Source]], Found]:
    """ROCKNIX generates its es_systems.cfg at build time from one shell file per system under
    `config/emulators/`, whose `SYSTEM_PATH` is the ROM folder; a path outside `/storage/roms`
    is a menu, not a ROM folder. BIOS: the `rocknix-systems` checker's table, and the
    standalone emulators' start scripts, which make and link folders under
    `/storage/roms/bios`."""
    def scan(sources: dict[str, Source]) -> Found:
        source = sources[repo.path]
        found = Found()
        confs = [path for path in source.files("config/emulators/") if path.endswith(".conf")]
        if not confs:
            raise NotInTree(f"config/emulators/*.conf is not in {source.label}")
        for path, text in source.read(confs).items():
            values = shell_values(text)
            system_path, line = values.get("SYSTEM_PATH", ("", 0))
            if system_path.startswith("/storage/roms/"):
                name = system_path[len("/storage/roms/"):].strip("/")
                found.add_rom(name, values.get("SYSTEM_FULLNAME", (name, 0))[0], f"{path}:{line}")
        table = "projects/ROCKNIX/packages/rocknix/sources/scripts/rocknix-systems"
        systems_table_into(found, source.read([table])[table], table)
        scripts = [path for path in source.files("projects/ROCKNIX/packages/emulators/standalone/")
                   if path.endswith(".sh")]
        references_into(found, source, scripts, "{dst}/bios", ROCKNIX_BIOS)
        return found
    return scan


def _root(pattern: re.Pattern) -> Callable[[str], list[str]]:
    """A finder for the BIOS root itself: each match is the root, folder ""."""
    return lambda line: ["" for _ in pattern.findall(line)]


SDCARD_BIOS = _folders_under("/mnt/SDCARD/BIOS")
# The BIOS root itself: named bare, or holding a file directly (`BIOS/freej2me.jar`).
sdcard_bios_root = _root(re.compile(r"""/mnt/SDCARD/BIOS(?:/[^/"'\s]+\.\w+)?/?(?=["'\s;,)\]]|$)"""))


EMUDECK_BIOS = re.compile(r"""\$\{?biosPath\}?/((?:[\w.+-]+/)*[\w+-]+)(?=/|["'\s;,:)}\]]|$)""")
emudeck_bios_root = _root(re.compile(r"""\$\{?biosPath\}?/?(?=["'\s;,:)}\]*]|$)"""))
# ROM folders EmuDeck points an emulator at for BIOS: MAME's rompath, and Cemu's keys.txt.
EMUDECK_ROMS_BIOS = (re.compile(r"\$\{?romsPath\}?/([\w-]+);\$\{?biosPath\}?"),
                     re.compile(r"\$\{?romsPath\}?/([\w-]+)/keys\.txt"))


def emudeck(repo: Repo) -> Callable[[dict[str, Source]], Found]:
    """EmuDeck copies its `roms/` tree onto the card wholesale, so its folders are the ROM
    folders. BIOS: `$biosPath` (the card's Emulation/bios) in its BIOS checker and in each
    emulator's install script, and the ROM folders those scripts point an emulator at for BIOS."""
    def scan(sources: dict[str, Source]) -> Found:
        source = sources[repo.path]
        found = Found()
        for name in source.folders("roms/"):
            found.add_rom(name, name, f"roms/{name}")
        scripts = ["functions/checkBIOS.sh"] + [
            path for path in source.files("functions/EmuScripts/") if path.endswith(".sh")]
        references_into(found, source, scripts, "{dst}/Emulation/bios", EMUDECK_BIOS,
                        emudeck_bios_root)
        for path, text in source.read(scripts).items():
            label = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            for number, line in enumerate(text.splitlines(), start=1):
                if line.lstrip().startswith("#"):
                    continue
                for pattern in EMUDECK_ROMS_BIOS:
                    for folder in pattern.findall(line):
                        found.add_bios(f"{{dst}}/Emulation/roms/{folder}", label,
                                       f"{path}:{number}")
        return found
    return scan


def _json(text: str, path: str) -> dict:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        raise ScannerProblem(f"{path} does not parse: {error.msg} at line {error.lineno}") from None
    if not isinstance(value, dict):
        raise ScannerProblem(f"{path} is not a JSON object")
    return value


def _line_of(text: str, fragment: str) -> int:
    return next((number for number, line in enumerate(text.splitlines(), start=1)
                 if fragment in line), 0)


# Onion's documentation, in its own repository at the release, states two kinds of BIOS folder
# in prose: one inside the BIOS root, and a ROM folder that holds BIOS too.
ONION_DOC_BIOS = (re.compile(r"(?<!NOT in )`/?BIOS/((?:[\w-]+/)*[\w-]+)/?`"),
                  re.compile(r"(?i)folder named `?([\w-]+)`? within the `?/?bios`? folder"))
ONION_DOC_ROMS = re.compile(r"`/?Roms/([\w-]+)/?`")


def onion(repo: Repo) -> Callable[[dict[str, Source]], Found]:
    """Onion: one `config.json` per emulator, two levels down under `static/packages/Emu` and
    `static/packages/RApp`, whose `rompath` names the folder under `Roms/` the launcher reads.
    BIOS: `/mnt/SDCARD/BIOS` in its shipped configs (not `.tmp_update/`, its own tooling) and
    launch scripts, and the BIOS folders its documentation states."""
    def scan(sources: dict[str, Source]) -> Found:
        source = sources[repo.path]
        found = Found()
        configs = [path for path in source.files("static/packages/")
                   if path.endswith("/config.json")]
        if not configs:
            raise NotInTree(f"static/packages/*/config.json is not in {source.label}")
        for path, text in source.read(configs).items():
            config = _json(text, path)
            folder = re.search(r"(?:^|/)Roms/([^/]+)", str(config.get("rompath", "")))
            if folder:
                found.add_rom(folder.group(1), str(config.get("label") or folder.group(1)),
                              f"{path}:{_line_of(text, '\"rompath\"')}")
        code = [path for path in source.files("static/configs/")
                if not path.startswith("static/configs/.tmp_update/")
                and path.endswith((".cfg", ".ini", ".json", ".conf", ".sh"))]
        code += [path for path in source.files("static/packages/") if path.endswith("/launch.sh")]
        references_into(found, source, code, "{dst}/BIOS", SDCARD_BIOS, sdcard_bios_root)
        docs = [path for path in source.files("website/docs/04-emulators/") if path.endswith(".md")]
        for path, text in source.read(docs).items():
            label = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            for number, line in enumerate(text.splitlines(), start=1):
                for pattern in ONION_DOC_BIOS:
                    for folder in pattern.findall(line):
                        add_bios_folders(found, "{dst}/BIOS", folder, label, f"{path}:{number}")
                if re.search(r"(?i)\bbios\b", line):
                    for folder in ONION_DOC_ROMS.findall(line):
                        found.add_bios(f"{{dst}}/Roms/{folder}", label, f"{path}:{number}")
        return found
    return scan


# spruceOS's template for adding your own system (its label is "Display Name"): not a system.
SPRUCE_TEMPLATE = "Emu/-CUSTOM-SYSTEM-/"


def spruce(repo: Repo) -> Callable[[dict[str, Source]], Found]:
    """spruceOS: one `Emu/<DIR>/config.json` per system. It states no rompath: the ROM folder
    is the directory, and every name in `alternativeFolderNames` is one too, since its UI reads a
    system from each. BIOS: `requiredfiles` under `/mnt/SDCARD/BIOS`, the `BIOS/` folders it
    ships, and its launch scripts in `spruce/scripts/`. The custom-system template is not read:
    it is no system, and a typo in it (v3.3.2's began `{{`) would otherwise stop the scan."""
    def scan(sources: dict[str, Source]) -> Found:
        source = sources[repo.path]
        found = Found()
        configs = [path for path in source.files("Emu/")
                   if path.endswith("/config.json") and path.count("/") == 2
                   and not path.startswith(SPRUCE_TEMPLATE)]
        if not configs:
            raise NotInTree(f"Emu/*/config.json is not in {source.label}")
        for path, text in source.read(configs).items():
            config = _json(text, path)
            folder = path.split("/")[1]
            label = str(config.get("label") or folder)
            found.add_rom(folder, label, path)
            others = config.get("alternativeFolderNames") or []
            for other in others if isinstance(others, list) else []:
                found.add_rom(str(other), label, path)
        references_into(found, source, configs, "{dst}/BIOS", SDCARD_BIOS, sdcard_bios_root)
        for name in source.folders("BIOS/"):
            add_bios_folders(found, "{dst}/BIOS", name, name, f"BIOS/{name}")
        scripts = [path for path in source.files("spruce/scripts/") if path.endswith(".sh")]
        references_into(found, source, scripts, "{dst}/BIOS", SDCARD_BIOS, sdcard_bios_root)
        return found
    return scan


RETRODECK_BIOS = re.compile(r"""\$\{?bios_path\}?/((?:[\w.+-]+/)*[\w+-]+)(?=/|["'\s;,:)}\]\\]|$)""")
retrodeck_bios_root = _root(re.compile(r"""\$\{?bios_path\}?(?=["'\s;,:)}\]]|$)"""))


def _bios_entries(node: object):
    """Every entry in a list under a `bios` key, wherever it sits in a manifest."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "bios" and isinstance(value, list):
                yield from (entry for entry in value if isinstance(entry, dict))
            else:
                yield from _bios_entries(value)
    elif isinstance(node, list):
        for item in node:
            yield from _bios_entries(item)


def retrodeck_scan(sources: dict[str, Source]) -> Found:
    """RetroDECK: ROM folders from its ES-DE fork's Linux `es_systems.xml`. BIOS from the
    components it ships (`archive_*` hold ones it does not): each `component_manifest.json`
    BIOS entry's `paths` -- under `$bios_path`, `$roms_path` or `$saves_path` -- or, without
    them, its file's folder under the BIOS root; and the `$bios_path` folders each
    `component_prepare.sh` makes and points emulators at."""
    found = Found()
    es = "resources/systems/linux/es_systems.xml"
    es_systems_into(found, sources[RETRODECK_ES_DE.path].read([es])[es], es, "{dst}/roms")
    components = sources[RETRODECK_COMPONENTS.path]
    shipped = [path for path in components.files() if not path.startswith("archive_")]
    manifests = [path for path in shipped if path.endswith("/component_manifest.json")]
    if not manifests:
        raise NotInTree(f"*/component_manifest.json is not in {components.label}")
    for path, text in components.read(manifests).items():
        for entry in _bios_entries(_json(text, path)):
            label = str(entry.get("system") or entry.get("description") or "bios")
            filename = str(entry.get("filename") or "")
            locations = entry.get("paths")
            if not isinstance(locations, list):
                add_bios_folders(found, "{dst}/bios", filename.rpartition("/")[0], label,
                                 f"{path}:{_line_of(text, json.dumps(filename))}")
                continue
            for location in (str(item) for item in locations):
                at = f"{path}:{_line_of(text, json.dumps(location))}"
                variable, _, folder = location.partition("/")
                if variable == "$bios_path":
                    add_bios_folders(found, "{dst}/bios", folder, label, at)
                elif variable == "$roms_path" and folder:
                    found.add_bios(f"{{dst}}/roms/{folder}", label, at)
                elif variable == "$saves_path" and folder:
                    parts = folder.split("/")
                    for depth in range(1, len(parts) + 1):
                        found.add_bios("/".join(["{dst}/saves", *parts[:depth]]), label, at)
    prepare = [path for path in shipped if path.endswith("/component_prepare.sh")]
    references_into(found, components, prepare, "{dst}/bios", RETRODECK_BIOS,
                    retrodeck_bios_root)
    return found


# muOS's launch scripts: only a component a `/` follows is a folder; `bios/prboom.wad` is a file.
MUOS_BIOS = (re.compile(r"\$\{?MUOS_STORE_DIR\}?/bios/((?:[\w-]+/)*[\w-]+)/"),
             re.compile(r"\$\{?BIOS_DIR\}?/((?:[\w-]+/)*[\w-]+)/"))


def _assign_ini(text: str, path: str) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(allow_no_value=True, delimiters=("=",),
                                       interpolation=None, strict=False)
    parser.optionxform = str   # aliases are folder names: keep their case
    try:
        parser.read_string(text, source=path)
    except configparser.Error as error:
        raise ScannerProblem(f"{path} does not parse: {' '.join(str(error).split())}") from None
    return parser


def muos_scan(sources: dict[str, Source]) -> Found:
    """muOS makes no ROM folders: it assigns a folder by matching its name against each
    system's aliases (`[friendly]` in its `assign/<System>/global.ini`), so every alias is a ROM
    folder. That assign data is in MustardOS/extra up to 2601 and back in MustardOS/internal
    from 2606; the scanner reads internal's whenever internal holds any. BIOS: the files each
    system's `[bios]` lists, under `MUOS/bios`; the folders muOS ships there; and the folders
    its launch scripts use."""
    found = Found()
    internal = sources[MUOS_INTERNAL.path]
    held = internal.files("share/info/assign/")
    in_internal = [path for path in held if path.endswith("/global.ini")]
    if in_internal:
        assign, inis = internal, in_internal
    else:
        others = internal.read([path for path in held if not path.endswith("/global.ini")])
        if any(text.strip() not in ("", "{}", "[]") for text in others.values()):
            raise ScannerProblem(f"muOS's assign data is in {MUOS_INTERNAL.path} at "
                                 f"{internal.commit[:8]} ({', '.join(sorted(others))}) in a form "
                                 "this scanner does not read yet: see docs/scanning.md")
        assign = sources[MUOS_EXTRA.path]
        inis = [path for path in assign.files("system/") if path.endswith("/global.ini")]
    if not inis:
        raise NotInTree(f"system/*/assign/*/global.ini is not in {assign.label}")
    for path, text in assign.read(inis).items():
        ini = _assign_ini(text, path)
        label = ini.get("global", "name", fallback=path.split("/")[-2])
        lines = text.splitlines()
        for alias in (ini["friendly"] if ini.has_section("friendly") else []):
            found.add_rom(alias, label, f"{path}:{lines.index(alias) + 1 if alias in lines else 0}")
        for key, value in (ini["bios"].items() if ini.has_section("bios") else []):
            if key.startswith("file_") and value:
                add_bios_folders(found, "{dst}/MUOS/bios", value.rpartition("/")[0], label,
                                 f"{path}:{_line_of(text, f'{key}=')}")
    for name in internal.folders("init/MUOS/bios/"):
        add_bios_folders(found, "{dst}/MUOS/bios", name, name, f"init/MUOS/bios/{name}")
    scripts = [path for path in internal.files("script/") if path.endswith(".sh")]
    references_into(found, internal, scripts, "{dst}/MUOS/bios", *MUOS_BIOS)
    return found


def batocera_like(repo: Repo, es_systems_path: str, table: str,
                  configgen: str) -> Callable[[dict[str, Source]], Found]:
    """Batocera, and Knulli, its fork: ROM folders from `es_systems.yml`; BIOS from the
    `*-systems` checker's table and from configgen, the Python that launches each emulator,
    where BIOS is `BIOS / "x"` (`USERDATA / "bios"`) or a literal `/userdata/bios/x`."""
    def scan(sources: dict[str, Source]) -> Found:
        source = sources[repo.path]
        found = Found()
        es_systems_yaml_into(found, source.read([es_systems_path])[es_systems_path],
                             es_systems_path)
        systems_table_into(found, source.read([table])[table], table)
        code = [path for path in source.files(configgen) if path.endswith(".py")]
        if not code:
            raise NotInTree(f"{configgen}*.py is not in {source.label}")
        references_into(found, source, code, "{dst}/bios", USERDATA_BIOS, pathlib_bios)
        return found
    return scan


# ---------------------------------------------------------------------------------------------
# The platforms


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
              batocera_like(BATOCERA,
                            "package/batocera/emulationstation/batocera-es-system/es_systems.yml",
                            "package/batocera/core/batocera-scripts/scripts/batocera-systems",
                            "package/batocera/core/batocera-configgen/configgen/configgen/")),
    # EmuDeck installs `main`; its release tags are early-access builds behind it.
    _platform("emudeck", [EMUDECK], branch(EMUDECK, "main"), emudeck(EMUDECK)),
    # The Android es_systems.xml: the owner's ES-DE devices are Android handhelds, and ES-DE
    # ships one file per platform, each declaring the same ROM folders.
    _platform("esde", [ES_DE], newest_tag(ES_DE, r"v(\d+)\.(\d+)\.(\d+)"),
              es_systems(ES_DE, "resources/systems/android/es_systems.xml", "{dst}/ROMs")),
    # Knulli renamed batocera-es-system to knulli-es-system when it forked: a fork, not a copy.
    _platform("knulli", [KNULLI], github_release(KNULLI),
              batocera_like(KNULLI, "package/emulationstation/knulli-es-system/es_systems.yml",
                            "package/system/knulli-scripts/scripts/knulli-systems",
                            "package/system/knulli-configgen/configgen/configgen/")),
    _platform("minui", [MINUI], github_release(MINUI), skeleton(MINUI)),
    _platform("muos", [MUOS_EXTRA, MUOS_INTERNAL], muos_newest, muos_scan),
    _platform("nextui", [NEXTUI], github_release(NEXTUI), skeleton(NEXTUI)),
    _platform("onion", [ONION], github_release(ONION), onion(ONION)),
    _platform("retrodeck", [RETRODECK_ES_DE, RETRODECK_COMPONENTS], retrodeck_newest,
              retrodeck_scan),
    _platform("rocknix", [ROCKNIX], github_release(ROCKNIX), rocknix(ROCKNIX)),
    _platform("spruce", [SPRUCE], github_release(SPRUCE), spruce(SPRUCE)),
)}
