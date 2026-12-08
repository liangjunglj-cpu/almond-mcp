import test from 'node:test';
import assert from 'node:assert/strict';
import {minutes, swatch, flagLines, decisionLines, laserFacts, sheetRows, laserHeadline, printFacts, lineRows,
        printHeadline, previewParts, previewNote, errorText} from '../almond_mcp/library_ui/manufacture-view.mjs';

const laser = {kind: 'laser', parts: 7, pieces_to_cut: 9, scale: '1:50',
  sheets: [{material: 'plywood 3 mm', sheet: 1, size_mm: [600, 300], used: 0.62, parts: ['A1', 'A2', 'B1']},
           {material: 'plywood 3 mm', sheet: 2, size_mm: [812.5, 300], used: 0.2, parts: ['C1'], oversize: true}],
  flags: [{object: 'roof', part: 'R1', fix: 'curved in two directions: build it from flat pieces'}, {fix: 'left out: a mesh'}],
  decisions: ['slab: one board, cut once'], truncated: 'The full part list is in report.json.'};

const print = {kind: 'print', printer: 'Bambu Lab A1', filament: 'PLA', layer_height_mm: 0.2, layers: 520,
  size_mm: [160, 120, 104], scale: '1:50', settings: {nozzle_temperature_c: 220, bed_temperature_c: 55},
  time: {total: '8 h 23 min', total_s: 30196}, filament_use: {grams: 223.1, metres: 74.812, support_grams: 102.4, cost: null},
  line_types: [{line_type: 'Outer wall', colour: '#ff7d38', length_m: 61.234, filament_g: 55.02, time_s: 5400},
               {line_type: 'Support', colour: 'red; background:url(x)', length_m: 0.4, filament_g: 0.1, time_s: 20}],
  tree_supports: {contact_points: 943, trunks_on_bed: 24, on_model: 4, spacing_mm: 4},
  rhino: {note: "outer walls are drawn on every layer; toolpaths 'all' draws every layer", path_curves: 5200, layer_lines: 520},
  flags: [], decisions: ['supports: tree']};

test('times read like a slicer preview', () => {
  assert.deepEqual([minutes(0), minutes(29), minutes(60), minutes(2520), minutes(30196), minutes(undefined)],
                   ['under a minute', 'under a minute', '1m', '42m', '8h 23m', 'under a minute']);
});
test('only an engine colour reaches a style attribute', () => {
  assert.equal(swatch('#ff7D38'), '#ff7D38');
  for (const bad of ['red', '#fff', 'url(x)', '#ff7d38;x', null, undefined, 12]) assert.equal(swatch(bad), '');
  assert.deepEqual(lineRows(print).map(r => r[0]), ['#ff7d38', '']);
});
test('laser sheets: facts, rows and the headline', () => {
  assert.deepEqual(laserFacts(laser), [['Parts', '7'], ['Pieces to cut', '9'], ['Sheets', '2, 41% used on average'], ['Scale', '1:50']]);
  assert.deepEqual(sheetRows(laser), [['plywood 3 mm 1', '600 × 300 mm', '62%', 'A1 A2 B1'],
                                      ['plywood 3 mm 2 · larger than the sheet', '812.5 × 300 mm', '20%', 'C1']]);
  assert.equal(laserHeadline(laser), '7 parts, 9 pieces to cut on 2 sheets at 1:50. 2 need attention. Undo in Rhino removes the sheets.');
  assert.equal(laserHeadline({parts: 1, pieces_to_cut: 1, sheets: [{}], scale: '1:1'}),
               '1 part, 1 piece to cut on 1 sheet at 1:1. Undo in Rhino removes the sheets.');
});
test('flags and decisions become plain lines', () => {
  assert.deepEqual(flagLines(laser.flags), ['roof (R1): curved in two directions: build it from flat pieces', 'object: left out: a mesh']);
  assert.deepEqual(decisionLines(laser), ['slab: one board, cut once', 'The full part list is in report.json.']);
  assert.deepEqual([flagLines(null), flagLines('x'), decisionLines({})], [[], [], []]);
});
test('print estimate: facts, line types and the headline', () => {
  assert.deepEqual(printFacts(print), [
    ['Print time', '8 h 23 min'], ['Filament', '223.1 g · 74.81 m'], ['Of it supports', '102.4 g'],
    ['Tree supports', '943 contact points, 24 trunks on the bed, 4 resting on the model'],
    ['Layers', '520 at 0.2 mm'], ['Printed size', '160 × 120 × 104 mm (1:50)'], ['Printer', 'Bambu Lab A1'],
    ['Material', 'PLA · nozzle 220 °C, bed 55 °C']]);
  assert.deepEqual(lineRows(print)[0], ['#ff7d38', 'Outer wall', '61.2 m', '55.02 g', '1h 30m']);
  assert.deepEqual(lineRows({line_types: [{line_type: 'Bridge', length_m: 323.042, filament_g: 25.9, time_s: 30}]})[0].slice(2, 4),
                   ['323.0 m', '25.90 g']);
  assert.equal(printHeadline({...print, flags: [{fix: 'x'}]}).includes(' 1 needs attention.'), true);
  assert.equal(printHeadline(print), 'About 8 h 23 min and 223.1 g of PLA, 520 layers. An estimate. Undo in Rhino removes the preview.');
  const bare = printFacts({filament_use: {grams: 3, metres: 1, support_grams: 0, cost: 0.08}});
  assert.deepEqual(bare.map(f => f[0]), ['Print time', 'Filament', 'Layers', 'Printer', 'Material']);
  assert.equal(bare[1][1], '3 g · 1 m · cost 0.08');
});
test('the preview boxes follow what the preview holds', () => {
  assert.deepEqual(previewParts(print), {body: true, lines: true, support: true, paths: true, bed: true});
  assert.deepEqual(previewParts({filament_use: {support_grams: 0}, rhino: {path_curves: 0, layer_lines: 0}}),
                   {body: true, lines: false, support: false, paths: false, bed: true});
  assert.equal(previewNote(print), 'Preview: outer walls are drawn on every layer. Under "Tool paths in the preview", Every layer draws them all.');
  assert.equal(previewNote({}), '');
});
test('an error names the first flagged objects', () => {
  assert.equal(errorText({message: 'Nothing to cut.', flags: laser.flags}),
               'Nothing to cut. roof (R1): curved in two directions: build it from flat pieces object: left out: a mesh');
  const many = {message: 'No.', flags: Array.from({length: 5}, (_, i) => ({object: 'o' + i, fix: 'f'}))};
  assert.equal(errorText(many), 'No. o0: f o1: f o2: f and 2 more.');
  assert.equal(errorText({}), 'The engine returned no result.');
});
