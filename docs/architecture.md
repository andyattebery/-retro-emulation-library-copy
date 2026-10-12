# copy-library: architecture

How the code is arranged, and the rules that keep it arranged that way. What the app does, and
why, is in [spec.md](spec.md); this file does not restate it. A change that breaks a rule here is
a decision for the owner, not an implementation detail.

## Modules

Everything is under `src/library/`, listed in import order: a module imports only from modules
listed above it, and nothing imports `copy_library.py`.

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
- `programs.py`: running a program, with a missing one turned into a message; the ssh options
  that share one connection per host; and which rsync is new enough to run a copy.

### Machines

- `transport.py`: `Place` is one machine, this one or a host over ssh. It can run a script there,
  measure directories, check that one exists, report free space, and make folders. `Rsync` decides
  where rsync runs for a source host and a device. It builds the exact command, runs it and counts
  the failures, produces the read-only delete listing, and checks each machine's rsync before
  anything runs.

It knows hosts and paths, not systems or layouts, and that is why it sits below the plan. The plan
hands it paths: `copy_plan.py` imports `Rsync` (for `run`) and `Measure` (for `without_missing`).

### Inputs

Each one is checked whole when it loads.

- `source_config.py`: `config/source_config.yaml`. It holds the source host, the roots, each
  system's BIOS folder and ROM variants, and the rule that a folder name stays under its root.
- `presets.py`: `config/system_presets.yaml`. Every preset is checked and resolved through
  `extends:` when the file loads, whether or not it is selected.
- `layouts.py`: the layout documents in `discovered/library_layouts/`. It reads a document,
  checks the fields copy-library reads, and merges in its `based_on` base. `LibraryLayout` then
  answers per system from it, giving its ROM, BIOS and media folders, and `open_layout` builds one
  by name. A document's scan record (its `source` and the claims on its folders) is kept as written
  and never checked.

### The plan

- `selection.py`: the systems that a selector and the `--rom-variant` flags select. Every variant
  choice is looked up in the source config here, before anything runs.
- `copy_plan.py`: `build` lists every transfer a run makes, and every system that is skipped with
  its reason, without touching anything. `without_missing` drops the transfers whose source is not
  on the source machine and lists them as skipped. The rest of the module reads a plan: `header`,
  `not_copied` and `describe`; and `run`, the one reader that copies.
- `space.py`: measures a plan's sources, works out what the plan needs per destination folder
  against what that folder already holds, and says whether it fits.

### Commands

- `sizes.py`, `leftovers.py`, `check.py` and `clean.py` each hold one subcommand. `clean` works
  only on this computer and reads no config.

### CLI

- `copy_library.py` holds the parser, one function per subcommand, and `main`, which catches
  `LibraryError` in one place. `copy` has no module of its own: it is the order of the steps under
  "A copy, in order" below.

## Rules the structure keeps

**Imports go one way, in the order above.** *Why:* each layer can change without touching the ones
above it. How files move can change without the plan, because the plan only hands `transport.py`
paths, and an input file's rules can change without the commands. If a lower module needs
something from a higher one, that thing belongs lower.

**The plan is built once, touches nothing, and is what everything reads.** A dry run prints it,
`sizes --layout` adds it up, the space check measures it, `leftovers` compares the destination
against it, and a copy runs it. *Why:* what a dry run shows is what a copy does. A new view or
check reads the plan; it does not work paths out again from the layout and the config. (`sizes`
without `--layout` has no plan, so it reads its sources from the source config.)

**Only `transport.py` builds an rsync command or reaches another machine.** Everything else hands
it a host, or None for this computer, and paths. The command `--verbose` prints is the same list
that runs (`Rsync.command`). *Why:* where the files are is said once, by `source_host` and
`--device`, and decided in one place. The exceptions are both on this computer: `clean` walks and
deletes on a mounted card and runs `diskutil`, and `leftovers` reads local file sizes.

**A bad input is a raised `LibraryError`.** Most modules raise a subclass of their own, and `main`
catches the root once: it prints a message and exits 1. *Why:* a new kind of refusal cannot
fall through to a traceback by being left off a list of exceptions. A new error type subclasses
`LibraryError`. `clean` is the exception: it prints its own refusals and returns 1. argparse's own
errors exit 2.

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

## Where a change goes

| To | Change |
|---|---|
| Add a platform | A document in `discovered/library_layouts/`. No code. |
| Add a system | `System` in `systems.py`, then the config, presets and layout documents that name it. |
| Add or change a preset | `config/system_presets.yaml`. |
| Check more in an input file | That file's loader. A check that joins two files goes in `select`. |
| Exclude another name | `exclusions.py`. |
| Add a subcommand | Its own module; then its parser and its `COMMANDS` entry in `copy_library.py`. |
| Reach a destination another way, such as adb (not done today: see the spec) | `transport.py`, as something that offers what callers use of `Place` (`measure`, `is_dir`, `free_bytes`, `make_dirs`, `run_script`) and of `Rsync` (`require`, `copy` with `ran` and `failed`, `deletions`), chosen in `copy_library.py`. `copy_plan.build` does not change. |
| Scan a platform for its layout (not part of this app today) | A scanner writes documents. `layouts.py` stays the reader and still does not check the scan record. |

## Tests

They live in `tests/` and run with `uv run pytest`. Each file is named for the module or command it
tests: `test_places.py` covers `Place`, `test_transport.py` covers `Rsync`, and `test_cli.py` drives
`main` with an argv, so it goes through the real parser.

A test makes up everything it reads: its own source config, presets and layout documents
(monkeypatching the path constants to point at them), and fakes for ssh and rsync, so no test
reaches another machine. The shipped files are loaded only to assert rules they must keep: every
preset resolves, each level extends the one below, every layout document loads, and every variant a
preset chooses exists and is not already the default. They are never compared with a copy of what
they hold. *Why:* a copy of shipped
data asserts that the data has not changed, not that it is right, and it has to be edited every
time the data is.
