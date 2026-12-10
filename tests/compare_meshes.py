"""Compare two meshes (regression check): volume, bounds, symmetric Hausdorff.

    python tests/compare_meshes.py a.stl b.stl [--samples N]
    python tests/compare_meshes.py a.stl          # just print stats
"""
import argparse

import numpy as np
import trimesh


def stats(m: trimesh.Trimesh) -> dict:
    return {
        "faces": len(m.faces),
        "watertight": bool(m.is_watertight),
        "volume": float(m.volume) if m.is_watertight else float("nan"),
        "bounds": np.round(m.bounds, 3).tolist(),
    }


def hausdorff(a: trimesh.Trimesh, b: trimesh.Trimesh, samples: int = 20000) -> tuple[float, float]:
    """Return (max, mean) symmetric surface distance estimated from samples."""
    pa = a.sample(samples)
    pb = b.sample(samples)
    _, da, _ = trimesh.proximity.closest_point(b, pa)
    _, db, _ = trimesh.proximity.closest_point(a, pb)
    d = np.concatenate([da, db])
    return float(d.max()), float(d.mean())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b", nargs="?")
    ap.add_argument("--samples", type=int, default=20000)
    args = ap.parse_args()

    a = trimesh.load(args.a, force="mesh")
    print("A:", stats(a))
    if args.b:
        b = trimesh.load(args.b, force="mesh")
        print("B:", stats(b))
        hmax, hmean = hausdorff(a, b, args.samples)
        print(f"Hausdorff max={hmax:.4f} mean={hmean:.4f}")


if __name__ == "__main__":
    main()
