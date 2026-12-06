"""Publish the companion PNG to Vercel Blob, using only the stdlib.

The public page is a static file on Vercel's CDN; the image itself lives in a
public Blob store. Uploading straight to Blob (rather than through a Vercel
Function) matters because function request bodies cap at 4.5 MB and a 4K PNG
sits right on that line.

Two files are published, both at fixed pathnames:

* ``latest.png``  - overwritten each time
* ``latest.json`` - the sidecar the page polls for metadata

Fixed pathnames keep storage flat (about one frame, not one per press). The page
adds ``?v=<mtime>`` when it loads the image, and a query string is part of the
CDN cache key, so a new frame is fetched fresh without ever accumulating copies.

Credentials are never hardcoded. They come from ``DVV_BLOB_TOKEN`` /
``DVV_BLOB_BASE`` or from ``%APPDATA%\\DaVinciView\\publish.json``, because the
F9 hotkey launches without an interactive environment.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Vercel's own API version for the Blob service. Pinned: the response shape is
# versioned, so silently jumping versions could change what we parse.
API_VERSION = "12"
DEFAULT_API = "https://vercel.com/api/blob/"

# Blob's minimum cache lifetime is one minute. The manifest is deliberately left
# at the floor so a public viewer sees a new frame within about a minute, while
# repeat polls inside that window hit the CDN cache instead of the store.
MANIFEST_MAX_AGE = 60

# The image needs the same treatment, and this is not cosmetic. Blob's default is
# a 30-day cache, and its CDN treats ?v=... as irrelevant to the cache key
# (verified: distinct query strings all came back HIT with the same Age). So with
# the default, a page could keep showing the previous frame for a month no matter
# what cache-buster the browser sent. One minute at the edge means a new frame
# appears within about a minute, while the bytes still sit on Blob's CDN rather
# than being re-read from storage on every poll.
PNG_MAX_AGE = 60


def _log(msg: str) -> None:
    print(f"[davinciview] {msg}", file=sys.stderr)


def config() -> dict:
    """Resolve upload settings from a config file, then the environment.

    The environment wins so a one-off run can override what is on disk.
    """
    out: dict = {}
    path = Path(os.environ.get("APPDATA", "")) / "DaVinciView" / "publish.json"
    if path.is_file():
        try:
            # utf-8-sig, not utf-8: Windows editors and PowerShell's
            # Set-Content -Encoding UTF8 both write a BOM, which json.loads
            # rejects. Silently skipping the file made the mirror look
            # unconfigured rather than misconfigured.
            out.update(json.loads(path.read_text("utf-8-sig")))
        except Exception as exc:  # noqa: BLE001 - a bad file must not break F9
            _log(f"warning: ignoring unreadable {path} ({exc})")

    for key, env in (
        ("token", "DVV_BLOB_TOKEN"),
        ("base", "DVV_BLOB_BASE"),
        ("api", "DVV_BLOB_API"),
        ("manifest_name", "DVV_MANIFEST_NAME"),
    ):
        value = os.environ.get(env)
        if value:
            out[key] = value
    return out


def is_configured(cfg: dict | None = None) -> bool:
    cfg = config() if cfg is None else cfg
    return bool(cfg.get("token"))


def _api_base(cfg: dict) -> str:
    return (cfg.get("api") or DEFAULT_API).rstrip("/") + "/"


def put(pathname: str, body: bytes, *, content_type: str, cfg: dict,
        max_age: int | None = None, overwrite: bool = True) -> dict:
    """Upload one object. Returns the parsed JSON response."""
    token = cfg.get("token")
    if not token:
        raise RuntimeError("no Blob token configured")

    url = _api_base(cfg) + "?" + urllib.parse.urlencode({"pathname": pathname})
    headers = {
        "authorization": f"Bearer {token}",
        "x-api-version": API_VERSION,
        "x-vercel-blob-access": "public",
        "x-content-type": content_type,
        # No random suffix: the page needs stable pathnames to poll.
        "x-add-random-suffix": "0",
    }
    if overwrite:
        headers["x-allow-overwrite"] = "1"
    if max_age is not None:
        headers["x-cache-control-max-age"] = str(int(max_age))

    req = urllib.request.Request(url, data=body, headers=headers, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", "replace")
        raise RuntimeError(f"Blob upload failed: HTTP {exc.code} {detail}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Blob unreachable: {exc.reason}") from None

    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return {}


def publish(png_path: Path, manifest: dict, *, cfg: dict | None = None) -> dict:
    """Upload the PNG and its sidecar. Raises on failure; callers decide.

    The manifest is uploaded second on purpose: the page treats a new manifest
    as the signal that a frame is ready, so publishing it last means the image
    is already in place when the page goes looking.
    """
    cfg = config() if cfg is None else cfg
    if not cfg.get("token"):
        raise RuntimeError("no Blob token configured")

    name = cfg.get("manifest_name") or "latest.json"
    png_name = cfg.get("png_name") or "latest.png"

    data = png_path.read_bytes()
    image = put(png_name, data, content_type="image/png", cfg=cfg,
                max_age=PNG_MAX_AGE)

    # Only advertise lengths the page can trust; the manifest is small and is
    # rewritten every time, so it gets the minimum cache lifetime.
    out = dict(manifest)
    out["png_url"] = (image or {}).get("url") or ""
    out["png_bytes"] = len(data)

    put(name, json.dumps(out, indent=2).encode("utf-8"),
        content_type="application/json", cfg=cfg, max_age=MANIFEST_MAX_AGE)
    return out


def publish_quietly(png_path: Path, manifest: dict) -> bool:
    """Publish without breaking the LAN workflow if anything goes wrong.

    F9 has to keep working when the network is down or the token is stale, so
    every failure here is a log line, never an exception.
    """
    try:
        cfg = config()
        if not cfg.get("token"):
            _log("public mirror: not configured, skipping")
            return False
        out = publish(png_path, manifest, cfg=cfg)
        _log(f"public mirror updated ({out.get('png_bytes', 0)/1e6:.1f} MB)")
        return True
    except Exception as exc:  # noqa: BLE001
        _log(f"public mirror: upload failed ({exc})")
        return False
