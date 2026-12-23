"""Resolve where a tree was PLANTED, from SunMint's public plot registry.

Why this exists: a QR manifest's ``lineage.farm/state`` (cols E/F) is where
the *cacao in the bag* was grown. A tree it funds is often planted somewhere
else entirely (e.g. AGL4 cacao from Oscar Farm, Bahia funding a tree on
Fazenda Bom Sucesso, Pará -- ~1,500 km apart). Consumers showed the cacao
origin as the tree's location (KAN: Kirsten's My Trees card, 2026-12-23).

Resolution order for a QR:
  1. SunMint ``trees/index.geojson`` feature whose ``qr_code`` is this QR
     -> its curated ``plot_id``;
  2. otherwise, the plot polygon containing the tree's own lat/lon;
  3. otherwise, the nearest plot edge within ``NEAR_PLOT_M`` (plot boundaries
     are mostly ``approx`` -- a tree a few metres outside is still that farm).
The plot id then maps to ``name`` / ``region`` in ``plots/index.geojson``.

Only coarse, already-public facts are emitted (plot id, farm name, region):
never coordinates, so the per-owner My Trees aggregate stays coordinate-free.
"""

from __future__ import annotations

import json
import math
import re
import urllib.request
from typing import Any

SUNMINT_RAW = "https://raw.githubusercontent.com/TrueSightDAO/sunmint/main"

# "Fazenda Cleide Reforestation Plot 1 (2026-09-08)" -> "Fazenda Cleide";
# "Site Cristo Rei (Cristo Rei Pacaje Para)" -> "Site Cristo Rei".
_PLOT_SUFFIX = re.compile(
    r"\s+(?:(?:Reforestation|Research|Restoration)\s+)?Plot\s+\d+\b.*$", re.I
)
_PAREN_SUFFIX = re.compile(r"\s*\([^)]*\)\s*$")
# A plot named only by its registry code ("V-06-29 Reforestation ...").
_CODE_LIKE = re.compile(r"^[A-Z]{1,4}-\d")


def farm_display_name(plot_name: str) -> str:
    """Human farm name from a plot's name (strips the plot qualifier)."""
    name = _PLOT_SUFFIX.sub("", (plot_name or "").strip())
    return _PAREN_SUFFIX.sub("", name).strip()


def _fetch_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 (fixed https host)
        return json.load(resp)


#: Max distance (metres) from a plot edge for the nearest-plot fallback.
NEAR_PLOT_M = 300.0


def _edge_distance_m(lon: float, lat: float, ring: list) -> float:
    """Shortest distance from a point to a ring's edges (local planar metres)."""
    k = 111_320.0
    kx = k * math.cos(math.radians(lat))
    best = math.inf
    n = len(ring)
    for i in range(n):
        ax, ay = (ring[i][0] - lon) * kx, (ring[i][1] - lat) * k
        bx, by = (ring[(i + 1) % n][0] - lon) * kx, (ring[(i + 1) % n][1] - lat) * k
        dx, dy = bx - ax, by - ay
        seg = dx * dx + dy * dy
        t = 0.0 if seg == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / seg))
        best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


def _point_in_ring(lon: float, lat: float, ring: list) -> bool:
    inside = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
        if (y1 > lat) != (y2 > lat):
            x_cross = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < x_cross:
                inside = not inside
    return inside


def _polygons(geometry: dict) -> list:
    if not geometry:
        return []
    kind = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if kind == "Polygon":
        return [coords]
    if kind == "MultiPolygon":
        return list(coords)
    return []


class PlantingSites:
    """Lookup built once per sync from the two SunMint GeoJSON layers."""

    def __init__(self, trees_geojson: dict | None, plots_geojson: dict | None):
        self.plots: dict[str, dict] = {}
        self._shapes: list[tuple[str, list]] = []
        for feat in (plots_geojson or {}).get("features", []):
            props = feat.get("properties") or {}
            pid = str(props.get("plot_id") or "").strip()
            if not pid:
                continue
            self.plots[pid] = props
            for poly in _polygons(feat.get("geometry") or {}):
                if poly:
                    self._shapes.append((pid, poly))
        self.qr_plot: dict[str, str] = {}
        for feat in (trees_geojson or {}).get("features", []):
            props = feat.get("properties") or {}
            qr = str(props.get("qr_code") or "").strip()
            pid = str(props.get("plot_id") or "").strip()
            if qr and pid and pid in self.plots:
                self.qr_plot[qr] = pid

    @classmethod
    def fetch(cls, base: str = SUNMINT_RAW) -> "PlantingSites":
        return cls(
            _fetch_json(f"{base}/trees/index.geojson"),
            _fetch_json(f"{base}/plots/index.geojson"),
        )

    def plot_at(self, lat: Any, lon: Any) -> str:
        try:
            la, lo = float(lat), float(lon)
        except (TypeError, ValueError):
            return ""
        for pid, poly in self._shapes:
            outer, holes = poly[0], poly[1:]
            if _point_in_ring(lo, la, outer) and not any(
                _point_in_ring(lo, la, h) for h in holes
            ):
                return pid
        best_pid, best_m = "", NEAR_PLOT_M
        for pid, poly in self._shapes:
            d = _edge_distance_m(lo, la, poly[0])
            if d <= best_m:
                best_pid, best_m = pid, d
        return best_pid

    def resolve(self, qr_id: str, lat: Any = None, lon: Any = None) -> dict | None:
        pid = self.qr_plot.get(qr_id) or self.plot_at(lat, lon)
        if not pid:
            return None
        props = self.plots[pid]
        return {
            "plot_id": pid,
            "farm":    self.farm_name(pid),
            "region":  str(props.get("region") or "").strip(),
        }

    def farm_name(self, pid: str) -> str:
        """Display name for the farm a plot belongs to.

        Prefers this plot's own name; when that is only a registry code, uses
        a sibling plot of the same ``farm_id`` that carries a real name.
        """
        props = self.plots[pid]
        own = farm_display_name(str(props.get("name") or ""))
        if own and not _CODE_LIKE.match(own):
            return own
        farm_id = props.get("farm_id")
        if farm_id:
            for other_id, other in self.plots.items():
                if other_id != pid and other.get("farm_id") == farm_id:
                    cand = farm_display_name(str(other.get("name") or ""))
                    if cand and not _CODE_LIKE.match(cand):
                        return cand
        return own
