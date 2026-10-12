"""`config/android.yaml`: how a copy over adb uses an Android device's two storages.

Only a run with `--adb` reads it, so a mistake in it stops no other run. ROMs and BIOS need no
setting -- they go on the SD card, or on internal storage when there is none -- so the file says
only what copy-library cannot know: which storage holds ES-DE's own folder, chosen when ES-DE was
set up, and how much of each storage to leave free.
"""

from dataclasses import dataclass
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


def _keep_free(value: object, path: Path) -> dict[str, int]:
    """Each storage's GB as bytes. A bool is refused although YAML's `yes` is an int to Python."""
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
        if isinstance(gb, bool) or not isinstance(gb, (int, float)) or gb < 0:
            raise AndroidConfigError(f"{path} `keep_free_gb:` `{storage}` is {gb!r}; it must be a "
                                     "number of GB, 0 or more")
        kept[storage] = int(gb * GB)
    return kept
