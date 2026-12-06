"""Tiny viewer for the Air.

Serves the shared folder over HTTP and a single black page that polls for the
newest frame. Safari renders and colour-manages tagged 16-bit TIFFs, so the
page does no colour work itself.

    python -m davinciview.viewer --dir shared --port 8765

Then open http://<thinkpad-ip>:8765/ in Safari on the Air.

Design notes:
* ``/api/latest`` returns the newest frame name plus its mtime so the page can
  cache-bust reliably (Safari will otherwise reuse a decoded image).
* True 1:1 uses CSS pixels divided by ``devicePixelRatio`` so one image pixel
  maps to one device pixel on a Retina panel.
* Everything is stdlib; there is nothing to install on the Air beyond Python.
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

IMAGE_EXTS = (".tif", ".tiff", ".png", ".jpg", ".jpeg")

_mime = {
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>DaVinciView</title>
<style>
  :root { color-scheme: dark; }
  html, body { margin: 0; height: 100%; background: #000; overflow: hidden; }
  #stage { position: fixed; inset: 0; display: grid; place-items: center; }
  #frame {
    display: block;
    image-rendering: auto;
    max-width: 100vw;
    max-height: 100vh;
    width: auto;
    height: auto;
  }
  body.fit #frame { object-fit: contain; max-width: 100vw; max-height: 100vh; }
  body.actual #stage { place-items: start; overflow: auto; }
  body.actual #frame {
    max-width: none;
    max-height: none;
    /* Exact device pixels: no smoothing when one source px = one device px. */
    image-rendering: pixelated;
  }
  #hud {
    position: fixed; left: 12px; bottom: 10px; z-index: 2;
    font: 12px/1.4 ui-monospace, SFMono-Regular, Menlo, monospace;
    color: #7a7a7a; background: rgba(0,0,0,.55); padding: 6px 9px;
    border-radius: 6px; opacity: 0; transition: opacity .25s; pointer-events: none;
    white-space: pre;
  }
  body.showhud #hud { opacity: .85; }
  #hint {
    position: fixed; top: 10px; right: 12px; z-index: 2;
    font: 12px ui-monospace, Menlo, monospace; color: #555;
    opacity: 0; transition: opacity .25s; pointer-events: none;
  }
  body.showhud #hint { opacity: 1; }
  #err {
    position: fixed; inset: auto 12px 12px 12px; color: #ff6b6b;
    font: 12px ui-monospace, Menlo, monospace; display: none; white-space: pre-wrap;
  }
</style>
</head>
<body class="fit">
  <div id="stage"><img id="frame" alt="" decoding="sync"></div>
  <div id="hud"></div>
  <div id="hint">1: fit &nbsp; 2: 1:1 &nbsp; space: toggle</div>
  <div id="err"></div>
<script>
(() => {
  const img = document.getElementById('frame');
  const hud = document.getElementById('hud');
  const err = document.getElementById('err');
  const params = new URLSearchParams(location.search);
  const interval = Math.max(500, parseInt(params.get('poll') || '1500', 10));

  // Safari is the only engine that decodes TIFF. Chrome reports "Safari" in its
  // UA string, so require the absence of Chrome/Chromium/etc as well.
  const IS_SAFARI = /^((?!chrome|chromium|crios|fxios|edg|opr|android).)*safari/i.test(navigator.userAgent);
  const FORCE_PNG = params.get('png') === '1';
  const FORCE_TIF = params.get('tif') === '1';

  let mode = params.get('mode') === 'actual' ? 'actual' : 'fit';
  let current = null;

  function applyMode() {
    document.body.classList.toggle('fit', mode === 'fit');
    document.body.classList.toggle('actual', mode === 'actual');
    if (mode === 'actual') sizeActual(); else clearSizing();
    updateHud();
  }

  // Clear any inline 1:1 sizing so the CSS max-width/max-height rules can
  // scale the image to fill the viewport again.
  function clearSizing() {
    img.style.width = '';
    img.style.height = '';
  }

  // True 1:1: divide by devicePixelRatio so one source pixel is one device pixel.
  function sizeActual() {
    if (!img.naturalWidth) return;
    const dpr = window.devicePixelRatio || 1;
    img.style.width = (img.naturalWidth / dpr) + 'px';
    img.style.height = (img.naturalHeight / dpr) + 'px';
  }

  function updateHud() {
    const bits = [];
    if (img.naturalWidth) bits.push(img.naturalWidth + 'x' + img.naturalHeight);
    const dpr = window.devicePixelRatio || 1;
    // A non-integer/odd dpr means the display is scaled, so 1:1 is inexact.
    const exact = Math.abs(dpr - Math.round(dpr)) < 0.001;
    bits.push('dpr ' + dpr.toFixed(2) + (exact ? '' : ' (scaled!)'));
    bits.push(mode === 'actual' ? '1:1' : 'fit');
    // How much the panel is resampling: <100% means we are downscaling, which
    // hides grain and aliasing, so it must not be mistaken for 1:1.
    const shown = img.getBoundingClientRect().width * dpr;
    if (img.naturalWidth && shown > 0) {
      bits.push(Math.round((shown / img.naturalWidth) * 100) + '%');
    }
    if (mode === 'actual' && img.getBoundingClientRect().width > window.innerWidth + 1) {
      bits.push('scroll to pan');
    }
    if (current && current.file) bits.push(current.file);
    if (current && current.bit_depth) bits.push(current.bit_depth + '-bit');
    if (current && current.shown) bits.push(current.shown);
    hud.textContent = bits.join('  ');
    hud.style.color = exact ? '#7a7a7a' : '#ffb84d';
  }

  function showError(msg) {
    err.style.display = msg ? 'block' : 'none';
    err.textContent = msg || '';
  }

  function paint(info) {
    if (!info) return;

    // Safari is the only browser that decodes TIFF, so everywhere else takes
    // the companion PNG the sender writes. Safari keeps the 16-bit original.
    const wantPng = FORCE_PNG || (!FORCE_TIF && !IS_SAFARI && !!info.png);
    const file = wantPng ? info.png : info.file;
    if (!file) return;

    const v = info.mtime ? String(info.mtime).replace('.', '') : String(Date.now());
    const url = '/frame/' + encodeURIComponent(file) + '?v=' + v;
    if (current && current.file === file && current.mtime === info.mtime
        && img.dataset.url === url) {
      return;
    }
    current = Object.assign({}, info, { file: file, shown: wantPng ? 'png' : 'tif' });
    img.dataset.url = url;
    img.dataset.fallback = '';
    img.onload = () => {
      if (mode === 'actual') sizeActual(); else clearSizing();
      updateHud();
      showError('');
    };
    img.onerror = () => {
      // Last resort: if the preferred file will not decode, try the other one.
      if (!img.dataset.fallback && info.png && file !== info.png) {
        img.dataset.fallback = '1';
        img.dataset.url = '/frame/' + encodeURIComponent(info.png) + '?v=' + v;
        current.file = info.png;
        current.shown = 'png';
        img.src = img.dataset.url;
        return;
      }
      if (!img.dataset.fallback && file !== info.file) {
        img.dataset.fallback = '1';
        img.dataset.url = '/frame/' + encodeURIComponent(info.file) + '?v=' + v;
        current.file = info.file;
        current.shown = 'tif';
        img.src = img.dataset.url;
        return;
      }
      showError('could not render ' + file);
    };
    img.src = url;
  }

  async function poll() {
    try {
      const r = await fetch('/api/latest', { cache: 'no-store' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      paint(await r.json());
    } catch (e) {
      showError('viewer offline: ' + e.message);
    }
  }

  function setMode(m) {
    mode = m === 'actual' ? 'actual' : 'fit';
    const url = new URL(location.href);
    url.searchParams.set('mode', mode);
    history.replaceState(null, '', url);
    applyMode();
  }

  addEventListener('keydown', (e) => {
    if (e.key === '1' || e.key === 'f') setMode('fit');
    else if (e.key === '2' || e.key === 'a') setMode('actual');
    else if (e.key === ' ' || e.key === 't') { setMode(mode === 'fit' ? 'actual' : 'fit'); e.preventDefault(); }
    else if (e.key === 'h' || e.key === '?') document.body.classList.toggle('showhud');
    else if (e.key === 'r') poll();
  });
  addEventListener('resize', () => { if (mode === 'actual') sizeActual(); updateHud(); });

  if (params.get('hud') === '1') document.body.classList.add('showhud');
  applyMode();
  poll();
  setInterval(poll, interval);
})();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "DaVinciView/0.1"
    directory: Path = Path(".")

    def log_message(self, fmt, *args):  # quieter logs
        return

    def _send(self, status, body: bytes, ctype: str, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):  # noqa: N802 - http.server name
        path = urlparse(self.path).path

        if path in ("/", "/index.html"):
            self._send(HTTPStatus.OK, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return

        if path == "/api/latest":
            self._send(HTTPStatus.OK, json.dumps(self._latest()).encode(), "application/json")
            return

        if path.startswith("/frame/"):
            name = unquote(path[len("/frame/"):])
            self._serve_frame(name)
            return

        self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

    def _latest(self) -> dict:
        d = self.directory
        candidates = []
        for ext in IMAGE_EXTS:
            p = d / ("latest" + ext)
            if p.is_file():
                candidates.append(p)
        meta = {}
        js = d / "latest.json"
        if js.is_file():
            try:
                meta = json.loads(js.read_text("utf-8"))
            except Exception:
                meta = {}

        # Fall back to the newest numbered frame if latest.* is missing.
        if not candidates:
            for ext in IMAGE_EXTS:
                for p in d.glob("frame*" + ext):
                    candidates.append(p)
            if candidates:
                candidates.sort(key=lambda p: p.stat().st_mtime)

        if not candidates:
            return {"file": None}

        # Pick the master first: latest.tif outranks latest.png even though the
        # PNG is written a moment later. Safari must get the 16-bit original.
        by_ext = {p.suffix.lower(): p for p in candidates if p.stem == "latest"}
        p = None
        for ext in (".tif", ".tiff", ".png", ".jpg", ".jpeg"):
            if ext in by_ext:
                p = by_ext[ext]
                break
        if p is None:
            p = max(candidates, key=lambda q: q.stat().st_mtime)
        st = p.stat()
        out = dict(meta)
        out["file"] = p.name
        out["mtime"] = st.st_mtime
        out["size"] = st.st_size
        # The sender writes latest.png for browsers that cannot decode TIFF.
        # Report it only when it is at least as new as the TIFF, so a stale PNG
        # from an earlier frame is never shown.
        companion = d / "latest.png"
        if companion.is_file() and p.suffix.lower() != ".png":
            try:
                if companion.stat().st_mtime >= st.st_mtime - 1:
                    out["png"] = companion.name
            except OSError:
                pass
        return out

    def _serve_frame(self, name: str):
        # Reject traversal; only allow plain file names we know about.
        if not name or "/" in name or "\\" in name or name.startswith("."):
            self._send(HTTPStatus.BAD_REQUEST, b"bad name", "text/plain")
            return
        safe = os.path.basename(name)
        if posixpath.basename(safe) != safe:
            self._send(HTTPStatus.BAD_REQUEST, b"bad name", "text/plain")
            return
        p = self.directory / safe
        ext = p.suffix.lower()
        if ext not in IMAGE_EXTS or not p.is_file():
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            return
        data = p.read_bytes()
        self._send(HTTPStatus.OK, data, _mime.get(ext, "application/octet-stream"))


def make_server(directory: Path, host: str, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"directory": Path(directory)})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd


def run(directory: Path, host: str = "0.0.0.0", port: int = 8765) -> None:
    httpd = make_server(directory, host, port)
    print(f"[davinciview] serving {directory} on http://{host}:{port}/", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="davinciview-viewer")
    ap.add_argument("--dir", default=os.environ.get("DVV_SHARED", "shared"))
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)
    run(Path(args.dir).expanduser().resolve(), args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
