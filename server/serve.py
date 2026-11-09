#!/usr/bin/env python3
"""
serve.py — static dev server that sets the headers a threaded wasm game needs.

The ONLY non-obvious thing here, and the reason you can't just use any static
host: to use SharedArrayBuffer (and therefore pthreads/Web Workers that share
guest memory — exactly what nfsu2.xyz does), the page must be "cross-origin
isolated". That requires two response headers on the top document:

    Cross-Origin-Opener-Policy:   same-origin
    Cross-Origin-Embedder-Policy: require-corp

and every sub-resource must be same-origin or carry CORP. We add COOP/COEP to
the document and Cross-Origin-Resource-Policy to everything so local assets load.

In production you ALSO need HTTPS (a secure context) for cross-origin isolation
to engage on other machines — hence the NFSU2 multiplayer "needs HTTPS" note.
This dev server is HTTP on localhost, which the browser treats as secure.

Usage:  python server/serve.py --dir ../web-shell --port 8080
"""
import argparse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from functools import partial

class COIHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cross-Origin-Resource-Policy", "cross-origin")
        # wasm must be served with the right type for streaming instantiation
        if self.path.endswith(".wasm"):
            self.send_header("Content-Type", "application/wasm")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    # keep the console quiet-ish
    def log_message(self, fmt, *args):
        print("  " + (fmt % args))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="web-shell")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    handler = partial(COIHandler, directory=a.dir)
    httpd = ThreadingHTTPServer(("127.0.0.1", a.port), handler)
    print(f"  cross-origin-isolated server on http://localhost:{a.port}  (dir: {a.dir})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped.")

if __name__ == "__main__":
    main()
