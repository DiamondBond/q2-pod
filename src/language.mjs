// The option values are also the filenames. Match script and regional variants before the base language.
export function matchLanguage(tags, choices) {
  for (const tag of tags) {
    const code = tag.toLowerCase().replace(/_/g, '-');
    const exact = choices.find((v) => v.toLowerCase() === code);
    if (exact) return exact;
    const [base, ...parts] = code.split('-');
    if (base === 'zh') {
      if (parts.includes('hans')) return 'zh-CN';
      return parts.some((p) => ['tw', 'hk', 'mo', 'hant'].includes(p)) ? 'zh-HK' : 'zh-CN';
    }
    if (base === 'pt') return parts.includes('br') ? 'pt-BR' : 'pt-PT';
    if (base === 'ca' && parts.includes('valencia')) return 'ca-valencia';
    if (base === 'no') return 'nb';
    if (choices.includes(base)) return base;
  }
}

// {1} keeps the first inline element. {1:words} translates its label, leaving the link or markup in HTML.
function translate(el, text) {
  if (el.matches('meta')) el.content = text;
  else if (el.matches('img')) el.alt = text;
  else if (el.hasAttribute('aria-label')) {
    el.setAttribute('aria-label', text);
    if (el.hasAttribute('placeholder')) el.placeholder = text;
  } else {
    const children = [...el.children];
    const parts = text.split(/(\{\d+(?::[^{}]+)?\})/).map((part, i) => {
      if (i % 2 === 0) return part;
      const [, n, label] = part.match(/^\{(\d+)(?::(.+))?\}$/);
      const child = children[n - 1];
      if (label) child.textContent = label;
      return child;
    });
    el.replaceChildren(...parts);
  }
}

// Only follow a shared link through a layout change if the reader is still at that section.
export function keepSection() {
  const target = document.querySelector(':target');
  if (!target) return;
  const margin = parseFloat(getComputedStyle(target).scrollMarginTop);
  if (Math.abs(target.getBoundingClientRect().top - margin) < 2) {
    requestAnimationFrame(() => target.scrollIntoView({ behavior: 'instant' }));
  }
}

export async function language() {
  const select = document.querySelector('#language');
  const choices = [...select.options].map((o) => o.value);
  const url = new URL(location.href);
  const key = 'q2-pod-language';
  let saved;
  try { saved = localStorage.getItem(key); } catch { /* storage disabled */ }
  let lang = matchLanguage([url.searchParams.get('lang'), saved, ...navigator.languages].filter(Boolean), choices) || 'en';
  let words = {};
  if (lang !== 'en') {
    try {
      const response = await fetch(`lang/${lang}.json`);
      if (!response.ok) throw new Error(response.status);
      words = await response.json();
    } catch {
      lang = 'en'; // A missing translation must leave the installation instructions available.
    }
  }
  keepSection();
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr';
  for (const el of document.querySelectorAll('[data-t]')) {
    const text = words[el.dataset.t];
    if (text) translate(el, text);
  }
  select.value = lang;
  document.querySelector('#language-name').textContent = select.selectedOptions[0].textContent;
  select.parentElement.hidden = false;
  select.addEventListener('change', () => {
    try { localStorage.setItem(key, select.value); } catch { /* the URL still works */ }
    const next = new URL(location.href);
    next.searchParams.set('lang', select.value);
    location.assign(next);
  });
  return words;
}
