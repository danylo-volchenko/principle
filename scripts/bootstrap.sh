#!/usr/bin/env bash
# Bootstrap the PoC workspace: check tools, clone sources, build the workbench.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
POLY="${POLY_ROOT:-$HOME/dev/poly}"
PY="${PYTHON:-python3}"
SOURCES="$POLY/sources"

say() { printf '\n== %s ==\n' "$*"; }

say "Toolchain"
"$PY" - <<'PY'
import sqlite3, sys
assert sys.version_info >= (3, 11), sys.version
con = sqlite3.connect(":memory:")
con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
print("python", sys.version.split()[0], "sqlite", sqlite3.sqlite_version, "fts5 ok")
PY
for tool in clang clang++ cmake ninja git; do
  command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 1; }
done
clang --version | head -1
cmake --version | head -1

say "Viewer libs (vendored, offline)"
mkdir -p "$ROOT/principle/static/vendor"
fetch_lib() {
  local file="$1" url="$2"
  if [ -s "$ROOT/principle/static/vendor/$file" ]; then
    echo "present: $file"
  else
    echo "fetching: $file"
    curl -fsSL --retry 2 -o "$ROOT/principle/static/vendor/$file" "$url"
  fi
}
fetch_lib vis-network.min.js https://unpkg.com/vis-network@9.1.6/standalone/umd/vis-network.min.js
fetch_lib d3.min.js https://unpkg.com/d3@7.9.0/dist/d3.min.js
fetch_lib mermaid.min.js https://unpkg.com/mermaid@11.4.1/dist/mermaid.min.js

say "Sources in $SOURCES"
mkdir -p "$SOURCES"
clone() {
  local name="$1" url="$2"
  if [ -d "$SOURCES/$name/.git" ]; then
    echo "present: $SOURCES/$name"
  else
    git clone --depth 1 "$url" "$SOURCES/$name"
  fi
}
clone cjson https://github.com/DaveGamble/cJSON.git
clone libuv https://github.com/libuv/libuv.git
clone openwrt https://github.com/openwrt/openwrt.git

say "Workbench"
if [ -d "$POLY/workbench/app" ]; then
  echo "present: $POLY/workbench/app"
else
  mkdir -p "$POLY/workbench"
  cp -R "$ROOT/examples/workbench/app" "$POLY/workbench/app"
fi
cmake -S "$POLY/workbench/app" -B "$POLY/workbench/app/build" -G Ninja \
  -DCMAKE_BUILD_TYPE=Debug -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
cmake --build "$POLY/workbench/app/build" -j4
"$POLY/workbench/app/build/principle_demo"

say "PoC tests"
cd "$ROOT"
"$PY" -m unittest discover -s tests

cat <<EOF

Bootstrap complete.
  PoC repo:   $ROOT
  Sources:    $SOURCES
  Workbench:  $POLY/workbench/app
Next: ./scripts/demo.sh  (or ./scripts/verify.sh --skip-real)
EOF
