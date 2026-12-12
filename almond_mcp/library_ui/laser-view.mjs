// The laser tab's sheet maps, legend, settings and totals: data only, no DOM, so that it is tested without a
// browser (tests/laser_view.test.mjs). The reply is laser_cut.run's, passed on by the Rhino panel with
// sheet_maps (part outlines in sheet millimetres, y up), legend, materials[].settings, totals and laser.

const finite = v => Number.isFinite(Number(v));
const num = (v, d = 1) => finite(v) ? String(Number(Number(v).toFixed(d))) : '?';

/** A colour the page may use: only #rrggbb from the engine, else a pale grey. */
export function tint(colour) {
  return /^#[0-9a-f]{6}$/i.test(String(colour || '')) ? String(colour) : '#eeeeee';
}

/** Path data the page may put in an SVG: numbers, commas, spaces, M and Z only. */
export function safePath(d) {
  const s = String(d || '');
  return /^[MZ0-9.,\- ]*$/.test(s) ? s : '';
}

/** One sheet as a thumbnail: viewBox in sheet mm (y flipped by a transform), part paths with tint and label.
 *  Labels shown only where there is room (a part at least 6 % of the sheet's shorter side). */
export function sheetMap(map) {
  const [w, h] = Array.isArray(map?.size_mm) ? map.size_mm.map(Number) : [0, 0];
  if (!(w > 0 && h > 0)) return null;
  const text = Math.max(4, Math.min(w, h) * 0.035);
  const parts = (Array.isArray(map.parts) ? map.parts : []).map(p => {
    const d = safePath(p?.d), label = String(p?.label ?? '');
    let at = Array.isArray(p?.at) && p.at.length === 2 && p.at.every(finite) ? p.at.map(Number) : null;
    // the outline's box: a label that would not fit inside it is left to the part's tooltip
    const xy = d.match(/-?[\d.]+,-?[\d.]+/g) || [];
    const xs = xy.map(q => Number(q.split(',')[0])), ys = xy.map(q => Number(q.split(',')[1]));
    const bw = xs.length ? Math.max(...xs) - Math.min(...xs) : 0, bh = ys.length ? Math.max(...ys) - Math.min(...ys) : 0;
    if (bw < 0.62 * text * label.length || bh < 1.4 * text) at = null;
    return {d, fill: tint(p?.colour), label, at};
  }).filter(p => p.d);
  return {
    title: `${map.material || 'sheet'} · sheet ${map.sheet ?? ''} · ${Math.round(100 * (Number(map.used) || 0))}% used`,
    viewBox: `0 0 ${num(w)} ${num(h)}`, flip: `matrix(1 0 0 -1 0 ${num(h)})`, width: w, height: h, text, parts,
  };
}

export function sheetMaps(reply) {
  return (Array.isArray(reply?.sheet_maps) ? reply.sheet_maps : []).map(sheetMap).filter(Boolean);
}

/** What the tints mean: [colour, "Level 1 (at 2 mm) · 20 parts"]. */
export function legendRows(reply) {
  return (Array.isArray(reply?.legend) ? reply.legend : []).map(r =>
    [tint(r?.colour), `${r?.name || r?.key || ''} · ${r?.parts ?? 0} part${Number(r?.parts) === 1 ? '' : 's'}`]);
}

const one = s => s && finite(s.speed_mm_s) && finite(s.power_pct)
  ? `${num(s.speed_mm_s)} mm/s · ${Math.round(Number(s.power_pct))}%${Number(s.passes) > 1 ? ` · ${s.passes} passes` : ''}` : '–';

/** The suggested settings per material: [material, cut, score, labels]; a material type unknown gets a note. */
export function settingsRows(reply) {
  return (Array.isArray(reply?.materials) ? reply.materials : []).map(m => {
    const s = m?.settings;
    if (!s) return [String(m?.name || 'board'), 'Pick a material type for suggested settings', '', ''];
    return [String(m.name), one(s.cut), one(s.score), one(s.engrave)];
  });
}

/** "For a 60 W (school / fab-lab) laser. Starting points ..." from the reply's laser block. */
export function settingsNote(reply) {
  const l = reply?.laser || {};
  const klass = l.class ? `${l.class} laser` : 'laser';
  return `For a ${klass}. ${l.caveat || 'Starting points: run a test grid on an offcut first. Every machine differs.'}`;
}

/** Material area and waste of the whole job. */
export function totalsFacts(reply) {
  const t = reply?.totals;
  if (!t) return [];
  return [
    ['Sheet material', `${num(t.sheet_area_m2, 3)} m²`],
    ['In parts', `${num(t.parts_area_m2, 3)} m², ${Math.round(100 * (Number(t.utilisation) || 0))}% used`],
    ['Offcut', `${num(t.waste_m2, 3)} m²`],
  ];
}
