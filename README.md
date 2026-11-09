# recomp-pipeline

A pipeline to recompile **N64** and **original-Xbox** games and host many of them
on one website — the way [nfsu2.xyz](https://nfsu2.xyz) hosts NFSU2, but as a
reusable shell ("merge them" = one site, many game modules).

## Read this before you expect magic

There is **no "pick any game → online" button**, and there can't be, for reasons
that are structural, not laziness:

1. **Function discovery needs per-game symbols.** Telling code from data in a
   stripped binary is undecidable in general; every recompiler leans on symbols +
   a hand-curated config. (N64 → a decomp ELF; Xbox → you build the loader.)
2. **The web runtime is bespoke per platform and ~70% of the work.** Translating
   the CPU is the easy half; reimplementing the GPU/OS/audio/input the game talks
   to is the hard half, and it doesn't generalize across platforms.

So this repo automates what **does** generalize and marks the rest honestly:

- `[auto]`  — the pipeline does it
- `[SEAM]`  — the web-runtime boundary (per platform; see `docs/web-runtime.md`)
- `[MANUAL]`— you build this toolchain piece (Xbox track)

## What you actually get
- A **per-game config** system with **sha256 pinning** (a config is locked to one
  exact dump, like NFSU2Recomp).
- A **driver** that runs the real **N64Recomp** for the N64 track and lays out the
  **original-Xbox x86 track** step by step.
- A **web shell** — one launcher that hosts every built title as its own wasm
  module (your "merge").
- A **cross-origin-isolated dev server** (COOP/COEP) so threaded wasm +
  SharedArrayBuffer work — the exact constraint the NFSU2 site has.

## Proven working in this repo (not slideware)
- **`tools/x86lift.py`** — a real x86-32 → C static lifter (Capstone-based, the
  NFSU2Recomp approach in miniature). One guest function → one C function with
  goto-linked blocks; ALU/flag semantics in audited width-aware helpers
  (`runtime/cpu.h`). Coverage:
  - 8/16/32-bit registers incl. `ah/bh` high bytes, and byte/word/dword memory
  - mov/movzx/movsx/lea/xchg/push/pop
  - add/sub/adc/sbb/inc/dec/neg/cmp, and/or/xor/not/test
  - shl/sal/shr/sar/rol/ror/shld/shrd, mul/imul(1-,2-,3-op)/div/idiv
  - cmovcc/setcc/cdq/cwd/cwde/cbw, call/ret/jmp/jcc/jecxz/loop
  - x87 FPU (fld/fild/fst/fstp/fadd/fsub/fmul/fdiv(p)/fsqrt/fcomip…) and SSE
    scalar (movss/sd, add/sub/mul/div ss/sd, cvtsi2ss/sd, cvttss2si, comiss…)
  - **packed SSE/MMX**: movaps/movups/movdqa/movdqu, add/sub/mul/div ps/pd,
    padd/psub b/w/d/q, pand/por/pxor, and/or/xor ps/pd
  - **string ops**: movs/stos/lods (b/w/d), with `rep`
  - **multi-function discovery**: entry + call targets + supplied starts, with
    balanced `call`/`ret` and tail calls
  - **imports**: `call [IAT]` → a named HLE shim (`runtime/hle.*`), stub-and-log
  - **jump tables**: indexed `jmp` → a C `switch` (auto-detected from the image
    or hint-driven, like XenonRecomp)
  - **SSE memory-operand** forms, and `shld`/`shrd` double shifts
  - **flag-liveness pass**: skips computing flags that no instruction reads
  - anything else → honest `unsupported_insn()` trap
- **`runtime/interp.c`** — a fallback x86 interpreter for **self-modifying /
  runtime-generated code**: when `dispatch_indirect` lands on code with no lifted
  function, the bytes are executed here (reusing the same `cpu.h` ALU helpers).
- **`runtime/hle_win32.*`** — a starter **Win32 HLE handler set** (a guest heap +
  `GetTickCount`/`HeapAlloc`/`lstrlenA`/…) you grow per game; the Xbox kernel is
  the same pattern.
- **`tools/pelift.py`** also **loads the whole image** (`--image`): every section
  into guest memory at its VA, so globals, strings and lookup tables resolve.
- **`tools/selftest.py`** — assemble → lift → compile → **run** battery.
  **Verified 28/28**: signed 64-bit `idiv`, `imul` overflow, sub-registers,
  shifts, `loop`, `cmovcc`, multi-function recursion, x87, SSE scalar, packed SSE
  (incl. a memory operand), and `rep` strings.
- **`runtime/hle_input.*` + `runtime/hle_audio.*`** — the controller and audio
  HLE paths: `XInputGetState` writes pad state into guest memory; a guest audio
  submit copies PCM into a host ring the front end drains to Web Audio.
- **`tools/test_runtime.py`** — **7/7**: import/HLE dispatch (`add3(1,2,3)→6`),
  jump-table → `switch` (`→102`), the SMC interpreter (a thunk written to RAM at
  run time, `→15`), the Win32 HLE layer (heap alloc+write+read, `lstrlenA→5`),
  input (`XInputGetState` → buttons `0xC`), and audio (4 PCM samples captured).
- **`web-shell/runtime/gpu.js` + `modules/runtime/`** — a **GPU command-ring →
  WebGPU** renderer: a command list (clear + draw of pos/color vertices) rasterized
  as real geometry, plus Web Audio and keyboard/gamepad input. Verified rendering
  a shaded, spinning triangle in-browser.
- **`tools/vs2wgsl.py`** — a **D3D vs.1.1 vertex shader → WGSL** translator (the
  vertex half of the shader recompiler): `mov/add/mad/dp3/dp4/rcp/rsq/…` with the
  v/r/c/oPos/oD register model, swizzles and write masks. **Verified end-to-end**:
  a translated shader compiles cleanly on the GPU (`getCompilationInfo` → no errors)
  and transforms geometry (the `vs.1.1 → WGSL` module renders a matrix-transformed,
  tinted triangle). Push-buffer decode and pixel/combiner shaders remain.
- **`tools/pelift.py`** — verified on real PEs end-to-end: a compiled PE → `eax=55`;
  a PE importing `KERNEL32.dll!GetTickCount` → `eax=12346`; and a PE whose `switch`
  compiled to a **`.rdata` lookup table**, run with the image loaded → `eax=169`.
- **`web-shell/modules/framebuffer/`** — a working **WebGPU present path** (guest
  framebuffer → texture → canvas), verified rendering in-browser. The screen end
  of the graphics runtime; see `docs/graphics.md` for the NV2A→WebGPU remainder.
- **`examples/x86-demo/`** — a hand-assembled loop (sum 1..10) lifted to C and
  **compiled + run → `eax = 55 OK`**: the guest loop is now native C, no emulator.
  ```bash
  python tools/x86lift.py --demo --disasm        # see decode + generated C
  cd examples/x86-demo && cc -I../../runtime main.c sub_00401000.c ../../runtime/stubs.c -o demo && ./demo
  ```
  Run the full battery (needs a C compiler + keystone; set `RECOMP_CC` if you use
  Zig's: `RECOMP_CC="python -m ziglang cc"`):
  ```bash
  python tools/selftest.py
  ```
- **`web-shell/` + the `demo` title** — the launcher loads a **real wasm module**
  whose logic drives an animated canvas (JS supplies canvas/audio/input). This is
  the shell↔module contract a ported game plugs into, verified in-browser under
  cross-origin isolation. Try it: `python pipeline/recomp.py serve`.

## Layout
```
recomp-pipeline/
  pipeline/recomp.py        # the CLI driver (doctor/add-game/build/manifest/serve)
  tools/x86lift.py          # x86-32 -> C lifter: discovery, flag-liveness, x87/SSE, strings
  tools/vs2wgsl.py          # D3D vs.1.1 vertex shader -> WGSL (shader recompiler, vertex half)
  tools/pelift.py           # load a real PE32 .exe (imports, jump tables, --image) and lift
  tools/selftest.py         # assemble->lift->compile->run battery (28/28)
  tools/test_runtime.py     # import/HLE, jump-table, SMC-interp, win32 tests (5/5)
  runtime/cpu.h             # CPU context struct + width-aware ALU/flag/float helpers
  runtime/stubs.c           # dispatch_indirect / divide_error / unsupported_insn
  runtime/hle.h, hle.c      # import (DLL/kernel) dispatch: hle_register / hle_call
  runtime/hle_win32.*       # starter Win32 handlers + a guest heap
  runtime/hle_input.*       # XInput-style controller HLE
  runtime/hle_audio.*       # audio submit -> host ring
  runtime/interp.c, .h      # fallback interpreter for self-modifying / JIT'd code
  web-shell/runtime/gpu.js  # GPU command-ring -> WebGPU geometry renderer
  web-shell/modules/framebuffer/  # WebGPU present path (framebuffer -> screen)
  web-shell/modules/runtime/      # command-ring geometry + Web Audio + input slice
  docs/graphics.md          # NV2A/D3D -> WebGPU: what's built vs the remaining 70%
  examples/x86-demo/        # lifted demo function, compiles+runs to eax=55
  games/<slug>/game.toml    # per-game config (you bring your own dump; never committed)
  games/_template/          # config template
  web-shell/                # the "merge": index.html + shell.js host many modules
    modules/<slug>/game.js  # a built title's web runtime (the SEAM output; see demo/)
    games.json              # generated manifest
  server/serve.py           # COOP/COEP static server (cross-origin isolation)
  docs/n64-track.md         # the mature path (real tool + its limits)
  docs/xbox-track.md        # original-Xbox x86 path (build-it-yourself)
  docs/web-runtime.md       # the SEAM: what "online like the site" actually requires
```

## Quickstart
```bash
python pipeline/recomp.py doctor                    # what's installed / missing
python pipeline/recomp.py add-game mygame --platform n64 --title "My Game"
# edit games/mygame/game.toml: source.binary, source.symbols_elf, game.binary_sha256
python pipeline/recomp.py build mygame              # [auto] up to the [SEAM]
python pipeline/recomp.py serve                     # launcher at http://localhost:8080
```

## Which disc for which track
- **N64 ROM** → N64 track. Needs a **decomp/symbol ELF** for that game. Mature
  recompiler; web runtime is the seam. (`docs/n64-track.md`)
- **Original-Xbox game** (x86) → Xbox track. No turnkey tool; you build XBE loader
  + x86 lifter + Xbox-kernel HLE + NV2A→WebGPU, using NFSU2Recomp as the blueprint.
  (`docs/xbox-track.md`)
- **Xbox 360** (PowerPC) → different lineage (XenonRecomp), out of scope here.
- **PS2** → explicitly not supported: the VU0/VU1 microcode core has no static
  solution; use PCSX2 if you just want it playable.

## Legal / clean-room
You supply your own legally-dumped binary; it is verified by hash and **never
copied into or committed to this repo**. Generated C, wasm, and any extracted
assets are derived from your dump and are gitignored. This repo contains no game
code or assets. Build the tool, not a redistribution.
