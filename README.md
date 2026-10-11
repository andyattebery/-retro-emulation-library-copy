# retro-emulation-library-copy

`copy-library` copies BIOS, ROMs and scraped media from a NAS onto a card, in the library layout
the target platform expects: ES-DE on Android and eleven layouts for handheld OSes and SteamOS
suites. The Android provisioner, `provision-handheld` in retro-emulation-scripts, depends on this
repo for the systems, the presets and the ES-DE and Android layouts.

`docs/copy-library.md` is the guide; `docs/library-layouts.md` describes the layout documents.

## Copying BIOS and ROMs

Run it before the provisioner's per-system configuration (`provision-handheld`, in
retro-emulation-scripts) so the ROM folders exist.
[docs/copy-library.md](docs/copy-library.md) is the guide: the grammar, all twelve library layouts
and the folders each writes, the presets measured against real card sizes, and what its messages
mean. The essentials:

```sh
uv run copy-library android /Volumes/SDCARD 3   # a card for an Android handheld
uv run copy-library esde /Volumes/SDCARD 3      # any other ES-DE install
uv run copy-library sizes 256gb                 # how big a preset's sets are
uv run copy-library systems                     # valid system names
uv run copy-library check                       # is every source directory still there, and non-empty?
uv run copy-library clean /Volumes/SDCARD       # remove what macOS left on the card (--yes to do it)

# See what a run would do. --dry-run prints the commands; --rsync-dry-run asks rsync itself.
uv run copy-library esde /Volumes/SDCARD 3 --dry-run

# Only one kind of file. Repeat --only to select several.
uv run copy-library android /Volumes/SDCARD all --only bios
```

`all` is a selector meaning every system, alongside the system presets. It is what you want
with `--only bios`: BIOS is a few hundred megabytes where the ROM sets are not, so
staging the lot costs one quick pass. Systems with no BIOS source are skipped.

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

Run it after editing `source_config.yaml`. It counts files rather than testing existence,
because both failures here are silent: rsync reports a missing source per system and carries
on, and an empty source directory copies nothing *successfully*.

**Use `android` for a card going into an Android device.** It is the `esde` layout in
every respect but one: BIOS is written to `BIOS/<system>/` instead of a single shared
`BIOS/`. ROMs and scraped media are identical, so switching between the two does not
restage them.

That one difference exists because of how Android works. Every other platform reads its
BIOS folder directly, so it has to be one folder. An Android app cannot read outside its
own directories at all, so nothing reads that folder — the provisioner's `configure` copies
out of it into each emulator's own BIOS directory instead. Once it is a staging area rather than
something an emulator points at, organising it by system means only the systems an
emulator actually runs get copied: a PS1 emulator takes a few megabytes rather than the
whole set.

A flat card still works. `configure` prefers the per-system layout and falls back to
copying the whole folder, and says which it did.

### System presets

The system sets live in `config/system_presets.yaml`, shared by both programs — the same
preset that decides which ROMs get copied decides which emulators get installed, so the two
cannot
drift into ROM folders with no emulator or emulators with nothing to run.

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
`uv run copy-library sizes 256gb` measures one live; the figures in the file are a dated
comment, not a promise.

Unknown system names, unknown `extends` targets, cycles, an unknown key in a preset body, and a
variant for a system the preset does not include are all load errors that name the offending
value.

## Tests

```sh
uv run pytest -q
```

The suite needs no device and no network.
