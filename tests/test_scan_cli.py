"""`scan-layouts`: releases, the report of a scan, the reviewed-only check, and accept. A made-up
platform answers from tables keyed by commit, so no test fetches anything; the layout document is
made up and real."""

import json

import pytest

from library import checkouts, layouts, platform_scans, scan
from library.checkouts import NotInTree, Repo
from library.platform_scans import Found, Platform, ScannerProblem
from library.releases import Release, ReleaseError

OLD, NEW = "1" * 40, "2" * 40
LAYOUT = {
    "format": layouts.FORMAT, "label": "Made Up", "roms": "{dst}/roms/{dir}",
    "default_bios_dir": "{dst}/bios",
    "systems": {"nintendo_snes": {"rom_dirs": ["snes"]},
                "sega_dreamcast": {"rom_dirs": ["dc"], "bios_dirs": ["{dst}/bios/dc"]},
                "snk_neo_geo": {"rom_dirs": ["neogeo"], "bios_dirs": ["{dst}/roms/neogeo"]}},
    "reviewed": {"release": "v1", "commits": {"owner/repo": OLD}},
    "not_in_source": {"{dst}/roms/neogeo": "the owner's convention"},
}


class FakeSource:
    def __init__(self, commit):
        self.commit = commit


def found(roms, bios) -> Found:
    result = Found()
    for name in roms:
        result.add_rom(name, name.upper(), f"systems.xml:{len(name)}")
    for folder in bios:
        result.add_bios(folder, "bios", "scripts/start.sh:1")
    return result


@pytest.fixture
def platform(tmp_path, monkeypatch):
    """A layout called `made-up`, and its platform: `tables` maps a commit to what its scan
    finds (or the exception it raises); `newest` is the release the platform reports."""
    monkeypatch.setattr(layouts, "LIBRARY_LAYOUT_DIR", tmp_path)
    (tmp_path / "made-up.json").write_text(json.dumps(LAYOUT, indent=2, sort_keys=True) + "\n")
    state = {"newest": Release("v2", {"owner/repo": NEW}, {}),
             "tables": {OLD: found(["snes", "dc", "neogeo", "gb"], ["{dst}/bios", "{dst}/bios/dc"]),
                        NEW: found(["snes", "dc", "neogeo", "gb"], ["{dst}/bios", "{dst}/bios/dc"])}}

    def newest():
        if isinstance(state["newest"], Exception):
            raise state["newest"]
        return state["newest"]

    def scanner(sources):
        answer = state["tables"][sources["owner/repo"].commit]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(checkouts, "fetch", lambda repo, commit, ref=None: FakeSource(commit))
    # The only platform, so `releases` contacts nothing real.
    monkeypatch.setattr(platform_scans, "PLATFORMS", {"made-up": Platform(
        "made-up", {"owner/repo": Repo("example.com", "owner/repo")}, newest, scanner)})
    return state


def run(capsys, *argv):
    code = scan.main(list(argv))
    return code, capsys.readouterr().out


def reviewed_now(tmp_path):
    return json.loads((tmp_path / "made-up.json").read_text())["reviewed"]


def test_releases_says_which_platform_is_up_to_date_and_which_has_a_newer_release(
        platform, capsys):
    code, out = run(capsys, "releases")
    assert code == 0 and "made-up" in out and "v1 reviewed" in out and "v2 newest" in out
    platform["newest"] = Release("v1", {"owner/repo": OLD}, {})
    code, out = run(capsys, "releases")
    assert code == 0 and "up to date" in out


def test_releases_lists_the_others_when_one_platform_cannot_be_reached(platform, capsys):
    platform["newest"] = ReleaseError("could not reach GitHub for repos/owner/repo/releases")
    code, out = run(capsys, "releases")
    assert code == 1 and "could not reach GitHub" in out


def test_a_scan_with_nothing_changed_says_so(platform, capsys):
    code, out = run(capsys, "scan", "made-up")
    assert code == 0 and "No change" in out
    assert "the owner's convention" in out   # not from source, listed every time


def test_a_scan_lists_new_and_gone_folders_with_where_each_was_seen(platform, capsys):
    platform["tables"][NEW] = found(["snes", "dc", "neogeo", "gbc"], ["{dst}/bios", "{dst}/bios/dc",
                                                                       "{dst}/bios/ps2"])
    code, out = run(capsys, "scan", "made-up")
    assert code == 0
    assert "New ROM folders" in out and "gbc" in out and "GBC" in out and "systems.xml:3" in out
    assert "Gone ROM folders" in out and "gb " in out
    assert "New BIOS folders" in out and "{dst}/bios/ps2" in out
    assert "Broken" not in out


def test_a_mapped_folder_the_new_release_lacks_is_broken(platform, capsys):
    platform["tables"][NEW] = found(["snes", "neogeo"], ["{dst}/bios"])
    code, out = run(capsys, "scan", "made-up")
    assert code == 1
    broken = out.split("Broken")[1]
    assert "dc" in broken and "sega_dreamcast" in broken and "{dst}/bios/dc" in broken


def test_a_scanner_problem_is_reported_instead_of_a_comparison(platform, capsys):
    platform["tables"][NEW] = NotInTree("resources/systems.xml is not in owner/repo at 22222222")
    code, out = run(capsys, "scan", "made-up")
    assert code == 1 and "Scanner problem" in out and "resources/systems.xml" in out
    assert "Gone" not in out and "Broken" not in out


def test_a_scan_that_finds_nothing_is_a_problem_not_a_platform_without_folders(platform, capsys):
    platform["tables"][NEW] = found([], [])
    code, out = run(capsys, "scan", "made-up")
    assert code == 1 and "found no ROM folders" in out


def test_reviewed_checks_the_mapping_at_the_reviewed_release_alone(platform, capsys):
    platform["newest"] = ReleaseError("not consulted")
    code, out = run(capsys, "scan", "made-up", "--reviewed")
    assert code == 0 and "every mapped folder" in out
    platform["tables"][OLD] = found(["snes", "neogeo"], ["{dst}/bios"])
    code, out = run(capsys, "scan", "made-up", "--reviewed")
    assert code == 1 and "dc" in out and "{dst}/bios/dc" in out


def test_accept_records_the_newest_release_and_refuses_while_anything_is_broken(
        platform, capsys, tmp_path):
    platform["tables"][NEW] = found(["snes", "neogeo"], ["{dst}/bios"])
    code, out = run(capsys, "accept", "made-up")
    assert code == 1 and "not accepted" in out
    assert reviewed_now(tmp_path) == LAYOUT["reviewed"]

    platform["tables"][NEW] = ScannerProblem("es_systems.xml does not parse")
    code, out = run(capsys, "accept", "made-up")
    assert code == 1 and "does not parse" in out
    assert reviewed_now(tmp_path) == LAYOUT["reviewed"]

    platform["tables"][NEW] = found(["snes", "dc", "neogeo"], ["{dst}/bios", "{dst}/bios/dc"])
    code, out = run(capsys, "accept", "made-up")
    assert code == 0 and "v2" in out
    assert reviewed_now(tmp_path) == {"release": "v2", "commits": {"owner/repo": NEW}}


def test_a_layout_never_reviewed_is_told_how_to_start(platform, capsys, tmp_path):
    unreviewed = {key: value for key, value in LAYOUT.items() if key != "reviewed"}
    (tmp_path / "made-up.json").write_text(json.dumps(unreviewed, indent=2, sort_keys=True) + "\n")
    code, out = run(capsys, "scan", "made-up")
    assert code == 1 and "never been reviewed" in out and "accept" in out


def test_folders_lists_every_folder_with_where_it_was_found_and_what_it_is_mapped_to(
        platform, capsys):
    code, out = run(capsys, "folders", "made-up")
    assert code == 0 and "made-up at v1" in out
    rows = {line.split()[0]: line for line in out.splitlines() if line.startswith("  ")}
    assert "SNES" in rows["snes"] and "systems.xml:4" in rows["snes"]
    assert rows["snes"].rstrip().endswith("nintendo_snes")
    assert rows["gb"].rstrip().endswith("systems.xml:2")          # found, mapped to nothing
    assert rows["{dst}/bios/dc"].rstrip().endswith("sega_dreamcast")
    assert "the owner's convention" in out                         # mapped, not from source


def test_folders_newest_lists_the_newest_release(platform, capsys):
    platform["tables"][NEW] = found(["snes", "gbc"], ["{dst}/bios"])
    code, out = run(capsys, "folders", "made-up", "--newest")
    assert code == 0 and "made-up at v2" in out and "gbc" in out and "  gb " not in out


def test_folders_with_a_scanner_problem_is_a_message(platform, capsys):
    platform["tables"][OLD] = NotInTree("systems.xml is not in owner/repo at 11111111")
    code, out = run(capsys, "folders", "made-up")
    assert code == 1 and "systems.xml is not in" in out


def test_an_unknown_platform_is_argparses_usage_error(capsys):
    with pytest.raises(SystemExit) as stop:
        scan.main(["scan", "nope"])
    assert stop.value.code == 2
