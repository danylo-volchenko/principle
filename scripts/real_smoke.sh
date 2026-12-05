#!/usr/bin/env bash
# Real-data smoke: OpenWrt package graph + multi-repo CMake/clang graph.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
POLY="${POLY_ROOT:-$HOME/dev/poly}"
OPENWRT="$POLY/sources/openwrt"
CJSON="$POLY/sources/cjson"
LIBUV="$POLY/sources/libuv"
WB="$POLY/workbench/app"
TMP="${TMPDIR:-/tmp}/opencode/principle-smoke"
mkdir -p "$TMP"
PY="${PYTHON:-python3}"

fail() { echo "FAIL: $*" >&2; exit 1; }
ok() { echo "PASS: $*"; }

for path in "$OPENWRT" "$CJSON" "$LIBUV" "$WB"; do
  [ -d "$path" ] || fail "missing $path (set POLY_ROOT or clone sources)"
done

echo "== OpenWrt package graph =="
OW_DB="$TMP/openwrt.db"
start=$(date +%s)
"$PY" -m principle --db "$OW_DB" ingest --repo "$OPENWRT" --reset --quiet \
  || fail "openwrt ingest"
elapsed=$(( $(date +%s) - start ))
OW_JSON="$("$PY" -m principle --db "$OW_DB" --json status)" || fail "openwrt status"
export OW_JSON ELAPSED="$elapsed"
"$PY" - <<'PY' || exit 1
import json, os
payload = json.loads(os.environ["OW_JSON"])
elapsed = int(os.environ["ELAPSED"])
stats = payload["stats"]
meta = payload["meta"]["openwrt"]
packages = stats["kinds"].get("package", 0)
deps = stats["edge_kinds"].get("DEPENDS_ON", 0)
assert packages >= 800, packages
assert deps >= 300, deps
assert meta["files_scanned"] >= 300, meta
assert elapsed < 30, elapsed
print(f"PASS: openwrt packages={packages} dep_edges={deps} files={meta['files_scanned']} time={elapsed}s")
PY
for pkg in busybox base-files libubox; do
  "$PY" -m principle --db "$OW_DB" --json search "$pkg" 2>/dev/null | grep -q "\"$pkg\"" \
    || fail "missing package $pkg"
done
ok "busybox/base-files/libubox present"

echo "== Build workbench =="
if [ ! -f "$WB/build/compile_commands.json" ]; then
  cmake -S "$WB" -B "$WB/build" -G Ninja -DCMAKE_BUILD_TYPE=Debug \
    -DCMAKE_EXPORT_COMPILE_COMMANDS=ON || fail "cmake configure"
  cmake --build "$WB/build" -j4 || fail "workbench build"
fi
"$WB/build/principle_demo" || fail "workbench demo run"

echo "== Multi-repo CMake/clang graph =="
APP_DB="$TMP/workbench.db"
start=$(date +%s)
"$PY" -m principle --db "$APP_DB" ingest \
  --repo "$WB" --repo "$CJSON" --repo "$LIBUV" \
  --compile-db "$WB/build/compile_commands.json" --abi --jobs 4 --reset --quiet \
  || fail "workbench ingest"
elapsed=$(( $(date +%s) - start ))
APP_JSON="$("$PY" -m principle --db "$APP_DB" --json status)" || fail "workbench status"
export APP_JSON ELAPSED="$elapsed"
"$PY" - <<'PY' || exit 1
import json, os
payload = json.loads(os.environ["APP_JSON"])
elapsed = int(os.environ["ELAPSED"])
stats = payload["stats"]
ast = payload["meta"]["ingest_stats"]
assert ast["tus_ok"] == ast["translation_units"], ast
assert ast["symbols"] >= 1500, ast
assert ast["abi_records"] > 100, ast
assert stats["edge_kinds"].get("CALLS", 0) > 100, stats
print(f"PASS: workbench tus={ast['tus_ok']}/{ast['translation_units']} symbols={ast['symbols']} abi={ast['abi_records']} calls={stats['edge_kinds']['CALLS']} time={elapsed}s")
PY
"$PY" -m principle --db "$APP_DB" --json def cJSON_CreateObject \
  | grep -q '"repo":"cjson"' || fail "cross-repo definition"
"$PY" -m principle --db "$APP_DB" --json refs demo_describe \
  | grep -q 'app:main' || fail "cross-repo callers"
"$PY" -m principle --db "$APP_DB" --json context --symbol demo_describe --budget 2000 \
  | grep -q 'cJSON_CreateObject' || fail "context does not reach cJSON"
ok "cross-repo definition/references/context"

echo
echo "REAL SMOKE: PASS"
