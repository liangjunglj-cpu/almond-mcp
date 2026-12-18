// The 3D-print viewer's reading of the timeline (almond_mcp/library_ui/print-timeline.mjs). A timeline file is
// built here byte by byte, as almond_mcp/manufacture/timeline.py writes it; tests/test_print_viewer.py also
// reads a file the engine wrote through this module.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {parseTimeline, Pieces, pointAt, layerAt, nozzleAt, speeds, layerTimes, range, ramp, rampCss, featureColours,
        clock, readout, legend, START, RETRACT} from '../almond_mcp/library_ui/print-timeline.mjs';

const FEATURES = [['Outer wall', '#ff7d38', 0.42], ['Inner wall', '#ffd23f', 0.45], ['Sparse infill', '#b0302a', 0.45]];

/** A timeline of two layers: a square outer wall, then a travel and an infill line on each. */
function build({points = null, header = {}} = {}) {
  const rows = points || [
    // t, x, y, layer, kind
    [0.0, 10, 10, 0, START], [1.0, 20, 10, 0, 0], [2.0, 20, 20, 0, 0], [3.0, 10, 20, 0, 0], [4.0, 10, 10, 0, 0],
    [4.5, 12, 12, 0, START | RETRACT | 2], [5.5, 18, 18, 0, 2],
    [6.5, 10, 10, 1, START | RETRACT], [7.5, 20, 10, 1, 0], [8.5, 20, 20, 1, 1], [10.5, 10, 20, 1, 1],
  ];
  const n = rows.length;
  const origin = [0, 0], step = [256 / 65535, 256 / 65535];
  const head = {format: 'almond-print-timeline', version: 1, points: n, origin, step, bed: [256, 256], features: FEATURES,
    layers: [[0.2, 0.2, 0, 5.5, 0, 7], [0.4, 0.2, 5.5, 10.5, 7, 4]], model_s: 10.5, prepare_s: 120, ...header};
  let text = new TextEncoder().encode(JSON.stringify(head));
  const pad = (4 - text.length % 4) % 4;
  text = new Uint8Array([...text, ...new Array(pad).fill(32)]);
  const out = new Uint8Array(16 + text.length + 11 * n);
  const view = new DataView(out.buffer);
  out.set([0x41, 0x4c, 0x4d, 0x54]);
  view.setUint32(4, 1, true); view.setUint32(8, n, true); view.setUint32(12, text.length, true);
  out.set(text, 16);
  let at = 16 + text.length;
  rows.forEach(([t], i) => view.setFloat32(at + 4 * i, t, true)); at += 4 * n;
  rows.forEach(([, x], i) => view.setUint16(at + 2 * i, Math.round(x / step[0]), true)); at += 2 * n;
  rows.forEach(([, , y], i) => view.setUint16(at + 2 * i, Math.round(y / step[1]), true)); at += 2 * n;
  rows.forEach(([, , , layer], i) => view.setUint16(at + 2 * i, layer, true)); at += 2 * n;
  rows.forEach(([, , , , kind], i) => { out[at + i] = kind; });
  return out;
}

test('a timeline is read back to its points, layers and line types', () => {
  const tl = parseTimeline(build().buffer);
  assert.equal(tl.n, 11);
  assert.ok(Math.abs(tl.x[1] - 20) < 0.01 && Math.abs(tl.y[2] - 20) < 0.01);
  assert.deepEqual(Array.from(tl.layer), [0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1]);
  assert.ok(Math.abs(tl.z[0] - 0.2) < 1e-6 && Math.abs(tl.z[10] - 0.4) < 1e-6);
  assert.equal(tl.kind[5] & 0x1f, 2);
  // a sub-array of a larger buffer, at an odd offset, reads the same
  const raw = build(), shifted = new Uint8Array(raw.length + 3);
  shifted.set(raw, 3);
  assert.deepEqual(Array.from(parseTimeline(shifted.subarray(3)).t), Array.from(tl.t));
});

test('a file that is not a timeline, or is cut short, is refused with a sentence', () => {
  assert.throws(() => parseTimeline(new Uint8Array(40)), /not an Almond print timeline/);
  assert.throws(() => parseTimeline(build().subarray(0, 100)), /cut short/);
  const wrong = build(); new DataView(wrong.buffer).setUint32(4, 9, true);
  assert.throws(() => parseTimeline(wrong), /version 9/);
  assert.throws(() => parseTimeline(build({header: {points: 3}})), /header/);
});

test('where the nozzle is at a time', () => {
  const tl = parseTimeline(build());
  assert.equal(pointAt(tl.t, -1), -1);
  assert.equal(pointAt(tl.t, 0), 0);
  assert.equal(pointAt(tl.t, 1.5), 1);
  assert.equal(pointAt(tl.t, 99), 10);
  const mid = nozzleAt(tl, 1.5);                      // halfway along the second side of the wall
  assert.ok(Math.abs(mid.x - 20) < 0.01 && Math.abs(mid.y - 15) < 0.01);
  assert.equal(mid.feature, 0); assert.equal(mid.travel, false); assert.equal(mid.layer, 0);
  const moving = nozzleAt(tl, 6.0);                   // travelling up to the second layer
  assert.equal(moving.travel, true); assert.equal(moving.layer, 1);
  assert.equal(layerAt(tl.header.layers, 0), 0);
  assert.equal(layerAt(tl.header.layers, 5.5), 0);
  assert.equal(layerAt(tl.header.layers, 5.6), 1);
  assert.equal(layerAt(tl.header.layers, 99), 1);
});

test('what the viewer says', () => {
  const tl = parseTimeline(build());
  const said = readout(tl, 1.5);
  assert.deepEqual([said.layer, said.layers, said.feature, said.total], [1, 2, 'Outer wall', '2m 11s']);
  assert.equal(said.elapsed, '2m 02s');                // the warm-up is counted, as in the estimate
  assert.equal(readout(tl, 9).feature, 'Inner wall');
  assert.equal(readout(tl, 6).feature, 'Travel');
  assert.equal(readout(tl, 10.5).progress, 1);
  assert.deepEqual(legend(tl).map(r => r.name), ['Outer wall', 'Inner wall', 'Sparse infill']);
  assert.deepEqual([clock(42), clock(725), clock(3 * 3600 + 125)], ['42s', '12m 05s', '3h 02m']);
});

test('speed and layer-time colours', () => {
  const tl = parseTimeline(build());
  const v = speeds(tl);
  assert.equal(v[0], 0); assert.equal(v[7], 0);           // travels have no print speed
  assert.ok(Math.abs(v[1] - 10) < 0.01 && Math.abs(v[10] - 5) < 0.01);
  assert.deepEqual(layerTimes(tl.header), [5.5, 5]);
  const [lo, hi] = range([0, 5, 10, 10, 20, NaN]);
  assert.ok(lo === 5 && hi === 20);
  assert.deepEqual(range([]), [0, 1]);
  assert.deepEqual(ramp(0).map(c => Math.round(c * 100)), [19, 22, 60]);
  assert.deepEqual(ramp(2), ramp(1));
  assert.match(rampCss(), /^linear-gradient\(90deg,rgb\(48,56,153\) 0%/);
  assert.deepEqual(featureColours({features: [['a', '#ff0000'], ['b', 'red']]}), [[1, 0, 0], [0.6, 0.6, 0.6]]);
});

test('the pieces the Rhino panel sends are put back together, once, whatever their order', () => {
  const whole = build(), b64 = bytes => Buffer.from(bytes).toString('base64');
  const cut = [whole.subarray(0, 100), whole.subarray(100, 250), whole.subarray(250)];
  const pieces = new Pieces();
  const message = (part, run = 'r1') => ({kind: 'timeline', run, part, parts: 3, bytes: whole.length, data: b64(cut[part])});
  assert.equal(pieces.add(message(2)), null);
  assert.equal(pieces.add(message(0)), null);
  assert.equal(pieces.add(message(0)), null);           // a repeat changes nothing
  assert.ok(Math.abs(pieces.progress - 2 / 3) < 1e-9);
  assert.deepEqual(Array.from(pieces.add(message(1))), Array.from(whole));
  // a new run starts over
  assert.equal(pieces.add(message(1, 'r2')), null);
  assert.equal(pieces.progress, 1 / 3);
  for (const bad of [{run: 'r3', part: 3, parts: 3, bytes: 99, data: ''}, {run: 'r3', part: 0, parts: 0, bytes: 99, data: ''},
                     {run: 'r3', part: 0, parts: 1, bytes: 25 * 1024 * 1024, data: ''}, {part: 0, parts: 1, bytes: 99, data: ''},
                     {run: 'r3', part: 0, parts: 1000, bytes: 99, data: ''}])
    assert.throws(() => new Pieces().add(bad), /malformed/);
  assert.throws(() => new Pieces().add({run: 'r4', part: 0, parts: 1, bytes: 20, data: b64(new Uint8Array(30))}), /more than/);
  assert.throws(() => new Pieces().add({run: 'r4', part: 0, parts: 1, bytes: 40, data: b64(new Uint8Array(30))}), /incomplete/);
});

test('an engine-written timeline, when the Python test hands one over', {skip: !process.env.ALMOND_TIMELINE_FILE}, () => {
  const tl = parseTimeline(readFileSync(process.env.ALMOND_TIMELINE_FILE));
  const expect = JSON.parse(process.env.ALMOND_TIMELINE_EXPECT);
  assert.equal(tl.n, expect.points);
  assert.ok(Math.abs(tl.t[tl.n - 1] - expect.model_s) < 0.01);
  assert.equal(tl.header.layers.length, expect.layers);
  for (let i = 1; i < tl.n; i++) assert.ok(tl.t[i] >= tl.t[i - 1] - 1e-3);
  assert.ok(Math.abs(tl.x[expect.probe] - expect.x) < 0.01 && Math.abs(tl.y[expect.probe] - expect.y) < 0.01);
  assert.equal(readout(tl, expect.model_s).layer, expect.layers);
});
