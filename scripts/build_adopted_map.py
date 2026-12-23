#!/usr/bin/env python3
"""Build ``map/adopted.geojson``: every adopted tree, as a point, for the shared map.

agroverse.shop/map/ draws every SunMint tree. This file adds what SunMint does
not know: which of those trees have a guardian, and who. Each feature is
keyed by tree (QR code), never by buyer, so it is the per-QR public record
(``qrs/<qr_id>.json`` already carries the coordinates and the guardian name)
laid out on one map.

Privacy rules (agreed with the governor, 2026-12-23)
----------------------------------------------------
* **Shortened names.** A guardian name of two or more words is published as
  the first word plus the initial of the last ("Kirsten Ritschel" ->
  "Kirsten R."). One-word names stay as they are. The full name stays only
  on the tree's own QR page.
* **Allowlist.** Only the fields in ``FEATURE_FIELDS`` are emitted.
* **No '@' anywhere.** Any value containing '@' is dropped; the whole file is
  asserted '@'-free by the tests.
* **No owner token.** ``owner_email_hash`` is never copied here, so the map
  cannot be joined to the per-owner My Trees files.

Usage:
    python3 scripts/build_adopted_map.py            # write map/adopted.geojson
    python3 scripts/build_adopted_map.py --dry-run  # report, write nothing
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

#: Properties permitted on a map feature. Allowlist, not a denylist.
FEATURE_FIELDS: tuple[str, ...] = (
    "qr_id",
    "guardian",
    "planting_farm",
    "planting_region",
    "planted_at",
    "scan_target",
)


def short_name(name: Any) -> str:
    """First word plus last word's initial: "Kirsten Ritschel" -> "Kirsten R."."""
    words = str(name or "").split()
    if not words:
        return ""
    if len(words) == 1:
        return words[0]
    initial = next((c for c in words[-1] if c.isalpha()), "")
    return f"{words[0]} {initial.upper()}." if initial else words[0]


def _coord(value: Any, lo: float, hi: float) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v or not lo <= v <= hi or v == 0.0:
        return None
    return round(v, 6)


def feature(manifest: dict[str, Any]) -> dict[str, Any] | None:
    """One GeoJSON point for an adopted tree, or None if it isn't one."""
    if manifest.get("asset_type") != "tree":
        return None
    lineage = manifest.get("lineage") or {}
    if not lineage.get("linked_tree"):
        return None
    lat = _coord(lineage.get("latitude"), -90, 90)
    lon = _coord(lineage.get("longitude"), -180, 180)
    if lat is None or lon is None:
        return None
    site = lineage.get("planting_site") or {}
    raw = {
        "qr_id": manifest.get("qr_id", ""),
        "guardian": short_name(manifest.get("tree_guardian_name")),
        "planting_farm": site.get("farm", ""),
        "planting_region": site.get("region", ""),
        "planted_at": lineage.get("planted_at", ""),
        "scan_target": manifest.get("scan_target", ""),
    }
    props = {}
    for k in FEATURE_FIELDS:
        v = "" if raw.get(k) is None else str(raw[k])
        props[k] = "" if "@" in v else v
    if not props["qr_id"]:
        return None
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": props}


def build(qrs_dir: Path) -> dict[str, Any]:
    feats = []
    for path in sorted(qrs_dir.glob("*.json")):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        f = feature(manifest)
        if f:
            feats.append(f)
    return {
        "type": "FeatureCollection",
        # No timestamp: the file only changes when a tree does, so the sync
        # job doesn't commit a new copy on every run.
        "schema_version": "v0",
        "features": feats,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--qrs-dir", default=str(REPO / "qrs"))
    ap.add_argument("--out", default=str(REPO / "map" / "adopted.geojson"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    fc = build(Path(args.qrs_dir))
    named = sum(1 for f in fc["features"] if f["properties"]["guardian"])
    print(f"[adopted-map] {len(fc['features'])} adopted trees, {named} with a guardian", flush=True)
    if args.dry_run:
        return
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(fc, ensure_ascii=False, indent=1) + "\n"
    if "@" in text:
        raise SystemExit("[fatal] refusing to write: '@' found in map output")
    out.write_text(text, encoding="utf-8")
    print(f"[adopted-map] wrote {out}", flush=True)


if __name__ == "__main__":
    main()
