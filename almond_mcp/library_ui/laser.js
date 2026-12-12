// The laser tab's drawings: a thumbnail of each sheet tinted by level or material, the legend, the suggested
// laser settings and the material totals. Built with DOM calls from laser-view.mjs data; nothing from the
// reply is parsed as HTML.
import {sheetMaps, legendRows, settingsRows, settingsNote, totalsFacts} from './laser-view.mjs';

const el = id => document.getElementById(id);
const SVG = 'http://www.w3.org/2000/svg';
const svg = (name, attrs = {}) => {
  const n = document.createElementNS(SVG, name);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  return n;
};

function thumbnail(map) {
  const figure = document.createElement('figure');
  const pic = svg('svg', {viewBox: map.viewBox, role: 'img', 'aria-label': map.title, class: 'laser-map'});
  pic.append(svg('rect', {x: 0, y: 0, width: map.width, height: map.height, class: 'laser-sheet'}));
  const parts = svg('g', {transform: map.flip});
  for (const p of map.parts) {
    const path = svg('path', {d: p.d, fill: p.fill, 'fill-rule': 'evenodd', class: 'laser-part'});
    const title = svg('title'); title.textContent = p.label; path.append(title);
    parts.append(path);
  }
  pic.append(parts);
  for (const p of map.parts) {
    if (!p.at) continue;
    const t = svg('text', {x: p.at[0], y: map.height - p.at[1], 'font-size': map.text.toFixed(1), class: 'laser-label'});
    t.textContent = p.label;
    pic.append(t);
  }
  const caption = document.createElement('figcaption');
  caption.textContent = map.title;
  figure.append(pic, caption);
  return figure;
}

/** Fill the laser result's maps, legend, settings and totals; an older reply without them leaves them hidden. */
export function showLaserDrawings(reply) {
  const maps = sheetMaps(reply);
  el('mk-laser-maps').replaceChildren(...maps.map(thumbnail));
  el('mk-laser-maps').hidden = !maps.length;

  const legend = legendRows(reply);
  el('mk-laser-legend').replaceChildren(...legend.map(([colour, text]) => {
    const li = document.createElement('li'), chip = document.createElement('span');
    chip.className = 'make-swatch'; chip.style.background = colour;
    li.append(chip, document.createTextNode(text));
    return li;
  }));
  el('mk-laser-legend').hidden = !legend.length;

  const rows = settingsRows(reply);
  el('mk-laser-settings').querySelector('tbody').replaceChildren(...rows.map(r => {
    const tr = document.createElement('tr');
    r.forEach(v => { const td = document.createElement('td'); td.textContent = v; tr.append(td); });
    return tr;
  }));
  el('mk-laser-settings-block').hidden = !rows.length;
  el('mk-laser-settings-note').textContent = settingsNote(reply);

  const totals = totalsFacts(reply);
  el('mk-laser-totals').replaceChildren(...totals.flatMap(([k, v]) => {
    const dt = document.createElement('dt'), dd = document.createElement('dd');
    dt.textContent = k; dd.textContent = v; return [dt, dd];
  }));
  el('mk-laser-totals').hidden = !totals.length;
}
