# Running a scan

For an agent keeping the layouts current with `scan-layouts`. What it does and why is in
[spec.md](spec.md#keeping-layouts-current-scan-layouts), and where its code is in
[architecture.md](architecture.md).

The scanner reads the platforms' source; you read its report. **Never print a whole platform
file or a whole tree listing**, and never read `../retro-emulation-scripts`. Building scanners
by reading platform source is what made earlier attempts at this cost millions of tokens. Each
step below says exactly what to look at.

## 1. Which platforms have a new release

```sh
uv run scan-layouts releases
```

The output is one line per platform: up to date, or the reviewed release and the newest. A
platform that cannot be reached prints its message and the rest are still listed; try that one
again later. GitHub allows 60 requests an hour without `GITHUB_TOKEN` in the environment, which
is plenty for one run.

## 2. Scan a platform with a new release

```sh
uv run scan-layouts scan <platform>
```

This scans the reviewed release and the newest with the same scanner, and prints:

| section | what to do |
|---|---|
| Scanner problem | The platform moved or reshaped a file the scanner reads. Fix the scanner (section 3); there is no comparison until then. |
| Broken | A folder the mapping uses is not at the newest release. Remap it (section 4). Exit 1. |
| New / Gone ROM or BIOS folders | Candidates to map, each with its label and file:line (section 4). |
| Not from source | Mapped folders the document explains; nothing to do unless a reason is now wrong. |
| No change to the folders | Accept the release (section 5). |

A Gone folder that is not mapped needs nothing. New and Gone folders often come in pairs, a
rename, and the label may change with the name. Between batocera-41 and 43.1, Batocera's
`segacd` ("Sega CD") became `megacd` ("Mega CD"): Broken `segacd`, Gone `segacd`, New `megacd`.

## 3. Fix a scanner

The problem names the file or tree, the repository and the commit. Each platform's scanner is
one function in `src/library/platform_scans.py`, registered at the bottom of that file.

1. Find where the file went: list names only, under the nearest directory that still exists.
   ```sh
   git -C var/sources/<host>/<owner>/<repo> ls-tree -r --name-only <commit> -- <directory>/ | head -50
   ```
2. Look at a few lines of the new file, around what the scanner reads (the scanner's docstring
   says what that is), with `sed -n 'a,bp'` on `git show <commit>:<path>`. Read lines, not
   files.
3. Change that platform's scanner, and its test in `tests/test_platform_scans.py`, using a
   made-up tree in the new shape. Run the test and watch it fail first.
4. `uv run scan-layouts scan <platform> --reviewed` must still pass: the reviewed release is
   one side of every comparison. If the format changed, the scanner reads both shapes until the
   new release is accepted.
5. `uv run scan-layouts scan <platform>`.

If one round of this does not fix it, stop and tell the owner what is unknown. Exploring the
platform's source is the cost this process exists to avoid.

## 4. Map folders

The mapping is `systems` in `discovered/library_layouts/<layout>.json`: each System (the names
`uv run copy-library systems` lists) -> its `rom_dirs` and `bios_dirs`. The layout's folder
templates (`roms`, `default_bios_dir`) say where those land on a card.

Map a folder yourself only when the match is certain:
- its label names the system ("Nintendo GameCube" for `nintendo_gamecube`); or
- it replaces a mapped folder that is Gone, with the same label. A different label, even a
  regional name for the same system ("Mega CD" for "Sega CD"), is the owner's call.

Ask the owner, with the folder, its label and its file:line, when:
- two folders could be the system's;
- the system is one the layout does not map yet;
- the folder is for a system `copy-library systems` does not list;
- a mapped folder is gone and nothing replaces it.

Never change a mapping only to make a scan pass. `not_in_source` explains a mapped folder no
source states, such as a convention of the owner's or a folder only another repository's docs
name. An entry needs the owner's say-so and a reason.

After a change:
```sh
uv run copy-library copy <layout> <empty scratch folder> all --dry-run   # what lands where now
uv run pytest
uv run scan-layouts scan <platform>                                      # no Broken
```

## 5. Accept

```sh
uv run scan-layouts accept <platform>
```

This writes the newest release into the document's `reviewed`, and nothing else. It refuses
while anything is Broken or the scanner has a problem. Commit the document, with any scanner or
mapping change, as one commit with a one-line message.

## A platform that publishes releases differently

How each platform's newest release is found is its release rule, beside its scanner in
`platform_scans.py`. If `releases` reports a release that cannot be right, fix the rule with a
test on fakes (`tests/test_platform_releases.py`), then run `releases` again. The rules for
RetroDECK and muOS follow chains, explained in their docstrings; check each step against one
small file, not the whole repository.
