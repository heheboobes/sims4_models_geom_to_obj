"""Map penis CASPs to their GEOM resources and extract raw GEOM blobs."""
import os
import re
import struct
import sys
from dbpf import Package, TYPE_CASP, TYPE_GEOM

PKG = r"D:\3d models\wickedwhims\WickedWhimsMod\TURBODRIVER_WickedWhims_Tuning.package"
OUT = r"D:\3d models\wickedwhims\extracted"


def tgi_needle(instance, group, rtype):
    return struct.pack("<IIII", instance >> 32, instance & 0xFFFFFFFF, group, rtype)


def main():
    pkg = Package(PKG)
    geoms = pkg.by_type(TYPE_GEOM)
    by_ig = {}
    for g in geoms:
        by_ig.setdefault(g.instance, []).append(g)

    os.makedirs(OUT, exist_ok=True)
    manifest = []

    for c in pkg.by_type(TYPE_CASP):
        blob = pkg.get_data(c)
        text = blob.decode("utf-16-le", "ignore")
        low = text.lower()
        if "penis" not in low or "non_penis" in low:
            continue
        m = re.search(r"(?:Noir_)?TURBODRIVER_Penis_(?:Soft|Hard)_(?:Male|Female)(?:_\d+)?", text)
        name = m.group(0) if m else f"{c.instance:016X}"

        # find TGI refs of type GEOM inside blob (16-byte blocks)
        refs = []
        for inst, entries in by_ig.items():
            for e in entries:
                if tgi_needle(e.instance, e.group, e.type) in blob:
                    refs.append(e)
        if not refs:
            print(f"!! {name}: no GEOM refs found")
            continue

        part_dir = os.path.join(OUT, name)
        os.makedirs(part_dir, exist_ok=True)
        # sort by memsize desc -> LOD0 first
        refs.sort(key=lambda e: -e.memsize)
        for lod, e in enumerate(refs):
            data = pkg.get_data(e)
            fn = os.path.join(part_dir, f"lod{lod}_{e.instance:016X}_{e.group:08X}.geom")
            with open(fn, "wb") as f:
                f.write(data)
            print(f"{name} LOD{lod}: inst={e.instance:016X} grp={e.group:08X} "
                  f"size={len(data)} -> {os.path.basename(fn)}")
            manifest.append((name, lod, fn))


if __name__ == "__main__":
    main()
