// Run the real panel handlers with deterministic browser I/O and no accounts.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
class Element {
  constructor(text='', value='') {
    this.textContent=text; this.value=value; this.children=[]; this.dataset={};
    this.classList={toggle(){},contains(){return false;}};
  }
  append(...nodes){for(const node of nodes){node.parentElement=this; this.children.push(node);}}
  prepend(node){this.children.unshift(node);}
  replaceChildren(...nodes){this.children=[]; this.append(...nodes);}
  get options(){return this.children;}
  get selectedOptions(){return this.children.filter(n=>n.value===this.value);}
  setAttribute(){}
  querySelector(selector){return selector==='h2'?new Element():null;}
  remove(){this.removed=true;}
}
const ids=new Map();
function el(id){if(!ids.has(id)) ids.set(id,new Element());return ids.get(id);}
el('pinned-items').parentElement=new Element();
el('welcome').content={cloneNode:()=>new Element()};
const source=fs.readFileSync('hub/static/app.js','utf8');
const target={id:'codex',name:'Codex',installed:true,history_allowed:true,
  options:{send:['--model'],resume:['--model','--effort']},capabilities:{send:true,resume:true}};
const state={agents:[target],history_roots:{codex:'/history'},workspace_by_runtime:{local:['/a']},
  models_by_agent:{codex:{current:'new',items:[{id:'new'},{id:'old',efforts:['high']}]}},
  native_metadata_by_agent:{codex:{catalog:[{path:'/a',roots:['/a','/b'],project_id:'proj',name:'A'}],
    sessions:[{session_id:'1',model:'old',project_id:'proj',effort:'high'}]}},
  desktop_sidebar:{projects:[{path:'/a',pinned:true}],membership:{'2':null}}};
let polls=0, sends=0;
const fetch=async (url,init)=>{
  const ok=value=>({ok:true,json:async()=>value});
  if(url==='/api/status')return ok(state);
  const {name,arguments:args}=JSON.parse(init.body);
  if(name==='sessions_list'||name==='session_read')return ok({items:[],total:0});
  if(name==='message_send'){
    sends++; assert.equal(args.model,undefined); assert.equal(args.effort,undefined);
    return ok({job_id:'one'});
  }
  assert.equal(name,'job_poll');assert.equal(args.job_id,'one');assert.equal(args.after,0);
  if(!polls++) throw Error('offline');
  return ok({id:'one',status:'failed',events:[],cursor:1,error_code:'active_writer_conflict'});
};
const context=vm.createContext({document:{getElementById:el,createElement:()=>new Element(),
  createTextNode:s=>new Element(s),querySelector:el,documentElement:new Element()},
  matchMedia:()=>({matches:false}),localStorage:{getItem:()=>null},Option:Element,fetch});
const run=code=>vm.runInContext(code,context);
(async()=>{
  await run(source);
  assert.equal(el('notice').textContent,'');
  assert.equal(run('nativeProjects.get("/a").pinned'),true);
  assert.equal(run('projectOf({session_id:"1",cwd:"/elsewhere"})'),'/a');
  assert.equal(run('projectOf({session_id:"2",cwd:"/b"})'),'未分组');
  assert.equal(run('projectOf({session_id:"3",cwd:"/b"})'),'/a');
  await run('openSession({session_id:"1",id:"codex:1",cwd:"/a"})');
  assert.equal(el('model').options[0].textContent,'old');
  assert.equal(el('effort').options[0].textContent,'高');
  el('model').value='old';
  await run('openSession({session_id:"2",id:"codex:2",cwd:"/a"})');
  assert.equal(el('model').value,'');
  assert.equal(el('model').options[0].textContent,'沿用原生配置');
  el('prompt').value='original';
  const submit=()=>el('composer').onsubmit({preventDefault(){}});
  await submit();
  assert.equal(run('running && job==="one" && cursor===0'),true);
  assert.equal(el('retry-poll').hidden,false);
  el('prompt').value='next'; await submit();
  await Promise.all([el('retry-poll').onclick(),el('retry-poll').onclick()]);
  assert.equal(sends,1);assert.equal(polls,2);assert.equal(run('running'),false);
  assert.equal(el('prompt').value,'next');assert.equal(el('failed-text').value,'original');
  assert.match(el('notice').textContent,/占用/);
})().catch(error=>{console.error(error); process.exitCode=1;});
