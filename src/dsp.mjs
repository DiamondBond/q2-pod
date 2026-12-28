// DSE 1.0 runs live. DSE Pro uses the firmware render for its adaptive room and Smart Width.
const settings = {width: .15, lift: .2};
// The Pro loop is already matched to −22.05 LUFS. See the README for the other gains.
const gains = {dry: .69159, dse: .71048, x: 1};

export function headphoneMix(ctx, source, impulse, pro, output, mode) {
  const engine = new AudioWorkletNode(ctx, 'dse', {outputChannelCount: [2], parameterData: settings});
  const room = ctx.createConvolver();
  room.normalize = false;
  room.buffer = impulse; // LL, LR, RL, RR, with the gains from Q2 Pod's surround.c
  source.connect(engine).connect(room);
  const paths = {dry: source, dse: room, x: pro};
  const levels = Object.entries(gains).map(([name, gain]) => {
    const level = new GainNode(ctx, {gain: name === mode ? gain : 0});
    paths[name].connect(level).connect(output);
    return [name, gain, level.gain];
  });
  return next => {
    for (const [name, gain, level] of levels) level.setTargetAtTime(name === next ? gain : 0, ctx.currentTime, .005);
  };
}

// Two bundles of curves respond to the music and open out with each room.
const spans = {dry: .40, dse: .76, x: .92};
function field(canvas, mode, time, energy) {
  const g = canvas.getContext('2d');
  const span = spans[mode];
  g.clearRect(0, 0, 960, 440);
  g.globalCompositeOperation = 'lighter';
  g.lineWidth = 1.8;
  for (const ear of [-1, 1]) {
    const colour = g.createLinearGradient(480, 0, 480 + ear * 450, 0);
    colour.addColorStop(0, '#576abe70');
    colour.addColorStop(.65, mode === 'dry' ? '#9dbaec98' : ear < 0 ? '#69aeffa8' : '#a591ffa8');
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
  const canvas = find('#field'), clock = find('time'), error = find('.demo-error');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let ctx, mix, master, meter, started, frame, last = 0;
  let mode, visible = false;
  const bins = new Uint8Array(32);

  function level() {
    volume.style.setProperty('--level', volume.value + '%');
  }

  function select(next) {
    mode = next;
    mix?.(mode);
    field(canvas, mode, 0, 0);
  }
  find('fieldset').addEventListener('change', e => select(e.target.value));
  // The browser clears the canvas if its graphics process restarts.
  canvas.addEventListener('contextrestored', () => field(canvas, mode, 0, 0));
  level();
  volume.addEventListener('input', () => {
    level();
    master?.gain.setTargetAtTime(volume.value / 100, ctx.currentTime, .01);
  });

  function animate(now) {
    if (now - last >= (reduced.matches ? 200 : 40)) {
      last = now;
      const elapsed = Math.max(0, ctx.currentTime - started) % 20;
      clock.textContent = '0:' + String(Math.floor(elapsed)).padStart(2, '0');
      if (!reduced.matches) {
        meter.getByteFrequencyData(bins);
        field(canvas, mode, ctx.currentTime * 1.7, bins[0] / 255);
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
        const [track, impulse, rendered] = await Promise.all([
          load('side-street.flac'), load('surround-48000.wav'), load('side-street-pro.flac'),
          ctx.audioWorklet.addModule('audio/dse.js'),
        ]);
        const source = new AudioBufferSourceNode(ctx, {buffer: track, loop: true});
        const pro = new AudioBufferSourceNode(ctx, {buffer: rendered, loop: true});
        meter = ctx.createAnalyser();
        meter.fftSize = 64;
        master = ctx.createGain();
        master.gain.value = volume.value / 100;
        meter.connect(master).connect(ctx.destination);
        mix = headphoneMix(ctx, source, impulse, pro, meter, mode);
        ctx.onstatechange = state;
        // Schedule both loops on the same audio frame, even on a busy page.
        started = ctx.currentTime + .02;
        source.start(started);
        pro.start(started);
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
  select(find(':checked').value);
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; state(); }).observe(deck);
  } else visible = true;
}
