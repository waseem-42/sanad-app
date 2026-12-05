"""Z-buffered preview renderer (numpy only, no OpenGL). Called from stand.py."""
import numpy as np


def _rot(elev, azim):
    e, a = np.radians(elev), np.radians(azim)
    # camera looks from direction (cos e cos a, cos e sin a, sin e) toward the origin, Z up
    d = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    right = np.cross([0, 0, 1], d); right /= np.linalg.norm(right)
    up = np.cross(d, right)
    return np.stack([right, up, d])  # rows: screen x, screen y, depth (toward camera)


def render(meshes, elev, azim, size=(640, 480), light=(0.4, -0.6, 0.7), bg=(1, 1, 1)):
    """meshes: list of (trimesh, rgb tuple). Orthographic, flat shaded, simple outline-free."""
    R = _rot(elev, azim)
    W, H = size
    allv = np.vstack([m.vertices for m, _ in meshes]) @ R.T
    lo, hi = allv.min(0), allv.max(0)
    scale = 0.9 * min(W / (hi[0] - lo[0]), H / (hi[1] - lo[1]))
    cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    img = np.ones((H, W, 3)) * np.array(bg)
    zbuf = np.full((H, W), -np.inf)
    L = np.array(light, float); L /= np.linalg.norm(L)
    for mesh, col in meshes:
        v = mesh.vertices @ R.T
        sx = (v[:, 0] - cx) * scale + W / 2
        sy = H / 2 - (v[:, 1] - cy) * scale
        sz = v[:, 2]
        col = np.array(col, float)
        shade = 0.35 + 0.65 * np.abs(mesh.face_normals @ L)
        for f, s in zip(mesh.faces, shade):
            x, y, z = sx[f], sy[f], sz[f]
            x0, x1 = int(max(np.floor(x.min()), 0)), int(min(np.ceil(x.max()), W - 1))
            y0, y1 = int(max(np.floor(y.min()), 0)), int(min(np.ceil(y.max()), H - 1))
            if x0 > x1 or y0 > y1:
                continue
            den = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
            if abs(den) < 1e-12:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
            w0 = ((y[1] - y[2]) * (gx - x[2]) + (x[2] - x[1]) * (gy - y[2])) / den
            w1 = ((y[2] - y[0]) * (gx - x[2]) + (x[0] - x[2]) * (gy - y[2])) / den
            w2 = 1 - w0 - w1
            inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
            if not inside.any():
                continue
            zz = w0 * z[0] + w1 * z[1] + w2 * z[2]
            sub = zbuf[y0:y1 + 1, x0:x1 + 1]
            upd = inside & (zz > sub)
            sub[upd] = zz[upd]
            img[y0:y1 + 1, x0:x1 + 1][upd] = col * s
    return np.clip(img, 0, 1)
