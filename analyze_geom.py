"""Empirically locate vertex/index buffers inside a TS4 GEOM blob."""
import struct
import sys

PATH = sys.argv[1] if len(sys.argv) > 1 else \
    r"D:\3d models\wickedwhims\extracted\TURBODRIVER_Penis_Hard_Male\lod0_79386087B5BC880A_80102A61.geom"

data = open(PATH, "rb").read()
n = len(data)


def f32(off):
    return struct.unpack_from("<f", data, off)[0]


def plausible_float(v):
    return v == 0.0 or (1e-6 < abs(v) < 10.0)


# 1) map the file into "float-plausible" bytes
plaus = bytearray(n)
for off in range(0, n - 4, 4):
    if plausible_float(f32(off)):
        plaus[off:off + 4] = b"\x01" * 4

# 2) find dense float regions (>=75% plausible over 512-byte windows)
print("dense float regions:")
win = 512
i = 0
region_start = None
while i < n:
    cnt = plaus[i:i + win].count(1)
    dense = cnt >= win * 0.70
    if dense and region_start is None:
        region_start = i
    if not dense and region_start is not None:
        if i - region_start > 2000:
            print(f"  0x{region_start:06x}..0x{i:06x}  len={i - region_start}")
        region_start = None
    i += win
if region_start is not None:
    print(f"  0x{region_start:06x}..0x{n:06x}  len={n - region_start}")

# 3) try to find the index buffer: region where u16 triplets are dense
print("\ndense u16-index regions (>90% of u16 < 4000 over 3KB windows):")
win = 3072
i = 0
region_start = None
while i < n - win:
    small = 0
    total = 0
    for off in range(i, i + win - 2, 2):
        (v,) = struct.unpack_from("<H", data, off)
        total += 1
        if v < 4000:
            small += 1
    dense = small >= total * 0.90
    if dense and region_start is None:
        region_start = i
    if not dense and region_start is not None:
        if i - region_start > 3000:
            print(f"  0x{region_start:06x}..0x{i:06x}  len={i - region_start}")
        region_start = None
    i += win
