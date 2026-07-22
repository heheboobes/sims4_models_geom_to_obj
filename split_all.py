"""Extract the penis (+testicles) sub-mesh from every WW bottom GEOM.

Genital bones are identified geometrically: their dominant-vertex centroid
sits front-center of the pelvis (|cx| < 0.06, cz > 0.05).
Outputs one OBJ per source GEOM into <part>/penis_only/.
"""
import os
import struct
import sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from geom2obj import parse_geom, write_obj, GEOM_DIR
from split_penis import parse_geom_full
from validate_render import render


def split(path):
    pos, bone, wgt, faces = parse_geom_full(path)
    dom = bone[np.arange(len(pos)), wgt.argmax(axis=1)]

    # centroid per bone
    bones = {}
    for b in np.unique(dom):
        idx = np.where(dom == b)[0]
        bones[int(b)] = pos[idx].mean(axis=0)

    genital = {b for b, c in bones.items() if abs(c[0]) < 0.06 and c[2] > 0.05}
    if not genital:
        return None, bones

    # weight share of genital bones per vertex
    share = np.zeros(len(pos))
    for j in range(4):
        share += np.where(np.isin(bone[:, j], list(genital)), wgt[:, j], 0.0)
    sel = share > 0.5

    keep_faces = np.all(sel[faces], axis=1)
    sub_faces = faces[keep_faces]
    if len(sub_faces) == 0:
        return None, bones

    used = np.unique(sub_faces.reshape(-1))
    remap = -np.ones(len(pos), dtype=np.int64)
    remap[used] = np.arange(len(used))
    sub_faces = remap[sub_faces]

    # reuse full parse for norms/uvs
    mesh = parse_geom(path)
    verts = np.array(mesh["verts"])[used]
    norms = np.array(mesh["norms"])[used]
    uvs = np.array(mesh["uvs"])[used]

    out = {
        "verts": [tuple(v) for v in verts],
        "norms": [tuple(n) for n in norms],
        "uvs": [tuple(t) for t in uvs],
        "faces": [tuple(f) for f in sub_faces],
    }
    return out, bones


def main():
    for root, _dirs, files in os.walk(GEOM_DIR):
        for fn in sorted(files):
            if not fn.endswith(".geom"):
                continue
            path = os.path.join(root, fn)
            out, bones = split(path)
            if out is None:
                print(f"SKIP {fn}: no genital geometry found")
                continue
            part = os.path.basename(root)
            outdir = os.path.join(root, "penis_only")
            os.makedirs(outdir, exist_ok=True)
            stem = os.path.splitext(fn)[0]
            obj_path = os.path.join(outdir, stem + "_penis.obj")
            write_obj(out, obj_path, stem + "_penis")
            print(f"OK {part}/{fn}: {len(out['verts'])} verts, "
                  f"{len(out['faces'])} faces -> penis_only/{os.path.basename(obj_path)}")
            if "lod0" in fn:
                render(out, os.path.join(outdir, stem + "_penis_front.png"), view="front")
                render(out, os.path.join(outdir, stem + "_penis_side.png"), view="side")


if __name__ == "__main__":
    main()
