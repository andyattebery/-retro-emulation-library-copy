"""The command line: what each subcommand runs, and what it does with a bad input -- a message and
exit 1, never a traceback, and nothing copied before the problem is found.

Each test points `main` at made-up files: a source_config.yaml, a preset file, and where needed a
layout document. The copy phases are replaced by a recorder unless the test is about what they
run, so nothing is copied.
"""

import subprocess

import pytest
import yaml

from library import copy_library
from library.copier import PHASES
from library.library_layouts import documents

SOURCE = {
    "source_bios_dir": "/bios",
    "source_roms_dir": "/roms",
    "source_batocera_artwork_dir": "/art/batocera",
    "source_esde_artwork_dir": "/art/esde",
    "remote_hostname": "nas",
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

    write("system_presets:\n  p: {systems: [nintendo_snes, sega_saturn]}\n")
    monkeypatch.setattr(copy_library, "SYSTEM_PRESETS_FILE", path)
    return write


@pytest.fixture
def run(monkeypatch, capsys, source, preset_file):
    """`main` on these arguments: its exit code, what it printed, and the phases that ran."""

    def run(*argv: str, record_phases: bool = True) -> tuple[int, str, list[str]]:
        ran: list[str] = []
        if record_phases:
            for phase in PHASES:
                monkeypatch.setitem(PHASES, phase,
                                    lambda copier, systems, phase=phase: ran.append(phase))
        code = copy_library.main(list(argv))
        return code, capsys.readouterr().out, ran
    return run


def _returning(code: int):
    """A `subprocess.run` that runs nothing and reports this exit code."""
    return lambda command, *a, **k: subprocess.CompletedProcess(command, code, "", "")


def _raising(error: OSError):
    def run(command, *a, **k):
        raise error
    return run


# --- the subcommands -----------------------------------------------------------------------


def test_a_copy_runs_all_three_phases_by_default(run):
    code, _out, ran = run("copy", "esde", "/CARD", "p", "--dry-run")
    assert code == 0 and ran == list(PHASES)


@pytest.mark.parametrize("flags, expected", [
    (["--only", "bios"], ["bios"]),
    (["--only", "media"], ["media"]),
    # Repeating adds rather than replaces (argparse's default `store` would keep only the last)...
    (["--only", "bios", "--only", "roms"], ["bios", "roms"]),
    # ...in the phases' own order, not the arguments'...
    (["--only", "media", "--only", "bios"], ["bios", "media"]),
    # ...and a repeated value runs its phase once.
    (["--only", "bios", "--only", "bios"], ["bios"]),
])
def test_only_selects_phases(run, flags, expected):
    _code, _out, ran = run("copy", "esde", "/CARD", "p", "--dry-run", *flags)
    assert ran == expected


@pytest.mark.parametrize("argv", [
    ["copy", "esde", "/CARD", "p", "--dry-run", "--rsync-dry-run"],   # a contradiction
    ["copy", "esde", "/CARD"],                                         # no selector
    ["copy", "not-a-layout", "/CARD", "p"],
    ["sizes"],
    ["clean"],
    ["copy", "esde", "/CARD", "p", "--yes"],                           # another command's flag
])
def test_argument_errors_are_argparses(run, argv):
    """Said by argparse, with the usage, and exit 2 -- before any file is read."""
    with pytest.raises(SystemExit) as exit_:
        run(*argv)
    assert exit_.value.code == 2


def test_systems_lists_every_system(run):
    code, out, _ran = run("systems")
    assert code == 0 and "nintendo_snes" in out.splitlines()


def test_clean_does_not_read_the_source_config(run, source, tmp_path):
    """`clean` uses no config, so a mistake in one must not stop it."""
    source("bios_subdirs: [\n")
    card = tmp_path / "card"
    card.mkdir()
    code, out, _ran = run("clean", str(card))
    assert code == 0 and "nothing macOS left behind" in out


def test_check_runs_here_with_local(run, monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess, "run",
                        lambda command, *a, **k: seen.append(command)
                        or subprocess.CompletedProcess(command, 0, "", ""))
    run("check", "--local")
    run("check")
    assert seen[0] == ["bash", "-s"] and seen[1][:2] == ["ssh", "nas"]


# --- a bad input is a message ----------------------------------------------------------------


def test_an_unknown_variant_is_refused_before_any_phase(run):
    code, out, ran = run("copy", "esde", "/CARD", "p", "--rom-variant", "sega_saturn=nope")
    assert code == 1 and ran == []
    assert "best, minimal" in out


def test_every_repeated_rom_variant_reaches_the_selection(run):
    """Through the real parser: with argparse's default `store`, the first flag -- the bad one
    here -- would be dropped silently and the run would go ahead."""
    code, out, ran = run("copy", "esde", "/CARD", "p", "--rom-variant", "sega_saturn=nope",
                         "--rom-variant", "nintendo_snes=curated")
    assert code == 1 and ran == [] and "nope" in out


def test_an_unknown_selector_names_what_was_on_offer(run):
    code, out, ran = run("copy", "esde", "/CARD", "nope")
    assert code == 1 and ran == []
    assert "Presets: p, all" in out


@pytest.mark.parametrize("text, expected", [
    ("system_presets:\n  a: {extends: b, systems: [nintendo_snes]}\n  b: {extends: a}\n",
     "cycle"),
    ("system_presets:\n  todo: {description: fill in later}\n", "selects no systems"),
    ("system_presets: [\n", "system_presets.yaml"),
])
def test_a_malformed_preset_file_is_a_message_whatever_the_selector(run, preset_file, text,
                                                                     expected):
    preset_file(text)
    code, out, ran = run("copy", "esde", "/CARD", "nintendo_snes")
    assert code == 1 and ran == []
    assert expected in out


def test_a_malformed_source_config_is_a_message(run, source):
    source("bios_subdirs: [\n")
    code, out, _ran = run("check")
    assert code == 1 and "source_config.yaml" in out


def test_a_layout_document_that_does_not_load_says_why(run, tmp_path, monkeypatch):
    layouts = tmp_path / "layouts"
    layouts.mkdir()
    (layouts / "broken.json").write_text('{"format": 5}', encoding="utf-8")
    monkeypatch.setattr(documents, "LIBRARY_LAYOUT_DIR", layouts)
    code, out, ran = run("copy", "broken", "/CARD", "nintendo_snes")
    assert code == 1 and ran == []
    assert "format 5" in out


# --- what rsync, ssh and du report reaches the exit code -------------------------------------


def test_a_failed_rsync_is_reported_and_the_run_exits_1(run, monkeypatch):
    """Every command still runs -- one missing source should not cost the other systems -- and
    the failures are listed at the end."""
    monkeypatch.setattr(subprocess, "run", _returning(23))
    code, out, _ran = run("copy", "esde", "/CARD", "nintendo_snes", record_phases=False)
    assert code == 1
    assert "3 of 3 rsync commands failed" in out
    assert "exit 23: /CARD/ROMs/snes" in out


def test_a_run_whose_rsyncs_all_succeed_exits_0(run, monkeypatch):
    monkeypatch.setattr(subprocess, "run", _returning(0))
    code, out, _ran = run("copy", "esde", "/CARD", "nintendo_snes", record_phases=False)
    assert code == 0 and "failed" not in out


def test_sizes_exits_1_when_ssh_or_du_fails(run, monkeypatch):
    monkeypatch.setattr(subprocess, "run", _returning(1))
    code, _out, _ran = run("sizes", "p")
    assert code == 1


@pytest.mark.parametrize("argv, program", [
    (("copy", "esde", "/CARD", "nintendo_snes"), "rsync"),
    (("check",), "ssh"),
    (("sizes", "p"), "ssh"),
])
@pytest.mark.parametrize("error, expected", [
    (FileNotFoundError, "is not installed"),
    (PermissionError, "cannot be executed"),
])
def test_a_program_that_cannot_run_is_named(run, monkeypatch, argv, program, error, expected):
    """Not installed, or on PATH without its execute bit: either was a traceback."""
    monkeypatch.setattr(subprocess, "run", _raising(error(2, "refused", program)))
    code, out, _ran = run(*argv, record_phases=False)
    assert code == 1
    assert f"`{program}`" in out and expected in out
