"""One list, three readers: what the copy excludes, `check` does not count, and `clean` deletes."""

from library.check import script
from library.exclusions import (MACOS_DROPPINGS, dropping, dropping_args, find_args,
                                rsync_args)


def test_the_copier_check_and_clean_share_one_list():
    """Copying and cleaning must agree about what an Apple dropping is. True only until somebody
    edits one of the three, unless something asserts it."""
    for pattern in MACOS_DROPPINGS:
        assert f"--exclude={pattern}" in rsync_args(), f"the copier does not exclude {pattern}"
        assert f'-name "{pattern}"' in find_args(), f"check counts {pattern}"
        assert dropping(pattern.replace("*", "x")), f"clean does not match {pattern}"
        assert f'-name "{pattern}"' in dropping_args("-print"), f"clean --adb misses {pattern}"
    assert find_args() in script(["/anywhere"])


def test_appledouble_is_excluded():
    """`.DS_Store` was once excluded and `._*` was not, by either the copier or check."""
    assert "--exclude=._*" in rsync_args()
    assert '-name "._*"' in find_args()


def test_systeminfo_is_skipped_on_copy_but_never_deleted():
    """A platform's own metadata, not Apple's. EmuDeck ships one per ROM folder."""
    assert "--exclude=systeminfo.txt" in rsync_args()
    assert '-name "systeminfo.txt"' in find_args()
    assert dropping("systeminfo.txt") is None
    assert "systeminfo.txt" not in dropping_args("-print")


def test_a_listing_prunes_the_same_names_with_its_own_action():
    """The adb copy's listings print each file's size instead of its name, from the same list."""
    listing = find_args("-exec wc -c {} +")
    assert listing.replace("-exec wc -c {} +", "-print") == find_args()
