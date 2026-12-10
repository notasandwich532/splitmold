"""Generate synthetic test meshes into tests/fixtures/.

    python tests/make_fixtures.py
"""
from pathlib import Path

import numpy as np
import trimesh

OUT = Path(__file__).parent / "fixtures"


def mushroom() -> trimesh.Trimesh:
    """Stem + domed cap: the cap overhang is an undercut that must be filled."""
    stem = trimesh.creation.cylinder(radius=4.0, height=10.0, sections=64)
    stem.apply_translation([0, 0, 5.0])
    cap = trimesh.creation.icosphere(subdivisions=4, radius=9.0)
    cap.apply_scale([1.0, 1.0, 0.6])
    cap.apply_translation([0, 0, 12.0])
    m = trimesh.boolean.union([stem, cap], engine="manifold")
    m.apply_translation([0, 0, -m.bounds[0][2]])
    return m


def box_with_pocket() -> trimesh.Trimesh:
    """20x20x10 box with a 8x8x5 pocket open to the underside (a recess)."""
    box = trimesh.creation.box([20, 20, 10])
    box.apply_translation([0, 0, 5])
    pocket = trimesh.creation.box([8, 8, 5])
    pocket.apply_translation([0, 0, 2.5 - 0.01])
    m = trimesh.boolean.difference([box, pocket], engine="manifold")
    return m


def capsule_split() -> trimesh.Trimesh:
    """Lying capsule (a typical split pattern) with a wider upper half (an egg shape),
    so the two halves have different parting outlines at z = 0."""
    m = trimesh.creation.capsule(height=24.0, radius=7.0, count=[48, 24])
    m.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0]))
    v = m.vertices.copy()
    up = v[:, 2] > 0
    v[up, 2] *= 1.3
    m.vertices = v
    return m


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, fn in [("mushroom", mushroom), ("box_with_pocket", box_with_pocket),
                     ("capsule_split", capsule_split)]:
        m = fn()
        assert m.is_watertight, name
        m.export(OUT / f"{name}.stl")
        print(f"{name}: faces={len(m.faces)} extents={np.round(m.extents, 2)}")


if __name__ == "__main__":
    main()
