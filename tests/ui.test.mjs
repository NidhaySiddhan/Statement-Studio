import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {mkdtemp,rm,unlink} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {once} from 'node:events';
import {JSDOM} from 'jsdom';
import {build} from 'esbuild';

test('UI + real API: map, preview, import, ledger, reconcile, demo and remove import',async()=>{
 const dir=await mkdtemp(join(tmpdir(),'statement-ui-'));
 const nativeFetch=globalThis.fetch;
 const port=18764;const base=`http://127.0.0.1:${port}`;
 const server=spawn(process.env.PYTHON||'python',['-m','uvicorn','backend.app:app','--host','127.0.0.1','--port',String(port)],{env:{...process.env,STATEMENT_DB_DIR:dir},stdio:['ignore','pipe','pipe']});
 let logs='';server.stderr.on('data',b=>logs+=b);
 let dom,root;
 try {
  let ready=false;
  for(let i=0;i<100;i++){try{ready=(await nativeFetch(base+'/api/health')).ok;}catch{}if(ready)break;if(server.exitCode!==null)throw Error(logs);await new Promise(r=>setTimeout(r,50));}
  assert.ok(ready,logs);
  dom=new JSDOM('<!doctype html><div id="root"></div>',{url:base,pretendToBeVisual:true});
  for(const name of ['window','document','HTMLElement','HTMLInputElement','HTMLSelectElement','HTMLFormElement','Event','MouseEvent','FormData'])Object.defineProperty(globalThis,name,{configurable:true,value:dom.window[name]});
  globalThis.confirm=()=>true;
  globalThis.fetch=(url,options)=>nativeFetch(new URL(url,base),options);
  globalThis.IS_REACT_ACT_ENVIRONMENT=true;
  await build({entryPoints:['src/App.tsx'],outfile:'tests/.ui-app.cjs',bundle:true,platform:'node',format:'cjs',jsx:'automatic',external:['react','react-dom']});
  const React=await import('react');const {createRoot}=await import('react-dom/client');const {default:bundle}=await import('./.ui-app.cjs');const {act}=React;
  root=createRoot(document.getElementById('root'));
  const text=()=>document.body.textContent;
  async function waitFor(check){for(let i=0;i<100;i++){await act(async()=>{await new Promise(r=>setTimeout(r,20));});if(check())return;}throw Error('UI timeout: '+text());}
  const button=(name,scope=document)=>{const b=[...scope.querySelectorAll('button')].find(b=>(b.getAttribute('aria-label')||b.textContent.trim())===name);assert.ok(b,'button '+name);return b;};
  async function click(name,scope){await act(async()=>button(name,scope).click());}
  async function input(name,value){const el=document.querySelector(`[name="${name}"]`);assert.ok(el,name);await act(async()=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,value);el.dispatchEvent(new Event('input',{bubbles:true}));});}
  const nav=name=>click(name,document.querySelector('nav'));
  const state=async()=> (await nativeFetch(base+'/api/state')).json();
  await act(async()=>root.render(React.createElement(bundle.default)));await waitFor(()=>!text().includes('Loading your workspace'));
  await nav('Import statement');await click('Use fictional sample CSV');await waitFor(()=>text().includes('Tell us what each column means'));
  assert.equal(document.querySelector('[aria-label="Map date"]').value,'Date');
  await click('Validate & preview');await waitFor(()=>text().includes('Review before saving'));
  assert.ok(text().includes('1 potential duplicates'));assert.ok(text().includes('2 invalid'));
  await click('Import 6 selected rows');await waitFor(()=>text().includes('Imported 6 rows'));
  assert.equal((await state()).statements.length,6);
  assert.ok(text().includes('STREAMBOX SUBSCRIPTION'));
  await nav('Ledger');await input('description','GROCERY MART');await input('date','2026-10-03');await input('amount','1865.50');await click('Add entry');await waitFor(()=>text().includes('Ledger entry saved'));
  await nav('Reconcile');const row=[...document.querySelectorAll('tbody tr')].find(r=>r.textContent.includes('GROCERY MART'));
  await click('Find match',row);await waitFor(()=>text().includes('Confirm match'));
  await click('Confirm match');await waitFor(()=>text().includes('Match confirmed'));
  assert.equal((await state()).ledger[0].statement_id!==null,true);
  await click('Try demo');await waitFor(()=>text().includes('These are fictional records'));
  assert.equal((await state()).statements.length,6);
  await click('Exit demo');await waitFor(()=>!text().includes('Loading your workspace'));
  await nav('Import history');await click('Remove import');await waitFor(()=>text().includes('Import removed'));
  const final=await state();assert.equal(final.statements.length,0);assert.equal(final.ledger.length,1);assert.equal(final.ledger[0].statement_id,null);
  await act(async()=>root.unmount());root=null;
 } finally {
  if(root)root.unmount();dom?.window.close();globalThis.fetch=nativeFetch;
  if(server.exitCode===null){server.kill('SIGTERM');await once(server,'exit');}
  await rm(dir,{recursive:true,force:true});await unlink('tests/.ui-app.cjs').catch(()=>{});
 }
});
