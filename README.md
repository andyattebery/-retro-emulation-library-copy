# retro-emulation-library-copy

`copy-library` copies BIOS, ROMs and scraped media from the computer that holds them onto a card
or a handheld, in the library layout the target platform expects: ES-DE (including on Android)
and eleven layouts for handheld OSes and SteamOS suites.

## Setup

- **[uv](https://docs.astral.sh/uv/)**: it runs the tool and its tests.
- **rsync 3.1 or later** on the computer that runs the copy: `brew install rsync` on a Mac, ahead
  of `/usr/bin` on PATH. macOS's own `/usr/bin/rsync` is openrsync, which copy-library refuses by
  name. A machine copied to or from over ssh needs some rsync too, any version.
- **`config/source_config.yaml`** says where your BIOS, ROMs and artwork are.
- **Optional:** `uv tool install --editable .` from the checkout puts `copy-library` on PATH, so
  it runs from any directory. Otherwise, run `uv run copy-library` inside the checkout.

## Where your files are

The simplest setup needs no ssh at all: run copy-library on the computer that holds your files,
with the card mounted on it. Each of the other cases adds one setting:

| your files are on | the destination is | say so with |
|---|---|---|
| this computer | a card mounted here | nothing: leave `source_host` out of the config |
| this computer | a handheld on the network | `--device <host>` |
| another computer (a NAS) | a card mounted here | `source_host: <host>` in the config |
| another computer (a NAS) | a handheld on the network | both; rsync then runs on the NAS |

Reaching another machine is ordinary ssh with its login. You'll be asked for each machine's
password once per run, however many folders are copied. An ssh key removes the question, and
with agent forwarding a key on this computer works for the NAS-to-handheld hop as well. Neither
is required.

## Using it

The usual path to a card:

```sh
uv run copy-library check                                        # every source directory there, and holding files?
uv run copy-library presets                                      # what each preset holds
uv run copy-library sizes 256gb --layout esde --destination /Volumes/SDCARD   # will it fit?
uv run copy-library copy esde /Volumes/SDCARD 256gb --dry-run    # the plan: what goes where, what is left out
uv run copy-library copy esde /Volumes/SDCARD 256gb              # copy it
uv run copy-library leftovers esde /Volumes/SDCARD 256gb         # after changing preset or variant: what is still there
uv run copy-library clean /Volumes/SDCARD --yes --eject          # remove what macOS left, then eject
```

`copy` checks before it starts:
- that rsync is there, and new enough where it runs;
- that the card is mounted (or the folder exists on the `--device`);
- that the selection fits, which it measures. `--force` copies anyway.

A source folder that isn't there is skipped and listed, not counted as a failure.

```sh
# A handheld on the network instead of a card:
uv run copy-library copy rocknix /storage/roms 3 --device root@rgb30.local
```

The copy prints one line per transfer and rsync's progress, then a summary: what was copied,
what was left out and why, and anything that failed. `--verbose` shows each exact rsync command
and the file list. `copy android /Volumes/SDCARD 3` is a card for an Android handheld.

```sh
# Only one kind of file. Repeat --only to select several.
uv run copy-library copy android /Volumes/SDCARD all --only bios
```

`uv run copy-library <command> --help` lists each command's arguments; `systems` lists the system
names, and `systems --variants` each one's ROM variants.

`all` is a selector meaning every system, alongside the system presets. It is what you want
with `--only bios`: BIOS is a few hundred megabytes where the ROM sets are not, so
copying the lot costs one quick pass. Systems with no BIOS source are skipped.

Source paths live in `source_config.yaml`, and a system may name more than one. Where the
source holds two sets for a system — GameCube's best set and its minimal one, say — the entry
lists both as named variants and marks one `default:`:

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

A system preset chooses between them (below); `--rom-variant sega_saturn=minimal` overrides
the preset for one run, and anything nobody chooses takes the `default:`. A non-default choice
is printed with the directory it resolved to and where the choice came from.

```sh
uv run copy-library check                       # does every named directory exist, and hold files?
```

Run it after editing `source_config.yaml`. It counts the files a copy would send rather than
testing existence, because both failures here are silent: rsync reports a missing source per
system and carries on, and an empty source directory copies nothing *successfully*.

**Use `android` for a card going into an Android device.** It is the `esde` layout in
every respect but one: BIOS is written to `BIOS/<system>/` instead of a single shared
`BIOS/`. ROMs and scraped media are identical, so switching between the two does not
restage them.

### System presets

The system sets live in `config/system_presets.yaml`.

```yaml
system_presets:
  level-1:
    description: Essential 2D consoles, handhelds and arcade
    systems: [nintendo_nes, nintendo_snes, ...]
  level-2:
    extends: level-1
    systems: [sony_playstation]
```

Levels 1–5 ship as cumulative sets and `1`, `level-1` and `LEVEL_1` all resolve. Add your
own by naming systems, or by extending an existing one — a system preset does not have
to be a floor, so a slice like "handhelds only" is expressible where the levels could not.

**A preset may also choose which source directory a system comes from**, where
`source_config.yaml` offers more than one:

```yaml
  512gb:
    extends: level-4
    rom_variants:
      sony_playstation: minimal
      nintendo_gamecube: minimal
```

Unlike `systems:`, which de-duplicates keeping the first mention, `rom_variants:` merges
parent-then-own with the *child* winning, so a preset that extends another can change its mind.

**`128gb`, `256gb` and `512gb` ship alongside the levels**, because the levels are pack levels
and not card sizes — measured in September 2026, level-2 is 126.5 GB against the ~115 GB a
128 GB card holds, and level-4 is 572.9 GB against a 512 GB card's ~480. Each card preset takes
the largest set that fits, counting the ROMs, BIOS and scraped media a card actually receives.
`uv run copy-library sizes 256gb --layout esde` re-measures them live, ROMs, BIOS and media; add
`--destination` to compare with a mounted card. The figures in the file are a dated comment, not
a promise.

The whole file is checked when it loads, every preset whether selected or not: unknown system
names, unknown `extends` targets, cycles, an unknown key in a preset body, a variant for a
system the preset does not include, and a preset that selects no systems are all load errors
that name the offending value.

## Tests

```sh
uv run pytest -q
```

The suite needs no device and no network.
