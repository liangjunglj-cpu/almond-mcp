// What the Wind workspace shows of the engine's replies: plain text, rows and the wind rose, no DOM, so that it is
// tested without a browser (tests/wind_view.test.mjs). The replies are those of almond_mcp/environment/wind/engine.py,
// passed on by the Rhino panel.

export const DIRECTIONS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
const WORDS = {N: 'north', E: 'east', S: 'south', W: 'west'};

const has = v => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
const num = (v, digits = 1) => has(v) ? String(Number(Number(v).toFixed(digits))) : '?';
const plural = (n, one, many = one + 's') => `${n} ${Number(n) === 1 ? one : many}`;
const list = v => (Array.isArray(v) ? v : []).map(String);

/** 225 -> 'SW': the nearest of the 16 directions. */
export function sector(deg) {
  return DIRECTIONS[Math.round((((Number(deg) % 360) + 360) % 360) / 22.5) % 16];
}

/** 'SW' -> 'south-west', 'NNE' -> 'north-north-east'. */
export function directionWords(name) {
  return [...String(name)].map(c => WORDS[c] || '').filter(Boolean).join('-');
}

/** Seconds as a beginner reads them: "about 20 seconds", "about 3 minutes". */
export function duration(seconds) {
  const s = Number(seconds);
  if (!has(seconds) || s < 0) return 'unknown';
  if (s < 10) return 'under 10 seconds';
  if (s < 90) return `about ${Math.round(s / 10) * 10} seconds`;
  return s < 5400 ? `about ${plural(Math.round(s / 60), 'minute')}` : `about ${plural(Math.round(s / 3600), 'hour')}`;
}

/** The wind rose as an SVG drawing: petals point to where the wind comes from, as long as it does so often. */
export function roseSvg(rose, chosen) {
  const sectors = Array.isArray(rose?.sectors) ? rose.sectors.filter(s => has(s.direction_deg) && has(s.frequency_pct)) : [];
  if (!sectors.length) return '';
  const most = Math.max(...sectors.map(s => Number(s.frequency_pct)), 0.1), R = 84, c = 120;
  const at = (deg, r) => { const a = deg * Math.PI / 180; return `${(c + r * Math.sin(a)).toFixed(1)} ${(c - r * Math.cos(a)).toFixed(1)}`; };
  const wedge = (deg, r, half) => `M${c} ${c}L${at(deg - half, r)}A${r.toFixed(1)} ${r.toFixed(1)} 0 0 1 ${at(deg + half, r)}Z`;
  const half = 180 / sectors.length, step = most > 12 ? 10 : most > 5 ? 5 : 2;
  let rings = '';
  for (let f = step; f <= most; f += step) {
    const r = R * f / most;
    rings += `<circle cx="${c}" cy="${c}" r="${r.toFixed(1)}" fill="none" stroke="#c8c9bf" stroke-width=".8"/>` +
      `<text x="${c + 3}" y="${(c - r - 2).toFixed(1)}" font-size="7" fill="#676a61">${f} %</text>`;
  }
  const petals = sectors.map(s => {
    const deg = Number(s.direction_deg), on = has(chosen) && sector(deg) === sector(chosen);
    return `<path d="${wedge(deg, Math.max(R * Number(s.frequency_pct) / most, 1), half * .8)}" fill="${on ? '#e94329' : '#4b8fd1'}" fill-opacity="${on ? 1 : .75}"/>` +
      `<path class="wd-sector" data-dir="${deg}" d="${wedge(deg, R + 14, half)}" fill="transparent"><title>From ${directionWords(sector(deg))}: ` +
      `${num(s.frequency_pct)} % of the year, ${num(s.mean_speed_ms)} m/s on average</title></path>`;
  }).join('');
  const names = [['N', c, 14], ['E', 232, c + 4], ['S', c, 236], ['W', 8, c + 4]]
    .map(([t, x, y]) => `<text x="${x}" y="${y}" font-size="11" font-weight="700" text-anchor="middle" fill="#21231f">${t}</text>`).join('');
  return `<svg viewBox="0 0 240 240" role="img" aria-label="Wind rose: how often the wind comes from each direction">` +
    `<circle cx="${c}" cy="${c}" r="${R}" fill="none" stroke="#21231f" stroke-width=".8"/>${rings}${petals}${names}</svg>`;
}

/** Mean speed of the weather file's wind from a direction, or null. */
export function speedFrom(rose, deg) {
  const s = (rose?.sectors || []).find(x => sector(x.direction_deg) === sector(deg));
  return s && Number(s.mean_speed_ms) >= 0.5 ? Number(s.mean_speed_ms) : null;
}

export function caseText(c) {
  if (!c) return '';
  const from = directionWords(sector(c.direction));
  return c.mode === 'strong'
    ? `Strongest wind: from the ${from}, ${num(c.speed)} m/s. Only 5 % of the hours with wind from there are windier.`
    : `Most frequent wind: from the ${from}, ${num(c.frequency_pct)} % of the year, ${num(c.speed)} m/s on average.`;
}

export function planFacts(p) {
  return [
    ['Buildings', plural(p?.buildings ?? 0, 'object')],
    ['Ground', p?.terrain ? plural(p.terrain, 'object') : 'Flat, at the lowest point of the model'],
    ['Highest point', `${num(p?.building_height_m)} m above the lowest ground`],
    ['Cell size', `${num(p?.cell_m, 2)} m`],
    ['Run time', duration(p?.estimate_s)],
    ['Runs on', p?.gpu ? `${p.device} (graphics card)` : 'Processor (no graphics card found)'],
  ];
}

/** Things worth a second look before running: usually units or a forgotten ground. */
export function planWarnings(p) {
  const out = list(p?.notes);
  if (Number(p?.building_height_m) > 600) out.unshift(`The tallest building is ${num(p.building_height_m, 0)} m. Check the model units in Rhino.`);
  else if (Number(p?.building_height_m) < 2.5) out.unshift(`The tallest building is only ${num(p.building_height_m)} m. Check the model units in Rhino.`);
  return out;
}

const STATES = {starting: 'Starting', developing: 'The wind is filling the site', averaging: 'Averaging the wind',
                converged: 'Settled', stopped: 'Stopped', max_steps: 'Finished', time_limit: 'Time limit reached'};
export function progressText(p) {
  const pct = Math.round(100 * Math.min(Math.max(Number(p?.progress) || 0, 0), 1));
  return `${STATES[p?.state] || 'Simulating'} · ${pct} %`;
}

export function headline(r) {
  const h = r?.headline || {}, z = num(r?.inputs?.pedestrian_height_m);
  if (!has(h.max_ratio)) return 'The run finished, but there is no open ground to read the wind on.';
  return Number(h.max_ratio) > 1.05
    ? `At ${z} m above the ground the wind reaches ${num(h.max_ratio)} times its open-ground speed (${num(h.max_speed_ms)} m/s).`
    : `At ${z} m above the ground the wind is nowhere clearly faster than on open ground (at most ${num(h.max_speed_ms)} m/s).`;
}

export function resultFacts(r) {
  const h = r?.headline || {}, pct = v => has(v) ? `${num(v)} % of the area` : '?';
  return [
    ['Wind', `From ${sector(r?.inputs?.direction_deg)}, ${num(r?.inputs?.speed_ms)} m/s`],
    ['Open ground', `${num(r?.approach_speed_at_plane_ms)} m/s at this height`],
    ['Windier', pct(h.area_faster_than_open_pct)],
    ['Much windier', `${pct(h.area_ratio_over_1_2_pct)} (over 1.2 times)`],
    ['Sheltered', `${pct(h.area_ratio_under_0_5_pct)} (under half)`],
    ['Solved', `${r?.performance?.state === 'converged' ? 'Settled' : 'Not settled'} in ${num(r?.performance?.seconds, 0)} s, cells of ${num(r?.domain?.cell_m, 2)} m`],
  ];
}

/** The labels of the colour bar: its ends and middle. */
export function keyLabels(r) {
  const unit = r?.unit ?? 'm/s';
  if (r?.display && r.display !== 'ratio') return [`0 ${unit}`, '', `${num(r?.vmax, 0)} ${unit}`];
  return ['0 calm', '1 open ground', '2 twice as fast'];
}

/** The engine names its settings as a script would; here they get the names they have on the page. */
const ON_THE_PAGE = {"margins='guideline' (a larger domain)": 'Advanced > Space around the site > As the guidelines ask',
                     "resolution='fine'": 'Detail > Fine'};
export const resultWarnings = r => list(r?.warnings)
  .map(w => Object.entries(ON_THE_PAGE).reduce((s, [code, name]) => s.replaceAll(code, name), w));
export const resultLimits = r => list(r?.limits);

/** An image the page may show: only a PNG the engine sent inside its reply. */
export function imageSource(r) {
  return /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(String(r?.image || '')) ? r.image : '';
}
