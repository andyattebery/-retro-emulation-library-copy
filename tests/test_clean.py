"""`clean`: what macOS left on a card, listed, and removed only with `--yes`."""

import pytest

from library.clean import clean, find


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
    assert clean(str(card), confirmed=False) == 1
    assert "Add --yes to remove them." in capsys.readouterr().out
    assert (card / ".DS_Store").exists()
    assert (card / ".Spotlight-V100").is_dir()


def test_clean_removes_every_pattern_and_keeps_every_real_file(card):
    assert clean(str(card), confirmed=True) == 0
    survivors = {str(p.relative_to(card)) for p in card.rglob("*")}
    assert survivors == {"ROMs", "ROMs/snes", "ROMs/snes/Super Mario World.sfc",
                         "ROMs/snes/systeminfo.txt"}


def test_clean_reports_the_size_of_a_directory_it_removes(card, capsys):
    """`.Spotlight-V100` is the one that takes real space, and its size is the point of the
    listing -- a card browsed in Finder can carry hundreds of megabytes of index."""
    clean(str(card), confirmed=False)
    line = [l for l in capsys.readouterr().out.splitlines() if ".Spotlight-V100" in l][0]
    assert "KB" in line


def test_clean_does_not_descend_into_a_directory_it_is_removing(card):
    """Reporting `.Spotlight-V100/index.db` separately would double-count and promise a deletion
    that already happened."""
    found = {path for _pattern, path, _size in find(str(card))}
    assert str(card / ".Spotlight-V100") in found
    assert str(card / ".Spotlight-V100" / "index.db") not in found


@pytest.mark.parametrize("root, expected", [
    ("nas-01:/mnt/storage", "local-only"),
    ("/", "root of the filesystem"),
])
def test_clean_refuses_a_remote_path_and_the_filesystem_root(capsys, root, expected):
    """A delete walk over ssh is the one place a mistyped path is expensive."""
    assert clean(root, confirmed=True) == 1
    assert expected in capsys.readouterr().out


def test_clean_refuses_something_that_is_not_a_directory(tmp_path, capsys):
    target = tmp_path / "a.sfc"
    target.write_text("game")
    assert clean(str(target), confirmed=True) == 1
    assert "not a directory" in capsys.readouterr().out


def test_clean_says_so_when_a_card_is_already_clean(tmp_path, capsys):
    (tmp_path / "ROMs").mkdir()
    assert clean(str(tmp_path), confirmed=True) == 0
    assert "nothing macOS left behind" in capsys.readouterr().out
