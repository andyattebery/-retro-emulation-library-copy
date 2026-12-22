# The layout documents

`layouts/<name>.json` holds one document per platform layout, and the file name
is the layout's name: `copy-library copy esde …` reads `esde.json`. Each document says where its
platform keeps every system's ROMs, BIOS and scraped media on a card. copy-library reads it to
copy, and scan-layouts reads it to check against the platform's source
([scanning.md](scanning.md)).

Adding a platform for copying means adding a document; no code changes. Scanning it also needs a
scanner (see [architecture.md](architecture.md#where-a-change-goes)).

## What a document holds

| field | what it is | read by | written by |
|---|---|---|---|
| `format` | The document format, `6`. Any other number is refused. | both | a person |
| `label` | The layout's name as copy-library prints it. | copy-library | a person |
| `roms` | Where a ROM folder lands: a template with `{dst}` and `{dir}`. | copy-library | a person |
| `media` | Where a ROM folder's scraped media lands: the same placeholders. | copy-library | a person |
| `media_source` | Which artwork tree on the source the media comes from: `esde`, `batocera`, or empty for none. | copy-library | a person |
| `default_bios_dir` | Where BIOS lands for a system that names no `bios_dirs`: a template with `{dst}` and `{system}`. | both | a person |
| `based_on` | Another document this one starts from (see below). | copy-library | a person |
| `systems` | The mapping: each system's ROM and BIOS folders (see below). | both | a person, or an agent following [scanning.md](scanning.md) |
| `reviewed` | The platform release the mapping was last checked against. | scan-layouts | `scan-layouts accept` only |
| `not_in_source` | Mapped folders that no platform source states, each with the reason. | scan-layouts | a person |

## Placeholders

A template is filled when copy-library runs, and the result is normalised, so a doubled `/` or a
`.` is collapsed.

| placeholder | becomes | used in |
|---|---|---|
| `{dst}` | the destination given to `copy`, such as `/Volumes/SDCARD` | every template |
| `{dir}` | one of the system's `rom_dirs` | `roms`, `media` |
| `{system}` | the system's name, such as `sony_playstation` | `default_bios_dir`, `bios_dirs` |

A template with any other `{…}` is refused, since it would otherwise land in the path literally.

Copying to an Android device over adb fills `{dst}` per kind. ROMs and BIOS get the SD card's root,
or internal storage's when there is no card. ES-DE's media gets the root of the storage `esde_dir`
names in `config/android.yaml`. In each case the destination folder is added under the root (see
the spec's "An Android device").

## The mapping: `systems`

`systems` is keyed by system name (`copy-library systems` lists them all). Each entry has either
or both of these:
- `rom_dirs`: folder names, each filled into `roms` as `{dir}`;
- `bios_dirs`: BIOS folders, written as full templates.

From `esde.json`:

```json
"roms": "{dst}/ROMs/{dir}",
"media": "{dst}/ES-DE/downloaded_media/{dir}",
"media_source": "esde",
"default_bios_dir": "{dst}/BIOS",
"systems": {
  "nintendo_snes": {"rom_dirs": ["snes"]},
  "snk_neo_geo": {"rom_dirs": ["neogeo"], "bios_dirs": ["{dst}/ROMs/neogeo"]}
}
```

Copying `nintendo_snes` into `/Volumes/SDCARD` therefore puts:
- its ROMs in `/Volumes/SDCARD/ROMs/snes`;
- its BIOS in `/Volumes/SDCARD/BIOS`, since it names no `bios_dirs` and the default applies;
- its scraped media in `/Volumes/SDCARD/ES-DE/downloaded_media/snes`, from the `snes` folder of
  the source's ES-DE artwork tree.

`snk_neo_geo` names its own BIOS folder, its ROM folder, because MAME reads Neo Geo BIOS from
there.

The rules copy-library follows:
- **A system with no entry is not copied.** It is listed under "not in this layout".
- **BIOS is copied to every folder a system names**, or to `default_bios_dir` when it names none.
  With neither, there is no BIOS for it on this layout. MinUI has no default, because its
  `Bios/<TAG>` folders exist only for the systems it runs.
- **A system with several `rom_dirs` is copied into each**, and one folder can take several
  systems. A copy never deletes, so they don't overwrite each other.
- **Media is copied only when `media_source` is set**, one media folder per ROM folder. It is
  taken from the folder of the same name in that artwork tree.

Folder names are the platform's own, exactly as its source writes them, so `rom_dirs` can hold
spaces and tags. From `minui.json`:

```json
"nintendo_snes": {"rom_dirs": ["Super Nintendo Entertainment System (SFC)"],
                  "bios_dirs": ["{dst}/Bios/SFC"]}
```

Which of a platform's folders is which system is a judgement. A person makes it, or an agent
following [scanning.md](scanning.md), which says when to ask the owner instead.

## `based_on`

A document can start from another one:
- It takes the base's fields and each system's `rom_dirs`.
- It does not take the base's BIOS folders (`default_bios_dir` and each system's `bios_dirs`),
  because those describe the base's tree.
- Its own fields override the base's.
- It goes one level only: a base can't itself be `based_on` another.

`android.json` is ES-DE's layout with BIOS staged per system:

```json
{"based_on": "esde", "label": "Android", "default_bios_dir": "{dst}/BIOS/{system}", "format": 6}
```

So `sony_playstation`'s BIOS goes to `/Volumes/SDCARD/BIOS/sony_playstation`, while its ROMs and
media go exactly where ES-DE puts them.

**Why Android stages BIOS per system** (the owner's reasoning):
- Most Android emulators cannot read this tree. Only an app with all-files access can open it by
  path (`shared_access`), and most have none.
- So each emulator's BIOS has to be copied out of the tree into that emulator's own directory.
- Staged per system, an app that wants 4 MB of PS1 BIOS does not receive all 137 MB.

No other destination needs this: the rest read their BIOS directory directly.

Getting the files from the tree to each emulator is the job of reap, the owner's tool that sets up
the emulators on an Android device (designed, not built yet). It finds a system's files by this
folder's name, `BIOS/<system>/`, so a change to `default_bios_dir` here needs one in reap.

## `reviewed` and `not_in_source`

These are the fields scan-layouts adds. From `esde.json`:

```json
"reviewed": {"release": "v3.5.0",
             "commits": {"es-de/emulationstation-de": "50e4b600ae533d772bae3ff880d11a09b05dbe84"}},
"not_in_source": {
  "{dst}/BIOS": "ES-DE does not manage BIOS at all -- the emulators do. …",
  "{dst}/GC": "hand-written in emulation/frontends.py … before 2026-09-21 …",
  "{dst}/ROMs/fbneo": "Transcribed by hand from es-de/emulationstation-de USERGUIDE.md:1570 …"
}
```

- **`reviewed`** names the release, and gives a full commit hash for each repository the
  platform's folders are read from. muOS and RetroDECK read two repositories each, so they have
  two. `scan-layouts scan` compares this release with the newest, and only `scan-layouts accept`
  changes it.
- **`not_in_source`** explains each mapped folder no source states: a convention of the owner's,
  or a folder only another repository's docs name. A scan reports these folders as not from
  source rather than as broken. Each key must be a folder the mapping uses, and each reason must
  say why. An entry needs the owner's say-so.

A platform scan-layouts has never reviewed has no `reviewed`. `scan-layouts accept` records its
first one, once the mapping has been checked by hand.

## What is checked when a document loads

copy-library checks the fields it reads, and reports every problem a document has, not only the
first. It refuses:
- invalid JSON, or a `format` other than 6;
- a field of the wrong type;
- a `roms` template without `{dir}`, or any template with an unknown placeholder;
- a `media_source` other than `esde`, `batocera` or empty, or one set without a `media` template;
- a system name it doesn't know, or an entry with neither `rom_dirs` nor `bios_dirs`;
- a ROM folder name that is empty, absolute or contains `..`;
- a `based_on` naming a document that is itself `based_on` another.

A `based_on` base is checked against its own file first, so its problems name the base.

scan-layouts also checks its own two fields:
- `reviewed` must have exactly `release` and `commits`, with a full commit hash for each
  repository;
- every key in `not_in_source` must be a folder the mapping uses, with a reason.

copy-library ignores both fields, so a slip in them never blocks a copy.

## How a document is written

The documents are kept in one format: `json.dumps(document, indent=2, sort_keys=True)` plus a
newline. `scan-layouts accept` writes in that format, so its diff is the `reviewed` block alone.
Edit a document by hand in the same shape: two-space indents, keys sorted, and non-ASCII
characters as escapes (`Pokémon` is stored as `Pokémon`). Otherwise the next `accept`
rewrites those lines as well.
