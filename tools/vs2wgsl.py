#!/usr/bin/env python3
"""
vs2wgsl.py — translate a Direct3D 8/Xbox vertex shader (vs.1.1 assembly) to WGSL.

This is the vertex half of the shader-recompiler the graphics layer needs (the
analogue of what XenonRecomp's shader sibling does for the 360). vs.1.1 is a
small, regular assembly ISA, so the translation is a clean per-instruction
lowering, same spirit as the CPU lifter:

  registers  v[n] inputs, r[n] temps, c[n] constants, oPos/oD[n]/oT[n] outputs
  covered    mov add sub mul mad dp3 dp4 rcp rsq min max frc, def, dcl_*
  model      every register is a vec4f; write masks and source swizzles handled

The output is a `@vertex fn main` that transforms VSIn -> VSOut, with constants
in a uniform `array<vec4f,96>` (binding 0) — upload the same c[] the game set.

Usage:  python tools/vs2wgsl.py shader.vs -o shader.wgsl
"""
import argparse, re, sys

OUT_LOC = {"oD": 0, "oT": 10}       # base @location for color / texcoord outputs

def parse_operand(tok):
    neg = tok.startswith("-")
    if neg: tok = tok[1:]
    swiz = None
    if "." in tok:
        tok, swiz = tok.split(".", 1)
    m = re.match(r"(oPos|oFog|oPts|oD|oT|v|r|c|a)(\d*)", tok)
    if not m: raise ValueError(f"bad operand: {tok}")
    return {"t": m.group(1), "i": int(m.group(2)) if m.group(2) else 0, "sw": swiz, "neg": neg}

def pad_swizzle(sw):
    if sw is None: return None
    if len(sw) == 1: return sw * 4
    if len(sw) < 4:  return sw + sw[-1] * (4 - len(sw))
    return sw[:4]

class Translator:
    def __init__(self):
        self.inputs, self.temps, self.outputs, self.defs = set(), set(), {}, {}
    def base(self, op):
        t, i = op["t"], op["i"]
        if t == "v": self.inputs.add(i); return f"v{i}"
        if t == "r": self.temps.add(i); return f"r{i}"
        if t == "c": return self.defs[i] if i in self.defs else f"C[{i}]"
        if t == "oPos": self.outputs.setdefault("oPos", None); return "oPos"
        if t in ("oD", "oT"): key = f"{t}{i}"; self.outputs.setdefault(key, (t, i)); return key
        raise ValueError(f"unsupported reg {t}")
    def src(self, op):
        e = self.base(op); sw = pad_swizzle(op["sw"])
        if sw: e = f"{e}.{sw}"
        return f"(-({e}))" if op["neg"] else e
    def dst(self, op):
        return self.base(op), (op["sw"] or "xyzw")
    def write(self, dstop, vec_expr):
        name, mask = self.dst(dstop)
        if mask == "xyzw":
            return [f"  {name} = {vec_expr};"]
        tmp = "_t"
        out = [f"  {{ let {tmp} = {vec_expr};"]
        for c in mask: out.append(f"    {name}.{c} = {tmp}.{c};")
        out.append("  }")
        return out

    def insn(self, mn, ops):
        d = ops[0]; s = [self.src(o) for o in ops[1:]]
        if   mn == "mov": rhs = s[0]
        elif mn == "add": rhs = f"({s[0]} + {s[1]})"
        elif mn == "sub": rhs = f"({s[0]} - {s[1]})"
        elif mn == "mul": rhs = f"({s[0]} * {s[1]})"
        elif mn == "mad": rhs = f"({s[0]} * {s[1]} + {s[2]})"
        elif mn == "min": rhs = f"min({s[0]}, {s[1]})"
        elif mn == "max": rhs = f"max({s[0]}, {s[1]})"
        elif mn == "frc": rhs = f"fract({s[0]})"
        elif mn == "dp3": rhs = f"vec4f(dot(({s[0]}).xyz, ({s[1]}).xyz))"
        elif mn == "dp4": rhs = f"vec4f(dot({s[0]}, {s[1]}))"
        elif mn == "rcp": rhs = f"vec4f(1.0 / ({s[0]}).x)"
        elif mn == "rsq": rhs = f"vec4f(inverseSqrt(({s[0]}).x))"
        else: raise ValueError(f"unsupported instruction: {mn}")
        return self.write(d, rhs)

    def translate(self, text):
        body = []
        for raw in text.splitlines():
            line = raw.split(";")[0].strip()
            if not line or line.startswith("vs."): continue
            parts = re.split(r"[ ,]+", line)
            mn, args = parts[0], parts[1:]
            if mn.startswith("dcl_"):
                if args: self.inputs.add(parse_operand(args[0])["i"])
                continue
            if mn == "def":
                idx = int(args[0][1:]); vals = ", ".join(args[1:5])
                self.defs[idx] = f"def{idx}"; body.append(("def", idx, vals)); continue
            ops = [parse_operand(a) for a in args]
            body.append(("i", mn, ops))
        return self.emit(body)

    def emit(self, body):
        for b in body:                       # pre-scan: register all v/r/o before emitting structs
            if b[0] == "i":
                for op in b[2]: self.base(op)
        L = ['// generated from vs.1.1 by vs2wgsl.py']
        # input struct
        ins = sorted(self.inputs)
        L.append("struct VSIn {")
        for i in ins: L.append(f"  @location({i}) v{i}: vec4f,")
        L.append("};")
        # output struct (oPos is the clip position)
        outs = [k for k in self.outputs if k != "oPos"]
        L.append("struct VSOut {")
        L.append("  @builtin(position) oPos: vec4f,")
        for k in outs:
            t, i = self.outputs[k]; L.append(f"  @location({OUT_LOC[t] + i}) {k}: vec4f,")
        L.append("};")
        L.append("@group(0) @binding(0) var<uniform> C: array<vec4f, 96>;")
        # def constants
        for kind, idx, vals in [b for b in body if b[0] == "def"]:
            L.append(f"const def{idx} = vec4f({vals});")
        L.append("@vertex fn main(inp: VSIn) -> VSOut {")
        for i in ins: L.append(f"  var v{i} = inp.v{i};")
        for i in sorted(self.temps): L.append(f"  var r{i} = vec4f(0.0);")
        L.append("  var oPos = vec4f(0.0, 0.0, 0.0, 1.0);")
        for k in outs: L.append(f"  var {k} = vec4f(0.0);")
        for b in body:
            if b[0] != "i": continue
            L += self.insn(b[1], b[2])
        L.append("  var o: VSOut; o.oPos = oPos;")
        for k in outs: L.append(f"  o.{k} = {k};")
        L.append("  return o;")
        L.append("}")
        return "\n".join(L)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("vs"); ap.add_argument("-o", "--out")
    a = ap.parse_args()
    text = open(a.vs).read() if a.vs != "-" else sys.stdin.read()
    wgsl = Translator().translate(text)
    if a.out: open(a.out, "w").write(wgsl + "\n"); print(f"wrote {a.out}")
    else: print(wgsl)

if __name__ == "__main__":
    main()
