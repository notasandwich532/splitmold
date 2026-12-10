"""Search for the best flat parting plane of a split pattern.

Score = material the two drafted halves add to the part (lower = truer shape):

* Undercut fill. Each half is pulled away from the plane, so every column (a line
  along the pull direction n) is filled solid from where the plane crosses it to the
  column's far end. With zmin/zmax the column's lowest/highest surface point along n
  and h the plane height, the two halves hold max(zmax, h) - min(zmin, h) of that
  column. Summed over columns, minus the part's volume, that is the fill: exact for a
  flat split, and it needs only two depth maps per direction (no inside/outside test,
  so meshes with small holes work too). The fill for every h comes out of one pass.
* Draft growth, added for the best candidates on a coarse voxel grid with the
  pipeline's own round draft (voxel_draft.draft_down).

The depth maps are rendered with OpenGL (max blending of z and -z: ~1 ms a direction
for 500k faces); without OpenGL they are binned from surface samples instead, which
is slower and overcounts columns at the outline.

Rules (from the user):
* a direction is not allowed if the part then stands more than `max_aspect` times as
  tall as its narrowest width (minimum width of its outline in the flask);
* among plane heights whose fill is within `tol` of the best, take the one closest to
  the middle (both halves as equally deep as possible);
* candidates within `tol` of each other are ranked by the bigger parting face.

Only the plane's normal and height matter for a split (turning the part about the
normal changes nothing), and n and -n give the same split: the search covers a
hemisphere of directions, then refines the best ones locally.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


class SearchCancelled(Exception):
    pass


@dataclass
class Candidate:
    normal: np.ndarray            # pull direction of the top half (mesh coordinates)
    offset: float                 # plane: dot(x, normal) == offset
    fill: float                   # mm3 added by undercut filling
    draft: float = float("nan")   # mm3 added by draft (coarse estimate)
    top_height: float = 0.0       # mm, plane to the top of the part
    bottom_height: float = 0.0
    face_area: float = 0.0        # mm2, parting face of the (filled) halves
    width: float = 0.0            # narrowest width of the outline in the flask
    good_range: tuple[float, float] = (0.0, 0.0)   # plane heights within tol of the best
    extra: dict = field(default_factory=dict)

    @property
    def added(self) -> float:
        return self.fill + (0.0 if math.isnan(self.draft) else self.draft)

    @property
    def height(self) -> float:
        return self.top_height + self.bottom_height

    def point(self, centre) -> np.ndarray:
        """A point on the plane: `centre` moved onto it along the normal."""
        n, c = self.normal, np.asarray(centre, float)
        return c + n * (self.offset - float(np.dot(c, n)))


def basis(n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    a = np.array([1.0, 0, 0]) if abs(n[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(n, a)
    u /= np.linalg.norm(u)
    return u, np.cross(n, u)


def fibonacci_hemisphere(count: int) -> np.ndarray:
    """~evenly spread unit vectors with z >= 0."""
    i = np.arange(count) + 0.5
    z = 1 - i / count                      # (0, 1]
    r = np.sqrt(1 - z * z)
    phi = i * math.pi * (3 - math.sqrt(5))
    return np.stack([r * np.cos(phi), r * np.sin(phi), z], axis=1)


def min_width(xy: np.ndarray) -> float:
    """Narrowest width of a 2D point set (rotating calipers over its hull edges)."""
    if len(xy) < 3:
        return 0.0
    from scipy.spatial import ConvexHull
    try:
        hull = xy[ConvexHull(xy).vertices]
    except Exception:
        return float(np.min(np.ptp(xy, axis=0)))
    e = np.roll(hull, -1, axis=0) - hull
    e = e[np.linalg.norm(e, axis=1) > 1e-12]
    d = e / np.linalg.norm(e, axis=1, keepdims=True)
    normals = np.stack([-d[:, 1], d[:, 0]], axis=1)
    proj = hull @ normals.T                # (hull points, edges)
    return float(np.min(proj.max(axis=0) - proj.min(axis=0)))


# ---------------------------------------------------------------------------- depth
_VS = """
#version 330
uniform mat3 rot;      // rows u, v, n (written column-major)
uniform vec3 centre;
uniform float inv_r;
in vec3 in_pos;
out float z;
void main() {
    vec3 p = rot * (in_pos - centre);
    z = p.z;
    gl_Position = vec4(p.xy * inv_r, 0.0, 1.0);
}
"""
_FS = """
#version 330
in float z;
out vec2 f;
void main() { f = vec2(z, -z); }
"""
EMPTY = -1e30


class GLDepth:
    """Max/min depth along n of every pixel of a square covering the bounding sphere."""

    def __init__(self, mesh, res: int, centre: np.ndarray, radius: float):
        import moderngl
        self.res, self.centre, self.radius = res, centre, radius
        self.cell = 2 * radius / res
        self.ctx = moderngl.create_standalone_context(require=330)
        self.prog = self.ctx.program(vertex_shader=_VS, fragment_shader=_FS)
        self.vbo = self.ctx.buffer(np.ascontiguousarray(mesh.triangles, dtype="f4").tobytes())
        self.vao = self.ctx.vertex_array(self.prog, [(self.vbo, "3f", "in_pos")])
        self.tex = self.ctx.texture((res, res), 2, dtype="f4")
        self.fbo = self.ctx.framebuffer(color_attachments=[self.tex])
        self.prog["centre"].value = tuple(float(x) for x in centre)
        self.prog["inv_r"].value = 1.0 / radius
        self.ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)
        self.ctx.enable(moderngl.BLEND)
        self.ctx.blend_equation = moderngl.MAX
        self.ctx.blend_func = moderngl.ONE, moderngl.ONE

    def maps(self, n: np.ndarray):
        u, v = basis(n)
        self.prog["rot"].write(np.stack([u, v, n]).astype("f4").T.tobytes())
        self.fbo.use()
        self.fbo.clear(EMPTY, EMPTY, 0.0, 0.0)
        self.vao.render()
        img = np.frombuffer(self.fbo.read(components=2, dtype="f4"), "f4").reshape(
            self.res, self.res, 2)
        off = float(np.dot(self.centre, n))            # depth is measured from the centre
        return img[..., 0], img[..., 1], off

    def release(self):
        for o in (self.vao, self.vbo, self.fbo, self.tex, self.prog):
            o.release()
        self.ctx.release()


class PointDepth:
    """Fallback without OpenGL: the same maps binned from surface samples."""

    def __init__(self, mesh, res: int, centre: np.ndarray, radius: float, samples=300_000):
        self.res, self.centre, self.radius = res, centre, radius
        self.cell = 2 * radius / res
        pts, _ = __import__("trimesh").sample.sample_surface(mesh, samples, seed=0)
        self.points = np.vstack([pts, mesh.vertices]) - centre

    def maps(self, n: np.ndarray):
        u, v = basis(n)
        p = self.points
        ia = np.clip(((p @ u) / self.radius * 0.5 + 0.5) * self.res, 0, self.res - 1).astype(int)
        ib = np.clip(((p @ v) / self.radius * 0.5 + 0.5) * self.res, 0, self.res - 1).astype(int)
        z = (p @ n).astype(np.float32)
        hi = np.full((self.res, self.res), EMPTY, np.float32)
        lo = np.full((self.res, self.res), EMPTY, np.float32)
        np.maximum.at(hi, (ib, ia), z)
        np.maximum.at(lo, (ib, ia), -z)
        return hi, lo, float(np.dot(self.centre, n))

    def release(self):
        pass


class Columns:
    """zmin/zmax (along n, mesh coordinates) of every occupied pixel."""

    def __init__(self, zmax_img, negmin_img, off: float, cell: float, n: np.ndarray):
        occ = zmax_img > EMPTY * 0.5
        self.ib, self.ia = np.nonzero(occ)
        self.zmax = zmax_img[occ].astype(np.float64) + off
        self.zmin = -negmin_img[occ].astype(np.float64) + off
        self.cell, self.n, self.occ = cell, n, occ
        self.zlo, self.zhi = float(self.zmin.min()), float(self.zmax.max())

    def width(self) -> float:
        # the outline's left/right-most pixel of each row is enough for the hull
        rows = np.flatnonzero(self.occ.any(axis=1))
        first = self.occ[rows].argmax(axis=1)
        last = self.occ.shape[1] - 1 - self.occ[rows, ::-1].argmax(axis=1)
        xy = np.concatenate([np.stack([first, rows], 1), np.stack([last, rows], 1)])
        return (min_width(xy.astype(float)) + 1) * self.cell

    def envelope(self, hs: np.ndarray) -> np.ndarray:
        """Volume of the two filled halves for each plane height in `hs` (sorted)."""
        n = len(self.zmax)
        # sum max(zmax, h) = sum of zmax above h + h * count(zmax <= h)
        k = np.searchsorted(hs, self.zmax, side="left")      # zmax <= hs[j] for j >= k
        cnt = np.bincount(k, minlength=len(hs) + 1)[:len(hs)]
        sm = np.bincount(k, weights=self.zmax, minlength=len(hs) + 1)[:len(hs)]
        c_le, s_le = np.cumsum(cnt), np.cumsum(sm)
        upper = (self.zmax.sum() - s_le) + hs * c_le
        # sum min(zmin, h) = sum of zmin below h + h * count(zmin >= h)
        k = np.searchsorted(hs, self.zmin, side="right")     # zmin < hs[j] for j >= k
        cnt = np.bincount(k, minlength=len(hs) + 1)[:len(hs)]
        sm = np.bincount(k, weights=self.zmin, minlength=len(hs) + 1)[:len(hs)]
        c_lt, s_lt = np.cumsum(cnt), np.cumsum(sm)
        lower = s_lt + hs * (n - c_lt)
        return (upper - lower) * self.cell ** 2

    def face_area(self, h: float) -> float:
        return float(np.count_nonzero((self.zmin < h) & (self.zmax > h))) * self.cell ** 2


# ---------------------------------------------------------------------------- search
class PartingSearch:
    def __init__(self, mesh, draft_angle_deg: float = 6.0, max_aspect: float = 2.0,
                 tol_frac: float = 0.005, res: int = 512, progress=None, cancelled=None,
                 use_gl: bool = True):
        self.mesh = mesh
        self.draft = float(draft_angle_deg)
        self.max_aspect = float(max_aspect)
        self.progress = progress or (lambda f, msg: None)
        self.cancelled = cancelled or (lambda: False)
        self.centre = mesh.bounds.mean(axis=0)
        radius = float(np.linalg.norm(mesh.vertices - self.centre, axis=1).max()) * 1.02
        self.depth = None
        if use_gl:
            try:
                self.depth = GLDepth(mesh, res, self.centre, radius)
            except Exception:
                self.depth = None
        if self.depth is None:
            self.depth = PointDepth(mesh, min(res, 256), self.centre, radius)
        self.gpu = isinstance(self.depth, GLDepth)
        self.volume = abs(float(mesh.volume))
        self.tol = max(tol_frac * self.volume, 1e-9)
        self.evals = 0

    def close(self):
        if self.depth is not None:
            self.depth.release()
            self.depth = None

    def columns(self, n: np.ndarray) -> Columns:
        n = np.asarray(n, float)
        n = n / np.linalg.norm(n)
        hi, lo, off = self.depth.maps(n)
        return Columns(hi, lo, off, self.depth.cell, n)

    # -- one direction -------------------------------------------------------------
    def evaluate(self, n: np.ndarray) -> Candidate | None:
        """Best plane height for direction n (None if n breaks the height rule)."""
        if self.cancelled():
            raise SearchCancelled()
        self.evals += 1
        c = self.columns(n)
        H = c.zhi - c.zlo
        width = c.width()
        if H > self.max_aspect * width:
            return None
        margin = max(0.02 * H, c.cell)
        hs = np.linspace(c.zlo + margin, c.zhi - margin, 400)
        env = c.envelope(hs)
        i0 = int(np.argmin(env))
        ok = env <= env[i0] + self.tol
        # the fill is convex in h: its near-best heights form one run around the minimum
        lo = i0 - int(np.argmin(ok[i0::-1])) + 1 if not ok[:i0 + 1].all() else 0
        hi = i0 + int(np.argmin(ok[i0:])) - 1 if not ok[i0:].all() else len(hs) - 1
        mid = 0.5 * (c.zlo + c.zhi)                        # equal flask depths
        h = float(np.clip(mid, hs[lo], hs[hi]))
        fill = float(c.envelope(np.array([h]))[0]) - self.volume
        return Candidate(c.n.copy(), h, max(fill, 0.0), top_height=c.zhi - h,
                         bottom_height=h - c.zlo, face_area=c.face_area(h), width=width,
                         good_range=(float(hs[lo]), float(hs[hi])))

    # -- draft on a coarse voxel grid ----------------------------------------------
    def add_draft(self, cand: Candidate, max_cells: int = 8_000_000) -> None:
        from .voxel_draft import draft_down
        c = self.columns(cand.normal)
        H = cand.height
        grow = H * math.tan(math.radians(self.draft))
        # coarsen the depth maps by f x f blocks so the voxel grid stays small
        span = (np.ptp(c.ia) + 1, np.ptp(c.ib) + 1)
        f = 1
        while ((span[0] / f + 2 * grow / (c.cell * f)) * (span[1] / f + 2 * grow / (c.cell * f))
               * (H / (c.cell * f)) > max_cells):
            f += 1
        cell = c.cell * f
        hi_img = np.full(c.occ.shape, -np.inf)
        lo_img = np.full(c.occ.shape, np.inf)
        hi_img[c.ib, c.ia], lo_img[c.ib, c.ia] = c.zmax, c.zmin
        r = c.occ.shape[0]
        pad_to = -(-r // f) * f
        hi_img = np.pad(hi_img, ((0, pad_to - r), (0, pad_to - r)), constant_values=-np.inf)
        lo_img = np.pad(lo_img, ((0, pad_to - r), (0, pad_to - r)), constant_values=np.inf)
        hi_img = hi_img.reshape(pad_to // f, f, pad_to // f, f).max(axis=(1, 3))
        lo_img = lo_img.reshape(pad_to // f, f, pad_to // f, f).min(axis=(1, 3))
        occ = np.isfinite(hi_img)
        rows, cols = np.nonzero(occ)
        r0, r1, c0, c1 = rows.min(), rows.max() + 1, cols.min(), cols.max() + 1
        pad = int(math.ceil(grow / cell)) + 2
        hi_img, lo_img, occ = (a[r0:r1, c0:c1] for a in (hi_img, lo_img, occ))
        h = cand.offset
        filled = drafted = 0
        for sign in (1, -1):                               # top half, then bottom half
            far = np.where(occ, hi_img if sign > 0 else lo_img, h)
            reach = np.maximum((far - h) * sign, 0.0)       # column length from the plane
            nz = int(math.ceil(float(reach.max()) / cell)) + 1
            if nz <= 1:
                continue
            k = np.ceil(reach / cell).astype(np.int32)
            vol = np.zeros((k.shape[0] + 2 * pad, k.shape[1] + 2 * pad, nz), dtype=bool)
            # layer j is j cells from the plane; draft_down grows toward j = 0
            vol[pad:-pad, pad:-pad, :] = np.arange(nz)[None, None, :] < k[:, :, None]
            filled += int(np.count_nonzero(vol))
            drafted += int(np.count_nonzero(draft_down(vol, self.draft)))
        cand.draft = (drafted - filled) * cell ** 3
        cand.extra["draft_cell"] = cell

    # -- the search ----------------------------------------------------------------
    def run(self, coarse: int = 600, refine: int = 6, keep: int = 6,
            extra_dirs=()) -> list[Candidate]:
        try:
            return self._run(coarse, refine, keep, extra_dirs)
        finally:
            self.close()

    def _run(self, coarse, refine, keep, extra_dirs) -> list[Candidate]:
        dirs = list(fibonacci_hemisphere(coarse))
        dirs += [np.eye(3)[i] for i in range(3)]
        # principal axes of the shape: parts are often designed square to them
        v = self.mesh.vertices - self.mesh.vertices.mean(axis=0)
        dirs += list(np.linalg.eigh(v.T @ v)[1].T)
        dirs += [np.asarray(d, float) for d in extra_dirs if d is not None]
        dirs = np.array([d / np.linalg.norm(d) for d in dirs])
        cands: list[Candidate | None] = []
        for i, d in enumerate(dirs):
            if i % 10 == 0:
                self.progress(0.5 * i / len(dirs), "Scanning directions")
            cands.append(self.evaluate(d))
        fill = np.array([np.inf if c is None else c.fill for c in cands])
        if not np.isfinite(fill).any():
            return []

        pool = []
        regions = self._regions(dirs, fill, spacing=math.sqrt(2 * math.pi / coarse))
        for i, (rep, size) in enumerate(regions[:keep + 4]):
            self.progress(0.5 + 0.3 * i / min(len(regions), keep + 4), "Refining")
            c = cands[rep]
            # a lone minimum: polish it. A wide flat region: keep its centre, which
            # is the direction that tolerates being set slightly off the most
            pool.append(self._refine(c) if size <= 3 else c)
        # polishing can walk into a better solution's basin: list each one once
        pool = self._distinct(sorted(pool, key=lambda c: c.fill), keep, 20.0)

        for i, c in enumerate(pool):
            self.progress(0.8 + 0.2 * i / len(pool), "Adding draft")
            if self.cancelled():
                raise SearchCancelled()
            self.add_draft(c)
        tol = self.tol
        pool.sort(key=lambda c: (math.floor(c.added / tol), -c.face_area))
        self.progress(1.0, "Done")
        return pool[:keep]

    def _refine(self, cand: Candidate) -> Candidate:
        """Pattern search on the sphere around a direction."""
        best = cand
        for step in (4.0, 2.0, 1.0, 0.5):
            t = math.tan(math.radians(step))
            for _ in range(6):
                u, v = basis(best.normal)
                moved = False
                for k in range(8):
                    a = k * math.pi / 4
                    c = self.evaluate(best.normal + t * (math.cos(a) * u + math.sin(a) * v))
                    if c is not None and c.fill < best.fill - 1e-9:
                        best, moved = c, True
                if not moved:
                    break
        return best

    @staticmethod
    def _distinct(cands: list[Candidate], count: int, min_deg: float) -> list[Candidate]:
        """Best-first, skipping directions within min_deg of one already taken (n ~ -n)."""
        out: list[Candidate] = []
        cos = math.cos(math.radians(min_deg))
        for c in cands:
            if all(abs(float(np.dot(c.normal, o.normal))) < cos for o in out):
                out.append(c)
                if len(out) >= count:
                    break
        return out

    def _regions(self, dirs: np.ndarray, fill: np.ndarray,
                 spacing: float) -> list[tuple[int, int]]:
        """Distinct solutions: (representative direction index, region size), best first.

        Every local minimum of the fill over the scanned directions starts a region: the
        directions connected to it whose fill is within tol of the minimum. Directions
        in a region are one solution (turning the part a little within it changes
        nothing), and its representative is the member farthest from the region's
        edge. Minima inside an earlier region are not listed again."""
        ang = np.arccos(np.clip(np.abs(dirs @ dirs.T), 0.0, 1.0))      # n ~ -n
        near = (ang < 1.6 * spacing) & ~np.eye(len(dirs), dtype=bool)
        finite = np.isfinite(fill)
        nb_min = np.array([fill[near[i]].min() if near[i].any() else np.inf
                           for i in range(len(dirs))])
        minima = [i for i in np.argsort(fill) if finite[i] and fill[i] <= nb_min[i] + 1e-9]
        taken = np.zeros(len(dirs), bool)
        out = []
        for m in minima:
            if taken[m]:
                continue
            ok = finite & (fill <= fill[m] + self.tol) & ~taken
            region, stack = {m}, [m]
            while stack:
                i = stack.pop()
                for j in np.flatnonzero(near[i] & ok):
                    if j not in region:
                        region.add(int(j))
                        stack.append(int(j))
            idx = np.array(sorted(region))
            outside = ~np.isin(np.arange(len(dirs)), idx)
            depth = ang[np.ix_(idx, outside)].min(axis=1) if outside.any() else np.ones(len(idx))
            # deepest member; among equally deep ones (within half a step) the best fill
            deep = depth >= depth.max() - 0.5 * spacing
            rep = int(idx[deep][np.argmin(fill[idx[deep]])])
            # also swallow the region's rim so the next solution is really different
            taken[idx] = True
            taken |= near[idx].any(axis=0) & (fill <= fill[m] + 4 * self.tol)
            out.append((rep, len(idx)))
        return out
