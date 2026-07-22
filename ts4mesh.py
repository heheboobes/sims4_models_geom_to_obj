#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ts4mesh.py — утилита для извлечения мешей из .package файлов The Sims 4.

Подкоманды:
  parts     список CAS-партов в пакете (с поиском по имени)
  extract   извлечь GEOM-меши партов: raw .geom + .obj (+ сплит сабмеша, + превью)
  geom2obj  конвертация .geom → .obj (файл или папка)
  split     вырезать сабмеш из .geom по весам костей (авто-режим или --bones)
  render    PNG-превью для .geom или .obj (нужен numpy)

Примеры:
  python ts4mesh.py parts mod.package --find penis
  python ts4mesh.py extract mod.package --find penis -o out --split --previews
  python ts4mesh.py geom2obj out\\PartName -o out\\PartName
  python ts4mesh.py split file.geom --bones 14,15,19,20,21 -o sub.obj

Зависимости: Python 3.8+; numpy нужен только для split/render.
"""
import argparse
import os
import re
import struct
import sys
import zlib

# --------------------------------------------------------------------------
# DBPF (.package) reader
# --------------------------------------------------------------------------

TYPE_GEOM = 0x015A1849   # CAS geometry (mesh)
TYPE_CASP = 0x034AEECB   # CAS part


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


class Package:
    """Читатель Sims 4 DBPF 2.1 пакетов."""

    def __init__(self, path):
        self.path = path
        self.entries = []
        self._fh = open(path, "rb")
        self._read_index()

    def _read_index(self):
        fh = self._fh
        header = fh.read(96)
        if header[0:4] != b"DBPF":
            raise ValueError("не DBPF-пакет")
        # DBPF 2.1 (Sims 4): поля индекса по этим смещениям (проверено эмпирически)
        index_count = struct.unpack_from("<I", header, 0x24)[0]
        index_offset = struct.unpack_from("<I", header, 0x40)[0]

        fh.seek(index_offset)
        index_type = struct.unpack("<I", fh.read(4))[0]
        const_type = const_group = const_instance = None
        if index_type & 1:
            const_type = struct.unpack("<I", fh.read(4))[0]
        if index_type & 2:
            const_group = struct.unpack("<I", fh.read(4))[0]
        if index_type & 4:
            const_instance = struct.unpack("<Q", fh.read(8))[0]

        for _ in range(index_count):
            rtype = const_type if const_type is not None else struct.unpack("<I", fh.read(4))[0]
            rgroup = const_group if const_group is not None else struct.unpack("<I", fh.read(4))[0]
            rinst = const_instance if const_instance is not None else struct.unpack("<Q", fh.read(8))[0]
            offset, filesize, memsize = struct.unpack("<III", fh.read(12))
            compressed, _ = struct.unpack("<HH", fh.read(4))
            # старший бит размеров — служебный флаг
            filesize &= 0x7FFFFFFF
            memsize &= 0x7FFFFFFF
            self.entries.append(IndexEntry(rtype, rgroup, rinst, offset,
                                           filesize, memsize, compressed))

    def get_data(self, entry):
        """Байты ресурса (с распаковкой при необходимости)."""
        self._fh.seek(entry.offset)
        raw = self._fh.read(entry.filesize)
        if entry.compressed in (0, 0xFFFF):
            return raw
        try:
            return zlib.decompress(raw)
        except zlib.error:
            pass
        for skip in (2, 4, 6, 8):  # DBPF-префиксы перед zlib-потоком
            try:
                data = zlib.decompress(raw[skip:])
                if entry.memsize == 0 or len(data) == entry.memsize:
                    return data
            except zlib.error:
                continue
        return zlib.decompress(raw, -15)  # raw deflate

    def by_type(self, rtype):
        return [e for e in self.entries if e.type == rtype]

    def close(self):
        self._fh.close()


# --------------------------------------------------------------------------
# CASP helpers
# --------------------------------------------------------------------------

def casp_name(blob):
    """Имя CAS-парта (UTF-16LE строка в заголовке)."""
    try:
        n = struct.unpack_from("<H", blob, 0x0C)[0]
        name = blob[0x0E:0x0E + n].decode("utf-16-le")
        if name and all(ch.isprintable() for ch in name):
            return name
    except Exception:
        pass
    # fallback: самая длинная "именная" строка
    text = blob.decode("utf-16-le", "ignore")
    cand = re.findall(r"[A-Za-z0-9_:.\-]{6,}", text)
    return max(cand, key=len) if cand else ""


def casp_geom_refs(pkg, blob):
    """GEOM-ресурсы, на которые ссылается CASP.

    TGI внутри CASP хранится как [instHi u32][instLo u32][group u32][type u32].
    """
    refs = []
    for e in pkg.by_type(TYPE_GEOM):
        needle = struct.pack("<IIII", e.instance >> 32, e.instance & 0xFFFFFFFF,
                             e.group, e.type)
        if needle in blob:
            refs.append(e)
    return refs


def sanitize_filename(name):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip() or "unnamed"


# --------------------------------------------------------------------------
# GEOM parser (version-agnostic, validated structure scan)
# --------------------------------------------------------------------------

class Mesh:
    def __init__(self):
        self.verts = []      # [(x,y,z)]
        self.norms = []      # [(x,y,z)]
        self.uvs = []        # [(u,v)]
        self.faces = []      # [(a,b,c)] 0-based
        self.boneids = []    # [(b0,b1,b2,b3)] per vertex, may be empty
        self.weights = []    # [(w0,w1,w2,w3)] per vertex 0..1, may be empty


def parse_geom(path):
    """Парсинг TS4 GEOM (.geom файл или сырой ресурс).

    Формат вершин описан записями {usage u32, dtype u32, size u8}:
      usage 1=position(f32x3) 2=normal(f32x3) 3=uv(f32x2) 4=boneIds(u8x4)
            5=boneWeights(u8x4) 6=tangent(f32x3) 7=color(4B)
    Индексы: заголовок {one u32=1, indexSize u8, indexCount u32}, далее индексы.
    """
    with open(path, "rb") as fh:
        data = fh.read()

    tag = data.find(b"GEOM")
    if tag < 0:
        raise ValueError("нет чанка GEOM")

    header = None
    for off in range(tag + 16, min(tag + 2048, len(data) - 100), 4):
        vcount, fmtcnt = struct.unpack_from("<II", data, off)
        if not (8 <= vcount <= 300000) or not (1 <= fmtcnt <= 16):
            continue
        entries, ok, p = [], True, off + 8
        for _ in range(fmtcnt):
            usage, dtype = struct.unpack_from("<II", data, p)
            size = data[p + 8]
            if not (1 <= usage <= 16) or not (1 <= dtype <= 16) \
                    or size not in (1, 2, 4, 8, 12, 16):
                ok = False
                break
            entries.append((usage, size))
            p += 9
        if not ok:
            continue
        vsize = sum(s for _, s in entries)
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
        header = (vcount, entries, vsize, vstart, vend, isize, icount)
        break
    if header is None:
        raise ValueError("заголовок вершин не найден")

    vcount, entries, vsize, vstart, vend, isize, icount = header

    # раскладка полей вершины
    layout, cur, uv_seen = [], 0, 0
    for usage, size in entries:
        kind = {1: "pos", 2: "nrm", 4: "boneids", 5: "weights", 6: "tan"}.get(usage)
        if usage == 3:
            kind = "uv0" if uv_seen == 0 else f"uv{uv_seen}"
            uv_seen += 1
        if kind:
            layout.append((kind, cur))
        cur += size

    mesh = Mesh()
    for i in range(vcount):
        base = vstart + i * vsize
        for kind, off2 in layout:
            if kind == "pos":
                mesh.verts.append(struct.unpack_from("<fff", data, base + off2))
            elif kind == "nrm":
                mesh.norms.append(struct.unpack_from("<fff", data, base + off2))
            elif kind == "uv0":
                mesh.uvs.append(struct.unpack_from("<ff", data, base + off2))
            elif kind == "boneids":
                mesh.boneids.append(tuple(data[base + off2: base + off2 + 4]))
            elif kind == "weights":
                w = data[base + off2: base + off2 + 4]
                mesh.weights.append(tuple(x / 255.0 for x in w))
    if not mesh.uvs:
        mesh.uvs = [(0.0, 0.0)] * vcount
    if not mesh.norms:
        mesh.norms = [(0.0, 0.0, 1.0)] * vcount

    istart = vend + 9
    fmt = f"<{icount}H" if isize == 2 else f"<{icount}I"
    indices = struct.unpack_from(fmt, data, istart)
    if max(indices) >= vcount:
        raise ValueError(f"индекс вне диапазона: {max(indices)} >= {vcount}")
    mesh.faces = [tuple(indices[i:i + 3]) for i in range(0, icount, 3)]
    return mesh


# --------------------------------------------------------------------------
# OBJ I/O
# --------------------------------------------------------------------------

def write_obj(mesh, out_path, name="mesh"):
    with open(out_path, "w", encoding="ascii") as f:
        f.write(f"o {name}\n")
        for x, y, z in mesh.verts:
            f.write(f"v {x:.6f} {y:.6f} {z:.6f}\n")
        for u, v in mesh.uvs:
            f.write(f"vt {u:.6f} {v:.6f}\n")
        for x, y, z in mesh.norms:
            f.write(f"vn {x:.6f} {y:.6f} {z:.6f}\n")
        for a, b, c in mesh.faces:
            f.write(f"f {a+1}/{a+1}/{a+1} {b+1}/{b+1}/{b+1} {c+1}/{c+1}/{c+1}\n")


def read_obj(path):
    mesh = Mesh()
    with open(path, "r", encoding="ascii", errors="replace") as f:
        for line in f:
            if line.startswith("v "):
                mesh.verts.append(tuple(map(float, line.split()[1:4])))
            elif line.startswith("vt "):
                mesh.uvs.append(tuple(map(float, line.split()[1:3])))
            elif line.startswith("vn "):
                mesh.norms.append(tuple(map(float, line.split()[1:4])))
            elif line.startswith("f "):
                idx = [int(t.split("/")[0]) - 1 for t in line.split()[1:4]]
                mesh.faces.append(tuple(idx))
    if not mesh.norms:
        mesh.norms = [(0.0, 0.0, 1.0)] * len(mesh.verts)
    if not mesh.uvs:
        mesh.uvs = [(0.0, 0.0)] * len(mesh.verts)
    return mesh


# --------------------------------------------------------------------------
# Sub-mesh split по весам костей (нужен numpy)
# --------------------------------------------------------------------------

def split_mesh(mesh, cx_max=0.06, cz_min=0.05, bones=None):
    """Возвращает сабмеш вершин, преимущественно привязанных к целевым костям.

    bones=None -> авто-режим: кости, чей центроид доминирующих вершин
    лежит спереди по центру тела (|cx|<cx_max, cz>cz_min) — для паховых
    пристроек (пенис и т.п.). Иначе bones = список индексов костей.
    """
    if not mesh.boneids or not mesh.weights:
        raise ValueError("в меше нет данных скиннинга")
    import numpy as np

    pos = np.array(mesh.verts)
    bone = np.array(mesh.boneids, dtype=np.int64)
    wgt = np.array(mesh.weights)
    faces = np.array(mesh.faces, dtype=np.int64)

    dom = bone[np.arange(len(pos)), wgt.argmax(axis=1)]
    if bones is None:
        target = set()
        for b in np.unique(dom):
            c = pos[dom == b].mean(axis=0)
            if abs(c[0]) < cx_max and c[2] > cz_min:
                target.add(int(b))
    else:
        target = set(bones)
    if not target:
        raise ValueError("целевые кости не найдены")

    share = np.zeros(len(pos))
    tlist = list(target)
    for j in range(bone.shape[1]):
        share += np.where(np.isin(bone[:, j], tlist), wgt[:, j], 0.0)
    sel = share > 0.5

    sub_faces = faces[np.all(sel[faces], axis=1)]
    if len(sub_faces) == 0:
        raise ValueError("пустой сабмеш")

    used = np.unique(sub_faces.reshape(-1))
    remap = -np.ones(len(pos), dtype=np.int64)
    remap[used] = np.arange(len(used))
    sub_faces = remap[sub_faces]

    out = Mesh()
    out.verts = [mesh.verts[i] for i in used]
    out.norms = [mesh.norms[i] for i in used]
    out.uvs = [mesh.uvs[i] for i in used]
    out.faces = [tuple(f) for f in sub_faces]
    out._target_bones = sorted(target)
    return out


# --------------------------------------------------------------------------
# Софт-рендер превью (нужен numpy)
# --------------------------------------------------------------------------

def render_png(mesh, out_path, size=700, view="front"):
    import numpy as np

    v = np.array(mesh.verts, dtype=np.float64)
    f = np.array(mesh.faces, dtype=np.int64)
    if view == "side":
        v = v[:, [2, 1, 0]].copy()
        v[:, 0] = -v[:, 0]

    mn, mx = v.min(axis=0), v.max(axis=0)
    c = (mn + mx) / 2
    scale = (size * 0.9) / max(mx[0] - mn[0], mx[1] - mn[1], 1e-9)
    p = np.empty((len(v), 2))
    p[:, 0] = (v[:, 0] - c[0]) * scale + size / 2
    p[:, 1] = (c[1] - v[:, 1]) * scale + size / 2
    depth = v[:, 2]

    img = np.full((size, size, 3), 24, dtype=np.uint8)
    zbuf = np.full((size, size), -1e18)

    x0, y0 = p[f[:, 0], 0], p[f[:, 0], 1]
    x1, y1 = p[f[:, 1], 0], p[f[:, 1], 1]
    x2, y2 = p[f[:, 2], 0], p[f[:, 2], 1]
    fn = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-20)
    shade = np.clip(fn @ np.array([0.4, 0.5, 0.77]), 0.05, 1.0)
    cols = (np.array([224, 172, 150])[None, :] * shade[:, None]).astype(np.uint8)
    z0, z1, z2 = depth[f[:, 0]], depth[f[:, 1]], depth[f[:, 2]]

    for i in range(len(f)):
        minx = int(max(0, np.floor(min(x0[i], x1[i], x2[i]))))
        maxx = int(min(size - 1, np.ceil(max(x0[i], x1[i], x2[i]))))
        miny = int(max(0, np.floor(min(y0[i], y1[i], y2[i]))))
        maxy = int(min(size - 1, np.ceil(max(y0[i], y1[i], y2[i]))))
        if minx > maxx or miny > maxy:
            continue
        gx, gy = np.meshgrid(np.arange(minx, maxx + 1), np.arange(miny, maxy + 1))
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
        img[miny:maxy + 1, minx:maxx + 1][upd] = cols[i]

    _write_png(out_path, img)


def _write_png(path, img):
    h, w = img.shape[:2]
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(h))

    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                 + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def cmd_parts(args):
    pkg = Package(args.package)
    kws = [k.lower() for k in args.find.split(",")] if args.find else None
    n = 0
    for c in pkg.by_type(TYPE_CASP):
        blob = pkg.get_data(c)
        name = casp_name(blob)
        if kws and not any(k in name.lower() for k in kws):
            continue
        refs = casp_geom_refs(pkg, blob)
        label = name if name else f"{c.instance:016X}"
        print(f"{label}  (CASP {c.instance:016X}, GEOM-ссылок: {len(refs)})")
        n += 1
    print(f"\nвсего: {n}")
    pkg.close()


def cmd_extract(args):
    pkg = Package(args.package)
    kws = [k.lower() for k in args.find.split(",")] if args.find else None
    outdir = args.out or f"extracted_{os.path.splitext(os.path.basename(args.package))[0]}"
    os.makedirs(outdir, exist_ok=True)

    for c in pkg.by_type(TYPE_CASP):
        blob = pkg.get_data(c)
        name = casp_name(blob)
        if kws and not any(k in name.lower() for k in kws):
            continue
        refs = casp_geom_refs(pkg, blob)
        if not refs:
            continue
        refs.sort(key=lambda e: -e.memsize)  # LOD0 = самый большой
        part_dir = os.path.join(outdir, sanitize_filename(name))
        os.makedirs(part_dir, exist_ok=True)

        for lod, e in enumerate(refs):
            data = pkg.get_data(e)
            stem = f"lod{lod}_{e.instance:016X}_{e.group:08X}"
            geom_path = os.path.join(part_dir, stem + ".geom")
            with open(geom_path, "wb") as fh:
                fh.write(data)
            try:
                mesh = parse_geom(geom_path)
            except Exception as ex:
                print(f"  FAIL {stem}: {ex}")
                continue
            write_obj(mesh, os.path.join(part_dir, stem + ".obj"), stem)
            print(f"  {name} LOD{lod}: {len(mesh.verts)} verts, {len(mesh.faces)} faces")

            if args.split or args.previews:
                try:
                    _post(mesh, geom_path, stem, lod, args)
                except Exception as ex:
                    print(f"    split/render: {ex}")
    pkg.close()
    print(f"\nготово -> {outdir}")


def _post(mesh, geom_path, stem, lod, args):
    part_dir = os.path.dirname(geom_path)
    if args.split:
        sub = split_mesh(mesh, cx_max=args.cx_max, cz_min=args.cz_min)
        subdir = os.path.join(part_dir, args.split_name)
        os.makedirs(subdir, exist_ok=True)
        write_obj(sub, os.path.join(subdir, stem + "_sub.obj"), stem + "_sub")
        if args.previews and lod == 0:
            render_png(sub, os.path.join(subdir, stem + "_sub_front.png"), view="front")
            render_png(sub, os.path.join(subdir, stem + "_sub_side.png"), view="side")
    if args.previews and lod == 0:
        render_png(mesh, os.path.join(part_dir, stem + "_front.png"), view="front")
        render_png(mesh, os.path.join(part_dir, stem + "_side.png"), view="side")


def cmd_geom2obj(args):
    src = args.src
    if os.path.isdir(src):
        files = [os.path.join(src, f) for f in sorted(os.listdir(src)) if f.endswith(".geom")]
    else:
        files = [src]
    outdir = args.out
    if outdir:
        os.makedirs(outdir, exist_ok=True)
    for path in files:
        try:
            mesh = parse_geom(path)
        except Exception as ex:
            print(f"FAIL {os.path.basename(path)}: {ex}")
            continue
        stem = os.path.splitext(os.path.basename(path))[0]
        dst = os.path.join(outdir or os.path.dirname(path), stem + ".obj")
        write_obj(mesh, dst, stem)
        print(f"OK {stem}: {len(mesh.verts)} verts, {len(mesh.faces)} faces -> {dst}")


def cmd_split(args):
    mesh = parse_geom(args.src)
    bones = [int(x) for x in args.bones.split(",")] if args.bones else None
    sub = split_mesh(mesh, cx_max=args.cx_max, cz_min=args.cz_min, bones=bones)
    out = args.out or os.path.splitext(args.src)[0] + "_sub.obj"
    write_obj(sub, out, os.path.splitext(os.path.basename(out))[0])
    print(f"OK: кости {sub._target_bones}, {len(sub.verts)} verts, "
          f"{len(sub.faces)} faces -> {out}")


def cmd_render(args):
    src = args.src
    mesh = read_obj(src) if src.lower().endswith(".obj") else parse_geom(src)
    stem = os.path.splitext(src)[0]
    render_png(mesh, stem + "_front.png", view="front")
    render_png(mesh, stem + "_side.png", view="side")
    print(f"OK: {stem}_front.png, {stem}_side.png")


def main():
    ap = argparse.ArgumentParser(
        description="Извлечение мешей из Sims 4 .package (GEOM -> OBJ).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parts", help="список CAS-партов пакета")
    p.add_argument("package")
    p.add_argument("--find", help="ключевые слова через запятую (регистр не важен)")
    p.set_defaults(fn=cmd_parts)

    p = sub.add_parser("extract", help="извлечь меши партов из пакета")
    p.add_argument("package")
    p.add_argument("--find", help="фильтр партов по имени (через запятую)")
    p.add_argument("-o", "--out", help="папка вывода")
    p.add_argument("--split", action="store_true", help="вырезать сабмеш по костям")
    p.add_argument("--split-name", default="submesh", help="имя подпапки сплита")
    p.add_argument("--cx-max", type=float, default=0.06, help="авто-сплит: |cx| max")
    p.add_argument("--cz-min", type=float, default=0.05, help="авто-сплит: cz min")
    p.add_argument("--previews", action="store_true", help="PNG-превью (нужен numpy)")
    p.set_defaults(fn=cmd_extract)

    p = sub.add_parser("geom2obj", help="конвертировать .geom в .obj")
    p.add_argument("src", help=".geom файл или папка с ними")
    p.add_argument("-o", "--out", help="папка вывода")
    p.set_defaults(fn=cmd_geom2obj)

    p = sub.add_parser("split", help="вырезать сабмеш из .geom по костям")
    p.add_argument("src")
    p.add_argument("-o", "--out", help="выходной .obj")
    p.add_argument("--bones", help="индексы костей через запятую (иначе авто)")
    p.add_argument("--cx-max", type=float, default=0.06)
    p.add_argument("--cz-min", type=float, default=0.05)
    p.set_defaults(fn=cmd_split)

    p = sub.add_parser("render", help="PNG-превью .geom/.obj (нужен numpy)")
    p.add_argument("src")
    p.set_defaults(fn=cmd_render)

    args = ap.parse_args()
    try:
        args.fn(args)
    except (ValueError, FileNotFoundError, struct.error) as ex:
        print(f"ошибка: {ex}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
