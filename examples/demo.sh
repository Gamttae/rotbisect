#!/usr/bin/env bash
# Builds a throwaway repo whose README example breaks at one commit, then runs rotbisect on it.
set -e
here="$(cd "$(dirname "$0")/.." && pwd)"
d="$(mktemp -d)"; trap 'rm -rf "$d"' EXIT; cd "$d"
git init -q -b main; git config user.email d@example.com; git config user.name demo
cat > README.md <<'MD'
# tinylib

```python
from tinylib import slugify
assert slugify("Hello World") == "hello-world"
```
MD
mkdir tinylib
echo 'def slugify(s): return s.lower().replace(" ", "-")' > tinylib/__init__.py
git add -A; git commit -qm "first release"
for i in 1 2 3 4 5 6; do echo "# $i" >> notes.txt; git add -A; git commit -qm "work $i"; done
echo 'def slugify(s, sep): return s.lower().replace(" ", sep)' > tinylib/__init__.py
git commit -qam "make separator configurable"
for i in 7 8 9; do echo "# $i" >> notes.txt; git add -A; git commit -qm "work $i"; done
PYTHONPATH="$here" python3 -m rotbisect --list
echo ---
PYTHONPATH="$here" python3 -m rotbisect --block 0 || true
