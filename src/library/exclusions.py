"""What is never copied, never counted and, for macOS's files, cleaned: one list, three readers.

The copy excludes these names, `check` does not count them, and `clean` deletes the macOS ones,
so "what counts as an Apple dropping" is answered in one place and cannot drift between copying
and cleaning. Each reader gets its own rendering of the same names below.
"""

# Everything macOS leaves on a volume. Matched by name, so a pattern covers a file or a
# directory: `.DS_Store` is always a file, `.Spotlight-V100` always a directory.
#
# Measured on this NAS 2026-09-21: 92 `.DS_Store` and zero of the other eight. So on the copy side
# this is mostly preventative -- it stops them spreading if a source tree is ever touched from
# macOS -- and on the clean side it is what Finder has already written to the cards.
MACOS_DROPPINGS = (
    "._*", ".DS_Store", ".apdisk",                        # files, anywhere
    ".Spotlight-V100", ".fseventsd", ".Trashes",          # directories, usually the volume root
    "._.Trashes", ".TemporaryItems", "__MACOSX",
)

# EmuDeck ships one of these per ROM folder; the trees this copier reads have none. Excluded from
# a copy, and not counted by `check`, because it is a platform's own metadata rather than content.
# **Not in MACOS_DROPPINGS, so `clean` never deletes it** -- it is somebody's file, not Apple's.
NOT_CONTENT = ("systeminfo.txt",)

EXCLUDED = MACOS_DROPPINGS + NOT_CONTENT


def rsync_args() -> list[str]:
    """rsync's form: each name excluded wherever it occurs, a directory with all it holds."""
    return [f"--exclude={pattern}" for pattern in EXCLUDED]


def find_args(action: str = "-print") -> str:
    """`find`'s form, listing exactly the files rsync would send -- `action` is what is done with
    each: printed, or, for an adb copy's listings, given to the command that says its size.

    A directory with an excluded name is pruned whole, as rsync's `--exclude` drops it whole: a
    plain `! -name` would skip only files of that name and count everything inside
    `__MACOSX/`, so a source holding nothing else read as full while copying nothing.
    """
    names = " -o ".join(f'-name "{pattern}"' for pattern in EXCLUDED)
    return f"\\( {names} \\) -prune -o -type f {action}"


def dropping_args(action: str) -> str:
    """`find`'s form of what `clean` removes: the macOS names alone, a directory whole."""
    names = " -o ".join(f'-name "{pattern}"' for pattern in MACOS_DROPPINGS)
    return f"\\( {names} \\) -prune {action}"


def dropping(name: str) -> str | None:
    """The macOS pattern this file or directory name is an instance of, or None. `._*` is the
    only glob; `._.Trashes` matches it too, and either answer deletes it."""
    for pattern in MACOS_DROPPINGS:
        if pattern.endswith("*"):
            stem = pattern[:-1]
            if name.startswith(stem) and name != stem:
                return pattern
        elif name == pattern:
            return pattern
    return None
