"""The command line: what each subcommand does, and what it does with a bad input -- a message and
exit 1, never a traceback, and nothing copied before the problem is found.

Each test points `main` at made-up files and a made-up card. rsync's version check is passed, the
NAS answers `measure` from made-up sizes, and the plan's run is recorded unless the test is about
what it runs, so nothing is copied.
"""

import json
import subprocess

import pytest
import yaml

from library import copy_library, copy_plan, layouts, programs, transport
from library.copy_plan import PHASES
from library.programs import ProgramError
from library.transport import (AdbCopy, AdbPlace, Measure, Place, Rsync, TransportError,
                               UnreachableError)

GB = 1_000_000_000

SOURCE = {
    "source_bios_dir": "/bios",
    "source_roms_dir": "/roms",
    "source_batocera_artwork_dir": "/art/batocera",
    "source_esde_artwork_dir": "/art/esde",
    "source_host": "nas",
    "bios_subdirs": {"nintendo_snes": "SNES"},
    "roms_subdirs": {
        "nintendo_snes": "SNES",
        "sega_saturn": {"default": "best",
                        "variants": {"best": "Saturn", "minimal": "Saturn (Minimal)"}},
    },
}


@pytest.fixture
def source(tmp_path, monkeypatch):
    """A made-up source_config.yaml that `main` reads. Call it to replace the file's text."""
    path = tmp_path / "source_config.yaml"

    def write(text: str) -> None:
        path.write_text(text, encoding="utf-8")

    write(yaml.safe_dump(SOURCE))
    monkeypatch.setattr(copy_library, "SOURCE_CONFIG_FILE", path)
    return write


@pytest.fixture
def preset_file(tmp_path, monkeypatch):
    """A made-up system_presets.yaml with one preset, `p`. Call it to replace the file's text."""
    path = tmp_path / "system_presets.yaml"

    def write(text: str) -> None:
        path.write_text(text, encoding="utf-8")

    write("system_presets:\n  p: {description: Two systems, systems: [nintendo_snes, sega_saturn]}\n")
    monkeypatch.setattr(copy_library, "SYSTEM_PRESETS_FILE", path)
    return write


@pytest.fixture
def card(tmp_path):
    root = tmp_path / "card"
    root.mkdir()
    return str(root)


@pytest.fixture(autouse=True)
def machines(monkeypatch):
    """Every rsync check passes; the NAS answers every `measure` with 1 GB per directory, except
    the paths in `nas["missing"]`; the card has `nas["free"]` bytes free."""
    monkeypatch.setattr(Rsync, "require", lambda self, contact: None)
    nas = {"free": 100 * GB, "missing": set()}
    real = Place.measure
    monkeypatch.setattr(Place, "measure", lambda self, paths: real(self, paths)
                        if self.host is None else
                        {p: None if p in nas["missing"] else Measure(1, GB) for p in paths})
    monkeypatch.setattr(Place, "free_bytes", lambda self, path: nas["free"])
    return nas


SD, INTERNAL = "/storage/6AA3-1574", "/storage/emulated/0"


@pytest.fixture
def android(tmp_path, monkeypatch):
    """A made-up android.yaml (ES-DE's folder on internal storage, 10 GB kept free there and 1 GB
    on the card), and a device with a card: each storage `free[root]` free, holding nothing,
    every folder there unless `dirs` says which. It records what `require` was asked and the
    folders made."""
    path = tmp_path / "android.yaml"
    path.write_text(yaml.safe_dump({"esde_dir": "internal",
                                    "keep_free_gb": {"internal": 10, "sd": 1}}), encoding="utf-8")
    monkeypatch.setattr(copy_library, "ANDROID_CONFIG_FILE", path)
    device = {"free": {SD: 100 * GB, INTERNAL: 100 * GB}, "dirs": None, "asked": [], "made": []}

    def require(self, contact):
        device["asked"].append(contact)
        if not contact:
            return None
        self.device = AdbPlace("Nova (6624e18)")
        self.tar_format = "--format=gnu"
        return "Nova (6624e18)"
    monkeypatch.setattr(AdbCopy, "require", require)
    monkeypatch.setattr(AdbPlace, "storages", lambda self: {"internal": INTERNAL, "sd": SD})
    monkeypatch.setattr(AdbPlace, "is_dir", lambda self, path: device["dirs"] is None
                        or path in device["dirs"])
    monkeypatch.setattr(AdbPlace, "measure", lambda self, paths: {p: None for p in paths})
    monkeypatch.setattr(AdbPlace, "free_bytes", lambda self, path: device["free"][path])
    monkeypatch.setattr(AdbPlace, "make_dirs", lambda self, paths: device["made"].extend(paths))
    monkeypatch.setattr(Rsync, "require", lambda self, contact: pytest.fail("asked for rsync"))
    return device


@pytest.fixture
def run(monkeypatch, capsys, source, preset_file):
    """`main` on these arguments: its exit code, what it printed, and the plans it ran (each as
    its phases), with the run recorded rather than made unless `record` is False."""

    def run(*argv: str, record: bool = True) -> tuple[int, str, list[tuple[str, ...]]]:
        ran: list[tuple[str, ...]] = []
        if record:
            monkeypatch.setattr(copy_plan, "run", lambda plan, rsync, announce: ran.append(
                tuple(dict.fromkeys(t.phase for t in plan.transfers))))
        code = copy_library.main(list(argv))
        return code, capsys.readouterr().out, ran
    return run


@pytest.fixture
def rsyncs(monkeypatch):
    """Every copying rsync's command, recorded rather than run; each ends with `rsyncs.code`."""
    class Recorded(list):
        code = 0
    commands = Recorded()
    monkeypatch.setattr(transport, "run_to_its_end",
                        lambda command: commands.append(command) or commands.code)
    return commands


def _raising(error: OSError):
    def run(command, *a, **k):
        raise error
    return run


# --- copy: what runs ---------------------------------------------------------------------


def test_a_copy_runs_all_three_phases_by_default(run, card):
    code, _out, ran = run("copy", "esde", card, "p")
    assert code == 0 and ran == [PHASES]


@pytest.mark.parametrize("flags, expected", [
    (["--only", "bios"], ("bios",)),
    (["--only", "media"], ("media",)),
    # Repeating adds rather than replaces (argparse's default `store` would keep only the last)...
    (["--only", "bios", "--only", "roms"], ("bios", "roms")),
    # ...in the phases' own order, not the arguments'...
    (["--only", "media", "--only", "bios"], ("bios", "media")),
    # ...and a repeated value runs its phase once.
    (["--only", "bios", "--only", "bios"], ("bios",)),
])
def test_only_selects_phases(run, card, flags, expected):
    _code, _out, ran = run("copy", "esde", card, "p", *flags)
    assert ran == [expected]


def test_the_dry_run_shows_the_plan_and_runs_nothing(run, card, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("a dry run ran something"))
    code, out, ran = run("copy", "esde", card, "p", "--dry-run", record=False)
    assert code == 0
    assert out.startswith(f"p from nas into ES-DE at {card}: 2 systems,")
    assert "Excluded everywhere:" in out
    assert f"  roms   /roms/SNES/ -> {card}/ROMs/snes" in out


def test_a_verbose_dry_run_prints_each_exact_command(run, card, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("a dry run ran something"))
    _code, out, _ran = run("copy", "esde", card, "nintendo_snes", "--dry-run", "--verbose",
                           record=False)
    assert "rsync -a --partial --size-only" in out
    assert "nas:/roms/SNES/" in out


def test_a_destination_that_does_not_exist_is_refused_before_anything(run, tmp_path):
    code, out, ran = run("copy", "esde", str(tmp_path / "CARD"), "p")
    assert code == 1 and ran == []
    assert "does not exist -- is the card mounted?" in out


def test_an_rsync_too_old_is_refused_before_anything(run, card, monkeypatch):
    def refuse(self, contact):
        raise ProgramError("this computer (`/usr/bin/rsync`) has openrsync")
    monkeypatch.setattr(Rsync, "require", refuse)
    code, out, ran = run("copy", "esde", card, "p", "--dry-run")
    assert code == 1 and ran == [] and "openrsync" in out


# --- copy: will it fit ---------------------------------------------------------------------


def test_what_does_not_fit_is_refused_and_force_copies_anyway(run, card, machines):
    """Two systems' ROMs, BIOS and media at 1 GB a directory, on a card with 2 GB free."""
    machines["free"] = 2 * GB
    code, out, ran = run("copy", "esde", card, "p")
    assert code == 1 and ran == []
    assert "short by" in out and "--force to copy anyway" in out
    code, out, ran = run("copy", "esde", card, "p", "--force")
    assert code == 0 and ran == [PHASES]
    assert "Copying anyway (--force)." in out


def test_what_fits_says_so_before_copying(run, card):
    code, out, _ran = run("copy", "esde", card, "p")
    assert code == 0 and f"free on {card}: fits," in out


# --- copy: how it ends ---------------------------------------------------------------------


def test_a_run_ends_with_a_summary_and_the_next_step(run, card, rsyncs):
    code, out, _ran = run("copy", "esde", card, "nintendo_snes", record=False)
    assert code == 0
    assert "[1/3] bios nintendo_snes ->" in out
    assert "transfers copied." in out and "failed" not in out
    assert f"Next: copy-library clean {card} --yes --eject" in out


@pytest.mark.parametrize("flag", [[], ["--rsync-dry-run"]])
def test_a_source_the_nas_lacks_is_skipped_and_listed_not_failed(run, card, machines, rsyncs,
                                                                  flag):
    """ES-DE's artwork tree has no folder for some systems; that is not a failure of the run."""
    machines["missing"] = {"/art/esde/snes/"}
    code, out, _ran = run("copy", "esde", card, "nintendo_snes", *flag, record=False)
    assert code == 0 and "failed" not in out
    assert "media missing on the source (1): nintendo_snes" in out
    assert rsyncs and not any("/art/esde/snes/" in " ".join(command) for command in rsyncs)
    assert "of 2 transfers" in out


def test_a_failed_rsync_is_reported_and_the_run_exits_1(run, card, rsyncs):
    """Every transfer still runs -- one missing source should not cost the other systems -- and
    the failures are listed at the end."""
    rsyncs.code = 23
    code, out, _ran = run("copy", "esde", card, "nintendo_snes", record=False)
    assert code == 1
    assert "0 of 3 transfers copied." in out
    assert "3 of 3 rsync commands failed" in out
    assert f"\n  exit 23: {card}/ROMs/snes\n" in out


@pytest.mark.parametrize("argv, expected", [
    (("copy", "esde", "CARD", "p"),
     "Stopped. Every file already copied stays; the same command again copies the rest."),
    (("copy", "esde", "CARD", "p", "--rsync-dry-run"), "Stopped."),
    (("check",), "Stopped."),
])
def test_ctrl_c_ends_a_run_with_one_line_and_exit_130(run, card, monkeypatch, argv, expected):
    def stop(*_args, **_kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr(copy_plan, "run", stop)
    monkeypatch.setattr(copy_library.check, "check", stop)
    argv = tuple(card if a == "CARD" else a for a in argv)
    code, out, _ran = run(*argv, record=False)
    assert code == 130 and out.splitlines()[-1] == expected


# --- a bad input is a message ----------------------------------------------------------------


@pytest.mark.parametrize("argv", [
    ["copy", "esde", "/CARD", "p", "--dry-run", "--rsync-dry-run"],   # a contradiction
    ["copy", "esde", "/CARD"],                                         # no selector
    ["copy", "not-a-layout", "/CARD", "p"],
    ["sizes"],
    ["clean"],
    ["copy", "esde", "/CARD", "p", "--yes"],                           # another command's flag
    ["copy", "esde", "/", "p", "--adb", "--device", "deck"],           # two destinations
    ["copy", "esde", "/", "p", "--adb", "--esde-dir", "card"],         # no such storage
    ["clean", "/", "--adb", "--eject"],                                # no card to eject
])
def test_argument_errors_are_argparses(run, argv):
    """Said by argparse, with the usage, and exit 2 -- before any file is read."""
    with pytest.raises(SystemExit) as exit_:
        run(*argv)
    assert exit_.value.code == 2


def test_an_unknown_variant_is_refused_before_anything(run, card):
    code, out, ran = run("copy", "esde", card, "p", "--rom-variant", "sega_saturn=nope")
    assert code == 1 and ran == [] and "best, minimal" in out


def test_every_repeated_rom_variant_reaches_the_selection(run, card):
    """Through the real parser: with argparse's default `store`, the first flag -- the bad one
    here -- would be dropped silently and the run would go ahead."""
    code, out, ran = run("copy", "esde", card, "p", "--rom-variant", "sega_saturn=nope",
                         "--rom-variant", "nintendo_snes=curated")
    assert code == 1 and ran == [] and "nope" in out


def test_an_unknown_selector_names_what_was_on_offer(run, card):
    code, out, ran = run("copy", "esde", card, "nope")
    assert code == 1 and ran == [] and "Presets: p, all" in out


@pytest.mark.parametrize("text, expected", [
    ("system_presets:\n  a: {extends: b, systems: [nintendo_snes]}\n  b: {extends: a}\n",
     "cycle"),
    ("system_presets:\n  todo: {description: fill in later}\n", "selects no systems"),
    ("system_presets: [\n", "system_presets.yaml"),
])
def test_a_malformed_preset_file_is_a_message_whatever_the_selector(run, card, preset_file, text,
                                                                     expected):
    preset_file(text)
    code, out, ran = run("copy", "esde", card, "nintendo_snes")
    assert code == 1 and ran == [] and expected in out


def test_a_malformed_source_config_is_a_message(run, source):
    source("bios_subdirs: [\n")
    code, out, _ran = run("check")
    assert code == 1 and "source_config.yaml" in out


def test_a_layout_document_that_does_not_load_says_why(run, card, tmp_path, monkeypatch):
    directory = tmp_path / "layouts"
    directory.mkdir()
    (directory / "broken.json").write_text('{"format": 5}', encoding="utf-8")
    monkeypatch.setattr(layouts, "LIBRARY_LAYOUT_DIR", directory)
    code, out, ran = run("copy", "broken", card, "nintendo_snes")
    assert code == 1 and ran == [] and "format 5" in out


@pytest.mark.parametrize("argv, program", [
    (("copy", "esde", "CARD", "nintendo_snes"), "rsync"),
    (("check",), "ssh"),
])
@pytest.mark.parametrize("error, expected", [
    (FileNotFoundError, "is not installed"),
    (PermissionError, "cannot be executed"),
])
def test_a_program_that_cannot_run_is_named(run, card, monkeypatch, argv, program, error,
                                            expected):
    """Not installed, or on PATH without its execute bit (and no other copy of it): either was a
    traceback."""
    argv = tuple(card if a == "CARD" else a for a in argv)
    monkeypatch.setattr(subprocess, "run", _raising(error(2, "refused", program)))
    code, out, _ran = run(*argv, record=False)
    assert code == 1
    assert f"`{program}`" in out and expected in out


# --- the other commands ----------------------------------------------------------------------


def test_sizes_needs_a_layout_to_compare_with_a_destination(run, card):
    code, out, _ran = run("sizes", "p", "--destination", card)
    assert code == 1 and "needs --layout" in out


def test_sizes_with_a_layout_and_destination_says_whether_it_fits(run, card):
    code, out, _ran = run("sizes", "p", "--layout", "esde", "--destination", card)
    assert code == 0
    assert "nintendo_snes" in out and f"free on {card}: fits," in out


def test_presets_lists_each_preset_with_its_description(run, preset_file):
    preset_file("system_presets:\n"
                "  p: {description: Two systems, systems: [nintendo_snes, sega_saturn],"
                " rom_variants: {sega_saturn: minimal}}\n")
    code, out, _ran = run("presets")
    assert code == 0
    assert out.splitlines()[0].split() == ["p", "2", "systems", "Two", "systems"]
    assert "variants: sega_saturn=minimal" in out


def test_systems_lists_every_system_and_with_variants_their_variants(run):
    code, out, _ran = run("systems")
    assert code == 0 and "nintendo_snes" in out.splitlines()
    code, out, _ran = run("systems", "--variants")
    assert code == 0
    lines = {line.split()[0]: " ".join(line.split()[1:]) for line in out.splitlines()}
    assert lines["sega_saturn"] == "best (default), minimal"
    assert lines["sega_naomi"] == "no ROM source"


def test_leftovers_reports_what_the_selection_does_not_send(run, card, monkeypatch, tmp_path):
    from pathlib import Path
    (Path(card) / "ROMs" / "saturn").mkdir(parents=True)
    (Path(card) / "ROMs" / "saturn" / "old.chd").write_bytes(b"x" * 4000)
    monkeypatch.setattr(Rsync, "deletions", lambda self, src, dst: [])
    code, out, _ran = run("leftovers", "esde", card, "nintendo_snes")
    assert code == 0
    assert f"{card}/ROMs/saturn: 1 files" in out


def test_leftovers_counts_a_dir_whose_source_the_nas_lacks_as_unfilled(run, card, machines,
                                                                       monkeypatch):
    """Nothing will be sent there, so whatever it holds is left over -- and no rsync is asked to
    compare against a source that is not there."""
    from pathlib import Path
    (Path(card) / "ROMs" / "snes").mkdir(parents=True)
    (Path(card) / "ROMs" / "snes" / "old.sfc").write_bytes(b"x" * 10)
    machines["missing"] = {"/roms/SNES/"}
    monkeypatch.setattr(Rsync, "deletions", lambda *a: pytest.fail("compared a missing source"))
    code, out, _ran = run("leftovers", "esde", card, "nintendo_snes")
    assert code == 0 and f"{card}/ROMs/snes: 1 files" in out


def test_clean_does_not_read_the_source_config(run, source, tmp_path):
    """`clean` uses no config, so a mistake in one must not stop it."""
    source("bios_subdirs: [\n")
    target = tmp_path / "clean-me"
    target.mkdir()
    code, out, _ran = run("clean", str(target))
    assert code == 0 and "nothing macOS left behind" in out


def test_check_runs_where_the_config_says_the_sources_are(run, source, monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda command, *a, **k: seen.append(command)
                        or subprocess.CompletedProcess(command, 0, "", ""))
    run("check")
    source(yaml.safe_dump({k: v for k, v in SOURCE.items() if k != "source_host"}))
    run("check")
    assert seen[0][0] == "ssh" and "nas" in seen[0]
    assert seen[1] == ["bash", "-s"]


# --- where things are -------------------------------------------------------------------------


def test_with_no_source_host_the_header_says_here(run, card, source):
    source(yaml.safe_dump({k: v for k, v in SOURCE.items() if k != "source_host"}))
    _code, out, _ran = run("copy", "esde", card, "p", "--dry-run")
    assert out.startswith(f"p from here into ES-DE at {card}:")


def test_a_device_is_named_in_the_header_and_reached_over_ssh(run, card, monkeypatch):
    """A device is asked whether the destination exists -- but not under --dry-run, which
    contacts nothing."""
    asked = []
    monkeypatch.setattr(Place, "is_dir", lambda self, path: asked.append((self.host, path))
                        or True)
    monkeypatch.setattr(Place, "make_dirs", lambda self, paths: None)
    _code, out, _ran = run("copy", "esde", "/storage/roms", "p", "--device", "rgb30", "--dry-run")
    assert out.startswith("p from nas into ES-DE at /storage/roms on rgb30:")
    assert asked == []
    run("copy", "esde", "/storage/roms", "p", "--device", "rgb30")
    assert asked == [("rgb30", "/storage/roms")]


def test_a_colon_in_a_destination_is_just_part_of_the_path(run, tmp_path):
    odd = tmp_path / "card:one"
    odd.mkdir()
    code, out, ran = run("copy", "esde", str(odd), "p")
    assert code == 0 and ran == [PHASES]
    assert f"into ES-DE at {odd}:" in out


def test_folders_are_made_before_the_first_transfer(run, card, monkeypatch):
    order = []
    monkeypatch.setattr(Place, "make_dirs", lambda self, paths: order.append(("mkdir", len(paths))))
    monkeypatch.setattr(transport, "run_to_its_end", lambda command: order.append(command[0]) or 0)
    run("copy", "esde", card, "nintendo_snes", record=False)
    assert order == [("mkdir", 3), "rsync", "rsync", "rsync"]


# --- an Android device over adb ---------------------------------------------------------------


def test_an_adb_dry_run_contacts_nothing_and_names_the_storages(run, android, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("a dry run ran something"))
    code, out, ran = run("copy", "esde", "/", "p", "--adb", "--dry-run", "--verbose",
                         record=False)
    assert code == 0 and android["asked"] == [False]
    lines = out.splitlines()
    assert lines[0].startswith("p from nas into ES-DE at / on an Android device over adb:")
    assert lines[1] == ("  ROMs and BIOS: the SD card, <sd> (internal storage on a device "
                        "without one)")
    assert lines[2] == "  media: internal storage, <internal>"
    assert "  roms   /roms/SNES/ -> <sd>/ROMs/snes" in lines
    assert "  media  /art/esde/snes/ -> <internal>/ES-DE/downloaded_media/snes/" in lines


def test_an_adb_copy_puts_each_kind_on_its_storage(run, android):
    code, out, ran = run("copy", "esde", "/", "p", "--adb")
    assert code == 0 and ran == [PHASES] and android["asked"] == [True]
    assert f"  ROMs and BIOS: the SD card, {SD}" in out.splitlines()
    assert f"  media: internal storage, {INTERNAL}" in out.splitlines()
    assert "ROMs and BIOS -- Needs 3.0 GB; 100.0 GB free on the SD card, keeping 1.0 GB" in out
    assert "Media -- Needs 2.0 GB; 100.0 GB free on internal storage, keeping 10.0 GB" in out
    assert f"{SD}/ROMs/snes" in android["made"]
    assert f"{INTERNAL}/ES-DE/downloaded_media/snes/" in android["made"]
    assert "Next: copy-library clean" not in out


def test_media_without_room_is_left_out_whole_and_the_rest_copied(run, android):
    android["free"][INTERNAL] = 11 * GB
    code, out, ran = run("copy", "esde", "/", "p", "--adb")
    assert code == 0 and ran == [("bios", "roms")]
    assert "short by 1.0 GB. No media is copied." in out
    assert "no room for media (2): nintendo_snes, sega_saturn" in out


def test_roms_without_room_are_refused_unless_forced(run, android):
    android["free"][SD] = 2 * GB
    code, out, ran = run("copy", "esde", "/", "p", "--adb")
    assert code == 1 and ran == []
    assert "short by 2.0 GB. --force to copy anyway." in out
    code, out, ran = run("copy", "esde", "/", "p", "--adb", "--force")
    assert code == 0 and ran == [PHASES] and "Copying anyway (--force)." in out


def test_the_folder_must_exist_on_each_storage(run, android):
    android["dirs"] = {f"{SD}/copylib-test"}
    code, out, ran = run("copy", "esde", "copylib-test", "p", "--adb")
    assert code == 1 and ran == [] and android["made"] == []
    assert f"{INTERNAL}/copylib-test does not exist on Nova (6624e18)" in out


def test_a_source_the_nas_lacks_is_skipped_over_adb_too(run, android, machines):
    machines["missing"] = {"/art/esde/snes/"}
    code, out, _ran = run("copy", "esde", "/", "nintendo_snes", "--adb")
    assert code == 0 and "media missing on the source (1): nintendo_snes" in out


def _listing(monkeypatch, source: dict, device: dict):
    monkeypatch.setattr(Place, "files", lambda self, directory: dict(source))
    monkeypatch.setattr(AdbPlace, "files", lambda self, directory: dict(device))


def test_an_adb_rsync_dry_run_lists_and_makes_nothing(run, android, monkeypatch):
    """A fresh device: every folder is still to be made, and that is no failure."""
    _listing(monkeypatch, {"./a.sfc": 1}, {})
    monkeypatch.setattr(transport, "_stream", lambda *a: pytest.fail("streamed"))
    code, out, _ran = run("copy", "esde", "/", "nintendo_snes", "--adb", "--rsync-dry-run",
                          record=False)
    assert code == 0 and android["made"] == [] and "failed" not in out
    assert out.count("\na.sfc\n") == 3 and "3 of 3 transfers listed." in out


def test_a_failed_adb_transfer_is_reported_and_the_run_exits_1(run, android, monkeypatch):
    _listing(monkeypatch, {"./a.sfc": 1}, {})
    monkeypatch.setattr(transport, "_stream", lambda *a: "exit 1 writing to the device")
    code, out, _ran = run("copy", "esde", "/", "nintendo_snes", "--adb", record=False)
    assert code == 1
    assert "3 of 3 transfers failed:" in out
    assert f"\n  exit 1 writing to the device: {SD}/ROMs/snes\n" in out


def test_adb_that_is_not_installed_is_named(run, card, monkeypatch):
    def missing(command, *a, **k):
        raise FileNotFoundError(2, "No such file", command[0])
    monkeypatch.setattr(subprocess, "run", missing)
    code, out, ran = run("copy", "esde", "/", "p", "--adb", "--dry-run")
    assert code == 1 and ran == [] and "`adb` is not installed" in out


def test_sizes_over_adb_says_what_fits_on_each_storage(run, android, monkeypatch):
    monkeypatch.setattr(Place, "free_bytes", lambda self, path: pytest.fail("asked this computer"))
    code, out, _ran = run("sizes", "p", "--layout", "esde", "--destination", "/", "--adb")
    assert code == 0
    assert "ROMs and BIOS -- Needs 3.0 GB" in out and "Media -- Needs 2.0 GB" in out


def test_sizes_over_adb_needs_a_destination(run, android):
    code, out, _ran = run("sizes", "p", "--layout", "esde", "--adb")
    assert code == 1 and "needs --destination" in out


def test_leftovers_over_adb_compares_the_two_listings(run, android, monkeypatch):
    _listing(monkeypatch, {"./a.sfc": 1}, {"./a.sfc": 1, "./old.sfc": 2})
    code, out, _ran = run("leftovers", "esde", "/", "nintendo_snes", "--adb")
    assert code == 0
    assert out.startswith(f"Leftovers on {SD} for nintendo_snes in ES-DE")
    assert f"  {SD}/ROMs/snes: 1 files" in out and "    old.sfc" in out


def test_a_destination_that_climbs_out_of_the_storage_is_refused_before_the_device(run, android):
    code, out, ran = run("copy", "esde", "../x", "p", "--adb")
    assert code == 1 and ran == [] and android["asked"] == []
    assert "climbs out of the storage" in out


def test_several_systems_are_copied_in_one_run(run, android):
    code, out, ran = run("copy", "esde", "/", "sega_saturn,nintendo_snes", "--adb")
    assert code == 0 and ran == [PHASES]
    assert out.splitlines()[1].startswith("sega_saturn,nintendo_snes from nas into ES-DE at /")
    assert ": 2 systems, 5 transfers." in out


@pytest.mark.parametrize("command", [("copy", "esde", "/", "p"),
                                     ("sizes", "p", "--layout", "esde", "--destination", "/")])
def test_the_flags_stand_in_for_android_yaml(run, android, command):
    """5 GB of ROMs, BIOS and media, all on the card: 100 GB free there, 96 of them kept."""
    code, out, _ran = run(*command, "--adb", "--esde-dir", "sd", "--keep-free-gb", "sd=96")
    assert code == 0
    assert "100.0 GB free on the SD card, keeping 96.0 GB: fits, 1.0 GB spare." in out
    assert "on the SD card after ROMs and BIOS, keeping 96.0 GB: short by 1.0 GB." in out


@pytest.mark.parametrize("command", [("copy", "esde", "CARD", "p"), ("sizes", "p")])
@pytest.mark.parametrize("flag", [("--esde-dir", "sd"), ("--keep-free-gb", "sd=10")])
def test_the_flags_that_stand_in_for_android_yaml_need_adb(run, card, command, flag):
    """Read as a choice, and none without a device."""
    command = tuple(card if a == "CARD" else a for a in command)
    code, out, ran = run(*command, *flag)
    assert code == 1 and ran == [] and "they need --adb" in out


# --- the JSON report --------------------------------------------------------------------------

REPORT = ("copy", "esde", "/", "p", "--adb", "--rsync-dry-run", "--json")


@pytest.fixture
def held(monkeypatch):
    """What each side of a report's listings holds: one file everywhere on the source machine,
    nothing on the device; and nothing macOS left there."""
    monkeypatch.setattr(Place, "listings", lambda self, paths: {p: {"./a": GB} for p in paths})
    monkeypatch.setattr(AdbPlace, "listings", lambda self, paths: {p: None for p in paths})
    monkeypatch.setattr(AdbPlace, "droppings", lambda self, found, under: [])


def test_the_report_is_all_that_is_printed_and_nothing_is_made(run, android, held):
    code, out, ran = run(*REPORT, "--keep-free-gb", "sd=10", "--rom-variant",
                         "sega_saturn=minimal")
    document = json.loads(out)
    assert code == 0 and ran == [] and android["made"] == []
    assert document["storages"]["sd"]["keep_free"] == 10 * GB
    assert [(t["kind"], t["system"], t["storage"]) for t in document["transfers"]] == [
        ("bios", "nintendo_snes", "sd"), ("roms", "nintendo_snes", "sd"),
        ("roms", "sega_saturn", "sd"), ("media", "nintendo_snes", "internal"),
        ("media", "sega_saturn", "internal")]
    assert document["transfers"][2]["variant"] == "minimal"


def test_the_report_neither_refuses_nor_leaves_out_what_has_no_room(run, android, held):
    """A copy would refuse the ROMs and leave the media out; the report's reader decides."""
    android["free"] = {SD: 0, INTERNAL: 0}
    code, out, _ran = run(*REPORT)
    document = json.loads(out)
    assert code == 0 and len(document["transfers"]) == 5
    assert {skip["reason"] for skip in document["not_copied"]} == {"no BIOS source"}


def test_the_report_needs_the_folder_on_each_storage_as_the_copy_does(run, android, held):
    android["dirs"] = {f"{SD}/copylib-test"}
    argv = [("copylib-test" if arg == "/" else arg) for arg in REPORT]
    code, out, _ran = run(*argv)
    refused = json.loads(out)["refused"]
    assert code == 1 and refused["why"] == "refused"
    assert f"{INTERNAL}/copylib-test does not exist on Nova (6624e18)" in refused["message"]


@pytest.mark.parametrize("argv", [
    ("copy", "esde", "CARD", "p", "--json"), ("copy", "esde", "/", "p", "--adb", "--json"),
    ("copy", "esde", "/", "p", "--adb", "--dry-run", "--json"),
    ("copy", "esde", "CARD", "p", "--rsync-dry-run", "--json"),
    (*REPORT, "--rom-variant", "sega_saturn=nope"), (*REPORT, "--keep-free-gb", "10"),
])
def test_with_json_a_refusal_is_a_document_too(run, android, card, argv):
    code, out, ran = run(*(card if a == "CARD" else a for a in argv))
    assert code == 1 and ran == []
    assert json.loads(out)["refused"]["why"] == "refused"


@pytest.mark.parametrize("error, why", [
    (UnreachableError("could not read nas: Connection refused"), "unreachable"),
    (TransportError("could not list /roms/SNES/ on nas: Permission denied"), "refused"),
])
def test_a_source_machine_that_is_not_there_is_told_from_one_that_says_no(run, android, held,
                                                                          monkeypatch, error, why):
    def fail(self, paths):
        raise error
    monkeypatch.setattr(Place, "listings", fail)
    code, out, _ran = run(*REPORT)
    assert code == 1
    assert json.loads(out) == {"format": 1, "refused": {"why": why, "message": str(error)}}


def test_ctrl_c_during_a_report_prints_no_document(android, source, preset_file, monkeypatch,
                                                   capsys):
    def stop(self, paths):
        raise KeyboardInterrupt
    monkeypatch.setattr(Place, "listings", stop)
    assert copy_library.main(list(REPORT)) == 130
    said = capsys.readouterr()
    assert said.out == "" and said.err == "Stopped.\n"


# --- cleaning a device ------------------------------------------------------------------------


def test_clean_over_adb_reads_no_config_and_takes_a_folder_on_each_storage(run, android, source,
                                                                          monkeypatch):
    source("bios_subdirs: [\n")
    monkeypatch.setattr(copy_library, "ready_device", lambda tools: AdbPlace("Nova (6624e18)"))
    asked = []
    monkeypatch.setattr(AdbPlace, "droppings", lambda self, found, under: asked.append(under)
                        or [(f"{SD}/ROMs/._a", 4096)])
    code, out, _ran = run("clean", "/ROMs/", "--adb")
    assert code == 1 and asked == ["ROMs"] and f"  {SD}/ROMs/._a" in out.splitlines()
    code, out, _ran = run("clean", "../x", "--adb")
    assert code == 1 and "climbs out of the storage" in out


def test_clean_over_adb_removes_with_yes(run, monkeypatch):
    left, needed = [(f"{SD}/ROMs/._a", 4096)], []
    monkeypatch.setattr(copy_library, "ready_device",
                        lambda tools: needed.append(tools) or AdbPlace("Nova (6624e18)"))
    monkeypatch.setattr(AdbPlace, "storages", lambda self: {"internal": INTERNAL, "sd": SD})
    monkeypatch.setattr(AdbPlace, "droppings", lambda self, found, under: list(left))
    monkeypatch.setattr(AdbPlace, "remove", lambda self, paths: left.clear() or "")
    code, out, _ran = run("clean", "/", "--adb", "--yes")
    assert code == 0 and left == [] and "removed 1 of 1" in out
    assert needed == ["find du rm"]


def test_clean_over_adb_does_not_take_nothing_for_everything(run, monkeypatch):
    """`clean "$FOLDER" --adb --yes`, with FOLDER unset."""
    monkeypatch.setattr(copy_library, "ready_device", lambda tools: pytest.fail("asked a device"))
    code, out, _ran = run("clean", "", "--adb", "--yes")
    assert code == 1 and "needs a folder" in out
