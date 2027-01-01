# Q2 Pod website

The page at https://diamondbond.github.io/q2-pod/, published by the Pages workflow on each push to this `gh-pages` branch.

`index.html` is the page. `src/main.js` is the 3D Q2 and the page's script; build it into `app.js` with `npm install && npm run build`.

## DSE overview

The [DSE overview](index.html#dsp) compares Studio and Spatial. The waveform in `src/dsp.mjs` runs silently while visible and respects reduced motion.

### Archived headphone demo

“Side Street” is an original 20-second stereo loop made with OpenAI Sound for the former headphone demo.

**Original** used `audio/side-street.flac` with only a loudness adjustment. **DSE Studio** and **DSE Spatial** use the Q2 Pod firmware filter at 115% Stereo Width with Smart Width on, Dynamics on Low and Spectral Contrast set to Full range. See the measurement credits and adaptations for [Studio](audio/studio-notice.txt) and [Spatial](audio/spatial-notice.txt).

To refresh the renders, use [test/rooms.py](https://github.com/DiamondBond/q2-pod/blob/main/test/rooms.py) with the matching [room files](https://github.com/DiamondBond/q2-pod/tree/main/assets/surround).

1. Feed two copies of the original loop followed by its first 4,096 frames through `compile_filter`’s processor in one call per room. Use 48 kHz, room 4 for Studio or 3 for Spatial, flags `912 | (1 << 14)` and 1,024-frame blocks.
2. Keep 960,000 frames starting at frame 961,428 (zero-based). The first pass warms up the room. The extra 1,428 frames align the direct arrival with the original.
3. Measure integrated BS.1770 loudness for each loop, carrying filter state across the boundary. Apply `10 ** ((-22.05 - LUFS) / 20)` before encoding the rooms as 16-bit `side-street-studio.flac` and `side-street-spatial.flac`. The original demo applied a gain of 0.69166 to Original at playback. Check loudness, true peaks and alignment after decoding.

## Publications

`publications/index.html` lists the reports and guides. For a new Q2 guide, add its file to this branch and an `<li>` to the list, newest first.

The [DSE publications](https://diamondbond.github.io/dse/reference/publications/) page lists the Studio and Spatial study and the archived DSE 1.0 paper. Keep the DSE row here linked to the demo, specification and publications. Edit the reports in [libdse](https://github.com/DiamondBond/libdse/tree/main/docs/publications) and regenerate the DSE reference site.

The [Pages workflow](.github/workflows/pages.yml) builds the old `dse/` paths only in the published site. [The study redirect](src/study-moved.html) carries query parameters and bookmarks to DSE. Direct PDF and ZIP requests still return the original files from [the frozen site revision](https://github.com/DiamondBond/q2-pod/tree/403012e246d95d168dadd6c960873cf387b00eb4/dse). The build checks all three hashes before deploying.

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
