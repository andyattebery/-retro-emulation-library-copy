# retro-emulation-library-copy

`copy-library` copies BIOS files, ROMs and scraped media from the computer that holds them onto a
card or a handheld, in the folder layout the target platform expects: ES-DE (on a desktop or on
Android), Batocera, ROCKNIX, MinUI, Onion, EmuDeck and others. `copy-library copy --help` lists
every layout.

It only adds and updates files. Files already on the destination at the same size are skipped, so
running it again is cheap and finishes an interrupted copy. It never deletes anything, except the
files macOS leaves behind, and only when you ask `clean` to.

## Setup

- **[uv](https://docs.astral.sh/uv/)**: it runs the tool and its tests.
- **rsync 3.1 or later** on the computer that runs the copy: on a Mac, `brew install rsync`, ahead
  of `/usr/bin` on PATH. macOS's own `/usr/bin/rsync` is openrsync, which copy-library refuses by
  name. A machine copied to or from over ssh needs some rsync too, of any version.
- **`config/source_config.yaml`** says where your BIOS, ROMs and artwork are. The one checked in
  describes the author's NAS, so edit it to describe yours (see [Configuration](#configuration)).
- **For an Android device over adb:** `adb` on this computer (`brew install
  android-platform-tools`), and USB debugging on in the device's developer options. The device
  needs Android 7 or later.
- **Optional:** run `uv tool install --editable .` from the checkout to put `copy-library` on PATH,
  so it runs from any directory. It still reads its config from the checkout. Without it, run
  `uv run copy-library` inside the checkout.

## Where your files are

The simplest setup needs no ssh at all: run copy-library on the computer that holds your files,
with the card mounted on it. Each other case adds one setting:

| your files are on | the destination is | say so with |
|---|---|---|
| this computer | a card mounted here | nothing: leave `source_host` out of the config |
| this computer | a handheld on the network | `--device <host>` |
| another computer (a NAS) | a card mounted here | `source_host: <host>` in the config |
| another computer (a NAS) | a handheld on the network | both; rsync then runs on the NAS |
| either | an Android device (USB or wireless) | `--adb`; files pass through this computer |

Reaching another machine is ordinary ssh with that machine's login. You are asked for each
machine's password once per run, however many folders are copied. An ssh key removes the
question, and with agent forwarding, a key on this computer also works for the NAS-to-handheld
hop. Neither is required.

## Using it

The usual path to a card (inside the checkout, without the optional install, start each command
with `uv run`):

```sh
copy-library check                                              # is every source folder there, and holding files?
copy-library presets                                            # what each preset holds
copy-library sizes 256gb --layout esde --destination /Volumes/SDCARD   # will it fit?
copy-library copy esde /Volumes/SDCARD 256gb --dry-run          # the plan: what goes where, and what is left out
copy-library copy esde /Volumes/SDCARD 256gb                    # copy it
copy-library leftovers esde /Volumes/SDCARD 256gb               # after changing preset or variant: what is still there
copy-library clean /Volumes/SDCARD --yes --eject                # remove what macOS left, then eject
```

A **selector** says what to copy: `all` (every system), a preset (`copy-library presets` lists
them), one system's name (`copy-library systems` lists them), or several names separated by commas,
such as `nintendo_snes,sega_saturn`. `3`, `level_3` and `LEVEL-3` all
mean the preset `level-3`.

`copy-library <command> --help` lists each command's arguments.

### copy

```sh
copy-library copy <layout> <destination> <selector>
```

Before it copies anything, it checks:
- that rsync is installed, and new enough on the machine where it runs;
- that the destination exists (the card is mounted, or the folder exists on the `--device`);
- that the selection fits. It measures the sources to work this out. `--force` copies anyway.

It prints the plan's header: what is being copied, from where, into which layout, and what is
left out and why. A source folder that is not there is listed as skipped, and is not a failure.
Then it prints one line per transfer (`[n/m] phase system -> folder`) with rsync's progress, and a
summary: how many transfers were copied, what was left out, and any rsync that failed. If one
failed, the exit status is 1. Ctrl-C stops the copy: finished files stay, and the same command
goes on from there. A copy to a mounted card ends by suggesting the `clean` command to
run next.

| option | does |
|---|---|
| `--device HOST` | the destination is on this machine, reached over ssh |
| `--dry-run` | show the plan, with each system's transfers, and contact nothing |
| `--rsync-dry-run` | run rsync with its own `--dry-run`: connect, and list the files that would move |
| `--only bios\|roms\|media` | copy only this kind of file; repeat to select several |
| `--rom-variant SYSTEM=VARIANT` | take one system's ROMs from another variant (see [Configuration](#configuration)) |
| `--verbose` | print each exact rsync command, and rsync's file list |
| `--force` | copy even when the selection does not fit |
| `--esde-dir internal\|sd` | with `--adb`: the storage ES-DE's folder is on, for this run |
| `--keep-free-gb STORAGE=GB` | with `--adb`: how much to leave free on `internal` or `sd`, for this run; repeat for both |
| `--json` | with `--adb --rsync-dry-run`: print what a copy would do as JSON, for another program ([docs/report.md](docs/report.md)) |

```sh
# A handheld on the network instead of a card:
copy-library copy rocknix /storage/roms 3 --device root@handheld.local

# Every system's BIOS, and nothing else:
copy-library copy esde /Volumes/SDCARD all --only bios
```

**Use `android` for a card going into an Android device.** It is the `esde` layout in every respect
but one: each system's BIOS goes into `BIOS/<system>/`, not ES-DE's shared folders. ROMs and
scraped media go to the same places, so switching between the two does not copy them again.

### An Android device over adb

```sh
copy-library sizes 256gb --layout android --destination / --adb   # will it fit?
copy-library copy android / 256gb --adb --rsync-dry-run           # what would be sent where
copy-library copy android / 256gb --adb
```

With `--adb` the copy goes straight onto the device that adb sees, over USB or wireless debugging,
without taking the card out. The first time, accept the USB debugging prompt on the device. With
several devices connected, set `ANDROID_SERIAL` to choose one, as for adb itself.

- **ROMs and BIOS go on the SD card**, or on internal storage if the device has none.
- **ES-DE's scraped media goes into ES-DE's own folder**, on the storage `config/android.yaml`
  names. That is internal storage unless you moved it. If not all of the media fits, after the
  space the config keeps free, none of it is copied, and the run says so. ROMs and BIOS are
  copied either way.
- **The destination is a folder on each storage**, relative to its root: `/` for the roots
  themselves. It must already exist on each storage the copy writes to.
- **In ES-DE, set the ROM directory to the card's `ROMs` folder** (`/storage/<card>/ROMs`).
  ES-DE reads all its ROMs from that one folder, so systems are never split between the two
  storages.

`--dry-run` asks the device nothing, so it shows the storages as `<sd>` and `<internal>`.
`--rsync-dry-run` asks it, and lists every file that would be sent. `leftovers <layout> /
<selector> --adb` works the same way. A card that has been in a Mac can bring macOS's files with it:
`copy-library clean / --adb` lists them on the device, and `--yes` removes them.

### sizes

```sh
copy-library sizes <selector> [--layout L] [--destination PATH [--device HOST]]
```

This prints a table of what the selection takes on the source machine: one row per system that has
something to copy, with its ROM variant and its ROM and BIOS sizes, then a total. With `--layout`, it counts what that
layout receives, media included. With `--destination` as well, it says whether the selection fits.
Source folders that are not there are listed.

### presets

This lists each preset: its description, how many systems it holds, and which ROM variants it
chooses.

### leftovers

```sh
copy-library leftovers <layout> <destination> <selector> [--device HOST]
```

A copy never deletes, so after you change the preset or a variant, the old files stay on the card.
This command lists the layout's ROM folders that the selection no longer fills, and the files in
filled folders that their source does not have. It removes nothing.

### check

This lists every source folder `source_config.yaml` names, with how many files a copy would send,
or `MISSING` or `EMPTY`. It exits 1 if any folder is missing or empty. Run it after editing the
config: a copy lists a missing folder as skipped and copies nothing from an empty one, so a
mistyped folder name otherwise shows up only as a system that never arrives.

### clean

```sh
copy-library clean <directory> [--yes] [--eject | --adb]
```

This lists every file and folder that macOS leaves on a card (`.DS_Store`, `._*`,
`.Spotlight-V100` and the like), with their sizes. It removes them only with `--yes`, and with
`--eject` it ejects the card once it is clean. Nothing else is touched.

With `--adb` it cleans the Android device adb sees instead: `/` for all of both storages, or a
folder on them. The `Android` folders, which hold the apps' own files, are left alone.

### systems

This lists every system name. With `--variants`, it also shows each system's ROM variants from
`source_config.yaml`, marking the default.

## Configuration

Three files in `config/` are yours to edit. Each is checked whole when it loads, and a mistake is a
message naming the file and the key.

### `config/source_config.yaml`: where the files are

```yaml
source_host: nas                                  # leave out when the files are on this computer
source_bios_dir: /srv/games/bios
source_roms_dir: /srv/games/roms/curated          # the default root
source_roms_roots:
  complete: /srv/games/roms/complete              # any other roots, named
source_esde_artwork_dir: /srv/games/artwork/es-de/downloaded_media
source_batocera_artwork_dir: /srv/games/artwork/batocera/roms

bios_subdirs:                                     # system: its folder under source_bios_dir
  sony_playstation: "Sony - PlayStation"

roms_subdirs:
  atari_lynx: "Atari - Lynx"                      # one folder under the default root
  sega_saturn:                                    # or several, one of them the default
    default: best
    variants:
      best:     "Sega - Saturn (Best Set)"
      minimal:  "Sega - Saturn (Minimal)"
      complete: {root: complete, dir: "Sega - Saturn"}
```

A system with no entry has nothing of that kind to copy, and is listed as skipped. A system's ROMs
come from the variant chosen by `--rom-variant`, else by the preset, else from its `default:`.

### `config/system_presets.yaml`: named sets of systems

```yaml
system_presets:
  level-1:
    description: Essential 2D consoles, handhelds and arcade
    systems: [nintendo_nes, nintendo_snes]
  level-2:
    extends: level-1
    systems: [sony_playstation]
  128gb:
    extends: level-2
    rom_variants:
      sony_playstation: minimal
```

`extends:` takes another preset's systems first, then adds this preset's own. `rom_variants:`
chooses a variant per system, and the preset's own choices override those it extends. The levels
are cumulative pack levels, not card sizes. The card-size presets each take the largest set that
fits a card of that size, so check one against your own library with
`copy-library sizes <preset> --layout <layout>`.

### `config/android.yaml`: an Android device's storages

Read only by copies with `--adb`. `--esde-dir` and `--keep-free-gb` say either for one run:

```yaml
esde_dir: internal          # the storage holding ES-DE's own folder: internal or sd
keep_free_gb:               # space a copy leaves free on each storage, in GB
  internal: 10
  sd: 1
```

### `layouts/`: the platforms

There is one JSON document per platform, saying where it keeps each system's ROMs, BIOS and
artwork. Adding a platform means adding a document. [docs/layouts.md](docs/layouts.md) describes
them field by field, and `scan-layouts` keeps them current (below).

## Keeping the layouts current

Platforms move folders between releases: between batocera-41 and 43.1, Batocera renamed its Sega
CD folder from `segacd` to `megacd`. `scan-layouts` checks each layout against its platform's
newest release:

```sh
scan-layouts releases          # which platforms have released since their layout was reviewed
scan-layouts scan batocera     # what changed in its folders, and whether the mapping still holds
scan-layouts accept batocera   # record the release as reviewed, once the mapping is right
scan-layouts folders batocera  # every folder it has, and the systems mapped to each
```

It reads the platforms' source from GitHub and GitLab, only the files it needs, and keeps them in
`var/sources/`. GitHub allows 60 requests an hour; set `GITHUB_TOKEN` if a run uses them up.
Deciding which new folder is which system is a judgement, and
[docs/scanning.md](docs/scanning.md) says how to make it, and when to leave it to the owner.

If you installed copy-library with `uv tool install` before `scan-layouts` existed, install it
again to put the new command on PATH. `uv run scan-layouts` works inside the checkout either way.

## Changing copy-library

[docs/spec.md](docs/spec.md) says what copy-library does and why, and
[docs/architecture.md](docs/architecture.md) says how the code is arranged. The tests run with
`uv run pytest`, and need no device and no network.
