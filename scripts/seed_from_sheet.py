#!/usr/bin/env python3
"""Seed lineage-assets/qrs/*.json from the Agroverse QR codes sheet.

Reads the `Agroverse QR codes` tab on the DAO Main Ledger spreadsheet
and emits one JSON file per QR row into ../qrs/<qr_id>.json. Idempotent;
preserves any non-seed events appended by other flows.

Also joins the `SunMint Tree Planting` tab (col R "Linked QR Code" -> col D tree
id) so each bag manifest carries `lineage.linked_tree` at SEED TIME. That makes
the per-QR JSON cache self-regenerating, instead of relying on a bolt-on sync
whose write into `lineage` a re-seed would clobber.

Manifest shape lives in lib/manifest.py — shared with batch_compiler.py
so seed and per-mint outputs are identical.

Usage:
    GOOGLE_APPLICATION_CREDENTIALS=/path/to/sa.json \
      python3 scripts/seed_from_sheet.py --dry-run [--limit N]
    GOOGLE_APPLICATION_CREDENTIALS=... python3 scripts/seed_from_sheet.py --execute
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import gspread

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from lib.manifest import build_manifest, write_manifest  # noqa: E402
from lib.planting_site import PlantingSites  # noqa: E402

SHEET_ID = "1GE7PUq-UT6x2rBN-Q2ksogbWpgyuh2SaxJyG_uEK6PU"
QR_TAB = "Agroverse QR codes"
DATA_START_ROW = 2
OUT_DIR = _HERE.parent / "qrs"

# --- SunMint tree-link join -------------------------------------------------
# The `SunMint Tree Planting` tab ties a planted tree to the bag QR that
# financed it: col D = tree/message id, col M = status, col R = "Linked QR Code",
# col S = "Linked At". Reading that join HERE (as part of the seed) is what makes
# the JSON cache self-regenerating — see module docstring.
#
# Reading this tab requires a service account with access to BOTH sheets.
# agroverse-qr-code-manager@get-data-io has it; the default Main-Ledger SA does
# not. A reader without access degrades (loudly) to seeding without links.
SUNMINT_SHEET_ID = "1qbZZhf-_7xzmDTriaJVWj6OZshyQsFkdsAV8-pyzASQ"
SUNMINT_TAB = "SunMint Tree Planting"
SUNMINT_COL = {"msg_id": 3, "status": 12, "linked_qr": 17, "linked_at": 18}

# --- Header contract -------------------------------------------------------
# Canonical column layout for the `Agroverse QR codes` tab.
# Source of truth: tokenomics/SCHEMA.md -> "Sheet: `Agroverse QR codes`".
#
# WHY THIS GUARD EXISTS: every consumer of this sheet addresses columns
# POSITIONALLY (this seeder's COL map, process_qr_code_updates.gs's
# *_COL_DEST consts, process_sales_telegram_logs.gs, stripe_sales_sync.gs).
# Only newsletter_subscriber_sync.js resolves headers by name. So inserting
# or reordering a column silently writes the wrong field into the ledger
# with NO error anywhere. This converts that silent corruption into a
# hard stop at seed time.
#
# Comparison is whitespace-normalized + casefolded, because four headers
# legitimately contain embedded line breaks (M, N, U, W) and several are
# inconsistently cased (J, K, N, Q, R, Z).
EXPECTED_HEADERS: dict[int, str] = {
    0: "qr_code",
    1: "landing_page",
    2: "ledger",
    3: "status",
    4: "farm name",
    5: "state",
    6: "country",
    7: "Year",
    8: "Currency",
    9: "QR code creation date (YYYYMMDD)",
    10: "QR code location",
    11: "Owner Email",
    12: "Onboarding Email \nSent Date",
    13: "Tree Planting Date\n(YYYYMMDD)",
    14: "Latitude",
    15: "Longitude",
    16: "Planting Video URL",
    17: "Tree Seedling Photo URL",
    18: "Product Image",
    19: "Price",
    20: "Manager \nName",
    21: "Ledger Name",
    22: "Review Email \nSent Date",
    23: "Review Click Through Date",
    24: "Review Submit Date",
    25: "Stripe Session ID",
    26: "Sold Date",
    27: "Tree Planted Notification Sent Date",
    # --- Added KAN-251. The tab grew from 28 to 36 columns and the contract
    # was never extended, so EVERY sync run failed the drift gate ("UNEXPECTED
    # column ..."), leaving the cache frozen. The contract is the drift alarm:
    # it must track every live column or it alarms permanently and gets
    # silenced. Tracking a column here means "the layout is known", NOT "this
    # column is published" -- see NEVER_PUBLISHED_COLUMNS in lib/manifest.py.
    28: "Linked Plot ID",
    29: "Tree Guardian Name",
    30: "Tree ID",
    31: "Tree Planted Plot ID",
    32: "Tree Planted Plot Name",
    33: "Tree Planted Farm Name",
    34: "Buyer Name",
    35: "Tree Guardian Email",  # sheet-only. NEVER published. See manifest.py
}


def normalize_header(value: str) -> str:
    """Collapse all whitespace (incl. embedded newlines) and casefold."""
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def validate_headers(sheet_headers: list[str]) -> list[str]:
    """Return a list of human-readable header-drift problems ([] == contract OK)."""
    problems: list[str] = []
    width = max(len(EXPECTED_HEADERS), len(sheet_headers))
    for idx in range(width):
        want = EXPECTED_HEADERS.get(idx)
        got = sheet_headers[idx] if idx < len(sheet_headers) else None
        if want is None:
            if str(got or "").strip():
                problems.append(
                    f"  col#{idx}: UNEXPECTED column {got!r} (not in the documented layout)"
                )
            continue
        if got is None or not str(got).strip():
            problems.append(f"  col#{idx}: MISSING header (expected {want!r})")
            continue
        if normalize_header(got) != normalize_header(want):
            problems.append(f"  col#{idx}: expected {want!r} but found {got!r}")
    return problems


def _sunmint_cell(row: list, key: str) -> str:
    idx = SUNMINT_COL[key]
    val = row[idx] if idx < len(row) else ""
    return str(val).strip() if val is not None else ""


def load_tree_links(gc: gspread.Client) -> dict:
    """Return {qr_id: {"tree_id", "linked_at"}} from the SunMint tab.

    Maps each non-empty `Linked QR Code` (col R) to its tree id (col D). Rows
    whose Status (col M) is `LINKED` win over rows that merely carry a QR. Any
    failure (missing permission, renamed tab, API error) is reported LOUDLY and
    returns {}: the QR seed must still complete, but the operator sees that tree
    links were skipped rather than silently getting a link-less cache.
    """
    try:
        ws = gc.open_by_key(SUNMINT_SHEET_ID).worksheet(SUNMINT_TAB)
        values = ws.get_all_values()
    except Exception as e:  # noqa: BLE001 - degrade, but never silently
        print(
            f"[warn] could not read {SUNMINT_TAB!r} on {SUNMINT_SHEET_ID} "
            f"({e.__class__.__name__}: {e}) — seeding WITHOUT tree links. "
            f"Grant the seeding service account read access to that sheet to "
            f"populate lineage.linked_tree."
        )
        return {}

    links: dict[str, dict] = {}
    for row in values[1:]:
        qr = _sunmint_cell(row, "linked_qr")
        tree = _sunmint_cell(row, "msg_id")
        if not qr or not tree:
            continue
        status = _sunmint_cell(row, "status").upper()
        prior = links.get(qr)
        if prior and prior.get("_status") == "LINKED" and status != "LINKED":
            continue  # keep the authoritative LINKED row
        links[qr] = {
            "tree_id": tree,
            "linked_at": _sunmint_cell(row, "linked_at"),
            "_status": status,
        }
    for entry in links.values():
        entry.pop("_status", None)
    return links


def _client() -> gspread.Client:
    creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not creds or not os.path.isfile(creds):
        sys.exit(
            "GOOGLE_APPLICATION_CREDENTIALS must point at a valid service account JSON"
        )
    return gspread.service_account(filename=creds)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", default=False)
    g.add_argument("--execute", action="store_true")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument(
        "--no-sunmint-links",
        dest="sunmint_links",
        action="store_false",
        default=True,
        help="Skip the SunMint tree-link join (seed lineage without linked_tree).",
    )
    p.add_argument(
        "--allow-header-drift",
        action="store_true",
        default=False,
        help="Proceed even if row 1 does not match the documented header contract.",
    )
    args = p.parse_args()

    gc = _client()
    print(f"[info] Loading {QR_TAB} …")
    ws = gc.open_by_key(SHEET_ID).worksheet(QR_TAB)
    all_values = ws.get_all_values()
    if not all_values:
        sys.exit(f"[fatal] {QR_TAB} is empty")

    problems = validate_headers(all_values[0])
    if problems:
        print(
            "[fatal] Header row of %r does not match the documented contract:" % QR_TAB
        )
        for line in problems:
            print(line)
        print(
            "\nRefusing to seed: every consumer reads these columns positionally, so a\n"
            "shifted header would silently write the wrong values into the ledger.\n"
            "Fix the sheet (or update EXPECTED_HEADERS if tokenomics/SCHEMA.md changed).\n"
            "Override with --allow-header-drift ONLY if you have verified the drift."
        )
        if not args.allow_header_drift:
            sys.exit(1)
        print(
            "[warn] --allow-header-drift set; continuing despite the problems above.\n"
        )
    else:
        print(f"[info] header contract OK ({len(EXPECTED_HEADERS)} documented columns)")

    qr_rows = all_values[DATA_START_ROW - 1 :]
    print(f"[info] {len(qr_rows)} QR rows to process")

    tree_links: dict = {}
    if args.sunmint_links:
        tree_links = load_tree_links(gc)
        print(f"[info] {len(tree_links)} tree link(s) resolved from {SUNMINT_TAB!r}")
    else:
        print("[info] --no-sunmint-links: skipping tree-link join")

    planting_sites = None
    try:
        planting_sites = PlantingSites.fetch()
        print(
            f"[info] planting sites: {len(planting_sites.plots)} plot(s), "
            f"{len(planting_sites.qr_plot)} QR->plot link(s) from SunMint"
        )
    except Exception as exc:  # network blip must not block the seed
        print(f"[warn] SunMint planting-site lookup unavailable ({exc}); skipping")

    if args.limit:
        qr_rows = qr_rows[: args.limit]
        print(f"[info] limited to first {len(qr_rows)} rows")

    created = updated = unchanged = skipped = 0
    for offset, row in enumerate(qr_rows):
        manifest = build_manifest(
            row,
            source="seed_from_sheet.py",
            tree_links=tree_links,
            sheet_row=DATA_START_ROW + offset,
            planting_sites=planting_sites,
        )
        if manifest is None:
            skipped += 1
            continue
        # Always diff via write_manifest (dry_run only suppresses the write),
        # so --dry-run reports REAL created/updated/unchanged counts instead of
        # guessing "unchanged" for every file that already exists.
        _, action = write_manifest(OUT_DIR, manifest, dry_run=not args.execute)
        if action == "created":
            created += 1
        elif action == "updated":
            updated += 1
        else:
            unchanged += 1

    print(
        f"\n[summary] created={created} updated={updated} unchanged={unchanged} "
        f"skipped={skipped} tree_links={len(tree_links)}"
    )
    if not args.execute:
        print("[summary] --dry-run (default). Pass --execute to write files.")


if __name__ == "__main__":
    main()
