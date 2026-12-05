"""Sanad desk stand for Samsung Galaxy A7 (2016) SM-A710F, landscape, always plugged in.

Run:  uv run --with manifold3d --with trimesh --with numpy --with matplotlib python stand.py
Writes sanad-stand-usb-left.stl / sanad-stand-usb-right.stl (already laid on the side for printing,
no supports) and preview.png.

Idea: the phone leans back on a rest and sits on a ledge that holds only the USB half of the phone's
long edge. The other half of the ledge is lowered (relief groove) and has no front lip, so the side
keys (volume on the left edge, power on the right edge) are never pressed, whichever long edge is down.
Both short ends of the phone overhang the stand: micro-USB cable, 3.5 mm jack, loudspeaker and mic
(all on the bottom end), top mic, front camera and rear camera + flash are all free.
"""
import math
import numpy as np
from manifold3d import CrossSection, Manifold, JoinType
import trimesh

# ---------------- phone (official: 151.5 x 74.1 x 7.3 mm) ----------------
PH_L, PH_H, PH_T = 151.5, 74.1, 7.3

# ---------------- stand parameters (mm / degrees) ----------------
LEAN = 20.0          # phone leans back this much from vertical (70 deg from desk)
W = 110.0            # stand width (along the phone's long side)
TOP_OVERHANG = 25.0  # phone top end sticks out past the stand (rear camera + flash, top mic)
#   -> USB end overhang = 151.5 - 110 - 25 = 16.5 mm (cable plug goes straight out)
LEDGE_Y = 14.0       # height of the phone's lower edge above the desk
SLOT = PH_T + 1.2    # slot depth (phone thickness + clearance)
LIP_H, LIP_T = 4.5, 3.0   # front lip (covers ~1.7 mm of screen edge)
LEDGE_T = 6.0        # ledge thickness under the phone
REST_T = 4.0         # back rest thickness
REST_LEN = 58.0      # back rest length up the phone back (phone is 74.1 tall)
BASE_FRONT, BASE_BACK, BASE_T = 22.0, -58.0, 4.0
# Keys/speaker relief: distance from the phone's TOP end where the ledge is lowered.
KEYS_FROM, KEYS_TO = 10.0, 70.0   # measure your phone; power/volume/speaker must fall inside
RELIEF_DEPTH = 3.0
# Air grooves on the back rest (old battery: let warm air rise behind the phone)
GROOVE_W, GROOVE_PITCH, GROOVE_D = 6.0, 14.0, 1.2
WALL = 6.0           # wall kept around the lightening hole
CORNER_R = 0.8       # corner relief radius at the bottom of the slot

a = math.radians(LEAN)
U = np.array([-math.sin(a), math.cos(a)])   # up along the phone back
N = np.array([math.cos(a), math.sin(a)])    # out of the screen (toward the user)
P0 = np.array([0.0, LEDGE_Y])                # back-bottom corner of the phone


def pt(s, r):
    """Profile point: s along the phone height, r through the phone thickness."""
    p = P0 + s * U + r * N
    return (float(p[0]), float(p[1]))


def profile():
    pts = [
        (BASE_FRONT, 0.0),
        (BASE_BACK, 0.0),
        pt(REST_LEN, -REST_T),
        pt(REST_LEN, 0.0),
        pt(0.0, 0.0),
        pt(0.0, SLOT),
        pt(LIP_H, SLOT),
        pt(LIP_H, SLOT + LIP_T),
        pt(-LEDGE_T, SLOT + LIP_T),
        (pt(-LEDGE_T, SLOT + LIP_T)[0] + 2.0, BASE_T),
        (BASE_FRONT, BASE_T),
    ]
    cs = CrossSection([pts[::-1]])  # counter-clockwise
    # round convex corners a little
    cs = cs.offset(-1.0, JoinType.Round).offset(1.0, JoinType.Round)
    hole = cs.offset(-WALL, JoinType.Round).offset(-2, JoinType.Round).offset(2, JoinType.Round)
    # corner reliefs at the bottom of the slot, so the phone's edges seat flat on the ledge
    # and touch the rest (no filled-in inner corners pushing the phone out)
    relief = CrossSection.circle(CORNER_R, 32)
    for r in (0.0, SLOT):
        cs = cs - relief.translate(pt(0.0, r))
    return (cs - hole).simplify(0.01)  # drop duplicate points left by the rounding


def rotated_box(s0, s1, r0, r1, z0, z1):
    """Box in (s, r) phone coordinates, extruded z0..z1."""
    poly = [pt(s0, r0), pt(s0, r1), pt(s1, r1), pt(s1, r0)]
    cs = CrossSection([poly])
    if cs.area() < 0:
        cs = CrossSection([poly[::-1]])
    return Manifold.extrude(cs, z1 - z0).translate([0, 0, z0])


def build():
    body = Manifold.extrude(profile(), W)
    # phone sits with its top end at z = W + TOP_OVERHANG (z = distance along the stand)
    top_z = W + TOP_OVERHANG
    k0 = max(top_z - KEYS_TO, 0.0)        # relief starts here
    k1 = min(top_z - KEYS_FROM, W) + 1    # ...and runs to the far end
    # relief: lower the ledge and remove the lip where the keys/speaker are
    body = body - rotated_box(-RELIEF_DEPTH, LIP_H + 5, -0.5, SLOT + LIP_T + 5, k0, k1)
    # air grooves on the rest face
    z = 8.0
    while z + GROOVE_W <= W - 8.0:
        body = body - rotated_box(0.5, REST_LEN + 5, -GROOVE_D, 0.5, z, z + GROOVE_W)
        z += GROOVE_PITCH
    return body, (k0, k1)


def to_trimesh(m):
    mesh = m.to_mesh()
    return trimesh.Trimesh(np.asarray(mesh.vert_properties)[:, :3], np.asarray(mesh.tri_verts), process=False)


def use_pose(tm):
    """Print frame (profile in XY, extruded along Z) -> desk frame (X width, Y back, Z up).
    Viewer stands at -Y; viewer's right is +X; X = -z so the ledge/USB end is on the viewer's right."""
    T = np.array([[0, 0, -1, 0], [-1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 1]], float)
    t = tm.copy()
    t.apply_transform(T)
    return t


def phone_dummy():
    box = trimesh.creation.box([PH_H, PH_T, PH_L])  # s, r, z
    box.apply_translation([PH_H / 2, PH_T / 2, W + TOP_OVERHANG - PH_L / 2])
    v = box.vertices
    xy = P0 + np.outer(v[:, 0], U) + np.outer(v[:, 1], N)
    box.vertices = np.column_stack([xy, v[:, 2]])
    box.invert()  # (U, N) basis is left-handed
    return box


def phone_markers():
    """Illustrative parts on the phone dummy: (s0, s1, r0, r1, d0, d1) with d = distance from the TOP end."""
    def part(s0, s1, r0, r1, d0, d1):
        b = trimesh.creation.box([s1 - s0, r1 - r0, d1 - d0])
        top_z = W + TOP_OVERHANG
        b.apply_translation([(s0 + s1) / 2, (r0 + r1) / 2, top_z - (d0 + d1) / 2])
        v = b.vertices
        xy = P0 + np.outer(v[:, 0], U) + np.outer(v[:, 1], N)
        b.vertices = np.column_stack([xy, v[:, 2]])
        b.invert()
        return b
    return [
        (part(33, 41, 2.0, 5.3, PH_L - 0.5, PH_L + 1.0), (0.9, 0.15, 0.15)),        # micro-USB
        (part(-0.7, 0.3, 1.5, 5.8, KEYS_FROM + 15, KEYS_TO - 10), (0.95, 0.8, 0.1)),  # side keys
        (part(30, 44, -0.9, 0.2, 8, 22), (0.2, 0.75, 0.3)),                         # rear camera
    ]


def main():
    body, (k0, k1) = build()
    tm = to_trimesh(body)
    assert tm.is_watertight, "mesh not watertight"
    right = tm.copy()                            # USB end on the viewer's right
    left = tm.copy()
    left.apply_transform(np.diag([-1, 1, 1, 1]))  # mirror (still flat on the bed)
    for m in (right, left):
        m.apply_translation(-m.bounds[0])
    left.export("sanad-stand-usb-left.stl")
    right.export("sanad-stand-usb-right.stl")
    print("relief z range:", round(k0, 1), round(k1, 1))
    print("size (print pose) mm:", np.round(right.extents, 1), "volume cm3:", round(right.volume / 1000, 1))

    # ---- preview ----
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from render import render

    stand = use_pose(tm)
    phone = [(use_pose(phone_dummy()), (0.13, 0.13, 0.15))] + [
        (use_pose(m), c) for m, c in phone_markers()]
    blue, orange = (0.23, 0.48, 0.84), (0.88, 0.48, 0.22)
    views = [
        ([(stand, blue)], 28, -125, "Stand alone"),
        ([(stand, blue)] + phone, 18, -120, "Front: red = USB, yellow = side keys over the relief"),
        ([(stand, blue)] + phone, 22, 60, "Back: green = rear camera, out past the stand"),
        ([(right, orange)], 35, -40, "Print pose: lying on its side, no supports"),
    ]
    fig, axs = plt.subplots(2, 2, figsize=(13, 9.5), facecolor="white")
    for ax, (ms, el, az, title) in zip(axs.flat, views):
        ax.imshow(render(ms, el, az, size=(720, 520)))
        ax.set_title(title, fontsize=11); ax.axis("off")
    plt.tight_layout()
    plt.savefig("preview.png", dpi=100)

if __name__ == "__main__":
    main()
