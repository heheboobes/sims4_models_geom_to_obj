"""Validate parsed GEOM meshes and render preview BMPs (no external deps)."""
import os
import struct
import sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from geom2obj import parse_geom, GEOM_DIR


def validate(mesh):
    v = np.array(mesh["verts"], dtype=np.float64)
    f = np.array(mesh["faces"], dtype=np.int64)
    nrm = np.array(mesh["norms"], dtype=np.float64)
    issues = []

    used = np.zeros(len(v), dtype=bool)
    used[f.reshape(-1)] = True
    unused = int((~used).sum())

    v0, v1, v2 = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    flen = np.linalg.norm(fn, axis=1)
    degen = int((flen < 1e-12).sum())

    # winding vs stored normals (sample face normal . vertex normal)
    dot = np.einsum("ij,ij->i", fn / np.maximum(flen[:, None], 1e-20),
                    nrm[f[:, 0]])
    flipped = int((dot < 0).sum())

    nlen = np.linalg.norm(nrm, axis=1)
    bad_normals = int((np.abs(nlen - 1.0) > 0.01).sum())

    if unused:
        issues.append(f"unused verts: {unused}")
    if degen:
        issues.append(f"degenerate faces: {degen}")
    if bad_normals:
        issues.append(f"non-unit normals: {bad_normals}")
    issues.append(f"faces with flipped winding vs normals: {flipped}/{len(f)}")
    return issues


def render(mesh, out_bmp, size=700, view="front"):
    v = np.array(mesh["verts"], dtype=np.float64)
    f = np.array(mesh["faces"], dtype=np.int64)

    if view == "side":  # rotate 90 deg around Y
        v = v[:, [2, 1, 0]].copy()
        v[:, 0] = -v[:, 0]

    # project: orthographic, x -> px, y -> py (flip y), z for depth
    mn, mx = v.min(axis=0), v.max(axis=0)
    c = (mn + mx) / 2
    scale = (size * 0.9) / max(mx[0] - mn[0], mx[1] - mn[1])
    p = np.empty((len(v), 2))
    p[:, 0] = (v[:, 0] - c[0]) * scale + size / 2
    p[:, 1] = (c[1] - v[:, 1]) * scale + size / 2
    depth = v[:, 2]

    img = np.full((size, size, 3), 24, dtype=np.uint8)
    zbuf = np.full((size, size), -1e18)

    tri = f
    x0, y0 = p[tri[:, 0], 0], p[tri[:, 0], 1]
    x1, y1 = p[tri[:, 1], 0], p[tri[:, 1], 1]
    x2, y2 = p[tri[:, 2], 0], p[tri[:, 2], 1]

    # face shading from geometric normal
    fn = np.cross(v[tri[:, 1]] - v[tri[:, 0]], v[tri[:, 2]] - v[tri[:, 0]])
    fnl = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = fn / np.maximum(fnl, 1e-20)
    light = np.array([0.4, 0.5, 0.77])
    shade = np.clip(fn @ light, 0.05, 1.0)
    base_col = np.array([224, 172, 150])  # skin-ish
    cols = (base_col[None, :] * shade[:, None]).astype(np.uint8)

    z0, z1, z2 = depth[tri[:, 0]], depth[tri[:, 1]], depth[tri[:, 2]]

    for i in range(len(tri)):
        minx = int(max(0, np.floor(min(x0[i], x1[i], x2[i]))))
        maxx = int(min(size - 1, np.ceil(max(x0[i], x1[i], x2[i]))))
        miny = int(max(0, np.floor(min(y0[i], y1[i], y2[i]))))
        maxy = int(min(size - 1, np.ceil(max(y0[i], y1[i], y2[i]))))
        if minx > maxx or miny > maxy:
            continue
        xs = np.arange(minx, maxx + 1)
        ys = np.arange(miny, maxy + 1)
        gx, gy = np.meshgrid(xs, ys)
        d = (y1[i] - y2[i]) * (x0[i] - x2[i]) + (x2[i] - x1[i]) * (y0[i] - y2[i])
        if abs(d) < 1e-12:
            continue
        w0 = ((y1[i] - y2[i]) * (gx - x2[i]) + (x2[i] - x1[i]) * (gy - y2[i])) / d
        w1 = ((y2[i] - y0[i]) * (gx - x2[i]) + (x0[i] - x2[i]) * (gy - y2[i])) / d
        w2 = 1 - w0 - w1
        mask = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not mask.any():
            continue
        z = w0 * z0[i] + w1 * z1[i] + w2 * z2[i]
        sub_z = zbuf[miny:maxy + 1, minx:maxx + 1]
        upd = mask & (z > sub_z)
        sub_z[upd] = z[upd]
        sub_img = img[miny:maxy + 1, minx:maxx + 1]
        sub_img[upd] = cols[i]

    write_bmp(out_bmp, img)


def write_bmp(path, img):
    """Actually writes PNG (stdlib zlib only)."""
    import zlib
    h, w = img.shape[:2]
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(h))

    def chunk(tag, payload):
        c = struct.pack(">I", len(payload)) + tag + payload
        return c + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
           + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)


def main():
    for root, _dirs, files in os.walk(GEOM_DIR):
        for fn in sorted(files):
            if not fn.endswith(".geom") or "lod0" not in fn:
                continue
            path = os.path.join(root, fn)
            mesh = parse_geom(path)
            issues = validate(mesh)
            part = os.path.basename(root)
            print(f"{part}/{fn}:")
            for s in issues:
                print(f"   {s}")
            stem = os.path.splitext(path)[0]
            render(mesh, stem + "_front.png", view="front")
            render(mesh, stem + "_side.png", view="side")


if __name__ == "__main__":
    main()
