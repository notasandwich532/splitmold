"""Perspective / orthographic camera: picking rays and size at the target."""
import numpy as np
import pytest

from splitmold.ui.viewport.camera import OrbitCamera


def _cam(ortho):
    c = OrbitCamera()
    c.fit(np.array([[-50, -20, 0], [50, 20, 30.0]]))
    c.aspect, c.yaw, c.pitch, c.ortho = 1.5, -30.0, 35.0, ortho
    return c


def _to_px(c, p, w, h):
    q = c.view_proj() @ np.append(p, 1.0)
    q = q[:3] / q[3]
    return (q[0] + 1) / 2 * w, (1 - q[1]) / 2 * h


def test_ortho_rays_are_parallel_perspective_are_not():
    w, h = 900, 600
    for ortho, parallel in ((True, True), (False, False)):
        c = _cam(ortho)
        d1 = c.ray(10, 10, w, h)[1]
        d2 = c.ray(890, 590, w, h)[1]
        assert np.allclose(d1, d2, atol=1e-6) == parallel


@pytest.mark.parametrize("ortho", [False, True])
def test_ray_hits_projected_point(ortho):
    """A point projected to a pixel lies on the picking ray through that pixel."""
    w, h = 900, 600
    c = _cam(ortho)
    p = np.array([31.0, -12.0, 17.0])
    o, d = c.ray(*_to_px(c, p, w, h), w, h)
    off = (p - o) - np.dot(p - o, d) * d
    assert np.linalg.norm(off) < 1e-3


def test_switching_keeps_size_at_target():
    w, h = 900, 600
    a, b = _cam(False), _cam(True)
    # a small segment through the target, across the screen, spans the same pixels
    right = a.view()[0, :3]
    p0, p1 = a.target - right * 5, a.target + right * 5
    span = lambda c: _to_px(c, p1, w, h)[0] - _to_px(c, p0, w, h)[0]
    assert span(a) == pytest.approx(span(b), rel=1e-3)


def test_ortho_depth_keeps_the_whole_scene():
    c = _cam(True)
    for corner in np.array(np.meshgrid([-50, 50], [-20, 20], [0, 30])).T.reshape(-1, 3):
        q = c.view_proj() @ np.append(corner, 1.0)
        assert -1 <= q[2] / q[3] <= 1                   # inside near/far
