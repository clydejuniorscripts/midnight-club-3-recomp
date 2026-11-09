#!/usr/bin/env python3
"""
selftest.py — prove the lifter by ASSEMBLING -> LIFTING -> COMPILING -> RUNNING.

For each case: Keystone assembles x86-32 asm, x86lift lifts it to C, a C compiler
builds it with a harness, we run it and check final register/flag values. This is
the miniature of the "differential test" every serious recompiler needs.

Requires: keystone-engine, a C compiler. Point the compiler via env RECOMP_CC
(e.g. RECOMP_CC="python -m ziglang cc"); otherwise it tries cc/clang/gcc.

Run:  python tools/selftest.py
"""
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RUNTIME = ROOT / "runtime"
sys.path.insert(0, str(HERE))
import x86lift

try:
    from keystone import Ks, KS_ARCH_X86, KS_MODE_32
except ModuleNotFoundError:
    sys.exit("needs keystone:  python -m pip install keystone-engine")

BASE = 0x00401000

# (name, asm, {reg/flag: expected})
CASES = [
 ("sum_loop_demo", "mov eax,0; mov ecx,1; L: add eax,ecx; inc ecx; cmp ecx,10; jle L; ret",
                   {"eax":55}),
 # carry materialized with setc so it's a live, observable result (not a dead internal flag)
 ("add8_carry",    "mov eax,0; mov al,0xff; add al,2; setc bl; ret", {"eax":0x01, "ebx":1}),
 ("movzx_movsx",   "mov eax,0x80; movzx ebx,al; movsx ecx,al; ret",
                   {"ebx":0x80, "ecx":0xffffff80}),
 ("high_byte",     "mov eax,0; mov ah,0x12; mov al,0x34; ret", {"eax":0x1234}),
 ("shl",           "mov eax,1; shl eax,4; ret", {"eax":0x10}),
 ("sar_signed",    "mov eax,0x80000000; sar eax,4; ret", {"eax":0xf8000000}),
 ("shr",           "mov eax,0x80000000; shr eax,4; ret", {"eax":0x08000000}),
 ("imul3_signed",  "mov eax,0xfffffffb; imul eax,eax,3; ret", {"eax":0xfffffff1}),
 ("mul_u32",       "mov eax,0x10000; mov ebx,0x10000; mul ebx; ret", {"eax":0, "edx":1}),
 ("div_u32",       "mov edx,0; mov eax,100; mov ebx,7; div ebx; ret", {"eax":14, "edx":2}),
 ("idiv_s64",      "mov edx,0xffffffff; mov eax,0xffffff9c; mov ebx,7; idiv ebx; ret",
                   {"eax":0xfffffff2, "edx":0xfffffffe}),
 ("setl",          "mov eax,5; cmp eax,10; setl bl; ret", {"ebx":1}),
 ("cmovl",         "mov eax,1; mov ebx,2; cmp eax,ebx; cmovl eax,ebx; ret", {"eax":2}),
 ("lea_scaled",    "mov eax,4; mov ebx,0x1000; lea ecx,[ebx+eax*2+8]; ret", {"ecx":0x1010}),
 ("xchg",          "mov eax,1; mov ebx,2; xchg eax,ebx; ret", {"eax":2, "ebx":1}),
 ("push_pop",      "mov eax,0x1234; push eax; pop ebx; ret", {"ebx":0x1234}),
 ("adc_chain",     "mov eax,0xffffffff; add eax,1; mov ebx,0; adc ebx,0; ret", {"eax":0, "ebx":1}),
 ("loop",          "mov eax,0; mov ecx,5; L: add eax,ecx; loop L; ret", {"eax":15}),
 ("neg_not",       "mov eax,5; neg eax; mov ebx,0x0f; not ebx; ret",
                   {"eax":0xfffffffb, "ebx":0xfffffff0}),
 # multi-function discovery + balanced call/ret (iterative factorial of 5 = 120)
 ("call_fact",     "mov ecx,5; call f; ret; f: mov eax,1; l: cmp ecx,1; jle d;"
                   " imul eax,ecx; dec ecx; jmp l; d: ret", {"eax":120}),
 # x87 FPU
 ("x87_addp",      "mov dword ptr [0x100],7; mov dword ptr [0x104],6;"
                   " fild dword ptr [0x100]; fild dword ptr [0x104]; faddp;"
                   " fistp dword ptr [0x108]; mov eax,[0x108]; ret", {"eax":13}),
 ("x87_sqrt",      "mov dword ptr [0x100],25; fild dword ptr [0x100]; fsqrt;"
                   " fistp dword ptr [0x104]; mov eax,[0x104]; ret", {"eax":5}),
 # SSE scalar
 ("sse_mulss",     "mov dword ptr [0x100],3; mov dword ptr [0x104],4;"
                   " cvtsi2ss xmm0,dword ptr [0x100]; cvtsi2ss xmm1,dword ptr [0x104];"
                   " mulss xmm0,xmm1; cvttss2si eax,xmm0; ret", {"eax":12}),
 ("sse_addsd",     "mov dword ptr [0x100],10; cvtsi2sd xmm0,dword ptr [0x100];"
                   " movsd xmm1,xmm0; addsd xmm0,xmm1; cvttsd2si eax,xmm0; ret", {"eax":20}),
 # rep string ops: fill 4 dwords with 0xAA, copy them, read one back
 ("rep_string",    "mov edi,0x200; mov eax,0xAA; mov ecx,4; rep stosd;"
                   " mov esi,0x200; mov edi,0x300; mov ecx,16; rep movsb;"
                   " mov eax,[0x30c]; ret", {"eax":0xAA}),
 # packed SSE float: [1,2,3,4]+[10,10,10,10] -> lane0=11
 ("packed_addps",  "mov dword ptr [0x100],0x3f800000; mov dword ptr [0x104],0x40000000;"
                   " mov dword ptr [0x108],0x40400000; mov dword ptr [0x10c],0x40800000;"
                   " mov dword ptr [0x110],0x41200000; mov dword ptr [0x114],0x41200000;"
                   " mov dword ptr [0x118],0x41200000; mov dword ptr [0x11c],0x41200000;"
                   " movups xmm0,[0x100]; movups xmm1,[0x110]; addps xmm0,xmm1;"
                   " movups [0x120],xmm0; cvttss2si eax,xmm0; ret", {"eax":11}),
 # packed integers: [5,6,7,8]+[10,10,10,10] -> lane1=16
 ("packed_paddd",  "mov dword ptr [0x100],5; mov dword ptr [0x104],6;"
                   " mov dword ptr [0x108],7; mov dword ptr [0x10c],8;"
                   " mov dword ptr [0x110],10; mov dword ptr [0x114],10;"
                   " mov dword ptr [0x118],10; mov dword ptr [0x11c],10;"
                   " movdqu xmm0,[0x100]; movdqu xmm1,[0x110]; paddd xmm0,xmm1;"
                   " movdqu [0x120],xmm0; mov eax,[0x124]; ret", {"eax":16}),
 # packed SSE with a MEMORY source operand (addps xmm, [mem])
 ("sse_mem_addps", "mov dword ptr [0x100],0x3f800000; mov dword ptr [0x104],0x40000000;"
                   " mov dword ptr [0x108],0x40400000; mov dword ptr [0x10c],0x40800000;"
                   " mov dword ptr [0x110],0x41200000; mov dword ptr [0x114],0x41200000;"
                   " mov dword ptr [0x118],0x41200000; mov dword ptr [0x11c],0x41200000;"
                   " movups xmm0,[0x100]; addps xmm0,xmmword ptr [0x110];"
                   " cvttss2si eax,xmm0; ret", {"eax":11}),
]

FLAGS = {"cf","zf","sf","of","pf","af"}

def cc_cmd():
    env = os.environ.get("RECOMP_CC")
    if env: return env.split()
    for c in ("cc","clang","gcc"):
        if shutil.which(c): return [c]
    sys.exit("no C compiler; set RECOMP_CC (e.g. 'python -m ziglang cc')")

def checks_for(expect):
    out = []
    for k, v in expect.items():
        out.append(f'      if((unsigned)(c.{k}) != (unsigned)0x{v & 0xffffffff:x}u)'
                   f'{{ ok=0; printf("      {k} = 0x%x want 0x%x\\n",'
                   f'(unsigned)(c.{k}),(unsigned)0x{v & 0xffffffff:x}u); }}')
    return "\n".join(out)

def combined_harness(cases):
    # cases: list of (name, fn, expect)
    decls = "\n".join(f"void {fn}(CPU*c);" for _, fn, _ in cases)
    blocks = []
    for name, fn, expect in cases:
        blocks.append(
            "    { CPU c; memset(&c,0,sizeof c); c.mem=MEM; c.esp=0x8000;\n"
            f"      {fn}(&c);\n      int ok=1;\n{checks_for(expect)}\n"
            f'      total++; if(ok){{pass++; printf("pass  {name}\\n");}}'
            f' else {{fail++; printf("FAIL  {name}\\n");}} }}')
    return ("#include \"cpu.h\"\n#include <string.h>\n#include <stdio.h>\n"
            f"{decls}\nstatic uint8_t MEM[1<<16];\n"
            "int main(void){ int total=0,pass=0,fail=0;\n"
            + "\n".join(blocks)
            + '\n    printf("\\n%d/%d passed\\n", pass, total); return fail?1:0; }\n')

def main():
    ks = Ks(KS_ARCH_X86, KS_MODE_32)
    cc = cc_cmd()
    work = Path(tempfile.mkdtemp(prefix="x86lift_selftest_"))
    srcs, cases = [], []
    for i, (name, asm, expect) in enumerate(CASES):
        base = BASE + i * 0x10000                    # distinct base => unique fn name
        enc, _ = ks.asm(asm, base)
        csrc, fn = x86lift.lift(bytes(enc), base, 0)
        p = work / f"sub_{i}.c"; p.write_text(csrc); srcs.append(p)
        cases.append((name, fn, expect))
    (work / "main.c").write_text(combined_harness(cases))
    exe = work / "all.exe"
    build = cc + ["-I", str(RUNTIME), "-O1", str(work/"main.c")] \
            + [str(s) for s in srcs] + [str(RUNTIME/"stubs.c"), "-o", str(exe)]
    cp = subprocess.run(build, capture_output=True, text=True)
    if cp.returncode != 0:
        print("compile failed:\n" + cp.stderr.strip()[:1500]); sys.exit(1)
    # one execution (retry if Windows App Control transiently blocks a fresh exe)
    rp = None
    for _ in range(5):
        try:
            rp = subprocess.run([str(exe)], capture_output=True, text=True)
            break
        except OSError as e:
            if getattr(e, "winerror", None) == 4551:
                time.sleep(0.6); continue
            raise
    if rp is None:
        print("could not run compiled test (blocked by Windows App Control)."); sys.exit(2)
    print(rp.stdout.strip() or rp.stderr.strip())
    shutil.rmtree(work, ignore_errors=True)
    sys.exit(rp.returncode)

if __name__ == "__main__":
    main()
