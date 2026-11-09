// modules/shader/game.js — proves the vs.1.1 -> WGSL translator on a real GPU.
// It fetches the translated vertex shader (tools/vs2wgsl.py output), compiles it,
// checks getCompilationInfo for errors, then renders a triangle THROUGH it: the
// shader transforms v0 by the matrix uploaded into C[0..3] and modulates the
// color — so if the translation is correct, the triangle rotates/scales/tints.

export default async function boot({ canvas, log }) {
  if (!navigator.gpu) { log("WebGPU unavailable."); return; }
  const adapter = await navigator.gpu.requestAdapter();
  const device = await adapter.requestDevice();
  const ctx = canvas.getContext("webgpu");
  const format = navigator.gpu.getPreferredCanvasFormat();
  ctx.configure({ device, format, alphaMode: "opaque" });

  const vsCode = await (await fetch("modules/shader/vs.wgsl", { cache: "no-store" })).text();
  const vsMod = device.createShaderModule({ code: vsCode });
  const info = await vsMod.getCompilationInfo();
  const errs = info.messages.filter(m => m.type === "error");
  if (errs.length) { errs.forEach(e => log("WGSL error: " + e.message)); return; }
  log("translated vs.1.1 vertex shader compiled cleanly ✓");

  const fsMod = device.createShaderModule({ code:
    `@fragment fn main(@location(0) col: vec4f) -> @location(0) vec4f { return col; }` });

  const pipeline = device.createRenderPipeline({
    layout: "auto",
    vertex: { module: vsMod, entryPoint: "main", buffers: [{
      arrayStride: 32,
      attributes: [{ shaderLocation: 0, offset: 0,  format: "float32x4" },   // v0 position
                   { shaderLocation: 1, offset: 16, format: "float32x4" }],  // v1 color
    }] },
    fragment: { module: fsMod, entryPoint: "main", targets: [{ format }] },
    primitive: { topology: "triangle-list" },
  });

  const C = new Float32Array(96 * 4);
  const cbuf = device.createBuffer({ size: C.byteLength, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST });
  const bind = device.createBindGroup({ layout: pipeline.getBindGroupLayout(0),
    entries: [{ binding: 0, resource: { buffer: cbuf } }] });

  const verts = new Float32Array([
     0.00, 0.62, 0, 1,   1.0, 0.3, 0.3, 1,
    -0.54,-0.34, 0, 1,   0.3, 1.0, 0.4, 1,
     0.54,-0.34, 0, 1,   0.35,0.5, 1.0, 1 ]);
  const vbuf = device.createBuffer({ size: verts.byteLength, usage: GPUBufferUsage.VERTEX | GPUBufferUsage.COPY_DST });
  device.queue.writeBuffer(vbuf, 0, verts);

  let ang = 0, running = true;
  function frame() {
    if (!running) return;
    ang += 0.015;
    const c = Math.cos(ang), s = Math.sin(ang), k = 0.8;   // rows: oPos.r = dot(v0, C[r])
    C[0]=k*c; C[1]=-k*s; C[2]=0; C[3]=0;
    C[4]=k*s; C[5]= k*c; C[6]=0; C[7]=0;
    C[8]=0;   C[9]=0;    C[10]=1;C[11]=0;
    C[12]=0;  C[13]=0;   C[14]=0;C[15]=1;
    device.queue.writeBuffer(cbuf, 0, C);
    const enc = device.createCommandEncoder();
    const pass = enc.beginRenderPass({ colorAttachments: [{
      view: ctx.getCurrentTexture().createView(),
      clearValue: { r: 0.06, g: 0.05, b: 0.09, a: 1 }, loadOp: "clear", storeOp: "store" }] });
    pass.setPipeline(pipeline); pass.setBindGroup(0, bind);
    pass.setVertexBuffer(0, vbuf); pass.draw(3); pass.end();
    device.queue.submit([enc.finish()]);
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
  return () => { running = false; };
}
