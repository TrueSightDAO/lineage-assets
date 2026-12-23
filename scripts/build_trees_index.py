#!/usr/bin/env python3
"""Build the per-owner "My Trees" cache under ``trees/``.

One file per buyer, named by the peppered blind-index token that every
``qrs/<qr_id>.json`` manifest already carries in ``owner_email_hash``. Because
that token is computed and published *upstream* by
``scripts/lib/blind_index.py`` -- HMAC_SHA256(pepper, normalize(email))[:16] --
this build step needs NO secret whatsoever. Grouping by an already-published
token cannot reveal an address: without the pepper the token is opaque.

Why this exists
---------------
"My Trees" must answer *"which trees belong to the email that just signed in?"*
without the repo ever holding an address. Edgar resolves the email to a token
using the pepper (which lives only in Edgar's env), then reads
``trees/<token>.json``. So:

    repo holds   : 16 hex chars per buyer
    repo never   : the address, in any filename or value

Design constraints (see SCHEMA.md, "My Trees cache")
----------------------------------------------------
* **Allowlist only.** A fixed set of public tree facts is emitted. Anything else
  in a manifest is dropped, so a future manifest field cannot leak by default.
* **No '@' anywhere.** Certificate PDFs are routinely named after the buyer's
  address, so a link value can smuggle one in. Any value containing '@' is
  WITHHELD (blanked, and the field name recorded under ``withheld_fields``)
  rather than modified -- a mangled URL is a silent 404, a withheld field is
  visible. The whole serialised file is asserted '@'-free by the tests.
* **No coordinates.** ``latitude``/``longitude`` are in the public manifests but
  are deliberately NOT aggregated here: an aggregate keyed to a *person* has a
  different exposure profile from a per-QR public record. Fetch the manifest if
  the precise spot is needed.

Usage:
    python3 scripts/build_trees_index.py            # write trees/
    python3 scripts/build_trees_index.py --dry-run  # report, write nothing
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
QRS_DIR = REPO / "qrs"
OUT_DIR = REPO / "trees"

SCHEMA_VERSION = "v0"
TOKEN_HEX_LEN = 16

#: Public tree facts permitted in an owner aggregate. Allowlist, not a denylist:
#: a new manifest field is invisible here until deliberately added.
TREE_FIELDS: tuple[str, ...] = (
    "qr_id",
    "farm",
    "state",
    "country",
    "status",
    "planted_at",
    "minted_at",
    "seedling_photo_url",
    "planting_video_url",
    "certificate_url",
    "guardian_name",
    "linked_tree",
    "scan_target",
    # Where the tree was planted (farm + region, never coordinates). Distinct
    # from farm/state above, which are where the bag's cacao was grown.
    "planting_farm",
    "planting_region",
)

_TOKEN_RE = re.compile(rf"^[0-9a-f]{{{TOKEN_HEX_LEN}}}$")


def is_token(value: Any) -> bool:
    """True iff ``value`` is a well-formed blind-index token."""
    return isinstance(value, str) and bool(_TOKEN_RE.match(value))


def scrub(value: Any) -> tuple[str, bool]:
    """Return ``(safe_value, withheld)`` for one field.

    Withholds (blank + flag) any string containing '@'. Applied to EVERY value
    including links, because a filename can carry the address.
    """
    if value is None:
        return "", False
    text = value if isinstance(value, str) else str(value)
    if "@" in text:
        return "", True
    return text, False


def tree_facts(manifest: dict[str, Any]) -> tuple[dict[str, str], list[str]]:
    """Project one tree manifest onto the public allowlist."""
    lineage = manifest.get("lineage") or {}
    flat: dict[str, Any] = {
        "qr_id": manifest.get("qr_id", ""),
        "status": manifest.get("status", ""),
        "minted_at": manifest.get("minted_at", ""),
        "scan_target": manifest.get("scan_target", ""),
        "planted_at": lineage.get("planted_at", ""),
        "seedling_photo_url": lineage.get("seedling_photo_url", ""),
        "planting_video_url": lineage.get("planting_video_url", ""),
        "certificate_url": lineage.get("certificate_url", ""),
        "guardian_name": manifest.get("tree_guardian_name", ""),
        "linked_tree": lineage.get("linked_tree", ""),
        "farm": lineage.get("farm", ""),
        "state": lineage.get("state", ""),
        "country": lineage.get("country", ""),
        "planting_farm": (lineage.get("planting_site") or {}).get("farm", ""),
        "planting_region": (lineage.get("planting_site") or {}).get("region", ""),
    }
    out: dict[str, str] = {}
    withheld: list[str] = []
    for field in TREE_FIELDS:
        safe, was_withheld = scrub(flat.get(field))
        out[field] = safe
        if was_withheld:
            withheld.append(field)
    return out, withheld


# ---------------------------------------------------------------------------
# Stage 1 (KAN-276): purchased-but-unlinked QR codes -> the buyer's `pending`
# ---------------------------------------------------------------------------
#: Public facts permitted in an owner's `pending` aggregate. Same allowlist
#: discipline as TREE_FIELDS: a new manifest field is invisible here until it
#: is deliberately added.
#:
#: Deliberately ABSENT: latitude/longitude (an aggregate keyed to a *person*
#: has a different exposure profile than a per-QR public record), price, and
#: any buyer or guardian name.
PENDING_FIELDS: tuple[str, ...] = (
    "qr_id",
    "farm",
    "state",
    "country",
    "status",
    "purchased_at",
    "scan_target",
)


def _sold_at(manifest: dict[str, Any]) -> str:
    """Date the QR was sold, if the manifest records one.

    ``build_events()`` stamps a ``sold`` event without an ``at`` today, so this
    is commonly ``""`` -- an honest empty, never a guess at a purchase date.
    """
    for event in manifest.get("events") or []:
        if isinstance(event, dict) and str(event.get("type", "")).lower() == "sold":
            at = event.get("at")
            if at:
                return str(at)
    return ""


def pending_facts(manifest: dict[str, Any]) -> tuple[dict[str, str], list[str]]:
    """Project one purchased-but-unlinked QR onto the public allowlist."""
    lineage = manifest.get("lineage") or {}
    flat: dict[str, Any] = {
        "qr_id": manifest.get("qr_id", ""),
        "farm": lineage.get("farm", ""),
        "state": lineage.get("state", ""),
        "country": lineage.get("country", ""),
        "status": manifest.get("status", ""),
        "purchased_at": _sold_at(manifest),
        "scan_target": manifest.get("scan_target", ""),
    }
    out: dict[str, str] = {}
    withheld: list[str] = []
    for field in PENDING_FIELDS:
        safe, was_withheld = scrub(flat.get(field))
        out[field] = safe
        if was_withheld:
            withheld.append(field)
    return out, withheld


def build_aggregates(
    manifests: Iterable[dict[str, Any]],
    generated_at: str | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Group tree manifests by owner token.

    Returns ``(aggregates_by_token, meta)``. A manifest with no valid token, or
    a non-tree ``asset_type``, is skipped -- never invented into a bucket.
    """
    stamp = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    buckets: dict[str, list[dict[str, str]]] = {}
    pending_buckets: dict[str, list[dict[str, str]]] = {}
    withheld_by_token: dict[str, list[str]] = {}
    skipped_no_token = 0
    skipped_not_tree = 0
    skipped_pending_no_token = 0

    for manifest in manifests:
        token = manifest.get("owner_email_hash")
        if manifest.get("asset_type") != "tree":
            skipped_not_tree += 1
            # KAN-276: a purchased-but-never-linked QR is invisible to its
            # buyer, so nothing ever asks them to name a guardian -- and the
            # naming is what would trigger a link. It is NOT a tree and must
            # never be published as one; it goes in a separate `pending` list.
            if not is_token(token):
                skipped_pending_no_token += 1
                continue
            facts, withheld = pending_facts(manifest)
            pending_buckets.setdefault(token, []).append(facts)
            if withheld:
                merged = withheld_by_token.setdefault(token, [])
                for field in withheld:
                    if field not in merged:
                        merged.append(field)
            continue
        if not is_token(token):
            skipped_no_token += 1
            continue
        facts, withheld = tree_facts(manifest)
        buckets.setdefault(token, []).append(facts)
        if withheld:
            merged = withheld_by_token.setdefault(token, [])
            for field in withheld:
                if field not in merged:
                    merged.append(field)

    aggregates: dict[str, dict[str, Any]] = {}
    for token in sorted(set(buckets) | set(pending_buckets)):
        trees = buckets.get(token, [])
        trees.sort(
            key=lambda t: (t.get("planted_at") or "", t.get("qr_id") or ""),
            reverse=True,
        )
        pending = pending_buckets.get(token, [])
        pending.sort(
            key=lambda p: (p.get("purchased_at") or "", p.get("qr_id") or ""),
            reverse=True,
        )
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": stamp,
            "owner_email_hash": token,
            "tree_count": len(trees),
            "trees": trees,
            "pending_count": len(pending),
            "pending": pending,
        }
        if withheld_by_token.get(token):
            payload["withheld_fields"] = sorted(withheld_by_token[token])
        aggregates[token] = payload

    meta = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": stamp,
        "source": "build_trees_index.py",
        "owner_count": len(aggregates),
        "tree_count": sum(a["tree_count"] for a in aggregates.values()),
        "pending_count": sum(a["pending_count"] for a in aggregates.values()),
        "skipped_no_owner_token": skipped_no_token,
        "skipped_not_tree": skipped_not_tree,
        "skipped_pending_no_owner_token": skipped_pending_no_token,
    }
    return aggregates, meta


def write_outputs(
    out_dir: Path, aggregates: dict[str, dict[str, Any]], meta: dict[str, Any]
) -> list[Path]:
    """Write one file per owner plus ``_meta.json`` (no tokens listed in meta)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for token, payload in sorted(aggregates.items()):
        path = out_dir / f"{token}.json"
        path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        written.append(path)
    # Remove owner files nobody owns any more. When a QR changes owner its
    # token moves, and the old file used to stay behind, frozen and wrong
    # (Kirsten's, 2026-12-23). Only well-formed token files are touched, and
    # never on a run that produced no owners at all (a broken seed would
    # otherwise wipe everyone's cache).
    pruned = 0
    if aggregates:
        for path in sorted(out_dir.glob("*.json")):
            if is_token(path.stem) and path.stem not in aggregates:
                path.unlink()
                pruned += 1
    meta["pruned_stale_owner_files"] = pruned
    meta_path = out_dir / "_meta.json"
    meta_path.write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    written.append(meta_path)
    return written


def load_manifests(qrs_dir: Path) -> tuple[list[dict[str, Any]], int]:
    manifests: list[dict[str, Any]] = []
    bad = 0
    for path in sorted(qrs_dir.glob("*.json")):
        try:
            manifests.append(json.loads(path.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            bad += 1
    return manifests, bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    ap.add_argument("--qrs-dir", default=str(QRS_DIR))
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    args = ap.parse_args(argv)

    manifests, bad = load_manifests(Path(args.qrs_dir))
    aggregates, meta = build_aggregates(manifests)
    meta["unparseable_manifests"] = bad

    if args.dry_run:
        print(json.dumps(meta, indent=2))
        return 0

    written = write_outputs(Path(args.out_dir), aggregates, meta)
    print(f"[done] {len(written) - 1} owner files + _meta.json -> {args.out_dir}")
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
