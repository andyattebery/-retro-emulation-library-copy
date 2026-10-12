# Scanning

For whoever keeps the layouts current with `scan-layouts`, usually an agent. This doc explains
how a scan works, and then how to run one and act on its report. What it does and why is in
[spec.md](spec.md#keeping-layouts-current-scan-layouts), and where its code is in
[architecture.md](architecture.md). The documents it checks are described in
[layouts.md](layouts.md).

The scanner reads the platforms' source; you read its report. **Never print a whole platform
file or a whole tree listing**, and never read `../retro-emulation-scripts`. Building scanners
by reading platform source is what made earlier attempts at this cost millions of tokens. Each
step below says exactly what to look at.

## How scanning works

A layout's mapping is right for some release of its platform, the one named in the document's
`reviewed`. A scan checks the mapping against the platform's newest release.

1. **Find the newest release.** Each platform has a release rule (below), because each project
   marks a release differently. The rule gives the release's name and, for each repository the
   platform's folders are read from, a commit.
2. **Fetch the source.** Each repository is kept as a bare git cache in
   `var/sources/<host>/<owner>/<repo>`. A commit is fetched shallow (`--depth 1`) and without file
   contents (`--filter=blob:none`), which brings the directory trees and nothing else. The
   scanner lists those trees, and only the files it reads are downloaded, in one batch. A commit
   already in the cache is not fetched again. Nothing is checked out.
3. **Scan.** The platform's scanner, one Python function in `src/library/platform_scans.py`,
   reads its files (below) and returns two sets:
   - ROM folders, by name;
   - BIOS folders, as `{dst}` paths written the way the layout documents write them
     (`{dst}/bios/dc`).

   Each folder comes with a label from the source and the file and line it was found at. Two
   rules hold for every scanner. A BIOS file's path implies every folder up to the BIOS root, so
   `bios/GC/EUR/IPL.bin` gives `bios/GC/EUR`, `bios/GC` and `bios`. And a commented-out line in
   code is not read.
4. **Compare.** The same scanner runs on the reviewed commit and on the newest. Folders in one
   and not the other are New or Gone. No list of folders is stored anywhere: both sides are
   scanned fresh, so a scanner's quirks are the same on both and cancel out.
5. **Test the mapping.** Every folder the document's mapping uses must be in the newest scan, or
   be listed in `not_in_source`. That means its systems' `rom_dirs` and `bios_dirs`, and
   `default_bios_dir`. A mapped folder that is neither is Broken.
6. **Problems stop the comparison.** It is a scanner problem when:
   - a file or tree the scanner needs is missing at a commit;
   - a file does not parse;
   - a scan finds no ROM folders or no BIOS folders.

   The report then shows the problem instead of a comparison, so a platform that moved its files
   does not look like one that removed every folder.
7. **Accept.** `accept` scans the newest release again. It refuses if anything is Broken or a
   problem, and otherwise writes the release's name and commits into `reviewed`, changing
   nothing else.

### Release rules

| platform | the newest release is |
|---|---|
| knulli, minui, nextui, onion, rocknix, spruce | the newest published GitHub release that is not a draft or a prerelease, by publication date (GitHub's own "latest" is a maintainer's pick, and wrong for Batocera) |
| batocera | the highest `batocera-N[.n]` tag |
| esde | the highest `vN.N.N` tag, on GitLab |
| emudeck | `main`'s head: EmuDeck installs from `main`, and its tags are early-access builds |
| retrodeck | RetroDECK/RetroDECK's newest release. It ships the newest `main-*` RetroDECK/components build published before it (`cooker-*` builds are full releases too, but not what ships), and that build's `components_version_list.md` download names the RetroDECK/ES-DE tag with its `es_systems.xml` |
| muos | the site's release record with `type: current` (MustardOS/mustardos.github.io `_data/releases/`). Its device downloads in `_data/devices/` are named `…-<hash>`: the MustardOS/internal commit the images were built from. MustardOS/extra, which holds the assign data up to 2601, is taken as it was when that commit was made |

### What each scanner reads

| platform | ROM folders | BIOS folders |
|---|---|---|
| esde | `resources/systems/android/es_systems.xml`: each system's `<path>%ROMPATH%/x</path>` | the same file: a MAME `-rompath …;%ROMPATH%/x` makes `{dst}/ROMs/x` a BIOS folder |
| retrodeck | RetroDECK/ES-DE `resources/systems/linux/es_systems.xml`, read as ES-DE's | its MAME `-rompath`; RetroDECK/components: each `component_manifest.json` BIOS entry's `paths` (`$bios_path`, `$roms_path`, `$saves_path`), or its file's folder under `$bios_path`; `$bios_path/x` in each `component_prepare.sh` (`archive_*` components are not shipped, and not read) |
| batocera, knulli | `es_systems.yml`: each system's key, or its relative `path:` (an absolute one is a menu) | the `batocera-systems` / `knulli-systems` table's `biosFiles`; configgen's `/userdata/bios/x` and `BIOS / "x"` |
| rocknix | `config/emulators/*.conf`: `SYSTEM_PATH` under `/storage/roms` | the `rocknix-systems` table; `/storage/roms/bios/x` in the standalone emulators' scripts |
| minui, nextui | the skeleton's `Roms/` folders (`skeleton/BASE`, `skeleton/EXTRAS`) | the skeleton's `Bios/` folders, and `Bios/<TAG>` for every Roms folder's `(TAG)` |
| onion | each `static/packages/…/config.json`'s `rompath` (`../../Roms/X`) | `/mnt/SDCARD/BIOS` in its shipped configs and launch scripts; BIOS folders its own docs (`website/docs/04-emulators/`) state |
| spruce | each `Emu/<DIR>/config.json`: the folder, and its `alternativeFolderNames`. The `-CUSTOM-SYSTEM-` template is not a system, and is not read | `requiredfiles` under `/mnt/SDCARD/BIOS`; the `BIOS/` folders it ships; its scripts |
| emudeck | the `roms/` folders it copies onto the card | `$biosPath/x` in `functions/checkBIOS.sh` and `functions/EmuScripts/`; the ROM folders those scripts give MAME and Cemu for BIOS |
| muos | each `assign/<System>/global.ini`'s `[friendly]` aliases, since muOS matches a ROM folder by name against them. They're read from MustardOS/extra, or from MustardOS/internal once internal holds them (from 2606); held there in another form, they are a scanner problem | the files each `[bios]` lists; `init/MUOS/bios/`; `$MUOS_STORE_DIR/bios/x/` in its scripts |

Android is ES-DE's layout (`based_on`), so it has no scanner of its own.

## 1. Which platforms have a new release

```sh
uv run scan-layouts releases
```

The output is one line per platform: up to date, or the reviewed release and the newest. A
platform that cannot be reached prints its message and the rest are still listed; try that one
again later. GitHub allows 60 requests an hour without `GITHUB_TOKEN` in the environment, which
is plenty for one run.

## 2. Scan a platform with a new release

```sh
uv run scan-layouts scan <platform>
```

This scans the reviewed release and the newest with the same scanner, and prints:

| section | what to do |
|---|---|
| Scanner problem | The platform moved or reshaped a file the scanner reads. Fix the scanner (section 3); there is no comparison until then. |
| Broken | A folder the mapping uses is not at the newest release. Remap it (section 4). Exit 1. |
| New / Gone ROM or BIOS folders | Candidates to map, each with its label and file:line (section 4). |
| Not from source | Mapped folders the document explains; nothing to do unless a reason is now wrong. |
| No change to the folders | Accept the release (section 5). |

A Gone folder that is not mapped needs nothing. New and Gone folders often come in pairs, a
rename, and the label may change with the name. Between batocera-41 and 43.1, Batocera's
`segacd` ("Sega CD") became `megacd` ("Mega CD"): Broken `segacd`, Gone `segacd`, New `megacd`.

## 3. Fix a scanner

The problem names the file or tree, the repository and the commit. Each platform's scanner is
one function in `src/library/platform_scans.py`, registered at the bottom of that file.

1. Find where the file went: list names only, under the nearest directory that still exists.
   ```sh
   git -C var/sources/<host>/<owner>/<repo> ls-tree -r --name-only <commit> -- <directory>/ | head -50
   ```
2. Look at a few lines of the new file, around what the scanner reads (the scanner's docstring
   says what that is), with `sed -n 'a,bp'` on `git show <commit>:<path>`. Read lines, not
   files.
3. Change that platform's scanner, and its test in `tests/test_platform_scans.py`, using a
   made-up tree in the new shape. Run the test and watch it fail first.
4. `uv run scan-layouts scan <platform> --reviewed` must still pass: the reviewed release is
   one side of every comparison. If the format changed, the scanner reads both shapes until the
   new release is accepted.
5. `uv run scan-layouts scan <platform>`.

If one round of this does not fix it, stop and tell the owner what is unknown. Exploring the
platform's source is the cost this process exists to avoid.

## 4. Map folders

The mapping is `systems` in `discovered/library_layouts/<layout>.json`: each System (the names
`uv run copy-library systems` lists) -> its `rom_dirs` and `bios_dirs`. The layout's folder
templates (`roms`, `default_bios_dir`) say where those land on a card. [layouts.md](layouts.md)
describes the document field by field.

To see every folder the platform has, each with its label, where it was found and the systems
mapped to it:
```sh
uv run scan-layouts folders <platform> --newest   # the newest release, when mapping its changes
uv run scan-layouts folders <platform>            # the reviewed release
```

Map a folder yourself only when the match is certain:
- its label names the system ("Nintendo GameCube" for `nintendo_gamecube`); or
- it replaces a mapped folder that is Gone, with the same label. A different label, even a
  regional name for the same system ("Mega CD" for "Sega CD"), is the owner's call.

Ask the owner, with the folder, its label and its file:line, when:
- two folders could be the system's;
- the system is one the layout does not map yet;
- the folder is for a system `copy-library systems` does not list;
- a mapped folder is gone and nothing replaces it.

Never change a mapping only to make a scan pass. `not_in_source` explains a mapped folder no
source states, such as a convention of the owner's or a folder only another repository's docs
name. An entry needs the owner's say-so and a reason.

After a change:
```sh
uv run copy-library copy <layout> <empty scratch folder> all --dry-run   # what lands where now
uv run pytest
uv run scan-layouts scan <platform>                                      # no Broken
```

## 5. Accept

```sh
uv run scan-layouts accept <platform>
```

This writes the newest release into the document's `reviewed`, and nothing else. It refuses
while anything is Broken or the scanner has a problem. Commit the document, with any scanner or
mapping change, as one commit with a one-line message.

## A platform that publishes releases differently

How each platform's newest release is found is its release rule, beside its scanner in
`platform_scans.py`. If `releases` reports a release that cannot be right, fix the rule with a
test on fakes (`tests/test_platform_releases.py`), then run `releases` again. The rules for
RetroDECK and muOS follow chains, explained in their docstrings; check each step against one
small file, not the whole repository.
