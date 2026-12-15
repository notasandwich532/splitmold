"""Orbit camera (Z-up) with perspective or orthographic projection, and picking rays."""
from __future__ import annotations

import math

import numpy as np


def perspective(fovy_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fovy_deg) / 2)
    m = np.zeros((4, 4), dtype=np.float32)
    m[0, 0] = f / aspect
    m[1, 1] = f
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = 2 * far * near / (near - far)
    m[3, 2] = -1.0
    return m


def orthographic(half_h: float, aspect: float, near: float, far: float) -> np.ndarray:
    half_w = half_h * aspect
    m = np.zeros((4, 4), dtype=np.float32)
    m[0, 0] = 1.0 / half_w
    m[1, 1] = 1.0 / half_h
    m[2, 2] = -2.0 / (far - near)
    m[2, 3] = -(far + near) / (far - near)
    m[3, 3] = 1.0
    return m


def look_at(eye: np.ndarray, target: np.ndarray, up: np.ndarray) -> np.ndarray:
    f = target - eye
    f = f / np.linalg.norm(f)
    s = np.cross(f, up)
    if np.linalg.norm(s) < 1e-9:            # looking straight along up
        s = np.cross(f, np.array([0.0, 1.0, 0.0]))
    s = s / np.linalg.norm(s)
    u = np.cross(s, f)
    m = np.eye(4, dtype=np.float32)
    m[0, :3], m[1, :3], m[2, :3] = s, u, -f
    m[:3, 3] = -m[:3, :3] @ eye
    return m


class OrbitCamera:
    PRESETS = {
        "iso": (-45.0, 30.0), "front": (-90.0, 0.0), "back": (90.0, 0.0),
        "left": (180.0, 0.0), "right": (0.0, 0.0), "top": (-90.0, 89.9),
        "bottom": (-90.0, -89.9),
    }

    def __init__(self):
        self.target = np.zeros(3)
        self.distance = 100.0
        self.yaw = -45.0      # degrees around Z
        self.pitch = 30.0     # degrees above XY plane
        self.fovy = 35.0
        self.aspect = 1.0
        self.scene_radius = 50.0
        self.ortho = False    # orthographic: no perspective, parallel edges stay parallel

    # -- matrices ------------------------------------------------------------
    @property
    def eye(self) -> np.ndarray:
        y, p = math.radians(self.yaw), math.radians(self.pitch)
        d = np.array([math.cos(p) * math.cos(y), math.cos(p) * math.sin(y), math.sin(p)])
        return self.target + d * self.distance

    def view(self) -> np.ndarray:
        return look_at(self.eye, self.target, np.array([0.0, 0.0, 1.0]))

    @property
    def half_height(self) -> float:
        """Half the visible height at the target. Orthographic uses the same value, so
        switching modes keeps the object the same size there, and zoom (distance) works
        the same way in both."""
        return self.distance * math.tan(math.radians(self.fovy) / 2)

    def proj(self) -> np.ndarray:
        if self.ortho:
            # The eye stays where perspective would put it, with a depth range around the
            # target. Orthographic depth is linear (even precision), so the range can be
            # generous and keep the whole build-plate grid.
            span = self.scene_radius * 20 + self.distance
            near = self.distance - span
            far = self.distance + span
            return orthographic(self.half_height, self.aspect, near, far)
        near = max(self.distance - self.scene_radius * 2, self.distance * 0.01, 0.01)
        far = self.distance + self.scene_radius * 4
        return perspective(self.fovy, self.aspect, near, far)

    def view_proj(self) -> np.ndarray:
        return self.proj() @ self.view()

    # -- interaction -----------------------------------------------------------
    def orbit(self, dx: float, dy: float) -> None:
        self.yaw -= dx * 0.4
        self.pitch = float(np.clip(self.pitch + dy * 0.4, -89.9, 89.9))

    def pan(self, dx: float, dy: float, viewport_h: float) -> None:
        v = self.view()
        right, up = v[0, :3], v[1, :3]
        scale = 2 * self.half_height / max(viewport_h, 1)
        self.target = self.target + (-dx * right + dy * up) * scale

    def zoom(self, steps: float) -> None:
        self.distance = float(np.clip(self.distance * (0.88 ** steps),
                                      self.scene_radius * 0.05, self.scene_radius * 50))

    def preset(self, name: str) -> None:
        self.yaw, self.pitch = self.PRESETS[name]

    def fit(self, bounds: np.ndarray) -> None:
        lo, hi = np.asarray(bounds, dtype=float)
        self.target = (lo + hi) / 2
        self.scene_radius = max(float(np.linalg.norm(hi - lo)) / 2, 1e-3)
        self.distance = self.scene_radius / math.sin(math.radians(self.fovy) / 2) * 1.1

    # -- picking ---------------------------------------------------------------
    def ray(self, px: float, py: float, w: int, h: int) -> tuple[np.ndarray, np.ndarray]:
        """World-space ray through pixel (px, py), origin top-left."""
        ndc = np.array([2 * px / w - 1, 1 - 2 * py / h, -1.0, 1.0])
        inv = np.linalg.inv(self.view_proj())
        p0 = inv @ ndc
        p1 = inv @ np.array([ndc[0], ndc[1], 1.0, 1.0])
        p0, p1 = p0[:3] / p0[3], p1[:3] / p1[3]
        d = p1 - p0
        return p0, d / np.linalg.norm(d)

    def project(self, p, w: int, h: int) -> tuple[float, float] | None:
        """Pixel (origin top-left) of world point p; None if it is behind the camera."""
        c = self.view_proj() @ np.array([p[0], p[1], p[2], 1.0])
        if c[3] <= 1e-9:
            return None
        return (c[0] / c[3] + 1) * 0.5 * w, (1 - c[1] / c[3]) * 0.5 * h

    def unproject(self, px: float, py: float, depth01: float, w: int, h: int) -> np.ndarray:
        ndc = np.array([2 * px / w - 1, 1 - 2 * py / h, depth01 * 2 - 1, 1.0])
        p = np.linalg.inv(self.view_proj()) @ ndc
        return p[:3] / p[3]
