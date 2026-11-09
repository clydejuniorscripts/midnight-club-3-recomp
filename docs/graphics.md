# Graphics runtime — NV2A/D3D → WebGPU

This is the biggest remaining piece and the honest dividing line between "lifts
the code" and "shows a frame." The CPU, imports, and the **present path** are
done; the **command-translation** layer is not, because it can't be built or
verified without the real game and is a project in its own right.

## What's built and verified
- `web-shell/modules/framebuffer/` — a **WebGPU present path**: a guest RGBA
  framebuffer uploaded to a texture and drawn each frame. The software-render
  output stage.
- `web-shell/runtime/gpu.js` + `modules/runtime/` — a **GPU command ring → WebGPU**
  renderer: a command list (clear + draw of pos/color vertices) rasterized as real
  geometry (verified: a shaded, spinning triangle), alongside Web Audio and
  keyboard/gamepad input. This is step 5 below, working; steps 1–4 feed it.

Open them with `recomp serve`. Both prove the output end of the pipe; the command
DECODE from a real push buffer is what remains.

## What remains (the hard 70%)
A real title doesn't hand you a framebuffer — it issues **GPU commands**, and you
translate them. For the original Xbox that means the **NV2A**:

1. **Command/push-buffer parsing.** The game writes method/data pairs into a FIFO
   (via the HLE graphics calls — `D3DDevice_*`, `DrawVerticesUP`, state setters).
   You decode that stream into draws + state changes. This is where you spend the
   time; it's per-GPU and partly per-game.
2. **State translation.** NV2A render state (blend, depth, cull, texture env /
   register combiners) → a WebGPU pipeline + bind groups. Register combiners have
   no WebGPU equivalent; you compile them to a generated WGSL fragment shader.
3. **Shaders.** Xbox vertex programs (and D3D8 vertex/pixel shader bytecode) →
   **WGSL**. This is a second recompiler, analogous to what XenonRecomp's shader
   sibling (XenosRecomp) does for the 360. **The vertex half exists and is tested:**
   `tools/vs2wgsl.py` translates vs.1.1 → WGSL, verified compiling + transforming
   geometry on the GPU (the `vs.1.1 → WGSL` module). Pixel shaders (ps.1.x) and
   NV2A register combiners are the remaining shader work.
4. **Resources.** Guest vertex/index/constant buffers and textures (swizzled NV2A
   formats, DXT) → WebGPU buffers/textures, uploaded from guest memory.
5. **Then present** through the path that already works above.

## How it plugs into what exists
The game reaches graphics through imports, so it rides the **HLE layer** that's
already built: register the `D3DDevice_*` / NV2A kernel calls in a `hle_gpu.c`
the way `runtime/hle_win32.c` registers kernel32. Those handlers feed a command
ring; a translator turns the ring into WebGPU work; the present path draws it.

So the architecture is settled and the two ends exist (HLE in, WebGPU present
out); the middle — **command + shader translation** — is the real build, and it
is large. Audio (DirectSound/XAudio → Web Audio AudioWorklet) and input
(DirectInput/XInput → Gamepad API) are smaller and follow the same HLE pattern.
