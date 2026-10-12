"""A platform's source at one commit: fetched with git into a cache, then listed and read without
a working tree.

Only what a scanner reads is downloaded. A fetch takes the commit and its directory trees but no
file contents (`--depth 1 --filter=blob:none`), and the files a scanner asks for come down in one
batch -- the request git itself makes when a partial clone needs objects. A distribution's
repository is gigabytes; a scan needs a few files of it.
"""

import os
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from library.errors import LibraryError
from library.paths import SOURCE_CACHE_DIR
from library.programs import run


class CheckoutError(LibraryError):
    """A repository or a commit that cannot be fetched or read."""


class NotInTree(CheckoutError):
    """A path a scanner needs that the commit does not have: the platform moved something."""


# Seconds one git command may take: a first fetch of a large repository's trees over a slow link.
TIMEOUT = 900


@dataclass(frozen=True)
class Repo:
    """A repository on a git host. `url` is for a test's local repository; a host is reached
    over https."""

    host: str
    path: str
    url: str = ""

    @property
    def remote(self) -> str:
        return self.url or f"https://{self.host}/{self.path}.git"


def fetch(repo: Repo, commit: str, ref: str | None = None) -> "Source":
    """`repo` at `commit`, a full hash, fetched into the cache unless it is there already.

    A host that will not serve a commit by its hash is asked for `ref` (a tag or branch), which
    must then be that commit.
    """
    directory = SOURCE_CACHE_DIR / repo.host / repo.path
    if not (directory / "HEAD").is_file():
        directory.mkdir(parents=True, exist_ok=True)
        _check(_git(directory, "init", "--bare", "-q"), repo, "set up a cache for")
        # A partial clone: objects left out by a filter are fetched from `origin` when asked for.
        for key, value in (("core.repositoryformatversion", "1"),
                           ("extensions.partialClone", "origin"),
                           ("remote.origin.promisor", "true"),
                           ("remote.origin.partialclonefilter", "blob:none")):
            _check(_git(directory, "config", key, value), repo, "set up a cache for")
    # Every time, so a repository whose address changed is fetched from the new one.
    _check(_git(directory, "config", "remote.origin.url", repo.remote), repo, "set up a cache for")
    if not _has(directory, commit):
        result = _fetch(directory, commit)
        if result.returncode != 0 and ref:
            result = _fetch(directory, ref)
            _check(result, repo, f"fetch {ref} of")
            if not _has(directory, commit):
                raise CheckoutError(f"{repo.path}: {ref} is not commit {commit[:8]}")
        _check(result, repo, f"fetch {commit[:8]} of")
    return Source(repo, commit, directory)


class Source:
    """One repository at one commit, read from the cache."""

    def __init__(self, repo: Repo, commit: str, directory: Path):
        self.repo = repo
        self.commit = commit
        self._directory = directory

    @property
    def label(self) -> str:
        return f"{self.repo.path} at {self.commit[:8]}"

    def files(self, prefix: str = "") -> list[str]:
        """Every file at or under `prefix` -- a file, or a directory ending in `/` -- sorted.
        Empty when there is none: whether that is a problem is the scanner's call."""
        return sorted(path for kind, _oid, path in self._entries([prefix] if prefix else [])
                      if kind == "blob")

    def folders(self, tree: str) -> list[str]:
        """The names of the directories directly inside `tree`, a path ending in `/`."""
        result = self._git("ls-tree", "-z", "-d", self.commit, "--", tree)
        names = [_name(record.split("\t", 1)[1]).rsplit("/", 1)[-1]
                 for record in result.split("\0") if record]
        if not names and not self.files(tree):
            raise NotInTree(f"{tree} is not in {self.label}")
        return sorted(names)

    def read(self, paths: list[str]) -> dict[str, str]:
        """Each file's text. Contents not yet in the cache come down in one fetch."""
        wanted = list(dict.fromkeys(paths))
        oids = {path: oid for kind, oid, path in self._entries(wanted) if kind == "blob"}
        for path in wanted:
            if path not in oids:
                raise NotInTree(f"{path} is not in {self.label}")
        missing = [oid for oid, state in self._states(list(oids.values())) if state == "missing"]
        if missing:
            result = _git(self._directory, "-c", "fetch.negotiationAlgorithm=noop", "fetch", "-q",
                          "--no-tags", "--no-write-fetch-head", "--recurse-submodules=no",
                          "--filter=blob:none", "--stdin", "origin",
                          input=("\n".join(missing) + "\n").encode())
            _check(result, self.repo, f"fetch {len(missing)} files of")
        contents = self._contents(list(dict.fromkeys(oids.values())))
        return {path: contents[oids[path]] for path in wanted}

    # -- git ------------------------------------------------------------------------------

    def _git(self, *args: str) -> str:
        result = _git(self._directory, *args)
        _check(result, self.repo, "read")
        return result.stdout.decode("utf-8", "surrogateescape")

    def _entries(self, paths: list[str]) -> list[tuple[str, str, str]]:
        """(type, object id, path) for every file and tree at or under `paths`."""
        found = []
        for start in range(0, max(len(paths), 1), 500):   # well under any argument-list limit
            output = self._git("ls-tree", "-r", "-z", self.commit, "--", *paths[start:start + 500])
            for record in output.split("\0"):
                if record:
                    meta, path = record.split("\t", 1)
                    _mode, kind, oid = meta.split()
                    found.append((kind, oid, _name(path)))
        return found

    def _states(self, oids: list[str]) -> list[tuple[str, str]]:
        """(object id, `blob` or `missing`) for each object, without fetching any."""
        result = _git(self._directory, "cat-file", "--batch-check",
                      input=("\n".join(oids) + "\n").encode())
        _check(result, self.repo, "read")
        states = []
        for line in result.stdout.decode().splitlines():
            parts = line.split()
            states.append((parts[0], parts[1]))
        return states

    def _contents(self, oids: list[str]) -> dict[str, str]:
        result = _git(self._directory, "cat-file", "--batch",
                      input=("\n".join(oids) + "\n").encode())
        _check(result, self.repo, "read")
        out, position, contents = result.stdout, 0, {}
        for oid in oids:
            header_end = out.index(b"\n", position)
            header = out[position:header_end].split()
            if header[1] == b"missing":
                raise CheckoutError(f"{self.repo.path}: {oid[:8]} did not download")
            size = int(header[2])
            contents[oid] = out[header_end + 1:header_end + 1 + size].decode("utf-8", "replace")
            position = header_end + 1 + size + 1
        return contents


def _name(path: str) -> str:
    """A path as text in one Unicode form: macOS writes é one way, Linux the other."""
    return unicodedata.normalize("NFC", path)


def _git(directory: Path, *args: str, input: bytes | None = None):
    # No password prompt (a renamed or private repository would hang a scan), no fetching one
    # object at a time behind our back, and paths taken literally: folder names hold brackets.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
           "GIT_LITERAL_PATHSPECS": "1"}
    return run(["git", "-C", str(directory), *args], input=input, capture_output=True, env=env,
               timeout=TIMEOUT)


def _fetch(directory: Path, what: str):
    return _git(directory, "fetch", "-q", "--depth", "1", "--filter=blob:none", "--no-tags",
                "origin", what)


def _has(directory: Path, commit: str) -> bool:
    return _git(directory, "cat-file", "-e", f"{commit}^{{commit}}").returncode == 0


def _check(result, repo: Repo, doing: str) -> None:
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise CheckoutError(f"could not {doing} {repo.path} ({repo.remote}): "
                            f"{detail[-1] if detail else f'git exit {result.returncode}'}")
