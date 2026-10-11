# Library layouts: where `copy-library` puts each system's files

The JSON was written with `discover-library-layout` (`new`, `scan`, `match`, `show`) in retro-emulation-scripts, which was not moved; where this doc names those commands, it means that tool.

## WORKFLOW
1. check for new versions of a platform
2. get the new source code for the files with the mappings
3. scan those files for the bios and rom dirs
4. check for what is broken or new from the updated dirs and list them
5. AI or a person makes the calls for mapping them because no code can handle all cases for matching the dir names to system enums

For whoever changes a library-layout document or the code that reads and writes one. It says:

- what a library layout is for, and who reads one;
- what a document holds, field by field;
- claims, and the mapping;
- what was decided.

Read it before touching `src/library/library_layouts/` or any
`discovered/library_layouts/*.json`. It describes the code as it is.

## 1. What it is for, and who reads it

**The question it answers.** Take a library layout, the directory its tree sits under (`{dst}`:
a mounted card today) and a `System`. Which directories hold that system's ROMs, its BIOS and its
scraped artwork? The answers:

- `roms_directories` (`src/library/library_layouts/library_layout.py:119`), a list: every ROM
  dir mapped to the system;
- `bios_directories` (`src/library/library_layouts/library_layout.py:96`), a list, because some
  platforms read one system's BIOS from several places;
- `scraped_media_dirs` (`src/library/library_layouts/library_layout.py:141`), one source and
  target pair per ROM dir.

Each is one lookup in the document's `systems`, keyed by the System (§3).

**Who asks.** The design follows from this table: every reader asks per System.

| reader | asks |
|---|---|
| `LibraryLayoutFactory` (`src/library/copying.py:685`) | build the layout `copy-library` was given; list them all |
| `FileCopier` (`src/library/copying.py:291`) | each system's ROM dirs, BIOS dirs and artwork pairs, and copies into every one. BIOS goes one System at a time, from the NAS's `BIOS/<bios_subdirs[System]>` (`source_config.yaml`), which is why BIOS is mapped per System |
| `bios_source_dirs` (`retro-emulation-scripts/src/handheld/provisioning/configure.py:24`) | where the card holds BIOS, in the profile's layout, to seed apps from |
| `match_system_presets` (`retro-emulation-scripts/src/handheld/provisioning/adopt.py:15`) | ES-DE's ROM dir names, to score a card against the presets |
| `library_roms` (`retro-emulation-scripts/src/handheld/provisioning/apps/base.py:482`), `library_bios` (`retro-emulation-scripts/src/handheld/provisioning/apps/base.py:521`), `unstaged_systems` (`retro-emulation-scripts/src/handheld/provisioning/apps/base.py:543`) | an app's ROM and BIOS dirs in the profile's layout, and the systems that have none |
| `value_for` (`retro-emulation-scripts/src/handheld/provisioning/apps/esde.py:23`) | `roms_root`, written into ES-DE's own `ROMDirectory` |
| `value_for` (`retro-emulation-scripts/src/handheld/provisioning/apps/flycast.py:31`) | Dreamcast's one ROM dir, to print for the owner, and its name for saves |
| `content_dir` (`retro-emulation-scripts/src/handheld/owner_config.py:664`) | the ROM dir name per system for RetroArch's per-system files: overrides, core options, remaps and shader presets are named after the ROM's parent folder, so `esde` must map each system to exactly one dir |
| `_validate_library` (`retro-emulation-scripts/src/handheld/owner_config.py:1028`) | that `library.layout` names a document, and one provisioning reads (`android` or `esde`) |

None of them reads a document's `source`, its citations, its labels, its unmapped dirs or the
saved source. Those are for the person writing and mapping a document, which is why the package
is in two halves (§2).

**Where the answers come from.** Every ROM dir and BIOS dir is read from what the platform
itself states at its current release, in this order: its config files (the system definitions,
the BIOS tables, the folders it ships), its source code (the launchers that make or point an
emulator at a folder), and its documentation. Each dir cites the read and the line it came from,
which is the evidence for what a layout supports. A folder the code uses is cited to the code; the
docs add what only they say (a core's subfolder, BIOS kept with the ROMs). Where nothing upstream
states a dir, a person adds it with a claim saying why (§4). Which of this repo's systems a dir
holds, ROM or BIOS, is a judgement, recorded in `systems` with `match`.

**What it is not:**
- **Where files come from.** That's `source_config.yaml`, read by `SourceConfig`
  (`src/library/copying.py:99`).
- **Which systems a card gets.** That's `config/system_presets.yaml`.
- **Which BIOS files a system needs.** Only directories are recorded; no file names, no hashes.
- **Which emulator or core a platform runs for a system.** Several sources state it; the scan
  keeps none of it (§9).
- **How to reach the platform over a network.** Every path in a document is a template under
  `{dst}`, the card's tree. Where that tree sits on a running handheld, and how to log in to it,
  are not part of a layout; the copy-library network work holds that research. The one path not
  under `{dst}` is EmuDeck's GameCube BIOS, Dolphin's flatpak directory under `$HOME`.

## 3. A document, field by field

`skeleton()` is the schema: every field, empty, with a `note` in the document and in `source`
saying what each field takes. `new` writes it.

```json
{
  "format": 6, "label": "Batocera",
  "roms": "{dst}/roms/{dir}", "media_source": "batocera", "media": "{dst}/roms/{dir}",
  "source": {
    "repo": "batocera-linux/batocera.linux", "host": "github.com",
    "ref": "batocera-43.1", "commit": "155c2d8…",
    "note": "why this release, why these reads …",
    "reads": [
      {"name": "systems-table", "kind": "config",
       "paths": ["package/batocera/core/batocera-scripts/scripts/batocera-systems"],
       "bios_reader": "systems_table_bios", "bios_root": "{dst}/bios"},
      {"name": "es-systems", "kind": "config",
       "paths": ["package/batocera/emulationstation/batocera-es-system/es_systems.yml"],
       "rom_reader": "es_systems_yaml", "patterns": [ … ]},
      {"name": "configgen", "kind": "code",
       "tree_prefix": "package/batocera/core/batocera-configgen/configgen/configgen/",
       "tree_suffix": ".py",
       "patterns": [{"regex": "^(?!\\s*#).*?\\bBIOS\\s*/\\s*[\"']([\\w-]+)[\"']",
                     "dir": "{dst}/bios/{1}", "for": "bios"}]}
    ]
  },
  "rom_dirs": {"snes": {"at": "es_systems.yml:1", "label": "Super Nintendo Entertainment System",
                        "read": "es-systems"}},
  "bios_dirs": {"{dst}/bios/ps2": {"from": "source", "read": "systems-table",
                                   "at": "batocera-systems:170", "label": "ps2"},
                "{dst}/bios/switch": {"from": "source", "read": "configgen", "label": "ryujinxGenerator",
                                      "at": "…/generators/ryujinx/ryujinxGenerator.py:23"}},
  "default_bios_dir": "{dst}/bios",
  "systems": {"sony_playstation_2": {"rom_dirs": ["ps2"], "bios_dirs": ["{dst}/bios/ps2"]},
              "nintendo_snes":      {"rom_dirs": ["snes"]}}
}
```

| field | holds | written by |
|---|---|---|
| `format` | `6`. Bumped only for a change an older reader would misread. 4 separated the facts (`rom_dirs`, `bios_dirs`) from the mapping (`systems`); 5 moved everything `scan` reads into `source`; 6 made `source` a list of reads and has every scanned dir name its read | hand |
| `label` | the name the copier prints | hand |
| `based_on` | another layout whose ROM dirs, `source` and ROM mapping this one takes (`android` → `esde`); such a document states none of them | hand |
| `roms` | the ROM template; must contain `{dir}` | hand |
| `media_source` | `esde`, `batocera` or empty: which artwork tree on the NAS | hand |
| `media` | where artwork lands, the same placeholders as `roms` | hand |
| `source` | the release, and the reads (below) | hand; `scan` writes the commits, and `ref` when given `--ref` |
| `rom_dirs` | every ROM dir the reads state, keyed by the dir's own name (what a card gets), each with its `read`, `at` and `label`, and from a docs read the `quote` | scan |
| `bios_dirs` | every BIOS dir, keyed by its path, each holding the claim that established it (§4) | scan for a read's; hand for a person's |
| `default_bios_dir` | optional: the BIOS dir for a system that names none of its own, a `bios_dirs` key | hand |
| `systems` | **the mapping**, keyed by System value: `rom_dirs`, the ROM dirs its files go into, and `bios_dirs`, the BIOS dirs it reads instead of the default. Either or both | `match` |
| `note` | optional: anything a reader of the document needs | hand |

**`source`, everything about reading the platform that can change.** Nothing about it is in Python
(the owner, 2026-10-10: *"anything that can change like source tag or anythign else needs to be in
the json"*).

| field | holds |
|---|---|
| `repo`, `host` | the release's repository, `owner/name`, and where: `github.com`, `gitlab.com` or a Forgejo host |
| `ref` | the release's tag or branch. A tag stays put; a branch moves on every scan |
| `commit` | what the last scan read at `ref` |
| `note` | why the source is read this way: why this release, why these reads, why each read's pin |
| `reads` | what `scan` reads, in order: config files, then code, then docs |

Each read:

| field | holds |
|---|---|
| `name` | unique in the document, a lower-case slug; also its fixture folder |
| `kind` | `config`, `code` or `docs`, in that order through the list |
| `repo`, `host`, `ref` | only where the read is not in the release's repository or not at its ref (a docs site, a wiki, a components repo); `scan` then writes the read's `commit` |
| `paths` | files to read; one ending in `/` means every file directly in that directory |
| `trees` | directories whose subdirectories' names are the dirs |
| `tree_prefix`, `tree_suffix` | walk the repository for files under the prefix ending in the suffix; either alone, and a suffix alone walks the whole repository. An empty file is left out |
| `exclude` | a regex of paths not to read (translations, an archive) |
| `rom_reader`, `bios_reader` + `bios_root` | a reader for a config shape (§2) |
| `patterns` | `[{regex, dir, for, section?}]` (§2): `dir` built from the groups or fixed, a ROM dir's name or a BIOS dir's path under `{dst}`; `for` is `rom` or `bios` |

A read names at least one way to read it, and a reader or pattern that states nothing fails the
scan.

**Every read is at the platform's current release: what a person installs today** (the owner,
2026-10-10: *"the whole point of this is to make the library layouts correct. so it should be
based on the current release versions"*). The release is established per platform from its own
release records, and each `note` says how. GitHub's "latest release" is not the test: Batocera's is
a 2021 bootloader tag, and Onion's tag called `latest` is a beta. Where a platform ships from a
branch, the branch is the release (EmuDeck's installer checks out `main`); where it ships another
repo's build, the ref is that build (RetroDECK). Docs in the release's own repository are read at
its tag; docs elsewhere, which have no tags, at their last commit before the release, and the
`note` says which. A ref goes stale when the platform releases, and nothing checks for that yet.

The file's name is the layout's name; the document does not repeat it.

**The rules.**
- A system's ROMs go into each of its `rom_dirs`; a system with none gets no ROMs.
- Its BIOS goes into each of its `bios_dirs`. A system that names none, including one `systems`
  does not name, gets `default_bios_dir`; with no default, it gets nothing.
- ROM and BIOS are mapped apart: one BIOS dir can serve several systems (Batocera's `bios/dc` is
  named by its Dreamcast, NAOMI, Atomiswave and NAOMI 2 rows), and a system can read several.
- A system that reads its BIOS from its own dir *and* the default names both.
- A ROM dir or BIOS dir no system names is unmapped; `show --unmatched` lists them. The default
  counts as mapped.

**Templates.**
- `{dst}` is the root a person passes.
- The ROM and artwork templates add `{dir}`, the ROM dir's name.
- A BIOS dir adds `{system}`, the System value (`android`'s `{dst}/BIOS/{system}`).
- `problems_with` refuses any other placeholder, and either one where it does not belong;
  `fill` would leave it in the path literally (`ROM_PLACEHOLDERS`, `BIOS_PLACEHOLDERS`).
- `fill` substitutes without `str.format`, because upstream dir names may contain braces. It then
  normalises through `PurePosixPath`, which collapses a doubled slash.
- BIOS that lives with the ROMs, or anywhere outside the BIOS root, is a literal path: ES-DE's
  MAME systems' `{dst}/ROMs/<system>`, Onion's and spruceOS's `{dst}/Roms/NEOGEO`, RetroDECK's
  Dolphin IPL under `{dst}/saves/gc/dolphin`.

`discover-library-layout layouts` prints what every document holds now, and `show` one document's
dirs (§6).

## 4. Claims, and the mapping

Every fact about the platform's tree says how it was established, and carries the evidence for
that kind. `_check_claim` (`src/library/library_layouts/documents.py:303`) enforces it.

- **`from: source` carries a `read` and an `at`.** A config or code read stated it, at the commit
  that read records.
- **`from: docs` with a `read` carries an `at` and the `quote`.** A docs read stated it; the line
  comes too, because a documentation page changes without a release (`_check_read_named`,
  `src/library/library_layouts/documents.py:287`).
- **`from: docs` with no `read` carries `repo`, `commit`, `at` and `quote`** (`DOCS_EVIDENCE`,
  `src/library/library_layouts/documents.py:57`): transcribed by hand from documentation no read
  covers, such as ES-DE's arcade rule, which names no path.
- **`from: owner` carries a `basis`.** A person decided it, because nothing upstream states it.

A scan rewrites every claim with a `read` (`is_scanned`); only a person removes the others. Which
part of a document uses which:

- **A ROM dir** is always read, and carries its `read`, `at` and `label`. `problems_with` refuses
  one without them: they are the evidence for what the layout supports.
- **A BIOS dir** is a claim of any of the kinds. One claim per dir: the first read to state it.
- **The mapping** (`systems`) is not a claim. Upstream never names this repo's systems, so which of
  them a dir holds is a judgement, made with `match`, for ROM dirs and BIOS dirs alike. It is
  many-to-many. Each dir's own claim is the evidence, and its `label` says which of upstream's rows
  or files name it.

## 10. Decided

**A mapping is a judgement, not derived** (the owner, 2026-10-09: *"the 'joining' is a judgement
call anyway. the only thing that really needs evidence is the list of the systems that a
library-layout supports"*). Upstream never names this repo's systems, so deriving them through
platform ids or cores would only be a table of ours dressed as source. The ROM dirs carry the
evidence; `match` records the judgement.

**No tracking layer for what is unmapped** (the owner: *"there doesn't need to be another layer
that keeps track of what's unmapped because the mapping should be able to show this"*).
`show --unmatched` is that view.

**Many-to-many** (the owner: *"there are cases where my systems map one to many for a platform dir
and vice versa"*). Found in the platforms' own declarations: MinUI's and NextUI's PCE dir holds
TurboGrafx-16 and its CD; muOS runs both Neo Geo Pockets as one system, and its Arcade system runs
FinalBurn and MAME cores; ES-DE has `famicom` beside `nes` and `megacd` beside `segacd`.

**The facts apart from the mapping, and the mapping keyed by System** (format 4, the owner,
2026-10-09: *"why is this keyed by the folder name? is it actually indexed that way? is this not
copied by System enum"*). Every copy and provisioning lookup is System → dirs. The owner chose the
names: *"use dir/dirs instead of folder/folders"*.

**One package, everything that can change in the JSON, and BIOS mapped apart from ROMs** (format
5, the owner, 2026-10-10). The owner:
- *"THIS PROJECT IS AI SLOP AND HORRIBLY ARCHITECTECTED. THERE IS NO REASON TO PRESERVE ITS
  EXISTING DESIGN."*
- *"the whole library layout code should be in emulation and standalone"*
- *"anything that can change like source tag or anythign else needs to be in the json"*, and
  *"not putting something in json because you can't write commends is possibly the dumbest reason
  i can think of"*: so `records.py` is gone and each `source` carries a `note`.
- *"why are you coupling two different things -- bios and roms -- together"*; *"aren't there
  single bios that provide support for multiple systems?"*: so `match` maps BIOS dirs per System,
  apart from ROM dirs, and a scan no longer joins BIOS rows through ROM dirs.
- *"what do you think the purpose of scan is? to me it would be vendoring the source and coming up
  with the bios_folders and rom_folders"*: so `scan` saves the source and writes the dirs, never the
  mapping, and `vendor` is gone. The guard against a wrong ref is that a scan refuses to drop a
  mapped dir, not a count of lost systems or a guess at renamed ones.
- *"`new` to create a skeleton json file would be useful to so the schema is known"*.

**Every folder the platform states, read from its config, its code and its docs** (format 6, the
owner, 2026-10-10): *"the library layouts should map every folder a platform has for the systems in
the System enum"*; *"update scan to read docs then configuration file then source code"*. Asked
whether the source is the definitive list, the owner chose *"Source, plus what only docs state"*:
what runs is cited ahead of what describes it, and a folder only the docs name is still read.
Batocera's wiki is not read (*"No, source covers it"*): it is outside git with no versions, and
already drifts from the release. What the owner has BIOS for is no input (*"what i have bios for is
irrelavent"*).

**No test pins a platform's dirs or their mapping** (the owner, 2026-10-10: *"if you are doing the
dumb 'golden' concept of saving what you think is correct and then asserting against it then DO NOT
DO THAT"*). The replay tests that held each document equal to a rescan of its saved source, and the
per-platform pins of dirs and mappings, are gone. A dir is checked by reading it against its line;
the tests run the code on made-up documents.
