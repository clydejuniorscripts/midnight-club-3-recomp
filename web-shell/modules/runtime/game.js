// modules/runtime/game.js — a vertical slice of the whole WEB RUNTIME:
//   graphics : a GPU command ring rendered on WebGPU (real geometry, not a blit)
//   audio    : guest-style PCM blocks scheduled through Web Audio
//   input    : keyboard / gamepad driving the scene (the XInput path's web end)
// The shapes here stand in for a guest's output; the plumbing is the real thing.

import { createGpu } from "../../runtime/gpu.js";

export default async function boot({ canvas, audio, input, log }) {
  if (!navigator.gpu) {
    const c = canvas.getContext("2d");
    c.fillStyle = "#1a0e14"; c.fillRect(0, 0, canvas.width, canvas.height);
    c.fillStyle = "#ff5a6a"; c.font = "16px system-ui";
    c.fillText("WebGPU unavailable — graphics path needs WebGPU", 20, 40);
    log("WebGPU not available.");
    return;
  }
  const gpu = await createGpu(canvas);

  let running = true, ang = 0, freq = 220;
  // --- audio: schedule short PCM buffers back-to-back (guest submit path) ---
  let ac = null, nextT = 0;
  function enableAudio() { if (!ac) { ac = audio(); nextT = ac.currentTime; log("audio on"); } }
  canvas.addEventListener("click", enableAudio);
  function pumpAudio() {
    if (!ac) return;
    const sr = ac.sampleRate, len = (sr * 0.05) | 0;
    while (nextT < ac.currentTime + 0.15) {
      const b = ac.createBuffer(1, len, sr), d = b.getChannelData(0);
      for (let i = 0; i < len; i++) d[i] = 0.08 * Math.sin(2 * Math.PI * freq * (i / sr));
      const s = ac.createBufferSource(); s.buffer = b; s.connect(ac.destination);
      s.start(nextT); nextT += len / sr;
    }
  }

  function pads() {               // merge keyboard + gamepad (the XInput host end)
    const gp = (input.gamepads && input.gamepads()[0]) || null;
    return {
      left:  input.isDown("ArrowLeft")  || (gp && gp.axes[0] < -0.4),
      right: input.isDown("ArrowRight") || (gp && gp.axes[0] >  0.4),
      up:    input.isDown("ArrowUp")    || (gp && gp.buttons[0] && gp.buttons[0].pressed),
      down:  input.isDown("ArrowDown")  || (gp && gp.buttons[1] && gp.buttons[1].pressed),
    };
  }

  function frame() {
    if (!running) return;
    const p = pads();
    if (p.left) ang -= 0.06; else if (p.right) ang += 0.06; else ang += 0.012;
    if (p.up) freq = Math.min(880, freq + 6);
    if (p.down) freq = Math.max(110, freq - 6);

    const c = Math.cos(ang), s = Math.sin(ang), rot = (x, y) => [x*c - y*s, x*s + y*c];
    const [a0x,a0y] = rot(0, 0.62), [b0x,b0y] = rot(-0.54, -0.34), [d0x,d0y] = rot(0.54, -0.34);
    const verts = new Float32Array([
      a0x,a0y, 1.0,0.3,0.3,   b0x,b0y, 0.3,1.0,0.4,   d0x,d0y, 0.35,0.5,1.0 ]);
    gpu.submit([{ op: "clear", r: 0.05, g: 0.06, b: 0.09 }, { op: "draw", verts, count: 3 }]);
    pumpAudio();
    requestAnimationFrame(frame);
  }
  log("Runtime slice: WebGPU command ring + Web Audio + input. Arrows rotate / change pitch; click for sound.");
  requestAnimationFrame(frame);
  return () => { running = false; if (ac) ac.close(); };
}
