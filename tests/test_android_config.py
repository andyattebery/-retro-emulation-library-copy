"""`config/android.yaml`: where ES-DE keeps its folder on an Android device, and how much of each
storage a copy leaves free -- and every way the file can be wrong."""

import pytest
import yaml

from library.android_config import AndroidConfig, AndroidConfigError
from library.paths import ANDROID_CONFIG_FILE

GB = 1_000_000_000
BASE = {"esde_dir": "internal", "keep_free_gb": {"internal": 10, "sd": 1}}


def _load(tmp_path, data) -> AndroidConfig:
    path = tmp_path / "android.yaml"
    path.write_text(data if isinstance(data, str) else yaml.safe_dump(data), encoding="utf-8")
    return AndroidConfig.load(path)


def test_the_shipped_file_loads():
    config = AndroidConfig.load(ANDROID_CONFIG_FILE)
    assert config.esde_dir in ("internal", "sd")
    assert set(config.keep_free) == {"internal", "sd"}


def test_keep_free_is_in_decimal_gigabytes(tmp_path):
    config = _load(tmp_path, {"esde_dir": "sd", "keep_free_gb": {"internal": 2.5, "sd": 0}})
    assert config.esde_dir == "sd"
    assert config.keep_free == {"internal": int(2.5 * GB), "sd": 0}


@pytest.mark.parametrize("data, expected", [
    ({"keep_free_gb": BASE["keep_free_gb"]}, "no `esde_dir:`"),
    ({"esde_dir": "internal"}, "no `keep_free_gb:`"),
    ({**BASE, "roms_dir": "sd"}, "`roms_dir:` is not a setting"),
    ({**BASE, "esde_dir": "card"}, "`esde_dir:` is 'card'; it must be internal or sd"),
    ({**BASE, "keep_free_gb": 10}, "`keep_free_gb:` must give internal and sd"),
    ({**BASE, "keep_free_gb": {"internal": 10}}, "`keep_free_gb:` has no `sd`"),
    ({**BASE, "keep_free_gb": {"internal": 10, "sd": 1, "usb": 5}}, "`keep_free_gb:` `usb`"),
    ({**BASE, "keep_free_gb": {"internal": -1, "sd": 1}}, "`keep_free_gb:` `internal`"),
    ({**BASE, "keep_free_gb": {"internal": "10GB", "sd": 1}}, "`keep_free_gb:` `internal`"),
    ({**BASE, "keep_free_gb": {"internal": True, "sd": 1}}, "`keep_free_gb:` `internal`"),
    ("- esde_dir\n", "must be a mapping"),
    ("esde_dir: [\n", "is not valid YAML"),
])
def test_a_bad_file_is_refused_naming_the_file_and_the_key(tmp_path, data, expected):
    with pytest.raises(AndroidConfigError) as error:
        _load(tmp_path, data)
    assert "android.yaml" in str(error.value) and expected in str(error.value)
