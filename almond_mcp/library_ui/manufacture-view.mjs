// What the Manufacture workspace shows of a laser-cut or 3D-print reply: plain text and rows, no DOM, so that
// it is tested without a browser (tests/manufacture_view.test.mjs). The replies are those of
// almond_mcp/manufacture (laser_cut.run, print_3d.run), passed on by the Rhino panel.

const num = (value, digits = 1) => Number.isFinite(Number(value)) ? String(Number(Number(value).toFixed(digits))) : '?';
// A table column: the same number of decimals on every row.
const fixed = (value, digits) => Number.isFinite(Number(value)) ? Number(value).toFixed(digits) : '?';
const plural = (n, word) => `${n} ${word}${Number(n) === 1 ? '' : 's'}`;
const attention = n => n ? ` ${n} ${n === 1 ? 'needs' : 'need'} attention.` : '';

/** Seconds as a slicer shows them: "under a minute", "42m", "8h 23m". */
export function minutes(seconds) {
  const m = Math.round((Number(seconds) || 0) / 60);
  if (m < 1) return 'under a minute';
  return m >= 60 ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m` : `${m}m`;
}

/** A colour the page may put in a style attribute: only #rrggbb from the engine, else none. */
export function swatch(colour) {
  return /^#[0-9a-f]{6}$/i.test(String(colour || '')) ? String(colour) : '';
}

/** One flagged object as a line: "wall (part A3): thicker than the sheet ...". */
export function flagLines(flags) {
  return (Array.isArray(flags) ? flags : []).map(f =>
    `${f?.object || 'object'}${f?.part ? ` (${f.part})` : ''}: ${f?.fix || 'needs attention'}`);
}

export function decisionLines(reply) {
  const lines = (Array.isArray(reply?.decisions) ? reply.decisions : []).map(String);
  if (reply?.truncated) lines.push(String(reply.truncated));
  return lines;
}

export function laserFacts(reply) {
  const sheets = Array.isArray(reply?.sheets) ? reply.sheets : [];
  const used = sheets.length ? sheets.reduce((sum, s) => sum + (Number(s.used) || 0), 0) / sheets.length : 0;
  return [
    ['Parts', String(reply?.parts ?? 0)],
    ['Pieces to cut', String(reply?.pieces_to_cut ?? 0)],
    ['Sheets', sheets.length ? `${sheets.length}, ${Math.round(used * 100)}% used on average` : '0'],
    ['Scale', String(reply?.scale || '1:1')],
  ];
}

export function sheetRows(reply) {
  return (Array.isArray(reply?.sheets) ? reply.sheets : []).map(s => [
    `${s.material || 'sheet'} ${s.sheet ?? ''}`.trim() + (s.oversize ? ' · larger than the sheet' : ''),
    `${num(s.size_mm?.[0])} × ${num(s.size_mm?.[1])} mm`,
    `${Math.round(100 * (Number(s.used) || 0))}%`,
    (Array.isArray(s.parts) ? s.parts : []).join(' '),
  ]);
}

export function laserHeadline(reply) {
  const sheets = Array.isArray(reply?.sheets) ? reply.sheets.length : 0, flags = flagLines(reply?.flags).length;
  return `${plural(reply?.parts ?? 0, 'part')}, ${plural(reply?.pieces_to_cut ?? 0, 'piece')} to cut on ` +
    `${plural(sheets, 'sheet')} at ${reply?.scale || '1:1'}.` + attention(flags) + ' Undo in Rhino removes the sheets.';
}

export function printFacts(reply) {
  const use = reply?.filament_use || {}, set = reply?.settings || {}, tree = reply?.tree_supports;
  const size = Array.isArray(reply?.size_mm) ? reply.size_mm : [];
  const support = Number(use.support_grams) || 0;
  const facts = [
    ['Print time', String(reply?.time?.total || '?')],
    ['Filament', `${num(use.grams)} g · ${num(use.metres, 2)} m` + (use.cost != null ? ` · cost ${num(use.cost, 2)}` : '')],
  ];
  if (support > 0.05) facts.push(['Of it supports', `${num(support)} g`]);
  if (tree) facts.push(['Tree supports', `${tree.contact_points ?? 0} contact points, ${plural(tree.trunks_on_bed ?? 0, 'trunk')} on the bed` +
    (tree.on_model ? `, ${tree.on_model} resting on the model` : '')]);
  facts.push(['Layers', `${reply?.layers ?? 0} at ${num(reply?.layer_height_mm, 2)} mm`]);
  if (set.infill_pattern) facts.push(['Infill', `${num(set.infill_percent)} % ${String(set.infill_pattern).replace(/_/g, ' ')}`]);
  if (size.length === 3) facts.push(['Printed size', `${num(size[0])} × ${num(size[1])} × ${num(size[2])} mm (${reply?.scale || '1:1'})`]);
  facts.push(['Printer', String(reply?.printer || '?')]);
  facts.push(['Material', `${reply?.filament || 'filament'}` + (set.nozzle_temperature_c != null
    ? ` · nozzle ${set.nozzle_temperature_c} °C, bed ${set.bed_temperature_c} °C` : '')]);
  const gcode = reply?.gcode;
  if (gcode) facts.push(['G-code (experimental)', gcode.written
    ? `${gcode.flavour === 'klipper' ? 'Klipper' : 'Marlin'}, ` + (gcode.checked ? 'read back and checked' : 'check failed: ' + (gcode.problems || []).join('; '))
    : String(gcode.message || 'not written')]);
  return facts;
}

/** Rows of the line-type table: [colour, name, length, filament, time]. */
export function lineRows(reply) {
  return (Array.isArray(reply?.line_types) ? reply.line_types : []).map(r => [
    swatch(r.colour), String(r.line_type || ''), `${fixed(r.length_m, 1)} m`, `${fixed(r.filament_g, 2)} g`, minutes(r.time_s)]);
}

export function printHeadline(reply) {
  const use = reply?.filament_use || {}, flags = flagLines(reply?.flags).length;
  return `About ${reply?.time?.total || '?'} and ${num(use.grams)} g of ${reply?.filament || 'filament'}, ${reply?.layers ?? 0} layers.` +
    attention(flags) + ' An estimate. Undo in Rhino removes the preview.';
}

/** Which "Show in Rhino" boxes mean anything for this preview. */
export function previewParts(reply) {
  const use = reply?.filament_use || {}, rhino = reply?.rhino || {};
  return {body: true, lines: (rhino.layer_lines ?? 1) > 0, support: (Number(use.support_grams) || 0) > 0,
          paths: (rhino.path_curves ?? 0) > 0, bed: true};
}

/** The engine's note on thinned tool paths, in the words of this page's own control. */
export function previewNote(reply) {
  const note = reply?.rhino?.note;
  if (!note) return '';
  return 'Preview: ' + String(note).replace(/;?\s*toolpaths 'all' draws every layer/, '') +
    '. Under "Tool paths in the preview", Every layer draws them all.';
}

/** An error and the first flagged objects behind it, as one message. */
export function errorText(reply) {
  const flags = flagLines(reply?.flags);
  return [String(reply?.message || 'The engine returned no result.'), ...flags.slice(0, 3),
          ...(flags.length > 3 ? [`and ${flags.length - 3} more.`] : [])].join(' ');
}
