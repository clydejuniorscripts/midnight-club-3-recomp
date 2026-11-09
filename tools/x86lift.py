#!/usr/bin/env python3
"""
x86lift.py — x86-32 -> C static lifter (the reusable tool core).

Decode with Capstone, model the CPU as a struct (runtime/cpu.h), emit ONE C
function per guest function. Width-aware (8/16/32-bit regs incl. ah/bh, and
byte/word/dword memory). ALU/flag/float semantics live in cpu.h helpers.

NEW in v3:
  * multi-function programs: discover functions (entry + harvested call targets
    + caller-supplied starts) and lift them all into one translation unit, with
    correct cross-function calls and tail-calls.
  * call/ret keep the guest stack balanced (call PUSH32s the return addr; ret
    pops it with esp += 4 (+imm for `ret N`)).
  * x87 FPU (st stack) and SSE scalar — see the fpu/sse sections.

Coverage: mov movzx movsx lea xchg push pop | add sub adc sbb inc dec neg cmp |
and or xor not test | shl sal shr sar rol ror | mul imul div idiv |
cmovcc setcc cdq cwd cwde cbw | call ret jmp jcc jecxz loop |
x87: fld fild fst fstp fadd fsub fmul fdiv f(add/sub/mul/div)p fxch fchs fabs
     fsqrt fcomi fcomip fucomip fldz fld1 | sse: movss movsd adds/subs/muls/divs
     (ss/sd) cvtsi2ss/sd cvttss2si cvtss2si comiss comisd xorps sqrtss sqrtsd.
Anything else -> honest unsupported_insn() trap.

Usage:
  python tools/x86lift.py --demo [--disasm]
  python tools/x86lift.py --bin f.bin --base 0x401000 --entry 0 [-o out.c]
"""
from __future__ import annotations
import argparse, sys
try:
    from capstone import Cs, CS_ARCH_X86, CS_MODE_32
    from capstone.x86 import X86_OP_REG, X86_OP_IMM, X86_OP_MEM
except ModuleNotFoundError:
    sys.exit("needs capstone:  python -m pip install capstone")

def _regtable():
    t = {}
    full = ["eax","ecx","edx","ebx","esp","ebp","esi","edi"]
    w16  = ["ax","cx","dx","bx","sp","bp","si","di"]
    l8   = ["al","cl","dl","bl"]; h8 = ["ah","ch","dh","bh"]
    for f in full: t[f] = (f, 4, "full")
    for i,r in enumerate(w16): t[r] = (full[i], 2, "low16")
    for i,r in enumerate(l8):  t[r] = (full[i], 1, "low8")
    for i,r in enumerate(h8):  t[r] = (full[i], 1, "high8")
    t["eip"] = ("eip", 4, "full")
    return t
REGS = _regtable()
XMM = {f"xmm{i}" for i in range(8)}
ST  = {f"st{i}" for i in range(8)} | {"st"}

COND = {
  "o":"c->of","no":"!c->of","b":"c->cf","c":"c->cf","nae":"c->cf",
  "ae":"!c->cf","nb":"!c->cf","nc":"!c->cf","e":"c->zf","z":"c->zf",
  "ne":"!c->zf","nz":"!c->zf","be":"(c->cf||c->zf)","na":"(c->cf||c->zf)",
  "a":"(!c->cf&&!c->zf)","nbe":"(!c->cf&&!c->zf)","s":"c->sf","ns":"!c->sf",
  "p":"c->pf","pe":"c->pf","np":"!c->pf","po":"!c->pf",
  "l":"(c->sf!=c->of)","nge":"(c->sf!=c->of)","ge":"(c->sf==c->of)","nl":"(c->sf==c->of)",
  "le":"(c->zf||(c->sf!=c->of))","ng":"(c->zf||(c->sf!=c->of))",
  "g":"(!c->zf&&(c->sf==c->of))","nle":"(!c->zf&&(c->sf==c->of))",
}

DEMO = bytes([0xB8,0,0,0,0, 0xB9,1,0,0,0, 0x01,0xC8, 0x41, 0x83,0xF9,0x0A, 0x7E,0xF8, 0xC3])
DEMO_BASE = 0x00401000

class Unsupported(Exception): pass

def is_branch(m):
    return m == "jmp" or (m and m[0]=="j" and m!="jmp" and m[1:] in COND) \
           or m == "jecxz" or m.startswith("loop")

class Ctx:
    def __init__(self, fs, fe, starts, dead=frozenset(), imports=None, jumptables=None):
        self.fs, self.fe, self.starts, self.dead = fs, fe, starts, dead
        self.imports = imports or {}            # IAT slot addr -> "DLL!func"
        self.jumptables = jumptables or {}      # table addr -> [target addrs]
    def in_func(self, t): return self.fs <= t < self.fe
    def is_start(self, t): return t in self.starts

# ---- flag liveness (skip computing flags that are never read) ----
ALLF = frozenset(("cf","zf","sf","of","pf","af"))
def cond_flags(suf):
    return {"e":{"zf"},"z":{"zf"},"ne":{"zf"},"nz":{"zf"},
            "b":{"cf"},"c":{"cf"},"nae":{"cf"},"ae":{"cf"},"nb":{"cf"},"nc":{"cf"},
            "a":{"cf","zf"},"nbe":{"cf","zf"},"be":{"cf","zf"},"na":{"cf","zf"},
            "s":{"sf"},"ns":{"sf"},"o":{"of"},"no":{"of"},
            "p":{"pf"},"pe":{"pf"},"np":{"pf"},"po":{"pf"},
            "l":{"sf","of"},"nge":{"sf","of"},"ge":{"sf","of"},"nl":{"sf","of"},
            "le":{"zf","sf","of"},"ng":{"zf","sf","of"},"g":{"zf","sf","of"},"nle":{"zf","sf","of"}
            }.get(suf, set())
def def_use(m):
    if m in ("add","sub","cmp","neg","shl","sal","shr","sar","shld","shrd",
             "mul","imul","div","idiv","and","or","xor","test","call"): return set(ALLF), set()
    if m in ("adc","sbb"): return set(ALLF), {"cf"}
    if m in ("inc","dec"): return set(ALLF) - {"cf"}, set()
    if m in ("rol","ror"): return {"cf","of"}, set()
    if m in ("fcomi","fcomip","fucomi","fucomip","comiss","comisd","ucomiss","ucomisd"):
        return {"zf","pf","cf"}, set()
    if m and m[0]=="j" and m!="jmp" and m[1:] in COND: return set(), cond_flags(m[1:])
    if m.startswith("set") and m[3:] in COND:  return set(), cond_flags(m[3:])
    if m.startswith("cmov") and m[4:] in COND:  return set(), cond_flags(m[4:])
    if m in ("loope","loopz","loopne","loopnz"): return set(), {"zf"}
    return set(), set()

def flag_liveness(func, ctx):
    n = len(func); idx = {ins.address: i for i, ins in enumerate(func)}
    DEF, USE, succ = [], [], []
    for i, ins in enumerate(func):
        d, u = def_use(ins.mnemonic); DEF.append(d); USE.append(u)
        m, ops = ins.mnemonic, ins.operands
        tail_jmp = m == "jmp" and not (ops and ops[0].type==X86_OP_IMM and ctx.in_func(ops[0].imm))
        if m == "ret" or tail_jmp:
            succ.append([])
        elif m == "jmp":
            t = ops[0].imm; succ.append([idx[t]] if t in idx else [])
        elif (m[0]=="j" and m!="jmp" and m[1:] in COND) or m=="jecxz" or m.startswith("loop"):
            s = []
            if ops and ops[0].type==X86_OP_IMM and ops[0].imm in idx: s.append(idx[ops[0].imm])
            if i+1 < n: s.append(i+1)
            succ.append(s)
        else:
            succ.append([i+1] if i+1 < n else [])
    live_in = [set() for _ in range(n)]
    changed = True
    while changed:
        changed = False
        for i in range(n-1, -1, -1):
            lo = set().union(*[live_in[s] for s in succ[i]]) if succ[i] else set()
            li = USE[i] | (lo - DEF[i])
            if li != live_in[i]: live_in[i] = li; changed = True
    dead = set()
    for i, ins in enumerate(func):
        lo = set().union(*[live_in[s] for s in succ[i]]) if succ[i] else set()
        if DEF[i] and not (DEF[i] & lo): dead.add(ins.address)
    return dead

class Lifter:
    def __init__(self, md): self.md = md
    def rn(self, rid): return self.md.reg_name(rid)
    def width(self, op):
        if op.type == X86_OP_REG:
            n = self.rn(op.reg)
            if n in REGS: return REGS[n][1]
            raise Unsupported(f"reg {n}")
        return op.size or 4
    def _r32(self, rid):
        n = self.rn(rid)
        if n in REGS and REGS[n][1]==4: return f"c->{REGS[n][0]}"
        raise Unsupported(f"addr reg {n}")
    def ea(self, op):
        m = op.mem; parts = []
        if m.segment:
            s = self.rn(m.segment)
            if s in ("fs","gs"): parts.append(f"c->{s}_base")
        if m.base:  parts.append(self._r32(m.base))
        if m.index: parts.append(f"{self._r32(m.index)}*{m.scale}")
        if m.disp:  parts.append(f"0x{m.disp & 0xffffffff:x}u")
        return " + ".join(parts) if parts else "0"
    def rd(self, op):
        if op.type == X86_OP_IMM: return f"0x{op.imm & 0xffffffff:x}u"
        if op.type == X86_OP_REG:
            n = self.rn(op.reg)
            if n not in REGS: raise Unsupported(f"reg {n}")
            fld, w, kind = REGS[n]
            return {"full":f"c->{fld}","low16":f"(c->{fld} & 0xffffu)",
                    "low8":f"(c->{fld} & 0xffu)","high8":f"((c->{fld} >> 8) & 0xffu)"}[kind]
        if op.type == X86_OP_MEM: return f"MR{(op.size or 4)*8}(c, {self.ea(op)})"
        raise Unsupported("operand")
    def wr(self, op, expr):
        if op.type == X86_OP_REG:
            n = self.rn(op.reg); fld, w, kind = REGS[n]; e = f"(uint32_t)({expr})"
            return {"full":f"c->{fld} = {e};",
                    "low16":f"c->{fld} = (c->{fld} & 0xffff0000u) | ({e} & 0xffffu);",
                    "low8":f"c->{fld} = (c->{fld} & 0xffffff00u) | ({e} & 0xffu);",
                    "high8":f"c->{fld} = (c->{fld} & 0xffff00ffu) | (({e} & 0xffu) << 8);"}[kind]
        if op.type == X86_OP_MEM: return f"MW{(op.size or 4)*8}(c, {self.ea(op)}, {expr});"
        raise Unsupported("store target")

    # ---- float operand helpers ----
    def _digits(self, name):
        d = "".join(ch for ch in name if ch.isdigit()); return int(d) if d else 0
    def sti(self, rid): return self._digits(self.rn(rid))      # st, st(0), st(3) -> int
    def xmmi(self, rid): return self._digits(self.rn(rid))     # xmm5 -> 5
    def st_idx(self, op): return f"ST({self.sti(op.reg)})"
    def xmm_lo_f(self, op): return f"c->xmm[{self.xmmi(op.reg)}].f[0]"
    def xmm_lo_d(self, op): return f"c->xmm[{self.xmmi(op.reg)}].d[0]"
    def fmem_r(self, op, dbl):       # read float/double from memory
        return f"MRF{64 if dbl else 32}(c, {self.ea(op)})"
    def fmem_w(self, op, dbl, v):
        return f"MWF{64 if dbl else 32}(c, {self.ea(op)}, {v});"

def lift_insn(lf, insn, ctx):
    m, ops = insn.mnemonic, insn.operands
    nxt = insn.address + insn.size
    dead = insn.address in ctx.dead            # flag outputs provably unused
    has_xmm = any(o.type==X86_OP_REG and lf.rn(o.reg) in XMM for o in ops)
    def W(): return lf.width(ops[0])
    def import_name(o):   # call/jmp through an IAT slot [disp]
        if o.type==X86_OP_MEM and not o.mem.base and not o.mem.index and o.mem.disp in ctx.imports:
            return ctx.imports[o.mem.disp]
        return None
    def jumptable(o):     # jmp [table + idx*4]
        if o.type==X86_OP_MEM and o.mem.index and o.mem.scale==4 and o.mem.disp in ctx.jumptables:
            return lf._r32(o.mem.index), ctx.jumptables[o.mem.disp]
        return None

    # ---- control flow ----
    if m == "ret":
        extra = ops[0].imm if ops else 0
        return [f"c->esp += {4+extra}u; return;"]
    if m == "jmp":
        o = ops[0]
        if o.type == X86_OP_IMM:
            if ctx.in_func(o.imm): return [f"goto L_{o.imm:08x};"]
            if ctx.is_start(o.imm): return [f"sub_{o.imm:08x}(c); return;"]   # tail call
        jt = jumptable(o)
        if jt:
            idxreg, targets = jt
            lines = [f"switch ({idxreg}) {{"]
            for k, t in enumerate(targets): lines.append(f"    case {k}: goto L_{t:08x};")
            lines += ["    default: break;", "}", f"dispatch_indirect(c, {lf.rd(o)}); return;"]
            return lines
        imp = import_name(o)
        if imp: return [f'hle_call(c, "{imp}"); return;']   # thunk tail-jump to import
        return [f"dispatch_indirect(c, {lf.rd(o)}); return;"]
    if m == "call":
        o = ops[0]
        if o.type == X86_OP_IMM and (ctx.is_start(o.imm) or ctx.in_func(o.imm)):
            return [f"PUSH32(c, 0x{nxt:x}u); sub_{o.imm:08x}(c);"]
        imp = import_name(o)
        if imp: return [f'PUSH32(c, 0x{nxt:x}u); hle_call(c, "{imp}");']
        return [f"{{ uint32_t _t={lf.rd(o)}; PUSH32(c, 0x{nxt:x}u); dispatch_indirect(c, _t); }}"]
    if m[0]=="j" and m!="jmp" and m[1:] in COND:
        o = ops[0]
        if o.type==X86_OP_IMM and ctx.in_func(o.imm): return [f"if ({COND[m[1:]]}) goto L_{o.imm:08x};"]
        raise Unsupported(f"{m} out of function")
    if m == "jecxz":
        o = ops[0]
        if o.type==X86_OP_IMM and ctx.in_func(o.imm): return [f"if (c->ecx==0) goto L_{o.imm:08x};"]
        raise Unsupported("jecxz")
    if m in ("loop","loope","loopz","loopne","loopnz"):
        o = ops[0]
        if not (o.type==X86_OP_IMM and ctx.in_func(o.imm)): raise Unsupported(m)
        extra = {"loope":"&& c->zf","loopz":"&& c->zf","loopne":"&& !c->zf","loopnz":"&& !c->zf"}.get(m,"")
        return [f"if (--c->ecx != 0 {extra}) goto L_{o.imm:08x};"]

    # ---- data movement ----
    if m in ("nop","endbr32","endbr64","hint_nop"): return ["/* nop */"]
    if m == "mov":   return [lf.wr(ops[0], lf.rd(ops[1]))]
    if m == "movzx": return [lf.wr(ops[0], lf.rd(ops[1]))]
    if m == "movsx":
        ws = lf.width(ops[1]); cast = {1:"int8_t",2:"int16_t"}.get(ws)
        if not cast: raise Unsupported("movsx width")
        return [lf.wr(ops[0], f"(uint32_t)(int32_t)({cast})({lf.rd(ops[1])})")]
    if m == "lea":   return [lf.wr(ops[0], f"(uint32_t)({lf.ea(ops[1])})")]
    if m == "push":  return [f"PUSH32(c, {lf.rd(ops[0])});"]
    if m == "pop":   return [lf.wr(ops[0], "POP32(c)")]
    if m == "xchg":
        return [f"{{ uint32_t _t={lf.rd(ops[0])}; {lf.wr(ops[0], lf.rd(ops[1]))} {lf.wr(ops[1],'_t')} }}"]

    # ---- integer alu (flag-dead instructions skip flag computation) ----
    binflag = {"add":"do_add","sub":"do_sub","adc":"do_adc","sbb":"do_sbb"}
    if m in binflag:
        if dead:
            e = {"add":f"({lf.rd(ops[0])}) + ({lf.rd(ops[1])})",
                 "sub":f"({lf.rd(ops[0])}) - ({lf.rd(ops[1])})",
                 "adc":f"({lf.rd(ops[0])}) + ({lf.rd(ops[1])}) + c->cf",
                 "sbb":f"({lf.rd(ops[0])}) - ({lf.rd(ops[1])}) - c->cf"}[m]
            return [lf.wr(ops[0], e)]
        return [lf.wr(ops[0], f"{binflag[m]}(c, {lf.rd(ops[0])}, {lf.rd(ops[1])}, {W()})")]
    if m in ("and","or","xor"):
        cop = {"and":"&","or":"|","xor":"^"}[m]
        if dead: return [lf.wr(ops[0], f"({lf.rd(ops[0])}) {cop} ({lf.rd(ops[1])})")]
        return [lf.wr(ops[0], f"do_logic(c, ({lf.rd(ops[0])}) {cop} ({lf.rd(ops[1])}), {W()})")]
    if m == "cmp":  return ["/* cmp elided: flags dead */"] if dead else [f"do_sub(c, {lf.rd(ops[0])}, {lf.rd(ops[1])}, {W()});"]
    if m == "test": return ["/* test elided: flags dead */"] if dead else [f"do_logic(c, ({lf.rd(ops[0])}) & ({lf.rd(ops[1])}), {W()});"]
    if m == "inc":  return [lf.wr(ops[0], f"({lf.rd(ops[0])}) + 1u")] if dead else [lf.wr(ops[0], f"do_inc(c, {lf.rd(ops[0])}, {W()})")]
    if m == "dec":  return [lf.wr(ops[0], f"({lf.rd(ops[0])}) - 1u")] if dead else [lf.wr(ops[0], f"do_dec(c, {lf.rd(ops[0])}, {W()})")]
    if m == "neg":  return [lf.wr(ops[0], f"0u - ({lf.rd(ops[0])})")] if dead else [lf.wr(ops[0], f"do_neg(c, {lf.rd(ops[0])}, {W()})")]
    if m == "not":  return [lf.wr(ops[0], f"(~({lf.rd(ops[0])}))")]
    sh = {"shl":"do_shl","sal":"do_shl","shr":"do_shr","sar":"do_sar","rol":"do_rol","ror":"do_ror"}
    if m in sh:
        cnt = lf.rd(ops[1]) if len(ops)>1 else "1"
        return [lf.wr(ops[0], f"{sh[m]}(c, {lf.rd(ops[0])}, {cnt}, {W()})")]
    if m in ("shld","shrd"):
        helper = "do_shld" if m=="shld" else "do_shrd"
        return [lf.wr(ops[0], f"{helper}(c, {lf.rd(ops[0])}, {lf.rd(ops[1])}, {lf.rd(ops[2])}, {W()})")]
    if m == "mul":  return [f"do_mul(c, {lf.rd(ops[0])}, {W()});"]
    if m == "div":  return [f"do_div(c, {lf.rd(ops[0])}, {W()});"]
    if m == "idiv": return [f"do_idiv(c, {lf.rd(ops[0])}, {W()});"]
    if m == "imul":
        if len(ops)==1: return [f"do_imul1(c, {lf.rd(ops[0])}, {W()});"]
        if len(ops)==2: return [lf.wr(ops[0], f"do_imul(c, {lf.rd(ops[0])}, {lf.rd(ops[1])}, {W()})")]
        return [lf.wr(ops[0], f"do_imul(c, {lf.rd(ops[1])}, {lf.rd(ops[2])}, {W()})")]
    if m.startswith("set") and m[3:] in COND: return [lf.wr(ops[0], f"({COND[m[3:]]}) ? 1u : 0u")]
    if m.startswith("cmov") and m[4:] in COND:
        return [f"if ({COND[m[4:]]}) {{ {lf.wr(ops[0], lf.rd(ops[1]))} }}"]
    if m == "cdq":  return ["c->edx = (uint32_t)((int32_t)c->eax >> 31);"]
    if m == "cwde": return ["c->eax = (uint32_t)(int32_t)(int16_t)(c->eax & 0xffffu);"]
    if m == "cbw":  return ["c->eax = (c->eax & 0xffff0000u) | ((uint32_t)(int16_t)(int8_t)(c->eax & 0xffu) & 0xffffu);"]
    if m == "cwd":  return ["c->edx = (c->edx & 0xffff0000u) | ((c->eax & 0x8000u) ? 0xffffu : 0u);"]
    if m == "leave":return ["c->esp = c->ebp; c->ebp = POP32(c);"]

    # ---- x87 FPU (stack of doubles) ----
    if m in ("fld","fild"):
        o = ops[0]
        if o.type == X86_OP_MEM:
            w = o.size or 8
            if m == "fild": src = f"(double)(int{w*8}_t)MR{w*8}(c,{lf.ea(o)})"
            else:           src = lf.fmem_r(o, w==8)
        else: src = lf.st_idx(o)
        return [f"FPUSH(c, {src});"]
    if m == "fldz": return ["FPUSH(c, 0.0);"]
    if m == "fld1": return ["FPUSH(c, 1.0);"]
    if m in ("fst","fstp"):
        o = ops[0]
        if o.type == X86_OP_MEM:
            w = o.size or 8
            if w in (4,8): store = lf.fmem_w(o, w==8, "ST(0)")
            else:          store = f"MW{w*8}(c,{lf.ea(o)}, (int{w*8}_t)llround(ST(0)));"  # fist to int
        else: store = f"{lf.st_idx(o)} = ST(0);"
        return [store] + (["FPOP(c);"] if m == "fstp" else [])
    if m in ("fistp","fist"):
        o = ops[0]; w = o.size or 4
        out = [f"MW{w*8}(c,{lf.ea(o)}, (int{w*8}_t)llround(ST(0)));"]
        return out + (["FPOP(c);"] if m == "fistp" else [])
    fbin = {"fadd":"+","fsub":"-","fmul":"*","fdiv":"/"}
    if m in fbin:
        op = fbin[m]
        if ops and ops[0].type == X86_OP_MEM:
            return [f"ST(0) = ST(0) {op} {lf.fmem_r(ops[0], (ops[0].size or 4)==8)};"]
        if len(ops) == 2:  # fadd st(i), st  /  fadd st, st(i)
            return [f"{lf.st_idx(ops[0])} = {lf.st_idx(ops[0])} {op} {lf.st_idx(ops[1])};"]
        return [f"ST(0) = ST(0) {op} ST(1);"]
    fbinp = {"faddp":"+","fsubp":"-","fmulp":"*","fdivp":"/"}
    if m in fbinp:
        op = fbinp[m]
        i = lf.sti(ops[0].reg) if ops else 1
        return [f"ST({i}) = ST({i}) {op} ST(0);", "FPOP(c);"]
    if m == "fxch":
        i = lf.sti(ops[0].reg) if ops else 1
        return [f"{{ double _t=ST(0); ST(0)=ST({i}); ST({i})=_t; }}"]
    if m == "fchs":  return ["ST(0) = -ST(0);"]
    if m == "fabs":  return ["ST(0) = (ST(0)<0?-ST(0):ST(0));"]
    if m == "fsqrt": return ["ST(0) = sqrt(ST(0));"]
    if m in ("fcomi","fcomip","fucomi","fucomip"):
        i = lf.sti(ops[-1].reg) if ops else 1
        out = [f"fcompare(c, ST(0), ST({i}));"]
        if m.endswith("ip"): out.append("FPOP(c);")
        return out

    # ---- SSE scalar ----
    if m in ("movss","movsd") and has_xmm:       # (string movsd has no xmm operand)
        dbl = m == "movsd"; a, b = ops[0], ops[1]
        if a.type == X86_OP_REG and b.type == X86_OP_REG:
            dst = lf.xmm_lo_d(a) if dbl else lf.xmm_lo_f(a)
            return [f"{dst} = {lf.xmm_lo_d(b) if dbl else lf.xmm_lo_f(b)};"]
        if a.type == X86_OP_REG:   # load from mem
            return [f"{(lf.xmm_lo_d(a) if dbl else lf.xmm_lo_f(a))} = {lf.fmem_r(b, dbl)};"]
        return [lf.fmem_w(a, dbl, (lf.xmm_lo_d(b) if dbl else lf.xmm_lo_f(b)))]  # store to mem
    sseb = {"addss":("+",0),"subss":("-",0),"mulss":("*",0),"divss":("/",0),
            "addsd":("+",1),"subsd":("-",1),"mulsd":("*",1),"divsd":("/",1)}
    if m in sseb:
        op, dbl = sseb[m]; a, b = ops[0], ops[1]
        lhs = lf.xmm_lo_d(a) if dbl else lf.xmm_lo_f(a)
        rhs = (lf.xmm_lo_d(b) if dbl else lf.xmm_lo_f(b)) if b.type==X86_OP_REG else lf.fmem_r(b, dbl)
        return [f"{lhs} = {lhs} {op} {rhs};"]
    if m in ("sqrtss","sqrtsd"):
        dbl = m=="sqrtsd"; a,b = ops[0],ops[1]
        rhs = (lf.xmm_lo_d(b) if dbl else lf.xmm_lo_f(b)) if b.type==X86_OP_REG else lf.fmem_r(b,dbl)
        lhs = lf.xmm_lo_d(a) if dbl else lf.xmm_lo_f(a)
        return [f"{lhs} = {'sqrt' if dbl else 'sqrtf'}({rhs});"]
    if m in ("cvtsi2ss","cvtsi2sd"):
        dbl = m=="cvtsi2sd"; a,b = ops[0],ops[1]
        src = lf.rd(b) if b.type!=X86_OP_MEM else f"MR32(c,{lf.ea(b)})"
        lhs = lf.xmm_lo_d(a) if dbl else lf.xmm_lo_f(a)
        return [f"{lhs} = ({'double' if dbl else 'float'})(int32_t)({src});"]
    if m in ("cvttss2si","cvtss2si","cvttsd2si","cvtsd2si"):
        dbl = "sd" in m; b = ops[1]
        src = (lf.xmm_lo_d(b) if dbl else lf.xmm_lo_f(b)) if b.type==X86_OP_REG else lf.fmem_r(b,dbl)
        conv = f"(int32_t)({src})" if m.startswith("cvtt") else f"(int32_t)llround({src})"
        return [lf.wr(ops[0], conv)]
    if m in ("comiss","comisd","ucomiss","ucomisd"):
        dbl = m.endswith("sd"); a,b = ops[0],ops[1]
        lhs = lf.xmm_lo_d(a) if dbl else lf.xmm_lo_f(a)
        rhs = (lf.xmm_lo_d(b) if dbl else lf.xmm_lo_f(b)) if b.type==X86_OP_REG else lf.fmem_r(b,dbl)
        return [f"fcompare(c, {lhs}, {rhs});"]
    # ---- 128-bit moves ----
    if m in ("movaps","movups","movapd","movupd","movdqa","movdqu"):
        a, b = ops[0], ops[1]
        if a.type==X86_OP_REG and b.type==X86_OP_REG:
            return [f"c->xmm[{lf.xmmi(a.reg)}] = c->xmm[{lf.xmmi(b.reg)}];"]
        if a.type==X86_OP_REG:
            n = lf.xmmi(a.reg); ea = lf.ea(b)
            return [f"c->xmm[{n}].u64[0]=MR64(c,{ea}); c->xmm[{n}].u64[1]=MR64(c,({ea})+8);"]
        n = lf.xmmi(b.reg); ea = lf.ea(a)
        return [f"MW64(c,{ea},c->xmm[{n}].u64[0]); MW64(c,({ea})+8,c->xmm[{n}].u64[1]);"]

    # ---- packed arithmetic / bitwise (reg,reg) ----
    ssep = {"addps":("f",4,"+"),"subps":("f",4,"-"),"mulps":("f",4,"*"),"divps":("f",4,"/"),
            "addpd":("d",2,"+"),"subpd":("d",2,"-"),"mulpd":("d",2,"*"),"divpd":("d",2,"/"),
            "paddb":("u8",16,"+"),"psubb":("u8",16,"-"),"paddw":("u16",8,"+"),"psubw":("u16",8,"-"),
            "paddd":("u32",4,"+"),"psubd":("u32",4,"-"),"paddq":("u64",2,"+"),"psubq":("u64",2,"-"),
            "pand":("u64",2,"&"),"por":("u64",2,"|"),"pxor":("u64",2,"^"),
            "andps":("u64",2,"&"),"andpd":("u64",2,"&"),"orps":("u64",2,"|"),"orpd":("u64",2,"|"),
            "xorps":("u64",2,"^"),"xorpd":("u64",2,"^")}
    if m in ssep:
        lane, n, op = ssep[m]; a, b = ops[0], ops[1]
        da = lf.xmmi(a.reg)
        esz = {"f":4,"i32":4,"u32":4,"d":8,"u64":8,"u16":2,"u8":1}[lane]
        fmac = {"f":"MRF32","d":"MRF64"}.get(lane)
        if b.type == X86_OP_REG:
            db = lf.xmmi(b.reg); rhs = lambda i: f"c->xmm[{db}].{lane}[{i}]"
        else:                                           # packed op with a memory source
            ea = lf.ea(b)
            rhs = (lambda i: f"{fmac}(c, ({ea}) + {i*esz})") if fmac \
                  else (lambda i: f"MR{esz*8}(c, ({ea}) + {i*esz})")
        return [f"c->xmm[{da}].{lane}[{i}] = c->xmm[{da}].{lane}[{i}] {op} {rhs(i)};" for i in range(n)]

    # ---- string ops (Capstone folds a rep/repe/repne prefix into the mnemonic) ----
    sbase, srep = m, False
    for _pfx in ("rep ", "repe ", "repz ", "repne ", "repnz "):
        if m.startswith(_pfx): srep = True; sbase = m[len(_pfx):]; break
    if sbase in ("movsb","movsw","movsd","stosb","stosw","stosd","lodsb","lodsw","lodsd"):
        sz = {"b":1,"w":2,"d":4}[sbase[-1]]
        d = f"(c->df ? -{sz} : {sz})"
        if sbase.startswith("movs"):
            body = f"MW{sz*8}(c, c->edi, MR{sz*8}(c, c->esi)); c->esi += {d}; c->edi += {d};"
        elif sbase.startswith("stos"):
            acc = {1:"(c->eax & 0xffu)",2:"(c->eax & 0xffffu)",4:"c->eax"}[sz]
            body = f"MW{sz*8}(c, c->edi, {acc}); c->edi += {d};"
        else:  # lods -> al/ax/eax
            body = {4:"c->eax = MR32(c, c->esi);",
                    2:"c->eax = (c->eax & 0xffff0000u) | (MR16(c, c->esi) & 0xffffu);",
                    1:"c->eax = (c->eax & 0xffffff00u) | (MR8(c, c->esi) & 0xffu);"}[sz] + f" c->esi += {d};"
        return [f"while (c->ecx) {{ {body} c->ecx--; }}"] if srep else [body]

    raise Unsupported(m)

# ----------------------------------------------------------------------------
def _disasm(md, code, base):
    return list(md.disasm(code, base))

def lift_program(code, base, entry, extra_starts=(), show_disasm=False, flagopt=True,
                 import_map=None, jumptables=None):
    import_map = import_map or {}; jumptables = jumptables or {}
    md = Cs(CS_ARCH_X86, CS_MODE_32); md.detail = True
    lf = Lifter(md)
    insns = _disasm(md, code, base)
    end = base + len(code)
    call_targets = {o.imm for i in insns if i.mnemonic=="call"
                    for o in [i.operands[0]] if o.type==X86_OP_IMM and base <= o.imm < end}
    starts = sorted({base+entry} | set(extra_starts) | call_targets)
    start_set = set(starts)

    if show_disasm:
        print("; --- disassembly ---")
        for i in insns: print(f";  {i.address:08x}  {i.bytes.hex():<14} {i.mnemonic} {i.op_str}")
        print()

    out = ['#include "cpu.h"', '']
    for s in starts: out.append(f"void sub_{s:08x}(CPU *c);")
    out.append('')
    for idx, s in enumerate(starts):
        fe = starts[idx+1] if idx+1 < len(starts) else end
        ctx = Ctx(s, fe, start_set, imports=import_map, jumptables=jumptables)
        func = [i for i in insns if s <= i.address < fe]
        if flagopt: ctx.dead = flag_liveness(func, ctx)
        labels = {s}
        for i in func:
            if is_branch(i.mnemonic) and i.operands and i.operands[0].type==X86_OP_IMM:
                if ctx.in_func(i.operands[0].imm): labels.add(i.operands[0].imm)
        for _tbl, _targets in jumptables.items():            # switch case targets
            for _t in _targets:
                if s <= _t < fe: labels.add(_t)
        out += [f"void sub_{s:08x}(CPU *c)", "{", f"    goto L_{s:08x};"]
        for i in func:
            if i.address in labels: out.append(f"L_{i.address:08x}:;")
            out.append(f"    /* {i.address:08x}  {i.mnemonic} {i.op_str} */")
            try:
                for ln in lift_insn(lf, i, ctx): out.append("    " + ln)
            except Unsupported as e:
                out.append(f'    unsupported_insn(c, 0x{i.address:x}u, "{e}");')
        out += ["}", ""]
    return "\n".join(out), [f"sub_{s:08x}" for s in starts], starts

def lift(code, base, entry, show_disasm=False):
    src, fns, starts = lift_program(code, base, entry, show_disasm=show_disasm)
    return src, f"sub_{base+entry:08x}"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--bin"); ap.add_argument("--base", default="0x401000")
    ap.add_argument("--entry", default="0"); ap.add_argument("--disasm", action="store_true")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    if a.demo: code, base, entry = DEMO, DEMO_BASE, 0
    elif a.bin: code, base, entry = open(a.bin,"rb").read(), int(a.base,0), int(a.entry,0)
    else: sys.exit("give --demo or --bin FILE")
    src, fn = lift(code, base, entry, show_disasm=a.disasm)
    if a.out: open(a.out,"w").write(src); print(f"wrote {a.out}  (entry {fn})")
    else: print(src)
    if a.demo: print("\n/* expected: %s then c->eax == 55 */" % fn)

if __name__ == "__main__":
    main()
