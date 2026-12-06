"""Publish the companion PNG to Vercel Blob, using only the stdlib.

The public page is a static file on Vercel's CDN; the image itself lives in a
public Blob store. Uploading straight to Blob (rather than through a Vercel
Function) matters because function request bodies cap at 4.5 MB and a 4K PNG
sits right on that line.

Two objects are published:

* ``latest-<epoch-ms>.png`` - a fresh pathname per press
* ``latest.json``            - the sidecar the page polls for metadata

The image gets a new name every time on purpose. Blob's CDN keys its cache on
the pathname and ignores the query string, so reusing ``latest.png`` meant a
newly uploaded frame could still be served as the previous one until the cache
expired - the page showed a manifest newer than the picture, and looked like it
needed a manual refresh. A unique name is a URL no cache has ever seen.

To stop unique names accumulating storage, older ``latest-*.png`` objects are
pruned after each publish, keeping the most recent few.

Credentials are never hardcoded. They come from ``DVV_BLOB_TOKEN`` /
``DVV_BLOB_BASE`` or from ``%APPDATA%\\DaVinciView\\publish.json``, because the
F9 hotkey launches without an interactive environment.
"""

from __future__ import annotations

import json
import os
import sys
import time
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

# The image is on a unique pathname, so its own lifetime no longer risks showing
# a stale frame; a value this low mostly bounds how long a superseded object can
# still be downloaded by a viewer that is mid-poll.
PNG_MAX_AGE = 60

# How many recent frame images to keep when pruning. One is enough for a single
# viewer, but keeping a few means a second viewer mid-download is not left
# asking for an object that was just deleted.
KEEP_IMAGES = 4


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
        ("store_id", "DVV_BLOB_STORE"),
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


def _request(cfg: dict, url: str, *, method: str, body: bytes | None = None,
             headers: dict | None = None, timeout: int = 120) -> dict:
    """One Blob API call. Returns parsed JSON, or {} when the reply has none."""
    token = cfg.get("token")
    if not token:
        raise RuntimeError("no Blob token configured")
    hdrs = {"authorization": f"Bearer {token}", "x-api-version": API_VERSION}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", "replace")
        raise RuntimeError(f"Blob {method} failed: HTTP {exc.code} {detail}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Blob unreachable: {exc.reason}") from None
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return {}


def put(pathname: str, body: bytes, *, content_type: str, cfg: dict,
        max_age: int | None = None, overwrite: bool = True,
        prefix: str | None = None) -> dict:
    """Upload one object. Returns the parsed JSON response."""
    url = _api_base(cfg) + "?" + urllib.parse.urlencode({"pathname": pathname})
    headers = {
        "x-vercel-blob-access": "public",
        "x-content-type": content_type,
        # No random suffix: the caller passes a fully-formed pathname and needs
        # to know it, so the manifest can advertise the exact URL.
        "x-add-random-suffix": "0",
    }
    if overwrite:
        headers["x-allow-overwrite"] = "1"
    if max_age is not None:
        headers["x-cache-control-max-age"] = str(int(max_age))
    return _request(cfg, url, method="PUT", body=body, headers=headers)


def delete(cfg: dict, pathname: str) -> None:
    """Delete one object. Used only by pruning."""
    url = _api_base(cfg) + "?" + urllib.parse.urlencode({"pathname": pathname})
    _request(cfg, url, method="DELETE", timeout=60)


def list_blobs(cfg: dict) -> list[dict]:
    """Every object in the store, for pruning.

    The Blob token is already scoped to a single store, so the list call works
    without a storeId (verified against the live API). A storeId is still sent
    when one is configured, because a token that can see several stores needs it
    to disambiguate.
    """
    params = {}
    store = cfg.get("store_id")
    if store:
        params["storeId"] = store
    url = _api_base(cfg)
    if params:
        url += "?" + urllib.parse.urlencode(params)
    out = _request(cfg, url, method="GET", timeout=60)
    return out.get("blobs") or out.get("data") or []


def publish(png_path: Path, manifest: dict, *, cfg: dict | None = None) -> dict:
    """Upload the PNG and its sidecar. Raises on failure; callers decide.

    The manifest is uploaded second on purpose: the page treats a new manifest
    as the signal that a frame is ready, so publishing it last means the image
    is already in place when the page goes looking.

    The image gets a *fresh pathname* every time, and that is not gold-plating.
    Blob's CDN keys its cache on the pathname alone and ignores the query
    string (measured: distinct ?v= values all returned HIT with an identical
    Age). With a fixed latest.png, a newly uploaded frame could still be served
    as the previous one for the cache lifetime, so the page would show a
    manifest that disagreed with the picture until the user reloaded. A unique
    name is a URL the CDN has never cached, so the first request is a direct hit
    on the real object.
    """
    cfg = config() if cfg is None else cfg
    if not cfg.get("token"):
        raise RuntimeError("no Blob token configured")

    name = cfg.get("manifest_name") or "latest.json"
    png_name = cfg.get("png_name") or "latest.png"

    # frame-<epoch-ms>.png: sortable, obviously a frame, and unique per publish.
    stem, dot, ext = png_name.rpartition(".")
    if not dot:
        stem, ext = png_name, "png"
    version = int(time.time() * 1000)
    versioned = f"{stem}-{version}.{ext}"

    data = png_path.read_bytes()
    image = put(versioned, data, content_type="image/png", cfg=cfg,
                max_age=PNG_MAX_AGE, prefix=f"{stem}-")

    # Only advertise lengths the page can trust; the manifest is small and is
    # rewritten every time, so it gets the minimum cache lifetime.
    out = dict(manifest)
    # Drop fields the page cannot use and that only exist to describe local
    # files: the public viewer has no TIFF, so "size" of the TIFF would be
    # misleading there. The manifest is a public document.
    out.pop("size", None)
    out.pop("png", None)
    out["png_name"] = versioned
    out["png_url"] = (image or {}).get("url") or ""
    out["png_bytes"] = len(data)
    # What the LAN viewer reports as "size" is the TIFF; the public page has no
    # TIFF, so it gets the PNG's own size under an unambiguous name.
    out["size"] = len(data)

    put(name, json.dumps(out, indent=2).encode("utf-8"),
        content_type="application/json", cfg=cfg, max_age=MANIFEST_MAX_AGE)
    _prune(cfg, f"{stem}-", keep=versioned)
    return out


def _prune(cfg: dict, prefix: str, *, keep: str) -> None:
    """Delete older frame images so unique names do not grow storage forever.

    Without this, one object per press would cross Hobby's 1 GB in about 300
    presses. Pruning runs after the manifest points at the new object, so a page
    that is mid-download is never left asking for a file that just vanished.
    """
    try:
        listing = list_blobs(cfg)
    except Exception as exc:  # noqa: BLE001 - pruning is housekeeping
        _log(f"public mirror: could not list for pruning ({exc})")
        return

    stale = [b for b in listing
             if str(b.get("pathname", "")).startswith(prefix)
             and b.get("pathname") != keep]
    # KEEP_IMAGES counts every retained frame, including the one just uploaded,
    # so only KEEP_IMAGES - 1 older ones survive. Keeping a few means a second
    # viewer that polled a moment ago can still finish its download.
    stale.sort(key=lambda b: str(b.get("uploadedAt", "")), reverse=True)
    for old in stale[max(0, KEEP_IMAGES - 1):]:
        try:
            delete(cfg, str(old["pathname"]))
        except Exception as exc:  # noqa: BLE001
            _log(f"public mirror: could not delete {old.get('pathname')} ({exc})")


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
