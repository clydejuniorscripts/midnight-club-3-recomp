// modules/framebuffer/game.js — the GRAPHICS PRESENT PATH, for real, on WebGPU.
//
// This is the verifiable vertical slice of the graphics runtime: a guest-produced
// RGBA framebuffer uploaded to a GPU texture and drawn to the canvas every frame,
// exactly as a recompiled game's renderer would present. Here the pixels come from
// a little software plasma (standing in for guest output). The large remaining
// piece — NV2A/Direct3D COMMAND translation that PRODUCES those pixels — is
// documented in docs/graphics.md; this proves the screen end of the pipe works.

const WGSL = `
@group(0) @binding(0) var samp: sampler;
@group(0) @binding(1) var tex: texture_2d<f32>;
struct VO { @builtin(position) pos: vec4f, @location(0) uv: vec2f };
@vertex fn vs(@builtin(vertex_index) i: u32) -> VO {
  var p = array<vec2f,3>(vec2f(-1.0,-1.0), vec2f(3.0,-1.0), vec2f(-1.0,3.0));
  var o: VO; o.pos = vec4f(p[i], 0.0, 1.0);
  o.uv = p[i] * vec2f(0.5, -0.5) + vec2f(0.5, 0.5); return o;
}
@fragment fn fs(in: VO) -> @location(0) vec4f { return textureSample(tex, samp, in.uv); }`;

export default async function boot({ canvas, log }) {
  if (!navigator.gpu) {
    log("WebGPU not available in this browser — the present path needs WebGPU.");
    const c = canvas.getContext("2d");
    c.fillStyle = "#1a0e14"; c.fillRect(0, 0, canvas.width, canvas.height);
    c.fillStyle = "#ff5a6a"; c.font = "16px system-ui";
    c.fillText("WebGPU unavailable", 20, 40);
    return;
  }
  const adapter = await navigator.gpu.requestAdapter();
  const device = await adapter.requestDevice();
  const ctx = canvas.getContext("webgpu");
  const format = navigator.gpu.getPreferredCanvasFormat();
  ctx.configure({ device, format, alphaMode: "opaque" });

  const W = 256, H = 192;
  const tex = device.createTexture({
    size: [W, H], format: "rgba8unorm",
    usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST,
  });
  const sampler = device.createSampler({ magFilter: "nearest", minFilter: "nearest" });
  const mod = device.createShaderModule({ code: WGSL });
  const pipeline = device.createRenderPipeline({
    layout: "auto",
    vertex: { module: mod, entryPoint: "vs" },
    fragment: { module: mod, entryPoint: "fs", targets: [{ format }] },
    primitive: { topology: "triangle-list" },
  });
  const bind = device.createBindGroup({
    layout: pipeline.getBindGroupLayout(0),
    entries: [{ binding: 0, resource: sampler }, { binding: 1, resource: tex.createView() }],
  });

  const fb = new Uint8Array(W * H * 4);      // the guest framebuffer
  let t = 0, running = true;
  function frame() {
    if (!running) return;
    t += 2;
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      const i = (y * W + x) * 4;
      fb[i]   = (x + t) & 255;
      fb[i+1] = (y - t) & 255;
      fb[i+2] = (x ^ y) & 255;
      fb[i+3] = 255;
    }
    device.queue.writeTexture({ texture: tex }, fb, { bytesPerRow: W * 4, rowsPerImage: H },
                              { width: W, height: H });
    const enc = device.createCommandEncoder();
    const pass = enc.beginRenderPass({
      colorAttachments: [{ view: ctx.getCurrentTexture().createView(),
        clearValue: { r: 0, g: 0, b: 0, a: 1 }, loadOp: "clear", storeOp: "store" }],
    });
    pass.setPipeline(pipeline); pass.setBindGroup(0, bind); pass.draw(3); pass.end();
    device.queue.submit([enc.finish()]);
    requestAnimationFrame(frame);
  }
  log(`WebGPU up (${adapter.info?.vendor || "gpu"}). Present path: framebuffer → texture → canvas.`);
  requestAnimationFrame(frame);
  return () => { running = false; };
}
