"""Guard: the My Trees cache must be rebuilt BY the sync, not by hand.

trees/ is derived from qrs/<id>.json. When it was built manually it silently
rotted -- on 2026-12-12 it held 37 tree entries / 0 guardian names while qrs/
held 95 / 22, because nobody re-ran it after the manifests gained names.
"""

from pathlib import Path

SRC = (
    Path(__file__).resolve().parent.parent / "scripts" / "sync_lineage_assets.py"
).read_text()


def test_sync_invokes_build_trees_index():
    assert "build_trees_index.py" in SRC, (
        "sync_lineage_assets.py no longer rebuilds the My Trees cache; trees/ "
        "will go stale exactly as it did on 2026-12-12"
    )


def test_trees_build_runs_after_the_seed():
    """Ordering matters: building before the seed republishes stale names."""
    seed_at = SRC.index("seed_from_sheet.py")
    trees_at = SRC.index("build_trees_index.py")
    assert trees_at > seed_at, (
        "build_trees_index.py must run AFTER seed_from_sheet.py, otherwise it "
        "reads the previous run's manifests and guardian names lag one deploy"
    )


def test_trees_build_targets_qrs_and_trees_dirs():
    assert '"--qrs-dir", "qrs"' in SRC
    assert '"--out-dir", "trees"' in SRC
