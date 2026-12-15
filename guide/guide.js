const search = document.querySelector('#search');
const contents = document.querySelector('#contents');
const results = document.querySelector('#results');
const toggle = document.querySelector('#toggle');
const mobile = matchMedia('(max-width: 50rem)');
const plain = text => text.toLowerCase().replace(/wi[‐‑–— -]?fi/g, 'wifi').replace(/[‐‑–—-]/g, ' ').replace(/\s+/g, ' ').trim();

// Keep anchors, browser Find and text selection working across the whole book.
const topics = Array.from(document.querySelectorAll('main .chapter :is(h2,h3)[id]'), heading => {
  const id = heading.id;
  const link = document.createElement('a');
  link.href = '#' + id;
  link.append(...heading.childNodes);
  heading.append(link);
  const title = heading.textContent.trim();
  const body = heading.parentElement;
  const paragraphs = Array.from(body.querySelectorAll('p, li, tr, h4, pre'), p =>
    Array.from(p.childNodes, n => n.textContent).join(' ').replace(/\s+/g, ' ').trim());
  return {id, title, heading, paragraphs, text: plain([title, ...paragraphs].join(' ')),
          item: contents.querySelector('details a[href="#' + id + '"]')};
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

function findTopics() {
  const query = plain(search.value);
  if (!query) return clearPanel();
  const terms = query.split(' ');
  const matches = topics.filter(t => terms.every(word => t.text.includes(word)));
  function score(t) {
    return 2 * plain(t.title).includes(query) + Number(t.text.includes(query));
  }
  matches.sort((a, b) => score(b) - score(a));
  const list = results.querySelector('div');
  list.replaceChildren();
  for (const t of matches) {
    const a = document.createElement('a');
    a.href = '#' + t.id;
    a.textContent = t.title;
    const line = t.paragraphs.find(p => plain(p).includes(query)) ||
                 t.paragraphs.find(p => terms.every(word => plain(p).includes(word)));
    if (line) {
      const snippet = document.createElement('span');
      const start = Math.max(0, plain(line).indexOf(terms[0]) - 32);
      snippet.textContent = (start ? '…' : '') + line.slice(start, start + 110) + (line.length > start + 110 ? '…' : '');
      a.append(snippet);
    }
    list.append(a);
  }
  results.hidden = false;
  results.scrollTop = 0;
  results.querySelector('p').textContent = matches.length
    ? matches.length + (matches.length === 1 ? ' topic' : ' topics')
    : 'No topics found. Try a shorter phrase or a menu name.';
  showContents(false);
}

search.addEventListener('input', findTopics);
search.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !results.hidden) results.querySelector('a')?.click();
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
    if (!previous.contains(document.activeElement) && previous !== current?.item.closest('details'))
      previous.open = false;
  }
  active = current;
  if (!active) return;
  active.item.setAttribute('aria-current', 'location');
  const chapter = active.item.closest('details');
  chapter.open = true;
  if (!contents.hidden && !contents.contains(document.activeElement)) {
    const top = active.item.offsetTop - contents.offsetTop;
    if (top < contents.scrollTop || top + active.item.offsetHeight > contents.scrollTop + contents.clientHeight)
      contents.scrollTop = top - contents.clientHeight / 3;
  }
}

document.documentElement.classList.add('enhanced');
document.querySelector('#search-box').hidden = false;
showContents(false);
window.addEventListener('scroll', follow, {passive: true});
follow();
