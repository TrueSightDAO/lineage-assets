"""Unit tests for the My Trees per-owner aggregate builder.

The invariants that matter are privacy invariants, so they are asserted on the
SERIALISED output, not on the in-memory dict -- a leak that only appears after
json.dumps would slip past a dict-level assertion.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import build_trees_index as b


def tree(**over):
    m = {
        "qr_id": "2023SA_81PB_20260412_1",
        "asset_type": "tree",
        "status": "ASSIGNED_TO_TREE",
        "minted_at": "2026-04-12",
        "owner_email_hash": "0a8a4f084e0fe8cd",
        "owner_email_present": True,
        "scan_target": "https://truesight.me/qr/?id=2023SA_81PB_20260412_1",
        "lineage": {
            "farm": "Santa Ana Fazenda",
            "state": "Bahia",
            "country": "Brazil",
            "planted_at": "2026-09-03",
            "seedling_photo_url": "https://example.com/seedling.jpg",
            "linked_tree": "Edgar_20260903083555_019",
            "latitude": "-3.094528",
            "longitude": "-52.095314",
        },
        "events": [{"type": "minted", "at": "2026-04-12"}],
    }
    m.update(over)
    return m


# --- token validation -------------------------------------------------------


@pytest.mark.parametrize(
    "value,ok",
    [
        ("0a8a4f084e0fe8cd", True),
        ("0A8A4F084E0FE8CD", False),  # uppercase is not the published form
        ("0a8a4f084e0fe8c", False),  # 15 chars
        ("0a8a4f084e0fe8cde", False),  # 17 chars
        ("0a8a4f084e0fe8cg", False),  # non-hex
        ("", False),
        (None, False),
    ],
)
def test_is_token(value, ok):
    assert b.is_token(value) is ok


# --- scrubbing --------------------------------------------------------------


def test_scrub_withholds_at_anywhere_including_links():
    """A certificate PDF named after the buyer is the real-world case."""
    safe, withheld = b.scrub("https://cdn.example.com/certs/gary@truesight.me.pdf")
    assert safe == ""
    assert withheld is True


def test_scrub_passes_clean_values_unchanged():
    assert b.scrub("https://example.com/a.jpg") == ("https://example.com/a.jpg", False)


def test_scrub_none_becomes_empty_string():
    assert b.scrub(None) == ("", False)


# --- allowlist --------------------------------------------------------------


def test_allowlist_excludes_unlisted_manifest_fields():
    facts, _ = b.tree_facts(tree(secret_internal_note="do not publish"))
    assert "secret_internal_note" not in facts
    assert set(facts) == set(b.TREE_FIELDS)


def test_coordinates_are_not_aggregated():
    facts, _ = b.tree_facts(tree())
    assert "latitude" not in facts and "longitude" not in facts
    assert "-3.094528" not in json.dumps(facts)


# --- grouping ---------------------------------------------------------------


def test_groups_trees_by_owner_token():
    aggs, meta = b.build_aggregates(
        [
            tree(qr_id="t1"),
            tree(qr_id="t2"),
            tree(qr_id="t3", owner_email_hash="c12ded8f5d3da217"),
        ]
    )
    assert len(aggs) == 2
    assert aggs["0a8a4f084e0fe8cd"]["tree_count"] == 2
    assert aggs["c12ded8f5d3da217"]["tree_count"] == 1
    assert meta["tree_count"] == 3
    assert meta["owner_count"] == 2


def test_non_tree_assets_are_skipped():
    _, meta = b.build_aggregates([tree(), tree(asset_type="cacao_bag", qr_id="bag1")])
    assert meta["skipped_not_tree"] == 1
    assert meta["tree_count"] == 1


def test_tree_without_valid_token_is_skipped_not_bucketed():
    """An empty hash must NEVER become a shared 'no owner' bucket."""
    aggs, meta = b.build_aggregates([tree(), tree(qr_id="t2", owner_email_hash="")])
    assert meta["skipped_no_owner_token"] == 1
    assert "" not in aggs
    assert len(aggs) == 1


def test_token_is_never_invented_from_owner_email():
    """If a manifest leaked a raw address, it must not become a token or a value."""
    m = tree(owner_email_hash="", owner_email="gary@truesight.me")
    aggs, _ = b.build_aggregates([m])
    assert aggs == {}
    assert m["owner_email_hash"] == ""


# --- the hard privacy invariant --------------------------------------------


def test_no_serialised_file_contains_an_at_sign(tmp_path):
    """THE regression test: the whole file, not just the tree values."""
    manifests = [
        tree(
            lineage={
                **tree()["lineage"],
                "certificate_url": "https://x/y/gary@truesight.me.pdf",
            }
        ),
        tree(qr_id="t2"),
    ]
    aggs, meta = b.build_aggregates(manifests)
    written = b.write_outputs(tmp_path, aggs, meta)
    assert written
    for path in written:
        text = path.read_text(encoding="utf-8")
        assert "@" not in text, f"address leaked into {path.name}"


def test_withheld_field_is_recorded_not_silently_blanked(tmp_path):
    manifests = [
        tree(
            lineage={
                **tree()["lineage"],
                "certificate_url": "https://x/gary@truesight.me.pdf",
            }
        )
    ]
    aggs, meta = b.build_aggregates(manifests)
    b.write_outputs(tmp_path, aggs, meta)
    payload = json.loads((tmp_path / "0a8a4f084e0fe8cd.json").read_text())
    assert payload["withheld_fields"] == ["certificate_url"]
    assert payload["trees"][0]["certificate_url"] == ""


# --- output hygiene ---------------------------------------------------------


def test_meta_lists_no_tokens(tmp_path):
    aggs, meta = b.build_aggregates([tree()])
    b.write_outputs(tmp_path, aggs, meta)
    meta_text = (tmp_path / "_meta.json").read_text()
    assert "0a8a4f084e0fe8cd" not in meta_text


def test_filename_is_the_token_and_nothing_else(tmp_path):
    aggs, meta = b.build_aggregates([tree()])
    b.write_outputs(tmp_path, aggs, meta)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["0a8a4f084e0fe8cd.json", "_meta.json"]


def test_trees_sorted_newest_planted_first():
    aggs, _ = b.build_aggregates(
        [
            tree(
                qr_id="old", lineage={**tree()["lineage"], "planted_at": "2026-01-01"}
            ),
            tree(
                qr_id="new", lineage={**tree()["lineage"], "planted_at": "2026-09-03"}
            ),
        ]
    )
    ids = [t["qr_id"] for t in aggs["0a8a4f084e0fe8cd"]["trees"]]
    assert ids == ["new", "old"]
