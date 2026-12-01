#!/usr/bin/env bash
# Core verification: schema, cmake discovery, clang AST, includes, determinism, CLI.
# Prints PASS/FAIL and exits non-zero on any failure.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 2

FAIL=0
say() { printf '%s\n' "$*"; }

say "== syntax =="
if python3 -m py_compile principle/*.py principle/ingest/*.py; then
  say "syntax: PASS"
else
  say "syntax: FAIL"
  FAIL=1
fi

say "== fixture build =="
if python3 -c "from tests.support import build_fixture; print(build_fixture())"; then
  say "fixture: PASS"
else
  say "fixture: FAIL"
  FAIL=1
fi

say "== tests =="
if python3 -m unittest tests.test_db tests.test_clang tests.test_determinism tests.test_cli; then
  say "tests: PASS"
else
  say "tests: FAIL"
  FAIL=1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

DB_A="$TMP/a.db"
DB_B="$TMP/b.db"
REPOS="--repo tests/fixtures/cmake_ws/core --repo tests/fixtures/cmake_ws/gen --repo tests/fixtures/cmake_ws/app"

say "== ingest twice =="
if ! python3 -m principle --db "$DB_A" --json ingest $REPOS --jobs 4 > "$TMP/a.json"; then
  say "ingest A: FAIL"
  FAIL=1
fi
if ! python3 -m principle --db "$DB_B" --json ingest $REPOS --jobs 4 > "$TMP/b.json"; then
  say "ingest B: FAIL"
  FAIL=1
fi

HASH_A="$(python3 -c "import json,sys; print(json.load(open('$TMP/a.json'))['graph_hash'])")"
HASH_B="$(python3 -c "import json,sys; print(json.load(open('$TMP/b.json'))['graph_hash'])")"
if [ -z "$HASH_A" ] || [ -z "$HASH_B" ]; then
  say "determinism: FAIL (missing graph hash)"
  FAIL=1
elif [ "${#HASH_A}" -ne 64 ] || [ "${#HASH_B}" -ne 64 ]; then
  say "determinism: FAIL (invalid hash length)"
  FAIL=1
elif [ "$HASH_A" = "$HASH_B" ]; then
  say "determinism: PASS ($HASH_A)"
else
  say "determinism: FAIL ($HASH_A != $HASH_B)"
  FAIL=1
fi

say "== evidence =="
CALLS="$(sqlite3 "$DB_A" "SELECT e.file||':'||e.line||' '||s.qname||' -> '||d.qname FROM edges e JOIN nodes s ON s.id=e.src JOIN nodes d ON d.id=e.dst WHERE e.kind='CALLS' AND s.qname='app:::main' AND d.qname='core:::core_add';")"
DEFINES="$(sqlite3 "$DB_A" "SELECT e.file||':'||e.line||' '||d.qname FROM edges e JOIN nodes d ON d.id=e.dst WHERE e.kind='DEFINES' AND d.qname='core:::core_add';")"
say "CALLS   $CALLS"
say "DEFINES $DEFINES"
if [ -n "$CALLS" ] && [ -n "$DEFINES" ]; then
  say "evidence: PASS"
else
  say "evidence: FAIL"
  FAIL=1
fi

if [ "$FAIL" -eq 0 ]; then
  say "RESULT: PASS"
  exit 0
fi
say "RESULT: FAIL"
exit 1
