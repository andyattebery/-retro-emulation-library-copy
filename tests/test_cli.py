"""What `copy-library` does with a bad input: a message and exit 1, never a traceback, and nothing
copied before the problem is found.

Each test points `main` at made-up files: a source_config.yaml, a preset file, and where needed a
layout document. The phase methods are replaced by a recorder unless the test is about what they
run, so nothing is copied.
"""

import subprocess
import sys

import pytest
import yaml

from library import copy_library, presets
from library.copying import COPY_PHASES, FileCopier
from library.library_layouts import documents
from library.presets import SystemPresetCatalogue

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
        SystemPresetCatalogue._cache = SystemPresetCatalogue._path = None

    write("system_presets:\n  p: {systems: [nintendo_snes, sega_saturn]}\n")
    monkeypatch.setattr(presets, "SYSTEM_PRESETS_FILE", path)
    return write


@pytest.fixture
def run(monkeypatch, capsys, source, preset_file):
    """`main` on these arguments: its exit code, what it printed, and the phases that ran."""

    def run(*argv: str, record_phases: bool = True) -> tuple[int, str, list[str]]:
        ran: list[str] = []
        if record_phases:
            for phase, method in COPY_PHASES.items():
                monkeypatch.setattr(FileCopier, method,
                                    lambda self, systems, phase=phase: ran.append(phase))
        monkeypatch.setattr(sys, "argv", ["copy-library", *argv])
        code = copy_library.main()
        return code, capsys.readouterr().out, ran
    return run


def _returning(code: int):
    """A `subprocess.run` that runs nothing and reports this exit code."""
    return lambda command, *a, **k: subprocess.CompletedProcess(command, code, "", "")


def _missing(program: str):
    """A `subprocess.run` for a machine where this program is not installed."""
    def run(command, *a, **k):
        raise FileNotFoundError(2, "No such file or directory", program)
    return run


# --- the selection is checked whole before anything is copied ------------------------------


def test_an_unknown_variant_from_the_flag_is_refused_before_any_phase(run):
    code, out, ran = run("esde", "/CARD", "p", "--rom-variant", "sega_saturn=nope")
    assert code == 1 and ran == []
    assert "sega_saturn" in out and "best, minimal" in out


def test_an_unknown_variant_from_the_preset_is_refused_before_any_phase(run, preset_file):
    preset_file("system_presets:\n"
                "  p: {systems: [sega_saturn], rom_variants: {sega_saturn: nope}}\n")
    code, out, ran = run("esde", "/CARD", "p")
    assert code == 1 and ran == []
    assert "best, minimal" in out


def test_an_unknown_variant_is_refused_by_sizes_too(run, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("sizes ran du"))
    code, out, _ran = run("sizes", "p", "--rom-variant", "sega_saturn=nope")
    assert code == 1 and "best, minimal" in out


def test_a_variant_for_a_system_the_selector_does_not_select_is_refused(run):
    """Read by nobody, and refused by nobody until now: the flag looked like a choice and was not."""
    code, out, ran = run("esde", "/CARD", "nintendo_snes", "--rom-variant", "sega_saturn=minimal")
    assert code == 1 and ran == []
    assert "sega_saturn" in out and "does not select" in out


def test_a_variant_for_a_selected_system_still_runs(run):
    code, _out, ran = run("esde", "/CARD", "p", "--rom-variant", "sega_saturn=minimal")
    assert code == 0 and ran == list(COPY_PHASES)


@pytest.mark.parametrize("argv, expected", [
    (("esde", "/CARD"), "selector is required"),
    (("sizes",), "sizes needs a selector"),
])
def test_no_selector_is_refused_rather_than_doing_nothing(run, argv, expected):
    code, out, ran = run(*argv)
    assert code == 1 and ran == []
    assert expected in out


# --- a malformed file is a message --------------------------------------------------------


@pytest.mark.parametrize("text, expected", [
    ("system_presets:\n  a: {extends: b, systems: [nintendo_snes]}\n  b: {extends: a}\n",
     "cycle"),
    ("system_presets:\n  a: {extends: nope, systems: [nintendo_snes]}\n", "`nope`"),
])
def test_a_broken_extends_in_the_selected_preset_is_a_message(run, preset_file, text, expected):
    preset_file(text)
    code, out, ran = run("esde", "/CARD", "a")
    assert code == 1 and ran == []
    assert expected in out


def test_a_malformed_preset_file_is_a_message_whatever_the_selector(run, preset_file):
    preset_file("system_presets: [\n")
    code, out, ran = run("esde", "/CARD", "nintendo_snes")
    assert code == 1 and ran == []
    assert "system_presets.yaml" in out


def test_a_malformed_source_config_is_a_message(run, source):
    source("bios_subdirs: [\n")
    code, out, _ran = run("check")
    assert code == 1
    assert "source_config.yaml" in out


def test_clean_does_not_read_the_source_config(run, source, tmp_path):
    """`clean` uses neither the source nor `--rom-variant`, so neither may stop it."""
    source("bios_subdirs: [\n")
    card = tmp_path / "card"
    card.mkdir()
    code, out, _ran = run("clean", str(card), "--rom-variant", "garbage")
    assert code == 0
    assert "nothing macOS left behind" in out


def test_a_layout_document_that_does_not_load_says_why(run, tmp_path, monkeypatch):
    """Not "is not a library layout" while the same name is listed as available."""
    layouts = tmp_path / "layouts"
    layouts.mkdir()
    (layouts / "broken.json").write_text('{"format": 5}', encoding="utf-8")
    monkeypatch.setattr(documents, "LIBRARY_LAYOUT_DIR", layouts)
    code, out, ran = run("broken", "/CARD", "nintendo_snes")
    assert code == 1 and ran == []
    assert "format 5" in out


# --- what rsync, ssh and du report reaches the exit code -------------------------------------


def test_a_failed_rsync_is_reported_and_the_run_exits_1(run, monkeypatch):
    """Every command still runs -- one missing source should not cost the other systems -- and
    the failures are listed at the end."""
    monkeypatch.setattr(subprocess, "run", _returning(23))
    code, out, _ran = run("esde", "/CARD", "nintendo_snes", record_phases=False)
    assert code == 1
    assert "3 of 3 rsync commands failed" in out
    assert "exit 23: /CARD/ROMs/snes" in out


def test_a_run_whose_rsyncs_all_succeed_exits_0(run, monkeypatch):
    monkeypatch.setattr(subprocess, "run", _returning(0))
    code, out, _ran = run("esde", "/CARD", "nintendo_snes", record_phases=False)
    assert code == 0 and "failed" not in out


def test_sizes_exits_1_when_ssh_or_du_fails(run, monkeypatch):
    monkeypatch.setattr(subprocess, "run", _returning(1))
    code, _out, _ran = run("sizes", "p")
    assert code == 1


@pytest.mark.parametrize("argv, program", [
    (("esde", "/CARD", "nintendo_snes"), "rsync"),
    (("check",), "ssh"),
    (("sizes", "p"), "ssh"),
])
def test_a_missing_program_is_named(run, monkeypatch, argv, program):
    monkeypatch.setattr(subprocess, "run", _missing(program))
    code, out, _ran = run(*argv, record_phases=False)
    assert code == 1
    assert f"`{program}` is not installed" in out
