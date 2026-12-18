// The 3D-print timeline the engine writes (almond_mcp/manufacture/timeline.py) as the viewer reads it: parsing,
// the pieces the Rhino panel sends it in, where the nozzle is at a time, and the colour scales. No DOM and no
// WebGL, so that it is tested without a browser (tests/print_viewer.test.mjs).

export const START = 0x80, RETRACT = 0x40, FEATURE = 0x1f;
const MAGIC = [0x41, 0x4c, 0x4d, 0x54];          // "ALMT"
export const VERSION = 1;
export const MAX_BYTES = 24 * 1024 * 1024;      // as ManufacturePanel.MaxTimelineBytes
export const MAX_PARTS = 64;

/** The arrays of a timeline file; throws an Error with a sentence when it is not one. */
export function parseTimeline(buffer) {
  // a plain Uint8Array view (a Node Buffer's slice() does not copy)
  const bytes = ArrayBuffer.isView(buffer) ? new Uint8Array(buffer.buffer, buffer.byteOffset, buffer.byteLength) : new Uint8Array(buffer);
  if (bytes.length < 16 || MAGIC.some((b, i) => bytes[i] !== b)) throw new Error('This is not an Almond print timeline.');
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const version = view.getUint32(4, true), n = view.getUint32(8, true), size = view.getUint32(12, true);
  if (version !== VERSION) throw new Error(`Timeline version ${version} is not ${VERSION}: update Almond.`);
  const end = 16 + size + 11 * n;
  if (size % 4 || end !== bytes.length) throw new Error('The print timeline is cut short.');
  let header;
  try { header = JSON.parse(new TextDecoder().decode(bytes.subarray(16, 16 + size))); }
  catch { throw new Error('The print timeline header is not readable.'); }
  if (header?.format !== 'almond-print-timeline' || header.points !== n || !Array.isArray(header.layers) ||
      !Array.isArray(header.features)) throw new Error('The print timeline header is not readable.');
  // copied out so that the arrays are aligned whatever buffer they came in
  const at = 16 + size;
  const t = new Float32Array(bytes.slice(at, at + 4 * n).buffer);
  const qx = new Uint16Array(bytes.slice(at + 4 * n, at + 6 * n).buffer);
  const qy = new Uint16Array(bytes.slice(at + 6 * n, at + 8 * n).buffer);
  const layer = new Uint16Array(bytes.slice(at + 8 * n, at + 10 * n).buffer);
  const kind = bytes.slice(at + 10 * n, at + 11 * n);
  const [ox, oy] = header.origin, [sx, sy] = header.step;
  const x = new Float32Array(n), y = new Float32Array(n);
  for (let i = 0; i < n; i++) { x[i] = ox + qx[i] * sx; y[i] = oy + qy[i] * sy; }
  const z = new Float32Array(n);
  for (let i = 0; i < n; i++) z[i] = Number(header.layers[layer[i]]?.[0]) || 0;
  return {header, n, t, x, y, z, layer, kind};
}

/** Base64 text to bytes. */
export function fromBase64(text) {
  const raw = atob(String(text || ''));
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

/** Collects the numbered pieces of one run's timeline; ``add`` returns the whole file once every piece is in. */
export class Pieces {
  constructor() { this.run = null; this.parts = []; this.count = 0; this.total = 0; }
  add(message) {
    const {run, part, parts, bytes, data} = message || {};
    if (typeof run !== 'string' || !Number.isInteger(part) || !Number.isInteger(parts) || parts < 1 || parts > MAX_PARTS ||
        part < 0 || part >= parts || !Number.isInteger(bytes) || bytes < 16 || bytes > MAX_BYTES) throw new Error('A piece of the print timeline is malformed.');
    if (run !== this.run) { this.run = run; this.parts = new Array(parts).fill(null); this.count = 0; this.total = bytes; }
    if (parts !== this.parts.length || bytes !== this.total) throw new Error('A piece of the print timeline is malformed.');
    if (this.parts[part] === null) this.count++;
    this.parts[part] = fromBase64(data);
    if (this.count < parts) return null;
    const out = new Uint8Array(this.total);
    let at = 0;
    for (const piece of this.parts) {
      if (at + piece.length > out.length) throw new Error('The print timeline arrived with more than it should hold.');
      out.set(piece, at); at += piece.length;
    }
    if (at !== out.length) throw new Error('The print timeline arrived incomplete.');
    this.run = null; this.parts = [];
    return out;
  }
  get progress() { return this.parts.length ? this.count / this.parts.length : 0; }
}

/** The last point the nozzle has reached at ``time`` (seconds since the first layer), or -1 before it. */
export function pointAt(t, time) {
  let lo = 0, hi = t.length - 1;
  if (!t.length || time < t[0]) return -1;
  if (time >= t[hi]) return hi;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (t[mid] <= time) lo = mid; else hi = mid - 1; }
  return lo;
}

/** The layer being printed at ``time``: the first whose end is not yet passed. */
export function layerAt(layers, time) {
  let lo = 0, hi = layers.length - 1;
  if (!layers.length) return 0;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (layers[mid][3] < time) lo = mid + 1; else hi = mid; }
  return lo;
}

/** Where the nozzle is at ``time`` and what it is doing: {x, y, z, layer, feature, travel, index}. */
export function nozzleAt(tl, time) {
  const i = pointAt(tl.t, time);
  if (i < 0) return {x: tl.x[0] ?? 0, y: tl.y[0] ?? 0, z: tl.z[0] ?? 0, layer: 0, feature: -1, travel: false, index: -1};
  if (i >= tl.n - 1) return {x: tl.x[i], y: tl.y[i], z: tl.z[i], layer: tl.layer[i], feature: tl.kind[i] & FEATURE, travel: false, index: i};
  const j = i + 1, span = tl.t[j] - tl.t[i], f = span > 0 ? Math.min(1, Math.max(0, (time - tl.t[i]) / span)) : 1;
  const travel = (tl.kind[j] & START) !== 0;
  return {x: tl.x[i] + (tl.x[j] - tl.x[i]) * f, y: tl.y[i] + (tl.y[j] - tl.y[i]) * f, z: travel ? tl.z[j] : tl.z[i],
          layer: travel ? tl.layer[j] : tl.layer[i], feature: tl.kind[j] & FEATURE, travel, index: i};
}

/** Speed in mm/s of the step that ends at each point (0 where a travel ends). */
export function speeds(tl) {
  const out = new Float32Array(tl.n);
  for (let i = 1; i < tl.n; i++) {
    if (tl.kind[i] & START) continue;
    const dt = tl.t[i] - tl.t[i - 1];
    out[i] = dt > 1e-6 ? Math.hypot(tl.x[i] - tl.x[i - 1], tl.y[i] - tl.y[i - 1]) / dt : 0;
  }
  return out;
}

/** Seconds each layer takes. */
export function layerTimes(header) {
  return header.layers.map(row => Math.max(0, Number(row[3]) - Number(row[2])));
}

/** A low and a high end for a colour scale: the 2nd and 98th percentiles of the values above zero. */
export function range(values) {
  const kept = Array.from(values).filter(v => v > 0 && Number.isFinite(v)).sort((a, b) => a - b);
  if (!kept.length) return [0, 1];
  const low = kept[Math.floor(0.02 * (kept.length - 1))], high = kept[Math.ceil(0.98 * (kept.length - 1))];
  return high > low ? [low, high] : [low, low + 1];
}

// a perceptual scale from deep blue (slow, short) through teal and yellow to red (fast, long)
const STOPS = [[0.0, [0.19, 0.22, 0.60]], [0.25, [0.13, 0.55, 0.80]], [0.5, [0.20, 0.72, 0.47]],
               [0.75, [0.98, 0.80, 0.20]], [1.0, [0.86, 0.20, 0.16]]];

/** The colour (r, g, b in 0..1) of a value 0..1 on the speed and layer-time scale. */
export function ramp(value) {
  const v = Math.min(1, Math.max(0, Number(value) || 0));
  for (let i = 1; i < STOPS.length; i++) {
    const [b, cb] = STOPS[i];
    if (v <= b) {
      const [a, ca] = STOPS[i - 1], f = (v - a) / (b - a);
      return ca.map((c, k) => c + (cb[k] - c) * f);
    }
  }
  return STOPS[STOPS.length - 1][1].slice();
}

/** A CSS gradient of the scale, for the legend. */
export function rampCss() {
  return 'linear-gradient(90deg,' + STOPS.map(([at, c]) =>
    `rgb(${c.map(v => Math.round(v * 255)).join(',')}) ${Math.round(at * 100)}%`).join(',') + ')';
}

/** The line types as colours (r, g, b in 0..1); a colour that is not #rrggbb is grey. */
export function featureColours(header) {
  return (header?.features || []).map(([, colour]) => {
    const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(String(colour || ''));
    return m ? [1, 2, 3].map(i => parseInt(m[i], 16) / 255) : [0.6, 0.6, 0.6];
  });
}

/** Seconds as a clock: "42s", "12m 05s", "3h 02m". */
export function clock(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  if (h) return `${h}h ${String(m).padStart(2, '0')}m`;
  if (m) return `${m}m ${String(r).padStart(2, '0')}s`;
  return `${r}s`;
}

/** What the viewer says at a time: elapsed and total (with the warm-up), layer, height and line type. */
export function readout(tl, time) {
  const h = tl.header, at = nozzleAt(tl, time), total = Number(h.model_s) || 0, warm = Number(h.prepare_s) || 0;
  const layer = Math.min(h.layers.length - 1, Math.max(0, at.index < 0 ? 0 : (at.travel ? at.layer : layerAt(h.layers, time))));
  const name = at.feature >= 0 && !at.travel ? String(h.features[at.feature]?.[0] || '') : (at.travel ? 'Travel' : '');
  return {
    elapsed: clock(Math.min(time, total) + warm), total: clock(total + warm), progress: total > 0 ? Math.min(1, time / total) : 0,
    layer: layer + 1, layers: h.layers.length, z: Number(h.layers[layer]?.[0]) || 0, feature: name,
    featureIndex: at.travel ? -1 : at.feature,
  };
}

/** The line types the print uses, with their colours, for the legend: [{index, name, colour}]. */
export function legend(tl) {
  const used = new Set();
  for (let i = 0; i < tl.n; i++) used.add(tl.kind[i] & FEATURE);
  return (tl.header.features || []).map(([name, colour], index) => ({index, name: String(name), colour: /^#[0-9a-f]{6}$/i.test(colour) ? colour : '#999999'}))
    .filter(row => used.has(row.index));
}
