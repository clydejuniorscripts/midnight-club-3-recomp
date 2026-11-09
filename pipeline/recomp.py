#!/usr/bin/env python3
"""
recomp.py - orchestration driver for the recomp pipeline.

This tool automates the parts of static recompilation that GENERALIZE:
  - per-game config + binary hash verification
  - driving the platform recompiler (N64: N64Recomp)
  - regenerating the web shell's game manifest
  - serving the shell with the cross-origin isolation the runtime needs

It deliberately does NOT pretend to automate the parts that don't generalize
(function discovery without symbols, and the per-platform web runtime). Those
are marked [MANUAL] / [SEAM] and documented under docs/.

Usage:
  python pipeline/recomp.py doctor
  python pipeline/recomp.py add-game <slug> --platform n64|xbox --title "Name"
  python pipeline/recomp.py list
  python pipeline/recomp.py build <slug>
  python pipeline/recomp.py build-all
  python pipeline/recomp.py manifest
  python pipeline/recomp.py serve [--port 8080]

Requires Python 3.11+ (uses tomllib).
"""
from __future__ import annotations
import argparse, hashlib, json, os, shutil, subprocess, sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    sys.exit("This tool needs Python 3.11+ (for tomllib). You have "
             f"{sys.version.split()[0]}.")

ROOT = Path(__file__).resolve().parent.parent          # recomp-pipeline/
GAMES = ROOT / "games"
SHELL = ROOT / "web-shell"
MODULES = SHELL / "modules"
TEMPLATE = GAMES / "_template" / "game.toml"

# --- small helpers ---------------------------------------------------------

def c(code, s):  # tiny ANSI colorizer
    return s if os.environ.get("NO_COLOR") else f"\033[{code}m{s}\033[0m"
def ok(s):   return c("32", s)
def warn(s): return c("33", s)
def err(s):  return c("31", s)
def dim(s):  return c("90", s)

def load_cfg(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)

def game_dirs():
    if not GAMES.exists():
        return []
    return sorted(p for p in GAMES.iterdir()
                  if p.is_dir() and not p.name.startswith("_")
                  and (p / "game.toml").exists())

def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def tool(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None

def n64recomp_bin():
    env = os.environ.get("RECOMP_N64_BIN")
    if env and Path(env).exists():
        return env
    for cand in (ROOT / "toolchain" / "N64Recomp.exe",
                 ROOT / "toolchain" / "N64Recomp"):
        if cand.exists():
            return str(cand)
    return tool("N64Recomp")

# --- commands --------------------------------------------------------------

def cmd_doctor(args):
    print(c("1", "pipeline doctor\n"))
    rows = [
        ("python 3.11+", sys.version.split()[0],
         sys.version_info >= (3, 11)),
        ("clang (C -> native/wasm)", tool("clang") or "-", bool(tool("clang"))),
        ("wasi-sdk (WASI_SDK env)", os.environ.get("WASI_SDK", "-"),
         bool(os.environ.get("WASI_SDK"))),
        ("N64Recomp binary", n64recomp_bin() or "-", bool(n64recomp_bin())),
        ("games configured", str(len(game_dirs())), len(game_dirs()) > 0),
    ]
    for name, val, good in rows:
        mark = ok("ok ") if good else warn("-- ")
        print(f"  {mark} {name:<28} {dim(str(val))}")
    print()
    if not n64recomp_bin():
        print(dim("  N64Recomp not found. Build it from "
                  "https://github.com/N64Recomp/N64Recomp and either put the\n"
                  "  binary in toolchain/ or set RECOMP_N64_BIN. See docs/n64-track.md."))
    if not os.environ.get("WASI_SDK"):
        print(dim("  WASI_SDK unset: you can recompile to native C, but the web\n"
                  "  (wasm) target needs wasi-sdk. See docs/web-runtime.md."))

def cmd_add_game(args):
    slug = args.slug
    d = GAMES / slug
    if d.exists():
        sys.exit(err(f"games/{slug} already exists."))
    d.mkdir(parents=True)
    cfg = TEMPLATE.read_text(encoding="utf-8")
    cfg = (cfg.replace('slug     = "CHANGE_ME"', f'slug     = "{slug}"')
              .replace('title    = "Change Me"', f'title    = "{args.title or slug}"')
              .replace('platform = "n64"', f'platform = "{args.platform}"')
              .replace("CHANGE_ME/game.js", f"{slug}/game.js"))
    (d / "game.toml").write_text(cfg, encoding="utf-8")
    if args.platform == "n64":
        (d / "n64recomp.toml").write_text(_n64_starter_config(slug), encoding="utf-8")
    print(ok(f"created games/{slug}/game.toml"))
    print(dim("  Edit it: set [source].binary (+ symbols_elf for n64) and binary_sha256,\n"
              "  then:  python pipeline/recomp.py build " + slug))

def _n64_starter_config(slug: str) -> str:
    return (f'# N64Recomp config for {slug}. See N64Recomp docs for the full schema.\n'
            f'# This is the file N64Recomp itself consumes (NOT the pipeline game.toml).\n'
            f'[input]\n'
            f'elf_path = ""      # = [source].symbols_elf from game.toml\n'
            f'output_func_path = "gen/funcs"\n'
            f'# stub = []        # functions to stub out\n'
            f'# skip = []        # functions to skip\n'
            f'# patches = []     # single-instruction patches\n')

def _resolve(cfg: dict, base: Path, key_path: str) -> str:
    cur = cfg
    for k in key_path.split("."):
        cur = cur.get(k, {}) if isinstance(cur, dict) else ""
    return str(cur) if cur else ""

def cmd_build(args):
    slug = args.slug
    d = GAMES / slug
    cfgp = d / "game.toml"
    if not cfgp.exists():
        sys.exit(err(f"no such game: games/{slug}"))
    cfg = load_cfg(cfgp)
    platform = cfg.get("game", {}).get("platform", "n64")
    binary = _resolve(cfg, d, "source.binary")

    print(c("1", f"build {slug}  [{platform}]"))

    # 1) verify the user's binary
    if not binary:
        sys.exit(err("  [source].binary is empty. Point it at your own dump."))
    bpath = Path(binary)
    if not bpath.exists():
        sys.exit(err(f"  binary not found: {binary}"))
    want = cfg.get("game", {}).get("binary_sha256", "")
    got = sha256_of(bpath)
    if want:
        if got.lower() != want.lower():
            sys.exit(err(f"  sha256 mismatch!\n    want {want}\n    got  {got}"))
        print(ok(f"  binary verified ({got[:16]}...)"))
    else:
        print(warn(f"  no binary_sha256 pinned. This build's sha256 is:\n    {got}\n"
                   "  paste it into game.toml to lock the config to this exact dump."))

    if platform == "n64":
        _build_n64(slug, d, cfg)
    elif platform == "xbox":
        _build_xbox(slug, d, cfg)
    else:
        sys.exit(err(f"  unknown platform: {platform}"))

def _build_n64(slug, d, cfg):
    elf = _resolve(cfg, d, "source.symbols_elf")
    if not elf or not Path(elf).exists():
        sys.exit(err("  [source].symbols_elf missing. N64Recomp needs an ELF with\n"
                     "  symbols (function boundaries + names) from a decomp/disasm\n"
                     "  project. Without it, discovery is guesswork. See docs/n64-track.md."))
    binexe = n64recomp_bin()
    if not binexe:
        sys.exit(err("  N64Recomp binary not found (toolchain/ or RECOMP_N64_BIN)."))
    recomp_cfg = d / cfg.get("n64", {}).get("recomp_config", "n64recomp.toml")
    gen = d / "gen"
    gen.mkdir(exist_ok=True)
    print(dim(f"  running: {binexe} {recomp_cfg}"))
    try:
        subprocess.run([binexe, str(recomp_cfg)], cwd=str(d), check=True)
    except subprocess.CalledProcessError as e:
        sys.exit(err(f"  N64Recomp failed (exit {e.returncode}). Fix function\n"
                     "  boundaries/stubs in the recomp config and retry."))
    print(ok("  [auto] N64Recomp emitted C into gen/"))
    print(warn("  [SEAM] Compile+link step is the WEB RUNTIME boundary.\n"
               "  N64Recomp output targets a NATIVE runtime (RT64/N64ModernRuntime),\n"
               "  not the browser. To go 'online like the site' you must compile this\n"
               "  C against a WEB runtime (wasm + WebGPU + Web Audio + Workers).\n"
               "  That runtime does not exist off-the-shelf for N64 — see\n"
               "  docs/web-runtime.md for exactly what it has to provide."))

def _build_xbox(slug, d, cfg):
    print(warn("  [MANUAL] The original-Xbox (x86) track has no turnkey recompiler.\n"
               "  You build the toolchain yourself:\n"
               "    1. XBE loader (PE-derived) -> sections, imports, entry\n"
               "    2. x86-32 lifter (the NFSU2Recomp approach) -> C\n"
               "    3. Xbox kernel HLE (a subset of Win32 + Xbox APIs)\n"
               "    4. NV2A (DirectX 8-class) -> WebGPU; shaders -> WGSL\n"
               "  Full plan + effort estimate: docs/xbox-track.md"))

def cmd_build_all(args):
    for d in game_dirs():
        ns = argparse.Namespace(slug=d.name)
        try:
            cmd_build(ns)
        except SystemExit as e:
            print(err(f"  (skipped {d.name}: {e})"))
        print()

def cmd_list(args):
    gs = game_dirs()
    if not gs:
        print(dim("no games yet. add one:  python pipeline/recomp.py add-game <slug> --platform n64"))
        return
    for d in gs:
        cfg = load_cfg(d / "game.toml")
        g, b = cfg.get("game", {}), cfg.get("build", {})
        built = (ROOT / b.get("module", "")).exists() if b.get("module") else False
        badge = ok("built") if built else dim(b.get("status", "exploring"))
        print(f"  {g.get('slug',''):<22} {g.get('platform',''):<5} "
              f"{g.get('title',''):<28} [{badge}]")

def cmd_manifest(args):
    games = []
    for d in game_dirs():
        cfg = load_cfg(d / "game.toml")
        g, b = cfg.get("game", {}), cfg.get("build", {})
        module = b.get("module", "")
        built = bool(module) and (ROOT / module).exists()
        games.append({
            "slug": g.get("slug", d.name),
            "title": g.get("title", d.name),
            "platform": g.get("platform", "n64"),
            "region": g.get("region", ""),
            "status": b.get("status", "exploring"),
            # path the shell fetches, relative to web-shell/
            "module": module.replace("web-shell/", "") if module else "",
            "built": built,
            "notes": b.get("notes", ""),
        })
    SHELL.mkdir(exist_ok=True)
    out = SHELL / "games.json"
    out.write_text(json.dumps({"games": games}, indent=2), encoding="utf-8")
    print(ok(f"wrote {out.relative_to(ROOT)} ({len(games)} game(s))"))

def cmd_serve(args):
    cmd_manifest(args)  # keep manifest fresh
    serve = ROOT / "server" / "serve.py"
    print(ok(f"serving {SHELL.relative_to(ROOT)} on http://localhost:{args.port}"))
    print(dim("  cross-origin isolation is ON (COOP/COEP) so SharedArrayBuffer + "
              "Workers work.\n  stop with Ctrl-C."))
    subprocess.run([sys.executable, str(serve), "--dir", str(SHELL),
                    "--port", str(args.port)])

# --- argparse --------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description="recomp pipeline driver")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)

    a = sub.add_parser("add-game"); a.add_argument("slug")
    a.add_argument("--platform", choices=["n64", "xbox"], required=True)
    a.add_argument("--title", default=None)
    a.set_defaults(fn=cmd_add_game)

    b = sub.add_parser("build"); b.add_argument("slug"); b.set_defaults(fn=cmd_build)
    sub.add_parser("build-all").set_defaults(fn=cmd_build_all)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    sub.add_parser("manifest").set_defaults(fn=cmd_manifest)

    s = sub.add_parser("serve"); s.add_argument("--port", type=int, default=8080)
    s.set_defaults(fn=cmd_serve)

    args = p.parse_args()
    args.fn(args)

if __name__ == "__main__":
    main()
