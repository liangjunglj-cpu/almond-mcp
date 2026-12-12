// The laser tab's sheet maps, legend, settings and totals (almond_mcp/library_ui/laser-view.mjs): run with
// node --test tests/laser_view.test.mjs (also from tests/test_manufacture_panel.py).
import test from 'node:test';
import assert from 'node:assert/strict';
import {tint, safePath, sheetMap, sheetMaps, legendRows, settingsRows, settingsNote, totalsFacts}
  from '../almond_mcp/library_ui/laser-view.mjs';

const reply = {
  sheet_maps: [{material: '3mm plywood', sheet: 1, size_mm: [600, 300], used: 0.847, parts: [
    {label: 'L1-W03', level: 1, colour: '#cfe3f5', d: 'M5.0,5.0 245.0,5.0 245.0,122.0 5.0,122.0Z', at: [125, 63.5]},
    {label: 'bad', colour: 'red; background:url(x)', d: '<script>', at: [1, 1]},
  ]}],
  legend: [{key: 'L1', name: 'Level 1 (at 2 mm)', colour: '#cfe3f5', parts: 20},
           {key: 'L2', name: 'Level 2', colour: 'javascript:x', parts: 1}],
  materials: [{name: '3mm plywood', settings: {laser_class: '60 W', cut: {speed_mm_s: 12, power_pct: 65, passes: 1},
               score: {speed_mm_s: 36, power_pct: 25, passes: 1}, engrave: {speed_mm_s: 24, power_pct: 30, passes: 1}}},
              {name: '6mm MDF', settings: {cut: {speed_mm_s: 7.5, power_pct: 65, passes: 2}, score: null, engrave: {}}},
              {name: '3mm board', settings: null}],
  laser: {power_w: 60, class: '60 W (school / fab-lab)', caveat: 'Run a test grid on a scrap first; every machine differs.'},
  totals: {sheets: 2, sheet_area_m2: 0.36, parts_area_m2: 0.274, waste_m2: 0.086, utilisation: 0.761},
};

test('sheet maps keep only safe paths and colours', () => {
  const [map] = sheetMaps(reply);
  assert.equal(map.viewBox, '0 0 600 300');
  assert.equal(map.flip, 'matrix(1 0 0 -1 0 300)');
  assert.equal(map.title, '3mm plywood · sheet 1 · 85% used');
  assert.equal(map.parts.length, 1, 'a path that is not plain numbers is dropped');
  assert.equal(map.parts[0].fill, '#cfe3f5');
  assert.deepEqual(map.parts[0].at, [125, 63.5]);
  const small = sheetMap({size_mm: [600, 300], parts: [{label: 'L1-S14', d: 'M0,0 6,0 6,20 0,20Z', at: [3, 10]}]});
  assert.equal(small.parts[0].at, null, 'no label where it would not fit: the tooltip has it');
  assert.equal(tint('red; background:url(x)'), '#eeeeee');
  assert.equal(safePath('M1,2 3,4Z'), 'M1,2 3,4Z');
  assert.equal(safePath('M1 L2 <x>'), '');
  assert.equal(sheetMap({size_mm: [0, 10]}), null);
  assert.deepEqual(sheetMaps({}), []);
});

test('legend rows say what each tint is', () => {
  assert.deepEqual(legendRows(reply), [['#cfe3f5', 'Level 1 (at 2 mm) · 20 parts'], ['#eeeeee', 'Level 2 · 1 part']]);
  assert.deepEqual(legendRows(null), []);
});

test('settings rows per board, with passes, and a note where no material type is known', () => {
  assert.deepEqual(settingsRows(reply), [
    ['3mm plywood', '12 mm/s · 65%', '36 mm/s · 25%', '24 mm/s · 30%'],
    ['6mm MDF', '7.5 mm/s · 65% · 2 passes', '–', '–'],
    ['3mm board', 'Pick a material type for suggested settings', '', ''],
  ]);
  assert.match(settingsNote(reply), /^For a 60 W \(school \/ fab-lab\) laser\. Run a test grid/);
  assert.match(settingsNote({}), /test grid/);
});

test('totals: sheet material, parts and offcut', () => {
  assert.deepEqual(totalsFacts(reply), [['Sheet material', '0.36 m²'], ['In parts', '0.274 m², 76% used'],
                                        ['Offcut', '0.086 m²']]);
  assert.deepEqual(totalsFacts({}), []);
});
