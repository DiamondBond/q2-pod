export function soundField() {
  const canvas = document.querySelector('#field');
  const g = canvas.getContext('2d');
  if (!g) return;

  // Drift a single palette across all the traces, leaving the background untouched.
  function ink(time) {
    const colour = g.createLinearGradient(0, 0, 960, 0);
    for (let i = 0; i <= 8; i++) {
      const x = i / 8;
      const mix = .5 + .5 * Math.sin(2 * Math.PI * x - time * .7 - Math.PI);
      const alpha = Math.min(1, .25 + 3 * Math.min(x, 1 - x));
      colour.addColorStop(x, `hsla(${211 + 45 * mix}, 100%, ${71 + 9 * mix + 6 * Math.sin(Math.PI * mix)}%, ${alpha})`);
    }
    return colour;
  }

  // Two bars of eighth notes. Bass hits lift the peaks and the backbeat adds detail.
  const kicks = [1, 0, 0, .55, 0, .8, 0, 0, .95, 0, 0, 0, .72, .45, 0, 0];
  const stepsPerSecond = 96 / 60 * 2;

  // Each fine line shows the same signal a moment earlier.
  let elapsed = 0;
  function draw() {
    g.clearRect(0, 0, 960, 440);
    g.strokeStyle = ink(elapsed / 1000);
    g.lineJoin = 'round';
    for (let n = 20; n >= 0; n--) {
      const t = elapsed / 1000 - n * .014;
      const step = (t * stepsPerSecond + kicks.length) % kicks.length;
      const hit = Math.sin(Math.PI * Math.sqrt(step % 1)) ** 2;
      const bass = kicks[Math.floor(step)] * hit;
      const treble = (Math.floor(step) % 4 === 2 ? 1 : .3) * hit;
      const travel = .68 * t;
      const phase = .7 * Math.sin(3 * t);
      g.lineWidth = n ? 1.6 : 3.4;
      g.globalAlpha = n ? .68 - n * .028 : 1;
      g.beginPath();
      for (let i = 0; i <= 240; i++) {
        const x = i / 120 - 1;
        const u = x - travel;
        const level = (1 - x * x) * (.76 + .24 * Math.cos(5 * u + 2 * t));
        const wave = (84 + 51 * bass) * Math.sin(8 * u + phase)
          + 41 * Math.sin(16 * u - 2 * t) + 19 * Math.sin(27 * u + 3 * t)
          + (7 + 17 * treble) * Math.sin(44 * u - 5 * t)
          + (4 + 10 * treble) * Math.sin(71 * u + 4 * t);
        g.lineTo(4 * i, 220 + level * wave);
      }
      g.stroke();
    }
  }
  canvas.addEventListener('contextrestored', draw);
  draw();

  if (!('IntersectionObserver' in window)) return;
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let visible = false, frame, last;
  function animate(now) {
    frame = requestAnimationFrame(animate);
    if (!last) last = now;
    if (now - last < 16) return;
    elapsed += now - last;
    last = now;
    draw();
  }
  function update() {
    cancelAnimationFrame(frame);
    last = 0;
    if (visible && !document.hidden && !reduced.matches) frame = requestAnimationFrame(animate);
  }
  document.addEventListener('visibilitychange', update);
  reduced.addEventListener('change', update);
  new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    update();
  }).observe(canvas);
}
