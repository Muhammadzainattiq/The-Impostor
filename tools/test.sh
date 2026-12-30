#!/usr/bin/env bash
# Runs all the tests side by side. Each Python group starts its own small Postgres. No AI is called.
cd "$(dirname "$0")/.." || exit 1
python="${PYTHON:-.venv/bin/python}"
[ -x "$python" ] || python=python3
out="$(mktemp -d)"
run() { "${@:2}" >"$out/$1" 2>&1; echo $? >"$out/$1.code"; }
pytest() { run "$1" "$python" -m pytest -q --tb=short --show-capture=no -p no:cacheprovider "${@:2}"; }
pytest parts tests --ignore=tests/test_round.py &
pytest rounds tests/test_round.py --deselect tests/test_round.py::test_a_crash_at_any_point_changes_nothing &
pytest crash-call "tests/test_round.py::test_a_crash_at_any_point_changes_nothing[at_call]" &
pytest crash-write "tests/test_round.py::test_a_crash_at_any_point_changes_nothing[at_write]" &
run page node --test --test-reporter=spec tests/story.test.mjs tests/word.test.mjs tests/report.test.mjs tests/gate.test.mjs &
wait
failed=0
for group in parts rounds crash-call crash-write page; do
  code="$(cat "$out/$group.code")"
  if [ "$code" = 0 ]; then
    echo "ok      $group: $(grep -E "passed|^ℹ pass" "$out/$group" | tail -1)"
  else
    failed=1
    echo "FAILED  $group"
    grep -E "^(E |FAILED|ERROR|tests/.*Error)|✖|AssertionError|command not found" -m 40 "$out/$group" | cut -c1-300
  fi
done
exit $failed
