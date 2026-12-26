// Diamond Sound Engine™ (DSE). Copyright (c) 2026 Diamond Bond
// SPDX-License-Identifier: GPL-3.0-only
//
// Additional terms under GPLv3 section 7(b) and 7(c): preserve this notice
// and the line below in this material and in the Appropriate Legal Notices
// displayed by works containing it. Mark changed versions as changed, and
// do not misrepresent their origin.
//
// "Contains the Diamond Sound Engine (DSE) by Diamond Bond,
// https://github.com/DiamondBond/q2-pod"

// The Diamond Sound Engine before the room: Smart Width, Dynamics and the lift they share.
// Written from sections 03 and 04 of the white paper, dse/diamond-sound-engine.pdf.
registerProcessor('dse', class extends AudioWorkletProcessor {
  static get parameterDescriptors() {
    return [{name: 'width', defaultValue: 0}, {name: 'lift', defaultValue: 0}];
  }
  constructor() {
    super();
    this.band = this.bass = this.peak = this.body = this.hit = this.top = this.wait = 0;
    this.g = Math.PI * 166 / sampleRate;
    this.norm = 1 / (1 + this.g * (Math.SQRT2 + this.g));
  }
  process([[left, right]], [[outLeft, outRight]], {width, lift}) {
    if (!right) return true;
    const {g, norm} = this, k = 40 / sampleRate, hold = Math.floor(.03 * sampleRate);
    for (let n = 0; n < left.length; n++) {
      const l = left[n], r = right[n], side = (l - r) / 2;
      const high = norm * (side - this.bass - (Math.SQRT2 + g) * this.band);
      const mid = this.band + g * high;
      this.band = mid + g * high;
      this.bass += 2 * g * mid;
      const extra = (width[n] ?? width[0]) * (high + 2 * (Math.sqrt(3) - Math.SQRT2) * mid);

      // Dynamics listens to the input, before Smart Width changes it.
      const now = Math.min(1, Math.max(.001, Math.abs(l), Math.abs(r)));
      const fast = !this.wait;
      if (this.wait) this.wait--;
      this.peak -= fast ? 4 * k * this.peak : k * Math.min(this.peak, .5) / 2;
      if (now > this.peak) { this.peak = now; this.wait = hold; }
      this.body = Math.max(this.body, .001);
      const edge = this.body + Math.min(this.body, .5) / 4;
      this.body += (fast ? 2 * k : k) * (this.peak - this.body);

      let gain = 1;
      if (this.peak <= edge) this.hit = this.top = 0;
      else {
        this.hit = Math.max(this.hit, this.peak);
        const ask = Math.min((lift[n] ?? lift[0]) * Math.min(1, 2 * (this.peak - edge) / this.peak), 1 - this.hit);
        if (ask > 0) {
          this.top = Math.max(this.top, Math.abs(l + extra), Math.abs(r - extra));
          gain = this.top > this.hit ? Math.max(1, this.hit * (1 + ask) / this.top) : 1 + ask;
        }
      }
      outLeft[n] = (l + extra) * gain;
      outRight[n] = (r - extra) * gain;
    }
    return true;
  }
});
