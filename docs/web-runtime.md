# The web runtime — the SEAM (why there's no shortcut)

Recompiling the CPU gets you C that *computes* like the game. It does nothing
visible. The game expects to call a platform — graphics, audio, input, OS,
threads — and **that platform is what makes it "online like the site."** There
is no generic web runtime: each source platform needs its own, because each game
talks to a different GPU and OS. This is ~70% of the total work and it does not
generalize across platforms.

A game module in `web-shell/modules/<slug>/game.js` must provide all of this and
export `default async function boot({ canvas, audio, input, log })`.

## What a web runtime has to implement

| Guest expects | Web target | Notes |
|---|---|---|
| CPU (recompiled C) | **wasm** (clang + wasi-sdk) | the lifted functions + context struct + indirect dispatch |
| Guest RAM | wasm linear memory | 32-bit guest fits in ≤4 GB; no headroom — budget it |
| GPU (D3D9 / NV2A / RDP) | **WebGPU** | translate draw/state calls; **shaders → WGSL** |
| Audio (DirectSound / etc.) | **Web Audio** via `AudioWorklet` | ring-buffer the guest's samples |
| Input (DirectInput / pads) | Keyboard + **Gamepad API** | map to the guest's input reads |
| Threads | **Web Workers + SharedArrayBuffer** | requires cross-origin isolation (below) |
| OS/kernel calls | hand-written shims | stub-and-log; long empirical tail |
| Timing / clock | hook the guest's time funcs | so the loop runs at the right rate |
| Files/assets | user's own game folder | fetch from a path the user points at; never bundled |

## Cross-origin isolation (non-negotiable for threads)
`SharedArrayBuffer` — and therefore threaded wasm sharing guest memory — only
works on a **cross-origin isolated** page. That needs:

```
Cross-Origin-Opener-Policy:   same-origin
Cross-Origin-Embedder-Policy: require-corp
```

on the document (every sub-resource same-origin or CORP), **plus HTTPS** in
production. `server/serve.py` sets these for local dev; your real host must too.
This is exactly why nfsu2.xyz's multiplayer "needs HTTPS."

## The module contract (what the shell hands you)
```js
// web-shell/modules/<slug>/game.js
export default async function boot({ canvas, audio, input, log }) {
  const wasm = await WebAssembly.instantiateStreaming(
    fetch("./game.wasm"), imports);      // imports = your runtime shims
  // wire canvas -> WebGPU device, audio() -> AudioWorklet, input -> guest reads
  // start the frame loop that calls the guest's main/update
}
```
Build such a module and drop it in `modules/<slug>/`, set `[build].status` in the
game's `game.toml`, run `recomp manifest`, and the shell will light up its Play
button. Until then the shell honestly shows the title as "not built".

## The point
The pipeline + shell give you everything that's shared: config, hash-pinning,
build orchestration, the manifest, the launcher, and a correctly-isolated server.
The web runtime per platform is the real engineering, and these docs tell you
exactly what it must contain instead of hiding it behind a fake button.
