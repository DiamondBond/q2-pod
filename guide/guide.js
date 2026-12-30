const search = document.querySelector('#search');
const contents = document.querySelector('#contents');
const results = document.querySelector('#results');
const toggle = document.querySelector('#toggle');
const mobile = matchMedia('(max-width: 50rem)');

// Map common questions and Pod commands to the paragraph that answers them.
// The first column is a guide bookmark, the second is text in that section.
const keywords = [
  ['check-card', 'cannot read', 'fix card missing no mount mounting unmounted unreadable reading detect detected recognizing recognized recognised corrupt corrupted corruption damaged error showing updating'],
  ['check-card', 'format the card', 'formatting reformat backup'],
  ['check-card', 'fsck', 'fsck.vfat dosfsck file system'],
  ['check-card', 'chkdsk', 'checkdisk scandisk found.000'],
  ['restore', 'recovery package', 'unbrick bricked bootloop boot loop stuck logo recover recovery mode'],
  ['restore', 'Shanling Q2 firmware', 'uninstall downgrade rollback revert original stock firmware 1.39'],
  ['trouble', 'frozen', 'freeze freezes frozen crash crashed hung black screen dead hard reset force restart boot turn on charging'],
  ['trouble', 'switch Wi-Fi networks', 'wifi dlna switching connections crash crashes freeze reboot reboots'],
  ['trouble', 'song is missing', 'missing songs tracks music disappeared showing'],
  ['trouble', 'update does not install', 'update failed installation error'],
  ['trouble-sound', 'artwork is missing', 'missing gray disc blank covers'],
  ['trouble-sound', 'prepares artwork', 'crash reboot loop'],
  ['trouble-sound', 'no sound', 'silent audio output headphones usb earbuds speaker'],
  ['trouble-sound', 'usb driver', 'usb dac driver windows'],
  ['trouble-sound', 'Bluetooth breaks up', 'bluetooth stuttering skipping dropouts cutting out'],
  ['trouble-sound', 'Spotify does not pair', 'spotify pairing failed device showing found'],
  ['bt', 'pair new headphones', 'bluetooth pair pairing paired connect connecting airpods earbuds headset'],
  ['apps', 'Home Tunnel', 'wireguard vpn remote home servers'],
  ['bt-settings', 'Bluetooth Options', 'bluetooth options'],
  ['bt-settings', 'Hide Track Info', 'bluetooth privacy car song titles metadata'],
  ['bt-settings', 'auto reconnect', 'automatic connection auto connect stop disable reconnecting switching devices'],
  ['bt-settings', 'control device volume', 'low volume quiet speaker absolute volume'],
  ['bt-settings', 'receive audio', 'echo show receiver phone speaker'],
  ['airpods', 'noise cancellation', 'anc transparency'],
  ['power', 'the q2 shuts down', 'battery drain draining life screen off overnight'],
  ['charging', 'charge limit', 'charging stops 80 percent'],
  ['scrobble', 'scan the code', 'link lastfm qr code display error'],
  ['scrobble', 'a scrobble is', 'scrobble scrobbling'],
  ['scrobble', 'save a plain', 'scrobble.ini missing uploads'],
  ['scrobble', 'incorrect clock', 'scrobbles uploading failed'],
  ['scrobble-options', 'own Last.fm', 'lastfm api key secret'],
  ['spinstall', 'wi-fi network', 'spotify connect connecting login pairing setup librespot'],
  ['spdl', 'download playlist', 'spotify offline download'],
  ['import', 'm3u', 'm3u _explaylist_data import playlist'],
  ['playlists', 'the middle cover', 'playlist covers coverflow remembers position rename'],
  ['playlists', 'new playlist', 'playlist create edit'],
  ['playlists', 'repair playlist', 'fix broken repair moved'],
  ['ratings', 'five hearts', 'favorites loved rating stars'],
  ['tagging', 'uses your tags', 'metadata id3 tagging'],
  ['tagging', 'album artist', 'duplicate albums split twice compilation'],
  ['addmusic', 'Reading folders', 'scan stuck scanning reading folders zero 0 limit'],
  ['update', 'allow extra time', 'first scan slow rescan japanese names kana'],
  ['addmusic', 'full scan', 'rescan rebuild database refresh library'],
  ['addmusic', 'database.ignore', 'exclude ignore hide folders'],
  ['addmusic', 'wi-fi file transfer', 'wireless upload music wifi transfer'],
  ['library-search', 'release to search', 'search find songs'],
  ['library-search', 'Tap a key', 'wheel typing keyboard search'],
  ['queue', 'Restore Previous Queue', 'restore previous queue return resume undo playlist'],
  ['powerset', 'Sleep Timer', 'sleep timer countdown minutes duration'],
  ['browse', 'Browse Hi-Res songs', 'hires hi-res high resolution'],
  ['cf', 'each remember the last cover', 'coverflow remember last position reopen opens reset first album artist playlists rated highlighted'],
  ['cf', 'embedded art', 'album art cover.jpg folder.jpg artwork'],
  ['essentials', 'six controls', 'basics buttons gotchas clickwheel hidden controls'],
  ['menus', 'Line Out automatically bypasses', 'line out lineout output options bypass'],
  ['np', 'point in the song', 'seek scrubbing fast forward rewind'],
  ['book-chapters', 'files without drm', 'm4b chapters'],
  ['eq', 'parametric', 'peq equalizer equaliser'],
  ['eqgear', 'save editor preset', 'headphone preset gain presets save'],
  ['eqgear', 'Presets row below DSE', 'save eq dse preset headphone iem'],
  ['eqimport', 'autoeq', 'autoeq apo presets'],
  ['dsp', 'Connect headphones or IEMs', 'advanced recommended dsp pipeline headphone setup settings processing order'],
  ['dse', 'Lower the volume', 'enable disable power bypass toggle surround limiter headroom quieter loud peaks'],
  ['dse', 'Studio keeps vocals', 'listening room studio spatial realistic surround adaptive reflections'],
  ['dse', 'turn the wheel or drag', 'stereo width widen wider narrow soundstage soundfield'],
  ['dse', 'Auto adjusts width', 'smart width auto centre bass adaptive shuffle'],
  ['dse', 'start of a drum hit', 'dynamics auto low high punch transients cymbals'],
  ['dse', 'Spectral Contrast', 'spectral contrast full range presence'],
  ['channels', 'pauses Crossfeed', 'crossfeed paused resume switch'],
  ['hide', 'old Hide', 'hide favorites hidden library rows'],
  ['appearance', 'minimal', 'themes skins change custom'],
  ['appearance', 'startup screen', 'boot animation gif'],
  ['display', 'screen off time', 'screensaver timeout'],
  ['lock-settings', 'wallpapers', 'lockscreen wallpaper background picture'],
  ['apps', 'app store', 'appstore apps app store'],
  ['install', 'download', 'install firmware update.tar download latest'],
  ['rockbox', 'different player', 'rockbox dual boot'],
  ['update', 'network update', 'firmware upgrade ota network update'],
  ['reset', 'export settings', 'backup preferences save settings'],
  ['help', 'bug report', 'report issue bug crash log'],
  ['downloads', 'PDF', 'manual userguide pdf'],
  ['settings-controls', 'Shortcut Gesture', 'shortcut gesture centre return'],
  ['sound-shortcuts', 'choose DSP Panel', 'dsp panel sound panel audio shortcuts'],
  ['sound-shortcuts', 'Toggle DSE turns', 'toggle dse surround'],
  ['sound-shortcuts', 'Tap Smart Width', 'hold smart width slider dsp panel'],
  ['menus', 'press and release', 'qs'],
  ['menus', 'tap wi-fi', 'wifi settings network'],
  ['system-settings', 'network services', 'network services'],
  ['system-settings', 'install languages', 'language fonts characters missing text'],
  ['tips', 'wheel too fast', 'tips wheel sensitivity']
];

function plain(text) {
  return text.toLowerCase().replace(/['’]/g, '').replace(/[^\p{L}\p{N}]+/gu, ' ').trim()
    .replace(/\bwi fi\b/g, 'wifi').replace(/\blast fm\b/g, 'lastfm')
    .replace(/\bcoverflow\b/g, 'cover flow').replace(/\blockscreen\b/g, 'lock screen')
    .replace(/\bauto eq\b/g, 'autoeq')
    .replace(/\busb c\b/g, 'usb').replace(/\bauto connect\b/g, 'auto reconnect')
    .replace(/\bair pods\b/g, 'airpods').replace(/\bbt\b/g, 'bluetooth')
    .replace(/\b(?:micro ?sd|sdcard|tf)\b/g, 'sd').replace(/\bfavourite/g, 'favorite')
    .replace(/\b(?:album|cover) art\b/g, 'artwork')
    .replace(/\bcentre\b/g, 'center').replace(/\bvisualiser/g, 'visualizer');
}

// Keep anchors, browser Find and text selection working across the whole book.
const topics = Array.from(document.querySelectorAll('main .chapter :is(h2,h3)[id], #downloads h2'), heading => {
  const id = heading.id || heading.parentElement.id;
  const link = document.createElement('a');
  link.href = '#' + id;
  link.append(...heading.childNodes);
  heading.append(link);
  const title = heading.textContent.trim();
  // Chapter introductions sit beside the heading wrapper, above the first section.
  const rows = heading.closest('.opener')
    ? heading.closest('.chapter').querySelectorAll(':scope > p')
    : heading.parentElement.querySelectorAll('p, li, tr, h4, pre');
  const paragraphs = Array.from(rows, row => {
    const line = (row.matches('tr') ? Array.from(row.cells, cell => cell.textContent).join(' · ') : row.textContent)
      .replace(/\s+/g, ' ').trim();
    return {line, text: plain(line), keys: ''};
  });
  for (const [anchor, phrase, aliases] of keywords) {
    if (anchor !== id) continue;
    const target = plain(phrase);
    const p = paragraphs.find(p => p.text.includes(target)) || paragraphs[0];
    if (p) p.keys += ' ' + plain(aliases);
  }
  const name = plain(title);
  const text = [name, ...paragraphs.map(p => p.text + p.keys)].join(' ');
  return {id, title, name, heading, paragraphs, text,
          item: contents.querySelector('a[href="#' + id + '"]')};
});

function showContents(open) {
  contents.hidden = !results.hidden || (mobile.matches && !open);
  toggle.hidden = !mobile.matches;
  toggle.setAttribute('aria-expanded', String(!contents.hidden));
  toggle.textContent = contents.hidden && results.hidden ? 'Contents' : 'Close';
}

function clearPanel(open = false) {
  search.value = '';
  results.hidden = true;
  showContents(open);
}

// Match the start of a word while typing, never the middle of an unrelated word.
function has(text, term) {
  return text.startsWith(term) || text.includes(' ' + term);
}

function exact(text, phrase) {
  return (' ' + text + ' ').includes(' ' + phrase + ' ');
}

const fillers = new Set(`a an the how do does i my can cant cannot wont doesnt isnt is are to why what where
  on in for with q2 pod please not up while after at could would`.split(/\s+/));

function findTopics() {
  const query = plain(search.value.replace(/^!guide\s+/i, '').replace(/\bv?\d+\.\d+\.\d+\b/gi, ''));
  if (!query) {
    results.hidden = true;
    return showContents(false);
  }
  const words = query.split(' ');
  const terms = words.filter(w => !fillers.has(w));
  if (!terms.length) terms.push(...words);
  // Only relax a longer question when no topic covers all its meaningful words.
  const matches = [];
  let required = terms.length >= 3 ? terms.length - 1 : terms.length;
  for (const topic of topics) {
    const count = terms.filter(term => has(topic.text, term)).length;
    if (count < required) continue;
    if (count > required) {
      required = count;
      matches.length = 0;
    }
    // Prefer an exact heading, then words together in an answer or its keywords.
    let score = topic.name === query ? 50 : exact(topic.name, query) ? 4 : 0;
    for (const term of terms) if (exact(topic.name, term)) score += 2;
    let line, best = 0;
    for (const p of topic.paragraphs) {
      let rank = exact(p.text, query) ? 3 : 0;
      for (const term of terms) {
        if (has(p.text, term)) rank++;
        if (exact(p.keys, term)) rank += 7;
      }
      if (rank > best) {
        best = rank;
        line = p;
      }
    }
    matches.push({id: topic.id, title: topic.title, score: score + best, line});
  }
  matches.sort((a, b) => b.score - a.score);
  const list = results.querySelector('div');
  list.replaceChildren();
  for (const t of matches) {
    const a = document.createElement('a');
    a.href = '#' + t.id;
    a.textContent = t.title;
    a.dataset.match = t.id;
    if (t.line) {
      const {line, text} = t.line;
      const snippet = document.createElement('span');
      const offset = text.indexOf(query);
      const start = offset > 145 ? line.lastIndexOf(' ', offset - 25) + 1 : 0;
      snippet.textContent = (start ? '…' : '') + line.slice(start, start + 160) + (line.length > start + 160 ? '…' : '');
      a.append(snippet);
    }
    list.append(a);
  }
  results.hidden = false;
  results.scrollTop = 0;
  const status = results.querySelector('p');
  if (matches.length) {
    status.textContent = (required < terms.length ? 'Closest matches · ' : '') +
      matches.length + (matches.length === 1 ? ' topic' : ' topics');
  } else {
    status.textContent = 'No topics found. Try a shorter phrase or a menu name.';
    for (const id of ['trouble', 'trouble-sound', 'help']) {
      const link = contents.querySelector('a[href="#' + id + '"]').cloneNode(true);
      link.removeAttribute('aria-current');
      list.append(link);
    }
  }
  showContents(false);
}

search.addEventListener('input', findTopics);
search.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.isComposing && !results.hidden) results.querySelector('a[data-match]')?.click();
});
toggle.addEventListener('click', () => clearPanel(contents.hidden && results.hidden));
mobile.addEventListener('change', () => showContents(false));
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && (e.target.closest('aside') || !results.hidden || (mobile.matches && !contents.hidden))) {
    clearPanel();
    if (mobile.matches) toggle.focus();
    else search.focus();
  }
});
document.addEventListener('click', e => {
  if (e.target.closest('a[href^="#"]') || (mobile.matches && !e.target.closest('aside'))) {
    clearPanel();
    search.blur();
  }
});

// Follow a bookmark or a scroll without moving keyboard focus out of the text.
let active;
function follow() {
  const edge = document.querySelector('header').offsetHeight + (mobile.matches ? 110 : 50);
  let current;
  for (const topic of topics) {
    if (topic.heading.getBoundingClientRect().top > edge) break;
    current = topic;
  }
  if (current === active) return;
  if (active) {
    active.item.removeAttribute('aria-current');
    const previous = active.item.closest('details');
    if (previous && !previous.contains(document.activeElement) && previous !== current?.item.closest('details'))
      previous.open = false;
  }
  active = current;
  if (!active) return;
  active.item.setAttribute('aria-current', 'location');
  const chapter = active.item.closest('details');
  if (chapter) chapter.open = true;
  if (!contents.hidden && !contents.contains(document.activeElement)) {
    const top = active.item.offsetTop - contents.offsetTop;
    if (top < contents.scrollTop || top + active.item.offsetHeight > contents.scrollTop + contents.clientHeight)
      contents.scrollTop = top - contents.clientHeight / 3;
  }
}

document.documentElement.classList.add('enhanced');
document.querySelector('#search-box').hidden = false;
if (!location.hash) search.value = new URLSearchParams(location.search).get('q') || '';
findTopics();
window.addEventListener('scroll', follow, {passive: true});
follow();
