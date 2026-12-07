from __future__ import annotations

import argparse
import sys

from . import __version__
from .core import (RotError, bisect, extract_blocks, file_at, find_good, git, run_at,
                   strip_prompts)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="rotbisect",
                                description="Find the commit that broke a code example in your README.")
    p.add_argument("--repo", default=".", help="git repository (default: .)")
    p.add_argument("--readme", default="README.md", help="markdown file holding the example")
    p.add_argument("--block", type=int, help="index of the fenced block to run (see --list)")
    p.add_argument("--list", action="store_true", help="list the runnable blocks and exit")
    p.add_argument("--good", help="a revision where the example worked (default: walk back to find one)")
    p.add_argument("--bad", default="HEAD", help="a revision where it fails (default: HEAD)")
    p.add_argument("--snippet-rev", help="take the README from this revision (default: the good one)")
    p.add_argument("--timeout", type=float, default=30.0, help="seconds per run (default: 30)")
    p.add_argument("--no-pythonpath", action="store_true", help="do not put the checkout on PYTHONPATH")
    p.add_argument("--version", action="version", version=__version__)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return run(a)
    except RotError as e:
        print(f"rotbisect: {e}", file=sys.stderr)
        return 2


def run(a) -> int:
    bad = git(a.repo, "rev-parse", a.bad).strip()
    src_rev = a.snippet_rev or a.good or bad
    blocks = [b for b in extract_blocks(file_at(a.repo, src_rev, a.readme)) if b.runnable]
    if a.list or a.block is None:
        for b in blocks:
            first = next((l for l in b.text.splitlines() if l.strip()), "")
            print(f"[{b.index}] line {b.line} {b.lang}: {first[:60]}")
        if not blocks:
            print("no runnable python/sh blocks found")
        if not a.list:
            print("\npick one with --block N", file=sys.stderr)
        return 0 if a.list else 2
    chosen = [b for b in blocks if b.index == a.block]
    if not chosen:
        raise RotError(f"no runnable block with index {a.block}; try --list")
    blk = chosen[0]
    code = strip_prompts(blk.text, blk.lang)

    def check(rev: str):
        return run_at(a.repo, rev, code, blk.lang, a.timeout, not a.no_pythonpath)

    good = a.good
    if not good:
        print("looking for a revision where the example works...")
        good = find_good(a.repo, bad, check)
        if not good:
            print("could not find a passing revision in the walked history; pass --good", file=sys.stderr)
            return 2
        print(f"  works at {good[:10]}")
    res = bisect(a.repo, good, bad, check)
    if res.first_bad is None:
        print(f"nothing to bisect: {res.note}")
        if res.probes and not res.probes[0].ok:
            print(res.probes[0].output[-600:])
        return 1
    subj = git(a.repo, "show", "-s", "--format=%h %an, %ad%n    %s", "--date=short", res.first_bad).rstrip()
    print(f"first bad commit ({len(res.probes)} runs):\n  {subj}")
    print(f"last good: {res.last_good[:10]}")
    fail = next(p for p in res.probes if p.rev == res.first_bad)
    tail = "\n".join(fail.output.splitlines()[-6:])
    print("failure there:\n" + "\n".join("  " + l for l in tail.splitlines()))
    print(git(a.repo, "show", "--stat", "--format=", res.first_bad).rstrip())
    return 1
