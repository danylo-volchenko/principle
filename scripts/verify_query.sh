#!/usr/bin/env bash
# Iteration 4 verification: queries, impact, context, benchmark, ABI snapshot/diff.
# Prints PASS/FAIL and exits non-zero on any failure. No network, no pip.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 2
WS="$ROOT/tests/fixtures/cmake_ws"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

FAIL=0
say() { printf '%s\n' "$*"; }

say "== syntax =="
if python3 -m py_compile principle/*.py principle/ingest/*.py; then
  say "syntax: PASS"
else
  say "syntax: FAIL"
  FAIL=1
fi

say "== tests =="
if python3 -m unittest tests.test_db tests.test_clang tests.test_determinism tests.test_cli \
    tests.test_query tests.test_abi tests.test_bench; then
  say "tests: PASS"
else
  say "tests: FAIL"
  FAIL=1
fi

say "== fixture build =="
if python3 -c "from tests.support import build_fixture; print(build_fixture())" >/dev/null; then
  say "fixture: PASS"
else
  say "fixture: FAIL"
  FAIL=1
fi

DB="$TMP/graph.db"
REPOS="--repo tests/fixtures/cmake_ws/core --repo tests/fixtures/cmake_ws/gen --repo tests/fixtures/cmake_ws/app"

say "== fixture ingest =="
if ! python3 -m principle --db "$DB" --json ingest $REPOS --jobs 4 > "$TMP/ingest.json"; then
  say "ingest: FAIL"
  FAIL=1
else
  say "ingest: PASS $(python3 -c "import json;d=json.load(open('$TMP/ingest.json'));print('nodes=%d edges=%d symbols=%d'%(d['nodes'],d['edges'],d['symbols']))")"
fi

say "== impact =="
IMPACT="$(python3 -m principle --db "$DB" --json impact core_scale --depth 2)"
IMPACT_LINES="$(python3 -c "import json,sys;d=json.loads(sys.argv[1]);print('\n'.join('%s %s'%(r['distance'],r['node']['qname']) for r in d['results']))" "$IMPACT")"
if printf '%s' "$IMPACT_LINES" | grep -q '^1 core:::core_add$' \
   && printf '%s' "$IMPACT_LINES" | grep -q '^2 app:::main$'; then
  say "impact: PASS"
else
  say "impact: FAIL"
  FAIL=1
fi
printf '%s\n' "$IMPACT_LINES" | sed 's/^/  /'

say "== context =="
CTX="$(cd "$WS" && PYTHONPATH="$ROOT" python3 -m principle --db "$DB" --json context --symbol core_add --budget 300)"
CTX_LINE="$(python3 -c "import json,sys;d=json.loads(sys.argv[1]);print('estimated=%d baseline=%d files=%d reduction=%s'%(d['estimated_tokens'],d['baseline_tokens'],len(d['files']),d['reduction_pct']))" "$CTX")"
if python3 -c "import json,sys;d=json.loads(sys.argv[1]);sys.exit(0 if d['seeds'] and d['snippets'] and d['estimated_tokens']<=300 and d['baseline_tokens']>0 else 1)" "$CTX"; then
  say "context: PASS $CTX_LINE"
else
  say "context: FAIL $CTX_LINE"
  FAIL=1
fi

say "== bench =="
BENCH="$(cd "$WS" && PYTHONPATH="$ROOT" python3 -m principle --db "$DB" --json bench --task "core_add helper config")"
BENCH_LINE="$(python3 -c "import json,sys;d=json.loads(sys.argv[1]);print('graph=%d baseline=%d reduction=%s%%'%(d['graph']['tokens'],d['baseline']['tokens'],d['reduction_pct']))" "$BENCH")"
if python3 -c "import json,sys;d=json.loads(sys.argv[1]);sys.exit(0 if d['graph']['tokens']<d['baseline']['tokens'] else 1)" "$BENCH"; then
  say "bench: PASS $BENCH_LINE"
else
  say "bench: FAIL $BENCH_LINE"
  FAIL=1
fi

say "== abi =="
for variant in abi_v1 abi_v2; do
  repo="$ROOT/tests/fixtures/$variant/abi"
  if [ ! -f "$repo/build/compile_commands.json" ]; then
    cmake -S "$repo" -B "$repo/build" -G Ninja -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
      -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ >/dev/null
  fi
  if ! python3 -m principle --db "$TMP/$variant.db" --json ingest --repo "$repo" \
      --compile-db "$repo/build/compile_commands.json" --abi --jobs 2 > "$TMP/$variant.json"; then
    say "ingest $variant: FAIL"
    FAIL=1
  fi
done
python3 -m principle --db "$TMP/abi_v1.db" abi snapshot --out "$TMP/abi_v1.json" --repo abi >/dev/null
ABI_DIFF="$(python3 -m principle --db "$TMP/abi_v2.db" --json abi diff --baseline "$TMP/abi_v1.json" --repo abi)"
ABI_LINE="$(python3 -c "import json,sys;d=json.loads(sys.argv[1]);b=[x for x in d['breaking'] if x['change']=='sizeof'];print((b[0]['qname']+' sizeof '+str(b[0]['from'])+' -> '+str(b[0]['to'])) if b else 'none')" "$ABI_DIFF")"
if python3 -c "import json,sys;d=json.loads(sys.argv[1]);sys.exit(0 if any(x['change']=='sizeof' for x in d['breaking']) and d['compatible'] else 1)" "$ABI_DIFF"; then
  say "abi diff: PASS $ABI_LINE"
else
  say "abi diff: FAIL $ABI_LINE"
  FAIL=1
fi

if [ "$FAIL" -eq 0 ]; then
  say "RESULT: PASS"
  exit 0
fi
say "RESULT: FAIL"
exit 1
