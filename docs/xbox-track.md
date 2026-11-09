# Xbox track (ORIGINAL Xbox, x86)

**Read this first:** "Xbox" here means the **original Xbox (2001)**, whose CPU
is a **733 MHz Pentium III — x86-32**. This matters:

- It is the **NFSU2Recomp family** (x86 → C → wasm), NOT XenonRecomp.
- **XenonRecomp is for the Xbox 360** (PowerPC + VMX). It does **not** apply to
  original-Xbox games. Don't start there.

The upside: an original-Xbox game is architecturally the **same shape as the
nfsu2.xyz success story** — x86 CPU + a DirectX-class GPU — so the technique is
proven. The downside: **there is no turnkey original-Xbox recompiler.** You build
the toolchain. This track is "manual" in the pipeline for that reason.

## What you build (four pieces)

1. **XBE loader.** The Xbox executable format (`default.xbe`) is PE-derived.
   Parse sections, entry point, kernel import thunks, and the (XOR-obfuscated)
   headers. Output: code sections + base addresses + imports, same inputs the
   x86 lifter needs.

2. **x86-32 lifter → C.** This is the reusable core and the NFSU2Recomp approach
   is your blueprint: Capstone decode, a `CPU` state struct (GPRs, separate flag
   fields, x87 stack, XMM unions, fs/gs bases), one guest function → one
   `void sub_XXXX(CPU*)`, `goto`-linked basic blocks, flag **liveness** so dead
   flags aren't computed, and a `dispatch_indirect` for `call eax`/jump tables.
   Study `tools/lift.py`, `tools/reloc2.py`, `tools/genall.py` in NFSU2Recomp.
   **You already have a well-tested lifter to grow:** `tools/x86lift.py` covers
   8/16/32-bit registers, the integer ALU, shifts/rotates (incl. shld/shrd),
   mul/div/idiv, cmovcc/setcc, x87 + SSE scalar, **packed SSE/MMX**, **`rep`
   string ops**, multi-function discovery, a flag-liveness pass, **import (DLL)
   resolution** (`call [IAT]` → `hle_call`, see `runtime/hle.*`), and **jump-table
   → switch** recovery. Verified 27/27 by `tools/selftest.py`, 2/2 by
   `tools/test_runtime.py`, and it lifts a real **PE32 `.exe` end-to-end**
   (`tools/pelift.py`), including one importing `KERNEL32.dll!GetTickCount`.

   Step 3 (the Xbox kernel HLE) is now just *writing handlers*: pelift already
   turns each import into `hle_call(c, "DLL!func")`, so you `hle_register` a C
   implementation per Xbox kernel ordinal and stub-and-log the rest. What's left
   for retail binaries: relocation-aware pointers, SSE memory-operand forms and
   the wider MMX set, auto-detecting jump-table bounds (today they're a hint),
   and self-modifying / runtime-generated code.

3. **Xbox kernel HLE.** The game calls the Xbox kernel by **ordinal**
   (`Ex*`, `Ke*`, `Nt*`, `Mm*`, `Rtl*`, ...). It's a *subset* of Win32 plus
   Xbox-specifics — smaller than full Windows, which helps. Stub-and-log:
   implement each import as the game hits it.

4. **NV2A → WebGPU.** The GPU is a **DirectX 8-class** part (≈ GeForce 3/4).
   Translate its push-buffer/state + vertex/pixel shaders to **WebGPU + WGSL**,
   the same way NFSU2 maps D3D9 → WebGPU. Fixed-function paths become generated
   shaders.

Then the web layer is identical to any other title: wasm, Web Audio, Web Workers
+ SharedArrayBuffer, served cross-origin-isolated. See `docs/web-runtime.md`.

## Honest effort estimate
Pieces 1–2 are weeks of focused work with NFSU2Recomp as a guide. Piece 3 is a
long empirical tail. Piece 4 (NV2A→WebGPU, including shader translation) is the
big one — it's its own graphics project. This is a multi-month build for one
game, and like every recomp it's **per-game-config heavy** on top of the
per-platform toolchain.

If you only want an original-Xbox game **playable online** now, **xemu** is a
mature emulator — far less work than recompilation.

## References
- NFSU2Recomp (x86 lifter + web pipeline to copy) —
  https://github.com/TalhaMudo/NFSU2Recomp
- nfsu2-web (the web runtime/shell for an x86 title) —
  https://github.com/th0mk/nfsu2-web
- xemu (emulator, the non-recomp option) — https://xemu.app
