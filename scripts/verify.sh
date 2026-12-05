#!/usr/bin/env bash
# Full local verification: unit tests + determinism + optional real-data smoke.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-python3}"
TMP="${TMPDIR:-/tmp}/opencode/principle-verify"
mkdir -p "$TMP"
cd "$ROOT"

echo "== Unit tests =="
"$PY" -m unittest discover -s tests || { echo "RESULT: FAIL"; exit 1; }

echo "== Determinism =="
A="$TMP/det-a.db"
B="$TMP/det-b.db"
rm -f "$A" "$B"
for db in "$A" "$B"; do
  "$PY" -m principle --db "$db" ingest \
    --repo tests/fixtures/cmake_ws/core \
    --repo tests/fixtures/cmake_ws/gen \
    --repo tests/fixtures/cmake_ws/app \
    --compile-db tests/fixtures/cmake_ws/app/build/compile_commands.json \
    --jobs 4 --reset --quiet || { echo "RESULT: FAIL"; exit 1; }
done
HASH_A="$("$PY" -m principle --db "$A" --json status | "$PY" -c 'import json,sys;print(json.load(sys.stdin)["stats"]["graph_hash"])')"
HASH_B="$("$PY" -m principle --db "$B" --json status | "$PY" -c 'import json,sys;print(json.load(sys.stdin)["stats"]["graph_hash"])')"
[ "$HASH_A" = "$HASH_B" ] || { echo "FAIL: graph hash differs: $HASH_A != $HASH_B"; exit 1; }
echo "PASS: graph hash $HASH_A"

if [ "${1:-}" != "--skip-real" ] && [ -d "$HOME/dev/poly/sources/openwrt" ]; then
  echo "== Real smoke =="
  scripts/real_smoke.sh || { echo "RESULT: FAIL"; exit 1; }
else
  echo "SKIP: real smoke (missing sources or --skip-real)"
fi

echo "RESULT: PASS"
