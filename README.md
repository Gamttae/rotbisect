# rotbisect

Your README says `from tinylib import slugify` works. It stopped working some time ago. Which commit did that?

`rotbisect` takes a fenced code block from a markdown file, runs it against old checkouts, and binary-searches the history for the first commit where it fails. Python 3.11+, standard library only, needs `git`.

```
$ python -m rotbisect --list
[0] line 3 python: from tinylib import slugify
$ python -m rotbisect --block 0
looking for a revision where the example works...
  works at c046dd040c
first bad commit (4 runs):
  9ce7291 demo, 2026-12-08
    make separator configurable
last good: c046dd040c
failure there:
  Traceback (most recent call last):
    File "snippet.py", line 2, in <module>
      assert slugify("Hello World") == "hello-world"
  TypeError: slugify() missing 1 required positional argument: 'sep'
 tinylib/__init__.py | 2 +-
```

That output comes from `examples/demo.sh`, which builds a throwaway 11-commit repo. It is a synthetic demo. I have not yet run this on a large real project.

## How it works

- Picks block `--block N` from `--readme` (default `README.md`). Only `python`/`py`/`pycon` and `sh`/`bash`/`console` blocks run. `>>>` and `$ ` prompts are stripped, output lines dropped.
- For each probe it makes a detached `git worktree` at that commit, writes the snippet into an empty temp directory and runs it there with the checkout (and `src/` if present) on `PYTHONPATH`. Exit code 0 is a pass. A timeout counts as a fail.
- Without `--good` it walks back 1, 2, 4, 8... first-parent commits from `--bad` (default `HEAD`) until the example passes, then bisects.
- The README text is taken from the good revision by default (`--snippet-rev` overrides), so you test what the docs promised then, not today's rewritten example.
- Exit codes: 1 = a first bad commit was found or nothing to bisect, 2 = usage or git error.

## Limits, said plainly

- It assumes one pass-to-fail flip. If an example fails, passes, then fails, you get one real flip (a commit that fails right after one that passes), not necessarily the earliest. Tested in `test_non_monotonic_history_returns_a_real_flip`.
- Only `--first-parent` history. Merge commits count as one step.
- Dependencies come from your current environment. Old commits that need old dependencies will fail for that reason. Pin your environment first.
- Snippets that need network, secrets or a database will fail everywhere. Check with `--good` first.
- No sandbox. It runs the snippet from your README, so only run repos you trust.
- The snippet runs from an empty directory, so examples that read files from the repo root will fail. Use `$ROTBISECT_TREE` (shell and Python via `os.environ`) to reach the checkout.

## Prior art (checked 2026-12-08)

`git bisect run` does the search but you write the test script yourself. Tools that run README examples exist but, as far as I could find, answer a different question: [snippetproof](https://github.com/xufei547/snippetproof) (CI action that runs markdown examples), [staleproof](https://github.com/rajkaria/staleproof) (before/after check per PR) and [kibble](https://github.com/dcadolph/kibble) (replays docs in a clean container). I found none that bisects history to the first commit that broke a doc example. I may have missed one.

## Develop

```
python -m unittest discover -s tests -v
bash examples/demo.sh
```

MIT.
