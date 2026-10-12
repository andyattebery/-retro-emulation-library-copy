"""`copy-library sizes`: how big a selection's ROM directories are, measured on the NAS."""

import shlex

from library.programs import run
from library.selection import Selection
from library.source_config import SourceConfig


def show(selection: Selection, source_config: SourceConfig) -> int:
    """One `du` over ssh for every selected system's ROM directory; 1 if ssh or du failed, which
    have said why on stderr."""
    directories: list[str] = []
    for system in sorted(selection.systems, key=lambda s: s.value):
        variant = selection.variants.get(system)
        path = source_config.rom_dir(system, variant)
        if path is None:
            continue
        if not source_config.is_default_variant(system, variant):
            print(f"{system.value}: `{variant}` set")
        # Quoted for the remote shell ssh hands the command to: a quote in a directory name
        # broke the command, and anything else in one would have run on the NAS.
        directories.append(shlex.quote(path + "/"))
    if not directories:
        return 0
    command = f"du --total --summarize --human-readable {' '.join(directories)}"
    result = run(["ssh", source_config.remote_hostname, command])
    return 0 if result.returncode == 0 else 1
