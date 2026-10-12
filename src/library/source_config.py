"""`config/source_config.yaml`: where the BIOS, ROMs and artwork are on the source machine.

Paths on that machine, and the machine itself: `source_host`, reached over ssh, or -- left out --
the computer running copy-library. How rsync gets there is `transport`'s business.
"""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from library.errors import LibraryError, load_yaml
from library.systems import System, parse_system


class SourceError(LibraryError):
    """A source_config.yaml problem, named precisely enough to fix."""


# The name a bare-string `roms_subdirs` entry's one directory is given. A system with a single
# directory still has a variant, so nothing that reads the entries branches on which YAML form
# the owner wrote.
ONLY_VARIANT = "curated"

# The keys whose values are a path on the source machine.
TEXT_KEYS = ("source_bios_dir", "source_roms_dir", "source_batocera_artwork_dir",
             "source_esde_artwork_dir")


@dataclass(frozen=True)
class RomDir:
    """One source directory: a subdirectory under a named root, or under the default root."""

    subdir: str
    root: str | None = None


@dataclass(frozen=True)
class RomVariants:
    """The directories one system can be copied from, and which is taken when nobody chooses.

    `default` is written out rather than inferred from position: a positional default means
    reordering source_config.yaml silently changes what a card receives.
    """

    default: str
    variants: dict[str, RomDir]

    @property
    def names(self) -> list[str]:
        return list(self.variants)


def _text(value: object, where: str) -> str:
    """A path or a host name: a null or a number here would surface later as a TypeError from
    path arithmetic, or as a path called `None`."""
    if not isinstance(value, str) or not value:
        raise SourceError(f"{where} must be a non-empty string")
    return value


def _dir_name(value: object, where: str) -> str:
    """A directory under a root, and only under it.

    Empty, `.`, `./`, `/`, an absolute path or a `..` would name the root itself or somewhere
    outside it, and the copy would take all of that: `atari_lynx: "."` copied every curated
    system into one folder.
    """
    if not isinstance(value, str) or not value:
        raise SourceError(f"{where} must name a directory")
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise SourceError(f"{where} is `{value}`, which is not a directory under its root")
    return value


@dataclass(frozen=True)
class SourceConfig:
    """The source directories, as source_config.yaml names them."""

    source_bios_dir: str
    source_roms_dir: str
    source_batocera_artwork_dir: str
    source_esde_artwork_dir: str
    # The ssh host the paths are on; None for the computer running copy-library.
    source_host: str | None
    bios_subdirs: dict[System, str]
    roms_subdirs: dict[System, RomVariants]
    roms_roots: dict[str, str]

    @classmethod
    def load(cls, path: Path) -> "SourceConfig":
        """Read and check the whole file; a SourceError names the first problem found."""
        data = load_yaml(path, SourceError) or {}
        if not isinstance(data, dict):
            raise SourceError(f"{path} must be a mapping of setting to value")

        def section(key: str) -> dict:
            if key not in data:
                raise SourceError(f"{path} has no `{key}:`")
            if not isinstance(data[key], dict):
                # `bios_subdirs:` with every entry commented out is a null.
                raise SourceError(f"{path} `{key}:` must be a mapping of system to directory")
            return data[key]

        bios_subdirs = {
            parse_system(key, f"{path} bios_subdirs", SourceError):
                _dir_name(subdir, f"{path} bios_subdirs `{key}`")
            for key, subdir in section("bios_subdirs").items()
        }
        # Optional: a source_config.yaml naming one root is still valid.
        roots = data.get("source_roms_roots") or {}
        if not isinstance(roots, dict):
            raise SourceError(f"{path} `source_roms_roots:` must be a mapping of name to path")
        roots = {name: _text(root, f"{path} source_roms_roots `{name}`")
                 for name, root in roots.items()}
        roms_subdirs = {
            parse_system(key, f"{path} roms_subdirs", SourceError):
                _parse_variants(value, roots, f"{path} roms_subdirs `{key}`")
            for key, value in section("roms_subdirs").items()
        }
        for key in TEXT_KEYS:
            if key not in data:
                raise SourceError(f"{path} has no `{key}:`")
        if "remote_hostname" in data:
            # Renamed; read silently as absent, it would turn a remote source into this computer.
            raise SourceError(f"{path} `remote_hostname:` is now `source_host:`")
        host = data.get("source_host")
        if "source_host" in data and (not isinstance(host, str) or not host):
            raise SourceError(f"{path} `source_host:` must be a host name, or left out when the "
                              "sources are on this computer")
        return cls(
            **{key: _text(data[key], f"{path} `{key}:`") for key in TEXT_KEYS},
            source_host=host,
            bios_subdirs=bios_subdirs,
            roms_subdirs=roms_subdirs,
            roms_roots=roots,
        )

    def has_roms(self, system: System) -> bool:
        return system in self.roms_subdirs

    def rom_dir(self, system: System, variant: str | None = None) -> str | None:
        """Where this system's ROMs are; None when it has none. A variant it does not offer is a
        SourceError naming what it does offer."""
        entry = self.roms_subdirs.get(system)
        if entry is None:
            return None
        rom_dir = entry.variants.get(variant or entry.default)
        if rom_dir is None:
            raise SourceError(
                f"{system.value} has no `{variant}` ROM directory; "
                f"source_config.yaml offers {', '.join(entry.names)}"
            )
        root = self.source_roms_dir if rom_dir.root is None else self.roms_roots[rom_dir.root]
        return str(PurePosixPath(root) / rom_dir.subdir)

    def is_default_variant(self, system: System, variant: str | None) -> bool:
        entry = self.roms_subdirs.get(system)
        return entry is None or variant is None or variant == entry.default

    def bios_dir(self, system: System) -> str | None:
        """Where this system's BIOS files are; None when it has none."""
        subdir = self.bios_subdirs.get(system)
        return None if subdir is None else str(PurePosixPath(self.source_bios_dir) / subdir)

    def artwork_root(self, media_source: str) -> str:
        """The artwork tree a layout's `media_source` names: `esde` or `batocera`."""
        return {"esde": self.source_esde_artwork_dir,
                "batocera": self.source_batocera_artwork_dir}[media_source]


def _parse_rom_dir(value: object, roots: dict[str, str], where: str) -> RomDir:
    """One variant's value: a bare subdirectory, or `{root:, dir:}` naming another root."""
    if isinstance(value, str):
        return RomDir(_dir_name(value, where))
    if not isinstance(value, dict):
        raise SourceError(
            f"{where} must be a directory name or a `{{root:, dir:}}` mapping, "
            f"not {type(value).__name__}"
        )
    if not value.get("dir"):
        raise SourceError(f"{where} has no `dir:`")
    subdir = _dir_name(value["dir"], f"{where} `dir:`")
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


def _parse_variants(value: object, roots: dict[str, str], where: str) -> RomVariants:
    """A system's entry: one directory, or a `default:`/`variants:` mapping."""
    if isinstance(value, str):
        return RomVariants(ONLY_VARIANT, {ONLY_VARIANT: _parse_rom_dir(value, roots, where)})
    if not isinstance(value, dict):
        raise SourceError(
            f"{where} must be a directory name or a mapping with `default:` and "
            f"`variants:`, not {type(value).__name__}"
        )
    raw = value.get("variants")
    if not isinstance(raw, dict) or not raw:
        raise SourceError(f"{where} has no `variants:` mapping")
    variants = {name: _parse_rom_dir(entry, roots, f"{where} variant `{name}`")
                for name, entry in raw.items()}
    default = value.get("default")
    if not isinstance(default, str) or not default:
        raise SourceError(f"{where} has no `default:`; one of {', '.join(variants)} must be named")
    if default not in variants:
        raise SourceError(
            f"{where} defaults to `{default}`, which is not one of its variants: "
            f"{', '.join(variants)}"
        )
    return RomVariants(default, variants)
