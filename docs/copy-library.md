# Filling a card: the `copy-library` guide

For the owner of a NAS full of ROMs and a card that needs some of them. Every command below is
the tool's grammar as of 2026-09-21; where output is shown it was captured that day against
`nas-01`.

## 1. What the tool does, and does not do

It copies three kinds of file — BIOS, ROMs and scraped media — from the trees `source_config.yaml`
names into the folders of one library layout. It is rsync with two tables in front of it: one
saying where a system's files come from, one saying what that platform calls the folder they go
into.

It **does not** touch a device over adb, install anything, or configure an emulator. That is
`provision-handheld` (retro-emulation-scripts, `docs/read-first/provisioning.md`). The two share a vocabulary — the `System` enum and
`config/system_presets.yaml` — so a card filled at `level-3` and a handheld provisioned at
`level-3` agree about which systems exist. That sharing is the point: if they drifted you would
get ROM folders with no emulator, or emulators with nothing to run.

Three things worth knowing before the first run:

- **`--dry-run` shows you the run without doing it.** Without it, every invocation that names a
  destination directory really copies. There is a second preview too — see §3.
- **The line you are shown is the line that runs.** It is the actual argv, shell-quoted, so you
  can paste it into a shell and get exactly that transfer. It was hand-built text naming four
  flags while six were passed until 2026-09-21; a test now parses the printed line back to the
  executed list, so the two cannot come apart again.
- **Re-running is cheap and safe.** `--size-only` means a file already there at the right size is
  not re-sent, so a second run over a filled card costs a directory scan.

## 2. The one-time order on a fresh card

```sh
uv run copy-library check                              # 1. is the source still where it says?
uv run copy-library sizes 256gb                        # 2. will it fit?
uv run copy-library esde /Volumes/CARD 256gb --dry-run # 3. what would it do?
uv run copy-library esde /Volumes/CARD 256gb           # 4. fill it
uv run copy-library clean /Volumes/CARD                # 5. before ejecting, after Finder has been in
```

Step 1 matters more than it looks — see §5. Step 2 counts ROMs only, so artwork comes on top
if you are not restricting the phases. Step 5 lists and deletes nothing until you add
`--yes`.

## 3. The grammar

```
uv run copy-library <layout> [<destination_dir>] [<selector>] [--only ...] [--rom-variant ...]
```

Three positional slots, and the first one does double duty: as well as the library layouts
it accepts words that are actions rather than layouts.

| layout | what it does |
|---|---|
| `systems` | print every `System` value, one per line. Takes nothing else. |
| `check` | verify every directory `source_config.yaml` names still exists and holds files |
| `sizes` | `du` the ROM directories a selector resolves to, over ssh |
| `clean` | remove what macOS left on the card at `<destination_dir>` — see §7 |
| one of the library layouts below | copy into `<destination_dir>` |

**The selector** is a preset from `config/system_presets.yaml` (`level-3`, or `3` for short),
`all` for every system, or a single system value (`nintendo_snes`). **Omitting it copies
nothing** — the systems list defaults to empty and all three phases iterate it, so a run with no
selector is a no-op that looks like a success.

For `sizes`, the `destination_dir` slot doubles as the selector, so `copy-library sizes 256gb`
works with no third argument.

### The library layouts

Each is a document under `discovered/library_layouts/`, read from its platform's own repository —
§9 says how.

| layout | ROMs | BIOS | media |
|---|---|---|---|
| `esde` | `<dst>/ROMs/<dir>` | `<dst>/BIOS`; GameCube `<dst>/GC`; arcade, Neo Geo and the systems MAME runs **with the ROMs** in their own `ROMs/<dir>` | ES-DE tree |
| `android` | `<dst>/ROMs/<dir>` | `<dst>/BIOS/<system>` | ES-DE tree |
| `retrodeck` | `<dst>/roms/<dir>` | `<dst>/bios`, and per emulator under it (`dc`, `cemu`, `pico-8`, `switch`, `Vita3K`, `rpcs3`, `citra`, `PPSSPP`, …); arcade and Neo Geo also with the ROMs; GameCube's IPL in `saves/gc/dolphin` | ES-DE tree |
| `batocera`, `knulli` | `<dst>/roms/<dir>` | `<dst>/bios`, and per system or emulator under it (`GC`, `dc`, `neocd`, `ps2`, `psvita`, `cemu`, `switch`, `pico-8`) | Batocera tree, beside the ROMs |
| `emudeck` | `<dst>/Emulation/roms/<dir>` | `<dst>/Emulation/bios`, and per emulator under it (`dc`, `kronos`, `neocd`, `PPSSPP`, 3DS keys, and Switch into each of `yuzu`, `eden`, `citron`, `suyu`, `ryujinx`); arcade in **all three** of `Emulation/roms/arcade`, `Emulation/bios/mame` and the root; Wii U keys in `Emulation/roms/wiiu` | none |
| `rocknix` | `<dst>/<dir>` | `<dst>/bios`, and per emulator under it (PS2 in `pcsx2/bios`, `aethersx2/bios` **and** `armsx2`; `cemu`, `dc`, `gba`, `vita3k`, `xemu/bios`) | none |
| `onion` | `<dst>/Roms/<dir>` | `<dst>/BIOS`, Neo Geo CD in `BIOS/neocd`, Neo Geo in **both** `BIOS` and `Roms/NEOGEO` | none |
| `spruce` | `<dst>/Roms/<dir>` | `<dst>/BIOS`, Dreamcast and NAOMI in `BIOS/dc`, DS in `BIOS/nds`, Neo Geo **with the ROMs** in `Roms/NEOGEO` | none |
| `minui`, `nextui` | `<dst>/Roms/<dir>` | `<dst>/Bios/<tag>`, per Roms folder's tag; NextUI's FinalBurn Neo and Neo Geo also with the ROMs (`neogeo.zip`) | none |
| `muos` | `<dst>/ROMS/<dir>`, `<dir>` one of the system's aliases (`snes`) | `<dst>/MUOS/bios`, Dreamcast and NAOMI in `bios/dc`, PSP in `bios/PPSSPP`, PICO-8 in `bios/pico8` and `bios/pico-8` | none |

**A system's BIOS can go to more than one directory, and not always under the BIOS folder.**
ROCKNIX reads PlayStation 2's from all three of its emulators' folders; Onion wants Neo Geo's in
`BIOS` *and* in the Neo Geo ROM folder; spruceOS wants Neo Geo's in the ROM folder and nowhere else,
and ES-DE wants its arcade systems' the same way. Each is copied to every directory named, which is
why the BIOS column is a list and not a path — one path per system could not say what these
projects say.

Every layout but Android says where BIOS goes and is cited for it, read from the platform's own
config, code or documentation (§9); Android's entry is this repo's own.

**Use `android` for a card going into an Android device.** It is the `esde` layout in every
respect but one: BIOS goes to `BIOS/<system>/` instead of a single shared `BIOS/`. That is
deliberate and only safe there. Every other platform reads its BIOS folder directly, so
subdividing it would hide every file from them; on Android nothing reads that folder at all —
`provision-handheld` copies out of it into each emulator's own directory — so organising it by
system means an app receives its own systems' BIOS rather than the whole tree.

`emudeck`'s GameCube BIOS is the one path that is not under `<dst>`: it is a literal
`$HOME/.var/app/org.DolphinEmu.dolphin-emu/data/dolphin-emu/GC`, which this repo does not expand.
It is recorded as it has always behaved, and it looks like a latent bug.

### `--only` — the three phases

Copying runs `bios`, then `roms`, then `media`, in that order. `--only` restricts it and repeats
to select several:

```sh
uv run copy-library android /Volumes/CARD all --only bios       # BIOS for everything, quickly
uv run copy-library esde /Volumes/CARD 256gb --only bios --only roms
```

`all --only bios` is the useful one: BIOS is a few hundred megabytes where the ROM sets are not,
so staging the lot costs one quick pass. Systems with no BIOS source are skipped silently;
systems with no *ROM* source say so.

Artwork is a large share of every level, so `--only bios --only roms` is how you decline it. Note the repetition: `--only` takes one phase per flag, and
`--only bios,roms` is rejected.

### `--rom-variant` — one system from a different set

Where `source_config.yaml` offers a system more than one directory, a preset chooses between them
and this overrides the preset for one run:

```sh
uv run copy-library esde /Volumes/CARD level-4 --rom-variant nintendo_gamecube=minimal
```

Precedence is **flag > preset > the `default:` in `source_config.yaml`**. Anything not at its
default prints a line naming the variant and where the choice came from, beside the rsync line
that shows the directory:

```
nintendo_gamecube: `minimal` set (--rom-variant)
rsync -avP --mkpath --size-only "nas-01:/mnt/.../Nintendo - GameCube (Minimal)/" "/CARD/ROMs/gc"
```

A variant the system does not offer is refused by name, listing what it does offer.

### `--dry-run` and `--rsync-dry-run` — two different previews

```sh
uv run copy-library esde /Volumes/CARD 256gb --dry-run        # which directories, offline
uv run copy-library esde /Volumes/CARD 256gb --rsync-dry-run  # which files, from the NAS
```

`--dry-run` prints each command and runs nothing. It needs no network and answers *which
directories would this touch* — the useful question while folder names are changing.

`--rsync-dry-run` puts rsync's own `--dry-run` into the real invocation, so rsync connects and
reports every file that would transfer and how many bytes. Slower, needs the NAS, and the honest
answer to *is my card actually up to date*.

They are a contradiction rather than a combination, so giving both is refused by name.

## 4. The presets

`config/system_presets.yaml`, shared with `provision-handheld`. These ship:

| preset | |
|---|---|
| `level-1` | Essential 2D consoles, handhelds and arcade |
| `level-2` | Level 1 plus the PlayStation |
| `level-3` | Level 2 plus the fifth/sixth-generation 3D systems |
| `level-4` | Level 3 plus GameCube, Wii and PlayStation 2 |
| `level-5` | Everything, including systems that need a powerful device |
| `128gb` | Fits a 128 GB card |
| `256gb` | Fits a 256 GB card |
| `512gb` | Fits a 512 GB card |

**The levels are pack levels, not card sizes, and they do not line up.**

The three card presets are the largest set that fits, which needs dropping systems as well as
choosing smaller variants. `128gb` gives up Neo Geo CD and PSP: neither has a smaller set and
either alone overruns the card.

`copy-library sizes <preset>` measures a preset against the NAS.

## 5. `check`, and why it counts files

```sh
uv run copy-library check
```

One ssh round trip over every directory `source_config.yaml` names — BIOS, every ROM variant
including ones no preset has selected, and both artwork roots — reporting the file count behind
each and listing anything missing or empty.

```
  bios arcade_finalburnneo                        <n> files
  bios microsoft_xbox                             <n> files
  ...
<n> of <m> directories hold files.
```

It counts rather than testing existence because **both failure modes here are silent**: rsync
reports a missing source per system and carries on, and an empty source directory copies nothing
*successfully*. On 2026-09-21 nine directories on this NAS existed and were empty — Xbox, Xbox 360
and PS3 under `Curated`, and GameCube, Switch, Wii, Wii U, Dreamcast and PlayStation under
`Complete`. An existence check passes all nine.

The same enumeration found three entries pointing at nothing: `CBS - Colecovision`, whose real
directory carries an invisible U+202D after the dash so Colecovision had never once copied, and
`Commodore - 64` and `Nintendo - Famicom Disk System`, which live under `Complete` rather than
`Curated`. Run `check` after editing `source_config.yaml`.

## 6. What `source_config.yaml` can say

The owner's file, at the repo root. It describes one person's NAS and contains no decision about
what a card should get — that is `system_presets.yaml`.

```yaml
source_roms_dir: "/mnt/storage/Games/ROMs/Curated"   # the default root
source_roms_roots:
  complete: "/mnt/storage/Games/ROMs/Complete"       # any others, named

roms_subdirs:
  atari_lynx: "Atari - Lynx"                         # one directory, the short form
  sega_saturn:
    default: best
    variants:
      best:     "Sega - Saturn (Retro ROMs Best Set)"
      minimal:  "Sega - Saturn (Minimal)"
      complete: {root: complete, dir: "Sega - Saturn"}
```

`default:` is what a selector that names no variant takes — `all`, a bare system name, or a preset
silent about that system. It is written out rather than inferred from position, so reordering the
file cannot quietly change what a card receives.

BIOS has no variants: every system has at most one BIOS directory *on the NAS*, so
`bios_subdirs:` values stay plain strings. How many directories a card receives it in is the
library layout's business, and several of them ask for more than one.

**Remote or local is decided by a colon.** If `destination_dir` contains one, the destination is
treated as the remote end and sources are read locally; otherwise sources are prefixed with
`remote_hostname`. There is no flag. This is also why a preset name may not contain a colon.

## 7. `clean` — the files macOS leaves on a card

```sh
uv run copy-library clean /Volumes/CARD          # list what it would remove
uv run copy-library clean /Volumes/CARD --yes    # remove it
```

Finder writes these every time a card is mounted to copy onto, and excluding them on copy does
not help with the ones already there. It removes exactly what the copier excludes and `check`
ignores — one list, so copying and cleaning cannot disagree about what an Apple dropping is:

| | |
|---|---|
| files, anywhere | `._*` (AppleDouble companions), `.DS_Store`, `.apdisk` |
| directories, usually at the root | `.Spotlight-V100`, `.fseventsd`, `.Trashes`, `._.Trashes`, `.TemporaryItems`, `__MACOSX` |

`.Spotlight-V100` is the one that takes real space — it is the search index of a card you have
browsed in Finder, and it can run to hundreds of megabytes. A matched directory goes whole.

`systeminfo.txt` is **not** on that list. The copier skips it and `check` does not count it,
because it is a platform's own metadata — but it is somebody's file, not Apple's, so `clean`
never deletes it.

Without `--yes` it prints what it found, grouped by pattern with sizes, then every path, and
stops. That listing is the dry run; there is no separate flag for it.

It refuses a path containing a colon, a path that is not a directory, and the filesystem root.
Cleaning is local-only on purpose: it deletes, and a delete walk over ssh is the one place a
mistyped path is expensive.

## 8. When something is wrong

**"No source ROMS for `<system>`."** — `source_config.yaml` has no `roms_subdirs` entry for it.
A system has none when the NAS holds nothing for it.

**"No destination directory for `<system>` on `<layout>`."** — the layout maps no ROM dir to that
system. Every ROM dir of every layout was read on 2026-10-09 and mapped where it holds a system
this repo models, so what is left is a system the platform declares no dir for: ROCKNIX has no
Super Game Boy, Onion no N64, Dreamcast or PSP.

**A run printed nothing.** You omitted the selector. It copies nothing and exits 0.

**A whole directory failed to transfer.** Run `check`. A renamed or emptied source is the usual
cause and neither announces itself.

**You want to see what a run would do.** `--dry-run` prints each command and copies nothing;
`--rsync-dry-run` asks rsync itself, so it connects and lists the files that would move.

## 9. Where the tables come from

`copy-library`'s two halves are both derived rather than typed:

- **Sources** — `source_config.yaml`, hand-written by the owner, verified by `check`.
- **Library layouts** — `discovered/library_layouts/<name>.json`, one per layout, read from its
  platform's own repository by `discover-library-layout scan` in retro-emulation-scripts, which was
  not moved. Each ROM dir carries the file and
  line it was read from, and the document the commit it was read at. Which of this repo's systems
  a dir holds is a judgement, recorded in the document's `systems`. One dir can hold several systems (MinUI's `TurboGrafx-16 (PCE)` takes TurboGrafx-16
  and its CD), and a system mapped to several dirs is copied into each.
- **Where BIOS goes** — the same documents. Each BIOS dir is listed once, with the claim that
  established it. A system mapped to BIOS dirs, apart from its ROM dirs, gets those;
  every other system gets the layout's default dir, and MinUI and NextUI, which have none, give a
  system nothing unless it is mapped to one.
  - `from: source` — read by `scan` from the platform's own config files or code at its release:
    a BIOS table (Batocera's `batocera-systems`), the folders it ships, or the launcher that
    points an emulator at a folder (Batocera's configgen, ROCKNIX's start scripts, EmuDeck's
    emulator installers, RetroDECK's component scripts).
  - `from: docs` — read by `scan` from the platform's documentation at its release, with the
    sentence it was read from, because a documentation page is edited without a release note: a
    folder only the docs name, such as Onion's `BIOS/neocd` or NextUI's Neo Geo BIOS with the ROMs.
    A few were transcribed by hand from documentation no read covers, carrying the repository,
    commit, page and sentence.
  - `from: owner` — nobody upstream states it, so a person did, with the reason. EmuDeck's
    GameCube BIOS in Dolphin's own data directory is one. Android's per-system staging is the only
    default that is purely this repo's. ES-DE does not manage BIOS at all — the emulators do —
    so `BIOS/` beside `ROMs/` is this repo's staging convention, not an ES-DE fact.

The second half was hand-written tables until 2026-09-21, three of them aliases of another
layout's. Reading them from upstream found ROCKNIX spelling folders differently — ROMs copied
where ROCKNIX never looks — Onion claiming systems a Miyoo Mini has no folder for, Batocera
calling Sega CD `megacd` where this repo said `segacd`, and EmuDeck calling GameCube `gc` rather
than `gamecube`. Reading each platform's code and docs as well (2026-10-11) found whole classes of
folders the config alone never names: Switch, Wii U and PS3 keys and firmware, MinUI's and
NextUI's `Bios/<tag>` for paks whose skeleton ships no folder, Onion's expert systems, and Onion's
PlayStation in `PS`, not `PSX`. A negative established by looking in one place is not a negative.

`docs/library-layouts.md` is the store's own doc.
