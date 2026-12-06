#!/usr/bin/env python3
"""Run the DaVinciView viewer on the Air (or any machine that can see the share).

Examples:
    # Fold the ThinkPad share with SSHFS, then serve it:
    mkdir -p ~/davinciview-share
    sshfs shiva@100.114.93.22:/mnt/c/Users/Shiva/davinciview-share ~/davinciview-share
    ./run_viewer.py --dir ~/davinciview-share --port 8765

    # Or serve a local folder you sync yourself:
    ./run_viewer.py --dir ~/Movies/dvv

Then open http://127.0.0.1:8765/?hud=1 in Safari. Press 2 for true 1:1.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "app"))

from davinciview.viewer import run  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="shared")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    run(Path(args.dir).expanduser().resolve(), args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
