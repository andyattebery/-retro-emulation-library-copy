# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Read first

- [docs/spec.md](docs/spec.md): what copy-library and scan-layouts do and why, feature by feature.
  A behaviour change starts there, with the feature updated first. A change that contradicts a
  feature's *why* is the owner's decision.
- [docs/architecture.md](docs/architecture.md): which module owns what, the rules that keep the
  structure, a copy's steps in order, and where each kind of change goes.
- [docs/layouts.md](docs/layouts.md): the layout documents (the JSON files), field by field.
- [docs/report.md](docs/report.md): what `copy --json` prints, field by field. Another program
  (reap) is built against it, so a change to a field raises `format`.
- [docs/scanning.md](docs/scanning.md): before any scan work. It covers how scanning works,
  running a scan, reading its report, fixing a scanner and mapping folders.
- [README.md](README.md): how a person uses it.

In short: three inputs (`config/source_config.yaml`, `config/system_presets.yaml`,
`layouts/*.json`) are each checked when they load, and `--adb` runs read a fourth,
`config/android.yaml`. `copy_plan.build` turns a selection and a layout into a list of transfers
without touching anything. `transport.py` runs those transfers with rsync, here or over ssh, or,
for an Android device over adb, as tar streams through this computer. A dry run, `sizes`, the
space check and a copy all read that one plan.

## Commands

```sh
uv run pytest                                # the suite; needs no device and no network
uv run pytest tests/test_copy_plan.py        # one file
uv run pytest tests/test_cli.py -k dry_run   # the tests whose names match
uv run copy-library <command> --help
uv run scan-layouts releases                 # then: scan, folders, accept <platform>
```

There is no build step, and no linter is configured.

## Running it

`config/source_config.yaml` names the owner's NAS as `source_host`. So `check`, `sizes`,
`leftovers` and any `copy` without `--dry-run` connect to it over ssh, `--device` connects to a
handheld, and `--adb` to the Android device adb reaches. Do none of these without the owner's
yes.

- `copy --dry-run` contacts nothing and copies nothing. To see what a change does, point it at a
  scratch directory.
- `--rsync-dry-run` connects, but writes nothing.
- `clean <directory> --adb --yes` deletes on the device.
- The tests never run adb, ssh or rsync: `tests/conftest.py` fails any test that does.
- If a fake `rsync` on PATH is not executable, the shell skips it and runs the real rsync. Run any
  probe with `--dry-run` or `--rsync-dry-run`, even with a fake in place.
- `scan-layouts` reads public GitHub and GitLab, caches what it fetches in `var/sources/`, and
  contacts no device. Never print a whole platform file or tree listing: the scanner reads the
  source, you read its report, and `docs/scanning.md` says which lines to look at.

## Working with the owner

- The owner names the work. Add nothing that wasn't asked for.
- A question is a question: answer it and stop.
- You may commit without asking. A commit message is a label: one line, with no body, no bullet
  list, no trailers and no co-author lines. Group commits by what is useful by itself, not one per
  step.
- A layout document's `systems` mapping, which says which of a platform's folders is which system,
  is a judgement. Map only what `docs/scanning.md` calls certain, and ask the owner about the
  rest. Don't change one in order to fix something else.
- Don't read outside the repo without asking: mounted cards, network shares and other checkouts
  all count.
