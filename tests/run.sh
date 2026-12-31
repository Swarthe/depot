#!/usr/bin/env bash
# Run every test in its own process, a few at a time.
cd "$(dirname "$0")/.." || exit 1
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src
names=$(python - <<'P'
import unittest

def names(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from names(t)
        else:
            yield t.id()

tests = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
print("\n".join(names(tests)))
P
)
results=$(mktemp)
xargs -P "${JOBS:-6}" -I{} bash -c '
    log=$(mktemp)
    if python -m unittest {} >"$log" 2>&1; then echo "ok    {}"
    else echo "FAIL  {}"; tail -n 25 "$log"; fi
    rm "$log"' <<<"$names" | tee "$results"
passed=$(grep -c "^ok " "$results")
total=$(wc -l <<<"$names")
rm "$results"
echo "$passed of $total passed"
[ "$passed" = "$total" ]
