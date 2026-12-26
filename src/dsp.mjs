// One loop feeds all three mixes. Keep the room running while listening to the original
// so switching back has the same timing and reflections as uninterrupted playback.
export function headphoneMix(ctx, source, impulse, output) {
  const dry = ctx.createGain(), wet = ctx.createGain(), width = ctx.createGain();
  source.connect(dry).connect(output);

  // Smart Width in stereo.c: a high shelf lifts the side signal around 150 Hz, by
  // 1.5 times at 150%. Add only what the shelf adds, before the room. L and R get
  // equal and opposite amounts, so a sound in the centre stays as it is.
  const room = ctx.createConvolver();
  const split = source.connect(ctx.createChannelSplitter(2));
  const flip = () => new GainNode(ctx, {gain: -1});
  const side = ctx.createGain();
  split.connect(side, 0);
  split.connect(flip(), 1).connect(side);
  side.connect(new BiquadFilterNode(ctx, {type: 'highshelf', frequency: 150, gain: 20 * Math.log10(1.5)})).connect(width);
  side.connect(flip()).connect(width);
  const pair = ctx.createChannelMerger(2);
  width.connect(pair, 0, 0);
  width.connect(flip()).connect(pair, 0, 1);
  source.connect(room);
  pair.connect(room);

  room.normalize = false;
  room.buffer = impulse; // LL, LR, RL, RR, with the gains from Q2 Pod's surround.c
  // Match the 2 dB of headroom in surround.c and keep the original level-matched.
  // The loop stays below the peak limiter even at 150%.
  const headroom = .7943;
  const trim = new GainNode(ctx, {gain: headroom * 44100 / 48000});
  room.connect(trim).connect(wet).connect(output);

  let first = true;
  return (mode, percent) => {
    const now = ctx.currentTime;
    // Match Side Street to the room alone at every width.
    const extra = mode === 'wide' ? percent / 100 - 1 : 0;
    const gain = 1 / Math.sqrt(1 + .105871 * extra + .049809 * extra * extra);
    const levels = [mode === 'dry' ? headroom * .88356 : 0, mode === 'dry' ? 0 : gain, extra];
    [dry, wet, width].forEach(({gain}, i) => {
      if (first) gain.value = levels[i];
      else gain.setTargetAtTime(levels[i], now, .005);
    });
    first = false;
  };
}

// Two bundles of curves respond to the music and open out with the width setting.
function field(canvas, room, percent, time, energy) {
  const g = canvas.getContext('2d');
  const span = room ? .66 + (percent - 100) / 150 : .40;
  g.clearRect(0, 0, 960, 440);
  g.globalCompositeOperation = 'lighter';
  g.lineWidth = 1.8;
  for (const ear of [-1, 1]) {
    const colour = g.createLinearGradient(480, 0, 480 + ear * 450, 0);
    colour.addColorStop(0, '#576abe70');
    colour.addColorStop(.65, !room ? '#9dbaec98' : ear < 0 ? '#69aeffa8' : '#a591ffa8');
    colour.addColorStop(1, '#6b9ffe10');
    g.strokeStyle = colour;
    for (let n = 0; n < 24; n++) {
      g.beginPath();
      const turn = n / 24;
      for (let x = -1; x <= 1.005; x += .01) {
        const a = x * ear;
        const envelope = Math.exp(-5 * (a - span * .6) ** 2) * (1 - a * a);
        const y = Math.sin(6 * a + turn * 3 + time) + .35 * Math.sin(10 * a - time * 1.4 + ear + 5 * turn);
        g.lineTo(480 + 478 * x, 220 + (148 + energy * 36) * envelope * y);
      }
      g.stroke();
    }
  }
}

export function listeningDemo() {
  const deck = document.querySelector('.listening');
  const find = selector => deck.querySelector(selector);
  const play = find('#demo-play'), volume = find('.demo-volume input');
  const width = find('#demo-width'), toggle = find('#width-on'), canvas = find('#field');
  const clock = find('time'), error = find('.demo-error');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let ctx, mix, master, meter, started, frame, last = 0;
  let mode = 'dry', percent = 110, visible = false;
  const bins = new Uint8Array(32);

  function level(slider) {
    slider.style.setProperty('--level', (slider.value - slider.min) * 100 / (slider.max - slider.min) + '%');
  }

  function select(next) {
    mode = next;
    find('[value="' + mode + '"]').checked = true;
    toggle.checked = mode === 'wide';
    width.value = toggle.checked ? percent : 100;
    level(width);
    find('output').value = width.value + '%';
    width.setAttribute('aria-valuetext', width.value + '%');
    mix?.(mode, percent);
    field(canvas, mode !== 'dry', +width.value, 0, 0);
  }
  find('fieldset').addEventListener('change', e => select(e.target.value));
  toggle.addEventListener('change', () => select(toggle.checked ? 'wide' : 'room'));
  width.addEventListener('input', () => {
    if (+width.value > 100) percent = +width.value;
    select(+width.value > 100 ? 'wide' : 'room');
  });
  level(volume);
  volume.addEventListener('input', () => {
    level(volume);
    master?.gain.setTargetAtTime(volume.value / 100, ctx.currentTime, .01);
  });

  function animate(now) {
    if (now - last >= (reduced.matches ? 200 : 40)) {
      last = now;
      const elapsed = (ctx.currentTime - started) % 20;
      clock.textContent = '0:' + String(Math.floor(elapsed)).padStart(2, '0');
      if (!reduced.matches) {
        meter.getByteFrequencyData(bins);
        field(canvas, mode !== 'dry', +width.value, ctx.currentTime * 1.7, bins[0] / 255);
      }
    }
    frame = requestAnimationFrame(animate);
  }
  function state() {
    const playing = !!mix && ctx.state === 'running';
    play.classList.toggle('playing', playing);
    find('[data-t="demoPlay"]').hidden = playing;
    find('[data-t="demoPause"]').hidden = !playing;
    cancelAnimationFrame(frame);
    if (playing && visible) frame = requestAnimationFrame(animate);
  }
  async function load(file) {
    const response = await fetch('audio/' + file);
    if (!response.ok) throw new Error(file);
    return ctx.decodeAudioData(await response.arrayBuffer());
  }
  play.addEventListener('click', async () => {
    if (play.hasAttribute('aria-busy')) return;
    play.setAttribute('aria-busy', 'true');
    error.hidden = true;
    try {
      if (mix) {
        if (ctx.state === 'running') await ctx.suspend();
        else await ctx.resume();
      } else {
        ctx = new AudioContext({sampleRate: 48000});
        await ctx.resume();
        const [track, impulse] = await Promise.all([load('side-street.flac'), load('surround-48000.wav')]);
        const source = ctx.createBufferSource();
        source.buffer = track;
        source.loop = true;
        meter = ctx.createAnalyser();
        meter.fftSize = 64;
        master = ctx.createGain();
        master.gain.value = volume.value / 100;
        meter.connect(master).connect(ctx.destination);
        mix = headphoneMix(ctx, source, impulse, meter);
        mix(mode, percent);
        ctx.onstatechange = state;
        started = ctx.currentTime;
        source.start(started);
      }
    } catch {
      mix = null;
      master = null;
      ctx?.close();
      ctx = null;
      error.hidden = false;
    } finally {
      play.removeAttribute('aria-busy');
      state();
    }
  });
  window.addEventListener('pagehide', () => ctx?.suspend());
  deck.hidden = false;
  select('dry');
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; state(); }).observe(deck);
  } else visible = true;
}
