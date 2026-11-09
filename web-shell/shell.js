// shell.js — the shared host for every recompiled game.
//
// The shell's job (the reusable, generalizable part):
//   - discover titles from games.json
//   - report whether the page is cross-origin isolated (required for
//     SharedArrayBuffer + threaded wasm — the same constraint nfsu2.xyz has)
//   - for a chosen title, load its module and hand it the shared surfaces
//     (canvas, audio context, input) that any ported game needs
//
// A "game module" is modules/<slug>/game.js exporting:
//     export default async function boot({ canvas, audio, input, log }) { ... }
// which instantiates that game's wasm and drives the frame loop. The web
// RUNTIME inside each module is the hard, per-platform part (docs/web-runtime.md);
// the shell is platform-agnostic.

const libraryEl = document.getElementById("library");
const playerEl  = document.getElementById("player");
const coiEl     = document.getElementById("coi");
const logEl     = document.getElementById("log");

function log(line) {
  logEl.textContent += line + "\n";
  logEl.scrollTop = logEl.scrollHeight;
}

// --- cross-origin isolation banner ---------------------------------------
if (self.crossOriginIsolated) {
  coiEl.textContent = "cross-origin isolated ✓  (SharedArrayBuffer + threads available)";
  coiEl.classList.add("good");
} else {
  coiEl.textContent =
    "NOT cross-origin isolated ✗  — threaded wasm won't work. Serve via " +
    "server/serve.py (sets COOP/COEP), not a plain static host.";
  coiEl.classList.add("bad");
}

// --- shared surfaces a game module receives ------------------------------
function makeSurfaces() {
  const canvas = document.getElementById("screen");
  return {
    canvas,
    // lazily created so autoplay policy is satisfied by the Play click
    audio: () => new (window.AudioContext || window.webkitAudioContext)(),
    input: makeInput(),
    log,
  };
}

function makeInput() {
  const state = new Set();
  addEventListener("keydown", e => state.add(e.code));
  addEventListener("keyup",   e => state.delete(e.code));
  return {
    isDown: code => state.has(code),
    // a real module would also wire the Gamepad API here
    gamepads: () => navigator.getGamepads?.() ?? [],
  };
}

// --- library -------------------------------------------------------------
async function loadLibrary() {
  let data;
  try {
    data = await (await fetch("games.json", { cache: "no-store" })).json();
  } catch (e) {
    libraryEl.innerHTML = `<p class="bad">Could not load games.json. ` +
      `Run: <code>python pipeline/recomp.py manifest</code></p>`;
    return;
  }
  libraryEl.removeAttribute("aria-busy");
  const games = data.games ?? [];
  if (!games.length) {
    libraryEl.innerHTML = `<p class="dim">No games configured. ` +
      `<code>python pipeline/recomp.py add-game &lt;slug&gt; --platform n64</code></p>`;
    return;
  }
  libraryEl.innerHTML = "";
  for (const g of games) {
    const card = document.createElement("article");
    card.className = "card";
    const badge = g.built ? `<span class="badge built">built</span>`
                          : `<span class="badge">${g.status}</span>`;
    card.innerHTML = `
      <div class="plat ${g.platform}">${g.platform.toUpperCase()}</div>
      <h3>${g.title}</h3>
      <div class="meta">${g.region || ""} ${badge}</div>
      <button ${g.built ? "" : "disabled"} data-slug="${g.slug}" data-mod="${g.module}">
        ${g.built ? "Play" : "not built"}
      </button>
      ${g.notes ? `<p class="dim small">${g.notes}</p>` : ""}`;
    card.querySelector("button")?.addEventListener("click", () =>
      play(g));
    libraryEl.appendChild(card);
  }
}

// --- player --------------------------------------------------------------
async function play(g) {
  document.getElementById("player-title").textContent = g.title;
  logEl.textContent = "";
  libraryEl.hidden = true;
  playerEl.hidden = false;
  // fresh canvas each run so a module's 2d/webgpu context doesn't collide with a prior one
  const oldc = document.getElementById("screen");
  oldc.replaceWith(oldc.cloneNode(false));
  log(`[shell] loading module: ${g.module}`);
  try {
    const mod = await import(`./${g.module}`);
    const boot = mod.default;
    if (typeof boot !== "function")
      throw new Error("module has no default boot() export");
    await boot(makeSurfaces());
    log("[shell] module booted.");
  } catch (e) {
    log(`[shell] FAILED: ${e.message}`);
    log("[shell] This title has no web module yet. Build/port its runtime");
    log("[shell] (docs/web-runtime.md), drop game.js in modules/" + g.slug + "/,");
    log("[shell] set [build].status and re-run: recomp manifest");
  }
}

document.getElementById("back").addEventListener("click", () => {
  playerEl.hidden = true;
  libraryEl.hidden = false;
});

loadLibrary();
