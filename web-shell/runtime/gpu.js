// gpu.js — a command-ring -> WebGPU renderer (the honest, buildable core of the
// graphics layer). A game's GPU driver writes a command stream; this interprets
// it into real WebGPU work. Here the command list is simple (clear + draw of
// pos2+color3 vertices); translating a real NV2A/D3D push buffer into these
// commands is the remaining game-specific decode (docs/graphics.md).
//
// Command list items:
//   { op: "clear", r, g, b }
//   { op: "draw",  verts: Float32Array[x,y, r,g,b ...], count }

const WGSL = `
struct VO { @builtin(position) pos: vec4f, @location(0) col: vec3f };
@vertex fn vs(@location(0) p: vec2f, @location(1) c: vec3f) -> VO {
  var o: VO; o.pos = vec4f(p, 0.0, 1.0); o.col = c; return o;
}
@fragment fn fs(in: VO) -> @location(0) vec4f { return vec4f(in.col, 1.0); }`;

export async function createGpu(canvas) {
  const adapter = await navigator.gpu.requestAdapter();
  const device = await adapter.requestDevice();
  const ctx = canvas.getContext("webgpu");
  const format = navigator.gpu.getPreferredCanvasFormat();
  ctx.configure({ device, format, alphaMode: "opaque" });

  const mod = device.createShaderModule({ code: WGSL });
  const pipeline = device.createRenderPipeline({
    layout: "auto",
    vertex: { module: mod, entryPoint: "vs", buffers: [{
      arrayStride: 20,                         // 2 floats pos + 3 floats color
      attributes: [{ shaderLocation: 0, offset: 0, format: "float32x2" },
                   { shaderLocation: 1, offset: 8, format: "float32x3" }],
    }] },
    fragment: { module: mod, entryPoint: "fs", targets: [{ format }] },
    primitive: { topology: "triangle-list" },
  });

  let vbuf = null, vcap = 0;
  function submit(cmds) {
    let clear = { r: 0, g: 0, b: 0, a: 1 }, draw = null;
    for (const cmd of cmds) {
      if (cmd.op === "clear") clear = { r: cmd.r, g: cmd.g, b: cmd.b, a: 1 };
      else if (cmd.op === "draw") draw = cmd;
    }
    const enc = device.createCommandEncoder();
    const pass = enc.beginRenderPass({ colorAttachments: [{
      view: ctx.getCurrentTexture().createView(),
      clearValue: clear, loadOp: "clear", storeOp: "store" }] });
    if (draw) {
      const bytes = draw.verts.byteLength;
      if (!vbuf || vcap < bytes) {
        if (vbuf) vbuf.destroy();
        vbuf = device.createBuffer({ size: bytes, usage: GPUBufferUsage.VERTEX | GPUBufferUsage.COPY_DST });
        vcap = bytes;
      }
      device.queue.writeBuffer(vbuf, 0, draw.verts);
      pass.setPipeline(pipeline);
      pass.setVertexBuffer(0, vbuf);
      pass.draw(draw.count);
    }
    pass.end();
    device.queue.submit([enc.finish()]);
  }
  return { submit, device, adapter };
}
