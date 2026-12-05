#!/usr/bin/env bash
# Visual validation of the viewer: headless-Chromium renders each tab and we
# assert the DOM markers that prove the three views actually paint. Run this
# in addition to the unit tests — it is the "does it really render" check.
#
#   ./scripts/visual_check.sh            # build fixture DB, validate, screenshot
#   ./scripts/visual_check.sh --db /tmp/opencode/real4.db   # validate an existing DB
#   ./scripts/visual_check.sh --symbol demo_describe        # callflow seed (real DB)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-python3}"
PORT="${PORT:-8799}"
DB=""
SYMBOL="core_add"
while [ $# -gt 0 ]; do
  case "$1" in
    --db) DB="$2"; shift 2 ;;
    --symbol) SYMBOL="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
done

CHROME="${CHROME:-}"
if [ -z "$CHROME" ]; then
  for c in chromium chromium-browser /usr/sbin/chromium; do
    if command -v "$c" >/dev/null 2>&1; then CHROME="$c"; break; fi
  done
fi
if [ -z "$CHROME" ]; then
  echo "SKIP: no chromium found (set CHROME=... to run visual validation)" >&2
  exit 0
fi

TMP="$(mktemp -d "${TMPDIR:-/tmp}/opencode-visual.XXXXXX")"
cd "$ROOT"

if [ -z "$DB" ] || [ ! -f "$DB" ]; then
  DB="${DB:-$TMP/fixture.db}"
  echo "== build fixture DB ($DB) =="
  "$PY" -c 'from tests.support import build_fixture; build_fixture()'
  "$PY" -m principle --db "$DB" ingest \
    --repo tests/fixtures/cmake_ws/core \
    --repo tests/fixtures/cmake_ws/gen \
    --repo tests/fixtures/cmake_ws/app \
    --compile-db tests/fixtures/cmake_ws/app/build/compile_commands.json \
    --abi --jobs 4 --reset --quiet
fi

echo "== serve $DB on :$PORT =="
"$PY" -m principle --db "$DB" serve --host 127.0.0.1 --port "$PORT" &
SRV=$!
trap 'kill "$SRV" 2>/dev/null || true' EXIT

for i in $(seq 1 40); do
  if curl -fsS "http://127.0.0.1:$PORT/" >/dev/null 2>&1; then break; fi
  sleep 0.25
done

BASE="http://127.0.0.1:$PORT"
FLAGS=(--headless --no-sandbox --disable-gpu --virtual-time-budget=12000 --window-size=1600,1000)

echo "== overview tab (default) =="
"$CHROME" "${FLAGS[@]}" --dump-dom "$BASE/" > "$TMP/overview.html" 2>/dev/null
"$CHROME" "${FLAGS[@]}" --screenshot="$TMP/overview.png" "$BASE/" 2>/dev/null

echo "== graph tab =="
"$CHROME" "${FLAGS[@]}" --dump-dom "$BASE/?tab=graph" > "$TMP/graph.html" 2>/dev/null
"$CHROME" "${FLAGS[@]}" --screenshot="$TMP/graph.png" "$BASE/?tab=graph" 2>/dev/null

echo "== tree tab =="
"$CHROME" "${FLAGS[@]}" --dump-dom "$BASE/?tab=tree" > "$TMP/tree.html" 2>/dev/null
"$CHROME" "${FLAGS[@]}" --screenshot="$TMP/tree.png" "$BASE/?tab=tree" 2>/dev/null

echo "== callflow tab ($SYMBOL) =="
"$CHROME" "${FLAGS[@]}" --dump-dom "$BASE/?tab=callflow&symbol=$SYMBOL" > "$TMP/callflow.html" 2>/dev/null
"$CHROME" "${FLAGS[@]}" --screenshot="$TMP/callflow.png" "$BASE/?tab=callflow&symbol=$SYMBOL" 2>/dev/null

fail=0
check() { # check <file> <description> <grep-pattern>
  if grep -q "$3" "$1"; then
    echo "  ok: $2"
  else
    echo "  FAIL: $2 (pattern not found: $3)" >&2
    fail=1
  fi
}

check "$TMP/overview.html" "overview cards painted"  'class="ov-card"'
check "$TMP/overview.html" "overview repo list"      'class="ov-repo"'
check "$TMP/overview.html" "overview tab is active"  'id="tab-overview" class="tab active"'
check "$TMP/graph.html"   "graph tab is active"      'id="tab-graph" class="tab active"'
check "$TMP/graph.html"   "graph canvas painted"     '<canvas'
check "$TMP/graph.html"   "legend groups present"    'class="li"'
check "$TMP/graph.html"   "color-by control"         'id="color-by"'
check "$TMP/graph.html"   "resizer present"          'id="resizer"'
check "$TMP/tree.html"    "tree svg painted"         '<svg'
check "$TMP/tree.html"    "tree shows collapsed counts" 'class="cnt"'
check "$TMP/callflow.html" "callflow svg painted"    '<svg'

for f in overview graph tree callflow; do
  if [ -s "$TMP/$f.png" ]; then echo "  screenshot: $TMP/$f.png"; else echo "  FAIL: $f screenshot empty" >&2; fail=1; fi
done

echo
if [ "$fail" -ne 0 ]; then
  echo "VISUAL CHECK FAILED — DOM markers missing (see above)."
  echo "artifacts kept at: $TMP"
  exit 1
fi
echo "VISUAL CHECK PASS — overview, graph, tree, and callflow tabs all paint."
echo "artifacts: $TMP"
