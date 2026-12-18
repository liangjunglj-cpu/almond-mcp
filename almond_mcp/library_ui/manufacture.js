// Manufacture workspace: laser-cut sheets and the 3D-print preview. The page holds the settings and shows the
// result; the work is done by the manufacture engine (almond-mcp laser / print) through the Rhino panel: the
// same preparation as the AlmondLaserCut and AlmondPrint3D commands and the MCP tools.
import {laserFacts, sheetRows, laserHeadline, printFacts, lineRows, printHeadline, previewParts, previewNote,
        flagLines, decisionLines, errorText} from './manufacture-view.mjs';
import {showLaserDrawings} from './laser.js';

const el=id=>document.getElementById(id);
const token=new URLSearchParams(location.search).get('bridge')||'';
const native=/^[a-f0-9]{32}$/.test(token) && new URLSearchParams(location.search).get('panel')==='1';
const TABS=['laser','print'];
const RUN={laser:'Make sheets from Rhino selection ↗',print:'Slice and preview Rhino selection ↗'};
// request key -> [element id, kind of control]; the keys are those of laser_cut.run and print_3d.run
const FIELDS={
  laser:{material:['mk-laser-material','text'],thickness_mm:['mk-laser-thickness','number'],scale:['mk-laser-scale','number'],
    sheet_width_mm:['mk-laser-width','number'],sheet_height_mm:['mk-laser-height','number'],spacing_mm:['mk-laser-spacing','number'],
    kerf_mm:['mk-laser-kerf','number'],living_hinges:['mk-laser-hinges','check'],engrave_marks:['mk-laser-marks','check'],
    assembly_preview:['mk-laser-assembly','check'],labels:['mk-laser-labels','text'],label_format:['mk-laser-format','text'],
    rotation:['mk-laser-rotation','text'],colour_by:['mk-laser-colour','text'],laser_power_w:['mk-laser-power','number']},
  print:{printer:['mk-print-printer','text'],filament:['mk-print-filament','text'],layer_height_mm:['mk-print-layer','number'],
    scale:['mk-print-scale','number'],supports:['mk-print-supports','text'],wall_loops:['mk-print-walls','number'],
    infill_percent:['mk-print-infill','number'],infill_pattern:['mk-print-pattern','text'],support_angle:['mk-print-angle','number'],
    brim:['mk-print-brim','text'],toolpaths:['mk-print-paths','text'],gcode:['mk-print-gcode','check'],gcode_flavour:['mk-print-flavour','text']},
};
let busy=false,active='laser';

function message(s,state='info'){el('mk-message').textContent=s;el('mk-status').dataset.state=state;}
function setBusy(on){
  busy=on;
  el('mk-run').disabled=on||!native;
  document.querySelectorAll('#manufacture-page [data-make],#manufacture-page [data-show]').forEach(n=>{n.disabled=on||!native||n.dataset.off==='1';});
}
function store(key,value){try{localStorage.setItem(key,JSON.stringify(value));}catch{}}
function recall(key,fallback){try{const v=JSON.parse(localStorage.getItem(key));return v??fallback;}catch{return fallback;}}

function showTab(name){
  active=TABS.includes(name)?name:'laser';
  for(const t of TABS){
    const tab=el('mtab-'+t),on=t===active;
    tab.setAttribute('aria-selected',on);tab.tabIndex=on?0:-1;el('mpane-'+t).hidden=!on;
  }
  el('mk-run').textContent=RUN[active];
  store('almond-make-tab',active);
}
document.querySelectorAll('[data-mtab]').forEach(b=>b.addEventListener('click',()=>showTab(b.dataset.mtab)));
document.querySelector('.make-tabs').addEventListener('keydown',e=>{
  const step=e.key==='ArrowRight'?1:e.key==='ArrowLeft'?-1:0;
  if(!step)return;e.preventDefault();
  const next=TABS[(TABS.indexOf(active)+step+TABS.length)%TABS.length];showTab(next);el('mtab-'+next).focus();
});

// The settings of one tab as the request. A number outside its field's limits is said, not sent.
function settings(kind){
  const out={};
  for(const [key,[id,type]] of Object.entries(FIELDS[kind])){
    const n=el(id);
    if(type==='check'){out[key]=n.checked;continue;}
    if(type==='text'){out[key]=n.value;continue;}
    const v=Number(n.value),label=n.closest('label').firstChild.textContent.trim();
    if(n.value.trim()===''||!Number.isFinite(v)||v<Number(n.min)||v>Number(n.max)){
      message(`${label} must be a number from ${n.min} to ${n.max}.`,'error');
      const fold=n.closest('details');if(fold)fold.open=true;
      n.focus();return null;
    }
    out[key]=v;
  }
  return out;
}
function remember(kind){
  const kept={};
  for(const [key,[id,type]] of Object.entries(FIELDS[kind]))kept[key]=type==='check'?el(id).checked:el(id).value;
  store('almond-make-'+kind,kept);
}
function restore(kind){
  const kept=recall('almond-make-'+kind,{});
  for(const [key,[id,type]] of Object.entries(FIELDS[kind])){
    if(!(key in kept))continue;
    const n=el(id);
    if(type==='check')n.checked=!!kept[key];
    else if(type==='text'){if([...n.options].some(o=>o.value===kept[key]))n.value=kept[key];}
    else if(Number.isFinite(Number(kept[key]))&&String(kept[key]).trim()!=='')n.value=kept[key];
  }
}

function request(action,input){
  if(!native){message('Open AlmondManufacture in Rhino to use this workspace with your model.','info');return false;}
  if(busy)return false;
  setBusy(true);
  message({laser:'Preparing the Rhino selection. If nothing is selected, pick the solids in Rhino and press Enter. Esc cancels.',
    print:'Slicing the Rhino selection. If nothing is selected, pick the objects in Rhino and press Enter. Esc cancels.'}[action]||'Working in Rhino…','busy');
  // Only the dock panel intercepts this navigation; there is no HTTP write API.
  location.href='/almond-action/'+token+'/manufacture/'+action+'?data='+encodeURIComponent(JSON.stringify(input));
  return true;
}

function facts(id,pairs){
  el(id).replaceChildren(...pairs.flatMap(([k,v])=>{
    const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=k;dd.textContent=v;return [dt,dd];}));
}
function list(id,lines){el(id).replaceChildren(...lines.map(s=>{const li=document.createElement('li');li.textContent=s;return li;}));}
function rows(id,data,first){
  el(id).querySelector('tbody').replaceChildren(...data.map(r=>{
    const tr=document.createElement('tr');
    r.forEach((v,i)=>{const td=document.createElement('td');if(i===0&&first)first(td,v);else td.textContent=v;tr.append(td);});
    return tr;}));
}
function common(kind,p){
  const flags=flagLines(p.flags);
  list(`mk-${kind}-flags`,flags);el(`mk-${kind}-flagged`).hidden=!flags.length;
  list(`mk-${kind}-decisions`,decisionLines(p));
  el(`mk-${kind}-result`).hidden=false;
  return flags.length;
}
function showLaser(p){
  facts('mk-laser-facts',laserFacts(p));
  rows('mk-laser-sheets',sheetRows(p));
  el('mk-laser-hint').hidden=!p.scale_hint;
  showLaserDrawings(p);
  message(laserHeadline(p),common('laser',p)?'warn':'ok');
}
function showPrint(p){
  facts('mk-print-facts',printFacts(p));
  // the first cell is [colour, name]: a swatch in the engine's line-type colour, then the name
  rows('mk-print-lines',lineRows(p).map(r=>[[r[0],r[1]],r[2],r[3],r[4]]),(td,[colour,name])=>{
    const dot=document.createElement('i');dot.className='make-swatch';if(colour)dot.style.background=colour;
    td.append(dot,name);});
  const note=previewNote(p);el('mk-print-note').textContent=note;el('mk-print-note').hidden=!note;
  const parts=previewParts(p);
  document.querySelectorAll('#manufacture-page [data-show]').forEach(n=>{
    n.dataset.off=parts[n.dataset.show]?'0':'1';n.checked=!!parts[n.dataset.show];});
  message(printHeadline(p),common('print',p)?'warn':'ok');
  window.almondPrintResult?.(p);       // print-viewer.js: the tool-path viewer, whose timeline follows
}

el('mk-run').addEventListener('click',()=>{
  const input=settings(active);
  if(!input)return;
  remember(active);
  request(active,input);
});
document.querySelectorAll('#manufacture-page [data-make]').forEach(b=>b.addEventListener('click',()=>request(b.dataset.make,{kind:b.dataset.kind})));
document.querySelectorAll('#manufacture-page [data-show]').forEach(n=>n.addEventListener('change',()=>{
  const layers={};
  document.querySelectorAll('#manufacture-page [data-show]').forEach(m=>{layers[m.dataset.show]=m.checked;});
  if(!request('show',{layers}))n.checked=!n.checked;       // not sent: the box goes back to what Rhino shows
}));
for(const kind of TABS)for(const [id] of Object.values(FIELDS[kind]))el(id).addEventListener('change',()=>remember(kind));

window.almondManufactureRequest=request;     // for print-viewer.js
window.almondManufactureReceive=p=>{
  if(p.kind==='progress'){message(p.message,'busy');return;}
  if(p.kind==='timeline'){window.almondPrintTimeline?.(p);return;}       // pieces of the tool-path timeline
  try{
    if(p.kind==='error')message(errorText(p),'error');
    else if(p.kind==='cancelled')message(p.message||'Cancelled. Nothing was added.','info');
    else if(p.kind==='notice'){
      if(p.cleared==='laser'||p.cleared==='print')el(`mk-${p.cleared}-result`).hidden=true;
      if(p.cleared==='print')window.almondPrintResult?.(null);
      message(p.message,'ok');
    }
    else if(p.kind==='laser')showLaser(p);
    else if(p.kind==='print')showPrint(p);
  }
  // a reply the page cannot draw must say so, not leave the workspace busy
  catch(e){message('Rhino finished, but the result could not be shown: '+e.message,'error');}
  setBusy(false);
};

for(const kind of TABS)restore(kind);
showTab(recall('almond-make-tab','laser'));
if(native){el('mk-native-note').hidden=true;message('Select objects in Rhino, then run. The model is never changed: the result is added beside it.','idle');}
else message('Open AlmondManufacture in Rhino to use this workspace with your model.','info');
setBusy(false);
