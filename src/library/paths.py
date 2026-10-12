"""Where the checkout keeps its files: the one module that knows the repo's shape.

`REPO_ROOT` is the checkout, found from this file. That is right only for the editable install
`uv run` makes of a checkout; a wheel installed anywhere else would resolve into site-packages and
read nothing, so the assert makes that failure loud instead of silent.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
assert (REPO_ROOT / "pyproject.toml").is_file(), REPO_ROOT

SYSTEM_PRESETS_FILE = REPO_ROOT / "config" / "system_presets.yaml"
LIBRARY_LAYOUT_DIR = REPO_ROOT / "layouts"   # one document per library layout
SOURCE_CONFIG_FILE = REPO_ROOT / "config" / "source_config.yaml"
ANDROID_CONFIG_FILE = REPO_ROOT / "config" / "android.yaml"   # read only by --adb runs
SOURCE_CACHE_DIR = REPO_ROOT / "var" / "sources"   # platforms' repositories, fetched by scan-layouts
