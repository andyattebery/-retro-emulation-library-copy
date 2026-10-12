"""Releases: the newest tag by its numbers, a branch's head, a tag peeled to its commit, and
GitHub's published releases. Tags and branches come from a real repository made in the test; the
GitHub API is answered by a fake `urlopen`."""

import io
import json
import os
import subprocess
import urllib.error
import urllib.request
from email.message import Message

import pytest

from library import releases
from library.checkouts import Repo
from library.releases import ReleaseError


def git(*args: str, cwd) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)


@pytest.fixture
def tagged(tmp_path):
    """Batocera's shape: version tags that sort wrongly as text, and a bootloader tag."""
    path = tmp_path / "repo"
    path.mkdir()
    git("init", "-q", "-b", "main", cwd=path)
    commits = {}
    for tag in ("batocera-9", "batocera-41", "batocera-43", "batocera-41.1", "uboot-rockpro64"):
        (path / "f").write_text(tag)
        git("add", "-A", cwd=path)
        git("commit", "-q", "-m", tag, cwd=path)
        commits[tag] = git("rev-parse", "HEAD", cwd=path)
        git("tag", tag, cwd=path)
    (path / "f").write_text("43.1")
    git("add", "-A", cwd=path)
    git("commit", "-q", "-m", "43.1", cwd=path)
    commits["batocera-43.1"] = git("rev-parse", "HEAD", cwd=path)
    git("tag", "-a", "batocera-43.1", "-m", "an annotated tag", cwd=path)
    return Repo("example.com", "owner/repo", url=f"file://{path}"), commits


def test_the_newest_tag_is_the_highest_numbers_not_the_last_in_text_order(tagged):
    repo, commits = tagged
    tag, commit = releases.newest_tag(repo, r"batocera-(\d+)(?:\.(\d+))?")
    assert (tag, commit) == ("batocera-43.1", commits["batocera-43.1"])


def test_an_annotated_tag_is_its_commit_not_the_tag_object(tagged):
    repo, commits = tagged
    assert releases.tag_commit(repo, "batocera-43.1") == commits["batocera-43.1"]
    assert releases.tag_commit(repo, "batocera-41") == commits["batocera-41"]


def test_a_branch_head_and_a_missing_ref_are_named(tagged):
    repo, commits = tagged
    assert releases.branch_head(repo, "main") == commits["batocera-43.1"]
    assert releases.head(repo) == commits["batocera-43.1"]
    with pytest.raises(ReleaseError, match="no-such-branch"):
        releases.branch_head(repo, "no-such-branch")
    with pytest.raises(ReleaseError, match="no tag matching"):
        releases.newest_tag(repo, r"v(\d+)")


def test_an_unreachable_repository_is_a_message(tmp_path):
    with pytest.raises(ReleaseError, match="owner/missing"):
        releases.branch_head(Repo("example.com", "owner/missing",
                                  url=f"file://{tmp_path}/missing"), "main")


# --- GitHub ---------------------------------------------------------------------------------


def answering(monkeypatch, answers: dict[str, object], seen: list | None = None):
    """`urlopen` answering each API path with JSON, or raising the HTTPError given for it."""
    def urlopen(request, timeout):
        url = request.full_url
        if seen is not None:
            seen.append(request)
        answer = answers[url.removeprefix(releases.API + "/")]
        if isinstance(answer, urllib.error.HTTPError):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


def release(tag, published, **flags):
    return {"tag_name": tag, "published_at": published, "draft": False, "prerelease": False,
            "assets": [], **flags}


REPO = Repo("github.com", "owner/thing")
LISTING = "repos/owner/thing/releases?per_page=100"


def test_the_newest_release_is_by_publication_skipping_drafts_and_prereleases(monkeypatch):
    answering(monkeypatch, {LISTING: [
        release("v2-beta", "2026-10-05T00:00:00Z", prerelease=True),
        release("v1.9", "2026-09-01T00:00:00Z"),
        release("v2", "2026-10-01T00:00:00Z"),
        release("v3", "2026-10-09T00:00:00Z", draft=True),
    ]})
    assert releases.newest_github_release(REPO)["tag_name"] == "v2"


def test_a_prefix_an_exclusion_and_a_date_narrow_the_choice(monkeypatch):
    """RetroDECK's components: only `main-*` builds, and only one published before the release."""
    answering(monkeypatch, {LISTING: [
        release("cooker-20261003-1432", "2026-10-03T14:32:15Z"),
        release("main-20261005-0100", "2026-10-05T01:00:00Z"),
        release("main-20261003-0649", "2026-10-03T06:50:09Z"),
        release("main-20261001-0000-beta", "2026-10-02T00:00:00Z"),
    ]})
    chosen = releases.newest_github_release(REPO, prefix="main-", exclude="beta",
                                            before="2026-10-03T08:21:47Z")
    assert chosen["tag_name"] == "main-20261003-0649"
    with pytest.raises(ReleaseError, match="no published release"):
        releases.newest_github_release(REPO, prefix="stable-")


def test_a_used_up_rate_limit_says_until_when_and_how_to_raise_it(monkeypatch):
    headers = Message()
    headers["X-RateLimit-Remaining"] = "0"
    headers["X-RateLimit-Reset"] = "1791993600"   # 2026-10-14 16:00 UTC
    limited = urllib.error.HTTPError("u", 403, "rate limit exceeded", headers, None)
    answering(monkeypatch, {LISTING: limited})
    with pytest.raises(ReleaseError, match="16:00 UTC.*GITHUB_TOKEN"):
        releases.newest_github_release(REPO)


def test_another_http_error_and_an_unreachable_api_are_messages(monkeypatch):
    answering(monkeypatch, {LISTING: urllib.error.HTTPError("u", 404, "Not Found", Message(),
                                                            None)})
    with pytest.raises(ReleaseError, match="404"):
        releases.newest_github_release(REPO)

    def offline(request, timeout):
        raise urllib.error.URLError("nodename nor servname provided")
    monkeypatch.setattr(urllib.request, "urlopen", offline)
    with pytest.raises(ReleaseError, match="could not reach"):
        releases.newest_github_release(REPO)


def test_a_github_token_is_sent_only_when_set(monkeypatch):
    seen = []
    answering(monkeypatch, {LISTING: [release("v1", "2026-01-01T00:00:00Z")]}, seen)
    releases.newest_github_release(REPO)
    monkeypatch.setenv("GITHUB_TOKEN", "abc")
    releases.newest_github_release(REPO)
    assert seen[0].get_header("Authorization") is None
    assert seen[1].get_header("Authorization") == "Bearer abc"


def test_a_commit_by_its_short_hash_and_the_newest_commit_before_a_time(monkeypatch):
    """muOS: the hash in its download names, and its extra repository's commit at that time."""
    full = "bc38efa090ed14cb2064482a284bb4ac1346e405"
    answering(monkeypatch, {
        "repos/owner/thing/commits/bc38efa0": {
            "sha": full, "commit": {"committer": {"date": "2026-03-01T05:52:14Z"}}},
        "repos/owner/thing/commits?until=2026-03-01T05:52:14Z&per_page=1": [{"sha": "f" * 40}],
    })
    assert releases.github_commit(REPO, "bc38efa0") == (full, "2026-03-01T05:52:14Z")
    assert releases.github_commit_before(REPO, "2026-03-01T05:52:14Z") == "f" * 40
