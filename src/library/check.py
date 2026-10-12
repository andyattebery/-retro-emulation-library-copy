"""`copy-library check`: does every directory source_config.yaml names still exist, and hold
anything?

Existence alone is not the test. On 2026-09-21 nine directories named or nearly named by the config
were present and empty, and three entries pointed at names that had never existed -- one of them
differing only by an invisible U+202D. Both classes are silent: rsync reports a missing source
per system and carries on, and an empty one copies nothing successfully. So this counts the files
a copy would send.
"""

from pathlib import PurePosixPath

from library.exclusions import find_args
from library.programs import run
from library.source_config import SourceConfig


def paths(source_config: SourceConfig) -> list[tuple[str, str]]:
    """Every source directory the config names, as (label, path) in report order."""
    found: list[tuple[str, str]] = []
    for system, subdir in sorted(source_config.bios_subdirs.items(), key=lambda kv: kv[0].value):
        found.append((f"bios {system.value}",
                      str(PurePosixPath(source_config.source_bios_dir) / subdir)))
    for system, entry in sorted(source_config.roms_subdirs.items(), key=lambda kv: kv[0].value):
        for name in entry.names:
            marker = "" if name == entry.default else " (not the default)"
            found.append((f"roms {system.value} `{name}`{marker}",
                          source_config.rom_dir(system, name)))
    found.append(("media es-de", source_config.source_esde_artwork_dir))
    found.append(("media batocera", source_config.source_batocera_artwork_dir))
    return found


def script(directories: list[str]) -> str:
    """One shell script counting files per directory, so the whole check is one round trip."""
    listing = "\n".join(directories)
    return (
        "while IFS= read -r p; do\n"
        '  if [ ! -d "$p" ]; then printf "MISSING\\t0\\t%s\\n" "$p";\n'
        "  else\n"
        f'    n=$(find "$p" {find_args()} 2>/dev/null | wc -l | tr -d \' \');\n'
        '    if [ "$n" -eq 0 ]; then printf "EMPTY\\t0\\t%s\\n" "$p";\n'
        '    else printf "ok\\t%s\\t%s\\n" "$n" "$p"; fi\n'
        "  fi\n"
        f"done <<'SOURCECHECK'\n{listing}\nSOURCECHECK\n"
    )


def check(source_config: SourceConfig, local: bool = False) -> int:
    """Report every directory; 1 if any is missing or empty. Over ssh to the NAS, or here with
    `local` when copy-library runs on the NAS itself."""
    entries = paths(source_config)
    command = ["bash", "-s"] if local else ["ssh", source_config.remote_hostname, "bash -s"]
    result = run(command, input=script([path for _label, path in entries]),
                 capture_output=True, text=True)
    if result.returncode != 0 and not result.stdout:
        print(f"could not read the source: {result.stderr.strip() or result.returncode}")
        return 1

    counts = {}
    for line in result.stdout.splitlines():
        state, _, rest = line.partition("\t")
        number, _, path = rest.partition("\t")
        counts[path] = (state, number)

    problems = 0
    for label, path in entries:
        state, number = counts.get(path, ("UNREPORTED", "0"))
        if state == "ok":
            print(f"  {label:<44} {number:>6} files")
        else:
            problems += 1
            print(f"  {label:<44} {state:>6}  {path}")

    print(f"\n{len(entries) - problems} of {len(entries)} directories hold files.")
    if problems:
        print(f"{problems} missing or empty — source_config.yaml names something that is not there.")
    return 1 if problems else 0
