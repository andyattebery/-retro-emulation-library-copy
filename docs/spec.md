# copy-library: specification

`copy-library` copies BIOS files, ROMs and scraped media from the machine that holds them onto a
card or a handheld, in the folder layout the target platform expects. `scan-layouts` keeps those
layouts current: it finds each platform's newest release and reports which of its folders changed
([Keeping layouts current](#keeping-layouts-current-scan-layouts)).

This file is what both do and why. A change to their behaviour starts here: the feature it changes
is updated first. A change that contradicts a feature's *why* is a decision for the owner, not an
implementation detail.

```
copy-library copy <layout> <destination> <selector> [--device HOST | --adb] [--rom-variant S=V]...
                  [--only PHASE]... [--dry-run | --rsync-dry-run] [--verbose] [--force]
                  [--esde-dir STORAGE] [--keep-free-gb STORAGE=GB]... [--json]
copy-library sizes <selector> [--layout L] [--destination PATH [--device HOST | --adb]]
                   [--rom-variant S=V]... [--esde-dir STORAGE] [--keep-free-gb STORAGE=GB]...
copy-library presets
copy-library leftovers <layout> <destination> <selector> [--device HOST | --adb]
                       [--rom-variant S=V]...
copy-library check
copy-library clean <directory> [--yes] [--eject | --adb]
copy-library systems [--variants]
```

## Features

### Layouts are data

**What.** A library layout -- where one platform keeps each system's ROMs, BIOS and artwork -- is a
JSON document under `layouts/`, one per platform, read by one class. Adding a
platform is adding a document. A document also holds what `scan-layouts` reads (`reviewed`,
`not_in_source`). [layouts.md](layouts.md) describes every field.

**Why.** Layouts written as code were hand-maintained tables that nothing checked against the
platforms, and some contradicted their platform. As data they can be checked against the
platform's source. copy-library neither reads nor checks the scan fields: copying does not need
them, and a slip in them must not block a copy.

### Choosing what to copy: selectors and presets

**What.** A selector is `all` (every system), a preset from `config/system_presets.yaml`, or one
system's name, or several separated by commas (`nintendo_snes,sony_playstation_2`). `all` matches
in any case; a preset by its lower-cased name, with `N` and `level_N` also meaning `level-N`; a
system by its exact name. Several systems are copied in the order given, each once; `all` or a
preset among them is refused. A preset is a list of systems; `extends:`
builds one on another, the parent's systems first. A preset can choose smaller ROM variants for
some systems, so a selection fits a card. `copy-library presets` lists the presets with their
descriptions; `copy-library systems` lists the system names.

**Why.** A named set decides what goes on a card, so the same choice can be repeated and grown.
Order is kept because systems are copied in it. Systems are listed on the command line for a caller
that already knows which it wants, such as the program that set the device up: a preset would be a
second list, kept the same by hand. Presets are not combined, because two of them can choose
different variants for one system. `all` is not a preset because a hand-written list
of every system would go stale whenever a system is added.

### ROM variants

**What.** A system's ROMs can come from several directories on the source -- a best set, a minimal
one, a complete one -- each a named variant, one marked `default:`. A preset's `rom_variants:`
chooses one for a system, and `--rom-variant system=variant` overrides the preset for one run.
A copy prints a choice that is not the default with where it came from; `sizes` marks it with `*`.
`copy-library systems --variants` shows each system's variants.

**Why.** Card size is the constraint: the same systems fit a smaller card at smaller sets. The
default is written out rather than taken from position, so reordering the config cannot change
what a card receives.

### Saying where things are

**What.** The sources are on the machine named by `source_host` in `source_config.yaml`, or -- with
it left out -- on the computer running copy-library. The destination is on the machine named by
`--device`, on the Android device adb reaches with `--adb`, or on this computer. Nothing is
inferred from a path. rsync connects two machines, one of them the one it runs on, so where it
runs follows:

| sources | destination | rsync runs |
|---|---|---|
| this computer | this computer | here |
| `source_host` | this computer | here, pulling from it |
| this computer | `--device` | here, pushing to it |
| `source_host` | `--device`, the same machine | on that machine |
| `source_host` | `--device`, another machine | on the source host (`ssh -t -A`) |

With `--adb` no rsync runs: the files stream from the source machine -- over ssh when it is
`source_host` -- through this computer into the device ([An Android
device](#an-android-device-sd-card-and-internal-storage)).

**Why.** The simplest setup -- run on the computer with the files, card mounted on it -- needs no
ssh at all, and each other case is one explicit setting. Inferring placement from a colon in the
destination could not express every case. Files are not relayed through this computer between two
ssh machines; when both are remote, rsync runs on the source host. An adb device is attached to
this computer, by USB or by wireless debugging, so its files pass through here, and nothing has to
be installed on the source machine (the owner's choice).

### An Android device: SD card and internal storage

**What.** With `--adb`, the destination is the Android device adb sees: the only one connected, or
the one `ANDROID_SERIAL` names. Its storages are found when the run starts: internal storage
(`/storage/emulated/0`) and, when there is one, the SD card (`/storage/<volume id>`). A device
with more than one removable volume is refused. The destination argument is a folder on each
storage, relative to its root -- `/` for the root -- and must exist on each storage the run writes
to.

- ROMs and BIOS go on the SD card, or on internal storage when the device has none.
- ES-DE's media -- that of a layout whose `media_source` is `esde` -- goes on the storage
  `esde_dir` names in `config/android.yaml`, into its `ES-DE` folder. Any other layout's media goes
  with its ROMs.
- Each storage keeps `keep_free_gb` free. ROMs and BIOS are measured against that first, and the
  run refuses when they do not fit, unless `--force`. Media gets the room left on its storage:
  when not all of it fits, none of it is copied, and it is listed under `Not copied` as `no room
  for media`. ROMs and BIOS are copied either way, and `--force` does not change this.
- `--esde-dir` and `--keep-free-gb` say for one run what `config/android.yaml` says for every run,
  one storage's GB at a time. `copy` and `sizes` take them, and refuse them without `--adb`.

The header names the storage each kind goes to. Where a kind goes depends only on whether there
is a card and on `esde_dir`, so nothing moves between runs, and a re-run onto the same device
needs almost nothing.

**Why.** ES-DE reads every system's ROMs from one ROM folder and all its media from one media
folder; a system kept elsewhere needs its own entry in ES-DE's `custom_systems`, which ES-DE's own
guide advises against. So each kind goes to one storage, the ROMs to the card when there is one
(the owner's choice). Where ES-DE keeps its own folder was chosen when ES-DE was set up, and only
the person knows it, so the config says it rather than copy-library guessing. Internal storage is
also where Android keeps apps and their data, so some of it stays free; media is the part ES-DE
runs without, so it is the part left out, and it is copied whole or not at all (the owner's
choice). Both settings can differ from one device to the next, and the file is one for all of them,
which is what the flags are for.

### ssh without setup

**What.** Every ssh connection a run opens -- rsync's, an adb copy's stream from the source, and
those that measure, list, check or make folders -- shares one connection per machine
(`ControlMaster`, `ControlPath=/tmp/copy-library-%C`, `ControlPersist=60`). A password is asked
once per machine per run. When rsync runs on the source host, `-t` lets that host's own password
question reach the terminal, and `-A` forwards an ssh agent so a key on this computer works one hop
further.

**Why.** Setting up ssh keys between machines is beyond most people, so a key must be an
improvement, never a requirement. One connection also saves a handshake per folder.

### rsync where it is needed

**What.** The machine that runs rsync needs version 3.1 or later; macOS's own `/usr/bin/rsync`
(openrsync) is refused by name. A machine at the far end needs some rsync, any version. Destination
folders are made with one `mkdir -p` before copying, not by rsync's `--mkpath`.

**Why.** rsync over ssh starts `rsync --server` at the far end -- ssh only carries the
conversation -- so the far end needs rsync and must understand every option it is sent. Making the
folders ourselves means a handheld's older rsync is enough. `--info=progress2`, one progress line
per transfer, is what needs 3.1 on the running side.

### What an adb copy needs

**What.** With `--adb`, rsync is not used. This computer needs `adb`. The device needs Android 7
or later, and toybox's `tar`, `find`, `stat`, `du`, `df` and `mkdir`. The source machine needs GNU
tar or bsdtar. Each is checked before anything runs. `clean --adb` needs only the device, with
toybox's `find`, `du` and `rm`.

**Why.** The copy is tar at both ends, joined through this computer. From Android 7, adb's shell
carries binary data unaltered and returns the device's exit code. The archive is GNU format,
because toybox's tar reads GNU long names and sizes over 8 GiB, but not a pax archive's sizes.

### Everything is checked before the first copy

**What.** A copy reads and checks, in order, refusing with a message at the first problem:

1. `source_config.yaml`, `system_presets.yaml` and the layout's document, and with `--adb`
   `android.yaml`;
2. the selection: the selector, every `--rom-variant`, and every chosen variant against the config;
3. rsync on each machine involved; with `--adb`, what an adb copy needs;
4. that the destination exists (``... does not exist -- is the card mounted?``); with `--adb`, that
   the device is connected and authorized and the folder exists on each storage the run writes to;
5. the sources, measured in one round trip -- a source that is not there is skipped (below);
6. that the selection fits: per destination folder, what is copied into it less what it already
   holds, against the free space. `--force` copies anyway. With `--adb` it is per storage, less
   what that storage keeps free, and media that does not fit is left out rather than refused.

`--dry-run` contacts no other machine, so it checks 1 and 2, this computer's rsync when that is the
one that would run (with `--adb`, this computer's adb), and a destination on this computer.
`--rsync-dry-run` checks all but 6; with `--adb` it still leaves out media that does not fit, since
that changes what it lists.

**Why.** A copy either starts with everything valid or does not start: a problem found halfway
through a long copy wastes it and leaves a card half-made. Space is counted per folder, less what
is already there, so a re-run onto a card that holds the files needs almost nothing.

### A missing source is skipped, not failed

**What.** A directory the config names that is not on the source machine is dropped from the run
and listed as `BIOS missing on the source`, `ROMs missing on the source` or `media missing on the
source`. It is not a failure. `sizes` shows it as `missing`; `leftovers` treats its destination as
one nothing will be sent to.

**Why.** An artwork tree does not have a folder for every system, and that is not a failure of the
run. Listing it keeps a typo in the config visible; `check` finds such directories ahead of time.

### The plan, before and during a copy

**What.** From the selection and the layout, the copy makes a plan: transfers in phase order --
**bios**, then **roms**, then **media**, each phase through every system in selection order -- and
the systems each phase skips, grouped by reason: `no BIOS source`, `no BIOS dir in this layout`,
`no source ROMs`, `not in this layout`, and the missing-source reasons. A system not in the layout
is listed only there. `--only PHASE` (repeatable) keeps only those phases, still in that order.

Every run starts with a header -- selector, source machine, layout, destination, how many systems
and transfers -- and the `Not copied` groups. `--dry-run` then shows the plan: the excludes once,
and each system's transfers, source -> destination. `--dry-run --verbose` shows instead the exact
rsync commands.

Over adb the header also names the storage each kind goes to. A dry run does not ask the device,
so it shows the storages as `<sd>` and `<internal>`, cannot know whether media fits, and has no
commands for `--verbose` to show: they need the device's paths. `--rsync-dry-run` shows all three.

**Why.** What goes where, and what is left out, should be visible before anything is copied,
offline, and readable rather than a dump of commands. Skips are grouped so that a layout that cannot
hold several of a preset's systems says so once, up front.

### A report another program can read

**What.** `copy ... --adb --rsync-dry-run --json` prints one JSON document in place of everything
else: the device, what each storage has free and keeps free, and for each transfer where it goes,
what the source holds and how much of that is still to send. It also says what is not copied and
why, the size of each ROM variant a system could take instead, the name and size of each BIOS file,
and how many macOS files are on the device. [report.md](report.md) gives every field.

- It decides nothing about room. ROMs that do not fit are not refused, and media that does not fit
  is listed with the rest.
- A run that cannot make the report prints a refusal in the same form, and exits 1. It says
  `unreachable` when a machine could not be reached, or was lost part-way, and `refused` for
  everything else.
- A folder that cannot be listed refuses the report, naming it. A source folder that is not there,
  or is inside one that cannot be entered, is in the report, as a copy lists it (A missing source is
  skipped, not failed); so when the source machine answers and the library is not mounted, the
  report says that everything is missing.
- It opens no file, on either side, and neither does the listing a copy makes: the sizes come from
  `stat` (from `wc -c`, which does open each file, only where `stat` cannot print one). So a file
  that cannot be read is listed like any other, and it is the copy that fails on it.

**Why.** Another program can then set a device up and have copy-library fill it, without reading
text written for a person (the owner's choice). It takes a copy's own arguments and reads the same
plan and the same comparison, so what it says is still to send is what a copy sends. Whether to
copy with less room is that program's decision, and it needs the sizes of what was left out to make
it. An unreachable machine is the refusal that needs nothing changed, only another try, so a caller
has to be able to tell it from the rest. A listing cut short would read as files the device lacks,
or as a source with nothing in it. That program asks on every run, so the answer has to be quick
(the owner's choice): `wc -c` opened every file and read the end of many, which on a real library
took minutes where `stat` takes seconds.

### Copying

**What.** Each transfer is one rsync -- the contents of a source directory into a destination
folder -- announced as `[n/total] phase system -> destination` before it runs. Over adb, a transfer
lists the files on both sides and streams those the device lacks or holds at another size, as one
tar archive, with a progress line.

- **BIOS** goes to every BIOS folder the layout names for the system, or else its default BIOS
  folder.
- **ROMs** go to every ROM folder the layout maps to the system; systems may share a folder.
- **Media** comes from the artwork tree the layout names (`esde` or `batocera`), looked up by the
  layout's own folder name, and is copied whole, whatever the variant.

A failed transfer does not stop the run. The run ends with the time taken, what was copied, the
`Not copied` groups, any failed transfers with what failed -- rsync's exit code; over adb, an exit
code or a listing that could not be read -- (and then exit 1), and, for a destination on this
computer, the `clean` command to run next. `--rsync-dry-run` runs rsync's own dry run instead,
listing the files that would move; over adb it lists the files each transfer would stream.

**Why.** One missing or failing source should not cost every other system; failures are listed
together where they can be acted on. BIOS goes to every folder because some platforms read the
same files from several places.

### Ctrl-C stops a copy, and the next run goes on from there

**What.** Ctrl-C ends any command with one line and exit 130. The files a copy has finished stay.
The file it was writing is left short, under its own name, and the same command run again sends
that file whole, and then the rest. rsync is given time to end itself, up to 10 seconds, so that it
leaves no temporary file. An rsync that says it was told to stop (its exit 20) ends the run.

**Why.** Copying a library takes hours, and stopping it must cost no more than the file it was on.
rsync writes to a hidden temporary file and puts it in place when it is told to stop. Killed at
once, it leaves that file on the card, where no later run uses it. When rsync runs on the source
host, Ctrl-C reaches it there and not copy-library, which would otherwise go on to the next folder.

### Re-runs are cheap, and nothing is deleted

**What.** rsync runs with `-a --partial --size-only` and never `--delete`. A file already on the
destination at the same size is not copied again, and a copy removes nothing. Over adb the files
are compared the same way, by size, and nothing is deleted either.

**Why.** A card is re-filled often, so a re-run must cost little, and size is a good enough test
for ROM sets. Deleting is never a copy's call: it would remove the person's own files, and other
systems' files in shared folders. `leftovers` shows what a delete would remove.

### What is printed is what runs

**What.** With `--verbose`, each rsync command is printed before it runs, and the printed line is
exactly the command run: pasted into a shell, it does the same transfer. It is flushed first, so it
lands above rsync's own output. Over adb the line is the stream: `printf` of the files it sends,
piped into the source machine's tar, piped into the device's.

**Why.** The printed line and the command were once built separately and differed, so the line a
person copied did a different transfer from the one that ran.

### One exclusion list

**What.** macOS droppings (`._*`, `.DS_Store`, `.Spotlight-V100`, `__MACOSX` and the like) and
`systeminfo.txt` are never copied and never counted by `check`; `clean` deletes the macOS ones and
never `systeminfo.txt`. A directory with an excluded name is excluded whole.

**Why.** Copying, checking and cleaning must agree about what an Apple dropping is, so there is one
list. `systeminfo.txt` is a platform's own file, not Apple's, so it is skipped but never deleted.

### `sizes`: will it fit

**What.** Measures a selection on the source machine, one row per system -- variant, ROMs, BIOS
and, with `--layout`, media -- then the total. With `--layout` it counts exactly what that layout's
copy would send. With `--destination` (and `--device` for a device) it says whether the selection
fits there, and by how much; with `--adb`, per storage, and whether the media fits. Sizes are
decimal, as on a card's label.

**Why.** A card receives ROMs, BIOS and artwork, and what fits depends on the layout. The question
asked of `sizes` is whether a preset fits a card.

### `leftovers`: what an old selection left

**What.** Lists, removing nothing, what is on the destination that the selection does not send: the
layout's ROM folders that hold files and that nothing in the selection fills, and files in a filled
ROM folder that its source does not have, found with rsync's own dry-run `--delete` -- over adb,
by comparing the two sides' listings. A folder several selected systems share is not checked.
When rsync runs on the source host for a device, the listing is captured, so that host must reach
the device without a password prompt.

**Why.** Since a copy never deletes, switching preset or variant leaves the old files in place.
This shows what they are and how big, and leaves the deleting to the person.

### `check`: is the source still there

**What.** Counts the files a copy would send in every directory `source_config.yaml` names -- every
variant, not just the defaults, and both artwork trees -- on the source machine, and reports each
one missing or empty. Exits 1 if any is.

**Why.** rsync reports a missing source and carries on, and an empty one copies nothing
successfully; both are silent. A variant nobody has chosen yet is the one most likely to have been
renamed unnoticed.

### `clean`: before the card comes out

**What.** Lists the macOS droppings under a local directory; deletes them with `--yes`; and with
`--eject` then ejects the card, refusing up front if the directory is not a mount point. Without
`--yes` it only lists, and exits 1 if there is anything to remove. It refuses `/` and anything that
is not a directory.

With `--adb` it does the same on the Android device adb reaches: `<directory>` is a folder on each
of its storages, `/` for all of both. Each storage's own `Android` folder is left out, and refused
when it is the one named. After removing it searches again, and what is still there is listed as not
removed, exit 1. There is nothing to eject, so `--eject` is refused.

A folder that cannot be read is passed over, here and on the device.

**Why.** Finder writes droppings whenever a card is mounted, so cleaning has to be the last step,
and ejecting right after makes it so. Listing by default makes the safe action the one you get by
not thinking about it. A card cleaned too late, or never, takes its droppings into the device, by
the thousand; `--adb` removes them without taking the card out. The `Android` folder holds the
apps' own files, which copy-library neither puts there nor removes.

### Errors are messages

**What.** A problem with any input -- a config file, a layout document, a selector, a flag, a
destination, an unreachable machine, a missing or too-old program -- is one message naming the file
or value and what is wrong, and exit 1. With `--json` the message is in the document
([report.md](report.md)). Argument mistakes are argparse's own, with the usage, and exit 2.

**Why.** A traceback names nothing a person can fix.

## Keeping layouts current: `scan-layouts`

```
scan-layouts releases
scan-layouts scan <platform> [--reviewed]
scan-layouts accept <platform>
scan-layouts folders <platform> [--newest]
```

`docs/scanning.md` is how an agent runs a scan, reads its report, fixes a scanner and maps.

### Each layout records the release it was reviewed against

**What.** A scanned layout's document holds `reviewed`: the platform's release and, for each
repository its folders are read from, the commit. `scan-layouts accept` writes it; nothing else
does.

**Why.** A mapping is right for some release of the platform. Recording which one is what lets a
newer release be compared with it.

### The newest release, found the way each platform publishes it

**What.** `releases` prints, per platform, the reviewed release and the newest. Each platform has
its own rule:
- the newest GitHub release that is not a draft or a prerelease;
- the newest version tag (Batocera, ES-DE);
- a branch's head (EmuDeck, which installs `main`);
- RetroDECK's newest release, the components build it shipped, and the ES-DE build that build
  names;
- muOS's current release record, and the build hash in its download names, which is a commit.

A platform that cannot be reached is reported, and the rest are still listed.

**Why.** Each project marks a release differently, and GitHub's own "latest" can be wrong:
Batocera's is a 2021 bootloader tag. The rule is the platform's, worked out once.

### Folders come from the platform's source at that release

**What.** Each platform has a scanner that reads, at a commit, the files that declare its folders:
- config files where the platform has them (`es_systems.xml`, `es_systems.yml`, emulator
  `config.json` files, skeleton trees);
- code where the platform states folders only there.

Docs are read only when they live in the platform's own repository at the release. Only the files
a scanner reads are fetched, with git.

**Why.** Docs drift, and are not tied to a release. The source at the release is what runs on the
device. Fetching only the files read keeps a scan small.

### A scan compares two releases with the same scanner

**What.** `scan <platform>` runs the platform's scanner at the reviewed commit and at the newest,
and lists the ROM and BIOS folders that are new and gone. No list of folders is stored between
scans.

**Why.** A scanner's quirks are the same on both sides, so only real changes show. A stored list
would be one more thing to keep in step.

### The mapping is the test

**What.** Every folder a layout's mapping uses must be found by the scan, or be listed in the
document's `not_in_source` with a reason. That means its systems' ROM and BIOS folders, and its
default BIOS folder. A mapped folder that is neither is reported Broken, exit 1. `scan <platform>
--reviewed` checks this at the reviewed commit alone.

**Why.** The mapping is what copy-library uses. A folder the platform no longer reads is a copy
into nowhere. Checking only the mapped folders, not every folder, keeps the check to what matters.

### A scanner that cannot read is a problem, not an empty result

**What.** A scanner problem is reported, and no comparison is printed for it, when:
- a file or tree the scanner needs is missing at a commit;
- a file does not parse;
- a scan finds no folders at all.

It exits 1.

**Why.** Otherwise a platform that moved its files would look like a platform that removed all its
folders.

### Every folder a platform has, on demand

**What.** `folders <platform>` prints every ROM and BIOS folder the platform's scanner finds at
the reviewed release, or at the newest with `--newest`. Each comes with its label, where it was
found, and the systems the mapping sends to it.

**Why.** No list of folders is stored, and mapping a system the layout does not map yet needs
every folder the platform has.

### Mapping stays a judgement

**What.** A scan never changes a mapping. New folders are listed for a person to map, or an agent
following `docs/scanning.md`. `accept` refuses while anything is Broken or a scanner has a
problem, and changes nothing in the document but `reviewed`.

**Why.** Which of a platform's folders is which system is not something code can decide reliably.
Names, emulators and conventions differ per platform.

### What scan-layouts does not do

- **Map folders to systems, or change a mapping.** *Why:* see above.
- **Read docs from another repository.** *Why:* they are not tied to a release, and they drift.
- **Store the folders it finds.** *Why:* both sides of a comparison are scanned fresh.

## Inputs

### `config/source_config.yaml`

| key | holds |
|---|---|
| `source_bios_dir` | the BIOS root |
| `source_roms_dir` | the default ROM root |
| `source_roms_roots` | optional: name -> another ROM root |
| `source_esde_artwork_dir` | ES-DE's scraped-media tree, one folder per ES-DE ROM folder |
| `source_batocera_artwork_dir` | Batocera's scraped-media tree, one folder per Batocera ROM folder |
| `source_host` | optional: the ssh host the paths are on; left out, this computer |
| `bios_subdirs` | system -> one directory under `source_bios_dir` |
| `roms_subdirs` | system -> its ROM directory, or its variants |

A `roms_subdirs` entry is either a directory name under `source_roms_dir` (a single variant), or a
mapping with `variants:` -- name -> a directory, or `{root: <name>, dir: <dir>}` under a declared
root -- and `default:`. A system with no `bios_subdirs` entry gets no BIOS; one with no
`roms_subdirs` entry gets no ROMs and no media.

The file is refused, naming what is wrong, for: a missing required key; a path that is not a
non-empty string; a section that is not a mapping; a directory name that is empty, `.`, `/`,
absolute or contains `..` (it would name the root itself or somewhere outside it, and copy all of
that); a variant entry without a valid `default:` or `dir:`; an undeclared root; an unknown system
(with the closest names suggested); and the old key `remote_hostname`, renamed `source_host`
(read silently as absent, it would make a remote source local).

### `config/system_presets.yaml`

A `system_presets:` mapping of preset name -> `description`, `extends`, `systems` and
`rom_variants`, and no other keys. Variants merge parent first with the child's choice winning --
the opposite of `systems:`, which keeps the first position -- which is why variants are their own
block. Presets named `level-N` each extend the one below.

The whole file is checked when it loads, every preset whether selected or not: key types, unknown
keys and systems, an `extends` naming no preset, an `extends` cycle, a variant for a system the
preset does not include, a preset that selects no systems, and a name that is not lower-case or is
`all`. Whether a chosen variant exists in `source_config.yaml` is checked when the preset is
selected.

**Why whole:** a typo in a preset nobody selected used to ship unnoticed.

### `config/android.yaml`

| key | holds |
|---|---|
| `esde_dir` | `internal` or `sd`: the storage whose root holds ES-DE's own `ES-DE` folder |
| `keep_free_gb` | `internal` and `sd`: how much to leave free on each, in decimal GB |

Only a run with `--adb` reads it, so a mistake in it stops no other run. `--esde-dir` and
`--keep-free-gb` say either for one run; the file is read and checked all the same, whole, when
it loads: both keys are required, and the file is refused for any other key, an `esde_dir` that is
not `internal` or `sd`, and a `keep_free_gb` that does not give both storages a number of at least
zero.

### `layouts/<name>.json`

One document per layout holds its folder templates, the mapping of systems to folders, and the two
fields scan-layouts adds. [layouts.md](layouts.md) covers:
- every field;
- how a document turns into folders on a card;
- `based_on`;
- what is checked when a document loads.

A document is checked whole when it loads, and refused with every problem it has. copy-library
ignores the scan fields.

## What copy-library does not do

- **Delete from a destination**, except `clean`'s macOS droppings. *Why:* the person's files are
  theirs; `leftovers` shows what a delete would remove.
- **Compare file contents.** A same-size file whose contents differ is not copied again. *Why:*
  re-runs must be cheap.
- **Narrow artwork to a variant.** *Why:* matching artwork files to ROM files would be a guess about
  each artwork tree's naming.
- **Map a borrowed artwork tree.** A layout using another platform's tree assumes that tree names
  its folders the same way. *Why:* the mapping is not known, and nothing checks it.
- **Relay files through this computer** between two ssh machines. *Why:* when both are remote,
  rsync runs on the source host instead. An adb device is attached to this computer, so an adb
  copy does pass through it.
- **Split one kind of file across an Android device's storages.** *Why:* ES-DE reads one ROM
  folder and one media folder.
- **Set up ES-DE**: its ROM folder, its own folder, or `custom_systems` entries. *Why:* they are
  the person's choices, made in ES-DE; copy-library is told where they are (`esde_dir`).
- **Install or configure emulators.**
- **Read or check a layout document's scan fields** (`reviewed`, `not_in_source`). *Why:* they are
  `scan-layouts`' data, and copying does not need them.
