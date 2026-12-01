"""ABI record-layout extraction via clang ``-fdump-record-layouts-complete``.

The dump is parsed into canonical layout dictionaries that can be attached to
record symbols and compared across builds. No source files are modified.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from typing import Any

from ..model import canonical_json
from .cmake import TranslationUnit, strip_output_args

LAYOUT_TIMEOUT = 90
BLOCK_MARKER = "*** Dumping AST Record Layout"
SUMMARY_RE = re.compile(
    r"\[sizeof=(\d+)"
    r"(?:,\s*dsize=(\d+))?"
    r"(?:,\s*align=(\d+))?"
    r"(?:,\s*(?:\|\s*)?nvsize=(\d+))?"
    r"(?:,\s*nvalign=(\d+))?\]"
)
TAGS = ("struct", "class", "union")


def _fingerprint(layout: dict[str, Any]) -> str:
    payload = {
        "name": layout["name"],
        "tag": layout["tag"],
        "sizeof": layout["sizeof"],
        "dsize": layout["dsize"],
        "align": layout["align"],
        "nvsize": layout["nvsize"],
        "nvalign": layout["nvalign"],
        "fields": layout["fields"],
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _field(line: str) -> dict[str, Any] | None:
    if "|" not in line:
        return None
    left, right = line.split("|", 1)
    raw = right.rstrip("\n")
    content = raw.strip()
    if not content or content.startswith("["):
        return None
    if content.startswith(("struct ", "class ", "union ")) and len(raw) - len(raw.lstrip(" ")) <= 2:
        return None
    leading = len(raw) - len(raw.lstrip(" "))
    if leading != 3:
        return None
    left_token = left.strip()
    if not left_token:
        return None
    bitfield = ":" in left_token
    offset_text = left_token.split(":", 1)[0]
    if not offset_text.isdigit():
        return None
    offset = int(offset_text)
    had_name = raw.endswith(" ") is False and not content.endswith(")")
    if had_name:
        type_text, name = content.rsplit(" ", 1)
    else:
        type_text, name = content, ""
    field: dict[str, Any] = {"name": name, "offset": offset, "type": type_text}
    if bitfield:
        field["bits"] = left_token.split(":", 1)[1]
    return field


def _parse(text: str) -> list[dict[str, Any]]:
    layouts: list[dict[str, Any]] = []
    for chunk in text.split(BLOCK_MARKER)[1:]:
        lines = chunk.splitlines()
        header_index = None
        tag = ""
        name = ""
        for index, line in enumerate(lines):
            if "|" not in line:
                continue
            stripped = line.split("|", 1)[1].strip()
            for candidate in TAGS:
                if stripped.startswith(candidate + " "):
                    header_index = index
                    tag = candidate
                    name = stripped[len(candidate) + 1 :].strip()
                    break
            if header_index is not None:
                break
        if header_index is None or not name:
            continue
        fields: list[dict[str, Any]] = []
        for line in lines[header_index + 1 :]:
            parsed = _field(line)
            if parsed is not None:
                fields.append(parsed)
        match = SUMMARY_RE.search(chunk)
        if match is None:
            continue
        sizeof, dsize, align, nvsize, nvalign = (
            int(value) if value is not None else None for value in match.groups()
        )
        sizeof = int(sizeof)
        dsize = int(dsize) if dsize is not None else sizeof
        align = int(align) if align is not None else 1
        nvsize = int(nvsize) if nvsize is not None else sizeof
        nvalign = int(nvalign) if nvalign is not None else align
        short = name.split("::")[-1]
        layout: dict[str, Any] = {
            "name": name,
            "tag": tag,
            "short": short,
            "base": short.split("<", 1)[0],
            "sizeof": sizeof,
            "dsize": dsize,
            "align": align,
            "nvsize": nvsize,
            "nvalign": nvalign,
            "fields": fields,
        }
        layout["fingerprint"] = _fingerprint(layout)
        layouts.append(layout)
    return layouts


def _key(layouts: dict[str, dict[str, Any]], name: str) -> str:
    if name not in layouts:
        return name
    suffix = 2
    while f"{name}#{suffix}" in layouts:
        suffix += 1
    return f"{name}#{suffix}"


def record_layouts(tu: TranslationUnit) -> dict[str, dict[str, Any]]:
    """Return ``{qname_suffix: layout}`` for every record in the TU."""

    base = tu.clang_argv()
    argv = [
        base[0],
        *strip_output_args(base[1:]),
        "-fsyntax-only",
        "-Xclang",
        "-fdump-record-layouts-complete",
        "-Wno-everything",
    ]
    try:
        proc = subprocess.run(
            argv,
            cwd=tu.directory,
            capture_output=True,
            timeout=LAYOUT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    text = proc.stdout.decode("utf-8", errors="replace")
    if not text:
        return {}
    layouts: dict[str, dict[str, Any]] = {}
    for layout in _parse(text):
        layouts[_key(layouts, layout["name"])] = layout
    return layouts


def layout_json(layout: dict[str, Any]) -> str:
    """Canonical JSON for a layout (helper for tests and debugging)."""

    return json.dumps(layout, sort_keys=True, separators=(",", ":"))
