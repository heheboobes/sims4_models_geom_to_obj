"""Cluster vertices by dominant bone to locate the penis sub-mesh."""
import os
import struct
import sys
from collections import defaultdict
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from geom2obj import parse_geom, GEOM_DIR


def parse_geom_full(path):
    """Parse GEOM including bone ids/weights per vertex."""
    data = open(path, "rb").read()
    tag = data.find(b"GEOM")
    # reuse the header location logic from geom2obj
    for off in range(tag + 16, min(tag + 2048, len(data) - 100), 4):
        vcount, fmtcnt = struct.unpack_from("<II", data, off)
        if not (8 <= vcount <= 300000) or not (1 <= fmtcnt <= 16):
            continue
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
        px, py, pz = struct.unpack_from("<fff", data, vstart)
        if not all(abs(v) < 10 for v in (px, py, pz)):
            continue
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
        break
    else:
        raise ValueError("header not found")

    # offsets of bone id / weight blocks
    cur = 0
    off_bones = off_weights = None
    for usage, dtype, size in entries:
        if usage == 4:
            off_bones = cur
        elif usage == 5:
            off_weights = cur
        cur += size

    pos = np.zeros((vcount, 3))
    bone = np.zeros((vcount, 4), dtype=np.int64)
    wgt = np.zeros((vcount, 4))
    for i in range(vcount):
        base = vstart + i * vsize
        pos[i] = struct.unpack_from("<fff", data, base)
        if off_bones is not None:
            bone[i] = np.frombuffer(data, dtype=np.uint8, count=4,
                                    offset=base + off_bones)
        if off_weights is not None:
            wgt[i] = np.frombuffer(data, dtype=np.uint8, count=4,
                                   offset=base + off_weights) / 255.0
    istart = vend + 9
    indices = struct.unpack_from(f"<{icount}H" if isize == 2 else f"<{icount}I",
                                 data, istart)
    faces = np.array(indices, dtype=np.int64).reshape(-1, 3)
    return pos, bone, wgt, faces


def main():
    path = (sys.argv[1] if len(sys.argv) > 1 else
            os.path.join(GEOM_DIR, "TURBODRIVER_Penis_Hard_Male",
                         "lod0_79386087B5BC880A_80102A61.geom"))
    pos, bone, wgt, faces = parse_geom_full(path)
    dom = bone[np.arange(len(pos)), wgt.argmax(axis=1)]

    stats = defaultdict(list)
    for i, b in enumerate(dom):
        stats[int(b)].append(i)

    print(f"{'bone':>4} {'verts':>6} {'cx':>7} {'cy':>7} {'cz':>7}")
    for b in sorted(stats, key=lambda k: -len(stats[k])):
        idx = stats[b]
        c = pos[idx].mean(axis=0)
        print(f"{b:>4} {len(idx):>6} {c[0]:>7.3f} {c[1]:>7.3f} {c[2]:>7.3f}")


if __name__ == "__main__":
    main()
