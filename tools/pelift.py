#!/usr/bin/env python3
"""
pelift.py — load a real PE32 (x86) executable and lift its code to C.

This is the step that turns the lifter from "feed me bytes" into "point me at an
.exe": parse the PE, pull the executable section(s), find function starts
(entry + any exports + every direct call target harvested by the lifter), and
emit one C translation unit for the whole program.

What it does NOT do (documented, not faked): resolve imports (DLL calls land in
dispatch_indirect until you provide a HLE layer), recover functions reachable
only through indirect calls / jump tables (supply those via a boundary list, the
way XenonRecomp's TOML does), or handle self-modifying code. See docs/xbox-track.md.

Usage:
  python tools/pelift.py game.exe -o gen/game.c
"""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import x86lift
try:
    import pefile
except ModuleNotFoundError:
    sys.exit("needs pefile:  python -m pip install pefile")

IMAGE_SCN_MEM_EXECUTE = 0x20000000

def load_pe(path):
    pe = pefile.PE(path)
    if pe.OPTIONAL_HEADER.Magic != 0x10b:
        sys.exit("not a PE32 (32-bit) image; this lifter targets x86-32.")
    base = pe.OPTIONAL_HEADER.ImageBase
    entry_va = base + pe.OPTIONAL_HEADER.AddressOfEntryPoint
    exec_secs = []
    for s in pe.sections:
        if s.Characteristics & IMAGE_SCN_MEM_EXECUTE:
            data = s.get_data()[:s.Misc_VirtualSize or len(s.get_data())]
            exec_secs.append((base + s.VirtualAddress, data))
    starts, imports = [], {}
    try:
        pe.parse_data_directories()
        if hasattr(pe, "DIRECTORY_ENTRY_EXPORT"):
            for e in pe.DIRECTORY_ENTRY_EXPORT.symbols:
                if e.address: starts.append(base + e.address)
        if hasattr(pe, "DIRECTORY_ENTRY_IMPORT"):
            for mod in pe.DIRECTORY_ENTRY_IMPORT:
                dll = mod.dll.decode(errors="replace") if mod.dll else "?"
                for imp in mod.imports:
                    nm = imp.name.decode(errors="replace") if imp.name else f"ordinal_{imp.ordinal}"
                    if imp.address: imports[imp.address] = f"{dll}!{nm}"
    except Exception:
        pass
    return pe, base, entry_va, exec_secs, starts, imports

def read_u32_at_va(pe, base, va):
    for s in pe.sections:
        sva = base + s.VirtualAddress; data = s.get_data()
        if sva <= va < sva + len(data):
            off = va - sva
            if off + 4 <= len(data): return int.from_bytes(data[off:off+4], "little")
    return None

def detect_jumptables(pe, base, code_va, code):
    """Find `jmp [table + idx*4]` and read the table from the image, bounding it
    to entries that point into the code section. Table length/validity is a
    heuristic — there is no generic solution (cf. XenonRecomp)."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_32
    from capstone.x86 import X86_OP_MEM
    md = Cs(CS_ARCH_X86, CS_MODE_32); md.detail = True
    jts = {}
    for ins in md.disasm(code, code_va):
        if ins.mnemonic != "jmp": continue
        o = ins.operands[0]
        if o.type != X86_OP_MEM or o.mem.scale != 4 or not o.mem.index: continue
        tbl = o.mem.disp & 0xffffffff; targets = []
        for k in range(256):
            v = read_u32_at_va(pe, base, tbl + k*4)
            if v is None or not (code_va <= v < code_va + len(code)): break
            targets.append(v)
        if len(targets) >= 2: jts[tbl] = targets
    return jts

def emit_image_c(pe, base, path):
    """Write a C file that loads every PE section into guest memory at its VA.
    Real programs read globals, string literals, vtables and lookup tables from
    data sections, so the guest memory buffer must contain the loaded image."""
    decls, loader, maxend = [], ["void load_image(unsigned char *mem){"], 0
    for i, s in enumerate(pe.sections):
        data = s.get_data()[:s.Misc_VirtualSize or len(s.get_data())]
        if not data: continue
        va = base + s.VirtualAddress; maxend = max(maxend, va + len(data))
        decls.append(f"static const unsigned char sec{i}[{len(data)}]={{"
                     + ",".join(str(b) for b in data) + "};")
        loader.append(f"  memcpy(mem+0x{va:x}u, sec{i}, {len(data)});")
    loader.append("}")
    from pathlib import Path as _P
    _P(path).write_text("#include <string.h>\n" + f"#define IMAGE_END 0x{maxend:x}u\n"
                        + "\n".join(decls) + "\n" + "\n".join(loader) + "\n")
    return maxend

def reloc_count(pe):
    try:
        pe.parse_data_directories()
        if hasattr(pe, "DIRECTORY_ENTRY_BASERELOC"):
            return sum(len(b.entries) for b in pe.DIRECTORY_ENTRY_BASERELOC)
    except Exception:
        pass
    return 0

def lift_pe(path, extra_starts=(), jumptables=None):
    pe, base, entry_va, secs, exports, imports = load_pe(path)
    code_va = code = None
    for va, data in secs:
        if va <= entry_va < va + len(data):
            code_va, code = va, data; break
    if code is None and secs:
        code_va, code = secs[0]
    if code is None:
        sys.exit("no executable section found")
    starts = [s for s in list(exports) + list(extra_starts) if code_va <= s < code_va + len(code)]
    jts = dict(jumptables or {}); jts.update(detect_jumptables(pe, base, code_va, code))
    nrel = reloc_count(pe)
    src, fns, found = x86lift.lift_program(code, code_va, entry_va - code_va, extra_starts=starts,
                                           import_map=imports, jumptables=jts)
    return base, entry_va, code_va, len(code), found, imports, jts, nrel, src

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pe"); ap.add_argument("-o", "--out")
    ap.add_argument("--start", action="append", default=[],
                    help="extra function start address (hex), repeatable")
    ap.add_argument("--image", help="also write a C file that loads all sections into guest memory")
    a = ap.parse_args()
    extra = [int(s, 0) for s in a.start]
    if a.image:
        pe2, base2, _, _, _, _ = load_pe(a.pe)
        end = emit_image_c(pe2, base2, a.image)
        print(f"wrote {a.image}  (IMAGE_END=0x{end:x})")
    base, entry_va, code_va, n, found, imports, jts, nrel, src = lift_pe(a.pe, extra)
    hdr = (f"/* lifted from {Path(a.pe).name}\n"
           f"   image_base=0x{base:x}  entry=0x{entry_va:x}\n"
           f"   code section @0x{code_va:x} ({n} bytes)\n"
           f"   functions discovered: {len(found)}   imports resolved: {len(imports)}\n"
           f"   jump tables detected: {len(jts)}   base relocations: {nrel} */\n")
    out = hdr + src
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        open(a.out, "w").write(out)
        print(f"wrote {a.out}: entry sub_{entry_va:08x}, {len(found)} function(s)")
    else:
        print(out)

if __name__ == "__main__":
    main()
