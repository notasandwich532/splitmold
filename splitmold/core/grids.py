"""Small helpers for XY rasters shared between the pipeline and tile workers."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass
class Grid2D:
    """A 2D raster; cell (i, j) centre is origin + (i, j) * pitch (mesh XY)."""
    data: np.ndarray
    origin: np.ndarray
    pitch: float

    @classmethod
    def empty(cls, lo_xy, hi_xy, pitch: float, dtype=bool, fill=0) -> "Grid2D":
        lo = np.asarray(lo_xy, dtype=float)
        n = np.ceil((np.asarray(hi_xy) - lo) / pitch).astype(int) + 1
        return cls(np.full(tuple(n), fill, dtype=dtype), lo, float(pitch))

    def save(self, path: str | Path) -> None:
        np.savez_compressed(path, data=self.data, origin=self.origin, pitch=self.pitch)

    @classmethod
    def load(cls, path: str | Path) -> "Grid2D":
        d = np.load(path)
        return cls(d["data"], d["origin"], float(d["pitch"]))

    def _index(self, origin_xy, shape, pitch):
        ix = np.rint((origin_xy[0] + np.arange(shape[0]) * pitch - self.origin[0]) / self.pitch).astype(np.int64)
        iy = np.rint((origin_xy[1] + np.arange(shape[1]) * pitch - self.origin[1]) / self.pitch).astype(np.int64)
        okx = (ix >= 0) & (ix < self.data.shape[0])
        oky = (iy >= 0) & (iy < self.data.shape[1])
        return ix, iy, okx, oky

    def sample(self, origin_xy, shape, pitch, fill=0) -> np.ndarray:
        """Nearest-cell resample onto another grid layout."""
        ix, iy, okx, oky = self._index(origin_xy, shape, pitch)
        out = np.full(tuple(shape), fill, dtype=self.data.dtype)
        out[np.ix_(np.flatnonzero(okx), np.flatnonzero(oky))] = \
            self.data[np.ix_(ix[okx], iy[oky])]
        return out

    def paste_or(self, other: "Grid2D") -> None:
        """OR another (boolean) raster into this one (nearest-cell)."""
        # For each cell of `other`, find our cell.
        ix = np.rint((other.origin[0] + np.arange(other.data.shape[0]) * other.pitch - self.origin[0]) / self.pitch).astype(np.int64)
        iy = np.rint((other.origin[1] + np.arange(other.data.shape[1]) * other.pitch - self.origin[1]) / self.pitch).astype(np.int64)
        okx = (ix >= 0) & (ix < self.data.shape[0])
        oky = (iy >= 0) & (iy < self.data.shape[1])
        sub = other.data[np.ix_(np.flatnonzero(okx), np.flatnonzero(oky))]
        tgt = np.ix_(ix[okx], iy[oky])
        self.data[tgt] = self.data[tgt] | sub

    def mirror_y(self) -> "Grid2D":
        """Same raster seen after a 180 deg rotation about X (y -> -y)."""
        ny = self.data.shape[1]
        origin = np.array([self.origin[0], -(self.origin[1] + (ny - 1) * self.pitch)])
        return Grid2D(self.data[:, ::-1].copy(), origin, self.pitch)

    def cell_centres(self) -> tuple[np.ndarray, np.ndarray]:
        xs = self.origin[0] + np.arange(self.data.shape[0]) * self.pitch
        ys = self.origin[1] + np.arange(self.data.shape[1]) * self.pitch
        return xs, ys
