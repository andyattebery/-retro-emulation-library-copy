# The JSON report

What `copy --json` prints, field by field, for whoever writes a program that reads it. Why it
exists is in [spec.md](spec.md) (A report another program can read).

```sh
copy-library copy android / nintendo_snes,sony_playstation --adb --rsync-dry-run --json
```

It takes the arguments of the copy it is about: the same command without `--rsync-dry-run --json` is
that copy. It connects to the source machine and to the device, and writes to neither. The device is
the one connected, or with several the one the environment variable `ANDROID_SERIAL` names. `--json`
needs both `--adb` and `--rsync-dry-run`. `--verbose` and `--force` change nothing in it.

It prints nothing until it is done. That can take a while: asked about ROMs, it lists every variant
of every system, not only the one a copy would send, and it always searches both of the device's
storages. So a caller should not give it a short timeout.

## What is printed, and the exit code

| exit | standard output |
|---|---|
| 0 | the report, whether or not anything is still to send, and whether or not it fits |
| 1 | a [refusal](#a-refusal), as JSON |
| 2 | nothing: an argument mistake, with argparse's usage on standard error |
| 130 | nothing: Ctrl-C, with one line on standard error |

Standard output holds the one document and no other text, all ASCII: other characters are escaped,
as JSON allows. A password question from ssh is asked on the terminal, not there. An exit 1 without
a document is a bug in copy-library, with its traceback on standard error.

## The report

Sizes are bytes. A size is the sum of the files' lengths, not the space they take on a card, which
is more: a card stores each file in whole clusters. (`sizes`, and the check a copy makes before it
starts, count disk use.) The files counted are the ones a copy would send, so none of the names in
the exclusion list.

| field | type | holds |
|---|---|---|
| `format` | integer | `1`. It goes up with any change to these fields |
| `device` | object | the Android device, as adb names it |
| `device.serial` | string | its serial |
| `device.model` | string or null | its model, with adb's underscores for spaces; null when adb gives none |
| `storages` | object | one entry per storage the device has: `internal`, and `sd` when there is a card |
| `storages.<name>.root` | string | where it is on the device, such as `/storage/1234-ABCD` |
| `storages.<name>.free` | integer | bytes free on it now |
| `storages.<name>.keep_free` | integer | bytes a copy leaves free on it: `--keep-free-gb`, else `config/android.yaml` |
| `transfers` | array | every folder a copy would fill, in the order it would fill them |
| `not_copied` | array | what the selection names and a copy has nothing to send for |
| `macos_files` | integer | how many things `clean <destination> --adb` would remove, on both storages. A folder such as `.Spotlight-V100` counts once. The storages' `Android` folders are not searched, nor is a folder adb's shell cannot read |

### A transfer

| field | type | on | holds |
|---|---|---|---|
| `kind` | string | all | `bios`, `roms` or `media`: the names `--only` takes |
| `system` | string | all | the system, as `copy-library systems` lists it |
| `storage` | string | all | the key in `storages` it goes to |
| `to` | string | all | the folder on the device, without a `/` at the end. In the `android` layout it is always an absolute path under the storage's `root` |
| `variant` | string | `roms` | the ROM variant a copy would send |
| `variants` | object | `roms` | every variant of the system in `source_config.yaml`, the chosen one included: name to size, or to null when its folder is not on the source machine |
| `files` | integer | all | how many files the source holds for this folder |
| `bytes` | integer | all | their size |
| `send` | object | all | `files` and `bytes` again, of those the device lacks or holds at another size |
| `names` | object | `bios` | every file the source holds for this folder, whether or not it is still to send: its path under `to`, to its size |

A field that is not `on` a kind is left out, not null.

- **Nothing is left to copy** when `send.files` is 0 in every transfer *and* `not_copied` has no
  `BIOS missing on the source` or `ROMs missing on the source`. A transfer stays in the list when it
  has nothing to send. With no transfers at all, look at `not_copied` before calling it done: when
  the disk that holds the library is not mounted, the source machine still answers, and every folder
  is missing from it, media included.
- **`files` 0** is a source folder that is there and empty.
- **A file the source machine cannot read** is counted like any other: no file is opened to list it.
  The copy is what fails on it.
- **Several transfers can have the same kind and system**: a layout can name more than one folder
  for a system. The `android` layout names one of each kind.
- **A file on the device that the source does not have** is not reported. `leftovers` lists those.
- **`send.bytes` counts a file held at another size in full**, although the file it replaces frees
  some room.
- **No media is left out for want of room**, and ROMs that do not fit are not refused. A copy does
  both ([spec.md](spec.md), An Android device).

### What is not copied

Each entry has the `kind`, the `system` and the `reason`, one of:

| reason | kinds | means |
|---|---|---|
| `no BIOS source` | bios | `source_config.yaml` names no BIOS folder for the system |
| `no BIOS dir in this layout` | bios | the layout has nowhere for it |
| `no source ROMs` | roms, media | `source_config.yaml` names no ROMs for the system |
| `not in this layout` | roms, media | the layout does not hold the system |
| `BIOS missing on the source` | bios | the folder it names is not on the source machine, or is inside one that cannot be entered: a mistake in the config, a library that is not mounted, or a permission |
| `ROMs missing on the source` | roms | the same; `media` is still copied |
| `media missing on the source` | media | the artwork tree has no folder for the system, which is ordinary for some systems. For every one of them, it is the tree that is not there |

## A refusal

```json
{
  "format": 1,
  "refused": {
    "why": "unreachable",
    "message": "could not read nas: ssh: connect to host nas port 22: Connection refused"
  }
}
```

| `why` | means |
|---|---|
| `unreachable` | the source machine or the device could not be reached, or was lost part-way: ssh could not connect or log in; adb sees no device, or not the one `ANDROID_SERIAL` names; the device is offline or has not authorized this computer. The same command can work later, once the machine is back. A mistyped `source_host` reads the same, every time |
| `refused` | anything else: a selector, variant or option that is wrong, a config file, no card for `--esde-dir sd`, two removable volumes, several devices and no `ANDROID_SERIAL`, a missing program, a folder that could not be listed (another variant's too), a card pulled out part-way |

`message` is what copy-library prints without `--json`: written for a person, and it can run to
several lines. It can name the source machine and its folders, which the report itself does not.

A host that does not answer at all is `unreachable` only once ssh gives up, which can take over a
minute. `ConnectTimeout` in `~/.ssh/config` shortens that.

## The copy itself

The same command without `--rsync-dry-run --json` prints for a person, and says how it went with
its exit code:

| exit | means |
|---|---|
| 0 | nothing failed. Media left out for want of room, and folders missing from the source, are listed and still end 0 |
| 1 | a refusal, with nothing copied; or some transfers failed, and the others were made |
| 2 | an argument mistake |
| 130 | Ctrl-C. Finished files stay, and the same command goes on from there |

- **What is left after it** is what a new report says.
- **It checks the room for itself**, by disk use and folder by folder. Near the limit it can find
  too little where the sizes in the report fit: it then refuses ROMs and BIOS, or leaves the media
  out.
- **Its progress line** is drawn only on a terminal.
- **Ctrl-C reaches it** from the terminal it shares with its caller. A caller that has set SIGINT to
  be ignored passes that on to what it starts, and the copy then cannot be stopped that way. One
  that handles SIGINT does not pass that on.
