"""Which release of a platform is the newest, and which commit it is.

Each project marks a release its own way, so these are the pieces each platform's rule is made of
(`platform_scans.py`): a repository's tags and branches, read with `git ls-remote`; its GitHub
releases and commits, from GitHub's API; and a file attached to a release. Source itself is
fetched by `checkouts.py`.
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

from library.checkouts import Repo
from library.errors import LibraryError
from library.programs import run


class ReleaseError(LibraryError):
    """A release that cannot be found: a host that does not answer, an answer of an unexpected
    shape, or a rule that matches nothing."""


API = "https://api.github.com"
TIMEOUT = 60


@dataclass(frozen=True)
class Release:
    """A platform's release: its name, and the commit of each repository its folders are read
    from, keyed by the repository's path. `refs` names a tag or branch for a commit where one is
    known, for a host that will not serve a commit by its hash."""

    name: str
    commits: dict[str, str]
    refs: dict[str, str]


# -- git ------------------------------------------------------------------------------------


def remote_refs(repo: Repo, *patterns: str) -> dict[str, str]:
    """Ref name -> commit for the refs matching `patterns`; an annotated tag is peeled to the
    commit it names."""
    result = run(["git", "ls-remote", repo.remote, *patterns], capture_output=True, text=True,
                 env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=TIMEOUT)
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()
        raise ReleaseError(f"could not list the refs of {repo.path} ({repo.remote}): "
                           f"{detail[-1] if detail else f'git exit {result.returncode}'}")
    refs: dict[str, str] = {}
    peeled: dict[str, str] = {}
    for line in result.stdout.splitlines():
        oid, _, name = line.partition("\t")
        if name.endswith("^{}"):
            peeled[name[:-len("^{}")]] = oid
        else:
            refs[name] = oid
    return refs | peeled


def newest_tag(repo: Repo, pattern: str) -> tuple[str, str]:
    """The tag matching `pattern` whose numbers -- the pattern's groups -- are highest, and its
    commit. By numbers, because as text `batocera-9` sorts after `batocera-43`."""
    regex = re.compile(pattern)
    candidates = []
    for name, commit in remote_refs(repo, "refs/tags/*").items():
        tag = name.removeprefix("refs/tags/")
        match = regex.fullmatch(tag)
        if match:
            candidates.append((tuple(int(group or 0) for group in match.groups()), tag, commit))
    if not candidates:
        raise ReleaseError(f"{repo.path} has no tag matching {pattern}")
    _numbers, tag, commit = max(candidates)
    return tag, commit


def tag_commit(repo: Repo, tag: str) -> str:
    """The commit a tag names."""
    refs = remote_refs(repo, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}")
    if f"refs/tags/{tag}" not in refs:
        raise ReleaseError(f"{repo.path} has no tag {tag}")
    return refs[f"refs/tags/{tag}"]


def branch_head(repo: Repo, branch: str) -> str:
    """The commit a branch is at."""
    refs = remote_refs(repo, f"refs/heads/{branch}")
    if f"refs/heads/{branch}" not in refs:
        raise ReleaseError(f"{repo.path} has no branch {branch}")
    return refs[f"refs/heads/{branch}"]


def head(repo: Repo) -> str:
    """The commit the repository's default branch is at."""
    refs = remote_refs(repo, "HEAD")
    if "HEAD" not in refs:
        raise ReleaseError(f"{repo.path} has no default branch")
    return refs["HEAD"]


# -- GitHub ---------------------------------------------------------------------------------


def github(path: str) -> object:
    """GitHub's API answer for `path`, as JSON. Without `GITHUB_TOKEN` in the environment GitHub
    allows 60 requests an hour, which a run over every platform stays well inside."""
    body = _get(f"{API}/{path}", "application/vnd.github+json", path)
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise ReleaseError(f"GitHub's answer for {path} is not JSON") from None


def download(url: str) -> str:
    """A file attached to a release, as text."""
    return _get(url, "application/octet-stream", url).decode("utf-8", "replace")


def github_releases(repo: Repo) -> list[dict]:
    """The repository's published releases, newest first by when they were published -- not
    GitHub's own "latest", which is whatever a maintainer last marked -- without drafts or
    prereleases. The newest hundred."""
    found = github(f"repos/{repo.path}/releases?per_page=100")
    if not isinstance(found, list):
        raise ReleaseError(f"GitHub's list of {repo.path}'s releases is not a list")
    published = [release for release in found
                 if isinstance(release, dict) and release.get("published_at")
                 and not release.get("draft") and not release.get("prerelease")]
    return sorted(published, key=lambda release: release["published_at"], reverse=True)


def newest_github_release(repo: Repo, prefix: str = "", exclude: str | None = None,
                          before: str | None = None) -> dict:
    """The newest published release whose tag starts with `prefix`, does not match `exclude`,
    and that was published no later than `before` (an ISO time), if given."""
    for release in github_releases(repo):
        tag = release.get("tag_name", "")
        if not tag.startswith(prefix) or (exclude and re.search(exclude, tag)):
            continue
        if before and release["published_at"] > before:
            continue
        return release
    narrowed = "".join([f" tagged {prefix}*" if prefix else "",
                        f" not matching {exclude}" if exclude else "",
                        f" before {before}" if before else ""])
    raise ReleaseError(f"{repo.path} has no published release{narrowed} among its newest hundred")


def github_commit(repo: Repo, ref: str) -> tuple[str, str]:
    """The full hash and the commit time of `ref`, which may be a short hash."""
    found = github(f"repos/{repo.path}/commits/{urllib.parse.quote(ref)}")
    try:
        return found["sha"], found["commit"]["committer"]["date"]
    except (KeyError, TypeError):
        raise ReleaseError(f"{ref} is not a commit in {repo.path}") from None


def github_commit_before(repo: Repo, time: str) -> str:
    """The newest commit on the repository's default branch made no later than `time`."""
    found = github(f"repos/{repo.path}/commits?until={time}&per_page=1")
    if not isinstance(found, list) or not found or "sha" not in found[0]:
        raise ReleaseError(f"{repo.path} has no commit before {time}")
    return found[0]["sha"]


def _get(url: str, accept: str, what: str) -> bytes:
    request = urllib.request.Request(url, headers={"Accept": accept,
                                                   "User-Agent": "scan-layouts"})
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code in (403, 429) and error.headers.get("X-RateLimit-Remaining") == "0":
            reset = datetime.fromtimestamp(int(error.headers.get("X-RateLimit-Reset", "0")),
                                           timezone.utc)
            raise ReleaseError(f"GitHub's request limit is used up until {reset:%H:%M} UTC; "
                               "set GITHUB_TOKEN to raise it") from None
        raise ReleaseError(f"GitHub answered {error.code} {error.reason} for {what}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ReleaseError(f"could not reach GitHub for {what}: "
                           f"{getattr(error, 'reason', None) or error}") from None
