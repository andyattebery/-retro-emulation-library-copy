"""`scan-layouts`: keep the layout documents current with the platforms they describe.

`releases` says which platforms have a release newer than the one their mapping was reviewed
against. `scan` runs a platform's scanner on the reviewed release and on the newest, and reports
what changed. `accept` records the newest as reviewed. Nothing here changes a mapping: that is a
person's judgement, or an agent's following docs/scanning.md.

Every refusal is a `LibraryError`, printed once by `main`. `releases` is the one exception: a
platform that cannot be reached is printed in its place, so one host being down does not hide
the others.
"""

import argparse
import sys

from library import checkouts, platform_scans, reviews
from library.checkouts import NotInTree
from library.errors import LibraryError
from library.platform_scans import Found, ScannerProblem
from library.releases import Release


class ScanError(LibraryError):
    """A scan or an accept that cannot go ahead."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scan-layouts",
        description="Find each platform's newest release and what changed in its folders.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")
    names = sorted(platform_scans.PLATFORMS)
    commands.add_parser("releases", help="each platform's reviewed release, and its newest")
    scan = commands.add_parser("scan", help="what changed in a platform's folders since its review")
    scan.add_argument("platform", choices=names, metavar="platform", help=", ".join(names))
    scan.add_argument("--reviewed", action="store_true",
                      help="only check the mapping against the reviewed release")
    accept = commands.add_parser("accept", help="record the newest release as reviewed")
    accept.add_argument("platform", choices=names, metavar="platform", help=", ".join(names))
    folders = commands.add_parser(
        "folders", help="every folder a platform has, and the systems mapped to each")
    folders.add_argument("platform", choices=names, metavar="platform", help=", ".join(names))
    folders.add_argument("--newest", action="store_true",
                         help="at the newest release rather than the reviewed one")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except LibraryError as error:
        print(error)
        return 1


def _releases(_args: argparse.Namespace) -> int:
    failed = False
    width = max(map(len, platform_scans.PLATFORMS), default=0)
    for name, platform in sorted(platform_scans.PLATFORMS.items()):
        try:
            reviewed = reviews.load(name).reviewed
            newest = platform.newest()
        except LibraryError as error:
            failed = True
            print(f"{name:<{width}}  {error}")
            continue
        if reviewed is None:
            print(f"{name:<{width}}  never reviewed; {newest.name} newest")
        elif reviewed.commits == newest.commits:
            print(f"{name:<{width}}  {reviewed.release}, up to date")
        else:
            print(f"{name:<{width}}  {reviewed.release} reviewed, {newest.name} newest "
                  f"({_commits(newest.commits)})")
    return 1 if failed else 0


def _scan(args: argparse.Namespace) -> int:
    platform = platform_scans.PLATFORMS[args.platform]
    review = reviews.load(args.platform)
    if review.reviewed is None:
        raise ScanError(f"{args.platform} has never been reviewed: check its mapping by hand, then "
                        f"`scan-layouts accept {args.platform}` records the newest release")
    reviewed = Release(review.reviewed.release, review.reviewed.commits, {})

    if args.reviewed:
        found = _found(platform, reviewed)
        print(f"{args.platform} at {reviewed.name}: " + _counts(found))
        _not_from_source(review)
        gaps = reviews.missing(review, found)
        if not gaps:
            print("Coverage: every mapped folder is found or explained.")
            return 0
        _section(f"Mapped but not found at {reviewed.name}",
                 [(kind, folder, ", ".join(systems)) for kind, folder, systems in gaps])
        return 1

    newest = platform.newest()
    print(f"{args.platform}: {reviewed.name} reviewed, {newest.name} newest")
    for repo in sorted(newest.commits.keys() | reviewed.commits.keys()):
        print(f"  {repo}  {_short(reviewed.commits.get(repo))} -> {_short(newest.commits.get(repo))}")
    problems = []
    found = {}
    for which, release in (("reviewed", reviewed), ("newest", newest)):
        if which == "newest" and "reviewed" in found and release.commits == reviewed.commits:
            found["newest"] = found["reviewed"]   # the same commits: one scan answers both
            continue
        try:
            found[which] = _found(platform, release)
        except (NotInTree, ScannerProblem) as problem:
            problems.append((f"at {release.name}", str(problem)))
    if problems:
        _section("Scanner problem (no comparison made; see docs/scanning.md)", problems)
        return 1

    broken = reviews.missing(review, found["newest"])
    _section(f"Broken: mapped, but not found at {newest.name}",
             [(kind, folder, ", ".join(systems)) for kind, folder, systems in broken])
    changes = reviews.compare(found["reviewed"], found["newest"])
    for title, folders in changes.items():
        _section(title[0].upper() + title[1:],
                 [(name, folder.label, folder.at) for name, folder in folders])
    if not broken and not any(changes.values()):
        print("\nNo change to the folders.")
    _not_from_source(review)
    return 1 if broken else 0


def _accept(args: argparse.Namespace) -> int:
    platform = platform_scans.PLATFORMS[args.platform]
    review = reviews.load(args.platform)
    newest = platform.newest()
    try:
        found = _found(platform, newest)
    except (NotInTree, ScannerProblem) as problem:
        raise ScanError(f"{newest.name} not accepted: the scanner has a problem: {problem}") from None
    gaps = reviews.missing(review, found)
    if gaps:
        _section(f"Mapped but not found at {newest.name}",
                 [(kind, folder, ", ".join(systems)) for kind, folder, systems in gaps])
        raise ScanError(f"\n{newest.name} not accepted: remap those folders, or explain them in "
                        "`not_in_source`, first.")
    reviews.record(args.platform, newest)
    print(f"{args.platform}: {newest.name} recorded as reviewed ({_commits(newest.commits)}).")
    return 0


def _folders(args: argparse.Namespace) -> int:
    """Every ROM and BIOS folder the platform's scanner finds, each with its label, where it was
    found, and the systems the mapping sends to it (none for a folder nothing is mapped to). No
    list of folders is stored, so this is how to see them all when mapping a new system."""
    platform = platform_scans.PLATFORMS[args.platform]
    review = reviews.load(args.platform)
    if args.newest:
        release = platform.newest()
    elif review.reviewed is None:
        raise ScanError(f"{args.platform} has never been reviewed: "
                        f"`scan-layouts folders {args.platform} --newest` lists its newest release")
    else:
        release = Release(review.reviewed.release, review.reviewed.commits, {})
    try:
        found = _found(platform, release)
    except (NotInTree, ScannerProblem) as problem:
        raise ScanError(f"{args.platform} at {release.name}: the scanner has a problem: "
                        f"{problem}") from None
    print(f"{args.platform} at {release.name}: " + _counts(found))
    for title, folders, mapped in (("ROM folders", found.roms, review.roms),
                                   ("BIOS folders", found.bios, review.bios)):
        _section(f"{title} (folder, label, where found, systems mapped to it)",
                 [(name, folder.label, folder.at, ", ".join(mapped.get(name, [])))
                  for name, folder in sorted(folders.items(), key=lambda item: item[0].casefold())])
    _not_from_source(review)
    return 0


def _found(platform: platform_scans.Platform, release: Release) -> Found:
    """The platform's folders at a release: each repository fetched at its commit, then
    scanned. A scan that finds no ROM folder or no BIOS folder is a problem, not a platform
    without folders."""
    sources = {path: checkouts.fetch(repo, release.commits[path], release.refs.get(path))
               for path, repo in platform.repos.items() if path in release.commits}
    found = platform.scan(sources)
    for kind, folders in (("ROM", found.roms), ("BIOS", found.bios)):
        if not folders:
            raise ScannerProblem(f"found no {kind} folders at {release.name}")
    return found


def _section(title: str, rows: list[tuple[str, ...]]) -> None:
    if not rows:
        return
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]) - 1)]
    print(f"\n{title}:")
    for row in rows:
        cells = [cell.ljust(width) for cell, width in zip(row, widths)] + [row[-1]]
        print("  " + "  ".join(cells).rstrip())


def _not_from_source(review: reviews.LayoutReview) -> None:
    _section("Not from source (mapped; the document explains them)",
             sorted(review.not_in_source.items()))


def _counts(found: Found) -> str:
    return f"{len(found.roms)} ROM folders, {len(found.bios)} BIOS folders found."


def _short(commit: str | None) -> str:
    return commit[:8] if commit else "-"


def _commits(commits: dict[str, str]) -> str:
    return ", ".join(f"{repo} {commit[:8]}" for repo, commit in sorted(commits.items()))


COMMANDS = {"releases": _releases, "scan": _scan, "accept": _accept, "folders": _folders}


if __name__ == "__main__":
    sys.exit(main())
