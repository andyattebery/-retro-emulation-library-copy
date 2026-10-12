"""The one error type copy-library reports, and reading the files it reports on.

Every refusal is a `LibraryError`. `copy_library.main` catches that one type and prints its
message, so a new kind of refusal cannot fall through to a traceback by being left off a list.
"""

from pathlib import Path

import yaml


class LibraryError(ValueError):
    """A problem with an input, named precisely enough to fix: printed, and the run exits 1."""


def read_text(path: Path, error: type[LibraryError]) -> str:
    """A file's text, or `error` saying why it cannot be read: missing, a directory, unreadable,
    or not UTF-8."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise error(f"no file at {path}") from None
    except UnicodeDecodeError as problem:
        raise error(f"{path} is not UTF-8 text ({problem.reason} at byte {problem.start})") from None
    except OSError as problem:
        raise error(f"{path} cannot be read: {problem.strerror or problem}") from None


def load_yaml(path: Path, error: type[LibraryError]) -> object:
    """A YAML file's contents, or `error` saying why it cannot be read or parsed."""
    text = read_text(path, error)
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as problem:
        raise error(f"{path} is not valid YAML: {' '.join(str(problem).split())}") from None
