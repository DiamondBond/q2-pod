# Q2 Pod website

The page at https://diamondbond.github.io/q2-pod/, published from this `gh-pages` branch.

`index.html` is the page. `src/main.js` is the 3D Q2 and the page's script; build it into `app.js` with `npm install && npm run build`.

## Refresh the user guide

Edit the manual in the firmware checkout, `docs/manual/guide.html`. Preserve heading IDs for bookmarks. From this site checkout, run the following with the path to that checkout.

```sh
python3 src/guide.py ../q2-pod
python3 -m http.server 8000
```

Open [the local guide](http://localhost:8000/guide/) and check the chapter links, search, screenshots and narrow layout. Commit the generated `guide/index.html` and changed pictures in `guide/img/` with the site. The page reads locally without an API or JavaScript. Search and the collapsible mobile menu use `guide/guide.js`.

The web layout lives in `src/guide.html`, `src/controls.svg` and `guide/guide.css`. Regenerate after editing the template or control diagram. The landing page bundle is independent.
