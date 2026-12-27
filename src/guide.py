"""Build the static reader from the same manual as the PDF, EPUB and Markdown."""
from itertools import cycle
import re
import shutil
import sys
from pathlib import Path

src = Path(__file__).resolve().parent
out = src.parent / "guide"
if len(sys.argv) != 2:
    sys.exit("usage: python3 src/guide.py PATH_TO_FIRMWARE_CHECKOUT")
repo = Path(sys.argv[1])
manual = (repo / "docs/manual/guide.html").read_text(encoding="utf-8")
body = manual[manual.index('<section class="chapter"'):manual.index("</body>")].strip()
# Print has a cover, page numbers and a diagram positioned in inches.
body = re.sub(r' style="page: ch\d+"|<div class="num">\d+</div>', "", body)
body, diagrams = re.subn(r'<div class="glance">.*?\n  </div>', lambda _: (src / "controls.svg").read_text(), body, flags=re.S)
if diagrams != 1:
    sys.exit("Check the control diagram in the manual")

# Leave one h1 for the guide title. Use the existing IDs for bookmarks and the contents.
body = re.sub(r"<(/?)h([123])\b", lambda m: f"<{m[1]}h{int(m[2])+1}", body)
links = []
for level, anchor, title in re.findall(r'<h([23]) id="([^"]+)"[^>]*>(.*?)</h[23]>', body):
    label = re.sub(r"<[^>]+>", "", title)
    if level == "2":
        if links:
            links.append("</details>")
        links.append(f'<details><summary>{label}</summary>')
        label = "Overview"
    links.append(f'<a href="#{anchor}">{label}</a>')
links.append("</details>")

# Keep pictures local so the reader needs no GitHub API or runtime fetch.
(out / "img").mkdir(parents=True, exist_ok=True)
for path in sorted(set(re.findall(r'src="../../(assets/[^"]+)"', body))):
    shutil.copyfile(repo / path, out / "img" / Path(path).name)
    body = body.replace(f'../../{path}', f'img/{Path(path).name}')
body = re.sub(r'<img src="img/(home-|now-playing)', r'<img width="375" height="320" loading="lazy" src="img/\1', body)
body = body.replace('<img src="img/dsp-panel.svg', '<img width="343" height="268" loading="lazy" src="img/dsp-panel.svg')


# Wide tables stack on phones. Keep the column name beside each value even without JS.
def label_table(match):
    table = match[0]
    headers = re.findall(r"<th>(.*?)</th>", table)
    if len(headers) < 3:
        return table
    labels = cycle(headers)
    return re.sub(r"<td>", lambda _: f'<td data-label="{next(labels)}">', table)


body = re.sub(r"<table.*?</table>", label_table, body, flags=re.S)
page = (src / "guide.html").read_text().replace("<!-- contents -->", "\n".join(links)).replace("<!-- chapters -->", body)
ids = re.findall(r'\bid="([^"]+)"', page)
missing = set(re.findall(r'href="#([^"]+)"', page)) - set(ids)
if missing or len(ids) != len(set(ids)) or "{{p:" in page:
    sys.exit(f"Check manual headings, duplicate IDs or unresolved links: {sorted(missing)}")
(out / "index.html").write_text(page, encoding="utf-8")
print(f"Wrote {out / 'index.html'} with {body.count('<h2 ')} chapters and {body.count('<h3 ')} topics.")
