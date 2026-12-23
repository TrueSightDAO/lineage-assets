"""Planting site: where a tree was planted, separate from the bag's cacao origin."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from build_trees_index import tree_facts  # noqa: E402
from lib.manifest import build_manifest  # noqa: E402
from lib.planting_site import PlantingSites, farm_display_name  # noqa: E402

PLOTS = {"features": [
    {"properties": {"plot_id": "PL-002", "name": "Fazenda Bom Sucesso", "region": "Altamira, Para"},
     "geometry": {"type": "Polygon", "coordinates": [[
         [-52.0953, -3.0940], [-52.0948, -3.0942], [-52.0950, -3.0953], [-52.0959, -3.0949], [-52.0953, -3.0940]]]}},
    {"properties": {"plot_id": "V-06-29", "name": "La do Sitio", "region": "Medicilandia, Para"},
     "geometry": {"type": "MultiPolygon", "coordinates": [[[
         [-51.86, -3.39], [-51.84, -3.39], [-51.84, -3.38], [-51.86, -3.38], [-51.86, -3.39]]]]}},
    {"properties": {"plot_id": ""}, "geometry": None},
]}
TREES = {"features": [
    {"properties": {"qr_code": "QR_CURATED", "plot_id": "V-06-29"}},
    {"properties": {"qr_code": "QR_UNKNOWN_PLOT", "plot_id": "NOPE"}},
    {"properties": {"qr_code": "", "plot_id": "PL-002"}},
]}


def sites():
    return PlantingSites(TREES, PLOTS)


def test_curated_qr_plot_wins_over_coordinates():
    # Coordinates sit inside PL-002, but SunMint curated this QR onto V-06-29.
    assert sites().resolve("QR_CURATED", "-3.0945", "-52.0950")["plot_id"] == "V-06-29"


def test_falls_back_to_point_in_polygon():
    s = sites().resolve("2024PF_20250505_28", "-3.094517", "-52.094956")
    assert s == {"plot_id": "PL-002", "farm": "Fazenda Bom Sucesso", "region": "Altamira, Para"}


def test_multipolygon_and_unknown_plot_ids():
    assert sites().resolve("QR_UNKNOWN_PLOT", "-3.385", "-51.85")["plot_id"] == "V-06-29"


def test_outside_every_plot_or_bad_coords_is_none():
    assert sites().resolve("X", "-10.0", "-40.0") is None
    assert sites().resolve("X", "", None) is None
    assert sites().resolve("X", "abc", "1") is None


def test_hole_excludes_point():
    plots = {"features": [{"properties": {"plot_id": "H", "name": "H", "region": "R"},
        "geometry": {"type": "Polygon", "coordinates": [
            [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]],
            [[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]]]}}]}
    s = PlantingSites(None, plots)
    assert s.plot_at(5, 5) == ""
    assert s.plot_at(1, 1) == "H"


def _row(lat="-3.094517", lon="-52.094956"):
    row = [""] * 36
    row[0], row[3], row[4], row[5], row[6] = "2024PF_20250505_28", "ASSIGNED_TO_TREE", "Oscar Farm", "Bahia", "Brazil"
    row[13], row[14], row[15] = "20260903", lat, lon
    return row


def test_manifest_keeps_cacao_origin_and_adds_planting_site():
    m = build_manifest(_row(), planting_sites=sites())
    assert m["lineage"]["farm"] == "Oscar Farm" and m["lineage"]["state"] == "Bahia"
    assert m["lineage"]["planting_site"]["farm"] == "Fazenda Bom Sucesso"


def test_manifest_without_lookup_or_match_has_no_planting_site():
    assert "planting_site" not in build_manifest(_row())["lineage"]
    assert "planting_site" not in build_manifest(_row("-10", "-40"), planting_sites=sites())["lineage"]


def test_my_trees_aggregate_gets_farm_and_region_but_no_coordinates():
    facts, _ = tree_facts(build_manifest(_row(), planting_sites=sites()))
    assert facts["planting_farm"] == "Fazenda Bom Sucesso"
    assert facts["planting_region"] == "Altamira, Para"
    assert "latitude" not in facts and "-3.094517" not in str(facts)


def test_farm_display_name_strips_plot_qualifiers():
    assert farm_display_name("Fazenda Cleide Reforestation Plot 1 (2026-09-08)") == "Fazenda Cleide"
    assert farm_display_name("Paulo La do Sitio Plot 1 (farmstead)") == "Paulo La do Sitio"
    assert farm_display_name("Site Cristo Rei (Cristo Rei Pacaje Para)") == "Site Cristo Rei"
    assert farm_display_name("Fazenda Bom Sucesso") == "Fazenda Bom Sucesso"
    assert farm_display_name("") == ""


def test_code_named_plot_borrows_sibling_farm_name():
    plots = {"features": [
        {"properties": {"plot_id": "V-06-29", "farm_id": "paulo", "name": "Paulo La do Sitio Plot 1 (farmstead)"},
         "geometry": None},
        {"properties": {"plot_id": "V-06-29-r1", "farm_id": "paulo", "region": "Medio Xingu, Para",
                        "name": "V-06-29 Reforestation Plot 1 (2026-09-07 SE pocket)"},
         "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]]}},
        {"properties": {"plot_id": "Z-1", "farm_id": "lonely", "name": "Z-1 Plot 1"}, "geometry": None},
        {"properties": {"plot_id": "Y-1", "name": "Y-1 Restoration Plot 2"}, "geometry": None},
    ]}
    s = PlantingSites(None, plots)
    assert s.resolve("Q", 1, 1) == {"plot_id": "V-06-29-r1", "farm": "Paulo La do Sitio", "region": "Medio Xingu, Para"}
    assert s.farm_name("Z-1") == "Z-1"   # no named sibling: keep what we have
    assert s.farm_name("Y-1") == "Y-1"   # no farm_id at all


def test_tree_just_outside_an_approx_boundary_gets_nearest_plot():
    # ~50 m west of PL-002's western corner: still Fazenda Bom Sucesso.
    assert sites().resolve("X", "-3.0949", "-52.0964")["plot_id"] == "PL-002"


def test_nearest_plot_ignores_plots_beyond_threshold_and_degenerate_edges():
    plots = {"features": [{"properties": {"plot_id": "P", "name": "P", "region": "R"},
        "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [0, 0], [0.001, 0], [0.001, 0.001], [0, 0]]]}}]}
    s = PlantingSites(None, plots)
    assert s.plot_at(0.0011, -0.0005) == "P"      # ~60 m from an edge (lat, lon)
    assert s.plot_at(0.05, 0.05) == ""            # kilometres away
