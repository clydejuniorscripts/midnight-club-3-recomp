// modules/demo/game.js — a CONTRACT DEMO, not a recompiled game.
//
// Its only job is to prove the shell<->module boundary works end to end with a
// REAL wasm module driving the logic and the JS runtime providing the surfaces
// (canvas, audio, input) — the exact split a ported game uses, just tiny.
//
// The wasm below is hand-assembled bytes exporting  step(i32 pos, i32 vel) -> pos+vel.
// Stand-in for "the recompiled guest code"; the JS is the "runtime/HAL".

const WASM = new Uint8Array([
  0x00,0x61,0x73,0x6d, 0x01,0x00,0x00,0x00,            // magic + version
  0x01,0x07,0x01, 0x60,0x02,0x7f,0x7f,0x01,0x7f,       // type: (i32,i32)->i32
  0x03,0x02,0x01,0x00,                                 // func: type 0
  0x07,0x08,0x01, 0x04,0x73,0x74,0x65,0x70, 0x00,0x00, // export "step" func 0
  0x0a,0x09,0x01, 0x07,0x00, 0x20,0x00,0x20,0x01,0x6a,0x0b, // code: local.get0 local.get1 i32.add
]);

export default async function boot({ canvas, audio, input, log }) {
  const { instance } = await WebAssembly.instantiate(WASM, {});
  const step = instance.exports.step;          // the "guest" function, in wasm
  log(`[demo] wasm loaded, step(40,2) = ${step(40, 2)} (expect 42)`);

  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height, R = 18;
  let x = 80, y = 80, vx = 3, vy = 2;
  let ac = null, running = true;

  function beep() {
    try {
      ac = ac || audio();
      const o = ac.createOscillator(), g = ac.createGain();
      o.frequency.value = 330; g.gain.value = 0.04;
      o.connect(g).connect(ac.destination); o.start();
      o.stop(ac.currentTime + 0.05);
    } catch (_) {}
  }

  function frame() {
    if (!running) return;
    // input (arrow keys nudge velocity) — the HAL feeding the guest
    if (input.isDown("ArrowRight")) vx += 1;
    if (input.isDown("ArrowLeft"))  vx -= 1;
    if (input.isDown("ArrowUp"))    vy -= 1;
    if (input.isDown("ArrowDown"))  vy += 1;
    vx = Math.max(-8, Math.min(8, vx)); vy = Math.max(-8, Math.min(8, vy));

    // advance position THROUGH wasm (the "guest" doing the math)
    x = step(x | 0, vx | 0);
    y = step(y | 0, vy | 0);
    if (x < R) { x = R; vx = -vx; beep(); } if (x > W - R) { x = W - R; vx = -vx; beep(); }
    if (y < R) { y = R; vy = -vy; beep(); } if (y > H - R) { y = H - R; vy = -vy; beep(); }

    ctx.fillStyle = "#0b0e14"; ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = "#5aa0ff"; ctx.beginPath(); ctx.arc(x, y, R, 0, 7); ctx.fill();
    ctx.fillStyle = "#8b92a5"; ctx.font = "13px system-ui";
    ctx.fillText("arrow keys to steer · logic runs in wasm", 14, H - 14);
    requestAnimationFrame(frame);
  }
  log("[demo] running. click the canvas area and use arrow keys.");
  requestAnimationFrame(frame);
  return () => { running = false; };   // teardown
}
