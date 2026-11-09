#!/usr/bin/env python3
"""
xbeload.py — load an original-Xbox executable (XBE) and lift its code to C.

The original Xbox is x86, so our x86 lifter (tools/x86lift.py) applies directly —
the only new piece is the container: Xbox ships an **XBE**, not a Windows PE. This
is the XBE analogue of tools/pelift.py:
  * parse the XBE header (magic 'XBEH'), decrypt the XOR'd entry point + kernel
    thunk, and read the section table (code/data at their virtual addresses),
  * turn the kernel thunk table into imports (xboxkrnl ordinals) so calls into the
    Xbox kernel become hle_call() shims, exactly like DLL imports in pelift,
  * feed it all to x86lift.lift_program.

What's NOT here (the real remaining work, same as docs/xbox-track.md): the Xbox
kernel HLE handlers (per ordinal), and NV2A -> WebGPU. This gets the CPU side
ready to ingest the real game's XBE.

Usage:
  python tools/xbeload.py game.xbe -o gen/game.c      # lift a real XBE
  python tools/xbeload.py --selftest                  # build+parse a synthetic XBE
"""
from __future__ import annotations
import argparse, struct, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import x86lift

XBE_MAGIC = b"XBEH"
# XOR keys for the (encrypted) entry point and kernel-thunk address
EP_XOR   = {"retail": 0xA8FC57AB, "debug": 0x94859D4B, "chihiro": 0x40B5C16E}
KT_XOR   = {"retail": 0x5B6D40B6, "debug": 0xEFB1F152, "chihiro": 0x2290059D}
SEC_EXECUTABLE = 0x00000004

def u32(b, o): return struct.unpack_from("<I", b, o)[0]

class Xbe:
    def __init__(self, data):
        self.data = data
        if data[:4] != XBE_MAGIC:
            raise ValueError("not an XBE (missing 'XBEH' magic)")
        self.base         = u32(data, 0x104)
        self.size_headers = u32(data, 0x108)
        self.size_image   = u32(data, 0x10C)
        self.cert_va      = u32(data, 0x118)
        self.n_sections   = u32(data, 0x11C)
        self.sec_hdr_va   = u32(data, 0x120)
        self.enc_entry    = u32(data, 0x128)
        self.enc_kthunk   = u32(data, 0x158)
        self.entry, self.kind = self._decrypt(self.enc_entry, EP_XOR)
        self.kthunk, _        = self._decrypt(self.enc_kthunk, KT_XOR, prefer=self.kind)
        self.sections = self._sections()

    def _decrypt(self, val, keys, prefer=None):
        order = ([prefer] if prefer else []) + [k for k in keys if k != prefer]
        for k in order:
            v = val ^ keys[k]
            if self.base <= v < self.base + self.size_image:    # lands in the image => right key
                return v, k
        return val ^ keys[order[0]], order[0]                    # fall back to first

    def va_read(self, va, n):
        # header region is mapped at base; sections live at their raw offsets
        if self.base <= va < self.base + self.size_headers:
            o = va - self.base
            return self.data[o:o+n]
        for s in self.sections:
            if s["va"] <= va < s["va"] + s["vsize"]:
                o = s["raw"] + (va - s["va"])
                return self.data[o:o+n]
        return b""

    def _sections(self):
        secs = []
        base_off = self.sec_hdr_va - self.base
        for i in range(self.n_sections):
            o = base_off + i * 0x38
            flags = u32(self.data, o)
            va    = u32(self.data, o + 0x04)
            vsize = u32(self.data, o + 0x08)
            raw   = u32(self.data, o + 0x0C)
            rsize = u32(self.data, o + 0x10)
            name_va = u32(self.data, o + 0x14)
            name = b""
            if name_va:
                raw_name = self.va_read(name_va, 32)
                name = raw_name.split(b"\x00")[0]
            secs.append({"name": name.decode("latin1", "replace"), "flags": flags,
                         "va": va, "vsize": vsize, "raw": raw, "rsize": rsize,
                         "exec": bool(flags & SEC_EXECUTABLE),
                         "data": self.data[raw:raw+rsize]})
        return secs

    def kernel_imports(self):
        """Walk the kernel thunk table: {thunk_slot_va: 'xboxkrnl!ord_N'}."""
        imports = {}
        va = self.kthunk
        for i in range(2048):
            w = self.va_read(va + i*4, 4)
            if len(w) < 4: break
            val = struct.unpack("<I", w)[0]
            if val == 0: break
            ordinal = val & 0x7FFFFFFF if (val & 0x80000000) else val
            imports[va + i*4] = f"xboxkrnl!ord_{ordinal}"
        return imports

    def title(self):
        c = self.va_read(self.cert_va, 0x100)
        if len(c) < 0x50: return {"title_id": None, "name": None}
        title_id = u32(c, 0x08)
        name = c[0x0C:0x0C+40].decode("utf-16-le", "replace").split("\x00")[0]
        return {"title_id": f"0x{title_id:08x}", "name": name}

def lift_xbe(path, extra_starts=()):
    xbe = Xbe(Path(path).read_bytes())
    code = next((s for s in xbe.sections
                 if s["exec"] and s["va"] <= xbe.entry < s["va"] + s["vsize"]), None)
    if code is None:
        code = next((s for s in xbe.sections if s["exec"]), None)
    if code is None:
        sys.exit("no executable section found")
    imports = xbe.kernel_imports()
    src, fns, found = x86lift.lift_program(code["data"], code["va"], xbe.entry - code["va"],
                                           extra_starts=extra_starts, import_map=imports)
    return xbe, code, imports, found, src

# ---------------------------------------------------------------- synthetic test
def _make_synthetic_xbe():
    """Minimal valid XBE: header + a .text section (mov eax,42; ret) + kernel thunk."""
    base = 0x00010000
    data = bytearray(0x2000)
    # --- header ---
    data[0:4] = XBE_MAGIC
    struct.pack_into("<I", data, 0x104, base)
    struct.pack_into("<I", data, 0x108, 0x1000)          # size of headers
    struct.pack_into("<I", data, 0x10C, 0x2000)          # size of image
    struct.pack_into("<I", data, 0x118, base + 0x400)    # cert VA
    struct.pack_into("<I", data, 0x11C, 1)               # 1 section
    struct.pack_into("<I", data, 0x120, base + 0x200)    # section headers VA
    entry_va = base + 0x1000
    struct.pack_into("<I", data, 0x128, entry_va ^ EP_XOR["retail"])   # encrypted entry
    kthunk_va = base + 0x500
    struct.pack_into("<I", data, 0x158, kthunk_va ^ KT_XOR["retail"])  # encrypted kthunk
    # --- section header @0x200 ---
    code = bytes([0xB8, 42, 0, 0, 0, 0xC3])               # mov eax,42; ret
    so = 0x200
    struct.pack_into("<I", data, so + 0x00, SEC_EXECUTABLE)
    struct.pack_into("<I", data, so + 0x04, entry_va)                  # va
    struct.pack_into("<I", data, so + 0x08, len(code))                # vsize
    struct.pack_into("<I", data, so + 0x0C, 0x1000)                   # raw off
    struct.pack_into("<I", data, so + 0x10, len(code))                # raw size
    struct.pack_into("<I", data, so + 0x14, base + 0x600)            # name va
    data[0x600:0x606] = b".text\x00"
    # --- kernel thunk table @0x500: one import by ordinal 322, then 0 ---
    struct.pack_into("<I", data, 0x500, 0x80000000 | 322)
    struct.pack_into("<I", data, 0x504, 0)
    # --- certificate @0x400: title id + UTF-16 name ---
    struct.pack_into("<I", data, 0x408, 0x4D530041)
    _nm = "Test Game".encode("utf-16-le")
    data[0x40C:0x40C+len(_nm)] = _nm      # matched length — mismatched slice resizes the array
    # --- code @0x1000 ---
    data[0x1000:0x1000+len(code)] = code
    return bytes(data)

def _selftest():
    xbe = Xbe(_make_synthetic_xbe())
    ok = True
    def chk(name, got, want):
        nonlocal ok
        good = got == want; ok &= good
        print(f"  {'ok ' if good else 'FAIL'} {name}: {got!r}" + ("" if good else f"  (want {want!r})"))
    chk("entry decrypt", hex(xbe.entry), hex(0x00011000))
    chk("key kind", xbe.kind, "retail")
    chk("section count", len(xbe.sections), 1)
    chk("section name", xbe.sections[0]["name"], ".text")
    chk("section executable", xbe.sections[0]["exec"], True)
    chk("section code", xbe.sections[0]["data"], bytes([0xB8,42,0,0,0,0xC3]))
    chk("kernel import", xbe.kernel_imports(), {0x00010500: "xboxkrnl!ord_322"})
    chk("title name", xbe.title()["name"], "Test Game")
    # and it must lift through x86lift
    src, fns, found = x86lift.lift_program(xbe.sections[0]["data"], xbe.sections[0]["va"], 0,
                                           import_map=xbe.kernel_imports())
    chk("lifts to one function", len(found), 1)
    chk("emits C", "0x2au" in src and "c->eax" in src, True)
    print("\nPASS" if ok else "\nFAIL"); return ok

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("xbe", nargs="?"); ap.add_argument("-o", "--out")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(0 if _selftest() else 1)
    if not a.xbe:
        sys.exit("give an .xbe file or --selftest")
    xbe, code, imports, found, src = lift_xbe(a.xbe)
    t = xbe.title()
    hdr = (f"/* lifted from {Path(a.xbe).name}\n"
           f"   title: {t['name']} ({t['title_id']})  [{xbe.kind}]\n"
           f"   base=0x{xbe.base:x}  entry=0x{xbe.entry:x}\n"
           f"   code section '{code['name']}' @0x{code['va']:x} ({len(code['data'])} bytes)\n"
           f"   functions discovered: {len(found)}   kernel imports: {len(imports)} */\n")
    out = hdr + src
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True); open(a.out, "w").write(out)
        print(f"wrote {a.out}: entry sub_{xbe.entry:08x}, {len(found)} fn(s), {len(imports)} kernel imports")
    else:
        print(out)

if __name__ == "__main__":
    main()
