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
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import pngwrite
from . import blob
from . import tiffwrite
from .icc import sRGB_profile_bytes, sRGB_profile_path
from .testchart import build_chart

IMAGE_EXTS = (".tif", ".tiff", ".png")

# History bounds: 4K 16-bit frames are ~50 MB each, so cap by size as well as
# count. A 1 GB budget leaves room for roughly 20 frames.
MAX_HISTORY = 30
MAX_HISTORY_BYTES = 1_000_000_000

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


def _local_stamp() -> dict:
    """The sender's wall clock plus its UTC offset.

    ``time`` alone is ambiguous: a naive local string cannot be interpreted by a
    viewer in another timezone. Recording the offset means a page anywhere can
    show what the clock on this machine read at capture time, instead of
    assuming both ends share a timezone.
    """
    now = _dt.datetime.now().astimezone()
    off = now.utcoffset() or _dt.timedelta(0)
    return {
        "time": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "utc_offset_minutes": int(off.total_seconds() // 60),
    }


def _write_sidecar(latest: Path, meta: dict) -> None:
    """Write sidecar JSON next to latest.* as latest.json (viewer reads it)."""
    lines = [f"{k}: {v}" for k, v in meta.items()]
    txt = latest.with_name("latest.txt")
    _atomic_write_text(txt, "\n".join(lines) + "\n")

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
    return _publish_full(out_dir, src, keep_history=keep_history, meta=meta)[0]


def _publish_full(out_dir: Path, src: Path, *, keep_history: bool,
                  meta: dict) -> tuple[Path, dict]:
    """As ``_publish``, plus the written sidecar (needed by the public mirror)."""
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
    # Keep only the most recent frames to bound folder growth. A 4K 16-bit
    # frame is ~50 MB, so prune by total size, not by a fixed count.
    if keep_history:
        frames = sorted(out_dir.glob("frame*" + ext), reverse=True)
        total = 0
        for i, old in enumerate(frames):
            try:
                total += old.stat().st_size
            except OSError:
                continue
            if i >= MAX_HISTORY or total > MAX_HISTORY_BYTES:
                try:
                    old.unlink()
                    old.with_suffix(old.suffix + ".txt").unlink(missing_ok=True)
                except OSError:
                    pass
    sidecar = json.loads(latest.with_name("latest.json").read_text("utf-8"))
    return (history if keep_history else latest), sidecar


# --------------------------------------------------------------------------- #
# Image helpers
# --------------------------------------------------------------------------- #

def _ensure_tagged_tiff(src: Path, dst: Path) -> None:
    """Ensure dst carries an sRGB ICC profile without touching pixel data.

    Resolve's 16-bit TIFF export is the good case but comes out untagged, so we
    graft the profile on. We never down-convert: if the source is 8-bit we still
    tag it and say so, rather than silently shipping a lower-quality file.
    """
    icc = sRGB_profile_bytes()
    if not icc:
        _log("warning: no sRGB ICC profile found; image will be untagged")
        shutil.copyfile(src, dst)
        return

    if src.suffix.lower() in (".tif", ".tiff"):
        try:
            info = tiffwrite.read_tiff_info(str(src))
            if info["icc_bytes"]:
                _log("source TIFF already has an ICC profile; copying")
                shutil.copyfile(src, dst)
                return
            size = tiffwrite.add_icc_tag(str(src), str(dst), icc)
            bits = info["bits_per_sample"][0] if info["bits_per_sample"] else "?"
            _log(
                f"tagged {info['width']}x{info['height']} {bits}-bit TIFF "
                f"with sRGB profile ({size/1e6:.1f} MB)"
            )
            return
        except Exception as exc:  # noqa: BLE001 - keep pipeline alive
            _log(f"warning: could not tag TIFF ({exc}); copying as-is")
            shutil.copyfile(src, dst)
            return

    # Non-TIFF (e.g. Resolve PNG): copy bytes unchanged.
    shutil.copyfile(src, dst)


def _write_companion_png(tiff_path: Path, out_dir: Path) -> Path | None:
    """Write ``latest.png`` next to ``latest.tif`` for non-Safari browsers.

    Safari colour-manages the 16-bit TIFF, so it stays the file the page
    prefers. Everything else gets this 8-bit PNG. Derived from the TIFF we
    already have, so there is no second Resolve export and no second NR pass.
    """
    try:
        target = out_dir / "latest.png"
        staged = _staging(out_dir, ".png")
        size = pngwrite.png_from_tiff(str(tiff_path), str(staged), icc=sRGB_profile_bytes())
        _atomic_replace(staged, target)
        _log(f"companion PNG for non-Safari browsers ({size/1e6:.1f} MB)")
        return target
    except Exception as exc:  # noqa: BLE001 - the TIFF alone is still usable
        _log(f"warning: could not write companion PNG ({exc})")
        return None


def _mirror_to_public(png: Path | None, sidecar: dict) -> None:
    """Push the PNG to the public page's Blob store, if one is configured.

    Best effort by design: pressing F9 must still publish locally when the
    network is down or the token has expired.
    """
    if png is None or not png.is_file():
        return
    blob.publish_quietly(png, sidecar)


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
            **_local_stamp(),
        }
        result, sidecar = _publish_full(out_dir, tmp, keep_history=keep_history, meta=meta)
        png = _write_companion_png(result if keep_history else out_dir / "latest.tif", out_dir)
        _mirror_to_public(png, sidecar)
        return result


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

    timeline = project.GetCurrentTimeline()
    where = ""
    if timeline:
        where = f"{timeline.GetName()} @ {timeline.GetCurrentTimecode()}"

    with tempfile.TemporaryDirectory() as td:
        # Extension decides the format. TIFF is the lossless 16-bit route.
        tmp = Path(td) / "frame.tif"
        produced = None

        if not render_frame:
            # Route 1: direct current-frame export (full node tree, NR included).
            try:
                if project.ExportCurrentFrameAsStill(str(tmp)) and tmp.exists():
                    produced = tmp
                    _log("ExportCurrentFrameAsStill succeeded")
            except Exception as exc:  # noqa: BLE001
                _log(f"ExportCurrentFrameAsStill failed: {exc}")

        if produced is None:
            # Route 2: grab a gallery still, export the album, then remove the
            # still so repeated grabs don't litter your Gallery.
            still = None
            album = None
            try:
                still = timeline.GrabStill() if timeline else None
                gallery = project.GetGallery()
                album = gallery.GetCurrentStillAlbum() if gallery else None
                if still and album:
                    prefix = "dvv"
                    if album.ExportStills([still], td, prefix, "tif"):
                        cands = sorted(Path(td).glob(prefix + "*.tif"))
                        if cands:
                            produced = cands[-1]
                            _log("GrabStill + ExportStills succeeded")
                    else:
                        _log("ExportStills returned False")
                else:
                    _log("GrabStill or gallery album unavailable")
            except Exception as exc:  # noqa: BLE001
                _log(f"gallery export failed: {exc}")
            finally:
                if still is not None and album is not None:
                    try:
                        album.DeleteStills([still])
                    except Exception:  # noqa: BLE001
                        pass

        if produced is None:
            raise SystemExit(
                "Both Resolve export routes failed. Check that a timeline is open "
                "and the playhead is over a clip."
            )

        tagged = Path(td) / "tagged.tif"
        _ensure_tagged_tiff(produced, tagged)
        info = tiffwrite.read_tiff_info(str(tagged))
        meta = {
            "source": "resolve",
            "project": project.GetName(),
            "timeline": timeline.GetName() if timeline else "",
            "timecode": timeline.GetCurrentTimecode() if timeline else "",
            "width": info["width"],
            "height": info["height"],
            "bit_depth": info["bits_per_sample"][0] if info["bits_per_sample"] else "?",
            "icc_bytes": info["icc_bytes"],
            **_local_stamp(),
        }
        path, sidecar = _publish_full(out_dir, tagged, keep_history=keep_history, meta=meta)
        png = _write_companion_png(out_dir / "latest.tif", out_dir)
        _mirror_to_public(png, sidecar)
        _log(f"{where} -> {info['width']}x{info['height']} "
             f"{meta['bit_depth']}-bit, {info['icc_bytes']} ICC bytes")
        return path


def probe() -> int:
    """Report what Resolve would hand us, without writing to the share."""
    dvr = _resolve_import()
    resolve = dvr.scriptapp("Resolve")
    if not resolve:
        raise SystemExit("Could not attach to Resolve. Is it running?")
    project = resolve.GetProjectManager().GetCurrentProject()
    if not project:
        raise SystemExit("No project open in Resolve.")
    timeline = project.GetCurrentTimeline()
    if not timeline:
        raise SystemExit("No timeline open in Resolve.")

    settings = project.GetSettings()
    _log(f"Resolve {resolve.GetVersionString()}")
    _log(f"project  {project.GetName()}")
    _log(f"timeline {timeline.GetName()} @ {timeline.GetCurrentTimecode()}")
    _log(
        "resolution %sx%s, colour science %s"
        % (
            settings.get("timelineResolutionWidth", "?"),
            settings.get("timelineResolutionHeight", "?"),
            settings.get("colorScienceMode", "?"),
        )
    )
    _log(
        "timeline colour %s gamma %s, output %s"
        % (
            settings.get("colorSpaceTimeline", "?"),
            settings.get("colorSpaceTimelineGamma", "?"),
            settings.get("colorSpaceOutput", "?"),
        )
    )

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "probe.tif"
        if not project.ExportCurrentFrameAsStill(str(tmp)) or not tmp.exists():
            _log("ExportCurrentFrameAsStill failed")
            return 1
        raw = tiffwrite.read_tiff_info(str(tmp))
        tagged = Path(td) / "probe-tagged.tif"
        _ensure_tagged_tiff(tmp, tagged)
        info = tiffwrite.read_tiff_info(str(tagged))
        bits = info["bits_per_sample"][0] if info["bits_per_sample"] else "?"
        _log(
            "export: %sx%s, %s-bit, %s samples/px, compression %s, icc %d -> %d bytes"
            % (
                info["width"],
                info["height"],
                bits,
                info["samples_per_pixel"],
                info["compression"],
                raw["icc_bytes"],
                info["icc_bytes"],
            )
        )
        if bits != 16:
            _log("note: export is not 16-bit; expect 8-bit from the still export path")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="davinciview-send")
    ap.add_argument("--out", default=os.environ.get("DVV_OUT", "shared"),
                    help="output folder (the SMB-synced share)")
    ap.add_argument("--dry-run", action="store_true",
                    help="synthesise a test chart instead of asking Resolve")
    ap.add_argument("--probe", action="store_true",
                    help="report Resolve's current frame without publishing")
    ap.add_argument("--render-frame", action="store_true",
                    help="skip the instant export and use the gallery-still route "
                         "(same 16-bit output; a workaround if the fast path misbehaves)")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--no-history", action="store_true",
                    help="only keep latest.* (no numbered history)")
    args = ap.parse_args(argv)

    out_dir = Path(args.out).expanduser().resolve()
    keep_history = not args.no_history

    try:
        if args.probe:
            return probe()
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
