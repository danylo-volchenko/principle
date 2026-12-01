"""ABI snapshot and diff helpers over graph attrs (SPEC section 4).

Snapshots are canonical JSON documents without timestamps or absolute paths;
diffs are sorted and deterministic.
"""

from __future__ import annotations

from typing import Any

from .db import GraphDB
from .model import canonical_json

ABI_SCHEMA = "principle.abi/1"


def _record_attrs(node) -> dict[str, Any] | None:
    attrs = node.attrs.get("abi")
    if not isinstance(attrs, dict):
        return None
    if "sizeof" not in attrs or "align" not in attrs:
        return None
    return attrs


def snapshot(db: GraphDB, repo: str | None = None) -> dict[str, Any]:
    """Return the canonical ABI snapshot for records present in the graph."""

    records: dict[str, dict[str, Any]] = {}
    repos: set[str] = set()
    for node in db.all_nodes():
        if node.kind != "symbol":
            continue
        if repo is not None and node.repo != repo:
            continue
        attrs = _record_attrs(node)
        if attrs is None:
            continue
        record = {
            "sizeof": attrs.get("sizeof"),
            "align": attrs.get("align"),
            "fields": sorted(
                (
                    {
                        "name": field.get("name"),
                        "offset": field.get("offset"),
                        "type": field.get("type"),
                    }
                    for field in attrs.get("fields", [])
                ),
                key=lambda item: (item["offset"] if item["offset"] is not None else -1, item["name"] or ""),
            ),
            "fingerprint": attrs.get("fingerprint"),
            "file": attrs.get("source_file") or node.file,
        }
        records[node.qname] = record
        repos.add(node.repo)
    return {
        "schema": ABI_SCHEMA,
        "generated_by": "principle",
        "repos": sorted(repos),
        "records": {qname: records[qname] for qname in sorted(records)},
    }


def _repo_of(qname: str) -> str:
    return qname.split(":", 1)[0] if ":" in qname else ""


def _field_map(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {field["name"]: field for field in record.get("fields", []) if field.get("name")}


def _compare(baseline: dict[str, Any], current: dict[str, Any]) -> tuple[list[dict], list[dict]]:
    breaking: list[dict[str, Any]] = []
    compatible: list[dict[str, Any]] = []
    if baseline.get("sizeof") != current.get("sizeof"):
        breaking.append(
            {
                "change": "sizeof",
                "field": None,
                "from": baseline.get("sizeof"),
                "to": current.get("sizeof"),
            }
        )
    if baseline.get("align") != current.get("align"):
        breaking.append(
            {
                "change": "align",
                "field": None,
                "from": baseline.get("align"),
                "to": current.get("align"),
            }
        )
    old_fields = _field_map(baseline)
    new_fields = _field_map(current)
    for name in sorted(old_fields):
        old = old_fields[name]
        new = new_fields.get(name)
        if new is None:
            breaking.append(
                {
                    "change": "field_removed",
                    "field": name,
                    "from": old,
                    "to": None,
                }
            )
            continue
        if old.get("offset") != new.get("offset"):
            breaking.append(
                {
                    "change": "field_offset",
                    "field": name,
                    "from": old.get("offset"),
                    "to": new.get("offset"),
                }
            )
        if old.get("type") != new.get("type"):
            breaking.append(
                {
                    "change": "field_type",
                    "field": name,
                    "from": old.get("type"),
                    "to": new.get("type"),
                }
            )
    for name in sorted(new_fields):
        if name not in old_fields:
            compatible.append(
                {
                    "change": "field_added",
                    "field": name,
                    "from": None,
                    "to": new_fields[name],
                }
            )
    return breaking, compatible


def diff(
    baseline: dict[str, Any],
    current: dict[str, Any],
    repo: str | None = None,
) -> dict[str, Any]:
    """Compare two snapshots, returning sorted breaking/compatible changes."""

    base_records = baseline.get("records", {}) if isinstance(baseline, dict) else {}
    curr_records = current.get("records", {}) if isinstance(current, dict) else {}
    if repo is not None:
        base_records = {k: v for k, v in base_records.items() if _repo_of(k) == repo}
        curr_records = {k: v for k, v in curr_records.items() if _repo_of(k) == repo}

    base_names = set(base_records)
    curr_names = set(curr_records)
    added = sorted(curr_names - base_names)
    removed = sorted(base_names - curr_names)

    breaking: list[dict[str, Any]] = []
    compatible: list[dict[str, Any]] = []
    for qname in sorted(base_names & curr_names):
        item_breaking, item_compatible = _compare(base_records[qname], curr_records[qname])
        for entry in item_breaking:
            entry["qname"] = qname
            breaking.append(entry)
        for entry in item_compatible:
            entry["qname"] = qname
            compatible.append(entry)
    for qname in added:
        compatible.append(
            {
                "change": "record_added",
                "qname": qname,
                "field": None,
                "from": None,
                "to": curr_records[qname].get("fingerprint"),
            }
        )
    for qname in removed:
        breaking.append(
            {
                "change": "record_removed",
                "qname": qname,
                "field": None,
                "from": base_records[qname].get("fingerprint"),
                "to": None,
            }
        )

    breaking.sort(key=lambda item: (item["qname"], item["change"], item.get("field") or ""))
    compatible.sort(key=lambda item: (item["qname"], item["change"], item.get("field") or ""))
    return {
        "breaking": breaking,
        "compatible": compatible,
        "added": added,
        "removed": removed,
    }


def dumps(snapshot_doc: dict[str, Any]) -> str:
    """Canonical JSON for writing a snapshot to disk."""

    return canonical_json(snapshot_doc) + "\n"
