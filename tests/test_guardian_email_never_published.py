"""Tree Guardian Email (col AJ) must never reach a published artifact.

`Tree Guardian Email` is the only raw email column that can legitimately reach
the seeder. `qrs/*.json` and `trees/*.json` are PUBLIC GitHub artifacts, so the
column is tracked by the header contract (to catch layout drift) but excluded
from the manifest emitter. These tests are the enforcement of that exclusion --
they are a security control, not a formatting check. (KAN-251)
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from lib.manifest import (
    COL,
    NEVER_PUBLISHED_COLUMNS,
    build_manifest,
)
from seed_from_sheet import EXPECTED_HEADERS, validate_headers

GUARDIAN_EMAIL = "guardian@example.com"
GUARDIAN_NAME = "Maria"


def _row(email=GUARDIAN_EMAIL, width=36) -> list:
    """A 36-column row matching the live 'Agroverse QR codes' layout."""
    row = [""] * width
    row[0] = "TEST_GUARDIAN_20260101_1"  # A  qr_code
    row[3] = "SOLD"  # D  status
    row[4] = "Oscar Farm"  # E  farm name
    row[8] = "Ceremonial Cacao"  # I  Currency
    row[11] = "buyer@example.com"  # L  Owner Email
    row[20] = "Kirsten"  # U  Manager Name
    row[29] = GUARDIAN_NAME  # AD Tree Guardian Name
    row[35] = email  # AJ Tree Guardian Email
    return row


def _walk_strings(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_strings(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_strings(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


# --- the contract tracks AJ, so a shifted header still alarms -------------


def test_contract_tracks_the_guardian_email_column():
    assert EXPECTED_HEADERS[35] == "Tree Guardian Email"
    assert len(EXPECTED_HEADERS) == 36


def test_live_layout_passes_the_drift_gate():
    """The 36-column live layout must validate clean in the new contract."""
    headers = [EXPECTED_HEADERS[i] for i in range(36)]
    assert validate_headers(headers) == []


def test_new_column_is_never_emitted():
    """The whole manifest, serialised, must contain no '@' at all."""
    manifest = build_manifest(_row())
    assert manifest is not None
    blob = json.dumps(manifest)
    assert GUARDIAN_EMAIL not in blob
    assert "@" not in blob.replace('"edgar_resolve_url"', "").replace(
        "edgar.truesight.me", ""
    )


def test_no_walked_value_contains_an_at_sign():
    """Stronger than the substring check: inspect every string value by path."""
    manifest = build_manifest(_row())
    offenders = [
        (path, value)
        for path, value in _walk_strings(manifest)
        if "@" in value and "edgar" not in path
    ]
    assert offenders == [], f"guardian email leaked into: {offenders}"


def test_guardian_name_is_not_emitted_yet():
    """AD is pending its own emission PR (KAN-239); it must not appear early."""
    manifest = build_manifest(_row())
    assert "tree_guardian_name" not in json.dumps(manifest)


# --- the guard itself must be load-bearing, not decorative ----------------


def test_never_published_list_covers_the_column():
    assert "Tree Guardian Email" in NEVER_PUBLISHED_COLUMNS


def test_column_map_does_not_map_the_guardian_email():
    """If someone adds AJ to COL, the guard silently stops meaning anything."""
    assert 35 not in COL.values()
    assert "tree_guardian_email" not in COL
    assert "guardian_email" not in COL


def test_owner_email_still_reduces_to_a_blind_index():
    """Col L must stay a hash -- never the raw address."""
    manifest = build_manifest(_row())
    blob = json.dumps(manifest)
    assert "buyer@example.com" not in blob
    assert "owner_email_hash" in manifest


def _tree_row(planted="2026-01-21", guardian="Gary Teh"):
    """Minimal TREE-shaped sheet row. Index 13 (tree_planted_at) makes
    infer_asset_type() return 'tree'; index 29 = col AD (guardian name);
    index 35 = col AJ (guardian EMAIL -- must never be published)."""
    row = [""] * 36
    row[0] = "TEST_QR"
    row[3] = "SOLD"
    row[4] = "FARM"
    row[13] = planted
    row[29] = guardian
    row[35] = "SECRET@example.com"
    return row


def test_tree_assets_emit_guardian_name_from_col_ad():
    """build_trees_index.tree_facts() reads manifest['tree_guardian_name'],
    so the builder MUST emit col AD for tree assets or the My Trees cache
    guardian_name is permanently empty."""
    man = build_manifest(_tree_row(), sheet_row=2)
    assert man["asset_type"] == "tree"
    assert man["tree_guardian_name"] == "Gary Teh"


def test_non_tree_assets_do_not_carry_guardian_name():
    """Scoped to trees so the ~1.5k cacao_bag manifests don't churn."""
    man = build_manifest(_tree_row(planted=""), sheet_row=3)
    assert man["asset_type"] == "cacao_bag"
    assert "tree_guardian_name" not in man


def test_guardian_email_never_published_even_when_present():
    """Col AJ is populated on the same row as AD; only AD may escape."""
    for planted in ("2026-01-21", ""):
        blob = json.dumps(build_manifest(_tree_row(planted=planted), sheet_row=2))
        assert "SECRET@example.com" not in blob
        assert "@" not in blob
