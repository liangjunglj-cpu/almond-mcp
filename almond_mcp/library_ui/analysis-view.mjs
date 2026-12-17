// Presentation of recorded results only. No solver or invented displacement field.
const SOLVED = ['api', 'native'];   // Karamba ("api") or Almond's native frame solver
export function finite(value) { return typeof value === 'number' && Number.isFinite(value); }
export function metricState(result) {
  const m = result?.results || {};
  const solved = SOLVED.includes(m.analysis_method);
  return {
    deflection: solved && m.displacement_available === true && finite(m.max_deflection_mm) ? m.max_deflection_mm : null,
    utilization: solved && m.utilization_available === true && finite(m.utilization_ratio) ? m.utilization_ratio : null,
    limit: finite(m.deflection_limit_mm) && m.deflection_limit_mm > 0 ? m.deflection_limit_mm : null,
    complete: solved && m.displacement_available === true && m.utilization_available === true &&
      finite(m.max_deflection_mm) && finite(m.utilization_ratio) && ['pass','fail','indicative'].includes(result?.status)
  };
}
export function engineLabel(result, settings) {
  const m = result?.results || {};
  if (m.analysis_method === 'api') return 'Karamba · first-order analysis';
  if (m.analysis_method !== 'native') return 'No completed analysis';
  const code = result?.design_code;
  const basis = code ? (code.id === 'off' ? 'unfactored G + Q' : code.name + ' · ULS ' + (code.uls_expression || '6.10')) :
    m.design_basis === 'unfactored' ? 'unfactored G + Q' :
    settings?.uls_combination === '6.10ab' ? 'EN 1990 6.10a/b' : 'EN 1990';
  const method = m.stability?.method || 'first-order';
  return 'Almond native · ' + method + ' · ' + basis;
}
// The governing storey drift of a native result (sway of a storey relative to the one below, against h/limit),
// or null when the frame has no storeys. Unchecked structure types report it for information only.
export function driftState(result) {
  const d = result?.results?.storey_drift, g = d?.governing;
  if (!g || !finite(g.drift_mm)) return null;
  const checked = d.checked !== false, ratio = finite(g.utilization) ? g.utilization : null;
  const limit = finite(g.limit_mm) ? ' · limit h/' + Math.round(d.limit_ratio) + ' = ' + g.limit_mm.toFixed(1) + ' mm' : '';
  return {value: g.drift_mm.toFixed(1) + ' mm', ratio, over: checked && ratio != null && ratio > 1, checked,
    basis: 'Storey z ' + g.z_bottom_m + '–' + g.z_top_m + ' m' + limit +
      (checked ? (ratio != null && ratio > 1 ? ' · governs: over the limit' : '') : ' · for information (not checked for this structure type)')};
}
// alpha_cr: >= 10 first order is adequate, 1-10 second-order (P-Delta) was used, <= 1 unstable (EN 1993-1-1 5.2.1)
export function stabilityState(result, native) {
  const st = result?.results?.stability;
  const mode = native?.buckling;
  if (mode && finite(mode.alpha_cr)) {
    return {value: 'αcr = ' + mode.alpha_cr.toFixed(2), basis: 'First buckling mode under ' + mode.combination +
      ': the loads may grow ' + mode.alpha_cr.toFixed(1) + '× before the frame buckles.'};
  }
  if (!st || st.mode === 'off') return null;
  if (st.method === 'unstable') return {value: 'Unstable', basis: 'αcr ≤ 1: the frame buckles before it reaches the design loads.'};
  if (!finite(st.min_alpha_cr)) return {value: 'No compression', basis: 'Nothing is in compression: there is no buckling mode.'};
  return {value: 'αcr = ' + st.min_alpha_cr.toFixed(2), basis: st.min_alpha_cr >= 10 ?
    'At least 10: first-order analysis is adequate (sway imperfections included).' :
    'Below 10: second-order (P-Δ) analysis with sway and local bow imperfections was used for the member checks.'};
}
export function utilizationFor(guids, entries) {
  const matches = (entries || []).filter(e => (e.source_guids || []).some(g => guids.includes(g)) && finite(e.utilization));
  return matches.length ? Math.max(...matches.map(e => e.utilization)) : null;
}
export function utilizationColour(value) {
  return value == null ? '#93958b' : value > 1 ? '#d33926' : value > .8 ? '#ab6b11' : '#237963';
}
export function projectPoint(p, view = 'axon') {
  if (!Array.isArray(p) || p.length !== 3 || !p.every(finite)) return null;
  if (view === 'front') return [p[0], -p[2]];
  if (view === 'top') return [p[0], -p[1]];
  return [(p[0]-p[1])*.8660254, (p[0]+p[1])*.5-p[2]];
}

// Support types (almond:support on a Rhino support point). The native engine's parse_support is the reference.
export const SUPPORT_TYPES = ['fixed', 'pinned', 'roller', 'roller-x', 'roller-y', 'spring'];
const SPRING_KEYS = ['kx', 'ky', 'kz', 'rx', 'ry', 'rz'];
// "roller-x kz=5000" -> {type:'roller-x', springs:'kz=5000'}; no text -> the default
export function splitSupportSpec(spec) {
  const words = String(spec ?? '').trim().toLowerCase().split(/[\s,]+/).filter(Boolean);
  if (!words.length) return {type: '', springs: ''};
  const type = words[0] === 'pin' ? 'pinned' : words[0];
  return {type: SUPPORT_TYPES.includes(type) ? type : words[0], springs: words.slice(1).join(' ')};
}
// The text to write: '' (default) or "<type> [k=v ...]"; null when the springs are not k=v pairs with known keys.
export function supportSpec(type, springs) {
  const parts = String(springs ?? '').trim().toLowerCase().replace(/:/g, '=').split(/[\s,]+/).filter(Boolean);
  if (!type) return parts.length ? null : '';
  if (!parts.every(p => { const [k, v, ...rest] = p.split('='); return !rest.length && SPRING_KEYS.includes(k) && v !== '' && Number(v) >= 0; }))
    return null;
  if (type === 'spring' && !parts.some(p => Number(p.split('=')[1]) > 0)) return null;
  return [type, ...parts].join(' ');
}
// Symbol family for a support label (same rule as the Rhino overlay): fixed, pinned, roller or spring.
export function supportGlyph(label, fallbackFixed = true) {
  const t = String(label ?? '').trim().toLowerCase();
  if (!t) return fallbackFixed ? 'fixed' : 'pinned';
  if (t.startsWith('spring') || t.includes('=')) return 'spring';
  if (t.startsWith('roller')) return 'roller';
  return t.startsWith('fixed') ? 'fixed' : 'pinned';
}
// The number a support point has in the Supports table (1-based, in the order the table lists them), or 0
// for a support the table does not list (the lowest nodes taken when no support points were selected).
// Points are in metres; the solver reports them with rounding, so they match within 0.1 mm.
export function supportNumber(point, rows) {
  if (!Array.isArray(point)) return 0;
  const i = (rows || []).findIndex(s => Array.isArray(s?.point) && s.point.length === point.length &&
    s.point.every((v, k) => Math.abs(Number(v) - Number(point[k])) < 1e-4));
  return i + 1;
}
// The diagram label of support number n beside its symbol at (x, y); empty for an unnumbered support.
export function supportTag(n, x, y, colour = 'var(--diagram-support,#237963)') {
  if (!n) return '';
  const r = v => Math.round(v * 10) / 10;
  return '<text x="' + r(x + 9) + '" y="' + r(y + 13) + '" font-size="10" font-weight="600" fill="' + colour + '">' + n + '</text>';
}
// SVG markup of a support symbol under the point (x, y) of the panel diagram.
export function supportSymbol(glyph, x, y, colour = 'var(--diagram-support,#237963)') {
  const r = v => Math.round(v * 10) / 10;
  if (glyph === 'fixed')
    return '<path d="M ' + r(x - 7) + ' ' + r(y + 3) + ' h 14 v 7 h -14 Z" fill="' + colour + '"/>';
  if (glyph === 'spring')
    return '<path d="M ' + r(x) + ' ' + r(y + 2) + ' l 5 2 l -10 3 l 10 3 l -10 3 l 5 2 M ' + r(x - 7) + ' ' + r(y + 16) + ' h 14" fill="none" stroke="' + colour + '" stroke-width="1.6"/>';
  const tri = '<path d="M ' + r(x) + ' ' + r(y + 2) + ' l -7 11 h 14 Z" fill="none" stroke="' + colour + '" stroke-width="2"/>';
  if (glyph === 'roller')
    return tri + '<circle cx="' + r(x - 4) + '" cy="' + r(y + 15.5) + '" r="2" fill="' + colour + '"/><circle cx="' + r(x + 4) + '" cy="' + r(y + 15.5) + '" r="2" fill="' + colour + '"/>';
  return tri;
}
