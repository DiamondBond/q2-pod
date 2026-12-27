# Q2 Pod website

The page at https://diamondbond.github.io/q2-pod/, published from this `gh-pages` branch.

`index.html` is the page. `src/main.js` is the 3D Q2 and the page's script; build it into `app.js` with `npm install && npm run build`.

## Headphone demo

“Side Street” is an original 20-second stereo loop made for this page with OpenAI Sound. Pressing Play loads the lossless track and the [firmware’s two four-channel 48 kHz impulse responses](https://github.com/DiamondBond/q2-pod/tree/main/assets/surround), DSE 1.0 (`surround-48000.wav`) and DSE X (`room-x-48000.wav`). See the credits for [Realistic Surround](audio/surround-notice.txt) and [DSE X](audio/room-notice.txt), and the [GPL v2 license](audio/surround-license.txt).

`src/dsp.mjs` plays the three mixes: Original, DSE 1.0 and DSE X. Both DSE mixes run Smart Width at 115% and Dynamics on Low in `audio/dse.js` before the room, as the player does. These settings are fixed. All three mixes play at −22.05 LUFS, about 4 dB louder than the player’s 6 dB of headroom would give, because this loop is quiet. For a new recording or room, measure the integrated loudness of each mix over the same loop at 48 kHz, on its second pass so the room’s decay is included. Set each gain in `gains` to `10 ** ((-22.05 - LUFS) / 20)`. Check that the peaks stay below the firmware’s limiter, which this demo leaves out.

`dse/diamond-sound-engine.pdf` is a copy of the [white paper in the firmware repository](https://github.com/DiamondBond/q2-pod/tree/main/docs/dse). Change it there and copy it here.

## Publications

`publications/index.html` lists the reports and guides. For a new one, add its file to this branch and an `<li>` to the list, newest first.

## Web emulator

“Try Q2 Pod in your browser” opens the [Q2 Web Emulator](https://github.com/lampsonlnguyen/q2-emulation) in a new tab, from its own site. `#emulator` links to the row.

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
