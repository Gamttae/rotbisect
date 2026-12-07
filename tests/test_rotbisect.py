import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from rotbisect.core import bisect, extract_blocks, find_good, run_at, strip_prompts  # noqa: E402
from rotbisect.cli import main  # noqa: E402

README = """# demo

```python
from lib import greet
assert greet("a") == "hello a"
```

```text
not code
```

~~~sh
$ test -f marker.txt || true
~~~
"""


def sh(repo, *args):
    subprocess.run(args, cwd=repo, check=True, capture_output=True)


def commit(repo, name, text, msg):
    path = os.path.join(repo, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-q", "-m", msg)


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        sh(self.repo, "git", "init", "-q", "-b", "main")
        sh(self.repo, "git", "config", "user.email", "t@example.com")
        sh(self.repo, "git", "config", "user.name", "t")
        commit(self.repo, "README.md", README, "docs")
        commit(self.repo, "lib.py", 'def greet(n):\n    return "hello " + n\n', "add greet")
        for i in range(6):
            commit(self.repo, f"f{i}.txt", str(i), f"noise {i}")
        # breaking change: greet renamed
        commit(self.repo, "lib.py", 'def greeting(n):\n    return "hello " + n\n', "rename greet")
        for i in range(6, 9):
            commit(self.repo, f"f{i}.txt", str(i), f"noise {i}")

    def tearDown(self):
        self.tmp.cleanup()

    def revs(self):
        out = subprocess.run(["git", "rev-list", "--reverse", "HEAD"], cwd=self.repo,
                             capture_output=True, text=True).stdout.split()
        return out


class ExtractTests(unittest.TestCase):
    def test_blocks_and_langs(self):
        b = extract_blocks(README)
        self.assertEqual([x.lang for x in b], ["python", "text", "sh"])
        self.assertEqual(b[0].line, 3)
        self.assertEqual([x.runnable for x in b], [True, False, True])

    def test_longer_fence_contains_shorter(self):
        md = "````md\n```python\nx\n```\n````\n"
        b = extract_blocks(md)
        self.assertEqual(len(b), 1)
        self.assertIn("```python", b[0].text)

    def test_prompt_stripping(self):
        self.assertEqual(strip_prompts(">>> a = 1\n>>> a\n1\n", "python"), "a = 1\na\n")
        self.assertEqual(strip_prompts("$ echo hi\nhi\n", "console"), "echo hi\n")


class BisectTests(Env):
    CODE = 'from lib import greet\nassert greet("a") == "hello a"\n'

    def check(self, rev):
        return run_at(self.repo, rev, self.CODE, "python", 20)

    def test_finds_the_renaming_commit(self):
        revs = self.revs()
        res = bisect(self.repo, revs[2], "HEAD", self.check)
        subject = subprocess.run(["git", "show", "-s", "--format=%s", res.first_bad],
                                 cwd=self.repo, capture_output=True, text=True).stdout.strip()
        self.assertEqual(subject, "rename greet")
        self.assertLess(len(res.probes), 8)

    def test_fails_at_good_revision(self):
        res = bisect(self.repo, self.revs()[0], "HEAD", self.check)
        self.assertIsNone(res.first_bad)
        self.assertIn("good revision", res.note)

    def test_already_passing_at_bad(self):
        ok = lambda rev: run_at(self.repo, rev, "print(1)\n", "python", 20)
        res = bisect(self.repo, self.revs()[0], "HEAD", ok)
        self.assertIsNone(res.first_bad)
        self.assertIn("passes at the bad", res.note)

    def test_find_good_walks_back(self):
        good = find_good(self.repo, "HEAD", self.check)
        self.assertIsNotNone(good)
        self.assertTrue(self.check(good).ok)

    def test_non_monotonic_history_returns_a_real_flip(self):
        from rotbisect.core import Probe, rev_list
        revs = rev_list(self.repo, self.revs()[0], "HEAD")
        fails = {revs[1], revs[3], revs[4], revs[-1]}  # pass, fail, pass, fail, fail, ..., fail
        check = lambda rev: Probe(rev, rev not in fails, "")
        res = bisect(self.repo, self.revs()[0], "HEAD", check)
        self.assertIn(res.first_bad, fails)
        self.assertNotIn(res.last_good, fails)
        # first_bad directly follows last_good in first-parent order
        order = [self.revs()[0]] + revs
        self.assertEqual(order.index(res.first_bad), order.index(res.last_good) + 1)

    def test_timeout_is_a_failure(self):
        p = run_at(self.repo, "HEAD", "import time\ntime.sleep(5)\n", "python", 0.5)
        self.assertFalse(p.ok)
        self.assertIn("timed out", p.output)

    def test_shell_snippet(self):
        p = run_at(self.repo, "HEAD", "test -f lib.py\n", "sh", 20)
        self.assertFalse(p.ok)  # the snippet runs in an empty cwd, not in the checkout
        p = run_at(self.repo, "HEAD", 'test -f "$ROTBISECT_TREE/lib.py"\n', "sh", 20)
        self.assertTrue(p.ok)


class CliTests(Env):
    def run_cli(self, *args):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--repo", self.repo, *args])
        return code, buf.getvalue()

    def test_list(self):
        code, out = self.run_cli("--list")
        self.assertEqual(code, 0)
        self.assertIn("[0] line 3 python", out)
        self.assertNotIn("text", out)

    def test_end_to_end_auto_good(self):
        code, out = self.run_cli("--block", "0", "--snippet-rev", self.revs()[2])
        self.assertEqual(code, 1)
        self.assertIn("rename greet", out)
        self.assertIn("lib.py", out)
        self.assertIn("ImportError", out)

    def test_missing_block_is_error(self):
        self.assertEqual(self.run_cli("--block", "9")[0], 2)


if __name__ == "__main__":
    unittest.main()
