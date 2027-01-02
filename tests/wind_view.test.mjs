import test from 'node:test';
import assert from 'node:assert/strict';
import {DIRECTIONS, sector, directionWords, duration, roseSvg, speedFrom, caseText, planFacts, planWarnings, progressText,
        headline, resultFacts, keyLabels, resultWarnings, resultLimits, imageSource} from '../almond_mcp/library_ui/wind-view.mjs';

const rose = {calm_pct: 4, sectors: DIRECTIONS.map((name, i) => ({direction_deg: i * 22.5, name, frequency_pct: name === 'SW' ? 18 : 5,
  mean_speed_ms: name === 'N' ? 0 : 4.25, p95_speed_ms: 9}))};
const result = {display: 'ratio', inputs: {speed_ms: 6, direction_deg: 225, pedestrian_height_m: 1.5}, domain: {cell_m: 3.3},
  approach_speed_at_plane_ms: 2.912, performance: {state: 'converged', seconds: 17.2}, warnings: ['Blockage is high.'], limits: ['One wind.'],
  headline: {max_ratio: 2.31, max_speed_ms: 6.73, area_faster_than_open_pct: 22.4, area_ratio_over_1_2_pct: 8, area_ratio_under_0_5_pct: 31}};

test('directions: 16 names, the nearest one, and words', () => {
  assert.deepEqual([0, 11, 12, 225, 359, 360, -90].map(sector), ['N', 'N', 'NNE', 'SW', 'N', 'N', 'W']);
  assert.deepEqual(['SW', 'NNE', 'E'].map(directionWords), ['south-west', 'north-north-east', 'east']);
});
test('durations are rounded to what an estimate is worth', () => {
  assert.deepEqual([4, 17, 88, 200, 60, 7200, null].map(duration),
    ['under 10 seconds', 'about 20 seconds', 'about 90 seconds', 'about 3 minutes', 'about 60 seconds', 'about 2 hours', 'unknown']);
});
test('the rose: one petal and one target per sector, the chosen one in red, only numbers in the drawing', () => {
  const svg = roseSvg(rose, 225);
  assert.equal(svg.match(/data-dir="/g).length, 16);
  assert.equal(svg.match(/fill="#e94329"/g).length, 1);
  assert.match(svg, /From south-west: 18 % of the year, 4.3 m\/s on average/);
  assert.doesNotMatch(svg, /NaN|undefined/);
  // the longest petal points down and left, to where a south-west wind comes from (y grows downwards)
  const tip = svg.match(/<path d="M120 120L([\d.]+) ([\d.]+)A84\.0/);
  assert.ok(Number(tip[1]) < 120 && Number(tip[2]) > 120, tip[0]);
  assert.equal(roseSvg({sectors: [{direction_deg: '"><script>', frequency_pct: 3}]}, 0), '');
  assert.equal(roseSvg(null, 0), '');
});
test('a direction picked in the rose takes its mean speed, a calm one keeps the speed', () => {
  assert.equal(speedFrom(rose, 225), 4.25);
  assert.equal(speedFrom(rose, 0), null);
  assert.equal(speedFrom(undefined, 0), null);
});
test('weather cases as sentences', () => {
  assert.equal(caseText({mode: 'prevailing', direction: 225, speed: 4.25, frequency_pct: 18}),
    'Most frequent wind: from the south-west, 18 % of the year, 4.3 m/s on average.');
  assert.match(caseText({mode: 'strong', direction: 0, speed: 11}), /^Strongest wind: from the north, 11 m\/s\./);
});
test('the site check names what the solver sees', () => {
  const plan = {buildings: 5, terrain: 0, building_height_m: 60, cell_m: 3.3, estimate_s: 24, gpu: true, device: 'RTX', notes: ['Cells are large.']};
  assert.deepEqual(planFacts(plan).map(f => f[1]), ['5 objects', 'Flat, at the lowest point of the model', '60 m above the lowest ground', '3.3 m', 'about 20 seconds', 'RTX (graphics card)']);
  assert.deepEqual(planWarnings(plan), ['Cells are large.']);
  assert.match(planWarnings({...plan, building_height_m: 60000})[0], /Check the model units/);
  assert.match(planWarnings({...plan, building_height_m: 1.2})[0], /only 1.2 m/);
  assert.equal(planFacts({buildings: 1, terrain: 1})[0][1], '1 object');
});
test('progress never runs outside 0 to 100 %', () => {
  assert.equal(progressText({state: 'developing', progress: 0.424}), 'The wind is filling the site · 42 %');
  assert.equal(progressText({state: 'averaging', progress: 7}), 'Averaging the wind · 100 %');
  assert.equal(progressText({}), 'Simulating · 0 %');
});
test('the result in one sentence, then the figures', () => {
  assert.equal(headline(result), 'At 1.5 m above the ground the wind reaches 2.3 times its open-ground speed (6.7 m/s).');
  assert.match(headline({...result, headline: {max_ratio: 1.02, max_speed_ms: 3}}), /nowhere clearly faster/);
  assert.match(headline({...result, headline: {max_ratio: null}}), /no open ground/);
  const facts = Object.fromEntries(resultFacts(result));
  assert.equal(facts.Wind, 'From SW, 6 m/s');
  assert.equal(facts.Sheltered, '31 % of the area (under half)');
  assert.equal(facts.Solved, 'Settled in 17 s, cells of 3.3 m');
  assert.match(Object.fromEntries(resultFacts({...result, performance: {state: 'stopped', seconds: 3}})).Solved, /^Not settled/);
  assert.deepEqual([resultWarnings(result), resultLimits(result), resultWarnings({})], [['Blockage is high.'], ['One wind.'], []]);
});
test('the colour key follows what is shown', () => {
  assert.deepEqual(keyLabels(result), ['0 calm', '1 open ground', '2 twice as fast']);
  assert.deepEqual(keyLabels({display: 'speed', vmax: 8}), ['0 m/s', '', '8 m/s']);
});
test('only an engine PNG becomes an image', () => {
  assert.equal(imageSource({image: 'data:image/png;base64,iVBORw0KGgo='}), 'data:image/png;base64,iVBORw0KGgo=');
  for (const bad of ['https://x.example/a.png', 'data:image/svg+xml,<svg>', 'javascript:1', null, undefined]) assert.equal(imageSource({image: bad}), '');
});

test('warnings use the names on the page, not the names in a script', () => {
  const [a, b] = resultWarnings({warnings: ["speeds come out high; use margins='guideline' (a larger domain).", "Use resolution='fine' or a smaller site."]});
  assert.equal(a, 'speeds come out high; use Advanced > Space around the site > As the guidelines ask.');
  assert.equal(b, 'Use Detail > Fine or a smaller site.');
});
