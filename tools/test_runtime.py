#!/usr/bin/env python3
"""
test_runtime.py — assemble -> lift -> compile -> RUN the two runtime features that
need more than a register check: the import/HLE layer and jump-table recovery.

Requires keystone, capstone, and a C compiler (env RECOMP_CC, e.g.
RECOMP_CC="python -m ziglang cc").  Run:  python tools/test_runtime.py
"""
import os, sys, subprocess, tempfile, shutil, time
from pathlib import Path
HERE = Path(__file__).resolve().parent; ROOT = HERE.parent; RUNTIME = ROOT / "runtime"
sys.path.insert(0, str(HERE)); import x86lift
try:
    from keystone import Ks, KS_ARCH_X86, KS_MODE_32
    from capstone import Cs, CS_ARCH_X86, CS_MODE_32
except ModuleNotFoundError:
    sys.exit("needs keystone-engine + capstone")

CC = os.environ.get("RECOMP_CC", "cc").split()
B = 0x00401000
ks = Ks(KS_ARCH_X86, KS_MODE_32)

def compile_run(d, name, lifted_c, harness_c, extra_srcs):
    (d / "sub.c").write_text(lifted_c)
    (d / "main.c").write_text(harness_c)
    exe = d / f"{name}.exe"
    build = CC + ["-I", str(RUNTIME), "-O1", str(d/"main.c"), str(d/"sub.c")] \
            + [str(RUNTIME/s) for s in extra_srcs] + ["-o", str(exe)]
    cp = subprocess.run(build, capture_output=True, text=True)
    if cp.returncode != 0:
        return f"FAIL {name} (compile)\n{cp.stderr.strip()[:800]}", False
    rp = None
    for _ in range(5):
        try: rp = subprocess.run([str(exe)], capture_output=True, text=True); break
        except OSError as e:
            if getattr(e, "winerror", None) == 4551: time.sleep(0.6); continue
            raise
    out = (rp.stdout + rp.stderr).strip()
    return out, (rp.returncode == 0 and "PASS" in rp.stdout)

def test_hle(d):
    # guest: add3(1,2,3) via an imported (DLL) function at IAT slot 0x3000
    enc, _ = ks.asm("push 3; push 2; push 1; call dword ptr [0x3000]; add esp,12; ret", B)
    src, _, _ = x86lift.lift_program(bytes(enc), B, 0, import_map={0x3000: "test!add3"})
    fn = f"sub_{B:08x}"
    harness = f'''#include "hle.h"
#include <string.h>
#include <stdio.h>
void {fn}(CPU*c);
static unsigned char MEM[1<<16];
static void add3(CPU*c){{ uint32_t a=hle_arg(c,1),b=hle_arg(c,2),d=hle_arg(c,3);
    hle_return(c, a+b+d, 3, 0); }}   /* cdecl */
int main(void){{ hle_register("test!add3", add3);
    CPU c; memset(&c,0,sizeof c); c.mem=MEM; c.esp=0x8000;
    PUSH32((&c),0xdeadu); {fn}(&c);
    printf("eax=%u %s\\n", c.eax, c.eax==6?"PASS":"FAIL"); return c.eax==6?0:1; }}'''
    return compile_run(d, "hle", src, harness, ["stubs.c", "hle.c"])

def test_jumptable(d):
    asm = ("cmp eax,3\n ja Ldefault\n jmp dword ptr [0x5000 + eax*4]\n"
           "Lc0: mov eax,100\n ret\n Lc1: mov eax,101\n ret\n"
           "Lc2: mov eax,102\n ret\n Lc3: mov eax,103\n ret\n"
           "Ldefault: mov eax,999\n ret")
    enc, _ = ks.asm(asm, B); code = bytes(enc)
    md = Cs(CS_ARCH_X86, CS_MODE_32)
    tgt = {}
    for ins in md.disasm(code, B):
        if ins.mnemonic == "mov" and ins.op_str.replace(" ", "").startswith("eax,"):
            v = int(ins.op_str.split(",")[1], 0)
            if v in (100, 101, 102, 103): tgt[v] = ins.address
    tlist = [tgt[100], tgt[101], tgt[102], tgt[103]]
    src, _, _ = x86lift.lift_program(code, B, 0, jumptables={0x5000: tlist})
    fn = f"sub_{B:08x}"
    harness = f'''#include "cpu.h"
#include <string.h>
#include <stdio.h>
void {fn}(CPU*c);
static unsigned char MEM[1<<16];
int main(void){{ CPU c; memset(&c,0,sizeof c); c.mem=MEM; c.esp=0x8000; c.eax=2;
    PUSH32((&c),0xdeadu); {fn}(&c);                 /* index 2 -> case returning 102 */
    printf("eax=%u %s\\n", c.eax, c.eax==102?"PASS":"FAIL"); return c.eax==102?0:1; }}'''
    return compile_run(d, "jumptable", src, harness, ["stubs.c"])

def test_interp(d):
    # SMC: a thunk written into guest RAM at run time, executed by the interpreter.
    # thunk @0x1000: eax=0; ecx=1; L: add eax,ecx; inc ecx; cmp ecx,6; jl L; ret  -> 15
    enc, _ = ks.asm("mov eax,0; mov ecx,1; L: add eax,ecx; inc ecx; cmp ecx,6; jl L; ret", 0x1000)
    thunk = ",".join(str(b) for b in bytes(enc))
    harness = f'''#include "interp.h"
#include <string.h>
#include <stdio.h>
static unsigned char MEM[1<<16];
int main(void){{ CPU c; memset(&c,0,sizeof c); c.mem=MEM; c.esp=0x8000;
    unsigned char code[]={{{thunk}}}; memcpy(MEM+0x1000, code, sizeof code);
    PUSH32((&c),0xdeadu); interp_run(&c, 0x1000);
    printf("eax=%u %s\\n", c.eax, c.eax==15?"PASS":"FAIL"); return c.eax==15?0:1; }}'''
    return compile_run(d, "interp", "/* no lifted code */\n", harness, ["stubs.c", "interp.c"])

def test_win32_heap(d):
    # GetProcessHeap(); p=HeapAlloc(h,0,64); *p=0x12345678; read back
    asm = ("call dword ptr [0x3000]\n push 64\n push 0\n push eax\n"
           "call dword ptr [0x3004]\n mov dword ptr [eax], 0x12345678\n"
           "mov ebx, eax\n mov eax, [ebx]\n ret")
    enc, _ = ks.asm(asm, B)
    src, _, _ = x86lift.lift_program(bytes(enc), B, 0, import_map={
        0x3000: "KERNEL32.dll!GetProcessHeap", 0x3004: "KERNEL32.dll!HeapAlloc"})
    fn = f"sub_{B:08x}"
    harness = f'''#include "hle_win32.h"
#include <string.h>
#include <stdio.h>
void {fn}(CPU*c);
static unsigned char MEM[1<<20];
int main(void){{ hle_win32_register(); hle_win32_setheap(0x10000, 0x80000);
    CPU c; memset(&c,0,sizeof c); c.mem=MEM; c.esp=0x8000;
    PUSH32((&c),0xdeadu); {fn}(&c);
    printf("eax=0x%x %s\\n", c.eax, c.eax==0x12345678?"PASS":"FAIL");
    return c.eax==0x12345678?0:1; }}'''
    return compile_run(d, "win32_heap", src, harness, ["stubs.c", "hle.c", "hle_win32.c"])

def test_win32_strlen(d):
    # lstrlenA on a guest string the harness writes into memory
    enc, _ = ks.asm("push 0x6000; call dword ptr [0x3000]; ret", B)
    src, _, _ = x86lift.lift_program(bytes(enc), B, 0, import_map={0x3000: "KERNEL32.dll!lstrlenA"})
    fn = f"sub_{B:08x}"
    harness = f'''#include "hle_win32.h"
#include <string.h>
#include <stdio.h>
void {fn}(CPU*c);
static unsigned char MEM[1<<16];
int main(void){{ hle_win32_register();
    CPU c; memset(&c,0,sizeof c); c.mem=MEM; c.esp=0x8000;
    memcpy(MEM+0x6000, "hello", 6);              /* 5 chars + NUL */
    PUSH32((&c),0xdeadu); {fn}(&c);
    printf("eax=%u %s\\n", c.eax, c.eax==5?"PASS":"FAIL"); return c.eax==5?0:1; }}'''
    return compile_run(d, "win32_strlen", src, harness, ["stubs.c", "hle.c", "hle_win32.c"])

def test_input(d):
    # XInputGetState(0, pState); guest reads wButtons the host pushed in
    enc, _ = ks.asm("push 0x7000; push 0; call dword ptr [0x3000]; ret", B)
    src, _, _ = x86lift.lift_program(bytes(enc), B, 0, import_map={0x3000: "xinput1_3.dll!XInputGetState"})
    fn = f"sub_{B:08x}"
    harness = f'''#include "hle_input.h"
#include <string.h>
#include <stdio.h>
void {fn}(CPU*c);
static unsigned char MEM[1<<16];
int main(void){{ hle_input_register(); hle_input_set_buttons(0x000C);
    CPU c; memset(&c,0,sizeof c); c.mem=MEM; c.esp=0x8000;
    PUSH32((&c),0xdeadu); {fn}(&c);
    unsigned b = *(unsigned short*)(MEM+0x7004);
    int ok = (b==0x000C && c.eax==0);
    printf("buttons=0x%x %s\\n", b, ok?"PASS":"FAIL"); return ok?0:1; }}'''
    return compile_run(d, "input", src, harness, ["stubs.c", "hle.c", "hle_input.c"])

def test_audio(d):
    # submit_audio(buf, 4) -> host ring captures the 4 PCM samples
    enc, _ = ks.asm("push 4; push 0x8000; call dword ptr [0x3000]; ret", B)
    src, _, _ = x86lift.lift_program(bytes(enc), B, 0, import_map={0x3000: "dsound.dll!submit_audio"})
    fn = f"sub_{B:08x}"
    harness = f'''#include "hle_audio.h"
#include <string.h>
#include <stdio.h>
void {fn}(CPU*c);
static unsigned char MEM[1<<16];
int main(void){{ hle_audio_register();
    CPU c; memset(&c,0,sizeof c); c.mem=MEM; c.esp=0x8000;
    short s[4]={{100,-200,300,-400}}; memcpy(MEM+0x8000, s, sizeof s);
    PUSH32((&c),0xdeadu); {fn}(&c);
    int ok = hle_audio_count()==4 && hle_audio_at(0)==100 && hle_audio_at(3)==-400 && c.eax==4;
    printf("count=%d a0=%d a3=%d %s\\n", hle_audio_count(), hle_audio_at(0), hle_audio_at(3), ok?"PASS":"FAIL");
    return ok?0:1; }}'''
    return compile_run(d, "audio", src, harness, ["stubs.c", "hle.c", "hle_audio.c"])

def main():
    work = Path(tempfile.mkdtemp(prefix="x86lift_rt_"))
    npass = 0
    tests = (("import/HLE call", test_hle), ("jump table -> switch", test_jumptable),
             ("SMC interpreter", test_interp), ("win32 heap alloc", test_win32_heap),
             ("win32 lstrlenA", test_win32_strlen), ("input XInputGetState", test_input),
             ("audio submit", test_audio))
    for i, (name, fn) in enumerate(tests):
        d = work / f"t{i}"; d.mkdir()
        out, ok = fn(d)
        print(f"{'pass' if ok else 'FAIL'}  {name}:  {out.splitlines()[-1] if out else ''}")
        if not ok and out: print("   " + out.replace("\n", "\n   "))
        npass += ok
    shutil.rmtree(work, ignore_errors=True)
    print(f"\n{npass}/{len(tests)} passed")
    sys.exit(0 if npass == len(tests) else 1)

if __name__ == "__main__":
    main()
