"""Core logic: extract README code blocks, run one at a commit, bisect."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

FENCE = re.compile(r"^(?P<ind> {0,3})(?P<fence>`{3,}|~{3,})[ \t]*(?P<info>[^\n`]*)$")
PY = {"python", "py", "python3", "pycon"}
SH = {"sh", "bash", "shell", "console", "zsh"}


class RotError(Exception):
    pass


@dataclass
class Block:
    index: int
    lang: str
    line: int
    text: str

    @property
    def runnable(self) -> bool:
        return self.lang in PY or self.lang in SH


def extract_blocks(markdown: str) -> list[Block]:
    """Return fenced code blocks in order. Indented and unfenced code is ignored."""
    blocks: list[Block] = []
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        m = FENCE.match(lines[i])
        if not m:
            i += 1
            continue
        fence = m.group("fence")
        lang = (m.group("info").split() or [""])[0].lower().strip("{}.")
        start = i
        body: list[str] = []
        i += 1
        while i < len(lines):
            line = lines[i].strip()
            if line.startswith(fence[0] * len(fence)) and set(line) <= {fence[0]}:
                break
            body.append(lines[i])
            i += 1
        blocks.append(Block(len(blocks), lang, start + 1, "\n".join(body) + "\n"))
        i += 1
    return blocks


def strip_prompts(text: str, lang: str) -> str:
    """Turn `>>> x` doctest style or `$ cmd` console style into plain code.

    Output lines (anything without a prompt) are dropped when prompts are present.
    """
    lines = text.splitlines()
    if lang == "pycon" or any(l.startswith(">>> ") for l in lines):
        out = []
        for line in lines:
            if line.startswith((">>> ", "... ")):
                out.append(line[4:])
            elif line in (">>>", "..."):
                out.append("")
        return "\n".join(out) + "\n"
    if lang in SH and any(l.startswith("$ ") for l in lines):
        return "\n".join(l[2:] for l in lines if l.startswith("$ ")) + "\n"
    return text if text.endswith("\n") else text + "\n"


def git(repo: str, *args: str, check: bool = True) -> str:
    p = subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if check and p.returncode != 0:
        raise RotError(f"git {' '.join(args)} failed: {p.stderr.strip()}")
    return p.stdout


def rev_list(repo: str, good: str, bad: str) -> list[str]:
    """First-parent commits after `good` up to `bad`, oldest first."""
    out = git(repo, "rev-list", "--first-parent", "--reverse", f"{good}..{bad}")
    return out.split()


def file_at(repo: str, rev: str, path: str) -> str:
    return git(repo, "show", f"{rev}:{path}")


@dataclass
class Probe:
    rev: str
    ok: bool
    output: str
    skipped: bool = False


def run_at(repo: str, rev: str, code: str, lang: str, timeout: float, pythonpath: bool = True) -> Probe:
    """Check out `rev` in a throwaway worktree and run the snippet from an empty cwd."""
    tmp = tempfile.mkdtemp(prefix="rotbisect-")
    tree = os.path.join(tmp, "tree")
    cwd = os.path.join(tmp, "cwd")
    os.makedirs(cwd)
    try:
        git(repo, "worktree", "add", "--detach", "-f", tree, rev)
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        if pythonpath:
            paths = [tree] + ([os.path.join(tree, "src")] if os.path.isdir(os.path.join(tree, "src")) else [])
            env["PYTHONPATH"] = os.pathsep.join(paths)
        env["ROTBISECT_TREE"] = tree
        if lang in SH:
            script = os.path.join(cwd, "snippet.sh")
            cmd = ["bash", script]
        else:
            script = os.path.join(cwd, "snippet.py")
            cmd = [sys.executable, script]
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(code)
        if lang in SH:
            env["PATH"] = tree + os.pathsep + env.get("PATH", "")
        try:
            p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=timeout)
            return Probe(rev, p.returncode == 0, (p.stdout + p.stderr).strip())
        except subprocess.TimeoutExpired:
            return Probe(rev, False, f"timed out after {timeout}s")
    finally:
        subprocess.run(["git", "-C", repo, "worktree", "remove", "--force", tree],
                       capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)


@dataclass
class Result:
    first_bad: str | None
    last_good: str | None
    probes: list[Probe] = field(default_factory=list)
    note: str = ""


def bisect(repo: str, good: str, bad: str, check) -> Result:
    """Binary search first-parent history. `check(rev) -> Probe`. Assumes one flip good -> bad."""
    revs = rev_list(repo, good, bad)
    probes: list[Probe] = []
    if not revs:
        raise RotError(f"no commits between {good} and {bad}")
    g = check(git(repo, "rev-parse", good).strip())
    probes.append(g)
    if not g.ok:
        return Result(None, None, probes, f"the example already fails at the good revision {good}")
    b = check(revs[-1])
    probes.append(b)
    if b.ok:
        return Result(None, revs[-1], probes, "the example passes at the bad revision, nothing to find")
    lo, hi = -1, len(revs) - 1  # revs[lo] good (or the good rev), revs[hi] bad
    while hi - lo > 1:
        mid = (lo + hi) // 2
        p = check(revs[mid])
        probes.append(p)
        if p.ok:
            lo = mid
        else:
            hi = mid
    last_good = revs[lo] if lo >= 0 else git(repo, "rev-parse", good).strip()
    return Result(revs[hi], last_good, probes)


def find_good(repo: str, bad: str, check, max_steps: int = 12) -> str | None:
    """Walk back 1, 2, 4, 8... first-parent commits from `bad` until the example passes."""
    revs = git(repo, "rev-list", "--first-parent", bad).split()
    step = 1
    for _ in range(max_steps):
        if step >= len(revs):
            step = len(revs) - 1
        if step < 0:
            return None
        if check(revs[step]).ok:
            return revs[step]
        if step == len(revs) - 1:
            return None
        step *= 2
    return None
