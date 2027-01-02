import test from 'node:test';
import assert from 'node:assert/strict';
import {metricState, utilizationFor, utilizationColour, projectPoint, engineLabel, stabilityState} from '../almond_mcp/library_ui/analysis-view.mjs';

test('missing and estimated metrics cannot appear as a completed Karamba check', () => {
  for (const result of [undefined, {}, {status:'pass', results:{}},
    {status:'pass', results:{analysis_method:'rule_based', max_deflection_mm:0, utilization_ratio:0}}]) {
    const state=metricState(result);
    assert.equal(state.complete, false);
    assert.equal(state.deflection, null);
    assert.equal(state.utilization, null);
  }
});
test('zero is a valid measured value only with explicit availability', () => {
  const result={status:'pass',results:{analysis_method:'api', displacement_available:true,
    utilization_available:true, max_deflection_mm:0, utilization_ratio:0, deflection_limit_mm:20}};
  assert.deepEqual(metricState(result), {complete:true,deflection:0,utilization:0,limit:20});
  for (const value of [undefined, NaN, Infinity]) {
    assert.equal(metricState({...result,results:{...result.results,max_deflection_mm:value}}).complete,false);
  }
  assert.equal(metricState({...result,status:'incomplete'}).complete,false);
  assert.equal(metricState({...result,results:{...result.results,utilization_available:false}}).utilization,null);
});
test('split member colouring uses the largest mapped utilization; absent data stays neutral', () => {
  const entries=[{source_guids:['a'],utilization:.3},{source_guids:['a','b'],utilization:1.2},
    {source_guids:['a'],utilization:NaN}];
  assert.equal(utilizationFor(['a'],entries),1.2);
  assert.equal(utilizationFor(['c'],entries),null);
  assert.equal(utilizationColour(utilizationFor(['c'],entries)),'#93958b');
  assert.notEqual(utilizationColour(.3),utilizationColour(1.2));
});
test('diagram views preserve coordinates and reject nonfinite geometry', () => {
  assert.deepEqual(projectPoint([2,3,4],'front'),[2,-4]);
  assert.deepEqual(projectPoint([2,3,4],'top'),[2,-3]);
  assert.equal(projectPoint([2,Infinity,4]),null);
  assert.equal(projectPoint([2,3]),null);
});
test('the native engine counts as a completed analysis; estimates still do not', () => {
  const result={status:'fail',results:{analysis_method:'native', displacement_available:true,
    utilization_available:true, max_deflection_mm:25.9, utilization_ratio:.98, deflection_limit_mm:24.8,
    design_basis:'en1990', stability:{mode:'auto', method:'first-order', min_alpha_cr:126.1}}};
  assert.deepEqual(metricState(result), {complete:true,deflection:25.9,utilization:.98,limit:24.8});
  assert.equal(engineLabel(result,{uls_combination:'6.10'}),'Almond native · first-order · EN 1990');
  assert.equal(engineLabel({results:{analysis_method:'api'}}),'Karamba · first-order analysis');
  assert.equal(engineLabel({results:{analysis_method:'rule_based'}}),'No completed analysis');
});
test('stability reads alpha_cr against the EN 1993 thresholds', () => {
  const at=(alpha,method='first-order')=>stabilityState({results:{stability:{mode:'auto',method,min_alpha_cr:alpha}}});
  assert.match(at(126.1).basis,/adequate/);
  assert.match(at(5.97,'second-order (P-Delta)').basis,/second-order/);
  assert.equal(at(null,'unstable').value,'Unstable');
  assert.equal(stabilityState({results:{stability:{mode:'off'}}}),null);
  assert.equal(stabilityState({results:{}}),null);
  assert.equal(stabilityState({results:{}},{buckling:{alpha_cr:5.966,combination:'ULS 6.10'}}).value,'αcr = 5.97');
});
test('the method line names the design code profile that was applied', () => {
  const r={results:{analysis_method:'native',stability:{method:'second-order (P-Delta)'}},
    design_code:{id:'sg',name:'Singapore NA',uls_expression:'6.10ab'}};
  assert.equal(engineLabel(r),'Almond native · second-order (P-Delta) · Singapore NA · ULS 6.10ab');
  assert.equal(engineLabel({...r,design_code:{id:'off',name:'Off'}}),'Almond native · second-order (P-Delta) · unfactored G + Q');
});
test('an indicative (concrete/timber) result is complete but not a pass or fail', () => {
  const r={status:'indicative',results:{analysis_method:'native',displacement_available:true,utilization_available:true,
    max_deflection_mm:14.1,utilization_ratio:0.52,deflection_limit_mm:129.4}};
  assert.equal(metricState(r).complete,true);
});
test('support specs round-trip between the picker and almond:support text', async () => {
  const {splitSupportSpec, supportSpec, supportGlyph, supportSymbol} = await import('../almond_mcp/library_ui/analysis-view.mjs');
  assert.deepEqual(splitSupportSpec('roller-x kz=5000'), {type:'roller-x', springs:'kz=5000'});
  assert.deepEqual(splitSupportSpec(null), {type:'', springs:''});
  assert.deepEqual(splitSupportSpec('Pin'), {type:'pinned', springs:''});
  assert.equal(supportSpec('', ''), '');                                  // default: clear the user text
  assert.equal(supportSpec('fixed', 'RX=8000, ry:8000'), 'fixed rx=8000 ry=8000');
  assert.equal(supportSpec('spring', 'kz=50000'), 'spring kz=50000');
  for (const [type, springs] of [['', 'kz=1'], ['spring', ''], ['spring', 'kz=0'], ['fixed', 'kq=5'], ['fixed', 'kz'], ['fixed', 'kz=-1']])
    assert.equal(supportSpec(type, springs), null, type + ' ' + springs);
  assert.equal(supportGlyph('fixed rx=8000'), 'spring');
  assert.equal(supportGlyph('roller-y'), 'roller');
  assert.equal(supportGlyph('', false), 'pinned');
  assert.equal(supportGlyph(null, true), 'fixed');
  for (const g of ['fixed', 'pinned', 'roller', 'spring']) assert.match(supportSymbol(g, 10, 20), /^<path /);
});

test('support points in the diagram carry their Supports table row number', async () => {
  const {supportNumber, supportTag} = await import('../almond_mcp/library_ui/analysis-view.mjs');
  const rows = [{point: [0, 0, 0], spec: ''}, {point: [4, 0, 0], spec: 'roller'}, {point: [8, 0.5, 0], spec: 'fixed'}];
  assert.equal(supportNumber([4, 0, 0], rows), 2);
  assert.equal(supportNumber([8.00004, 0.5, 0], rows), 3);      // as the solver reports it, rounded
  assert.equal(supportNumber([2, 0, 0], rows), 0);              // a lowest node the table does not list
  assert.equal(supportNumber([0, 0, 0], undefined), 0);
  assert.match(supportTag(2, 100, 50), />2<\/text>$/);
  assert.equal(supportTag(0, 100, 50), '');
});

test('storey drift gets its own Results card when the frame has storeys', async () => {
  const {driftState} = await import('../almond_mcp/library_ui/analysis-view.mjs');
  const governing = {z_bottom_m: 0, z_top_m: 3, height_m: 3, drift_mm: 27.8, limit_mm: 10, utilization: 2.78};
  const over = driftState({results: {storey_drift: {checked: true, limit_ratio: 300, governing}}});
  assert.equal(over.value, '27.8 mm');
  assert.ok(over.over);
  assert.match(over.basis, /h\/300 = 10\.0 mm.*governs/);
  const info = driftState({results: {storey_drift: {checked: false, limit_ratio: 300, governing}}});
  assert.ok(!info.over);
  assert.match(info.basis, /for information/);
  assert.equal(driftState({results: {storey_drift: {governing: null}}}), null);
  assert.equal(driftState({results: {}}), null);
});
