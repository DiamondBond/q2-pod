(() => {
  const $ = selector => document.querySelector(selector)
  const gallery = $('#gallery')
  const dialog = $('#detail')
  if (!dialog.showModal) return

  const cards = Array.from(gallery.children).map(node => ({
    ...node.dataset, node, title: node.querySelector('strong').textContent,
    author: node.querySelector('.author').textContent,
    categories: node.dataset.categories.split(' '),
  }))
  const themes = cards.filter((c, i) => !i || c.package !== cards[i - 1].package)
  const authors = [...new Set(themes.map(c => c.author))].sort((a, b) => a.localeCompare(b))
  const collections = themes.filter(c => c.variant)
  const browse = Array.from($('#browse').children)
  const search = $('#search')
  const sort = $('#sort')
  const toggle = $('#toggle')
  const controls = $('.tools')
  const variants = key => cards.filter(c => c.package === key)
  const byId = id => cards.find(c => c.id === id)
  const byName = (a, b) => a.title.localeCompare(b.title, 'en', {numeric: true})
  let category = '', author = '', collection = '', visible = [], current

  function filterButton(parent, key, value, label) {
    const button = document.createElement('button')
    button.dataset[key] = value
    button.textContent = label
    parent.append(button)
    return button
  }
  function count(button, number) {
    const small = document.createElement('span')
    small.textContent = number
    button.append(small)
  }
  for (const button of browse) {
    const key = button.dataset.category
    button.dataset.label = button.textContent.trim()
    button.querySelector('svg').setAttribute('aria-hidden', 'true')
    count(button, themes.filter(c => !key || c.categories.includes(key)).length)
  }
  const noun = c => !c.categories.includes('paired') ? 'variant' : variants(c.package).length > 2 ? 'preview' : 'look'
  // A bundle with variants belongs in Collections as well as Light & dark.
  for (const c of collections.filter(c => noun(c) !== 'look')) {
    const button = filterButton($('#collections'), 'collection', c.package, c.name)
    count(button, variants(c.package).length)
  }
  for (const name of authors) {
    const button = filterButton($('#authors'), 'author', name, name)
    count(button, themes.filter(c => c.author === name).length)
  }
  const clean = s => s.toLowerCase().replace(/[-_·]/g, ' ')
  for (const card of cards) {
    const labels = browse.filter(b => card.categories.includes(b.dataset.category)).map(b => b.dataset.label)
    const description = Array.from(card.node.querySelectorAll('.notes p')).map(p => p.textContent)
    card.search = clean([card.title, card.author, card.author === 'DiamondBond' ? 'Q2 Pod' : '',
      ...labels, ...description].join(' '))
    const meta = card.node.querySelector('.meta')
    meta.querySelector('.author').remove()
    const by = filterButton(meta, 'author', card.author, card.author)
    by.setAttribute('aria-label', 'Themes by ' + card.author)
    meta.prepend(by)
    const tag = meta.querySelector('.variants')
    if (tag) {
      filterButton(meta, 'collection', card.package, tag.textContent)
      tag.remove()
    }
  }

  // A collection gets one tile until a visitor asks for its variants or finds a specific look.
  function render() {
    const terms = clean(search.value).trim().split(/\s+/)
    const inTitle = c => terms.every(word => clean(c.title).includes(word))
    // A search for “Dial Light” should pick that look even though both share the Light & dark label.
    const named = new Set(cards.filter(inTitle).map(c => c.package))
    const matches = c => named.has(c.package) ? inTitle(c) : terms.every(word => c.search.includes(word))
    visible = []
    for (const c of themes) {
      if (author && c.author !== author || category && !c.categories.includes(category)) continue
      if (collection && c.package !== collection) continue
      if (!c.variant) {
        if (matches(c)) visible.push(c)
      } else {
        const looks = variants(c.package)
        const found = looks.filter(matches)
        if (!collection && found.length === looks.length) visible.push(c)
        else visible.push(...found)
      }
    }
    if (sort.value === 'featured' && terms[0]) {
      // Show named looks such as Rose before a match in a caption such as “clouds and roses”.
      visible.sort((a, b) => Number(inTitle(b)) - Number(inTitle(a)))
    }
    if (sort.value === 'name') visible.sort(byName)
    if (sort.value === 'author') visible.sort((a, b) => a.author.localeCompare(b.author) || byName(a, b))
    gallery.replaceChildren(...visible.map(c => c.node))
    for (const c of visible) {
      if (!c.variant) continue
      const cover = !collection && variants(c.package).every(matches)
      c.node.classList.toggle('cover', cover)
      c.node.querySelector('.preview').href = cover ? '?collection=' + c.package : '?theme=' + c.id
      c.node.querySelector('strong').textContent = cover ? c.name : collection ? c.variant : c.title
    }
    const group = collections.find(c => c.package === collection)
    const selected = browse.find(b => b.dataset.category === category)
    const label = group ? group.name : category ? selected.dataset.label : ''
    const total = visible.length + (group ? ' ' + noun(group) : ' theme') + (visible.length === 1 ? '' : 's')
    $('#summary').textContent = [label, author, total].filter(Boolean).join(' · ')
    $('.results').hidden = !category && !author && !collection && !search.value
    $('#collection').hidden = !group
    $('#collection').replaceChildren()
    if (group) $('#collection').append(group.node.querySelector('.package').cloneNode(true))
    $('#empty').hidden = !!visible.length
    for (const btn of $('#filters').querySelectorAll('button')) {
      const data = btn.dataset
      const active = data.author === author || data.collection === collection ||
        data.category === category && (category || !collection && !author)
      btn.setAttribute('aria-pressed', !!active)
    }
    gallery.classList.toggle('home', $('input[name=screen]:checked').value === 'home')
  }

  function save(push = false) {
    const params = new URLSearchParams()
    if (category) params.set('category', category)
    if (collection) params.set('collection', collection)
    if (author) params.set('author', author)
    if (search.value) params.set('q', search.value)
    if (sort.value !== 'featured') params.set('sort', sort.value)
    if (gallery.classList.contains('home')) params.set('screen', 'home')
    if (current) params.set('theme', current.id)
    const modal = !!current && (push || history.state?.modal)
    history[push ? 'pushState' : 'replaceState']({modal}, '', params.size ? '?' + params : location.pathname)
  }
  function update(push = false) {
    toggle.setAttribute('aria-expanded', 'false')
    render()
    save(push)
    window.scrollTo(0, 0)
  }
  function reset() {
    category = collection = author = search.value = ''
  }
  function select(button) {
    const data = button.dataset
    if (data.collection) {
      reset()
      collection = data.collection
    } else if (data.author) {
      author = data.author === author ? '' : data.author
      if (collection || !button.closest('aside')) category = collection = search.value = ''
    } else if (data.category) {
      collection = ''
      category = data.category
    } else reset()
    update(!!collection)
  }
  search.addEventListener('input', () => update())
  sort.addEventListener('change', () => update())
  $('.switch').addEventListener('change', e => {
    gallery.classList.toggle('home', e.target.value === 'home')
    save()
  })
  for (const button of document.querySelectorAll('#filters button, .reset, .meta button')) {
    button.addEventListener('click', () => select(button))
  }
  toggle.onclick = () => toggle.setAttribute('aria-expanded', toggle.getAttribute('aria-expanded') !== 'true')
  document.addEventListener('click', e => {
    if (!controls.contains(e.target)) toggle.setAttribute('aria-expanded', 'false')
  })
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && toggle.getAttribute('aria-expanded') === 'true') {
      toggle.setAttribute('aria-expanded', 'false')
      toggle.focus()
    }
  })

  // Home and Now Playing are the left and right halves of a catalogue screenshot.
  function screen(side) {
    $('#screens').dataset.side = side
    for (const button of $('#screen-choice').children) {
      button.setAttribute('aria-pressed', button.value === side)
    }
  }
  $('#screen-choice').onclick = e => {
    if (e.target.value) screen(e.target.value)
  }
  function show(card) {
    current = card
    $('#title').textContent = card.title
    $('#credit').textContent = card.author
    const screens = $('#screens')
    screens.replaceChildren()
    for (const side of ['home', 'playing']) {
      const image = card.node.querySelector('.frame img.' + side + ', .frame img.both').cloneNode()
      image.loading = 'eager'
      image.alt = ''
      const figure = document.createElement('figure')
      figure.className = side
      const caption = document.createElement('figcaption')
      caption.textContent = side === 'home' ? 'Home' : 'Now Playing'
      figure.append(image, caption)
      screens.append(figure)
    }
    const info = $('#info')
    info.replaceChildren(card.node.querySelector('.notes').cloneNode(true))
    const pkg = variants(card.package)[0].node.querySelector('.package')
    if (pkg) info.append(pkg.cloneNode(true))
    if (card.variant && !collection) {
      const all = filterButton(info, 'collection', card.package, 'View all ' + card.name + ' ' + noun(card) + 's')
      all.onclick = () => {
        current = null
        dialog.close()
        reset()
        collection = card.package
        update()
      }
    }
    const index = visible.indexOf(card)
    $('#position').textContent = index < 0 ? '' : (index + 1) + ' / ' + visible.length
    $('#prev').disabled = $('#next').disabled = visible.length < 2 || index < 0
    if (!dialog.open) {
      screen($('input[name=screen]:checked').value)
      dialog.showModal()
    }
    dialog.scrollTop = 0
  }
  gallery.addEventListener('click', e => {
    const link = e.target.closest('.preview')
    if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return
    e.preventDefault()
    const card = byId(link.closest('li').dataset.id)
    if (card.node.classList.contains('cover')) select(card.node.querySelector('[data-collection]'))
    else {
      show(card)
      save(true)
    }
  })
  function step(direction) {
    if ($('#next').disabled) return
    show(visible[(visible.indexOf(current) + direction + visible.length) % visible.length])
    save()
  }
  $('#prev').onclick = () => step(-1)
  $('#next').onclick = () => step(1)
  dialog.onkeydown = e => {
    if (e.key === 'ArrowLeft') step(-1)
    if (e.key === 'ArrowRight') step(1)
  }
  function close() {
    if (history.state?.modal) history.back()
    else {
      current = null
      dialog.close()
      save()
    }
  }
  $('#close').onclick = close
  dialog.oncancel = e => { e.preventDefault(); close() }
  dialog.onclick = e => {
    if (e.target === dialog) {
      const rect = dialog.getBoundingClientRect()
      if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) close()
    }
    if (e.target.matches('.help')) {
      current = null
      dialog.close()
      save()
    }
  }

  function restore() {
    const p = new URLSearchParams(location.search)
    const card = byId(p.get('theme'))
    search.value = p.get('q') || ''
    category = browse.some(b => b.dataset.category === p.get('category')) ? p.get('category') : ''
    collection = collections.some(c => c.package === p.get('collection')) ? p.get('collection') : ''
    if (card?.variant && !collection && !search.value) collection = card.package
    author = authors.includes(p.get('author')) ? p.get('author') : ''
    sort.value = ['name', 'author'].includes(p.get('sort')) ? p.get('sort') : 'featured'
    const screen = p.get('screen') === 'home' ? 'home' : 'playing'
    $('input[value=' + screen + ']').checked = true
    render()
    if (card) show(card)
    else if (dialog.open) {
      const focus = current?.node.querySelector('.preview')
      current = null
      dialog.close()
      focus?.focus({preventScroll: true})
    }
  }
  for (const c of cards) {
    const link = c.node.querySelector('.preview')
    link.href = '?theme=' + c.id
  }
  window.addEventListener('popstate', restore)
  document.documentElement.classList.add('enhanced')
  controls.hidden = $('.toolbar').hidden = false
  restore()
})()
