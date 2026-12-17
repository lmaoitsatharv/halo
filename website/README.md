# Halo website

Source for [halo-music-companion.vercel.app](https://halo-music-companion.vercel.app). This is a buildless static site. The Windows app source is in the repository's `halo/` folder; the ready-to-run Windows download is on [Releases](https://github.com/lmaoitsatharv/halo/releases/latest).

## Local preview

From the repository root:

```sh
python -m http.server 4173 --bind 127.0.0.1 --directory website
```

Open http://127.0.0.1:4173. Vercel injects its analytics endpoint only on deployments; that endpoint is not provided by this local static server.

`site-config.js` sets the repository and direct Windows ZIP links. Keep download links pointed at a published release asset.

## What the page is

One page played like a five-track playlist, in the app's gallery-wall look: 01 The light, 02 The words, 03 The rooms (the wall dims to after hours), 04 Mini player, 05 Get Halo. The dark bar at the bottom is the page's handset: its chips list the tracks, previous and next step through them, and the round key pauses the page's motion. Each track tints the light with Halo's own colours for that track's cover.

- `index.html`, `site.css` and `site.js` are the whole page. It reads and downloads without JavaScript, and follows the device's reduced-motion setting.
- The glowing edge around the monitor at the top is drawn by the page. Every window, room and mini player image is a real capture of Halo in its visual demo, playing one of five original covers painted in code (rooms at 1600x900, mini players at twice their real size). Nothing is mocked up. The capture scripts are kept with the developer's local test files, not in this repository.
- Motion is transform and opacity only. The edge light turns on the GPU, and song colours fade instead of jumping. Where the browser supports scroll-driven animations, the sections move in 3D as you scroll: the monitor leans back, the window swings out, and the mini players open on hinges. On wide screens the rooms stand on a 3D wheel: it spins in as you scroll to it, turns on to the next room every few seconds while in view, and can be grabbed and spun (it settles on the nearest room).
- When a room or style is added to Halo, capture it the same way, add it to the room list in `index.html` and to `roomAlts` in `site.js`. The wheel builds itself from the room list.

## Browser check

Install Playwright in a separate tools folder so it stays outside the published site:

```sh
npm install --prefix .staging/website-test-tools --no-save playwright@1.62.1
```

On Windows PowerShell, from the repository root:

```powershell
$env:NODE_PATH = "$PWD/.staging/website-test-tools/node_modules"
$env:HALO_BROWSER_CHANNEL = "msedge"
node tests/test_website.cjs
# Or check a deployed copy:
node tests/test_website.cjs https://halo-music-companion.vercel.app
```

The test checks the song light, the prints on the monitor, the handset, the room picker (click and arrow keys), the pause key, reduced motion, links from `site-config.js`, that every image loads, the phone layout, and reading without JavaScript.

## Deployment

Use `website` as the Vercel root directory with the **Other** framework preset. No build command is required. Link to the intended existing project, stage and test the production deployment before assigning its production domains. Do not commit `.vercel`, environment files or credentials.
