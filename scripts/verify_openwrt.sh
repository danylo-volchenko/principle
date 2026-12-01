#!/usr/bin/env bash
# Verify the static OpenWrt connector against a real OpenWrt clone.
#
# Usage: scripts/verify_openwrt.sh [OPENWRT_ROOT]
# Exits non-zero when an assertion or the time budget fails.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(dirname "$here")"
openwrt_root="${1:-$HOME/dev/poly/sources/openwrt}"

export PYTHONPATH="$repo_root${PYTHONPATH:+:$PYTHONPATH}"

python3 - "$openwrt_root" <<'PY'
import sys
import time
from pathlib import Path

from principle.ingest.openwrt import is_openwrt_repo, parse_openwrt_repo

root = Path(sys.argv[1])
if not is_openwrt_repo(root):
    print(f"FAIL: not an OpenWrt tree: {root}")
    raise SystemExit(1)

started = time.perf_counter()
result = parse_openwrt_repo(root)
elapsed = time.perf_counter() - started
stats = result.stats

print(
    "openwrt: "
    f"packages={stats['packages']} "
    f"targets={stats['targets']} "
    f"dep_edges={stats['dep_edges']} "
    f"unresolved={stats['unresolved_deps']} "
    f"provides={stats['provides_edges']} "
    f"files={stats['files_scanned']} "
    f"seconds={elapsed:.3f}"
)

failures = []
if stats["packages"] < 800:
    failures.append(f"packages {stats['packages']} < 800")
if stats["dep_edges"] < 300:
    failures.append(f"dep_edges {stats['dep_edges']} < 300")
if stats["targets"] < 300:
    failures.append(f"targets {stats['targets']} < 300")
if elapsed >= 15:
    failures.append(f"elapsed {elapsed:.3f}s >= 15s")

by_name = {node.name: node for node in result.nodes if node.kind == "package"}
ids = {node.id: node for node in result.nodes}
for required in ("base-files", "busybox", "libubox"):
    if required not in by_name:
        failures.append(f"missing package {required}")

deps_by_src = {}
for edge in result.edges:
    if edge.kind != "DEPENDS_ON":
        continue
    src = ids.get(edge.src)
    dst = ids.get(edge.dst)
    if src is not None and dst is not None:
        deps_by_src.setdefault(src.name, []).append(dst.name)
if not any(deps_by_src.get(name) for name in ("base-files", "busybox", "libubox")):
    failures.append("none of base-files/busybox/libubox has DEPENDS_ON edges")

busybox_deps = deps_by_src.get("busybox", [])
print(f"busybox DEPENDS_ON: {', '.join(sorted(busybox_deps)) or '(none)'}")
linux_firmware = [
    node.name
    for node in result.nodes
    if node.kind == "package" and "linux-firmware" in (node.file or "")
]
print(f"linux-firmware packages: {len(linux_firmware)}")
if not linux_firmware:
    failures.append("no linux-firmware package nodes")

print("samples:")
shown = 0
for edge in result.edges:
    if edge.kind != "DEPENDS_ON":
        continue
    src = ids.get(edge.src)
    dst = ids.get(edge.dst)
    if src is None or dst is None:
        continue
    suffix = f" [{edge.attrs['condition']}]" if edge.attrs.get("condition") else ""
    print(f"  {src.name} -> {dst.name}{suffix}")
    shown += 1
    if shown == 3:
        break

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    raise SystemExit(1)
print("PASS")
PY
