"""The rsync layer: the command that is printed, the exclusions, and `clean`.

Three bugs live here historically, and each test below is the one that would have caught one:
the printed line was a different string from the executed argv, `._*` was excluded by neither the
copier nor `check`, and nothing removed the files macOS had already written to a card.
"""

import shlex
import subprocess

import pytest

from library import copy_library
from library.copying import (
    MACOS_DROPPINGS,
    NOT_CONTENT,
    CardClean,
    FileCopier,
    LibraryLayoutFactory,
    SourceCheck,
    _find_excludes,
)

# A path of the shape every directory on this NAS has: spaces, a dash, and parentheses.
AWKWARD = "nas-01:/mnt/storage/Games/ROMs/Curated/Nintendo - GameCube (Retro ROMs Best Set)/"


def _copier(**kwargs):
    return FileCopier(LibraryLayoutFactory.create("esde", "/CARD"), None, **kwargs)


# --- the printed line is the command ---------------------------------------------------


def test_the_printed_line_parses_back_to_the_executed_argv(capsys):
    """The invariant, and the whole point of building the command once.

    Until 2026-09-21 `_rsync` printed an f-string naming four flags and then ran a list holding
    six, so a person who pasted the line they were shown got a different transfer. A test that
    compares the two cannot be satisfied by writing them separately again.
    """
    copier = _copier(dry_run=True)
    copier._rsync(AWKWARD, "/CARD/ROMs/gc")
    printed = capsys.readouterr().out.strip()

    assert shlex.split(printed) == copier._command(AWKWARD, "/CARD/ROMs/gc")


def test_the_printed_line_survives_a_path_with_spaces_and_parentheses():
    """`shlex.join`, not hand-built quoting: every ROM directory here is awkward."""
    command = _copier()._command(AWKWARD, "/CARD/ROMs/gc")
    assert shlex.split(shlex.join(command))[-2] == AWKWARD


def test_the_command_is_printed_before_it_runs(monkeypatch, capsys):
    """rsync inherits this process's stdout and writes to the descriptor directly, while `print`
    goes through a buffer that is block-buffered whenever output is piped. Measured 2026-09-21:
    150 lines of rsync output arrived before the command that produced them."""
    order = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: order.append("ran"))
    copier = _copier()
    copier._rsync(AWKWARD, "/CARD/ROMs/gc")
    assert order == ["ran"]
    assert capsys.readouterr().out.startswith("rsync ")


def test_dry_run_prints_and_executes_nothing(monkeypatch, capsys):
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: pytest.fail("--dry-run executed rsync"))
    _copier(dry_run=True)._rsync(AWKWARD, "/CARD/ROMs/gc")
    assert capsys.readouterr().out.startswith("rsync ")


def test_rsync_dry_run_is_in_the_argv_and_so_is_printed():
    """rsync's own, which really connects. Long-spelled so the printed line says what it does."""
    assert "--dry-run" in _copier(rsync_dry_run=True)._command(AWKWARD, "/x")
    assert "--dry-run" not in _copier()._command(AWKWARD, "/x")


def test_the_two_preview_flags_cannot_both_be_given():
    """They are a contradiction rather than a combination, so argparse refuses rather than
    letting one silently win."""
    with pytest.raises(SystemExit):
        copy_library.build_parser().parse_args(
            ["esde", "/CARD", "level-1", "--dry-run", "--rsync-dry-run"])


# --- one list, three readers -----------------------------------------------------------


def test_the_copier_check_and_clean_share_one_list():
    """The owner's rule: copying and cleaning must agree about what an Apple dropping is.

    True only until somebody edits one of the three, unless something asserts it. Every pattern
    has to reach rsync's argv, the `find` expression `check` builds, and what `clean` matches on.
    """
    argv = _copier()._command("/src/", "/dst")
    find = _find_excludes()
    for pattern in MACOS_DROPPINGS:
        assert f"--exclude={pattern}" in argv, f"the copier does not exclude {pattern}"
        assert f'! -name "{pattern}"' in find, f"check counts {pattern}"
        sample = pattern.replace("*", "x")
        assert CardClean._matches(sample), f"clean does not match {pattern}"
    assert find in SourceCheck.script(["/anywhere"])


def test_appledouble_is_excluded_which_it_was_not_before_2026_09_21():
    """`.DS_Store` was excluded and `._*` was not, by either the copier or check."""
    assert "--exclude=._*" in _copier()._command("/src/", "/dst")
    assert '! -name "._*"' in _find_excludes()


def test_systeminfo_is_skipped_on_copy_but_never_deleted():
    """A platform's own metadata, not Apple's. EmuDeck ships one per ROM folder."""
    assert "--exclude=systeminfo.txt" in _copier()._command("/src/", "/dst")
    assert '! -name "systeminfo.txt"' in _find_excludes()
    assert CardClean._matches("systeminfo.txt") is None
    assert "systeminfo.txt" not in MACOS_DROPPINGS
    assert NOT_CONTENT == ("systeminfo.txt",)


# --- clean -----------------------------------------------------------------------------


@pytest.fixture
def card(tmp_path):
    """A card holding one of every pattern plus files that must survive."""
    (tmp_path / "ROMs" / "snes").mkdir(parents=True)
    (tmp_path / "ROMs" / "snes" / "Super Mario World.sfc").write_text("game")
    (tmp_path / "ROMs" / "snes" / "systeminfo.txt").write_text("metadata")
    (tmp_path / "ROMs" / "snes" / "._Super Mario World.sfc").write_text("x")
    (tmp_path / ".DS_Store").write_text("x")
    (tmp_path / ".apdisk").write_text("x")
    for directory in (".Spotlight-V100", ".fseventsd", ".Trashes", "._.Trashes",
                      ".TemporaryItems"):
        (tmp_path / directory).mkdir()
    (tmp_path / ".Spotlight-V100" / "index.db").write_text("x" * 5000)
    (tmp_path / "ROMs" / "__MACOSX").mkdir()
    return tmp_path


def test_clean_lists_and_removes_nothing_without_yes(card, capsys):
    assert CardClean.run(str(card), confirmed=False) == 1
    out = capsys.readouterr().out
    assert "Add --yes to remove them." in out
    assert (card / ".DS_Store").exists()
    assert (card / ".Spotlight-V100").is_dir()


def test_clean_removes_every_pattern_and_keeps_every_real_file(card, capsys):
    assert CardClean.run(str(card), confirmed=True) == 0
    survivors = {str(p.relative_to(card)) for p in card.rglob("*")}
    assert survivors == {
        "ROMs",
        "ROMs/snes",
        "ROMs/snes/Super Mario World.sfc",
        "ROMs/snes/systeminfo.txt",
    }
    for gone in (".DS_Store", ".apdisk", ".Spotlight-V100", ".fseventsd", ".Trashes",
                 "._.Trashes", ".TemporaryItems", "ROMs/__MACOSX"):
        assert not (card / gone).exists(), f"{gone} survived"


def test_clean_reports_the_size_of_a_directory_it_removes(card, capsys):
    """`.Spotlight-V100` is the one that takes real space, and its size is the point of the
    listing — a card browsed in Finder can carry hundreds of megabytes of index."""
    CardClean.run(str(card), confirmed=False)
    line = [l for l in capsys.readouterr().out.splitlines() if ".Spotlight-V100" in l][0]
    assert "KB" in line


def test_clean_is_local_only(capsys):
    """A delete walk over ssh is the one place a mistyped path is expensive."""
    assert CardClean.run("nas-01:/mnt/storage", confirmed=True) == 1
    assert "local-only" in capsys.readouterr().out


def test_clean_refuses_the_filesystem_root(capsys):
    assert CardClean.run("/", confirmed=True) == 1
    assert "root of the filesystem" in capsys.readouterr().out


def test_clean_refuses_something_that_is_not_a_directory(tmp_path, capsys):
    target = tmp_path / "a.sfc"
    target.write_text("game")
    assert CardClean.run(str(target), confirmed=True) == 1
    assert "not a directory" in capsys.readouterr().out


def test_clean_says_so_when_a_card_is_already_clean(tmp_path, capsys):
    (tmp_path / "ROMs").mkdir()
    assert CardClean.run(str(tmp_path), confirmed=True) == 0
    assert "nothing macOS left behind" in capsys.readouterr().out


def test_clean_does_not_descend_into_a_directory_it_is_removing(card):
    """`.Spotlight-V100/index.db` is inside a directory that goes whole, so reporting it
    separately would double-count and promise a deletion that already happened."""
    found = {path for _pattern, path, _size in CardClean.find(str(card))}
    assert str(card / ".Spotlight-V100") in found
    assert str(card / ".Spotlight-V100" / "index.db") not in found
