"""Build a static gallery from a checked themes catalogue and the published ZIP URLs."""
from html import escape
from pathlib import Path
import re
import shutil
import sys

src = Path(__file__).resolve().parent
out = src.parent / "themes"
if len(sys.argv) != 3:
    sys.exit("usage: python3 src/themes.py PATH_TO_THEMES_CHECKOUT RELEASE_URLS.txt")
repo = Path(sys.argv[1])
releases = set(Path(sys.argv[2]).read_text().splitlines())
if not releases:
    sys.exit("Expected a list of published ZIP URLs")
(out / "img").mkdir(parents=True, exist_ok=True)

# The firmware has no catalogue rows for the themes it ships.
builtins = {
    "minimal": ("Minimal", "../img/home.png", "../img/now-playing.png"),
    "modern": ("Modern", "device/modern-home.png", "device/modern-playing.png"),
    "classic": ("Classic", "../img/classic-home.png", "../img/classic-now-playing.png"),
    "classic-modern": ("Classic Modern", "device/cm-home.png", "device/cm-playing.png"),
}
# Editorial picks. A new theme appears automatically, even before it has a caption.
featured = "tape-studio tape-glass core q2-prism q2-midnight vinyl-shelf after cupertino-32 carbon sorbet atelier marquee luminous-var unix dial vinyl-strobe winamp neo cassette classic bunny-bow".split()
categories = {
    "contemporary": "cupertino cupertino-32 atelier neo q2-midnight q2-prism core".split(),
    "retro": "walkman zune winamp luna-xp cassette tape-studio tape-glass".split(),
    "type": "oled terminus paper bunny-bow atelier sorbet marquee carbon".split(),
    "records": "cd-noir dial liquid-disc vinyl-strobe luminous-var vinyl-shelf carbon after monodeck".split(),
}
# The first firmware that shows a collection as its screenshots do, when that is after 2.0.8.
needs = {"vinyl-shelf": "2.1.0", "tape-studio": "2.1.7", "tape-glass": "2.1.7"}
captions = {
    "minimal": "Fine lettering and a small dot beside the selected row.",
    "modern": "A solid selection bar, coloured icons and square album covers.",
    "classic": "The familiar iPod menus, with a tilted cover and its reflection.",
    "classic-modern": "Classic menus with flat controls and Quick Settings.",
    "cupertino": "Inter lettering on charcoal, with a full-width Home menu and 39 px rows.",
    "cupertino-light": "Inter lettering on soft white, with a full-width Home menu and 39 px rows.",
    "cupertino-32": "Split Home puts album art beside the menu on charcoal. The 32 px rows fit nine entries on the Library menu.",
    "cupertino-32-light": "Split Home puts album art beside the menu on soft white. The 32 px rows fit nine entries on the Library menu.",
    "cupertino-32-wine": "A flat burgundy highlight with pale pink lettering and a matching arrow. Split Home keeps the 32 px menu rows.",
    "atelier": "Space Grotesk lettering, a vermilion tab and a geometric print on warm ivory.",
    "marquee": "Large Atkinson Hyperlegible lettering on midnight blue. Song details fill the width of the screen.",
    "carbon": "A dot matrix record, Doto lettering and a red indicator that changes when you pause.",
    "after": 'Five photos beside a torn paper menu. Your album cover spins on a brushed steel CD player inspired by <a href="https://after.band/music/">After’s music page</a>.',
    "sorbet-peach": "Two peaches and dark cherry lettering on cream.",
    "sorbet-pistachio": "A green sprig with orange berries on pale pistachio.",
    "sorbet-blueberry": "Blueberries with star-shaped centres on ice blue.",
    "sorbet-lavender": "Violet flower spikes and purple lettering on lilac.",
    "sorbet-bubblegum": "Pink and purple bubbles with a smiling face.",
    "dial": "Your album cover spins inside a charcoal dial. Choose from six colours in <b>Appearance → Accent</b>.",
    "dial-light": "Your album cover spins inside an ivory dial. Choose from six colours in <b>Appearance → Accent</b>.",
    "neo": "Blue on charcoal, with audio details below the album. Inspired by jackngzx’s Q2 Neo.",
    "neo-light": "Blue on white, with audio details below the album. Inspired by jackngzx’s Q2 Neo.",
    "q2-midnight": "Charcoal menus beside the playing cover, with twelve accents that carry into Quick Settings.",
    "q2-prism": "Smoked glass controls over the cover’s colours, with twelve accents and album art filling half of Home.",
    "q2-prism-light": "Glass controls over the cover’s colours on a pale page, with twelve accents and album art filling half of Home.",
    "core": "A blue highlight on charcoal. Split Home shows the cover and song beside the menu.",
    "core-light": "The same blue highlight on white, with dark text and a square cover.",
    "cd-noir": "A gunmetal CD player with a dark track display.",
    "cd-noir-light": "A cream CD player with a pale green track display.",
    "liquid-disc": "The cover spins at the centre of an iridescent record on a dark background. Split Home puts the cover beside the menu.",
    "liquid-disc-light": "An iridescent record on a pale background. Choose from 16 colours in <b>Appearance → Accent</b>.",
    "vinyl-strobe": "A charcoal turntable with orange controls. Inspired by FiiO Music.",
    "vinyl-strobe-light": "An ivory turntable with orange controls. Inspired by FiiO Music.",
    "monodeck": "Pixel lettering on black, with a spinning disc and a level meter for each channel.",
    "monodeck-light": "Pixel lettering on pale grey-green, with a spinning disc and a level meter for each channel.",
    "bunny-bow": "Pink pixel art and a rabbit with a bow.",
    "terminus": "Monochrome pixel lettering based on the Terminus font.",
    "oled": "White lettering on pure black, with type inspired by q2-coda.",
    "paper": "Black serif type on cream paper.",
    "zune": "Oversized lowercase lettering on black.",
    "walkman": "Orange accents on black.",
    "cassette": "A cream and brown tape deck.",
    "tape-studio-night": "Gold reels and a small square cover on a coffee-brown tape.",
    "tape-studio-studio": "A single reel beside an ivory label with the cover above the track title.",
    "tape-studio-chrome": "A chrome cassette with a blue stripe and a brushed steel surround.",
    "tape-studio-sunset": "A pink sunset behind the reels, with palm trees and a neon grid.",
    "tape-studio-lofi": "A paper mixtape with the cover clipped to the label.",
    "tape-studio-cyber": "A black shell with turquoise reels and a hanging ID card for the cover.",
    "tape-studio-herb": "Fern leaves and a postage stamp frame on an olive background.",
    "tape-studio-walkman": "A sports-yellow tape with black reels and a matching progress bar.",
    "tape-studio-dmg01": "A pale grey cartridge with a green display and a raspberry play mode button.",
    "tape-studio-braun": "An off-white deck with a perforated grille and orange details.",
    "tape-studio-blue": "A cyanotype drawing with fine white lines on a blue grid.",
    "tape-studio-obi": "A crimson cassette with gold reels, diagonal stripes and a narrow paper band.",
    "tape-glass": "Smoked charcoal with a cream label over the colours of your album cover.",
    "tape-glass-light": "The same smoked shell with a light background and dark menu text.",
    "tape-glass-reeded": "Vertical ribs in the clear shell catch the light around the reels.",
    "tape-glass-y2k": "Clear acrylic with a rainbow label and the cover on the right.",
    "tape-glass-skeleton": "A silver frame with cutouts that reveal the tape behind it.",
    "tape-glass-split": "A frosted left half and a dark translucent right half.",
    "tape-glass-ceramic": "White ceramic guides below the reels on a clear shell.",
    "luna-xp": "A blue title bar above a white desktop.",
    "winamp": "Bright green text in a midnight blue frame.",
    "luminous-var-black": "Silver lettering on black with a dark record and a fine silver rim.",
    "luminous-var-rose": "Pale pink lettering and a rose-coloured record on burgundy.",
    "luminous-var-stone": "Dark grey type and fine grooves on warm stone.",
    "luminous-var-noir": "Silver lettering on charcoal with a cool grey record.",
    "luminous-var-molten": "White lettering and a bright orange record on deep copper.",
    "luminous-var-sunlit": "Brown lettering and gold accents on ivory.",
    "luminous-var-solar": "Black lettering and a vivid yellow record on amber.",
    "vinyl-shelf-oak": "A black record behind the cover on an oak shelf, against a warm linen wall.",
    "vinyl-shelf-vienna": "A champagne gold record on a brass shelf, against burgundy panelling.",
    "vinyl-shelf-bluenote": "A dark record on a brass shelf, against navy slats.",
    "vinyl-shelf-sage": "A cream record on a light oak shelf, against sage panelling.",
    "vinyl-shelf-city": "A mint record on a teal shelf, against a cream wall.",
    "vinyl-shelf-sakura": "A pink record on a dusty rose shelf, against a soft blush wall.",
    "vinyl-shelf-chrome": "An ice-blue CD on a metal rail, against aluminium panels.",
    "vinyl-shelf-walnut": "An amber record on a dark shelf, against walnut planks.",
    "vinyl-shelf-brick": "An amber record on a warm wooden shelf, against dark brick.",
    "vinyl-shelf-rock": "A vermilion record on a steel shelf, against corrugated metal.",
    "vinyl-shelf-midnight": "A magenta record against purple acoustic hexagons.",
    "vinyl-shelf-acid": "An acid green record against concrete slabs.",
    "vinyl-shelf-bauhaus": "An ochre yellow record on a black shelf, against a concrete grey wall.",
    "vinyl-shelf-mist": "A white record on a frosted shelf, against an ice-blue wall.",
    "vinyl-shelf-bamboo": "A jade record on a bamboo shelf, against dark green shoji rails.",
    "vinyl-shelf-noir": "A silver record against slate Venetian blinds.",
    "unix-summer": "A sage title bar, clay accents and a miniature ASCII Q2.",
    "unix-cumulus": "Clouds and roses behind a pine green terminal.",
    "unix-shore": "A warm grey desktop with six muted colour swatches.",
    "unix-cirrus": "Cyan lettering on dark blue against the evening sky.",
    "unix-ice": "A small white terminal on a powder blue desktop.",
    "unix-foam": "A slate blue title bar above a breaking wave.",
    "unix-rose": "Rose lettering on white beside pink flowers.",
    "unix-pond": "Pink lettering on a black terminal against a pink desktop.",
    "unix-terrace": "A sand coloured title bar above a sunlit tiled roof.",
    "unix-ivy": "Pale borders around a dark green terminal against brick and ivy.",
    "unix-garden": "A lavender title bar and pastel accents over a garden wall.",
}

rows = {}
for line in (repo / "themes.list").read_text().splitlines():
    if line and not line.startswith("#"):
        key, version, level, name = re.split("  +", line, maxsplit=3)
        rows[key] = (version, level, name)


def image(path, side, title):
    width = 758 if side == "both" else 375
    return f'<img class="{side}" src="{path}" width="{width}" height="320" loading="lazy" alt="{escape(title)}">'


def cards(key):
    credit, link, bundle = "Q2 Pod", "", False
    variant_names = []
    groups = [k for k, items in categories.items() if key in items]
    looks = []
    spins = locked = False
    if key in builtins:
        name, home, playing = builtins[key]
        groups.append("built-in")
    else:
        version, level, name = rows[key]
        for line in (repo / "themes" / key / "theme.txt").read_text().splitlines():
            if line.startswith("author "):
                credit = line[7:]
            elif line.startswith("cover spin"):
                spins = True
            elif line.startswith("playing lock "):
                locked = True
            elif line.startswith("bundle "):
                bundle = True
                groups.append("paired")
            elif line.startswith("variant "):
                looks.append(line.split(" ", 2)[1:])
        if (level == "6") != bundle or (level == "5") != (bool(looks) and not bundle):
            sys.exit(f"Check the level and variants for {key}")
        if bundle:  # its first look is the default variant in dark mode, then the same in light mode
            dark, light = "Dark", "Light"
            if key in ("core", "tape-glass"):
                variant_names = [label for _, label in looks]
                dark, light = f"{variant_names[0]} (dark)", f"{variant_names[0]} (light)"
            looks = [("dark", dark), ("light", light), *looks[1:]]
        url = f"https://github.com/DiamondBond/q2-pod-themes/releases/download/{key}-{version}/{key}.zip"
        if url in releases:
            link = f'<a class="download" href="{url}">Download {escape(name)} ZIP</a>'
        else:
            print(f"No published ZIP for {key} {version}")
            link = '<span class="pending">Preview only</span>'

    author = "DiamondBond" if credit == "Q2 Pod" or credit.endswith("ported by Q2 Pod") else credit.split(", inspired by")[0]
    for i, (variant, label) in enumerate(looks or [("", "")]):
        # A bundle's dark look keeps the package id, so older links to it still open.
        slug = f"{key}-{variant}" if variant and (i or not bundle) else key
        title = f"{name} · {label}" if variant else name
        # A newer firmware capture can replace an older paired screenshot for this version.
        if key not in builtins:
            home, playing = (f"device/{slug}-{version}-{side}.png" for side in ("home", "playing"))
        if key in builtins or (out / home).exists():
            for path in (home, playing):
                if not (out / path).is_file():
                    sys.exit(f"Missing {path}")
            path = playing
            images = image(home, "home", title + " Home") + image(playing, "playing", title + " Now Playing")
        else:
            source = f"{key}/{variant}" if i else key
            path = f"img/{slug}.png"
            shutil.copyfile(repo / "screenshots" / f"{source}.png", out / path)
            images = image(path, "both", title + " Home and Now Playing")

        notes = []
        if slug in captions:
            notes.append(captions[slug])
        if ", inspired by " in credit:
            notes.append("Inspired by " + escape(credit.split(", inspired by ", 1)[1]) + ".")
        elif credit not in ("Q2 Pod", author):
            notes.append(escape(credit) + ".")
        if key in builtins:
            notes.append("Built in. Choose it in <b>Settings → System → Appearance → Theme</b>.")
        if key in ("cupertino", "cupertino-32"):
            if variant == "wine":
                notes.append("The menu and Quick Settings stay Wine in both modes. <b>Appearance → Accent</b> still changes playback progress and switches.")
            elif key == "cupertino-32":
                notes.append("<b>Follow Accent</b> is the default. Choose from 16 colours in <b>Appearance → Accent</b> to change the menu, Quick Settings and playback progress.")
            else:
                notes.append("Choose from 16 colours in <b>Appearance → Accent</b>. <b>Rose</b> is the default. <b>Wine</b> brings back the original dark highlight with white text. <b>Magenta</b> stands out more in Quick Settings.")
            if key == "cupertino-32":
                notes.append("Confirm <b>Restart</b> when you switch variants. Light Mode changes at once.")
                notes.append("Now Playing starts with the artwork on the <b>Left</b> and the track number and queue length above it.")
            else:
                notes.append("Now Playing starts <b>Centred</b>. Choose <b>Left</b> to see the track number and queue length. For this preview, turn off <b>Coloured Background</b> and <b>Fade Buttons</b>.")
            notes.append("Updates keep your saved layout. Change it in <b>Appearance → Now Playing → Layout</b>, then reopen Now Playing.")
        if key in ("atelier", "sorbet", "marquee", "carbon"):
            notes.append("For this look, turn off <b>Coloured Background</b> and <b>Fade Buttons</b> in <b>Appearance → Now Playing</b>.")
        if key == "after":
            notes.append("Turn on <b>Appearance → Reduce Motion</b> to keep the cover still.")
        elif spins and not locked:
            notes.append("For spinning artwork, choose <b>Appearance → Now Playing → Layout → Left</b>.")
        if key in ("neo", "oled", "terminus"):
            notes.append("For audio details, choose <b>Appearance → Now Playing → Layout → Left</b>.")
        if key == "q2-midnight":
            notes.append("This preview shows Q2 Pod 2.1.2. Earlier versions leave out the blur and raised controls.")
        if key == "unix":
            notes.append("For this terminal layout, choose <b>Appearance → Home Screen → Layout → Full</b>.")
        unit = "colours" if key == "core" else "variants"
        count = f'{len(variant_names)} {unit}' if variant_names else f'{len(looks)} {"looks" if bundle else "variants"}'
        tag = f'<span class="variants">{count}</span>' if looks else ""
        if key in builtins:
            tag = '<span class="included">Built-in</span>'
        # One download per package. Variant cards share the first card's instructions and link.
        package = ""
        if i == 0:
            if looks:
                what = "dark and light modes" if bundle else f"all {len(looks)} variants"
                if url in releases:
                    one = f'One {escape(name)} download includes {what}. Requires Q2 Pod {needs.get(key, "2.1.3" if bundle else "2.0.8")} or later.'
                else:
                    one = f'One {escape(name)} download will include {what}.'
                one += f' Choose <b>{escape(name)}</b> in <b>Appearance → Theme</b>, then switch in <b>Appearance → {"Light Mode" if bundle else "Variant"}</b>.'
                if variant_names:
                    one += f' For any of the {len(variant_names)} {unit}, select <b>Appearance → Variant</b> and confirm <b>Restart</b>. The default is {escape(variant_names[0])}.'
                elif bundle and len(looks) > 2:
                    one += f' Choose {" or ".join(f"<b>{escape(label)}</b>" for _, label in looks[2:])} in <b>Appearance → Variant</b>.'
                if key == "tape-studio":
                    one += ' Confirm <b>Restart</b> after choosing a tape. Night Espresso is the default. Split Home starts with <b>Full Cover</b> on.'
                if key == "tape-glass":
                    one += ' Choose one of seven colours in <b>Appearance → Accent</b>. To fill the right side of Split Home, turn on <b>Appearance → Home Screen → Full Cover</b>.'
                package = f'<div class="package"><p>{one}</p>{link}</div>'
            elif link:
                package = f'<div class="package">{link}</div>'
        desc = "".join(f"<p>{p}</p>" for p in notes)
        yield f'''<li data-id="{slug}" data-package="{key}" data-name="{escape(name)}" data-variant="{escape(label)}" data-categories="{' '.join(groups)}">
          <a class="preview" href="{path}"><span class="frame">{images}</span><strong>{escape(title)}</strong></a>
          <div class="meta"><span class="author">{escape(author)}</span>{tag}</div>
          <div class="notes">{desc}</div>{package}
        </li>'''


keys = list(builtins) + list(rows)
keys.sort(key=lambda key: featured.index(key) if key in featured else len(featured))
gallery = "\n        ".join(card for key in keys for card in cards(key))
page = (src / "themes.html").read_text().replace("<!-- themes -->", gallery)
(out / "index.html").write_text(page)
downloads = page.count('class="download"')
print(f"Wrote {len(keys)} themes, {page.count('data-package=')} previews and {downloads} downloads.")
