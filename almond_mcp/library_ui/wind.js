// Wind workspace (BETA): one wind over the buildings of the model, drawn live in Rhino while it is solved. The solver
// and the live view are almond-mcp wind and WindView.cs; this page sets the study up and explains the result.
import {DIRECTIONS, sector, directionWords, roseSvg, speedFrom, caseText, planFacts, planWarnings, progressText, headline,
        resultFacts, keyLabels, resultWarnings, resultLimits, imageSource} from './wind-view.mjs';

const el=id=>document.getElementById(id);
const query=new URLSearchParams(location.search),token=query.get('bridge')||'';
const native=/^[a-f0-9]{32}$/.test(token) && query.get('panel')==='1';
let weather=null,result=null,busy=false,running=false;

function text(id,s){el(id).textContent=s;}
function message(s,kind='info'){text('wd-message',s);el('wd-status').dataset.state=kind;}
function lines(id,items){el(id).replaceChildren(...items.map(s=>{const i=document.createElement('li');i.textContent=s;return i;}));}
function facts(id,pairs){el(id).replaceChildren(...pairs.flatMap(([k,v])=>{
  const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=k;dd.textContent=v;return [dt,dd];}));}
// text fields, not type="number": that one drops a decimal comma while typing, and 22,5 became 225
function number(id){const v=el(id).value.trim().replace(',','.');return v===''?null:Number(v);}
const NUMBERS={'wd-speed':['speed',0.5,60],'wd-exact':['exact direction',0,360],'wd-height':['height above ground',0.5,20],
  'wd-ref-height':['height of the measured speed',2,200]};
function unreadable(){
  for(const [id,[name,low,high]] of Object.entries(NUMBERS)){
    const v=number(id);
    if(v!==null&&!(v>=low&&v<=high))return `Enter the ${name} as a number from ${low} to ${high}.`;
  }
  return '';
}

// ── the wind ──
function direction(){return number('wd-exact')??Number(el('wd-direction').value);}
function drawRose(){el('wd-rose').innerHTML=weather?roseSvg(weather.rose,direction()):'';}     // drawn from numbers only
function windText(){
  const mode=el('wd-case').value,c=weather?.cases?.[mode];
  text('wd-case-text',!(number('wd-speed')>0)?'Enter a wind speed to check the site or run.':c?caseText(c):`Wind from the ${directionWords(sector(direction()))} at ${number('wd-speed')??'?'} m/s.`);
}
function applyCase(){
  const c=weather?.cases?.[el('wd-case').value];
  if(c){el('wd-exact').value='';el('wd-direction').value=String(DIRECTIONS.indexOf(sector(c.direction))*22.5);el('wd-speed').value=c.speed;
    el('wd-reference').value='station';el('wd-ref-height').value=10;}
  drawRose();windText();ready();
}
function byHand(){el('wd-case').value='manual';drawRose();windText();ready();}
function showWeather(p){
  weather=p;
  text('wd-epw',`${p.location||p.file}${p.location&&p.file?' · '+p.file:''}`);
  for(const o of el('wd-case').options)if(o.value!=='manual')o.disabled=!p.cases?.[o.value];
  el('wd-case').value='prevailing';applyCase();
  message('The wind is set from the weather file. Next: check the site, or run.','ok');
}

// ── state of the page ──
let asked='';                                  // what the last site check was asked for
function site(){const s=settings();return JSON.stringify([s.scope,s.resolution,s.margins]);}
function settings(){
  return {speed:number('wd-speed'),direction:direction(),terrain:el('wd-terrain').value,scope:el('wd-scope').value,
    resolution:el('wd-resolution').value,display:el('wd-display').value,margins:el('wd-margins').value,
    pedestrian_height:number('wd-height')??1.5,reference:el('wd-reference').value,reference_height:number('wd-ref-height')??10};
}
function ready(){
  const ok=number('wd-speed')>0;
  for(const b of document.querySelectorAll('#wind-page [data-wind]')){
    const a=b.dataset.wind;
    b.disabled=!native||(a==='stop'?!running:busy||(a==='run'||a==='plan')&&!ok);
  }
  el('wd-run').hidden=running;el('wd-stop').hidden=!running;el('wd-progress').hidden=!running;
}
function setBusy(on,run=false){busy=on;running=on&&run;ready();}

const DOING={browse_epw:'Choose the weather file in Rhino…',plan:'Reading the buildings…',run:'Reading the buildings…',
  bake:'Adding the result to the model…',stop:'Stopping: saving the average so far…'};
function request(action,input={}){
  if(!native){message('Open AlmondWind in Rhino to use this workspace with your model.','info');return;}
  if(busy&&action!=='stop')return;
  if(action!=='stop'&&action!=='hello'){setBusy(true,action==='run');message(DOING[action]||'Working in Rhino…','busy');}
  if(action==='run'){el('wd-bar').value=0;}
  location.href='/almond-action/'+token+'/wind/'+action+'?data='+encodeURIComponent(JSON.stringify(input));
}
document.querySelectorAll('#wind-page [data-wind]').forEach(b=>b.addEventListener('click',()=>{
  const a=b.dataset.wind;
  if(a==='run'||a==='plan'){const wrong=unreadable();if(wrong){message(wrong,'error');return;}}
  if(a==='plan')asked=site();
  request(a,a==='run'||a==='plan'?settings():a==='bake'||a==='open_folder'?{run_id:result?.run_id||'',display:shown(result)}:{});
}));
el('wd-case').addEventListener('change',applyCase);
el('wd-direction').addEventListener('change',()=>{el('wd-exact').value='';
  const v=speedFrom(weather?.rose,direction());if(v!==null)el('wd-speed').value=v;byHand();});
el('wd-exact').addEventListener('change',()=>{const v=number('wd-exact');
  if(v!==null)el('wd-direction').value=String(DIRECTIONS.indexOf(sector(v))*22.5);byHand();});
el('wd-speed').addEventListener('input',byHand);
for(const id of ['wd-scope','wd-resolution','wd-margins'])el(id).addEventListener('change',forgetPlan);
el('wd-rose').addEventListener('click',e=>{
  const s=e.target.closest('[data-dir]');if(!s)return;
  el('wd-direction').value=s.dataset.dir;el('wd-direction').dispatchEvent(new Event('change'));
});

// ── replies ──
function showPlan(p){
  facts('wd-plan',planFacts(p));el('wd-plan').hidden=false;lines('wd-plan-notes',planWarnings(p));
  message('The site is ready. Run the study when the numbers look right.','ok');
}
// the checked numbers belong to the buildings and the ground they were checked with
function forgetPlan(){el('wd-plan').hidden=true;lines('wd-plan-notes',[]);}
function shown(r){return r?.display||'ratio';}
function showResult(p){
  result=p;
  el('wd-result').hidden=false;
  text('wd-headline',headline(p));facts('wd-facts',resultFacts(p));
  const src=imageSource(p);el('wd-image').hidden=!src;if(src)el('wd-image').src=src;
  const [a,b,c]=keyLabels(p);text('wd-key-low',a);text('wd-key-mid',b);text('wd-key-high',c);
  lines('wd-warnings',resultWarnings(p));lines('wd-limits',resultLimits(p));
}
function ground(n){text('wd-ground',n?`${n} object${n===1?'':'s'} marked as ground.`:'Objects on a layer named terrain or ground count as ground. Nothing else is marked.');}

window.almondWindReceive=p=>{
  if(p.kind==='progress'){if(!busy)setBusy(true);message(p.message,'busy');return;}
  if(p.kind==='frame'){setBusy(true,true);el('wd-bar').value=Number(p.progress)||0;message(progressText(p)+'. Watch it in the Rhino viewport.','busy');return;}
  if(p.kind==='hello'){
    ground(p.ground);if(p.result)showResult(p.result);setBusy(!!p.busy,!!p.running);
    if(p.running)message('A wind study is running.','busy');return;
  }
  if(p.kind==='busy'){message(p.message,'busy');return;}
  try{
    if(p.kind==='error')message(p.message,'error');
    else if(p.kind==='notice')message(p.message,'ok');
    else if(p.kind==='ground'){ground(p.count);forgetPlan();if(p.message)message(p.message,'ok');}
    else if(p.kind==='weather')showWeather(p);
    else if(p.kind==='plan'){
      if(asked===site())showPlan(p);else message('The settings changed during the check. Check the site again.','info');
    }
    else if(p.kind==='result'){showResult(p);message(headline(p),p.performance?.state==='converged'?'ok':'warn');el('wd-result').scrollIntoView({block:'start'});}
  }
  // a reply the page cannot draw must say so, not leave the workspace busy
  catch(e){message('Rhino finished, but the result could not be shown: '+e.message,'error');}
  setBusy(false);
};

el('wd-direction').replaceChildren(...DIRECTIONS.map((d,i)=>{const o=document.createElement('option');o.value=String(i*22.5);
  o.textContent=`${d} · ${directionWords(d)}`;return o;}));
el('wd-direction').value='225';
for(const o of el('wd-case').options)if(o.value!=='manual')o.disabled=true;
el('wd-case').value='manual';
ground(0);windText();
if(native){el('wd-native-note').hidden=true;message('Set the wind, then run. Your model is not changed.','idle');}
else message('Open AlmondWind in Rhino to use this workspace with your model.','info');
setBusy(false);
// What Rhino knows already (weather file, a running study, the last result). Asked when the page is first opened, as
// reading the weather starts the solver, and only once Rhino takes requests: it ignores those of a page that is still
// loading. The pause keeps clear of the Environment workspace's request on the same signal: a new one replaces it.
let rhinoReady=false,greeted=false;
function greet(){if(native&&rhinoReady&&!greeted&&location.hash==='#wind'){greeted=true;setTimeout(()=>request('hello'),600);}}
window.addEventListener('almond-rhino-ready',()=>{rhinoReady=true;greet();});
window.addEventListener('hashchange',greet);
