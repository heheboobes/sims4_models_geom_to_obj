"""Minimal Sims 4 DBPF (.package) reader."""
import struct
import zlib

# Resource types we care about
TYPE_GEOM = 0x015A1849  # CAS geometry (mesh)
TYPE_MODL = 0x01661233  # object model
TYPE_CASP = 0x034AEECB  # CAS part
TYPE_RLE2 = 0x3453CF95  # texture
TYPE_DDS = 0x00B2D882
TYPE_LRLE = 0x2BC04EDF
TYPE_STRINGTABLE = 0x220557DA


class IndexEntry:
    __slots__ = ("type", "group", "instance", "offset", "filesize", "memsize", "compressed")

    def __init__(self, type_, group, instance, offset, filesize, memsize, compressed):
        self.type = type_
        self.group = group
        self.instance = instance
        self.offset = offset
        self.filesize = filesize
        self.memsize = memsize
        self.compressed = compressed

    @property
    def key(self):
        return (self.type, self.group, self.instance)

    def __repr__(self):
        return (f"<Res {self.type:08X} g={self.group:08X} i={self.instance:016X} "
                f"off={self.offset} fs={self.filesize} ms={self.memsize} c={self.compressed}>")


class Package:
    def __init__(self, path):
        self.path = path
        self.entries = []
        self._fh = open(path, "rb")
        self._read_index()

    def _read_index(self):
        fh = self._fh
        header = fh.read(96)
        magic = header[0:4]
        if magic != b"DBPF":
            raise ValueError("Not a DBPF package")
        (major, minor) = struct.unpack_from("<II", header, 4)
        # DBPF 2.1 (Sims 4) header layout (empirically verified):
        index_count = struct.unpack_from("<I", header, 0x24)[0]
        index_size = struct.unpack_from("<I", header, 0x2C)[0]
        index_offset = struct.unpack_from("<I", header, 0x40)[0]
        if index_offset + index_size > len(header) and index_count == 0:
            raise ValueError("Bad index")

        fh.seek(index_offset)
        index_type = struct.unpack("<I", fh.read(4))[0]
        # index_type bitfield: 1=type const, 2=group const, 4=instance const
        const_type = const_group = const_instance = None
        if index_type & 1:
            const_type = struct.unpack("<I", fh.read(4))[0]
        if index_type & 2:
            const_group = struct.unpack("<I", fh.read(4))[0]
        if index_type & 4:
            const_instance = struct.unpack("<Q", fh.read(8))[0]

        for _ in range(index_count):
            if const_type is not None:
                rtype = const_type
            else:
                rtype = struct.unpack("<I", fh.read(4))[0]
            if const_group is not None:
                rgroup = const_group
            else:
                rgroup = struct.unpack("<I", fh.read(4))[0]
            if const_instance is not None:
                rinstance = const_instance
            else:
                rinstance = struct.unpack("<Q", fh.read(8))[0]
            offset, filesize, memsize = struct.unpack("<III", fh.read(12))
            compressed, _unk = struct.unpack("<HH", fh.read(4))
            # top bit of filesize is a flag, real size is the lower 31 bits
            filesize &= 0x7FFFFFFF
            memsize &= 0x7FFFFFFF
            self.entries.append(IndexEntry(rtype, rgroup, rinstance, offset,
                                           filesize, memsize, compressed))

    def get_data(self, entry):
        """Return decompressed bytes for an index entry."""
        self._fh.seek(entry.offset)
        raw = self._fh.read(entry.filesize)
        if entry.compressed == 0 or entry.compressed == 0xFFFF:
            return raw  # not compressed
        # DBPF compressed: try plain zlib first
        try:
            data = zlib.decompress(raw)
            return data
        except zlib.error:
            pass
        # DBPF-style: first 2 bytes flags, then 3-byte? header then zlib
        # Sims 4: compressed chunks often start with a small header; try skipping
        for skip in (2, 4, 6, 8):
            try:
                data = zlib.decompress(raw[skip:])
                if len(data) == entry.memsize or entry.memsize == 0:
                    return data
            except zlib.error:
                continue
        # try raw deflate
        try:
            return zlib.decompress(raw, -15)
        except zlib.error:
            raise ValueError(f"Cannot decompress resource {entry!r}")

    def by_type(self, rtype):
        return [e for e in self.entries if e.type == rtype]

    def close(self):
        self._fh.close()


if __name__ == "__main__":
    import sys
    from collections import Counter
    pkg = Package(sys.argv[1])
    counts = Counter(e.type for e in pkg.entries)
    print(f"total entries: {len(pkg.entries)}")
    for t, c in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  type 0x{t:08X}: {c}")
    # compression flags sanity
    comp = Counter(e.compressed for e in pkg.entries)
    print("compressed flags:", dict(comp))
