"""Convert extracted TS4 GEOM blobs to OBJ.

GEOM chunk layout (v14, reverse-engineered from WickedWhims):
  'GEOM'(4), version(4), tgiOffset(4), tgiSize(4), shaderHash(4),
  mtnfSize(4), MTNF block(mtnfSize bytes),
  unknown(8),
  vertexCount(4), vertexFormatCount(4),
  vertexFormat entries: formatCount x {usage(4), dataType(4), size(1)}  (9 bytes)
  vertex data: vertexCount x vertexSize (vertexSize = sum of entry sizes)
    usage: 1=position(f32x3) 2=normal(f32x3) 3=uv(f32x2) 4=boneIds(u8x4)
           5=boneWeights(u8x4) 6=tangent(f32x3) 7=color/unknown(4)
  index header: one(4)=1, indexSize(1)=2, indexCount(4)
  indices: indexCount x uint16
"""
import os
import struct
import sys

GEOM_DIR = r"D:\3d models\wickedwhims\extracted"

USAGE_F32 = {1: 3, 2: 3, 3: 2, 6: 3}  # usage -> float count


def parse_geom(path):
    data = open(path, "rb").read()
    tag = data.find(b"GEOM")
    if tag < 0:
        raise ValueError("no GEOM tag")
    version = struct.unpack_from("<I", data, tag + 4)[0]

    # locate the vertex header: vertexCount, formatCount, then valid 9-byte entries
    header = None
    for off in range(tag + 16, min(tag + 2048, len(data) - 100), 4):
        vcount, fmtcnt = struct.unpack_from("<II", data, off)
        if not (8 <= vcount <= 300000) or not (1 <= fmtcnt <= 16):
            continue
        # validate entries
        entries = []
        ok = True
        p = off + 8
        for _ in range(fmtcnt):
            usage, dtype = struct.unpack_from("<II", data, p)
            size = data[p + 8]
            if not (1 <= usage <= 16) or not (1 <= dtype <= 16) or size not in (1, 2, 4, 8, 12, 16):
                ok = False
                break
            entries.append((usage, dtype, size))
            p += 9
        if not ok:
            continue
        vsize = sum(e[2] for e in entries)
        vstart = p
        # sanity: first vertex position finite, first normal ~unit
        px, py, pz = struct.unpack_from("<fff", data, vstart)
        if not all(abs(v) < 10 for v in (px, py, pz)):
            continue
        # check index header plausibility at computed vend
        vend = vstart + vcount * vsize
        if vend + 9 > len(data):
            continue
        one = struct.unpack_from("<I", data, vend)[0]
        isize = data[vend + 4]
        icount = struct.unpack_from("<I", data, vend + 5)[0]
        if one != 1 or isize not in (2, 4) or icount == 0 or icount % 3 != 0:
            continue
        if vend + 9 + icount * isize > len(data):
            continue
        header = (vcount, entries, vsize, vstart, vend, isize, icount)
        break
    if header is None:
        raise ValueError("vertex header not found")

    vcount, entries, vsize, vstart, vend, isize, icount = header

    # build per-vertex accessor layout
    layout = []  # (kind, offset, extra)
    cur = 0
    uv_idx = 0
    for usage, dtype, size in entries:
        if usage == 1:
            layout.append(("pos", cur, 3))
        elif usage == 2:
            layout.append(("nrm", cur, 3))
        elif usage == 3:
            layout.append((f"uv{uv_idx}", cur, 2))
            uv_idx += 1
        elif usage == 4:
            layout.append(("boneids", cur, 4))
        elif usage == 5:
            layout.append(("weights", cur, 4))
        elif usage == 6:
            layout.append(("tan", cur, 3))
        cur += size

    verts, norms, uvs = [], [], []
    for i in range(vcount):
        base = vstart + i * vsize
        for kind, off2, cnt in layout:
            if kind == "pos":
                verts.append(struct.unpack_from("<fff", data, base + off2))
            elif kind == "nrm":
                norms.append(struct.unpack_from("<fff", data, base + off2))
            elif kind == "uv0":
                uvs.append(struct.unpack_from("<ff", data, base + off2))
    if not uvs:
        uvs = [(0.0, 0.0)] * vcount
    if not norms:
        norms = [(0.0, 0.0, 1.0)] * vcount

    istart = vend + 9
    if isize == 2:
        indices = struct.unpack_from(f"<{icount}H", data, istart)
    else:
        indices = struct.unpack_from(f"<{icount}I", data, istart)
    if max(indices) >= vcount:
        raise ValueError(f"index out of range: max={max(indices)} vcount={vcount}")
    faces = [tuple(indices[i:i + 3]) for i in range(0, icount, 3)]

    return {"version": version, "verts": verts, "norms": norms,
            "uvs": uvs, "faces": faces}


def write_obj(mesh, out_path, name):
    with open(out_path, "w", encoding="ascii") as f:
        f.write(f"o {name}\n")
        for px, py, pz in mesh["verts"]:
            f.write(f"v {px:.6f} {py:.6f} {pz:.6f}\n")
        for u, v in mesh["uvs"]:
            f.write(f"vt {u:.6f} {v:.6f}\n")
        for nx, ny, nz in mesh["norms"]:
            f.write(f"vn {nx:.6f} {ny:.6f} {nz:.6f}\n")
        for a, b, c in mesh["faces"]:
            f.write(f"f {a+1}/{a+1}/{a+1} {b+1}/{b+1}/{b+1} {c+1}/{c+1}/{c+1}\n")


def main():
    total = 0
    for root, _dirs, files in os.walk(GEOM_DIR):
        for fn in sorted(files):
            if not fn.endswith(".geom"):
                continue
            path = os.path.join(root, fn)
            try:
                mesh = parse_geom(path)
            except Exception as ex:
                print(f"FAIL {fn}: {ex}")
                continue
            out = os.path.splitext(path)[0] + ".obj"
            write_obj(mesh, out, os.path.splitext(fn)[0])
            xs = [v[0] for v in mesh["verts"]]
            ys = [v[1] for v in mesh["verts"]]
            zs = [v[2] for v in mesh["verts"]]
            print(f"OK {os.path.basename(root)}/{fn}: "
                  f"{len(mesh['verts'])} verts, {len(mesh['faces'])} faces, "
                  f"bbox x[{min(xs):.3f},{max(xs):.3f}] y[{min(ys):.3f},{max(ys):.3f}] "
                  f"z[{min(zs):.3f},{max(zs):.3f}]")
            total += 1
    print(f"\nconverted: {total}")


if __name__ == "__main__":
    main()
