"""Apply parting-face features to a finished half."""
from __future__ import annotations

import numpy as np
import trimesh

from .base import Half, PartingFeature


def apply_features(mesh: trimesh.Trimesh, feature: PartingFeature,
                   points: list[tuple[float, float]], half: Half, log=print,
                   z0: float = 0.0, item: str = "pin", where: str | None = None
                   ) -> trimesh.Trimesh:
    """`points` are in the TOP half's parting-face frame; the bottom half sees (x, -y).
    The face they go in is the plane z = z0 (0 for a split half; a one-piece pattern's
    base otherwise), with the material above it. `item` and `where` name a point and
    the piece in the log."""
    from ..split import _from_manifold, _to_manifold

    if not points:
        return mesh
    where = where or f"{half} half"
    if not mesh.is_watertight:
        trimesh.repair.fill_holes(mesh)
        mesh.fix_normals()
    man = _to_manifold(mesh)
    if man.status().name != "NoError":
        log(f"  WARNING: {where} is not a valid solid ({man.status().name}); "
            f"{feature.label.lower()} skipped")
        return mesh

    # Break-through check: material above each point must exceed the feature depth.
    xy = np.array([(x, y if half == "top" else -y) for x, y in points], dtype=float)
    # From below the face: the rebuilt face can sit a few microns off z0, so a ray
    # starting just above it could hit the face itself. Hits near z0 are the face.
    origins = np.column_stack([xy, np.full(len(xy), z0 - 1.0)])
    locs, ray_idx, _ = mesh.ray.intersects_location(origins, np.tile([0, 0, 1.0], (len(xy), 1)))
    face_tol = min(0.2, 0.25 * feature.depth)
    for k in range(len(xy)):
        hits = locs[ray_idx == k][:, 2] - z0 if len(locs) else np.empty(0)
        hits = hits[hits > face_tol]
        thickness = float(hits.min()) if len(hits) else 0.0
        if thickness <= feature.depth + 0.5:
            log(f"  WARNING: {item} {k + 1} at ({points[k][0]:.1f}, {points[k][1]:.1f}): "
                f"{where} is only {thickness:.1f}mm thick there - a {feature.depth:.1f}mm "
                f"hole may break through")

    for x, y in xy:
        geo = feature.build(float(x), float(y), half)
        if geo.subtract is not None:
            man = man - geo.subtract.translate((0.0, 0.0, z0))
        if geo.add is not None:
            man = man + geo.add.translate((0.0, 0.0, z0))
    out = _from_manifold(man)
    log(f"  {where}: {len(points)} {feature.label.lower()} applied")
    return out
