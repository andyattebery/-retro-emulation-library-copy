# copy-library and scan-layouts: architecture

How the code is arranged, and the rules that keep it arranged that way. What the two commands
do, and why, is in [spec.md](spec.md); this file does not restate it. A change that breaks a rule
here is a decision for the owner, not an implementation detail.

## Modules

Everything is under `src/library/`, listed in import order: a module imports only from modules
listed above it, and nothing imports `copy_library.py` or `scan.py`.

### Foundations

They import nothing from the package but `errors.py`.

- `systems.py`: `System`, the key that the config, the presets, the layout documents and the CLI
  all use; and `parse_system`, which turns a misspelling into a message naming where it was written.
- `paths.py`: where the checkout keeps the config and the layout documents. The app reads them
  from the checkout, so it is installed editable; the assert fails loudly when it is not.
- `errors.py`: `LibraryError`, the root of every refusal; and reading a file as text or YAML, with
  each way that can fail turned into one.
- `units.py`: sizes in decimal units and elapsed time, as printed.
- `exclusions.py`: the one list of names that are never copied and never counted, and that `clean`
  removes (the macOS ones only). It is rendered for rsync, for `find` and for `clean`.
- `programs.py`: running a program, with a missing one turned into a message, and one that has the
  terminal given time to end itself on Ctrl-C; the ssh options that share one connection per host;
  and which rsync is new enough to run a copy.

### Machines

- `transport.py`: `Place` is one machine, this one or a host over ssh. It can run a script there,
  measure directories, list the files a copy would send with their sizes, check that one exists,
  report free space, and make folders. `Rsync` decides where rsync runs for a source host and a
  device. It builds the exact command, runs it and counts the failures, produces the read-only
  delete listing, and checks each machine's rsync before anything runs.

  For an Android device, `AdbPlace` asks the same questions through adb's shell, and names the
  device's storages, and finds and removes what macOS left on it. `AdbCopy` stands where `Rsync`
  does: it lists both sides of a transfer, streams what the device lacks (`lacking`) as a tar
  archive from the source machine through this computer into the device's tar, counts the failures,
  produces the delete listing from the two listings, and checks what an adb copy needs.
  `adb_device` says which device adb will use, and `ready_device` that the scripts can run on it.

  A machine that could not be reached is an `UnreachableError`, a kind of `TransportError`. Which of
  the two it was is decided by an exit code or by asking adb, never by a message's text. A question
  whose answer has to be whole ends with a line that says it is (`END`): a device that goes away
  part-way must not read as "no card" or "no files".

It knows hosts and paths, not systems or layouts, and that is why it sits below the plan. The plan
hands it paths: `copy_plan.py` imports `Rsync` and `AdbCopy` (for `run`) and `Measure` (for
`without_missing`).

- `checkouts.py`: a platform's repository at one commit, for scan-layouts. It fetches the commit
  with git into a bare cache in `var/sources/`, without file contents, then lists its trees and
  reads the files a scanner asks for in one batch.
- `releases.py`: the pieces each platform's release rule is made of: tags and branches from
  `git ls-remote`, GitHub releases and commits from its API, and a file attached to a release.

No copy-library module imports these two, so copying never touches a git host.

### Inputs

Each one is checked whole when it loads.

- `source_config.py`: `config/source_config.yaml`. It holds the source host, the roots, each
  system's BIOS folder and ROM variants, and the rule that a folder name stays under its root.
- `android_config.py`: `config/android.yaml`, read only by `--adb` runs: the storage that holds
  ES-DE's folder, and what each storage keeps free, with the flags that say either for one run.
- `presets.py`: `config/system_presets.yaml`. Every preset is checked and resolved through
  `extends:` when the file loads, whether or not it is selected.
- `layouts.py`: the layout documents in `layouts/`. It reads a document,
  checks the fields copy-library reads, and merges in its `based_on` base. `LibraryLayout` then
  answers per system from it, giving its ROM, BIOS and media folders, and `open_layout` builds one
  by name. The fields scan-layouts reads are not checked here.

### Scanning

- `platform_scans.py`: every platform scan-layouts knows. Each has its repositories, its release
  rule, and its scanner: a function that reads the platform's folders from its source at a commit,
  with real parsers (XML, YAML, JSON, INI, Python's `ast`, the git tree) and a targeted regex only
  where the platform states a folder in code alone. Platforms that share a format share a parser.
- `reviews.py`: a document's `reviewed` and `not_in_source`, checked when they load, with the
  mapping checked as copy-library checks it. `missing` is the mapping-as-test, `compare` gives the
  new and gone folders, and `record` writes `reviewed` and nothing else.

### The plan

- `selection.py`: the systems that a selector and the `--rom-variant` flags select. Every variant
  choice is looked up in the source config here, before anything runs.
- `copy_plan.py`: `build` lists every transfer a run makes, and every system that is skipped with
  its reason, without touching anything. `without_missing` drops the transfers whose source is not
  on the source machine and lists them as skipped. The rest of the module reads a plan: `header`,
  `not_copied` and `describe`; and `run`, the one reader that copies.
- `space.py`: measures a plan's sources, works out what the plan needs per destination folder
  against what that folder already holds, and says whether it fits.
- `storages.py`: a copy onto an Android device. It says which storage each phase goes on and the
  root it is filled under, refuses a destination folder that is not there, builds the plan as two
  halves -- BIOS and ROMs under one root, media under another -- joined, and decides whether the
  media has room.

### Commands

- `sizes.py`, `leftovers.py`, `check.py` and `clean.py` each hold one subcommand. `clean` works on
  this computer, or with `--adb` on the Android device, and reads no config.
- `report.py`: `copy --json`. It turns the plan and one listing of each side into the document
  [report.md](report.md) describes, or a refusal into its other form.

### CLI

- `copy_library.py` holds the parser, one function per subcommand, and `main`, which catches
  `LibraryError` and Ctrl-C in one place. `copy` has no module of its own: it is the order of the
  steps under "A copy, in order" below.
- `scan.py` is `scan-layouts`: `releases`, `scan`, `accept` and `folders`, and the report's
  layout.

## Rules the structure keeps

**Imports go one way, in the order above.** *Why:* each layer can change without touching the ones
above it. How files move can change without the plan, because the plan only hands `transport.py`
paths, and an input file's rules can change without the commands. If a lower module needs
something from a higher one, that thing belongs lower.

**The plan is built once, touches nothing, and is what everything reads.** A dry run prints it,
`sizes --layout` adds it up, the space check measures it, `leftovers` compares the destination
against it, `copy --json` reports it, and a copy runs it. *Why:* what a dry run shows is what a
copy does. A new view or check reads the plan; it does not work paths out again from the layout and
the config. (`sizes` without `--layout` has no plan, so it reads its sources from the source
config; and `report.py` reads there where a system's other ROM variants are, which no plan holds.)

Over adb the plan is built in two halves, one per storage, and joined, and then the device's free
space can drop its media (`storages.room`). So a dry run, which asks the device nothing, cannot
show whether the media will go; `--rsync-dry-run` is the preview that matches the copy.

**Only `transport.py` builds a copy's commands (rsync's, or an adb stream's) or reaches another
machine, and only `checkouts.py` and `releases.py` reach a git host.** Everything else hands
`transport.py` a host, or None for this computer, and paths. The command `--verbose` prints is the
same list that runs (`Rsync.command`, `AdbCopy.commands`). *Why:* where the files are is said once,
by `source_host`, `--device` and `--adb`, and decided in one place; and copying cannot depend on
GitHub being up. The exceptions are both on
this computer: `clean` walks and deletes on a mounted card and runs `diskutil`, and `leftovers`
reads local file sizes.

**A bad input is a raised `LibraryError`.** Most modules raise a subclass of their own, and each
`main` catches the root once: it prints a message and exits 1. *Why:* a new kind of refusal
cannot fall through to a traceback by being left off a list of exceptions. A new error type
subclasses `LibraryError`. Two exceptions: `clean` prints its own refusals and returns 1, and
`scan-layouts releases` prints a platform's error in its place so the others are still listed.
argparse's own errors exit 2.

**A scanner is one platform's function, and its knowledge stays there.** The files a platform
declares folders in, and their shapes, live in its scanner; the shared parsers know formats, not
platforms. *Why:* when a platform restructures, one function changes and its error names the file
that moved. The earlier attempts kept this knowledge as generic regexes in the documents, which
nobody could read or fix.

**Inputs are checked when they load, and the code after trusts them.** A loader checks the whole
file and names the file and the key in its message. After that, code converts with `System(value)`
instead of checking again (`presets._walk`, `LibraryLayout._dirs`). A check that joins two files,
such as a variant named by a preset or a flag against the folders the source config offers, is in
`select`. *Why:* a mistake is found once, in one place, before the first copy.

**One exclusion list.** A name is excluded only in `exclusions.py`, and rsync's `--exclude`,
`find`'s prune and `clean` are rendered from it. *Why:* copying, counting and cleaning must agree
about what an Apple dropping is.

**The checkout is the install.** `paths.py` reads the config and the layout documents from the
checkout, so the app is installed with `uv tool install --editable .` and edits to the config take
effect without reinstalling.

## A copy, in order

`_copy` in `copy_library.py`:

1. Load the source config, the presets and the layout, then `select`. Every input is checked, and
   no machine has been contacted yet.
2. `Rsync.require`: the rsync that runs is new enough, and every far end has an rsync. A
   `--dry-run` asks only this computer, and only when this computer is the one that runs rsync.
3. Check that the destination exists (`Place.is_dir`). This always happens on this computer; on a
   device, it is skipped by a `--dry-run`.
4. `copy_plan.build`.
5. Unless this is a `--dry-run`: measure every source in one round trip (`space.source_sizes`) and
   drop the missing ones (`without_missing`). This comes before the header, so a missing source is
   listed with the other skips, and the space check counts only what will be sent.
6. Print the header.
7. A `--dry-run` stops here, with `describe`, or with the exact commands under `--verbose`.
8. Unless this is an `--rsync-dry-run`: compare what the plan needs with the free space
   (`space.needed`, `Place.free_bytes`), and refuse unless `--force`. Then make every destination
   folder in one go (`Place.make_dirs`), so the far end's rsync does not need to understand
   `--mkpath`.
9. `copy_plan.run`, which calls `Rsync.copy` for each transfer in order. A failed transfer is
   counted and the run goes on.
10. Print the summary. Exit 1 if any rsync failed.

`sizes` and `leftovers` share the front of this (load, select, build) and read the plan instead of
copying it.

With `--adb`, `_copy` hands over to `_copy_over_adb`, which keeps the same order with these
differences:

- `AdbCopy.require` stands for 2: adb here, and, unless this is a `--dry-run`, the device and the
  source machine's tar.
- In place of 3, the device's storages are found and the folder is checked on each storage the
  run writes to (`storages.check_folders`). A `--dry-run` names the storages instead.
- 4 is `storages.build`, under the roots `storages.where` and `storages.roots` give.
- After 5, `storages.room` measures each storage. It can drop the media before the header.
- The header names each kind's storage.
- 8 refuses on the ROMs and BIOS alone, and prints the media's line. Folders are made on the
  device.
- No `clean` line follows.
- With `--json`, `report.show` takes over after 4: it lists every source and every destination
  folder in one round trip each, instead of measuring them, and nothing after it runs. It leaves out
  the missing sources as 5 does, and compares the two sides with the function the copy uses.

## Where a change goes

| To | Change |
|---|---|
| Add a platform | A document in `layouts/`, as [layouts.md](layouts.md) describes. No code. |
| Add a system | `System` in `systems.py`, then the config, presets and layout documents that name it. |
| Add or change a preset | `config/system_presets.yaml`. |
| Check more in an input file | That file's loader. A check that joins two files goes in `select`. |
| Exclude another name | `exclusions.py`. |
| Add a subcommand | Its own module; then its parser and its `COMMANDS` entry in `copy_library.py`. |
| Change what `copy --json` says | [report.md](report.md) first, then `report.py`, raising `FORMAT`. |
| Reach a destination another way | `transport.py`, as adb is: something that offers what callers use of `Place` (`measure`, `files`, `listings`, `is_dir`, `free_bytes`, `make_dirs`, `run_script`, `is_here`) and of `Rsync` (`require`, `copy` with `ran`, `failed` and `what`, `deletions`), chosen in `copy_library.py`. `copy_plan.build` does not change. |
| Scan a new platform | Its entry in `PLATFORMS` in `platform_scans.py`: its repositories, its release rule and its scanner, each with tests on made-up trees; then `scan-layouts accept` records its first review. |
| Fix a scanner, or a release rule | That platform's function in `platform_scans.py`, as [scanning.md](scanning.md) says. |

## Tests

They live in `tests/` and run with `uv run pytest`. Each file is named for the module or command it
tests: `test_places.py` covers `Place`, `test_transport.py` covers `Rsync`, `test_adb.py` covers
`AdbPlace` and `AdbCopy`, and `test_cli.py` drives `main` with an argv, so it goes through the real
parser.

A test makes up everything it reads: its own source config, presets and layout documents
(monkeypatching the path constants to point at them), and fakes for ssh, rsync and adb, so no test
reaches another machine. `conftest.py` fails any test that starts one of the three for real. The
adb streams and searches in `test_adb.py` that are real run on this computer, with `sh -c` as the
device's shell. The scanning tests do the same: `checkouts` runs real git against a
repository made in the test and served over `file://`, each scanner reads a made-up tree in its
platform's shape, and the release rules run on fakes. No test reaches a git host. Whether a
scanner reads a platform's real source correctly is checked live, by `scan-layouts scan
<platform> --reviewed` against the mapping. The shipped files are loaded only to assert rules they must keep: every
preset resolves, each level extends the one below, every layout document loads, and every variant a
preset chooses exists and is not already the default. They are never compared with a copy of what
they hold. *Why:* a copy of shipped
data asserts that the data has not changed, not that it is right, and it has to be edited every
time the data is.
