"""map/adopted.geojson: adopted trees for the shared map, with shortened names."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_adopted_map as bam  # noqa: E402


def _tree(qr, name="Kirsten Ritschel", lat="-3.094517", lon="-52.094956", linked="Edgar_1", **extra):
    m = {
        "qr_id": qr,
        "asset_type": "tree",
        "tree_guardian_name": name,
        "owner_email_hash": "8eb5c07cab73b76d",
        "scan_target": f"https://truesight.me/qr/?id={qr}",
        "lineage": {
            "latitude": lat,
            "longitude": lon,
            "linked_tree": linked,
            "planted_at": "2026-09-03",
            "planting_site": {"plot_id": "PL-002", "farm": "Fazenda Bom Sucesso", "region": "Altamira, Para"},
        },
    }
    m.update(extra)
    return m


def test_short_name():
    assert bam.short_name("Kirsten Ritschel") == "Kirsten R."
    assert bam.short_name("Amy Elizabeth Griffin") == "Amy G."
    assert bam.short_name("Angela Eisenberg-Hammit") == "Angela E."
    assert bam.short_name("D'Artanyan Damoiseaux") == "D'Artanyan D."
    assert bam.short_name("Jae") == "Jae"
    assert bam.short_name("  ") == ""
    assert bam.short_name(None) == ""


def test_feature_shape_and_allowlist():
    f = bam.feature(_tree("Q1"))
    assert f["geometry"] == {"type": "Point", "coordinates": [-52.094956, -3.094517]}
    assert set(f["properties"]) == set(bam.FEATURE_FIELDS)
    assert f["properties"]["guardian"] == "Kirsten R."
    assert f["properties"]["planting_farm"] == "Fazenda Bom Sucesso"
    assert "Ritschel" not in json.dumps(f)
    assert "8eb5c07cab73b76d" not in json.dumps(f)


def test_skips_non_adopted():
    assert bam.feature(_tree("Q1", linked="")) is None
    assert bam.feature(_tree("Q1", lat="")) is None
    assert bam.feature(_tree("Q1", lat="0", lon="0")) is None
    assert bam.feature(_tree("Q1", lat="abc")) is None
    assert bam.feature(dict(_tree("Q1"), asset_type="bag")) is None


def test_unnamed_tree_still_mapped():
    f = bam.feature(_tree("Q1", name=""))
    assert f["properties"]["guardian"] == ""


def test_at_sign_dropped():
    f = bam.feature(_tree("Q1", name="kirsten@example.com"))
    assert f["properties"]["guardian"] == ""
    f = bam.feature(_tree("Q1", scan_target="https://x/a@b.pdf"))
    assert f["properties"]["scan_target"] == ""


def test_build_and_write(tmp_path, monkeypatch):
    qrs = tmp_path / "qrs"
    qrs.mkdir()
    (qrs / "Q1.json").write_text(json.dumps(_tree("Q1")))
    (qrs / "Q2.json").write_text(json.dumps(_tree("Q2", linked="")))
    (qrs / "bad.json").write_text("{not json")
    out = tmp_path / "map" / "adopted.geojson"
    monkeypatch.setattr(sys, "argv", ["x", "--qrs-dir", str(qrs), "--out", str(out)])
    bam.main()
    text = out.read_text()
    fc = json.loads(text)
    assert [f["properties"]["qr_id"] for f in fc["features"]] == ["Q1"]
    assert "@" not in text
    assert "generated_at" not in fc  # stable output: no churn commits


def test_sync_runs_adopted_map_build():
    src = (Path(__file__).resolve().parents[1] / "scripts" / "sync_lineage_assets.py").read_text()
    assert "scripts/build_adopted_map.py" in src
    assert src.index("build_trees_index.py") < src.index("build_adopted_map.py") < src.index("# 3. commit")
