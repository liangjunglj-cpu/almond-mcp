// 3D-print tool-path viewer of the Manufacture workspace: the timeline the engine writes (print-timeline.mjs)
// drawn with WebGL 2 as shaded lines, one quad per move, with a layer-range slider and a time slider that
// plays the print forward. Also the infill-pattern picker of the 3D print tab. No third-party code.
import {parseTimeline, Pieces, nozzleAt, layerAt, speeds, layerTimes, range, ramp, rampCss, featureColours,
        readout, legend, clock, START, FEATURE} from './print-timeline.mjs';

const el = id => document.getElementById(id);
const make = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
const native = /^[a-f0-9]{32}$/.test(new URLSearchParams(location.search).get('bridge') || '') &&
  new URLSearchParams(location.search).get('panel') === '1';

// --- shaders ------------------------------------------------------------------------------------

const LINES_VS = `#version 300 es
layout(location=0) in vec2 corner;
layout(location=1) in vec4 a;
layout(location=2) in vec4 b;
layout(location=3) in vec2 info;
layout(location=4) in float value;
uniform mat4 uView;
uniform vec2 uViewport;
uniform float uTime, uLo, uHi, uPxPerMm, uTravel, uMode;
uniform int uHidden;
uniform vec3 uColours[16];
uniform float uWidths[16];
out vec3 vColour;
out float vSide;
out float vCurrent;
vec3 ramp(float v) {
  v = clamp(v, 0.0, 1.0);
  vec3 c0 = vec3(0.19, 0.22, 0.60), c1 = vec3(0.13, 0.55, 0.80), c2 = vec3(0.20, 0.72, 0.47),
       c3 = vec3(0.98, 0.80, 0.20), c4 = vec3(0.86, 0.20, 0.16);
  if (v < 0.25) return mix(c0, c1, v / 0.25);
  if (v < 0.5) return mix(c1, c2, (v - 0.25) / 0.25);
  if (v < 0.75) return mix(c2, c3, (v - 0.5) / 0.25);
  return mix(c3, c4, (v - 0.75) / 0.25);
}
void main() {
  gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
  vColour = vec3(0.0); vSide = 0.0; vCurrent = 0.0;
  float layer = info.x;
  int kind = int(info.y + 0.5);
  int feature = kind & 31;
  bool travel = (kind & 128) != 0;
  if (layer < uLo - 0.5 || layer > uHi + 0.5 || a.w > uTime) return;
  if (travel ? uTravel < 0.5 : ((uHidden >> feature) & 1) == 1) return;
  vec3 p0 = a.xyz, p1 = b.xyz;
  if (b.w > uTime) p1 = mix(p0, p1, clamp((uTime - a.w) / max(b.w - a.w, 1e-6), 0.0, 1.0));
  vec4 c0 = uView * vec4(p0, 1.0), c1 = uView * vec4(p1, 1.0);
  vec2 s0 = c0.xy * uViewport * 0.5, s1 = c1.xy * uViewport * 0.5;
  vec2 d = s1 - s0;
  float len = length(d);
  vec2 dir = len > 1e-4 ? d / len : vec2(1.0, 0.0);
  vec2 nrm = vec2(-dir.y, dir.x);
  float hw = travel ? 0.5 : max(0.7, 0.5 * uWidths[feature] * uPxPerMm);
  vec2 s = mix(s0, s1, corner.x) + nrm * corner.y * hw + dir * (corner.x * 2.0 - 1.0) * hw;
  gl_Position = vec4(s / (uViewport * 0.5), mix(c0.z, c1.z, corner.x), 1.0);
  vSide = travel ? 0.0 : corner.y;
  vec3 colour = travel ? vec3(0.62, 0.64, 0.70) : (uMode < 0.5 ? uColours[feature] : ramp(value));
  // every second layer a shade darker, so that the layers read as lines from any side
  if (!travel && mod(layer, 2.0) > 0.5) colour *= 0.82;
  vCurrent = abs(layer - uHi) < 0.5 ? 1.0 : 0.0;
  vColour = colour;
}`;

const LINES_FS = `#version 300 es
precision mediump float;
in vec3 vColour;
in float vSide;
in float vCurrent;
out vec4 colour;
void main() {
  // a round thread: lit along its middle, dark at its edges
  float r = max(1.0 - vSide * vSide, 0.0);
  float shade = 0.42 + 0.58 * sqrt(r);
  vec3 c = vColour * shade + vec3(0.22) * pow(r, 10.0);
  if (vCurrent > 0.5) c = mix(c, vec3(1.0), 0.12);
  colour = vec4(c, 1.0);
}`;

const BED_VS = `#version 300 es
layout(location=0) in vec3 p;
uniform mat4 uView;
void main() { gl_Position = uView * vec4(p, 1.0); }`;

const BED_FS = `#version 300 es
precision mediump float;
uniform vec4 uColour;
out vec4 colour;
void main() { colour = uColour; }`;

function program(gl, vs, fs) {
  const compile = (type, source) => {
    const s = gl.createShader(type);
    gl.shaderSource(s, source); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) || 'shader');
    return s;
  };
  const p = gl.createProgram();
  gl.attachShader(p, compile(gl.VERTEX_SHADER, vs)); gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fs));
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || 'program');
  return p;
}

// --- the viewer -----------------------------------------------------------------------------------

const PLAY = [['20', 'Play in 20 s'], ['60', 'Play in 1 min'], ['180', 'Play in 3 min'], ['real', 'Real time']];
const MODES = [['feature', 'Line type'], ['speed', 'Speed'], ['layer', 'Layer time']];

class PrintViewer {
  constructor(root) {
    this.root = root;
    this.tl = null;
    this.time = 0; this.lo = 0; this.playing = false; this.mode = 'feature'; this.travel = false; this.hidden = 0;
    this.yaw = -0.95; this.pitch = 0.55; this.scale = 2; this.target = [0, 0, 0];
    this.build();
  }

  build() {
    const r = this.root;
    r.replaceChildren();
    this.stage = make('div', 'pv-stage');
    this.canvas = make('canvas', 'pv-gl');
    this.canvas.setAttribute('aria-label', 'Tool paths of the print. Drag to turn, Shift-drag or right-drag to move, wheel to zoom.');
    this.canvas.tabIndex = 0;
    this.overlay = make('canvas', 'pv-overlay');
    this.overlay.setAttribute('aria-hidden', 'true');
    this.info = make('div', 'pv-readout');
    this.info.setAttribute('role', 'status');
    this.note = make('p', 'pv-message', 'Slice to see the tool paths.');
    const views = make('div', 'pv-views');
    for (const [name, label] of [['iso', 'Axon'], ['top', 'Top'], ['front', 'Front'], ['fit', 'Fit']]) {
      const b = make('button', 'pv-chip', label); b.type = 'button'; b.dataset.view = name;
      b.addEventListener('click', () => this.view(name)); views.append(b);
    }
    // the layer range: two handles on a vertical track, the top one is the layer being printed
    this.layers = make('div', 'pv-layers');
    this.topLabel = make('span', 'pv-layer-label pv-top', '');
    this.track = make('div', 'pv-track');
    this.fill = make('div', 'pv-fill');
    this.hiHandle = this.handle('hi', 'Top layer shown');
    this.loHandle = this.handle('lo', 'Bottom layer shown');
    this.track.append(this.fill, this.hiHandle, this.loHandle);
    this.bottomLabel = make('span', 'pv-layer-label pv-bottom', '');
    this.layers.append(this.topLabel, this.track, this.bottomLabel);
    this.stage.append(this.canvas, this.overlay, this.info, views, this.layers, this.note);

    const controls = make('div', 'pv-controls');
    this.play = make('button', 'pv-play', '▶'); this.play.type = 'button';
    this.play.setAttribute('aria-label', 'Play the print');
    this.play.addEventListener('click', () => this.toggle());
    this.slider = make('input', 'pv-time'); this.slider.type = 'range'; this.slider.min = '0'; this.slider.max = '10000'; this.slider.step = '1';
    this.slider.value = '10000';
    this.slider.setAttribute('aria-label', 'Print progress in time');
    this.slider.addEventListener('input', () => { this.stop(); this.setTime(Number(this.slider.value) / 10000 * this.total()); });
    this.clock = make('span', 'pv-clock', '');
    controls.append(this.play, this.slider, this.clock);

    const options = make('div', 'pv-options');
    const select = (label, rows, onchange, value) => {
      const l = make('label', 'pv-option'); l.append(document.createTextNode(label + ' '));
      const s = make('select'); for (const [v, t] of rows) { const o = make('option', null, t); o.value = v; s.append(o); }
      s.value = value; s.addEventListener('change', () => onchange(s.value)); l.append(s); options.append(l); return s;
    };
    this.modeSelect = select('Colour by', MODES, v => { this.mode = v; this.values(); this.drawLegend(); this.dirty(); }, 'feature');
    this.speedSelect = select('', PLAY, () => {}, '20');
    this.speedSelect.setAttribute('aria-label', 'Playback length');
    const travel = make('label', 'pv-option pv-check'); const box = make('input'); box.type = 'checkbox';
    box.addEventListener('change', () => { this.travel = box.checked; this.dirty(); });
    travel.append(box, document.createTextNode(' Travel moves')); options.append(travel);
    this.rhinoUpTo = make('button', 'analysis-button pv-rhino', 'Show in Rhino up to this layer ↗'); this.rhinoUpTo.type = 'button';
    this.rhinoAll = make('button', 'analysis-button pv-rhino', 'Show all layers in Rhino ↗'); this.rhinoAll.type = 'button';
    this.rhinoUpTo.addEventListener('click', () => window.almondManufactureRequest?.('show_upto', {layer: this.hi()}));
    this.rhinoAll.addEventListener('click', () => window.almondManufactureRequest?.('show_upto', {layer: null}));
    const rhino = make('div', 'pv-rhino-row'); rhino.append(this.rhinoUpTo, this.rhinoAll); rhino.hidden = !native;
    this.legend = make('div', 'pv-legend');
    this.legend.setAttribute('role', 'group'); this.legend.setAttribute('aria-label', 'Line types: click one to hide or show it');
    r.append(this.stage, controls, options, this.legend, rhino);

    this.gl = this.canvas.getContext('webgl2', {antialias: true, preserveDrawingBuffer: true});
    if (!this.gl) { this.note.textContent = 'The tool-path viewer needs WebGL 2, which this panel does not have. The estimate and the Rhino preview are unaffected.'; return; }
    const gl = this.gl;
    this.lines = program(gl, LINES_VS, LINES_FS);
    this.bed = program(gl, BED_VS, BED_FS);
    this.u = {};
    for (const name of ['uView', 'uViewport', 'uTime', 'uLo', 'uHi', 'uPxPerMm', 'uTravel', 'uMode', 'uHidden', 'uColours', 'uWidths'])
      this.u[name] = gl.getUniformLocation(this.lines, name);
    this.ub = {view: gl.getUniformLocation(this.bed, 'uView'), colour: gl.getUniformLocation(this.bed, 'uColour')};
    this.vao = gl.createVertexArray();
    this.bedVao = gl.createVertexArray();
    this.corners = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.corners);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, -1, 1, -1, 1, 1, 0, -1, 1, 1, 0, 1]), gl.STATIC_DRAW);
    this.points = gl.createBuffer(); this.infos = gl.createBuffer(); this.valueBuffer = gl.createBuffer(); this.bedBuffer = gl.createBuffer();
    this.interact();
    new ResizeObserver(() => this.resize()).observe(this.stage);
  }

  handle(end, label) {
    const h = make('button', 'pv-handle'); h.type = 'button'; h.dataset.end = end;
    h.setAttribute('role', 'slider'); h.setAttribute('aria-label', label); h.setAttribute('aria-orientation', 'vertical');
    h.addEventListener('keydown', e => {
      const step = {ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 10, PageDown: -10}[e.key];
      const last = this.count() - 1;
      let to = null;
      if (step) to = (end === 'hi' ? this.hi() : this.lo) + step;
      if (e.key === 'Home') to = 0;
      if (e.key === 'End') to = last;
      if (to === null) return;
      e.preventDefault(); this.setLayer(end, to);
    });
    h.addEventListener('pointerdown', e => {
      e.preventDefault(); h.setPointerCapture(e.pointerId); h.focus();
      const move = ev => this.setLayer(end, this.layerFromY(ev.clientY));
      const up = () => { h.removeEventListener('pointermove', move); h.removeEventListener('pointerup', up); };
      h.addEventListener('pointermove', move); h.addEventListener('pointerup', up);
    });
    return h;
  }

  count() { return this.tl ? this.tl.header.layers.length : 1; }
  total() { return this.tl ? Number(this.tl.header.model_s) || this.tl.t[this.tl.n - 1] || 0 : 0; }
  hi() { return this.tl ? layerAt(this.tl.header.layers, this.time) : 0; }

  layerFromY(y) {
    const box = this.track.getBoundingClientRect();
    const f = 1 - (y - box.top) / Math.max(1, box.height);
    return Math.round(Math.min(1, Math.max(0, f)) * (this.count() - 1));
  }

  // the top handle is the time: the end of the layer it is put on; the bottom one hides the layers below it
  setLayer(end, layer) {
    if (!this.tl) return;
    const last = this.count() - 1, k = Math.min(last, Math.max(0, Math.round(layer)));
    this.stop();
    if (end === 'hi') { this.setTime(Number(this.tl.header.layers[k][3])); if (this.lo > k) this.lo = k; }
    else { this.lo = Math.min(k, this.hi()); }
    this.sync(); this.dirty();
  }

  setTime(time) {
    this.time = Math.min(this.total(), Math.max(0, time));
    if (this.lo > this.hi()) this.lo = this.hi();
    this.sync(); this.dirty();
  }

  sync() {
    if (!this.tl) return;
    const last = this.count() - 1, hi = this.hi();
    const at = (k, n) => { n.style.top = `${(1 - k / Math.max(1, last)) * 100}%`; n.setAttribute('aria-valuemin', '1');
      n.setAttribute('aria-valuemax', String(last + 1)); n.setAttribute('aria-valuenow', String(k + 1));
      n.setAttribute('aria-valuetext', `layer ${k + 1}, ${Number(this.tl.header.layers[k][0]).toFixed(2)} mm`); };
    at(hi, this.hiHandle); at(this.lo, this.loHandle);
    this.fill.style.top = `${(1 - hi / Math.max(1, last)) * 100}%`;
    this.fill.style.bottom = `${this.lo / Math.max(1, last) * 100}%`;
    this.topLabel.textContent = `${hi + 1}\n${Number(this.tl.header.layers[hi][0]).toFixed(2)}`;
    this.bottomLabel.textContent = String(this.lo + 1);
    const total = this.total();
    if (document.activeElement !== this.slider) this.slider.value = String(total > 0 ? Math.round(this.time / total * 10000) : 10000);
    const said = readout(this.tl, this.time);
    this.clock.textContent = `${said.elapsed} / ${said.total}`;
    this.info.replaceChildren();
    const line = (k, v, colour) => { const row = make('div', 'pv-row'); row.append(make('span', 'pv-k', k));
      const value = make('span', 'pv-v'); if (colour) { const dot = make('i', 'pv-dot'); dot.style.background = colour; value.append(dot); }
      value.append(document.createTextNode(v)); row.append(value); this.info.append(row); };
    line('Time', `${said.elapsed} of ${said.total}`);
    line('Layer', `${said.layer} of ${said.layers} · ${said.z.toFixed(2)} mm`);
    const done = this.time >= total - 1e-6;
    const colour = !done && said.featureIndex >= 0 ? this.tl.header.features[said.featureIndex]?.[1] : null;
    line('Printing', done ? 'Done' : said.feature || '—', /^#[0-9a-f]{6}$/i.test(colour || '') ? colour : null);
    this.rhinoUpTo.textContent = `Show in Rhino up to layer ${hi + 1} ↗`;
  }

  toggle() { if (this.playing) this.stop(); else this.start(); }
  start() {
    if (!this.tl) return;
    if (this.time >= this.total() - 1e-6) this.setTime(0);
    this.playing = true; this.play.textContent = '❚❚'; this.play.setAttribute('aria-label', 'Pause');
    let last = performance.now();
    const step = now => {
      if (!this.playing) return;
      const real = this.speedSelect.value === 'real', length = Number(this.speedSelect.value) || 20;
      const dt = Math.min(0.25, (now - last) / 1000); last = now;
      this.setTime(this.time + dt * (real ? 1 : this.total() / length));
      if (this.time >= this.total()) { this.stop(); return; }
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  stop() { this.playing = false; this.play.textContent = '▶'; this.play.setAttribute('aria-label', 'Play the print'); }

  // --- data ---------------------------------------------------------------------------------------

  load(bytes) {
    const tl = parseTimeline(bytes);
    this.tl = tl; this.hidden = 0; this.lo = 0;
    if (!this.gl) { this.sync(); return; }
    const gl = this.gl, n = tl.n;
    const p = new Float32Array(4 * n), info = new Float32Array(2 * n);
    let x0 = Infinity, y0 = Infinity, z0 = Infinity, x1 = -Infinity, y1 = -Infinity, z1 = -Infinity;
    for (let i = 0; i < n; i++) {
      p[4 * i] = tl.x[i]; p[4 * i + 1] = tl.y[i]; p[4 * i + 2] = tl.z[i]; p[4 * i + 3] = tl.t[i];
      info[2 * i] = tl.layer[i]; info[2 * i + 1] = tl.kind[i];
      if (!(tl.kind[i] & START) || i === 0) {
        x0 = Math.min(x0, tl.x[i]); x1 = Math.max(x1, tl.x[i]); y0 = Math.min(y0, tl.y[i]); y1 = Math.max(y1, tl.y[i]);
        z0 = Math.min(z0, tl.z[i]); z1 = Math.max(z1, tl.z[i]);
      }
    }
    this.box = n ? [x0, y0, Math.min(0, z0), x1, y1, z1] : [0, 0, 0, 1, 1, 1];
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.corners);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.points); gl.bufferData(gl.ARRAY_BUFFER, p, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 16, 0); gl.vertexAttribDivisor(1, 1);
    gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2, 4, gl.FLOAT, false, 16, 16); gl.vertexAttribDivisor(2, 1);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.infos); gl.bufferData(gl.ARRAY_BUFFER, info, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(3); gl.vertexAttribPointer(3, 2, gl.FLOAT, false, 8, 8); gl.vertexAttribDivisor(3, 1);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.valueBuffer); gl.bufferData(gl.ARRAY_BUFFER, 4 * n, gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(4); gl.vertexAttribPointer(4, 1, gl.FLOAT, false, 4, 4); gl.vertexAttribDivisor(4, 1);
    gl.bindVertexArray(null);
    this.speed = speeds(tl);
    this.layerSeconds = layerTimes(tl.header);
    // the bed, its outline and a 10 mm grid
    const [bx, by] = tl.header.bed, grid = [];
    for (let x = 0; x <= bx + 1e-6; x += 10) grid.push(x, 0, 0, x, by, 0);
    for (let y = 0; y <= by + 1e-6; y += 10) grid.push(0, y, 0, bx, y, 0);
    this.gridCount = grid.length / 3;
    grid.push(0, 0, 0, bx, 0, 0, bx, 0, 0, bx, by, 0, bx, by, 0, 0, by, 0, 0, by, 0, 0, 0, 0);
    gl.bindVertexArray(this.bedVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.bedBuffer); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(grid), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
    gl.bindVertexArray(null);
    this.values();
    this.drawLegend();
    this.note.textContent = '';
    this.note.hidden = true;
    this.time = this.total();
    this.view('iso');
    this.sync();
  }

  values() {
    if (!this.tl || !this.gl) return;
    const n = this.tl.n, v = new Float32Array(n);
    if (this.mode === 'speed') {
      const [lo, hi] = this.speedRange = range(this.speed);
      for (let i = 0; i < n; i++) v[i] = (this.speed[i] - lo) / (hi - lo);
    } else if (this.mode === 'layer') {
      const [lo, hi] = this.timeRange = range(this.layerSeconds);
      for (let i = 0; i < n; i++) v[i] = (this.layerSeconds[this.tl.layer[i]] - lo) / (hi - lo);
    }
    const gl = this.gl;
    gl.bindBuffer(gl.ARRAY_BUFFER, this.valueBuffer); gl.bufferSubData(gl.ARRAY_BUFFER, 0, v);
  }

  drawLegend() {
    if (!this.tl) return;
    this.legend.replaceChildren();
    if (this.mode === 'feature') {
      for (const row of legend(this.tl)) {
        const b = make('button', 'pv-key'); b.type = 'button';
        const off = (this.hidden >> row.index) & 1;
        b.setAttribute('aria-pressed', off ? 'false' : 'true');
        const dot = make('i', 'pv-dot'); dot.style.background = row.colour;
        b.append(dot, document.createTextNode(row.name));
        b.addEventListener('click', () => { this.hidden ^= 1 << row.index; this.drawLegend(); this.dirty(); });
        this.legend.append(b);
      }
      return;
    }
    const [lo, hi] = this.mode === 'speed' ? this.speedRange : this.timeRange;
    const unit = this.mode === 'speed' ? ' mm/s' : '';
    const fmt = v => this.mode === 'speed' ? `${Math.round(v)}${unit}` : clock(v);
    const scale = make('div', 'pv-scale');
    const bar = make('span', 'pv-bar'); bar.style.background = rampCss();
    scale.append(make('span', 'pv-end', fmt(lo)), bar, make('span', 'pv-end', fmt(hi)));
    this.legend.append(make('span', 'pv-scale-title', this.mode === 'speed' ? 'Speed' : 'Layer time'), scale);
  }

  // --- the camera -----------------------------------------------------------------------------------

  view(name) {
    if (!this.tl) return;
    if (name === 'iso') { this.yaw = -0.95; this.pitch = 0.55; }
    else if (name === 'top') { this.yaw = -Math.PI / 2; this.pitch = 1.5699; }
    else if (name === 'front') { this.yaw = -Math.PI / 2; this.pitch = 0.0; }
    const [x0, y0, z0, x1, y1, z1] = this.box;
    this.target = [(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2];
    const w = this.canvas.clientWidth || 300, h = this.canvas.clientHeight || 300;
    const diag = Math.hypot(x1 - x0, y1 - y0, z1 - z0) || 1;
    this.scale = 0.82 * Math.min(w, h) / diag;
    this.dirty();
  }

  basis() {
    const cp = Math.cos(this.pitch), e = [cp * Math.cos(this.yaw), cp * Math.sin(this.yaw), Math.sin(this.pitch)];
    let right = [-e[1], e[0], 0];                      // (0, 0, 1) x e
    const len = Math.hypot(right[0], right[1]) || 1;
    right = right.map(v => v / len);
    const up = [e[1] * right[2] - e[2] * right[1], e[2] * right[0] - e[0] * right[2], e[0] * right[1] - e[1] * right[0]];
    return {e, right, up};
  }

  matrix(w, h) {
    const {e, right, up} = this.basis(), t = this.target, s = this.scale;
    const depth = 1 / (2 * Math.max(...this.box.map(Math.abs), 50) + 400);
    const sx = 2 * s / w, sy = 2 * s / h;
    const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    // column-major: clip = M * (p, 1)
    return new Float32Array([
      right[0] * sx, up[0] * sy, -e[0] * depth, 0,
      right[1] * sx, up[1] * sy, -e[1] * depth, 0,
      right[2] * sx, up[2] * sy, -e[2] * depth, 0,
      -dot(right, t) * sx, -dot(up, t) * sy, dot(e, t) * depth, 1,
    ]);
  }

  interact() {
    const c = this.canvas;
    c.addEventListener('contextmenu', e => e.preventDefault());
    c.addEventListener('pointerdown', e => {
      c.setPointerCapture(e.pointerId);
      const pan = e.button === 2 || e.shiftKey || e.button === 1;
      let lx = e.clientX, ly = e.clientY;
      const move = ev => {
        const dx = ev.clientX - lx, dy = ev.clientY - ly; lx = ev.clientX; ly = ev.clientY;
        if (pan) {
          const {right, up} = this.basis();
          for (let k = 0; k < 3; k++) this.target[k] -= (right[k] * dx - up[k] * dy) / this.scale;
        } else {
          this.yaw -= dx * 0.008;
          this.pitch = Math.min(1.5699, Math.max(-0.2, this.pitch + dy * 0.008));
        }
        this.dirty();
      };
      const up = () => { c.removeEventListener('pointermove', move); c.removeEventListener('pointerup', up); };
      c.addEventListener('pointermove', move); c.addEventListener('pointerup', up);
    });
    // zoom about the point under the cursor
    c.addEventListener('wheel', e => {
      e.preventDefault();
      const box = c.getBoundingClientRect(), dx = e.clientX - box.left - box.width / 2, dy = e.clientY - box.top - box.height / 2;
      const before = this.scale;
      this.scale = Math.min(400, Math.max(0.05, this.scale * Math.exp(-e.deltaY * 0.0015)));
      const {right, up} = this.basis(), f = 1 / before - 1 / this.scale;
      if (e.clientX || e.clientY) for (let k = 0; k < 3; k++) this.target[k] += (right[k] * dx - up[k] * dy) * f;
      this.dirty();
    }, {passive: false});
    c.addEventListener('keydown', e => {
      if (!this.tl) return;
      if (e.key === ' ') { e.preventDefault(); this.toggle(); }
      else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); this.setLayer('hi', this.hi() + (e.key === 'ArrowUp' ? 1 : -1)); }
    });
  }

  resize() {
    const dpr = window.devicePixelRatio || 1, w = this.stage.clientWidth, h = this.stage.clientHeight;
    for (const c of [this.canvas, this.overlay]) { c.width = Math.max(1, Math.round(w * dpr)); c.height = Math.max(1, Math.round(h * dpr)); }
    this.dirty();
  }

  dirty() { if (!this.pending) { this.pending = true; requestAnimationFrame(() => { this.pending = false; this.draw(); }); } }

  draw() {
    const gl = this.gl;
    if (!gl) return;
    const w = this.canvas.width, h = this.canvas.height, dpr = window.devicePixelRatio || 1;
    gl.viewport(0, 0, w, h);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    const ctx = this.overlay.getContext('2d');
    ctx.clearRect(0, 0, this.overlay.width, this.overlay.height);
    if (!this.tl) return;
    const view = this.matrix(w / dpr, h / dpr);
    gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL);
    gl.useProgram(this.bed);
    gl.uniformMatrix4fv(this.ub.view, false, view);
    gl.bindVertexArray(this.bedVao);
    gl.uniform4f(this.ub.colour, 0.40, 0.42, 0.46, 1.0); gl.drawArrays(gl.LINES, 0, this.gridCount);
    gl.uniform4f(this.ub.colour, 0.62, 0.64, 0.68, 1.0); gl.drawArrays(gl.LINES, this.gridCount, 8);
    gl.useProgram(this.lines);
    gl.uniformMatrix4fv(this.u.uView, false, view);
    gl.uniform2f(this.u.uViewport, w, h);
    gl.uniform1f(this.u.uTime, this.time + 1e-4);
    gl.uniform1f(this.u.uLo, this.lo);
    gl.uniform1f(this.u.uHi, this.hi());
    gl.uniform1f(this.u.uPxPerMm, this.scale * dpr);
    gl.uniform1f(this.u.uTravel, this.travel ? 1 : 0);
    gl.uniform1f(this.u.uMode, this.mode === 'feature' ? 0 : 1);
    gl.uniform1i(this.u.uHidden, this.hidden);
    const colours = new Float32Array(48), widths = new Float32Array(16);
    featureColours(this.tl.header).forEach((c, i) => { if (i < 16) colours.set(c, 3 * i); });
    this.tl.header.features.forEach((f, i) => { if (i < 16) widths[i] = Number(f[2]) || 0.45; });
    gl.uniform3fv(this.u.uColours, colours);
    gl.uniform1fv(this.u.uWidths, widths);
    gl.bindVertexArray(this.vao);
    if (this.tl.n > 1) gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, this.tl.n - 1);
    gl.bindVertexArray(null);
    // the nozzle, while there is something left to print
    if (this.time < this.total() - 1e-6) {
      const at = nozzleAt(this.tl, this.time), m = view;
      const cx = m[0] * at.x + m[4] * at.y + m[8] * at.z + m[12], cy = m[1] * at.x + m[5] * at.y + m[9] * at.z + m[13];
      const px = (cx + 1) / 2 * this.overlay.width, py = (1 - cy) / 2 * this.overlay.height, s = 7 * dpr;
      ctx.fillStyle = 'rgba(30,30,34,0.85)'; ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 1.2 * dpr;
      ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(px - s, py - 2 * s); ctx.lineTo(px + s, py - 2 * s); ctx.closePath();
      ctx.fill(); ctx.stroke();
    }
  }
}

// --- the page -------------------------------------------------------------------------------------

let viewer = null;
const pieces = new Pieces();
function ensure() {
  const root = el('mk-print-viewer');
  if (!root) return null;
  if (!viewer) viewer = new PrintViewer(root);
  return viewer;
}

/** A piece of the timeline from the Rhino panel (ManufacturePanel.TimelineMessages). */
window.almondPrintTimeline = message => {
  const v = ensure();
  if (!v) return;
  if (message?.error) { v.note.hidden = false; v.note.textContent = String(message.error); return; }
  try {
    const whole = pieces.add(message);
    if (!whole) { v.note.hidden = false; v.note.textContent = `Loading the tool paths… ${Math.round(100 * pieces.progress)}%`; return; }
    v.load(whole);
  } catch (e) { v.note.hidden = false; v.note.textContent = 'The tool paths could not be shown: ' + e.message; }
};

/** A print reply (or null when the preview was removed): show the viewer while its timeline loads. */
window.almondPrintResult = reply => {
  const root = el('mk-print-viewer');
  if (!root) return;
  root.hidden = !reply || !reply.timeline;
  const v = ensure();
  if (v && reply && reply.timeline) { v.stop(); v.note.hidden = false; v.note.textContent = 'Loading the tool paths…'; }
};

/** For a timeline already in hand (tests, or a file the page fetched itself). */
window.almondPrintViewerLoad = bytes => { const root = el('mk-print-viewer'); if (root) root.hidden = false; ensure()?.load(bytes); };

// --- the infill pattern picker ----------------------------------------------------------------------

const SYMBOL = value => 'pat-' + String(value).replace(/([a-z])([A-Z0-9])/g, '$1_$2').replace(/([0-9])([A-Z])/g, '$1_$2').toLowerCase()
  .replace('honeycomb_3_d', 'honeycomb_3d');
function picker() {
  const select = el('mk-print-pattern'), box = el('mk-print-patterns');
  if (!select || !box) return;
  const buttons = [...select.options].map(option => {
    const b = make('button', 'pv-pattern'); b.type = 'button'; b.dataset.value = option.value; b.title = option.textContent;
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use'); use.setAttribute('href', `/print-infill.svg#${SYMBOL(option.value)}`);
    svg.append(use); b.append(svg, make('span', null, option.textContent));
    b.addEventListener('click', () => { select.value = option.value; select.dispatchEvent(new Event('change', {bubbles: true})); mark(); });
    return b;
  });
  const mark = () => buttons.forEach(b => b.setAttribute('aria-pressed', b.dataset.value === select.value ? 'true' : 'false'));
  box.replaceChildren(...buttons);
  select.addEventListener('change', mark);
  mark();
  // manufacture.js restores the saved settings after its own load: follow it once more then
  setTimeout(mark, 0);
}
picker();

export {PrintViewer, SYMBOL};
