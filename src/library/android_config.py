"""`config/android.yaml`: how a copy over adb uses an Android device's two storages.

Only a run with `--adb` reads it, so a mistake in it stops no other run. ROMs and BIOS need no
setting -- they go on the SD card, or on internal storage when there is none -- so the file says
only what copy-library cannot know: which storage holds ES-DE's own folder, chosen when ES-DE was
set up, and how much of each storage to leave free. `--esde-dir` and `--keep-free-gb` say either for
one run.
"""

import math
from dataclasses import dataclass, replace
from pathlib import Path

from library.errors import LibraryError, load_yaml

# An Android device's two storages: its own shared storage, and the removable card.
STORAGES = ("internal", "sd")
GB = 1_000_000_000


class AndroidConfigError(LibraryError):
    """An android.yaml problem, named precisely enough to fix."""


@dataclass(frozen=True)
class AndroidConfig:
    # The storage whose root holds ES-DE's own `ES-DE` folder, where its media goes.
    esde_dir: str
    # Storage -> bytes a copy leaves free on it.
    keep_free: dict[str, int]

    @classmethod
    def load(cls, path: Path) -> "AndroidConfig":
        """Read and check the whole file; an AndroidConfigError names the first problem."""
        data = load_yaml(path, AndroidConfigError)
        if not isinstance(data, dict):
            raise AndroidConfigError(f"{path} must be a mapping of setting to value")
        for key in data:
            if key not in ("esde_dir", "keep_free_gb"):
                raise AndroidConfigError(f"{path} `{key}:` is not a setting; the file holds "
                                         "esde_dir and keep_free_gb")
        for key in ("esde_dir", "keep_free_gb"):
            if key not in data:
                raise AndroidConfigError(f"{path} has no `{key}:`")
        if data["esde_dir"] not in STORAGES:
            raise AndroidConfigError(f"{path} `esde_dir:` is {data['esde_dir']!r}; it must be "
                                     "internal or sd")
        return cls(data["esde_dir"], _keep_free(data["keep_free_gb"], path))

    def for_this_run(self, esde_dir: str | None, keep_free: list[str] | None) -> "AndroidConfig":
        """The config with what the flags say instead: `--esde-dir`, and each `--keep-free-gb
        STORAGE=GB`. An AndroidConfigError names a flag that does not say what it should."""
        kept = dict(self.keep_free)
        for pair in keep_free or []:
            storage, separator, gb = (part.strip() for part in pair.partition("="))
            try:
                number = float(gb)
            except ValueError:
                number = None
            if not separator or storage not in STORAGES or not _is_gb(number):
                raise AndroidConfigError(f"--keep-free-gb `{pair}` must be <storage>=<GB>, the "
                                         "storage internal or sd and the GB 0 or more, e.g. sd=10")
            kept[storage] = int(number * GB)
        return replace(self, esde_dir=esde_dir or self.esde_dir, keep_free=kept)


def _is_gb(value: object) -> bool:
    """A number of GB a storage can keep free. A bool is not one, although YAML's `yes` is an int
    to Python; nor is an infinite number or NaN, which YAML and `float` both read."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and 0 <= value * GB < math.inf)


def _keep_free(value: object, path: Path) -> dict[str, int]:
    """Each storage's GB as bytes."""
    if not isinstance(value, dict):
        raise AndroidConfigError(f"{path} `keep_free_gb:` must give internal and sd a number of GB")
    for storage in value:
        if storage not in STORAGES:
            raise AndroidConfigError(f"{path} `keep_free_gb:` `{storage}` is not a storage; "
                                     "they are internal and sd")
    kept = {}
    for storage in STORAGES:
        if storage not in value:
            raise AndroidConfigError(f"{path} `keep_free_gb:` has no `{storage}`")
        gb = value[storage]
        if not _is_gb(gb):
            raise AndroidConfigError(f"{path} `keep_free_gb:` `{storage}` is {gb!r}; it must be a "
                                     "number of GB, 0 or more")
        kept[storage] = int(gb * GB)
    return kept
