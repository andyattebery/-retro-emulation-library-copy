"""`copy-library clean`: remove what macOS left on a card, mounted here or in an Android device.

Excluding these on copy does not help with the ones already there: Finder writes them every time a
card is mounted to copy onto, and they stay on it when it goes into a device.

It deletes exactly the macOS names the copy excludes and `check` ignores (`exclusions`), because
copying and cleaning must agree about what an Apple dropping is. `systeminfo.txt` is not one of
them and is never deleted: it is a platform's own metadata, not Apple's.

Lists by default and removes nothing without `--yes`: the safe default is the one you get by not
thinking about it. `--eject` ejects the card once it is clean, so cleaning is the last thing done
before the card comes out -- after Finder has had its chance to write.
"""

import os
import shutil

from library.exclusions import MACOS_DROPPINGS, dropping
from library.programs import run
from library.transport import AdbPlace, DestinationError
from library.units import human


def find(root: str) -> list[tuple[str, str, int]]:
    """Every dropping under `root`, as (pattern, path, bytes).

    A matched *directory* is reported whole and not descended into: `.Spotlight-V100` holds
    thousands of index files and its size is what a person wants to see, not its contents.
    """
    found: list[tuple[str, str, int]] = []
    for parent, directories, files in os.walk(root):
        keep = []
        for name in directories:
            pattern = dropping(name)
            path = os.path.join(parent, name)
            if pattern:
                found.append((pattern, path, _tree_bytes(path)))
            else:
                keep.append(name)
        # Pruning in place is what stops os.walk descending into a directory being removed.
        directories[:] = keep
        for name in files:
            pattern = dropping(name)
            if pattern:
                path = os.path.join(parent, name)
                found.append((pattern, path, _size(path)))
    return found


def clean(root: str, confirmed: bool, eject: bool = False) -> int:
    """List what would go; delete it only with `--yes`; then, with `eject`, eject the card."""
    if os.path.abspath(root) == os.sep:
        print("refusing to clean the root of the filesystem.")
        return 1
    if not os.path.isdir(root):
        print(f"`{root}` is not a directory.")
        return 1
    if eject and not os.path.ismount(root):
        # Before anything is removed: ejecting whatever volume holds a folder would surprise.
        print(f"`{root}` is not a mounted volume, so --eject has nothing to eject.")
        return 1

    found = find(root)
    if not found:
        print(f"{root}: nothing macOS left behind.")
        return _eject(root) if eject else 0

    total = _show(root, found, confirmed)
    if not confirmed:
        return 1

    removed = failed = 0
    for _pattern, path, _size in found:
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
            removed += 1
        except FileNotFoundError:
            # Already gone -- a directory removed above may have carried it.
            removed += 1
        except OSError as error:
            failed += 1
            print(f"  could not remove {path}: {error}")
    print(f"{root}: removed {removed} of {len(found)}, {human(total)}"
          + (f"; {failed} failed" if failed else ""))
    if failed:
        return 1
    return _eject(root) if eject else 0


def clean_device(device: AdbPlace, under: str, confirmed: bool) -> int:
    """`clean` for the Android device adb reaches: the folder `under` the root of each of its
    storages ("" for the roots themselves), apart from the apps' own `Android` folders."""
    if not under.isprintable():
        # Internal storage can ignore such a character when it looks a name up, so the folder found
        # would be another than the one this name can be checked as.
        raise DestinationError(f"{under!r} holds a character that does not show: type it again.")
    # As the storages read a name: in any case, and without a dot at its end.
    if under.partition("/")[0].rstrip(".").casefold() == "android":
        raise DestinationError(f"{under} is in the storages' `Android` folder, which holds the "
                               "apps' own files: clean leaves it alone.")
    storages = device.storages()
    if under and not any(device.is_dir(f"{root}/{under}") for root in storages.values()):
        raise DestinationError(f"{under} is on neither internal storage nor an SD card of "
                               f"{device.label}.")

    def search() -> list[tuple[str, str, int]]:
        return [(dropping(os.path.basename(path)), path, size)
                for path, size in device.droppings(storages, under)]
    found = search()
    if not found:
        print(f"{device.label}: nothing macOS left behind.")
        return 0
    total = _show(device.label, found, confirmed)
    if not confirmed:
        return 1

    complaints = device.remove([path for _pattern, path, _size in found])
    # Searched again rather than counted from `rm`: what is still there was not removed.
    left = search()
    for _pattern, path, _size in left:
        print(f"  could not remove {path}")
    if left and complaints:
        print(complaints)
    gone = total - sum(size for _pattern, _path, size in left)
    print(f"{device.label}: removed {len(found) - len(left)} of {len(found)}, {human(gone)}"
          + (f"; {len(left)} failed" if left else ""))
    return 1 if left else 0


def _show(where: str, found: list[tuple[str, str, int]], confirmed: bool) -> int:
    """Print what was found, by pattern, and unless it is about to be removed each path. Returns
    its size."""
    by_pattern: dict[str, list[int]] = {}
    for pattern, _path, size in found:
        by_pattern.setdefault(pattern, []).append(size)
    total = sum(size for _pattern, _path, size in found)

    print(f"{where} holds {len(found)} things macOS left behind, {human(total)}:")
    for pattern in MACOS_DROPPINGS:
        sizes = by_pattern.get(pattern)
        if sizes:
            print(f"  {pattern:<18} {len(sizes):>5}  {human(sum(sizes))}")

    if not confirmed:
        # Every path, not a sample: this is the only chance to see what would go, and a
        # truncated list is how a surprise gets through.
        print()
        for _pattern, path, _size in found:
            print(f"  {path}")
        print("\nAdd --yes to remove them.")
    return total


def _eject(root: str) -> int:
    """`diskutil eject`, which says what it did; 1 if it could not."""
    return 0 if run(["diskutil", "eject", root]).returncode == 0 else 1


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _tree_bytes(path: str) -> int:
    return sum(_size(os.path.join(parent, name))
               for parent, _directories, files in os.walk(path) for name in files)
