"""Checkouts: a repository at one commit, fetched without file contents, listed, and read in one
batch. Real git, against a repository made in the test and served over file://."""

import os
import subprocess

import pytest

from library import checkouts
from library.checkouts import CheckoutError, NotInTree, Repo


def git(*args: str, cwd) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No global or system git config (the owner's signing settings would break the commits),
    and a cache inside the test's own directory."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setattr(checkouts, "SOURCE_CACHE_DIR", tmp_path / "cache")


FILES = {
    "resources/systems/es_systems.xml": "<systemList>\n  <system/>\n</systemList>\n",
    "Roms/Game Boy (GB)/.keep": "",
    "Roms/Pokémon mini (PKM)/.keep": "",
    "Roms/readme.txt": "not a folder\n",
    "big/unread.bin": "x" * 5000,
}


@pytest.fixture
def server(tmp_path):
    """A repository allowing what GitHub allows: filtered fetches, and objects by their hash."""
    path = tmp_path / "server"
    path.mkdir()
    git("init", "-q", "-b", "main", cwd=path)
    for name, text in FILES.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text, encoding="utf-8")
    git("add", "-A", cwd=path)
    git("commit", "-q", "-m", "one", cwd=path)
    git("tag", "v1", cwd=path)
    git("config", "uploadpack.allowFilter", "true", cwd=path)
    git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=path)
    return Repo("example.com", "owner/server", url=f"file://{path}"), git("rev-parse", "HEAD",
                                                                           cwd=path)


def cached(oid: str) -> bool:
    """Whether the cache holds an object, without fetching it."""
    directory = checkouts.SOURCE_CACHE_DIR / "example.com" / "owner" / "server"
    return subprocess.run(["git", "-C", str(directory), "cat-file", "-e", oid],
                          env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
                          capture_output=True).returncode == 0


def test_a_fetch_lists_every_file_and_downloads_only_what_is_read(server):
    repo, commit = server
    source = checkouts.fetch(repo, commit)
    assert source.files("resources/") == ["resources/systems/es_systems.xml"]
    assert "big/unread.bin" in source.files()
    unread = git("rev-parse", f"{commit}:big/unread.bin", cwd=repo.url[len("file://"):])
    assert not cached(unread)
    assert source.read(["resources/systems/es_systems.xml"]) == {
        "resources/systems/es_systems.xml": FILES["resources/systems/es_systems.xml"]}
    assert not cached(unread)


def test_folders_are_the_directories_inside_a_tree_by_their_own_names(server):
    """Unicode names come back as text, not git's octal quoting, and in one normal form."""
    source = checkouts.fetch(*server)
    assert source.folders("Roms/") == ["Game Boy (GB)", "Pokémon mini (PKM)"]


def test_a_path_the_commit_does_not_have_is_named(server):
    source = checkouts.fetch(*server)
    with pytest.raises(NotInTree, match="nope.txt"):
        source.read(["resources/systems/es_systems.xml", "nope.txt"])
    with pytest.raises(NotInTree, match="Bios/"):
        source.folders("Bios/")
    assert source.files("nope/") == []


def test_a_commit_already_fetched_needs_no_network(server):
    repo, commit = server
    checkouts.fetch(repo, commit).read(["Roms/readme.txt"])
    gone = Repo(repo.host, repo.path, url="file:///nowhere/at/all")
    assert checkouts.fetch(gone, commit).read(["Roms/readme.txt"]) == {
        "Roms/readme.txt": "not a folder\n"}


def strict_with_a_later_commit(repo: Repo, monkeypatch) -> None:
    """A host that serves refs but not hashes, and a later commit on the branch.

    The refusal is simulated at the fetch: a real server serves any advertised commit by hash,
    and the fixture's commit is advertised (it is tagged)."""
    real_fetch = checkouts._fetch
    monkeypatch.setattr(checkouts, "_fetch", lambda directory, what: (
        subprocess.CompletedProcess([], 128, b"", b"error: Server does not allow request for "
                                                  b"unadvertised object")
        if len(what) == 40 else real_fetch(directory, what)))
    path = repo.url[len("file://"):]
    with open(os.path.join(path, "later.txt"), "w") as later:
        later.write("later\n")
    git("add", "-A", cwd=path)
    git("commit", "-q", "-m", "two", cwd=path)


def test_a_host_that_will_not_serve_a_hash_is_asked_for_the_ref(server, monkeypatch):
    repo, commit = server
    strict_with_a_later_commit(repo, monkeypatch)
    source = checkouts.fetch(repo, commit, ref="refs/tags/v1")
    assert source.commit == commit and "later.txt" not in source.files()


def test_a_ref_that_is_not_the_commit_is_refused(server, monkeypatch):
    repo, commit = server
    strict_with_a_later_commit(repo, monkeypatch)
    with pytest.raises(CheckoutError, match="not commit"):
        checkouts.fetch(repo, commit, ref="refs/heads/main")


def test_an_unreachable_repository_is_a_message_not_a_prompt(tmp_path):
    repo = Repo("example.com", "owner/missing", url=f"file://{tmp_path}/missing")
    with pytest.raises(CheckoutError, match="owner/missing"):
        checkouts.fetch(repo, "0" * 40)
