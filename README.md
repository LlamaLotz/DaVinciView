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
| `start-all.ps1` | ThinkPad | Starts the viewer and hotkeys; runs at login |
| `send.bat` / `start-viewer.bat` / `start-hotkey.bat` | ThinkPad | Individual double-click wrappers |

No third-party Python packages are needed. 16-bit TIFF writing, ICC tagging
and the HTTP server are all pure stdlib. AutoHotkey v2 is the one extra
program (install once with `winget install --id AutoHotkey.AutoHotkey -e`).

### Starting automatically

`start-all.ps1` is linked from the Startup folder, so the viewer and the
hotkeys come up when you log in. It is idempotent — running it by hand while
they are already up does nothing. To stop it starting at login, delete
`DaVinciView.lnk` from
`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`.

## Daily use

1. Open Resolve and put the playhead where you want to judge.
2. Press **F9**. The tray shows "Exporting current frame…" then "Frame published".
   A 4K frame with NR takes about 10 seconds here.
3. On the Air, the page picks it up within ~1.5s. Press **2** for true 1:1.
   A 50 MB frame takes about 5–8s to cross Tailscale.
4. The HUD reports the **scale percentage**. At 4K on the Air's 2560-wide panel,
   `fit` reads about `67%` — that is a downscale, so it hides grain and aliasing.
   `1:1` reads `100%` but overflows the screen; scroll to pan around the frame.
   Judge grain, sharpening and aliasing only at `100%`.

History keeps up to 30 frames but stops at 1 GB, so the share prunes itself.

## If F9 does nothing

A dead hotkey listener is completely silent, so check the tray icon first. It
looks like a small **H**; right-clicking it gives *Publish current frame*,
*Show last log* and *Reload hotkeys*. If the icon is missing, the script is not
running.

AutoHotkey has died silently more than once with no crash record and no reboot,
so the listener is now self-healing: a scheduled task (**DaVinciView watch**) runs
`watch-hotkey.ps1` every minute and restarts it if the process is gone. The
restart is recorded in `start-all.log` as `[watch] ... restarted`.

Because of that, the tray menu's *Exit* writes
`%LOCALAPPDATA%\DaVinciView\hotkey.disabled` first, so quitting stays quit. Run
`start-all.ps1` again to clear the flag and come back.

`Ctrl+Alt+Q` does **not** exit any more: it pauses the listener in place and the
process stays alive, so the same key can resume it. The pause lives in
`hotkey.paused` next to the quit flag and is re-applied after a reload or a
watchdog restart.

Everything the listener and viewer report is appended to:

```text
C:\Users\Shiva\AppData\Local\DaVinciView\start-all.log   ; login and startup
C:\Users\Shiva\davinciview-share\sender.log              ; the last F9 press
```

`sender.log` is rewritten on every press, so it always describes the most recent
attempt, including Resolve's own error text. The tray menu's **Show last log**
opens it.

To restart everything by hand:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\Shiva\AppData\Local\DaVinciView\start-boot.ps1"
```

Hotkeys inside the listener: **F9** publish, **Ctrl+F9** probe Resolve,
**Ctrl+Alt+F9** publish a test chart, **Ctrl+Alt+R** reload the script,
**Ctrl+Alt+Q** pause / resume.

`Ctrl+Alt+Q` is a **toggle**, not a stop: press it once and F9 stops working (the
tray shows *PAUSED*), press it again and it works again. Nothing closes, so the
same key turns it back on. The paused state is written to
`%LOCALAPPDATA%\DaVinciView\hotkey.paused`, so a reload or a watchdog restart
comes back still paused. Run `start-all.ps1`, or use the tray menu's *Exit*, for a
real exit; *Exit* writes `hotkey.disabled` so the watchdog leaves it alone.

### Why there is a local boot shim

The real launcher and the AutoHotkey script both live on the WSL filesystem.
At login WSL is usually still starting, so PowerShell cannot read files from
`\\wsl.localhost\...` and AutoHotkey cannot parse its script. The results were
silent failures: the viewer came up, the hotkeys did not.

So Startup now runs `C:\Users\Shiva\AppData\Local\DaVinciView\start-boot.ps1`,
which is on the local disk. It wakes the distro, waits up to two minutes for the
share, then hands over to `start-all.ps1` on the share. The launcher copies
`hotkey.ahk` to `%LOCALAPPDATA%\DaVinciView\` and syntax-checks it before
starting it, so a broken script is reported instead of failing quietly.

Only the hotkey script needs to be local. It still calls the sender on the
share, and by that point WSL is up.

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

External scripting is already enabled (`System.Scripting.Mode = 1`), and
`fusionscript.dll` sits in the default location the module hardcodes, so nothing
needs configuring.

Verified against **Resolve 21.2.0.6** on a 4K project:

- `Project.ExportCurrentFrameAsStill("…\frame.tif")` returns a real
  **3840×2160, 16-bit, 3 samples/px, uncompressed** TIFF (49,766,400 pixel
  bytes) with the full node tree and NR baked in.
- Resolve writes **no ICC tag**, so the sender grafts the sRGB profile on by
  appending a new IFD — the pixel bytes are left bit-identical (verified by
  comparing all 49,766,400 bytes before and after).
- The gallery route (`GrabStill` + `ExportStills`) produces the same 16-bit
  TIFF and is kept as a fallback; the temporary still is deleted afterwards so
  your Gallery does not fill up.

### Keys

| Key | Action |
| --- | --- |
| **F9** | Export the current frame and publish it (fast path) |
| **Ctrl+F9** | Probe: report project, timeline, timecode and real bit depth without publishing |
| **Ctrl+Alt+F9** | Publish the synthetic test chart (no Resolve needed) |

`Ctrl+F9` is the one to reach for if a frame looks wrong — it prints exactly
what Resolve handed over, so you can see whether you got 16-bit and whether an
ICC profile was attached.

The test chart sits on **Ctrl+Alt+F9** deliberately: it is a modifier further
from F9 than Ctrl+Shift+F9 was, so you cannot replace a real graded frame with
a chart by accident. It renders at 3840×2160 to match the timeline, so the Air
does not jump scale when you switch between the chart and a real frame.

## The colour-management caveat

An exported still is **not** guaranteed to match Resolve's viewer. The viewer
applies the project's display transform; the export writes the graded values
plus the tag we add. On a `DaVinci YRGB` project the two usually agree, but a
viewing LUT or a mismatched output gamma will make the Air look different from
the LG.

Check it once with the probe output and the test chart. If they disagree, fix
the project's colour settings rather than the sender — a still cannot carry a
viewing LUT.


## Validate once

The dry-run chart already contains everything from the plan's step 4: a 21-step
grey ramp, saturated primaries/secondaries, procedural skin tones and a 1px
sharpness field. Compare it on the Air against the LG:

- Shadows lifted/crushed → gamma or tag problem.
- Skin or saturation off → profile/colour-management problem.
- Soft detail at 1:1 → scaling/DPR problem.

## Browser support

Safari is the only browser that decodes TIFF. So the sender writes two files:

| File | Size (4K) | For |
| --- | --- | --- |
| `latest.tif` | ~50 MB | **Safari** — the 16-bit master, colour-managed |
| `latest.png` | ~3–25 MB | Everything else (Chrome, Firefox, Edge, phones) |

The PNG is derived from the TIFF we already have, so there is no second Resolve
export and no second NR pass. It is 8-bit and carries an sRGB `iCCP` chunk.
Safari always takes the TIFF; every other browser is switched to the PNG
automatically. The HUD shows which one is on screen (`tif` or `png`).

Force either file with `?png=1` or `?tif=1` if you ever need to check.

Because a 16-bit sample is reduced by taking its high byte, the PNG differs
from the master by at most one 8-bit code value — verified on 20,000 sampled
pixels of a real frame.

History frames stay TIFF-only, so the PNG costs one extra file per publish,
not two per frame.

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
