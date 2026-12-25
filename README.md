# Q2 Pod website

The page at https://diamondbond.github.io/q2-pod/, published from this `gh-pages` branch.

`index.html` is the page. `src/main.js` is the 3D Q2 and the page's script; build it into `app.js` with `npm install && npm run build`.

## Headphone demo

“Side Street” is an original 20-second stereo loop made for this page with OpenAI Sound. Pressing Play loads the lossless track and the [firmware’s four-channel 48 kHz impulse response](https://github.com/DiamondBond/q2-pod/tree/2.1.1/assets/surround). See the [Realistic Surround credits](audio/surround-notice.txt) and [GPL v2 license](audio/surround-license.txt).

`src/dsp.mjs` matches the three mixes to the room alone at −21.85 LUFS, including the 2 dB of headroom in Q2 Pod 2.1.1. For a new recording, measure integrated loudness over the same loop at 48 kHz. Set the dry gain to `10 ** ((roomLUFS - dryLUFS) / 20)` and the width coefficient to `(10 ** ((wideLUFS - roomLUFS) / 10) - 1) / (1.5 ** 2 - 1)` using 150% for wide. Check the level and peaks at every 5% step. This demo stays below the firmware’s peak guard.

## Web emulator

“Try Q2 Pod in your browser” shows the [Q2 Web Emulator](https://github.com/lampsonlnguyen/q2-emulation) in a frame from its own site. The frame loads only when a reader opens the section. `#emulator` links to it already open.

## Refresh the user guide

Edit the manual in the firmware checkout, `docs/manual/guide.html`. Preserve heading IDs for bookmarks. From this site checkout, run the following with the path to that checkout.

```sh
python3 src/guide.py ../q2-pod
python3 -m http.server 8000
```

Open [the local guide](http://localhost:8000/guide/) and check the chapter links, search, screenshots and narrow layout. Commit the generated `guide/index.html` and changed pictures in `guide/img/` with the site. The page reads locally without an API or JavaScript. Search and the collapsible mobile menu use `guide/guide.js`.

The web layout lives in `src/guide.html`, `src/controls.svg` and `guide/guide.css`. Regenerate after editing the template or control diagram. The landing page bundle is independent.

## Refresh the theme browser

Use a checked themes checkout. The generator reads `themes.list`, the authors, pairings and variant names in `theme.txt`, and the screenshots. Give it the published asset URLs so a preview can go live before its ZIP.

```sh
gh api --paginate 'repos/DiamondBond/q2-pod-themes/releases?per_page=100' --jq '.[] | select(.draft == false) | .assets[].browser_download_url' > /tmp/q2-theme-releases.txt
python3 src/themes.py ../q2-pod-themes /tmp/q2-theme-releases.txt
python3 -m http.server 8000
```

Open [the local browser](http://localhost:8000/themes/). Check Home and Now Playing, a search, an author and each new collection on wide and narrow screens. Each collection has one card and one ZIP. A search can find any of its variants. After publishing a ZIP, refresh the asset list and rebuild to enable its button.

The template is `src/themes.html`. Featured order, categories and optional captions live in `src/themes.py`. The generator copies the paired screenshots into `themes/img/`. For a newer firmware preview, supply both 375 × 320 screens in `themes/device/` as `<id>-<version>-home.png` and `<id>-<version>-playing.png`. Commit the generated `themes/index.html` and its pictures with the site. Visitors need no access to the GitHub API.
