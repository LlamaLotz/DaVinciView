# Publishing to Vercel (public preview page)

This mirrors the PNG to a public URL so anyone can see the current frame without
Tailscale or an SMB login. It is strictly an addition: the LAN viewer and the
16-bit TIFF the Air uses are unchanged, and F9 keeps working if any of this is
misconfigured.

```text
F9 -> sender -> latest.tif  -> LAN viewer (unchanged, 16-bit, Safari)
             -> latest.png  -> Vercel Blob -> static page on Vercel
```

## Why it is built this way

Two Vercel limits decide the shape:

* **Function responses cap at 4.5 MB.** A 50 MB TIFF cannot be served from a
  Function, so the public page always shows the 8-bit PNG.
* **A Function request body caps at 4.5 MB too**, and a 4K PNG sits on that
  line, which is why the upload goes straight to Blob rather than through one.

The page reads the manifest directly from the Blob host. That was checked rather
than assumed: a plain `GET` to the store returns `Access-Control-Allow-Origin: *`,
and a simple GET involves no preflight, so no rewrite or Function is needed. The
practical benefit is that deploying really is "import the repo, press Deploy" —
there is no server-side route to keep in sync, and therefore nothing to get
wrong. If the store is ever recreated, one constant in `public/index.html` and
the rewrite-free `vercel.json` are all that change.

The upload goes straight to Blob, never through a Function.

**The image gets a new filename on every press.** Blob's CDN keys its cache on
the pathname and ignores the query string (measured: distinct `?v=` values all
returned `HIT` with an identical `Age`). With a fixed `latest.png`, a freshly
uploaded frame could still be served as the previous one, so the page showed a
manifest newer than the picture it displayed — which is exactly why a new frame
used to need a manual refresh. Now each press uploads `latest-<epoch-ms>.png`, a
URL no cache has seen, so the first request is a direct hit on the real object.

Older frame images are pruned after each publish (keeping the four most recent),
so unique names do not accumulate storage.

**The manifest still has a 60-second floor.** Blob rewrites any smaller
`x-cache-control-max-age` to 60 — verified by requesting 0, 1 and 30 and getting
`max-age=60` back each time. So the public page can lag a new frame by up to a
minute, while the LAN viewer updates in about a second. That is a Vercel limit,
not a bug, and the page updates by itself; it does not need a reload.

## Cost

Hobby limits: 1 GB storage, 10 GB transfer, 2,000 uploads per month. Each press
uploads one image plus the manifest, and older images are pruned after each
publish (the four most recent are kept), so storage stays near four frames
rather than growing by one frame per press.

Each F9 press is 2 uploads, so roughly 1,000 presses a month fit the free tier.
Hobby is personal and non-commercial use only.

## One-time setup

This is done. The notes below are what it took, so it can be redone if the store
is ever recreated.

1. **Create a public Blob store** in the Vercel dashboard (Storage -> Blob ->
   Public). The host is `<store-id>.public.blob.vercel-storage.com`, where the
   store id is random — it is not a name you choose. Read it back from the
   response to an upload rather than assuming: `*.public.blob.vercel-storage.com`
   is wildcard DNS, so every name resolves and DNS proves nothing.

2. **Put the store id in the page.** `public/index.html` has one constant,
   `MANIFEST`, pointing at `<store>.public.blob.vercel-storage.com/latest.json`.
   The page fetches it directly; there is no rewrite and no Function.

3. **Import the repository and press Deploy.** No build settings to change: the
   root `vercel.json` already pins the framework to "Other"
   (`framework: null`) and sets `outputDirectory` to `public`. Do not set a Root
   Directory — leaving it at the repository root is what makes this work.

   That file has to live at the repo root: Vercel looks for `vercel.json` there,
   not inside the output directory. Only `public/` is served, so `app/` and the
   Resolve scripts are never reachable; `.vercelignore` is the second layer, and
   even a misconfigured project cannot upload the sender.

4. **Give the sender its token.** Create

   ```text
   %APPDATA%\DaVinciView\publish.json
   ```

   with:

   ```json
   {
     "token": "vercel_blob_rw_...",
     "png_name": "latest.png",
     "manifest_name": "latest.json"
   }
   ```

   A read-write token is required because the sender runs outside Vercel, where
   OIDC is not available. Keep this file out of version control; it is a secret.
   Environment variables `DVV_BLOB_TOKEN`, `DVV_BLOB_BASE` and `DVV_BLOB_API`
   override the file, which is useful for a one-off test.

   Write that file **without a BOM**. PowerShell's
   `Set-Content -Encoding UTF8` adds one, and although `blob.config()` now reads
   with `utf-8-sig` to tolerate it, a BOM was originally what made the mirror
   report "not configured" instead of failing loudly.

5. Press F9. `sender.log` records either
   `public mirror updated (2.2 MB)` or the reason it was skipped.

## Checking it works

The page shows a loader, then the frame with a HUD reading:

```text
01:08:29 · 01:08:29 TP  3840x2160  dpr 2.00  fit  67%  latest.png  8-bit preview  (master 16-bit)  01:00:11:12
```

The first clock is yours, the second is the ThinkPad's at capture time. If the
two agree, both machines are in the same timezone.

When a new frame arrives, the loader covers the download while the previous
frame stays on screen; the swap happens only after the new image has decoded, so
there is no black flash between frames. Blob's CDN will not cache the manifest
for less than 60 seconds, so a press can take up to a minute to appear. If
nothing has changed for 90 seconds the page adds a quiet *waiting for the
ThinkPad* note rather than looking frozen — that is the cache, not a fault.

If the page says *waiting for the first frame*, nothing has been published yet,
or the store id in `public/index.html` is wrong. Check the Blob host directly —
a `404` on `latest.json` means the store does not exist:

```text
https://<store-id>.public.blob.vercel-storage.com/latest.json
```

Note that `*.public.blob.vercel-storage.com` is wildcard DNS: every name resolves
to the same address, so a successful DNS lookup proves nothing. Only an object
request distinguishes a real store from a typo.

## What is public

Anyone with the URL can see the most recent frame. The page is `noindex`, and
the deployment URL is unguessable, but that is obscurity rather than access
control: if the link is shared, the frame is public. History frames are never
uploaded.
