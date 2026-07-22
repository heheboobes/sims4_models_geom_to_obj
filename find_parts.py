"""Find CAS parts whose embedded name matches a keyword, list their GEOM refs."""
import re
import struct
import sys
from dbpf import Package, TYPE_CASP, TYPE_GEOM

PKG = r"D:\3d models\wickedwhims\WickedWhimsMod\TURBODRIVER_WickedWhims_Tuning.package"
KEYWORDS = [b"penis", b"dick", b"cock", b"phallus", b"shaft", b"testicle", b"balls"]


def extract_name(blob):
    """CASP contains a name string; grab the longest printable ascii run."""
    runs = re.findall(rb"[ -~]{6,}", blob)
    if not runs:
        return ""
    # prefer runs that look like a part name (no spaces at start)
    return max(runs, key=len).decode("ascii", "replace")


def main():
    pkg = Package(PKG)
    geoms = pkg.by_type(TYPE_GEOM)
    geom_instances = {g.instance for g in geoms}
    print(f"GEOM count: {len(geoms)}")

    casps = pkg.by_type(TYPE_CASP)
    print(f"CASP count: {len(casps)}\n")

    hits = []
    for c in casps:
        try:
            blob = pkg.get_data(c)
        except Exception as ex:
            print(f"  !! cannot read CASP {c.instance:016X}: {ex}")
            continue
        low = blob.lower()
        if any(k in low for k in KEYWORDS):
            name = extract_name(blob)
            # find GEOM instance references inside the blob (uint64 LE scan)
            refs = set()
            for inst in geom_instances:
                needle = struct.pack("<Q", inst)
                if needle in blob:
                    refs.add(inst)
            hits.append((c, name, refs, len(blob)))

    for c, name, refs, size in hits:
        print(f"CASP {c.instance:016X}  size={size}")
        print(f"   name: {name[:120]}")
        for r in sorted(refs):
            print(f"   -> GEOM {r:016X}")
    print(f"\ntotal penis-related CASPs: {len(hits)}")
    pkg.close()


if __name__ == "__main__":
    main()
