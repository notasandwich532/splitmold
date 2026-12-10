"""Render a cross-section of a mesh to PNG (debug helper).

    python tests/section_png.py mesh.stl out.png [--axis y] [--at 0] [--overlay other.stl]
"""
import argparse

import numpy as np
import trimesh
from PIL import Image, ImageDraw


def segments(mesh, axis, at):
    normal = np.eye(3)[axis]
    origin = normal * at
    lines = trimesh.intersections.mesh_plane(mesh, normal, origin)
    keep = [i for i in range(3) if i != axis]
    return lines[:, :, keep]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mesh")
    ap.add_argument("out")
    ap.add_argument("--axis", default="y")
    ap.add_argument("--at", type=float, default=0.0)
    ap.add_argument("--overlay", default=None)
    a = ap.parse_args()
    axis = "xyz".index(a.axis)
    sets = [(segments(trimesh.load(a.mesh, force="mesh"), axis, a.at), (255, 140, 30))]
    if a.overlay:
        sets.insert(0, (segments(trimesh.load(a.overlay, force="mesh"), axis, a.at), (120, 160, 255)))
    pts = np.concatenate([s.reshape(-1, 2) for s, _ in sets])
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    W = 900
    scale = (W - 40) / max(hi - lo)
    H = int((hi[1] - lo[1]) * scale) + 40
    img = Image.new("RGB", (W, H), (24, 25, 28))
    d = ImageDraw.Draw(img)

    def px(p):
        return (20 + (p[0] - lo[0]) * scale, H - 20 - (p[1] - lo[1]) * scale)
    for segs, col in sets:
        for s in segs:
            d.line([px(s[0]), px(s[1])], fill=col, width=2)
    img.save(a.out)


if __name__ == "__main__":
    main()
