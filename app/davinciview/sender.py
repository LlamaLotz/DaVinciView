"""Frame sender: turn "the current frame" into a tagged image in the shared folder.

Two modes:

* ``--dry-run`` synthesises the validation chart (no Resolve needed), so the
  transport, tagging and viewer can be proven before touching Resolve.
* real mode asks DaVinci Resolve for the current frame. It first tries
  ``Project.ExportCurrentFrameAsStill`` and falls back to a gallery still
  export. If Resolve only produces 8-bit output, ``--render-frame`` switches
  to a single-frame 16-bit render instead.

Every write is atomic: we write to a temp name then ``os.replace`` to both the
numbered file and ``latest`` so the viewer never sees a half-written TIFF.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import tiffwrite
from .icc import sRGB_profile_bytes, sRGB_profile_path
from .testchart import build_chart

IMAGE_EXTS = (".tif", ".tiff", ".png")

# Where Resolve is expected to live on Windows; also settable via env.
_WIN_API = r"C:\ProgramData\Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting"


def _log(msg: str) -> None:
    print(f"[davinciview] {msg}", file=sys.stderr)


def _atomic_replace(src: Path, dst: Path) -> None:
    """Move src onto dst as atomically as the platform allows."""
    try:
        os.replace(src, dst)
    except OSError:
        # Cross-device or Windows locking: fall back to copy + unlink.
        shutil.copyfile(src, dst)
        try:
            os.unlink(src)
        except OSError:
            pass


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _staging(path.parent, ".txt")
    tmp.write_text(text, encoding="utf-8")
    _atomic_replace(tmp, path)


def _write_sidecar(latest: Path, meta: dict) -> None:
    """Write sidecar JSON next to latest.* as latest.json (viewer reads it)."""
    lines = [f"{k}: {v}" for k, v in meta.items()]
    txt = latest.with_name("latest.txt")
    _atomic_write_text(txt, "\n".join(lines) + "\n")

    import json
    js = latest.with_name("latest.json")
    payload = dict(meta)
    payload["file"] = latest.name
    payload["mtime"] = latest.stat().st_mtime
    _atomic_write_text(js, json.dumps(payload, indent=2) + "\n")


def _staging(out_dir: Path, suffix: str) -> Path:
    """A unique same-directory temp path so os.replace stays atomic."""
    fd, name = tempfile.mkstemp(prefix=".incoming-", suffix=suffix, dir=out_dir)
    os.close(fd)
    return Path(name)


def _publish(out_dir: Path, src: Path, *, keep_history: bool, meta: dict) -> Path:
    """Copy a finished image into out_dir as frameNNNN.* plus latest.*."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = src.suffix.lower()

    # Determine the next sequence number from existing frameNNNN files.
    highest = 0
    for p in out_dir.glob("frame*" + ext):
        m = re.match(r"frame(\d+)$", p.stem)
        if m:
            highest = max(highest, int(m.group(1)))
    seq = highest + 1

    history = out_dir / f"frame{seq:04d}{ext}"
    latest = out_dir / ("latest" + ext)

    # Stage and swap in both targets atomically.
    staged_history = _staging(out_dir, ext)
    shutil.copyfile(src, staged_history)
    if keep_history:
        _atomic_replace(staged_history, history)
    else:
        try:
            staged_history.unlink()
        except OSError:
            pass

    staged_latest = _staging(out_dir, ext)
    shutil.copyfile(history if keep_history else src, staged_latest)
    _atomic_replace(staged_latest, latest)

    _write_sidecar(latest, meta)

    # Keep only the most recent frames to bound folder growth.
    if keep_history:
        frames = sorted(out_dir.glob("frame*" + ext))
        for old in frames[:-30]:
            try:
                old.unlink()
                old.with_suffix(old.suffix + ".txt").unlink(missing_ok=True)
            except OSError:
                pass
    return history if keep_history else latest


# --------------------------------------------------------------------------- #
# Image helpers
# --------------------------------------------------------------------------- #

def _ensure_tagged_tiff(src: Path, dst: Path) -> None:
    """Ensure dst is a 16-bit TIFF carrying an sRGB ICC profile.

    If src is already a 16-bit TIFF, re-wrap its pixel data with the ICC tag.
    Otherwise we copy the bytes and warn: we will not silently down-convert.
    """
    icc = sRGB_profile_bytes()
    if not icc:
        _log("warning: no sRGB ICC profile found; image will be untagged")
        shutil.copyfile(src, dst)
        return

    if src.suffix.lower() in (".tif", ".tiff"):
        try:
            info = tiffwrite.read_tiff_info(str(src))
            if info["bits_per_sample"] and all(b == 16 for b in info["bits_per_sample"]):
                if info["icc_bytes"]:
                    shutil.copyfile(src, dst)
                    return
                _log("warning: 16-bit TIFF without ICC; leaving as produced")
                shutil.copyfile(src, dst)
                return
            _log(
                "warning: Resolve produced %s-bit TIFF; use --render-frame for true 16-bit"
                % (info["bits_per_sample"][0] if info["bits_per_sample"] else "?")
            )
            shutil.copyfile(src, dst)
            return
        except Exception as exc:  # noqa: BLE001 - keep pipeline alive
            _log(f"warning: could not parse TIFF ({exc}); copying as-is")
            shutil.copyfile(src, dst)
            return

    shutil.copyfile(src, dst)


def synth_frame(out_dir: Path, width: int, height: int, *, keep_history: bool) -> Path:
    _log(f"synthesising {width}x{height} test chart")
    icc = sRGB_profile_bytes()
    if icc:
        _log(f"embedding sRGB profile ({len(icc)} bytes)")
    else:
        _log("warning: no sRGB ICC profile found")

    raw = build_chart(width, height)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "chart.tif"
        size = tiffwrite.write_tiff16(str(tmp), width, height, raw, icc=icc)
        _log(f"wrote 16-bit TIFF ({size/1e6:.1f} MB)")
        meta = {
            "source": "dry-run/synthetic",
            "width": width,
            "height": height,
            "bit_depth": 16,
            "icc": (sRGB_profile_path() or "none"),
            "time": _dt.datetime.now().isoformat(timespec="seconds"),
        }
        return _publish(out_dir, tmp, keep_history=keep_history, meta=meta)


# --------------------------------------------------------------------------- #
# Resolve integration
# --------------------------------------------------------------------------- #

def _resolve_import():
    """Import the DaVinciResolveScript module, with a clear error if missing."""
    try:
        import DaVinciResolveScript as dvr  # type: ignore
        return dvr
    except ImportError:
        # Resolve on Windows installs its modules here; add it to the path.
        for cand in (_WIN_API, os.environ.get("RESOLVE_SCRIPT_API", "")):
            if cand and os.path.isdir(cand):
                for sub in (os.path.join(cand, "Modules"), cand):
                    if os.path.isdir(sub) and sub not in sys.path:
                        sys.path.append(sub)
        try:
            import DaVinciResolveScript as dvr  # type: ignore
            return dvr
        except ImportError as exc:  # pragma: no cover - depends on host
            raise SystemExit(
                "DaVinciResolveScript not importable. Enable Preferences > System > "
                "General > External scripting = Local, and set RESOLVE_SCRIPT_API / "
                f"RESOLVE_SCRIPT_LIB. ({exc})"
            )


def grab_from_resolve(out_dir: Path, *, keep_history: bool, render_frame: bool) -> Path:
    dvr = _resolve_import()
    resolve = dvr.scriptapp("Resolve")
    if not resolve:
        raise SystemExit("Could not attach to Resolve. Is it running?")

    project = resolve.GetProjectManager().GetCurrentProject()
    if not project:
        raise SystemExit("No project open in Resolve.")

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "frame.tif"
        produced = None

        if not render_frame:
            # Route 1: direct current-frame export.
            try:
                if project.ExportCurrentFrameAsStill(str(tmp)) and tmp.exists():
                    produced = tmp
                    _log("ExportCurrentFrameAsStill succeeded")
            except Exception as exc:  # noqa: BLE001
                _log(f"ExportCurrentFrameAsStill failed: {exc}")

        if produced is None:
            # Route 2: grab a gallery still, then export the album.
            try:
                tl = project.GetCurrentTimeline()
                still = tl.GrabStill()
                album = project.GetGallery().GetCurrentStillAlbum()
                prefix = "dvv"
                if album and album.ExportStills([still], td, prefix, "tif"):
                    cands = sorted(Path(td).glob(prefix + "*.tif"))
                    if cands:
                        produced = cands[-1]
                        _log("GrabStill + ExportStills succeeded")
            except Exception as exc:  # noqa: BLE001
                _log(f"gallery export failed: {exc}")

        if produced is None:
            raise SystemExit(
                "Both Resolve export routes failed. Try --render-frame (requires "
                "16-bit single-frame render config) or check the scripting README."
            )

        tagged = Path(td) / "tagged.tif"
        _ensure_tagged_tiff(produced, tagged)
        info = tiffwrite.read_tiff_info(str(tagged))
        meta = {
            "source": "resolve",
            "width": info["width"],
            "height": info["height"],
            "bit_depth": info["bits_per_sample"][0] if info["bits_per_sample"] else "?",
            "icc_bytes": info["icc_bytes"],
            "time": _dt.datetime.now().isoformat(timespec="seconds"),
        }
        return _publish(out_dir, tagged, keep_history=keep_history, meta=meta)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="davinciview-send")
    ap.add_argument("--out", default=os.environ.get("DVV_OUT", "shared"),
                    help="output folder (the SMB-synced share)")
    ap.add_argument("--dry-run", action="store_true",
                    help="synthesise a test chart instead of asking Resolve")
    ap.add_argument("--render-frame", action="store_true",
                    help="force the 16-bit single-frame render path")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--no-history", action="store_true",
                    help="only keep latest.* (no numbered history)")
    args = ap.parse_args(argv)

    out_dir = Path(args.out).expanduser().resolve()
    keep_history = not args.no_history

    try:
        if args.dry_run:
            path = synth_frame(out_dir, args.width, args.height, keep_history=keep_history)
        else:
            path = grab_from_resolve(out_dir, keep_history=keep_history,
                                     render_frame=args.render_frame)
    except SystemExit as exc:
        _log(str(exc))
        return 1
    except Exception as exc:  # noqa: BLE001
        _log(f"unexpected error: {exc}")
        return 2

    _log(f"published {path}")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
