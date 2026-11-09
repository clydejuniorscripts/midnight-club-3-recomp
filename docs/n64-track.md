# N64 track

**Status: this is the mature path.** N64Recomp runs real commercial games
(Zelda 64: Recompiled, etc.). The pipeline drives it. But two things are not
automatable and never will be:

### 1. You need symbols (function boundaries + names)
Static recompilation can't reliably tell code from data in a bare ROM — that's
undecidable in general. N64Recomp therefore requires an **ELF with symbols**,
which in practice comes from a **decompilation or disassembly project** for that
specific game. No decomp/symbol map → no clean recomp. This is the single
biggest gate, and it's per-game.

- Good source of symbols: an existing decomp (e.g. the sm64/oot/mm decomp
  families) or a disassembly that emits an ELF.
- N64Recomp's own `.toml` (we scaffold `n64recomp.toml` for you) is where you
  stub/skip/patch the functions discovery gets wrong.

### 2. "Online like the site" is a SEPARATE, unsolved-for-N64 problem
N64Recomp emits C that targets a **native** runtime — **N64ModernRuntime** +
**RT64** (a native Vulkan/D3D12 renderer). That gives you a native PC port, not
a website. nfsu2.xyz is web because someone wrote a **bespoke web runtime** for
*x86 + Direct3D 9*. For N64 in the browser you have two honest options:

- **(a) Port the N64 runtime to the web** yourself: compile the recompiled C to
  wasm, and reimplement RT64's rendering on **WebGPU**, audio on **Web Audio**,
  and threads on **Web Workers + SharedArrayBuffer**. This is a large project.
  See `docs/web-runtime.md` for the exact surface.
- **(b) Use an existing wasm N64 emulator** (not recompilation) if you just want
  the game playable online now.

The pipeline automates everything up to the SEAM and then tells you which option
you're on. It does not pretend the web runtime exists.

## Flow
```
# one-time: build N64Recomp, put the binary in toolchain/ (or set RECOMP_N64_BIN)
#   https://github.com/N64Recomp/N64Recomp

python pipeline/recomp.py add-game zelda-oot --platform n64 --title "OoT"
# edit games/zelda-oot/game.toml:
#   source.binary       = your ROM
#   source.symbols_elf  = ELF from the decomp
#   game.binary_sha256  = sha256 of your ROM
# edit games/zelda-oot/n64recomp.toml (stubs/skips/patches) as needed

python pipeline/recomp.py build zelda-oot     # runs N64Recomp -> gen/*.c  (then SEAM)
```

## References
- N64Recomp — https://github.com/N64Recomp/N64Recomp
- N64ModernRuntime (native runtime) / RT64 (native renderer) — linked from that repo
