#!/usr/bin/env bash
# Fast demo on the bundled fixture; --real adds the multi-repo workbench.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-python3}"
POLY="${POLY_ROOT:-$HOME/dev/poly}"
TMP="${TMPDIR:-/tmp}/opencode/principle-demo"
mkdir -p "$TMP"
cd "$ROOT"

DB="$TMP/fixture.db"
"$PY" -c 'from tests.support import build_fixture; build_fixture()'
"$PY" -m principle --db "$DB" ingest \
  --repo tests/fixtures/cmake_ws/core \
  --repo tests/fixtures/cmake_ws/gen \
  --repo tests/fixtures/cmake_ws/app \
  --compile-db tests/fixtures/cmake_ws/app/build/compile_commands.json \
  --abi --jobs 4 --reset --quiet

section() { printf '\n== %s ==\n' "$*"; }

section "Definition"
"$PY" -m principle --db "$DB" def core_add

section "References"
"$PY" -m principle --db "$DB" refs core_add

section "Impact (depth 2)"
"$PY" -m principle --db "$DB" impact core_scale --depth 2

section "Context pack"
"$PY" -m principle --db "$DB" context --symbol core_add --budget 300

section "Token benchmark"
"$PY" -m principle --db "$DB" bench --task core_add --budget 300

section "ABI"
ABI="$TMP/abi-v1.json"
"$PY" -m principle --db "$DB" abi snapshot --out "$ABI"

if [ "${1:-}" = "--real" ]; then
  WB="$POLY/workbench/app"
  [ -f "$WB/build/compile_commands.json" ] || {
    echo "run scripts/bootstrap.sh first" >&2
    exit 1
  }
  RDB="$TMP/real.db"
  section "Real multi-repo ingest"
  "$PY" -m principle --db "$RDB" ingest \
    --repo "$WB" --repo "$POLY/sources/cjson" --repo "$POLY/sources/libuv" \
    --compile-db "$WB/build/compile_commands.json" --abi --jobs 4 --reset --quiet
  section "Cross-repo definition"
  "$PY" -m principle --db "$RDB" def cJSON_CreateObject
  section "Cross-repo references"
  "$PY" -m principle --db "$RDB" refs demo_describe
  section "ABI layout"
  "$PY" -m principle --db "$RDB" abi snapshot --out "$TMP/abi-real.json"
  echo "snapshot: $TMP/abi-real.json"
fi

cat <<EOF

Demo complete. DBs and snapshots: $TMP
Try the viewer:  $PY -m principle --db $DB serve --port 8765
Try MCP:         $PY -m principle --db $DB mcp
Try LSP:         $PY -m principle --db $DB lsp
EOF
