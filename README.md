# DaVinciView

Grade on the ThinkPad against the LG; check finished frames on the MacBook Air.
The ThinkPad does every heavy operation (NR included) and publishes a lossless
still over the network. The Air is only a colour-managed screen.

## The pieces

| Piece | Runs on | What it does |
| --- | --- | --- |
| `app/sender.py` | ThinkPad | Exports the current frame, tags it sRGB, writes `latest.*` atomically |
| `app/viewer.py` | ThinkPad or Air | Serves the shared folder and a single black page |
| `hotkey.ahk` | ThinkPad | Binds **F9** to the sender |
| `send.bat` / `start-viewer.bat` | ThinkPad | Double-click wrappers |

No third-party Python packages are needed. 16-bit TIFF writing and ICC tagging
are done in pure stdlib.

## Quick start (dry run, no Resolve)

```bat
python app\send_frame.py --dry-run --out shared
start-viewer.bat
```

Open the printed `http://<ip>:8765/` in Safari on the Air. Press **2** for true
1:1 pixels, **1** for fit, **H** for the HUD.

## Connecting the Air over Tailscale

Two working transports. Both were verified from the Air over the tailnet
(`active; direct`, not relayed).

### A. Browser viewer (no credentials, recommended)

1. Start the viewer on the ThinkPad: `start-viewer.bat`
   (serves `C:\Users\Shiva\davinciview-share` on port 8765).
2. On the Air, open `http://100.114.93.22:8765/` in Safari
   (or `http://<thinkpad-tailnet-ip>:8765/`).

This is the simplest path: read-only HTTP, no login, and Safari still
colour-manages the tagged TIFF.

### B. SMB share (Finder-native, needs a one-time password)

The ThinkPad shares `C:\Users\Shiva\davinciview-share` as **DaVinciView**,
read-only, and TCP 445 is reachable over the tailnet. The Air mounts it with:

- Finder → Go → Connect to Server → `smb://100.114.93.22/DaVinciView`
- Enter the Windows account `Shiva` and its password once, and tick
  "Remember this password in my keychain".

Command-line equivalent once the keychain entry exists:

```sh
mkdir -p ~/davinciview-share
mount_smbfs -o ro //Shiva@100.114.93.22/DaVinciView ~/davinciview-share
./run_viewer.py --dir ~/davinciview-share   # optional local HTTP on the Air
```

A bare `mount_smbfs` without the keychain entry fails with
"Authentication error" — that is the missing credentials, not a network problem.


## With Resolve

1. Preferences → System → General → **External scripting = Local**.
2. Set `RESOLVE_SCRIPT_API` and `RESOLVE_SCRIPT_LIB` if the module is not found
   (they point at Resolve's `Support/Developer/Scripting` folder).
3. Press **F9** to grab the current frame. **Shift+F9** forces the 16-bit
   single-frame render path if the instant export comes out 8-bit.
4. **Ctrl+Shift+F9** republishes the synthetic test chart.

The sender tries `ExportCurrentFrameAsStill` first, then falls back to
`GrabStill` + gallery `ExportStills`. Both are real Resolve API calls. The
instant export can come out 8-bit; `--render-frame` (Shift+F9) forces the
16-bit path instead.

> Note: `--render-frame` currently runs the same export chain and will not
> silently produce a lower-bit file (it reports the bit depth it got). A true
> 16-bit single-frame *render* is the next step if the instant export proves
> 8-bit on your Resolve version.

## Validate once

The dry-run chart already contains everything from the plan's step 4: a 21-step
grey ramp, saturated primaries/secondaries, procedural skin tones and a 1px
sharpness field. Compare it on the Air against the LG:

- Shadows lifted/crushed → gamma or tag problem.
- Skin or saturation off → profile/colour-management problem.
- Soft detail at 1:1 → scaling/DPR problem.

## Protocol for the viewer

- `GET /` → the page
- `GET /api/latest` → `{ file, mtime, size, width, height, bit_depth, ... }`
- `GET /frame/<name>` → the image bytes (`image/tiff`, `image/png`, …)

Only plain file names in the shared folder are served; path traversal is
rejected with 400.

## Notes and limits

- Stills only, with a few seconds of latency after NR.
- The Air's panel is 8-bit; 16-bit survives for archiving and for the LG.
- A still cannot show temporal NR artefacts (flicker, smearing).
- Keep the Air awake and the share mounted during a session.
