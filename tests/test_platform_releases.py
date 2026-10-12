"""Each platform's release rule, built from the release pieces, which are faked here: what is
tested is the rules' own logic -- RetroDECK's chain and muOS's build hash above all."""

import pytest

from library import checkouts, platform_scans, releases
from library.checkouts import Repo
from library.releases import Release, ReleaseError

REPO = Repo("github.com", "owner/thing")


def test_a_github_release_rule_is_the_tag_and_the_commit_it_names(monkeypatch):
    seen = {}

    def newest(repo, prefix="", exclude=None, before=None):
        seen.update(repo=repo, exclude=exclude)
        return {"tag_name": "v2", "published_at": "2026-10-01T00:00:00Z"}
    monkeypatch.setattr(releases, "newest_github_release", newest)
    monkeypatch.setattr(releases, "tag_commit", lambda repo, tag: "c" * 40)
    rule = platform_scans.github_release(REPO, exclude="(?i)beta")
    assert rule() == Release("v2", {"owner/thing": "c" * 40}, {"owner/thing": "refs/tags/v2"})
    assert seen == {"repo": REPO, "exclude": "(?i)beta"}


def test_a_tag_rule_and_a_branch_rule(monkeypatch):
    monkeypatch.setattr(releases, "newest_tag", lambda repo, pattern: ("batocera-43.1", "d" * 40))
    monkeypatch.setattr(releases, "branch_head", lambda repo, branch: "e" * 40)
    assert platform_scans.newest_tag(REPO, r"batocera-(\d+)")() == Release(
        "batocera-43.1", {"owner/thing": "d" * 40}, {"owner/thing": "refs/tags/batocera-43.1"})
    assert platform_scans.branch(REPO, "main")() == Release(
        "main", {"owner/thing": "e" * 40}, {"owner/thing": "refs/heads/main"})


# --- RetroDECK ------------------------------------------------------------------------------

LISTING = ("# Components Version Summary\n\n| Component | Version | Built at | Mode |\n|---|---|---|---|\n"
           "| es-de | retrodeck-main-20260926-172324 | 2026-10-03 06:41:44 UTC | built |\n")
ASSET = {"name": "components_version_list.md", "browser_download_url": "https://example/list.md"}


@pytest.fixture
def retrodeck(monkeypatch):
    state = {"assets": [ASSET], "listing": LISTING, "asked": []}

    def newest(repo, prefix="", exclude=None, before=None):
        state["asked"].append((repo.path, prefix, before))
        if repo.path == "RetroDECK/RetroDECK":
            return {"tag_name": "0.10.10b", "published_at": "2026-10-03T08:21:47Z"}
        return {"tag_name": "main-20261003-0649", "published_at": "2026-10-03T06:50:09Z",
                "assets": state["assets"]}
    monkeypatch.setattr(releases, "newest_github_release", newest)
    monkeypatch.setattr(releases, "download", lambda url: state["listing"])
    monkeypatch.setattr(releases, "tag_commit", lambda repo, tag: {
        "retrodeck-main-20260926-172324": "e" * 40, "main-20261003-0649": "f" * 40}[tag])
    return state


def test_retrodeck_is_the_components_build_its_release_shipped_and_the_es_de_build_it_names(
        retrodeck):
    release = platform_scans.retrodeck_newest()
    assert release.name == "0.10.10b"
    assert release.commits == {"RetroDECK/ES-DE": "e" * 40, "RetroDECK/components": "f" * 40}
    assert release.refs["RetroDECK/ES-DE"] == "refs/tags/retrodeck-main-20260926-172324"
    # The components build is a `main-*` one, published before the release.
    assert retrodeck["asked"][1] == ("RetroDECK/components", "main-", "2026-10-03T08:21:47Z")


def test_retrodeck_without_its_version_list_or_an_es_de_row_is_a_message(retrodeck):
    retrodeck["listing"] = LISTING.replace("es-de", "pcsx2")
    with pytest.raises(ReleaseError, match="names no es-de build"):
        platform_scans.retrodeck_newest()
    retrodeck["assets"] = []
    with pytest.raises(ReleaseError, match="components_version_list.md"):
        platform_scans.retrodeck_newest()


# --- muOS -----------------------------------------------------------------------------------

RECORDS = {
    "_data/releases/2601_0.yml": 'ver: "2601.0"\ncode: "Jacaranda"\ntype: archive\n',
    "_data/releases/2601_1.yml": 'ver: "2601.1"\ncode: "Funky Jacaranda"\ntype: current\n',
    "_data/releases/2606_0.yml": 'ver: "2606.0"\ncode: "Andromeda"\ntype: progress\n',
}
DEVICES = {
    "_data/devices/rg35xx-h.yml": (
        "name: RG35XX H\ndownloads:\n  - variant:\n    hash: " + "8" * 64 + "\n"
        "    gofile: https://store/direct/x/MustardOS_RG35XX-H_2601.1_FUNKY_JACARANDA-bc38efa0.img.gz\n"
        "    torrent: MustardOS_RG35XX-H_2601.1_FUNKY_JACARANDA-bc38efa0\n"),
    "_data/devices/rg34xx-sp.yml": (
        "downloads:\n  - variant:\n"
        "    torrent: MustardOS_RG34XX-SP_1GB_2601.1_FUNKY_JACARANDA-bc38efa0\n"),
}


class FakeSite:
    def __init__(self, files):
        self.files_by_path = files

    def files(self, prefix=""):
        return sorted(path for path in self.files_by_path if path.startswith(prefix))

    def read(self, paths):
        return {path: self.files_by_path[path] for path in paths}


@pytest.fixture
def muos(monkeypatch):
    state = {"files": {**RECORDS, **DEVICES}, "asked": []}
    monkeypatch.setattr(releases, "head", lambda repo: "5" * 40)
    monkeypatch.setattr(checkouts, "fetch", lambda repo, commit, ref=None: FakeSite(state["files"]))

    def commit(repo, ref):
        state["asked"].append(("commit", repo.path, ref))
        return "bc38efa090ed14cb2064482a284bb4ac1346e405", "2026-03-01T05:52:14Z"

    def before(repo, time):
        state["asked"].append(("before", repo.path, time))
        return "f980543dd60c832013758eb6f7027a4eaa157b7a"
    monkeypatch.setattr(releases, "github_commit", commit)
    monkeypatch.setattr(releases, "github_commit_before", before)
    return state


def test_muos_is_its_current_record_and_the_build_hash_its_downloads_carry(muos):
    release = platform_scans.muos_newest()
    assert release.name == "2601.1"
    assert release.commits == {"MustardOS/internal": "bc38efa090ed14cb2064482a284bb4ac1346e405",
                               "MustardOS/extra": "f980543dd60c832013758eb6f7027a4eaa157b7a"}
    assert muos["asked"] == [("commit", "MustardOS/internal", "bc38efa0"),
                             ("before", "MustardOS/extra", "2026-03-01T05:52:14Z")]


def test_muos_downloads_that_disagree_on_the_build_are_named(muos):
    muos["files"]["_data/devices/rg34xx-sp.yml"] = DEVICES["_data/devices/rg34xx-sp.yml"].replace(
        "bc38efa0", "ec9e9f32")
    with pytest.raises(ReleaseError, match="bc38efa0.*ec9e9f32"):
        platform_scans.muos_newest()


def test_muos_with_no_download_for_the_current_release_is_named(muos):
    for path in DEVICES:
        muos["files"][path] = DEVICES[path].replace("2601.1", "2601.0")
    with pytest.raises(ReleaseError, match="2601.1"):
        platform_scans.muos_newest()


@pytest.mark.parametrize("current", [0, 2])
def test_muos_needs_exactly_one_current_release_record(muos, current):
    records = {path: text.replace("type: current", "type: archive") for path, text in RECORDS.items()}
    if current == 2:
        records["_data/releases/2606_0.yml"] = RECORDS["_data/releases/2606_0.yml"].replace(
            "progress", "current")
        records["_data/releases/2601_1.yml"] = RECORDS["_data/releases/2601_1.yml"]
    muos["files"] = {**records, **DEVICES}
    with pytest.raises(ReleaseError, match="current"):
        platform_scans.muos_newest()
