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

  /* Loading indicator, shown while a frame is being fetched or decoded. */
  #loader {
    position: fixed; inset: 0; z-index: 3;
    display: flex; align-items: center; justify-content: center;
    background: #000; opacity: 0; pointer-events: none;
    transition: opacity .18s ease;
  }
  body.loading #loader { opacity: 1; pointer-events: auto; }
  /* Once a frame is on screen, keep it there while the next one downloads. A
     4K TIFF can take seconds over Tailscale, and a black flash reads as a
     failure. The soft halo keeps the dots legible over a bright image. */
  body.haveframe #loader {
    background: radial-gradient(circle at 50% 50%,
      rgba(0,0,0,.6) 0%, rgba(0,0,0,.25) 35%, rgba(0,0,0,0) 70%);
  }

  .container {
    --uib-size: 60px;
    /* The page background is black, so the dots need to be light to show up. */
    --uib-color: #8a8a8a;
    --uib-speed: 2.6s;
    --uib-dot-size: calc(var(--uib-size) * 0.23);
    position: relative;
    display: flex;
    align-items: center;
    justify-content: space-between;
    width: var(--uib-size);
    height: var(--uib-dot-size);
    filter: url('#uib-jelly-ooze');
  }

  .dot {
    position: absolute;
    top: calc(50% - var(--uib-dot-size) / 2);
    left: calc(0px - var(--uib-dot-size) / 2);
    display: block;
    height: var(--uib-dot-size);
    width: var(--uib-dot-size);
    border-radius: 50%;
    background-color: var(--uib-color);
    animation: stream var(--uib-speed) linear infinite both;
    transition: background-color 0.3s ease;
  }

  .dot:nth-child(2) { animation-delay: calc(var(--uib-speed) * -0.2); }
  .dot:nth-child(3) { animation-delay: calc(var(--uib-speed) * -0.4); }
  .dot:nth-child(4) { animation-delay: calc(var(--uib-speed) * -0.6); }
  .dot:nth-child(5) { animation-delay: calc(var(--uib-speed) * -0.8); }

  @keyframes stream {
    0%,
    100% { transform: translateX(0) scale(0); }

    50% { transform: translateX(calc(var(--uib-size) * 0.5)) scale(1); }

    99.999% { transform: translateX(calc(var(--uib-size))) scale(0); }
  }
</style>
</head>
<body class="fit">
  <div id="stage"><img id="frame" alt="" decoding="sync"></div>
  <div id="loader">
    <div class="container">
      <div class="dot"></div>
      <div class="dot"></div>
      <div class="dot"></div>
      <div class="dot"></div>
      <div class="dot"></div>
    </div>
  </div>
  <svg width="0" height="0" class="svg">
    <defs>
      <filter id="uib-jelly-ooze">
        <feGaussianBlur in="SourceGraphic" stdDeviation="3" result="blur" />
        <feColorMatrix
          in="blur"
          mode="matrix"
          values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 18 -7"
          result="ooze"
        />
        <feBlend in="SourceGraphic" in2="ooze" />
      </filter>
    </defs>
  </svg>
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
  // The frame on screen and the frame being downloaded are separate. Preloading
  // off-screen keeps the previous frame visible while the next one is in flight,
  // instead of blanking the <img> the moment its src changes.
  let pending = null;

  // The visible <img> only changes after a new frame has decoded, so refresh the
  // size-dependent HUD bits when it does.
  img.onload = () => {
    if (mode === 'actual') sizeActual(); else clearSizing();
    updateHud();
  };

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

  // Format a Date as HH:MM:SS in the browser's own timezone.
  function clock(d) {
    const p = (n) => String(n).padStart(2, '0');
    return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }

  // What the sender's wall clock read when it captured the frame. Built from the
  // recorded string and offset rather than by parsing "time" into a Date: a
  // naive ISO string is read as UTC by some browsers and as local by others, so
  // Date would silently shift this by hours.
  function senderClock(info) {
    if (!info || typeof info.time !== 'string') return '';
    const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})/.exec(info.time);
    return m ? m[4] + ':' + m[5] + ':' + m[6] : '';
  }

  function updateHud() {
    const bits = [];
    // Two clocks, because they answer different questions: "how long ago was
    // that, in my time" and "when did the grader capture it, in theirs".
    // mtime is a true Unix instant, so it renders in this device's timezone.
    const mine = current && current.mtime ? clock(new Date(current.mtime * 1000)) : '';
    const theirs = senderClock(current);
    if (mine || theirs) {
      let stamp = mine || '';
      if (mine && theirs) stamp += ' · ';
      if (theirs) stamp += theirs + ' TP';
      bits.push(stamp);
    }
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
    // Report the depth of what is actually on screen. When the PNG is shown,
    // the master is still 16-bit but the preview is not - saying "16-bit" there
    // would claim precision the viewer is not displaying.
    if (current && current.shown === 'png') {
      bits.push('8-bit preview');
      if (current.bit_depth) bits.push('(master ' + current.bit_depth + '-bit)');
    } else if (current && current.bit_depth) {
      bits.push(current.bit_depth + '-bit');
    }
    if (current && current.shown) bits.push(current.shown);
    hud.textContent = bits.join('  ');
    hud.style.color = exact ? '#7a7a7a' : '#ffb84d';
  }

  function showError(msg) {
    err.style.display = msg ? 'block' : 'none';
    err.textContent = msg || '';
  }

  // --- loading indicator ---------------------------------------------------
  // A 4K TIFF is ~50 MB, so the wait is visible and needs feedback. The loader
  // is held for a minimum time so a fast local PNG does not flash on and off.
  let loadingSince = 0;
  let hideTimer = null;
  // Remember a frame that failed to decode in both formats so a broken file does
  // not make the loader flash on every poll. Keyed on the timestamp rather than
  // the filename, because a fallback attempt uses a different file.
  let failedMtime = '';
  const MIN_SHOW_MS = 700;

  function beginLoading() {
    if (hideTimer) { clearTimeout(hideTimer); hideTimer = null; }
    if (!document.body.classList.contains('loading')) {
      loadingSince = Date.now();
      document.body.classList.add('loading');
    }
  }

  function endLoading() {
    if (!document.body.classList.contains('loading')) return;
    const shown = Date.now() - loadingSince;
    const wait = Math.max(0, MIN_SHOW_MS - shown);
    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = setTimeout(() => {
      document.body.classList.remove('loading');
      hideTimer = null;
    }, wait);
  }

  function paint(info) {
    if (!info) return;

    // Safari is the only browser that decodes TIFF, so everywhere else takes
    // the companion PNG the sender writes. Safari keeps the 16-bit original.
    const wantPng = FORCE_PNG || (!FORCE_TIF && !IS_SAFARI && !!info.png);
    const file = wantPng ? info.png : info.file;
    if (!file) return;

    // Same frame already on screen, in whichever format was actually shown: a
    // fallback may differ from the preferred file, and must not be retried.
    if (current && String(current.mtime) === String(info.mtime)) return;
    if (failedMtime === String(info.mtime)) return;
    if (pending && pending.dataset.frameMtime === String(info.mtime)) return;

    beginLoading();
    loadFrame(info, file, wantPng ? 'png' : 'tif', false, file);
  }

  // Download into a detached Image and swap only once it has decoded. Assigning
  // img.src straight away makes the visible <img> blank itself for the length of
  // the fetch - over Tailscale a 50 MB TIFF makes that a long black gap. Here the
  // current frame stays on screen, the loader sits over it, and the swap is
  // instant because the bytes are already decoded and cached.
  function loadFrame(info, file, shown, isFallback, preferred) {
    const v = info.mtime ? String(info.mtime).replace('.', '') : String(Date.now());
    const url = '/frame/' + encodeURIComponent(file) + '?v=' + v;

    if (pending) { pending.onload = pending.onerror = null; pending = null; }

    const pre = new Image();
    pre.decoding = 'async';
    pre.dataset.frameMtime = String(info.mtime);
    pending = pre;

    pre.onload = async () => {
      if (pending !== pre) return;
      try { await pre.decode(); } catch (e) { /* decode is best-effort */ }
      if (pending !== pre) return;
      pending = null;

      img.dataset.url = url;
      img.dataset.fallback = isFallback ? '1' : '';
      img.src = url;
      current = Object.assign({}, info, { file: file, shown: shown });
      document.body.classList.add('haveframe');
      if (mode === 'actual') sizeActual(); else clearSizing();
      updateHud();
      showError('');
      endLoading();
    };
    pre.onerror = () => {
      if (pending !== pre) return;
      pending = null;
      // Last resort: if the preferred file will not decode, try the other one.
      if (!isFallback) {
        const alt = file === info.png ? info.file : info.png;
        if (alt && alt !== file) {
          loadFrame(info, alt, alt === info.png ? 'png' : 'tif', true, preferred);
          return;
        }
      }
      // Both formats failed: stop retrying this frame on every poll.
      failedMtime = String(info.mtime);
      showError('could not render ' + preferred);
      endLoading();
    };
    pre.src = url;
  }

  async function poll() {
    try {
      const r = await fetch('/api/latest', { cache: 'no-store' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      paint(await r.json());
    } catch (e) {
      showError('viewer offline: ' + e.message);
      endLoading();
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

  if (params.get('hud') !== '0') document.body.classList.add('showhud');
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
