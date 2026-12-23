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


# --- Stage 1 (KAN-276): purchased-but-unlinked QR codes ----------------------
#
# A bag is NOT a tree. The pending block exists so the buyer can SEE the bar
# they bought and name a guardian -- never so the bag is published as a tree.


def bag(**over):
    m = {
        "qr_id": "2024_20261027_3",
        "asset_type": "cacao_bag",
        "status": "SOLD",
        "minted_at": "2026-10-27",
        "owner_email_hash": "0a8a4f084e0fe8cd",
        "owner_email_present": True,
        "scan_target": "https://truesight.me/qr/?id=2024_20261027_3",
        "lineage": {
            "farm": "Oscar's Farm",
            "state": "Bahia",
            "country": "Brazil",
            "price": "10",
            "product_image": "",
        },
        "events": [
            {"type": "minted", "at": "2026-10-27"},
            {"type": "sold", "by": "Gary Teh"},
        ],
    }
    m.update(over)
    return m


def test_purchased_bag_reaches_the_owners_pending_block():
    aggs, _ = b.build_aggregates([bag()])
    payload = aggs["0a8a4f084e0fe8cd"]
    assert payload["pending_count"] == 1
    assert [p["qr_id"] for p in payload["pending"]] == ["2024_20261027_3"]
    assert payload["pending"][0]["status"] == "SOLD"
    assert payload["pending"][0]["farm"] == "Oscar's Farm"


def test_pending_bag_is_never_published_as_a_tree():
    """The whole point of a separate block: no bag in trees[], ever."""
    aggs, meta = b.build_aggregates([bag()])
    assert aggs["0a8a4f084e0fe8cd"]["trees"] == []
    assert aggs["0a8a4f084e0fe8cd"]["tree_count"] == 0
    assert meta["tree_count"] == 0
    assert meta["skipped_not_tree"] == 1


def test_owner_with_only_pending_still_gets_a_file(tmp_path):
    """A buyer who has never had a tree linked must still get a payload."""
    aggs, meta = b.build_aggregates([bag()])
    written = b.write_outputs(tmp_path, aggs, meta)
    assert (tmp_path / "0a8a4f084e0fe8cd.json").exists()
    assert written


def test_pending_without_a_token_is_skipped_not_bucketed():
    _, meta = b.build_aggregates(
        [bag(owner_email_hash=""), bag(qr_id="x", owner_email_hash=None)]
    )
    assert meta["skipped_pending_no_owner_token"] == 2


def test_pending_token_is_never_invented_from_owner_email():
    aggs, _ = b.build_aggregates(
        [bag(owner_email_hash="", owner_email="gary@truesight.me")]
    )
    assert aggs == {}


def test_pending_uses_the_allowlist_not_the_denylist():
    facts, _ = b.pending_facts(bag(secret_internal_note="do not publish"))
    assert set(facts) == set(b.PENDING_FIELDS)
    assert "secret_internal_note" not in facts


def test_pending_aggregates_no_coordinates_and_no_price():
    """Keyed to a person: the exposure profile differs from a per-QR record."""
    m = bag(
        lineage={
            **bag()["lineage"],
            "latitude": "-3.094528",
            "longitude": "-52.095314",
        }
    )
    facts, _ = b.pending_facts(m)
    assert "latitude" not in facts and "longitude" not in facts
    assert "price" not in facts
    assert "-3.094528" not in json.dumps(facts)


def test_pending_withholds_an_at_sign_and_records_it():
    """A certificate/scan URL can carry an address -- withhold, don't mangle."""
    m = bag(scan_target="https://edgar.example/qr?email=gary@truesight.me")
    aggs, _ = b.build_aggregates([m])
    payload = aggs["0a8a4f084e0fe8cd"]
    assert payload["pending"][0]["scan_target"] == ""
    assert payload["withheld_fields"] == ["scan_target"]


def test_no_serialised_file_contains_an_at_sign_with_pending_present(tmp_path):
    """THE invariant, extended: the whole file, pending block included."""
    manifests = [
        bag(scan_target="https://x/y/gary@truesight.me.pdf"),
        bag(qr_id="t2"),
        tree(),
    ]
    aggs, meta = b.build_aggregates(manifests)
    written = b.write_outputs(tmp_path, aggs, meta)
    assert written
    for path in written:
        text = path.read_text(encoding="utf-8")
        assert "@" not in text, f"address leaked into {path.name}"


def test_pending_is_sorted_newest_purchased_first():
    aggs, _ = b.build_aggregates(
        [
            bag(qr_id="old", events=[{"type": "sold", "at": "2026-01-01"}]),
            bag(qr_id="new", events=[{"type": "sold", "at": "2026-12-14"}]),
        ]
    )
    ids = [p["qr_id"] for p in aggs["0a8a4f084e0fe8cd"]["pending"]]
    assert ids == ["new", "old"]


def test_pending_purchased_at_is_blank_when_the_manifest_has_no_sold_date():
    """build_events() stamps a sold event without an `at` -- an honest empty."""
    facts, _ = b.pending_facts(bag())
    assert facts["purchased_at"] == ""


def test_meta_reports_pending_count():
    _, meta = b.build_aggregates([bag(), tree()])
    assert meta["pending_count"] == 1
    assert meta["tree_count"] == 1


# ---------------------------------------------------------------------------
# Stale owner files are pruned (a QR's owner changed, 2026-12-23)
# ---------------------------------------------------------------------------
def test_write_outputs_prunes_stale_owner_files(tmp_path):
    stale = tmp_path / ("a" * 16 + ".json")
    stale.write_text("{}")
    keep_other = tmp_path / "README.json"      # not a token: never touched
    keep_other.write_text("{}")
    aggs = {"b" * 16: {"trees": [], "pending": []}}
    meta = {}
    b.write_outputs(tmp_path, aggs, meta)
    assert not stale.exists()
    assert keep_other.exists()
    assert (tmp_path / ("b" * 16 + ".json")).exists()
    assert (tmp_path / "_meta.json").exists()
    assert meta["pruned_stale_owner_files"] == 1


def test_write_outputs_never_prunes_on_an_empty_run(tmp_path):
    existing = tmp_path / ("c" * 16 + ".json")
    existing.write_text("{}")
    meta = {}
    b.write_outputs(tmp_path, {}, meta)
    assert existing.exists()
    assert meta["pruned_stale_owner_files"] == 0
