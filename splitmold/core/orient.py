"""Orientation: a plane (point, normal) in the input mesh's coordinates.

The plane's normal is the pull direction of the (top) pattern half. `plane_transform`
maps the normal to +Z and the plane to z=0, so the rest of the pipeline only ever
deals with a horizontal parting plane / build plate.
"""
from __future__ import annotations

import numpy as np


def rotation_to_z(normal: np.ndarray) -> np.ndarray:
    """3x3 rotation taking unit `normal` to +Z (shortest arc)."""
    n = np.asarray(normal, dtype=float)
    n = n / np.linalg.norm(n)
    z = np.array([0.0, 0.0, 1.0])
    c = float(np.dot(n, z))
    if c > 1 - 1e-12:
        return np.eye(3)
    if c < -1 + 1e-12:                       # 180 deg about X
        return np.diag([1.0, -1.0, -1.0])
    v = np.cross(n, z)
    s = np.linalg.norm(v)
    k = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + k + k @ k * ((1 - c) / s ** 2)


def plane_transform(point: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """4x4 rigid transform: plane normal -> +Z, plane point -> origin."""
    R = rotation_to_z(normal)
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = -R @ np.asarray(point, dtype=float)
    return T


def flip_x() -> np.ndarray:
    """180 deg rotation about X: turns the lower half over so its parting face is its base."""
    T = np.eye(4)
    T[1, 1] = T[2, 2] = -1.0
    return T


def plane_from_points(a, b, c) -> tuple[np.ndarray, np.ndarray]:
    a, b, c = (np.asarray(p, dtype=float) for p in (a, b, c))
    n = np.cross(b - a, c - a)
    norm = np.linalg.norm(n)
    if norm < 1e-12:
        raise ValueError("points are collinear")
    return (a + b + c) / 3, n / norm
