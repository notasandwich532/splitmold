"""Offscreen OpenGL 3.3 renderer (moderngl) for the Dear PyGui viewport.

* Meshes are drawn indexed; flat normals are derived in the fragment shader.
* A per-face flag texture (indexed by gl_PrimitiveID) drives selection colours,
  so changing a selection only uploads one byte per face.
* A separate ID pass encodes face index + 1 into RGBA8 for exact picking.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import moderngl
import numpy as np

FLAG_SELECTED = 1
FLAG_CANDIDATE = 2
FLAG_HOVER = 4
FLAG_HOLE = 8          # a hole that will be filled (Holes to divots)
FLAGS_W = 4096

_MESH_VS = """
#version 330
uniform mat4 vp;
uniform mat4 model;
in vec3 in_pos;
out vec3 v_world;
void main() {
    vec4 w = model * vec4(in_pos, 1.0);
    v_world = w.xyz;
    gl_Position = vp * w;
}
"""

_MESH_FS = """
#version 330
uniform vec3 eye;
uniform int ortho;           // 1: every pixel looks along view_dir (orthographic)
uniform vec3 view_dir;       // unit vector from the scene toward the camera
uniform vec3 base_color;
uniform float alpha;
uniform int heatmap;
uniform float sin_draft;
uniform float z_floor;
uniform int heat_split;      // 1: split at z = 0, the bottom half is pulled down
uniform usampler2D flags;
uniform int use_flags;
uniform vec3 sel_color;
uniform vec3 cand_color;
uniform vec3 hole_color;
in vec3 v_world;
out vec4 f_color;

void main() {
    vec3 n = normalize(cross(dFdx(v_world), dFdy(v_world)));
    vec3 to_eye = ortho == 1 ? view_dir : normalize(eye - v_world);
    if (dot(n, to_eye) < 0.0) n = -n;          // n now faces the camera
    vec3 n_true = gl_FrontFacing ? n : -n;      // outward normal for CCW meshes

    vec3 col = base_color;
    if (heatmap == 1) {
        // "up" is the pull direction: +Z, and for a split's bottom half -Z
        float nz = (heat_split == 1 && v_world.z < 0.0) ? -n_true.z : n_true.z;
        float above_floor = heat_split == 1 ? abs(v_world.z) : v_world.z - z_floor;
        bool on_floor = above_floor < 0.05 && nz < -0.99;
        if (!on_floor) {
            if (nz < -0.035)
                col = mix(vec3(0.95, 0.55, 0.15), vec3(0.90, 0.15, 0.15), clamp(-nz * 1.5, 0.0, 1.0));
            else if (nz < sin_draft)
                col = vec3(0.95, 0.80, 0.25);
        }
    }
    if (use_flags == 1) {
        int id = gl_PrimitiveID;
        uint fl = texelFetch(flags, ivec2(id % 4096, id / 4096), 0).r;
        if ((fl & 1u) != 0u) col = sel_color;
        else if ((fl & 2u) != 0u) col = mix(col, cand_color, 0.7);
        if ((fl & 8u) != 0u) col = hole_color;
        if ((fl & 4u) != 0u) col = mix(col, vec3(1.0), 0.35);
    }
    if (!gl_FrontFacing) col *= 0.55;           // inside / bad winding: darker

    vec3 key = normalize(vec3(0.4, 0.3, 1.0));
    float diff = 0.55 * max(dot(n, to_eye), 0.0) + 0.30 * max(dot(n, key), 0.0);
    float rim = pow(1.0 - max(dot(n, to_eye), 0.0), 3.0) * 0.15;
    f_color = vec4(col * (0.25 + diff) + rim, alpha);
}
"""

_ID_FS = """
#version 330
out vec4 f_color;
void main() {
    int id = gl_PrimitiveID + 1;
    f_color = vec4(float(id & 255), float((id >> 8) & 255), float((id >> 16) & 255), 255.0) / 255.0;
}
"""

_FLAT_VS = """
#version 330
uniform mat4 vp;
uniform mat4 model;
in vec3 in_pos;
void main() { gl_Position = vp * model * vec4(in_pos, 1.0); }
"""

_FLAT_FS = """
#version 330
uniform vec4 color;
out vec4 f_color;
void main() { f_color = color; }
"""


@dataclass
class MeshLayer:
    name: str
    vao: moderngl.VertexArray
    id_vao: moderngl.VertexArray
    buffers: list
    n_faces: int
    bounds: np.ndarray
    color: tuple = (0.72, 0.74, 0.78)
    alpha: float = 1.0
    visible: bool = True
    heatmap: bool = False
    pickable: bool = True
    model: np.ndarray = field(default_factory=lambda: np.eye(4, dtype=np.float32))
    flags_tex: moderngl.Texture | None = None
    flags: np.ndarray | None = None


@dataclass
class Overlay:
    name: str
    vao: moderngl.VertexArray
    buffers: list
    mode: int
    color: tuple
    visible: bool = True
    depth_test: bool = True
    model: np.ndarray = field(default_factory=lambda: np.eye(4, dtype=np.float32))


class Renderer:
    BG_TOP = (0.20, 0.21, 0.24)
    BG_BOTTOM = (0.11, 0.12, 0.13)

    def __init__(self, width: int = 800, height: int = 600, samples: int = 4):
        self.ctx = moderngl.create_standalone_context(require=330)
        self.mesh_prog = self.ctx.program(vertex_shader=_MESH_VS, fragment_shader=_MESH_FS)
        self.id_prog = self.ctx.program(vertex_shader=_MESH_VS, fragment_shader=_ID_FS)
        self.flat_prog = self.ctx.program(vertex_shader=_FLAT_VS, fragment_shader=_FLAT_FS)
        self.samples = samples
        self.layers: dict[str, MeshLayer] = {}
        self.overlays: dict[str, Overlay] = {}
        self.heat_sin_draft = 0.1
        self.heat_z_floor = 0.0
        self.heat_split = False
        self.sel_color = (0.20, 0.65, 1.0)
        self.cand_color = (0.70, 0.35, 0.95)
        self.hole_color = (0.15, 0.85, 0.75)
        self._dummy_flags = self.ctx.texture((1, 1), 1, data=b"\0", dtype="u1")
        self._bg = self._make_bg()
        self.w = self.h = 0
        self.resize(width, height)

    # -- framebuffers ---------------------------------------------------------
    def resize(self, w: int, h: int) -> None:
        w, h = max(int(w), 16), max(int(h), 16)
        if (w, h) == (self.w, self.h):
            return
        self.w, self.h = w, h
        for attr in ("ms_fbo", "fbo", "id_fbo"):
            fb = getattr(self, attr, None)
            if fb is not None:
                for a in fb.color_attachments:
                    a.release()
                if fb.depth_attachment:
                    fb.depth_attachment.release()
                fb.release()
        self.ms_fbo = self.ctx.framebuffer(
            color_attachments=[self.ctx.renderbuffer((w, h), 4, samples=self.samples)],
            depth_attachment=self.ctx.depth_renderbuffer((w, h), samples=self.samples))
        self.fbo = self.ctx.framebuffer(color_attachments=[self.ctx.renderbuffer((w, h), 4)])
        self.id_fbo = self.ctx.framebuffer(
            color_attachments=[self.ctx.renderbuffer((w, h), 4)],
            depth_attachment=self.ctx.depth_texture((w, h)))

    def _make_bg(self):
        verts = np.array([[-1, -1, 0], [1, -1, 0], [-1, 1, 0], [1, 1, 0]], dtype="f4")
        cols = np.array([self.BG_BOTTOM, self.BG_BOTTOM, self.BG_TOP, self.BG_TOP], dtype="f4")
        prog = self.ctx.program(
            vertex_shader="#version 330\nin vec3 in_pos; in vec3 in_col; out vec3 c;"
                          "void main(){c=in_col; gl_Position=vec4(in_pos,1);}",
            fragment_shader="#version 330\nin vec3 c; out vec4 f; void main(){f=vec4(c,1);}")
        vbo = self.ctx.buffer(np.hstack([verts, cols]).tobytes())
        return self.ctx.vertex_array(prog, [(vbo, "3f 3f", "in_pos", "in_col")])

    # -- meshes ----------------------------------------------------------------
    def set_mesh(self, name: str, vertices: np.ndarray, faces: np.ndarray, **kw) -> MeshLayer:
        self.remove(name)
        v = np.ascontiguousarray(vertices, dtype="f4")
        f = np.ascontiguousarray(faces, dtype="u4")
        vbo = self.ctx.buffer(v.tobytes())
        ibo = self.ctx.buffer(f.tobytes())
        vao = self.ctx.vertex_array(self.mesh_prog, [(vbo, "3f", "in_pos")], ibo)
        id_vao = self.ctx.vertex_array(self.id_prog, [(vbo, "3f", "in_pos")], ibo)
        layer = MeshLayer(name, vao, id_vao, [vbo, ibo], len(f),
                          np.array([v.min(axis=0), v.max(axis=0)]), **kw)
        self.layers[name] = layer
        return layer

    def set_flags(self, name: str, flags: np.ndarray | None) -> None:
        layer = self.layers.get(name)
        if layer is None:
            return
        if flags is None:
            layer.flags = None
            return
        n = layer.n_faces
        rows = (n + FLAGS_W - 1) // FLAGS_W
        buf = np.zeros(rows * FLAGS_W, dtype="u1")
        buf[:n] = flags[:n]
        if layer.flags_tex is None or layer.flags_tex.size != (FLAGS_W, rows):
            if layer.flags_tex is not None:
                layer.flags_tex.release()
            layer.flags_tex = self.ctx.texture((FLAGS_W, rows), 1, dtype="u1")
            layer.flags_tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
        layer.flags_tex.write(buf.tobytes())
        layer.flags = flags

    def remove(self, name: str) -> None:
        layer = self.layers.pop(name, None)
        if layer:
            layer.vao.release()
            layer.id_vao.release()
            for b in layer.buffers:
                b.release()
            if layer.flags_tex:
                layer.flags_tex.release()
        ov = self.overlays.pop(name, None)
        if ov:
            ov.vao.release()
            for b in ov.buffers:
                b.release()

    # -- overlays (lines / translucent triangles) ------------------------------
    def set_overlay(self, name: str, points: np.ndarray, mode: str, color: tuple,
                    depth_test: bool = True) -> Overlay:
        """points: (N,3) array, consumed as LINES or TRIANGLES."""
        self.remove(name)
        p = np.ascontiguousarray(points, dtype="f4").reshape(-1, 3)
        vbo = self.ctx.buffer(p.tobytes() if len(p) else np.zeros(3, "f4").tobytes())
        vao = self.ctx.vertex_array(self.flat_prog, [(vbo, "3f", "in_pos")])
        gl_mode = moderngl.LINES if mode == "lines" else moderngl.TRIANGLES
        ov = Overlay(name, vao, [vbo], gl_mode, color, depth_test=depth_test)
        ov.count = len(p)
        self.overlays[name] = ov
        return ov

    # -- drawing -----------------------------------------------------------------
    def _draw_layers(self, vp: np.ndarray, eye: np.ndarray, translucent: bool,
                     ortho: bool = False, view_dir=(0.0, 0.0, 1.0)) -> None:
        for layer in self.layers.values():
            if not layer.visible or (layer.alpha < 1.0) != translucent:
                continue
            p = self.mesh_prog
            p["vp"].write(vp.T.astype("f4").tobytes())
            p["model"].write(layer.model.T.astype("f4").tobytes())
            p["eye"].value = tuple(eye)
            p["ortho"].value = int(ortho)
            p["view_dir"].value = tuple(float(v) for v in view_dir)
            p["base_color"].value = tuple(layer.color)
            p["alpha"].value = layer.alpha
            p["heatmap"].value = int(layer.heatmap)
            p["sin_draft"].value = self.heat_sin_draft
            p["z_floor"].value = self.heat_z_floor
            p["heat_split"].value = int(self.heat_split)
            p["sel_color"].value = self.sel_color
            p["cand_color"].value = self.cand_color
            p["hole_color"].value = self.hole_color
            use_flags = layer.flags is not None and layer.flags_tex is not None
            p["use_flags"].value = int(use_flags)
            (layer.flags_tex if use_flags else self._dummy_flags).use(0)
            p["flags"].value = 0
            layer.vao.render()

    def _draw_overlays(self, vp: np.ndarray, translucent: bool) -> None:
        for ov in self.overlays.values():
            if not ov.visible or ov.count == 0 or (ov.color[3] < 1.0) != translucent:
                continue
            if ov.depth_test:
                self.ctx.enable(moderngl.DEPTH_TEST)
            else:
                self.ctx.disable(moderngl.DEPTH_TEST)
            self.flat_prog["vp"].write(vp.T.astype("f4").tobytes())
            self.flat_prog["model"].write(ov.model.T.astype("f4").tobytes())
            self.flat_prog["color"].value = tuple(ov.color)
            ov.vao.render(ov.mode)
        self.ctx.enable(moderngl.DEPTH_TEST)

    def render(self, camera) -> np.ndarray:
        """Render the scene; returns float32 RGBA (h*w*4), top row first."""
        camera.aspect = self.w / self.h
        vp = camera.view_proj()
        eye = camera.eye
        ortho = bool(getattr(camera, "ortho", False))
        d = eye - camera.target
        view_dir = d / max(float(np.linalg.norm(d)), 1e-12)
        ctx = self.ctx
        self.ms_fbo.use()
        ctx.viewport = (0, 0, self.w, self.h)
        ctx.clear(0, 0, 0, 1)
        ctx.disable(moderngl.DEPTH_TEST | moderngl.CULL_FACE)
        self._bg.render(moderngl.TRIANGLE_STRIP)
        ctx.enable(moderngl.DEPTH_TEST)
        self._draw_layers(vp, eye, translucent=False, ortho=ortho, view_dir=view_dir)
        self._draw_overlays(vp, translucent=False)
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        ctx.depth_mask = False
        self._draw_layers(vp, eye, translucent=True, ortho=ortho, view_dir=view_dir)
        self._draw_overlays(vp, translucent=True)
        ctx.depth_mask = True
        ctx.disable(moderngl.BLEND)
        ctx.copy_framebuffer(self.fbo, self.ms_fbo)
        data = np.frombuffer(self.fbo.read(components=4), dtype=np.uint8)
        img = data.reshape(self.h, self.w, 4)[::-1]
        return (img.astype(np.float32) * (1.0 / 255.0)).ravel()

    # -- picking ---------------------------------------------------------------
    def _render_ids(self, camera, layer: MeshLayer) -> None:
        camera.aspect = self.w / self.h
        vp = camera.view_proj()
        self.id_fbo.use()
        self.ctx.viewport = (0, 0, self.w, self.h)
        self.ctx.clear(0, 0, 0, 0, depth=1.0)
        self.ctx.enable(moderngl.DEPTH_TEST)
        self.id_prog["vp"].write(vp.T.astype("f4").tobytes())
        self.id_prog["model"].write(layer.model.T.astype("f4").tobytes())
        layer.id_vao.render()

    def pick(self, camera, layer_name: str, x: float, y: float,
             radius: float = 0.0) -> tuple[np.ndarray, np.ndarray | None]:
        """Faces of `layer_name` under pixel (x, y) [top-left origin] within radius px.

        Returns (face_ids, world_point_or_None at the centre pixel).
        """
        layer = self.layers.get(layer_name)
        if layer is None or not layer.visible:
            return np.empty(0, dtype=np.int64), None
        self._render_ids(camera, layer)
        r = int(max(radius, 0))
        x0, y0 = int(x) - r, int(y) - r
        gx0, gy0 = max(x0, 0), max(y0, 0)
        gx1, gy1 = min(int(x) + r + 1, self.w), min(int(y) + r + 1, self.h)
        if gx1 <= gx0 or gy1 <= gy0:
            return np.empty(0, dtype=np.int64), None
        ww, hh = gx1 - gx0, gy1 - gy0
        # GL origin is bottom-left.
        raw = self.id_fbo.read(viewport=(gx0, self.h - gy1, ww, hh), components=4)
        px = np.frombuffer(raw, dtype=np.uint8).reshape(hh, ww, 4)[::-1].astype(np.int64)
        ids = px[..., 0] | (px[..., 1] << 8) | (px[..., 2] << 16)
        if r > 0:
            yy, xx = np.mgrid[gy0:gy1, gx0:gx1]
            ids = ids[(xx - x) ** 2 + (yy - y) ** 2 <= r * r]
        ids = np.unique(ids[ids > 0]) - 1

        point = None
        cx, cy = int(x), int(y)
        if 0 <= cx < self.w and 0 <= cy < self.h:
            d = np.frombuffer(self.id_fbo.read(viewport=(cx, self.h - cy - 1, 1, 1),
                                               attachment=-1, dtype="f4"), dtype=np.float32)[0]
            if d < 1.0:
                point = camera.unproject(cx + 0.5, cy + 0.5, float(d), self.w, self.h)
        return ids, point
